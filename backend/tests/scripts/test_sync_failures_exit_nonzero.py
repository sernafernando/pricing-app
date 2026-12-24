"""The scheduled syncs say so when they fail: exit code 1, never a green run that wrote nothing."""

from __future__ import annotations

import importlib
import inspect
import runpy
from contextlib import nullcontext
from datetime import datetime
from itertools import count, repeat
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from sqlalchemy.exc import DataError

from app.scripts import (
    sync_all_incremental,
    sync_archived_orders,
    sync_commercial_transactions_guid,
    sync_completo,
    sync_customers_hybrid,
    sync_erp_master_tables_incremental,
    sync_item_cost_list,
    sync_ml_items_publicados_full,
    sync_ml_items_publicados_incremental,
    sync_ml_users_data_incremental,
    sync_purchase_orders_all,
    sync_sale_orders_all,
)
from app.services import clientes_gbp_sync, ct_cabeceras_faltantes, erp_sync, sync_precios_ml
from app.services.gbp.lectura import erp_rows
from app.scripts._single_run import record_failure, record_rows, recorded_failures, single_run


@pytest.fixture
def script(tmp_path):
    path = tmp_path / "job.py"
    path.write_text("")
    return str(path)


def exit_code(script: str, work) -> int:
    try:
        with single_run(script):
            work()
    except SystemExit as exc:
        return int(exc.code or 0)
    return 0


class TestSingleRun:
    def test_a_run_without_failures_ends_well(self, script) -> None:
        assert exit_code(script, lambda: None) == 0

    def test_a_recorded_failure_ends_with_1(self, script, capsys) -> None:
        assert exit_code(script, lambda: record_failure("pedidos: sin conexión")) == 1
        assert "pedidos: sin conexión" in capsys.readouterr().err

    def test_a_script_that_exits_0_after_a_failure_ends_with_1(self, script) -> None:
        def work() -> None:
            record_failure("x")
            raise SystemExit(0)

        assert exit_code(script, work) == 1

    def test_the_script_keeps_its_own_exit_code(self, script) -> None:
        def work() -> None:
            raise SystemExit(130)

        assert exit_code(script, work) == 130

    def test_outside_a_run_nothing_is_kept(self, script) -> None:
        record_failure("called by the API")
        assert exit_code(script, lambda: None) == 0

    @pytest.mark.parametrize(("failed", "total", "code"), [(0, 0, 0), (3, 100, 0), (50, 100, 1), (1, 1, 1)])
    def test_a_few_bad_rows_are_not_a_failed_run_but_half_of_them_are(self, script, failed, total, code) -> None:
        assert exit_code(script, lambda: record_rows("pedidos", failed, total)) == code


def run(coroutine):
    import asyncio

    return asyncio.run(coroutine)


ERP_SYNCS = [
    (sync_sale_orders_all, "sync_sale_order_header"),
    (sync_sale_orders_all, "sync_sale_order_detail"),
    (sync_sale_orders_all, "sync_sale_order_header_history"),
    (sync_sale_orders_all, "sync_sale_order_detail_history"),
    (sync_purchase_orders_all, "sync_purchase_order_header"),
    (sync_purchase_orders_all, "sync_purchase_order_detail"),
    (sync_commercial_transactions_guid, "sync_commercial_transactions_guid"),
    (sync_customers_hybrid, "sync_customers_hybrid"),
    (sync_ml_items_publicados_full, "sync_items_publicados_full"),
]


@pytest.mark.parametrize(("module", "name"), ERP_SYNCS, ids=[name for _, name in ERP_SYNCS])
def test_an_erp_that_does_not_answer_is_a_failed_run(module, name, script, monkeypatch) -> None:
    monkeypatch.setattr(httpx.AsyncClient, "get", AsyncMock(side_effect=httpx.ConnectError("down")))
    db = MagicMock()
    db.query.return_value.first.return_value = (1, 10)
    assert exit_code(script, lambda: run(getattr(module, name)(db))) == 1


