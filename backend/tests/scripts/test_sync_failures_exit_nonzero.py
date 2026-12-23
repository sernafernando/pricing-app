"""The scheduled syncs say so when they fail: exit code 1, never a green run that wrote nothing."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from app.scripts import (
    sync_all_incremental,
    sync_archived_orders,
    sync_commercial_transactions_guid,
    sync_completo,
    sync_customers_hybrid,
    sync_ml_items_publicados_full,
    sync_ml_items_publicados_incremental,
    sync_purchase_orders_all,
    sync_sale_orders_all,
)
from app.scripts._single_run import record_failure, record_rows, single_run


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
