"""The metrics, serials, RMA, times and time-clock jobs end with code 1 when they fail (second group of cron lines)."""

from __future__ import annotations

import asyncio
import importlib
import importlib.util
import subprocess
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import requests
from fastapi import HTTPException
from sqlalchemy.exc import DataError

from app.api.endpoints import pedidos_export
from app.scripts import (
    agregar_metricas_fuera_ml,
    agregar_metricas_ml_incremental,
    agregar_metricas_ml_local,
    agregar_metricas_tienda_nube,
    agregar_metricas_tplink,
    agregar_metricas_tplink_incremental,
    cron_reprogramar_envios_no_entregados,
    reconciliar_ml_cancelaciones,
    sync_hikvision_fichadas,
    sync_item_serials,
    sync_item_transaction_serials,
    sync_rma_all,
    sync_sale_order_serials,
    sync_sale_order_times,
)
from app.scripts._single_run import error_text, record_failure, single_run

NOTHING = [{"Column1": "-9"}]
ERRORS = [[{"error": "No se encontró el tag result"}], [{"raw": "503"}], [{"Column1": "-3"}], {"detail": "x"}]
RMA = [
    importlib.import_module(f"app.scripts.sync_rma_{name}")
    for name in ("header", "detail", "add_items", "detail_attrib_history", "supplier_cn_pending")
]
CURSOR_TABLES = [sync_sale_order_serials, *RMA]


@pytest.fixture
def script(tmp_path):
    path = tmp_path / "job.py"
    path.write_text("")
    return str(path)


def exit_code(script: str, work) -> int:
    """As the scripts' own `main`: what the work does not catch is code 1."""
    try:
        with single_run(script):
            try:
                work()
            except Exception as exc:  # noqa: BLE001
                record_failure(str(exc))
    except SystemExit as exc:
        return int(exc.code or 0)
    return 0


def answer_with(monkeypatch, rows) -> None:
    response = MagicMock(status_code=200)
    response.json.return_value = rows
    monkeypatch.setattr(httpx.AsyncClient, "get", AsyncMock(return_value=response))
    monkeypatch.setattr(httpx.AsyncClient, "post", AsyncMock(return_value=response))
    monkeypatch.setattr("requests.get", MagicMock(return_value=response))
    monkeypatch.setattr("httpx.post", MagicMock(return_value=response))


def table_with(last_id) -> MagicMock:
    db = MagicMock()
    db.query.return_value.scalar.return_value = last_id
    return db