def test_archived_orders_without_an_erp_answer_is_a_failed_run(script, monkeypatch) -> None:
    monkeypatch.setattr(sync_archived_orders, "fetch_erp_soh_ids", lambda days: set())
    assert exit_code(script, lambda: sync_archived_orders.archive_missing_orders(dry_run=False, db=MagicMock())) == 1


class TestSyncCompleto:
    @pytest.fixture
    def steps(self, monkeypatch):
        monkeypatch.setattr(sync_completo, "SessionLocal", MagicMock())
        services = {
            "app.services.tipo_cambio_service.actualizar_tipo_cambio_bna": MagicMock(
                return_value={"status": "success"}
            ),
            "app.services.erp_sync.sincronizar_erp": AsyncMock(return_value={"errores": []}),
            "app.services.sync_precios_ml.sincronizar_precios_ml": MagicMock(return_value={"errores": 0}),
            "app.services.ml_sync.sincronizar_publicaciones_ml": AsyncMock(return_value={"errores": []}),
            "app.services.google_sheets_sync.sincronizar_ofertas_sheets": MagicMock(return_value={"errores": []}),
            "app.services.recalcular_markups_service.recalcular_markups": MagicMock(return_value={"errores": 0}),
        }
        for path, mock in services.items():
            monkeypatch.setattr(path, mock)
        return {path.rsplit(".", 1)[1]: mock for path, mock in services.items()}

    def code(self, script) -> int:
        return exit_code(script, lambda: run(sync_completo.sync_all()))

    def test_all_steps_well(self, steps, script) -> None:
        assert self.code(script) == 0

    @pytest.mark.parametrize(
        ("step", "result"),
        [
            ("actualizar_tipo_cambio_bna", {"status": "error", "message": "BNA"}),
            ("sincronizar_erp", {"errores": ["Error general: x"]}),
            ("sincronizar_erp", {"errores": ["Error en lote 3: x"]}),
            ("sincronizar_precios_ml", {"errores": 1}),
            ("sincronizar_publicaciones_ml", {"status": "error", "message": "x"}),
            ("sincronizar_publicaciones_ml", {"error": "Formato de respuesta inválido"}),
            ("sincronizar_ofertas_sheets", {"status": "error", "message": "x"}),
        ],
    )
    def test_a_step_that_answers_with_an_error_fails_the_run_and_the_rest_still_runs(
        self, steps, script, step, result
    ) -> None:
        steps[step].return_value = result
        assert self.code(script) == 1
        assert steps["recalcular_markups"].called

    def test_a_step_that_raises_fails_the_run_and_the_rest_still_runs(self, steps, script) -> None:
        steps["sincronizar_erp"].side_effect = RuntimeError("x")
        assert self.code(script) == 1
        assert steps["recalcular_markups"].called

    def test_one_bad_product_does_not_fail_the_run(self, steps, script) -> None:
        steps["sincronizar_erp"].return_value = {"errores": ["Error en item 5: x"]}
        assert self.code(script) == 0


def test_a_step_that_caught_its_own_error_fails_the_run_and_the_others_still_run(script, monkeypatch) -> None:
    ran = []
    steps = [name for name in vars(sync_all_incremental) if name.startswith(("sync_", "_sync_"))]
    for name in steps:

        async def step(*_args, _name=name, **_kwargs):
            ran.append(_name)
            if _name == "sync_ml_orders_incremental":
                record_failure("órdenes de ML: sin conexión")
            return 0, 0, 0

        monkeypatch.setattr(sync_all_incremental, name, step)
    monkeypatch.setattr(sync_all_incremental, "SessionLocal", MagicMock())
    results = {}

    def work() -> None:
        results.update(run(sync_all_incremental.ejecutar_todas_sincronizaciones()) or {})

    assert exit_code(script, work) == 1
    assert "sync_ml_users_data_incremental" in ran  # the last one


def test_publications_that_all_fail_are_a_failure(script) -> None:
    db = MagicMock()
    db.query.side_effect = RuntimeError("tabla bloqueada")
    items = [{"mlp_id": 1}, {"mlp_id": 2}]

    def work() -> None:
        run(sync_ml_items_publicados_incremental.procesar_items(db, items, "nuevos"))

    assert exit_code(script, work) == 1