def tiendanube_script():
    path = Path(sync_rma_all.__file__).parents[2] / "scripts" / "sync_tiendanube_orders.py"
    spec = importlib.util.spec_from_file_location("sync_tiendanube_orders", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.SessionLocal = MagicMock()
    return module


def times() -> None:
    sync_sale_order_times.run(MagicMock())


READS = {
    "times": times,
    "tiendanube": lambda: tiendanube_script().sync_tiendanube_orders(),
    "item_serials": lambda: sync_item_serials.sync_incremental(table_with(10)),
    "item_serials_full": lambda: sync_item_serials.sync_full(table_with(10)),
    "item_transaction_serials": lambda: sync_item_transaction_serials.sync_incremental(table_with(10)),
    "item_transaction_serials_full": lambda: sync_item_transaction_serials.sync_full(table_with(10)),
}
for table in CURSOR_TABLES:
    READS[table.__name__.rsplit(".", 1)[1]] = lambda table=table: table.sync_incremental(table_with(10))
    READS[table.__name__.rsplit(".", 1)[1] + "_full"] = lambda table=table: table.sync_full(table_with(10))


@pytest.fixture(autouse=True)
def without_matcher(monkeypatch):
    monkeypatch.setattr(sync_sale_order_serials, "_run_post_sync_hooks", MagicMock())
    monkeypatch.setattr(sync_item_serials, "MAX_BATCHES", 5)


@pytest.mark.parametrize("answer", ERRORS)
@pytest.mark.parametrize("read", READS)
def test_an_erp_error_dressed_as_an_answer_is_a_failed_run(read, answer, script, monkeypatch) -> None:
    answer_with(monkeypatch, answer)
    assert exit_code(script, READS[read]) == 1


@pytest.mark.parametrize("read", READS)
def test_an_erp_that_does_not_answer_is_a_failed_run(read, script, monkeypatch) -> None:
    monkeypatch.setattr(httpx.AsyncClient, "get", AsyncMock(side_effect=httpx.ConnectError("down")))
    monkeypatch.setattr("httpx.post", MagicMock(side_effect=httpx.ConnectError("down")))
    monkeypatch.setattr("requests.get", MagicMock(side_effect=requests.ConnectionError("down")))
    assert exit_code(script, READS[read]) == 1


@pytest.mark.parametrize("answer", [NOTHING, []])
class TestAnAnswerWithoutRows:
    @pytest.mark.parametrize(
        "read", [name for name in READS if name not in ("times", "tiendanube") and "full" not in name]
    )
    def test_nothing_new_is_a_good_run(self, read, answer, script, monkeypatch) -> None:
        answer_with(monkeypatch, answer)
        assert exit_code(script, READS[read]) == 0

    @pytest.mark.parametrize("read", [name for name in READS if name in ("times", "tiendanube") or "full" in name])
    def test_a_whole_table_or_a_long_window_is_a_failed_run(self, read, answer, script, monkeypatch) -> None:
        answer_with(monkeypatch, answer)
        assert exit_code(script, READS[read]) == 1

    @pytest.mark.parametrize("table", CURSOR_TABLES, ids=lambda table: table.__name__)
    def test_a_table_that_is_empty_here_too_can_be_empty_in_the_erp(self, table, answer, script, monkeypatch) -> None:
        answer_with(monkeypatch, answer)
        assert exit_code(script, lambda: table.sync_full(table_with(None))) == 0

    def test_the_orders_export_never_archives_every_order(self, answer, monkeypatch) -> None:
        self.export(monkeypatch, answer)

    @staticmethod
    def export(monkeypatch, answer) -> None:
        answer_with(monkeypatch, answer)
        db = MagicMock()
        with pytest.raises(HTTPException) as caught:
            asyncio.run(pedidos_export.sincronizar_export_80(db=db, force_full=False, current_user=MagicMock()))
        assert caught.value.status_code == 500
        db.query.assert_not_called()
        db.commit.assert_not_called()


WITHOUT_ORDERS = [[{"Otro": 1}], [{"IDPedido": None, "orderID": "1"}, {"IDPedido": ""}]]


@pytest.mark.parametrize("answer", ERRORS + WITHOUT_ORDERS)
def test_an_erp_error_never_archives_every_order(answer, monkeypatch) -> None:
    """Without orders in the answer, the endpoint would archive all the active ones."""
    TestAnAnswerWithoutRows.export(monkeypatch, answer)


# The commit is every 100 rows and the rollback drops the good ones before it: one bad row is already a failed run.
def _tplink(monkeypatch, db) -> None:
    for module in (agregar_metricas_tplink, agregar_metricas_tplink_incremental):
        monkeypatch.setattr(module, "fold_order_rows", lambda rows, db_session=None: {1: MagicMock(), 2: MagicMock()})
        monkeypatch.setattr(module, "build_upsert_payload", lambda row: {})
        monkeypatch.setattr(module, "upsert_metrica", MagicMock(side_effect=["insertado", RuntimeError("x")]))
    monkeypatch.setattr(agregar_metricas_tplink, "SessionLocal", lambda: db)
    monkeypatch.setattr(agregar_metricas_tplink, "require_store_ids_for_clave", lambda db, clave: [1])


def _tplink_backfill(db) -> None:
    agregar_metricas_tplink.agregar_metricas_rango(date(2026, 12, 1), date(2026, 12, 2))


def _process(module):
    return lambda db: module.process_and_insert(db, [MagicMock(id_operacion=1, it_transaction=1)])


METRICS = {
    "ml_incremental": _process(agregar_metricas_ml_incremental),
    "ml_local": _process(agregar_metricas_ml_local),
    "fuera_ml": _process(agregar_metricas_fuera_ml),
    "tienda_nube": _process(agregar_metricas_tienda_nube),
    "tplink_incremental": _process(agregar_metricas_tplink_incremental),
    "tplink": _tplink_backfill,
}


@pytest.mark.parametrize("metrics", METRICS)
def test_a_row_of_the_metrics_that_fails_is_a_failed_run(metrics, script, monkeypatch, capsys) -> None:
    db = MagicMock()
    error = DataError("INSERT ...", {"cliente": "PRIVATE"}, ValueError("too long: PRIVATE"))
    if metrics in ("fuera_ml", "tienda_nube"):  # they read the stored rows once, before the first one
        monkeypatch.setattr("app.scripts.agregar_metricas_fuera_ml.deriva.mismo_costo", MagicMock(side_effect=error))
    else:
        db.query.side_effect = error
    _tplink(monkeypatch, db)
    assert exit_code(script, lambda: METRICS[metrics](db)) == 1
    printed = capsys.readouterr()
    assert "PRIVATE" not in printed.out + printed.err


def test_a_batch_of_tplink_that_is_not_saved_is_a_failed_run(script, monkeypatch) -> None:
    db = MagicMock()
    db.commit.side_effect = RuntimeError("disk full")
    _tplink(monkeypatch, db)
    monkeypatch.setattr(agregar_metricas_tplink, "upsert_metrica", lambda db, payload: "insertado")
    assert exit_code(script, lambda: _tplink_backfill(db)) == 1


def test_a_lost_batch_of_times_is_a_failed_run_and_the_next_rows_go_on(script) -> None:
    db = MagicMock()
    db.query.side_effect = [RuntimeError("x"), MagicMock()]
    rows = [{"comp_id": 1, "bra_id": 1, "soh_id": 1, "sot_id": n} for n in (1, 2)]
    assert exit_code(script, lambda: sync_sale_order_times.sync_sale_order_times(db, rows)) == 1
    db.rollback.assert_called_once()
    db.commit.assert_called_once()


def test_a_matcher_that_fails_is_seen(script, monkeypatch) -> None:
    monkeypatch.undo()
    monkeypatch.setattr(
        "app.services.prearmado_matcher.match_prearmados_with_sales_orders", MagicMock(side_effect=RuntimeError("x"))
    )
    assert exit_code(script, lambda: sync_sale_order_serials._run_post_sync_hooks(MagicMock())) == 1


def test_time_clock_events_that_all_fail_are_a_failed_run(script, monkeypatch) -> None:
    result = {"nuevas": 0, "duplicadas": 0, "sin_empleado": 0, "errores": 4, "lectura_completa": True}
    monkeypatch.setattr(sync_hikvision_fichadas, "SessionLocal", lambda: table_with(datetime(2026, 12, 23)))
    monkeypatch.setattr(
        sync_hikvision_fichadas, "HikvisionClient", lambda db: MagicMock(sync_fichadas=lambda _: result)
    )
    assert exit_code(script, sync_hikvision_fichadas.main) == 1


def test_the_rma_run_tells_why_a_step_failed(monkeypatch, capsys) -> None:
    long_error = "Traceback\n" + "x" * 5000 + "\nFALLÓ rma: ERP caído"
    monkeypatch.setattr("sys.argv", ["sync_rma_all", "--full"])
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1, stdout="", stderr=long_error))
    with pytest.raises(SystemExit) as ended:
        sync_rma_all.main()
    assert ended.value.code == 1
    assert "FALLÓ rma: ERP caído" in capsys.readouterr().out


def test_a_database_error_is_told_without_its_data() -> None:
    error = DataError("INSERT ...", {"email": "PRIVATE"}, ValueError("too long: PRIVATE"))
    assert error_text(error) == "ValueError"
    assert error_text(RuntimeError("sin conexión")) == "RuntimeError: sin conexión"


@pytest.mark.parametrize(
    ("module", "work", "option"),
    [(table, "sync_incremental", "--incremental") for table in CURSOR_TABLES]
    + [
        (sync_item_serials, "sync_incremental", "--incremental"),
        (sync_item_transaction_serials, "sync_incremental", "--incremental"),
        (reconciliar_ml_cancelaciones, "reconciliar_cancelaciones", "--dry-run"),
    ],
    ids=lambda value: getattr(value, "__name__", value).rsplit(".", 1)[-1],
)
def test_a_run_stopped_by_the_database_tells_why_without_its_data(module, work, option, monkeypatch, capsys) -> None:
    error = DataError("INSERT ...", {"nota": "PRIVATE"}, ValueError("too long: PRIVATE"))
    monkeypatch.setattr(module, "SessionLocal", MagicMock())
    monkeypatch.setattr(module, work, MagicMock(side_effect=error))
    monkeypatch.setattr("sys.argv", ["job", option])
    with pytest.raises(SystemExit) as stop:
        module.main()
    printed = capsys.readouterr()
    assert stop.value.code == 1
    assert "PRIVATE" not in printed.out + printed.err
    assert "ValueError" in printed.err  # sync_rma_all shows a step's stderr