@pytest.mark.parametrize("step", ["publicaciones ML", "ofertas Sheets", "markups"])
def test_a_step_of_the_complete_sync_that_saved_nothing_is_a_failure(script, step) -> None:
    errors = 3 if step == "markups" else ["a", "b", "c"]
    nothing = {"status": "success", "nuevas": 0, "actualizadas": 0, "actualizados": 0, "errores": errors}

    assert exit_code(script, lambda: sync_completo.check_result(step, nothing)) == 1
    assert exit_code(script, lambda: sync_completo.check_result(step, nothing | {"actualizados": 50})) == 0


# The customers step has its own reader and its own test (test_clientes_gbp_sync_postgres.py).
STEPS = [
    (getattr(sync_all_incremental, name).__module__, name)
    for name in vars(sync_all_incremental)
    if name
    in {
        "sync_transacciones_incrementales",
        "sync_item_transactions_incremental",
        "sync_details_incremental",
        "sync_ml_orders_incremental",
        "sync_ml_orders_detail_incremental",
        "sync_ml_orders_shipping_updater",
        "sync_items_publicados_incremental",
        "sync_item_cost_history_incremental",
        "sync_item_cost_list_incremental",
        "sync_ml_users_data_incremental",
        "sync_price_list_items_incremental",
        "sync_item_storage_incremental",
    }
]
MASTERS = [
    ("app.scripts.sync_erp_master_tables_incremental", name)
    for name in ("sync_brands", "sync_categories", "sync_subcategories", "sync_tax_names", "sync_items_incremental")
]
SMALL_TABLES = [
    (f"app.scripts.{name}", name)
    for name in (
        "sync_branches",
        "sync_salesmen",
        "sync_states",
        "sync_document_files",
        "sync_fiscal_classes",
        "sync_tax_number_types",
        "sync_item_associations",
    )
]
EVERY_READ = [(module.__name__, name) for module, name in ERP_SYNCS] + STEPS + MASTERS + SMALL_TABLES


@pytest.mark.parametrize(
    "answer", [[{"error": "No se encontró el tag result"}], [{"raw": "503"}], [{"Column1": "-3"}], {"detail": "x"}]
)
@pytest.mark.parametrize(("module", "name"), EVERY_READ, ids=[name for _, name in EVERY_READ])
def test_an_erp_error_dressed_as_an_answer_is_a_failed_run(module, name, answer, script, monkeypatch) -> None:
    """The parser answers 200 with an error row when the ERP fails: it is not "nothing new"."""
    response = MagicMock()
    response.json.return_value = answer
    monkeypatch.setattr(httpx.AsyncClient, "get", AsyncMock(return_value=response))
    monkeypatch.setattr(httpx.Client, "get", MagicMock(return_value=response))
    monkeypatch.setattr("requests.get", MagicMock(return_value=response))
    source = importlib.import_module(module)
    db = MagicMock()
    db.query.return_value.first.return_value = (1, 10)
    dated = name in ("sync_price_list_items_incremental", "sync_item_storage_incremental")
    # a date, or a number that grows on each read: the last one saved, then the last one there is
    db.query.return_value.scalar.side_effect = repeat(datetime(2026, 12, 23)) if dated else count(10)
    db.execute.return_value.all.return_value = [(1, 10)]
    if hasattr(source, "SessionLocal"):
        monkeypatch.setattr(source, "SessionLocal", lambda: db)
    if hasattr(source, "get_background_db"):
        monkeypatch.setattr(source, "get_background_db", lambda: nullcontext(db))

    def work() -> None:
        try:
            result = getattr(source, name)(*(() if (module, name) in SMALL_TABLES else (db,)))
            if inspect.isawaitable(result):

                async def wait():
                    return await result

                run(wait())
        except (ValueError, TypeError) as exc:  # not caught by the step: `sync_all_incremental` records it
            assert "ERP" in str(exc), exc
            record_failure(str(exc))

    assert exit_code(script, work) == 1