def test_item_transaction_serials_not_saved_tells_why_without_its_data(monkeypatch, capsys) -> None:
    error = DataError("INSERT ...", {"serial": "PRIVATE"}, ValueError("too long: PRIVATE"))
    monkeypatch.setattr(sync_item_transaction_serials, "_fetch_from_erp", AsyncMock(side_effect=error))
    with pytest.raises(sync_item_transaction_serials.SyncAbortedError) as stop:
        sync_item_transaction_serials.sync_full(table_with(10))
    printed = capsys.readouterr()
    assert "PRIVATE" not in printed.out + printed.err + str(stop.value)
    assert "ValueError" in str(stop.value)


def test_orders_not_saved_tell_why_without_their_data(monkeypatch, caplog) -> None:
    """The job prints the endpoint's answer, and the worker keeps it."""
    error = DataError("INSERT ...", {"cliente": "PRIVATE"}, ValueError("too long: PRIVATE"))
    db = MagicMock()
    db.query.side_effect = error
    answer_with(monkeypatch, [{"IDPedido": 1}])
    monkeypatch.setattr(pedidos_export, "guardar_export_87_snapshot", MagicMock(return_value=1))
    with pytest.raises(HTTPException) as caught:
        asyncio.run(pedidos_export.sincronizar_export_80(db=db, force_full=False, current_user=MagicMock()))
    assert "PRIVATE" not in caught.value.detail + caplog.text
    assert "ValueError" in caught.value.detail


def test_a_failed_reschedule_tells_why_without_its_data(monkeypatch, caplog) -> None:
    error = DataError("UPDATE ...", {"cliente": "PRIVATE"}, ValueError("too long: PRIVATE"))
    monkeypatch.setattr(cron_reprogramar_envios_no_entregados, "SessionLocal", MagicMock())
    monkeypatch.setattr(cron_reprogramar_envios_no_entregados, "_reprogramar", MagicMock(side_effect=error))
    assert cron_reprogramar_envios_no_entregados.main() == 2
    assert "PRIVATE" not in caplog.text
    assert "ValueError" in caplog.text


@pytest.mark.parametrize(
    ("slot", "today"),
    [
        ("2027-03-02T23:45:00-03:00", date(2027, 3, 2)),
        (None, datetime.now(cron_reprogramar_envios_no_entregados.ART_TZ).date()),
    ],
)
def test_shipments_are_rescheduled_for_the_day_of_the_slot(slot, today, monkeypatch) -> None:
    """Retried after midnight, "tomorrow" is still the day after the slot: no shipment loses a day."""
    monkeypatch.delenv("SCHEDULED_FOR", raising=False)
    if slot:
        monkeypatch.setenv("SCHEDULED_FOR", slot)
    asked = []
    monkeypatch.setattr(
        cron_reprogramar_envios_no_entregados, "next_business_day", lambda day, db: asked.append(day) or day
    )
    cron_reprogramar_envios_no_entregados._reprogramar(MagicMock())
    assert asked == [today]