def test_archived_orders_reads_an_erp_error_as_a_failure(script, monkeypatch) -> None:
    response = MagicMock()
    response.json.return_value = [{"error": "No se encontró el tag result"}]
    monkeypatch.setattr(httpx.Client, "get", MagicMock(return_value=response))
    with pytest.raises(ValueError, match="ERP"):
        exit_code(script, lambda: sync_archived_orders.archive_missing_orders(dry_run=False, db=MagicMock()))


ROW = {"comp_id": 1, "bra_id": 1, "soh_id": 5, "sohh_id": 6, "sod_id": 7, "poh_id": 5, "pod_id": 7, "cust_id": 9}


@pytest.mark.parametrize(("module", "name"), ERP_SYNCS[:6] + ERP_SYNCS[7:8], ids=lambda value: str(value)[-40:])
def test_a_commit_that_fails_is_a_failed_run(module, name, script, monkeypatch) -> None:
    """The batch is lost whole, however few errors were counted."""
    response = MagicMock()
    response.json.return_value = [ROW | {"soh_id": n, "poh_id": n, "cust_id": n} for n in range(1, 251)]
    monkeypatch.setattr(httpx.AsyncClient, "get", AsyncMock(return_value=response))
    db = MagicMock()
    db.commit.side_effect = RuntimeError("disk full")
    assert exit_code(script, lambda: run(getattr(module, name)(db))) == 1


def test_costs_that_all_fail_are_a_failed_run(script, monkeypatch) -> None:
    monkeypatch.setattr(sync_item_cost_list, "fetch_item_cost_list_from_erp", lambda: [{"item_id": 1}, {"item_id": 2}])
    db = MagicMock()
    db.query.side_effect = RuntimeError("table locked")
    assert exit_code(script, lambda: run(sync_item_cost_list.sync_item_cost_list_incremental(db))) == 1


def test_missing_items_the_erp_cannot_answer_are_a_failed_run(script, monkeypatch) -> None:
    monkeypatch.setattr(httpx.AsyncClient, "get", AsyncMock(side_effect=httpx.ConnectError("down")))
    db = MagicMock()
    db.execute.return_value.fetchall.return_value = [(1,), (2,)]
    assert exit_code(script, lambda: run(sync_erp_master_tables_incremental.verificar_items_faltantes(db))) == 1


def test_a_failure_marking_deleted_documents_is_seen(script, monkeypatch) -> None:
    response = MagicMock()
    response.json.return_value = [{"ct_transaction": None}]
    monkeypatch.setattr(httpx.AsyncClient, "get", AsyncMock(return_value=response))
    monkeypatch.setattr(
        sync_commercial_transactions_guid, "marcar_borrados_en_gbp", MagicMock(side_effect=RuntimeError("deadlock"))
    )
    failures = []

    def work() -> None:
        run(sync_commercial_transactions_guid.sync_commercial_transactions_guid(MagicMock()))
        failures.extend(recorded_failures())

    assert exit_code(script, work) == 1
    assert any("deadlock" in failure for failure in failures)


@pytest.mark.parametrize("error", [RuntimeError("no catalog"), KeyError("no catalog")])
def test_a_failure_matching_the_invoices_of_purchases_is_seen(error, script, monkeypatch) -> None:
    response = MagicMock()
    response.json.return_value = [{"ct_transaction": None}]
    monkeypatch.setattr(httpx.AsyncClient, "get", AsyncMock(return_value=response))
    monkeypatch.setattr(sync_commercial_transactions_guid, "marcar_borrados_en_gbp", MagicMock())
    monkeypatch.setattr("app.services.erp_matching_service.validar_catalogo_populado", MagicMock(side_effect=error))
    failures = []

    def work() -> None:
        run(sync_commercial_transactions_guid.sync_commercial_transactions_guid(MagicMock()))
        failures.extend(recorded_failures())

    assert exit_code(script, work) == 1
    assert any("no catalog" in failure for failure in failures)


def test_an_erp_error_never_reads_as_stock_zero(monkeypatch) -> None:
    """`sincronizar_erp` takes 0 for an item without stock data: an error row would empty the whole stock."""
    response = MagicMock()
    response.json.return_value = [{"error": "No se encontró el tag result"}]
    monkeypatch.setattr(httpx.AsyncClient, "get", AsyncMock(return_value=response))
    with pytest.raises(ValueError, match="ERP"):
        run(erp_sync.fetch_stock_erp())


def test_price_lists_the_erp_answers_with_an_error_are_counted(monkeypatch) -> None:
    response = MagicMock(status_code=200)
    response.json.return_value = [{"error": "No se encontró el tag result"}]
    monkeypatch.setattr("requests.get", MagicMock(return_value=response))
    monkeypatch.setattr(sync_precios_ml, "get_background_db", lambda: nullcontext(MagicMock()))
    result = sync_precios_ml.sincronizar_precios_ml()
    assert result["errores"] > 0 and result["exitosos"] == 0


def test_missing_headers_gbp_cannot_answer_are_a_failed_run(script, monkeypatch) -> None:
    response = MagicMock()
    response.json.return_value = [{"error": "No se encontró el tag result"}]
    monkeypatch.setattr(httpx.AsyncClient, "get", AsyncMock(return_value=response))
    monkeypatch.setattr(ct_cabeceras_faltantes, "faltantes", lambda *_: [7, 8])
    assert exit_code(script, lambda: run(ct_cabeceras_faltantes.sync_cabeceras_faltantes(MagicMock()))) == 1


@pytest.mark.parametrize(("error", "code"), [("tramos sin leer: 1-2000", 1), (None, 0)])
def test_the_full_read_of_customers_ends_in_error_when_a_block_failed(error, code, monkeypatch, capsys) -> None:
    monkeypatch.setattr("app.core.database.SessionLocal", MagicMock())
    monkeypatch.setattr(clientes_gbp_sync, "sincronizar_completo", AsyncMock(return_value={"error": error}))
    monkeypatch.setattr("sys.argv", ["sync_customers_hybrid"])
    ended = 0
    try:
        runpy.run_path(sync_customers_hybrid.__file__, run_name="__main__")
    except SystemExit as exc:
        ended = exc.code
    assert ended == code
    assert (error in capsys.readouterr().err) if error else True


NOTHING = [{"Column1": "-9"}]  # GBP's answer when a range has no rows (commit b9764ff32)


def answer_with(monkeypatch, rows) -> None:
    response = MagicMock(status_code=200)
    response.json.return_value = rows
    monkeypatch.setattr(httpx.AsyncClient, "get", AsyncMock(return_value=response))
    monkeypatch.setattr("requests.get", MagicMock(return_value=response))


@pytest.mark.parametrize("answer", [NOTHING, []])
class TestAnAnswerWithoutRows:
    """-9 fails wherever "nothing" is impossible, and is a good run where a quiet period is normal."""

    def test_stock_is_never_read_as_zero(self, answer, monkeypatch) -> None:
        answer_with(monkeypatch, answer)
        with pytest.raises(ValueError, match="ERP"):
            run(erp_sync.fetch_stock_erp())

    def test_price_lists_count_it_as_an_error(self, answer, monkeypatch) -> None:
        answer_with(monkeypatch, answer)
        monkeypatch.setattr(sync_precios_ml, "get_background_db", lambda: nullcontext(MagicMock()))
        result = sync_precios_ml.sincronizar_precios_ml()
        assert result["errores"] > 0 and result["exitosos"] == 0

    @pytest.mark.parametrize(
        ("module", "name"),
        [(module, name) for module, name in MASTERS if name != "sync_items_incremental"]
        + SMALL_TABLES
        + [("app.scripts.sync_item_cost_list", "sync_item_cost_list_incremental")],
    )
    def test_a_whole_table_is_a_failed_run(self, module, name, answer, script, monkeypatch) -> None:
        answer_with(monkeypatch, answer)
        source = importlib.import_module(module)
        monkeypatch.setattr(source, "SessionLocal", MagicMock())

        def work() -> None:
            try:
                result = getattr(source, name)(*(() if (module, name) in SMALL_TABLES else (MagicMock(),)))
                if inspect.isawaitable(result):
                    run(result)
            except ValueError as exc:  # `sync_all_incremental` and `sync_master_tables_small` record it
                record_failure(str(exc))

        assert exit_code(script, work) == 1

    @pytest.mark.parametrize(("module", "name"), ERP_SYNCS[:7], ids=[name for _, name in ERP_SYNCS[:7]])
    def test_a_quiet_period_of_orders_is_a_good_run(self, module, name, answer, script, monkeypatch) -> None:
        answer_with(monkeypatch, answer)
        db = MagicMock()
        db.execute.return_value.all.return_value = [(1, 10)]
        assert exit_code(script, lambda: run(getattr(module, name)(db, days=3))) == 0

    @pytest.mark.parametrize(("module", "name"), ERP_SYNCS[:7], ids=[name for _, name in ERP_SYNCS[:7]])
    def test_a_month_without_orders_is_a_failed_run(self, module, name, answer, script, monkeypatch) -> None:
        answer_with(monkeypatch, answer)
        db = MagicMock()
        db.execute.return_value.all.return_value = [(1, 10)]
        assert exit_code(script, lambda: run(getattr(module, name)(db, days=30))) == 1

    def test_no_publication_in_any_block_is_a_failed_run(self, answer, script, monkeypatch) -> None:
        answer_with(monkeypatch, answer)
        db = MagicMock()
        db.query.return_value.first.return_value = (1, 10)
        assert exit_code(script, lambda: run(sync_ml_items_publicados_full.sync_items_publicados_full(db))) == 1


def test_one_branch_without_lines_does_not_count_as_a_bad_row(monkeypatch, script, capsys) -> None:
    """GBP's empty row, joined with the real lines, was the "1 errores" of the nightly purchase orders."""
    answers = [ROW, None]
    response = MagicMock()
    response.json.side_effect = lambda: [answers.pop(0)] if answers[0] else NOTHING
    monkeypatch.setattr(httpx.AsyncClient, "get", AsyncMock(return_value=response))
    db = MagicMock()
    db.execute.return_value.all.return_value = [(1, 10), (2, 20)]
    seen = []
    monkeypatch.setattr(sync_purchase_orders_all, "record_rows", lambda step, failed, total: seen.append(total))

    exit_code(script, lambda: run(sync_purchase_orders_all.sync_purchase_order_detail(db)))

    assert seen == [1]


@pytest.mark.parametrize(
    ("value", "logged"),
    [
        ("-3", "'-3'"),
        ("0", "'0'"),
        ("", "''"),
        (None, "None"),
        ("Juan Pérez", "a text of 10"),
        ("30111222", "a text of 8"),
    ],
)
def test_a_code_that_is_not_the_empty_one_is_logged_with_its_script(value, logged, caplog) -> None:
    """The production logs never kept the value: with it, a false failure is seen at once."""
    with nullcontext() if value != "-3" else pytest.raises(ValueError, match="-3"):
        assert erp_rows([{"Column1": value}]) == []
    (record,) = caplog.records
    assert logged in record.getMessage()
    assert "test_sync_failures_exit_nonzero.py" in record.getMessage()
    assert "Juan" not in record.getMessage() and "30111222" not in record.getMessage()


def test_the_known_empty_answer_is_not_logged(caplog) -> None:
    assert erp_rows(NOTHING) == []
    assert not caplog.records


@pytest.mark.parametrize("where", ["row", "commit"])
def test_a_database_error_of_the_ml_users_never_shows_their_data(where, script, monkeypatch, capsys) -> None:
    """A database error carries the row in its text, and a failed run's last lines are kept in `worker_job_state`."""
    answer_with(monkeypatch, [{"MLUser_Id": 7, "nickname": "PRIVATE", "email": "PRIVATE"}])
    error = DataError("INSERT ...", {"email": "PRIVATE"}, Exception("value too long: PRIVATE"))
    db = MagicMock()
    (db.merge if where == "row" else db.commit).side_effect = error
    failures = []

    def work() -> None:
        run(sync_ml_users_data_incremental.sync_ml_users_data_incremental(db))
        failures.extend(recorded_failures())

    assert exit_code(script, work) == 1
    printed = capsys.readouterr()
    assert "PRIVATE" not in printed.out + printed.err + "".join(failures)
    assert "DataError" in printed.out + printed.err
