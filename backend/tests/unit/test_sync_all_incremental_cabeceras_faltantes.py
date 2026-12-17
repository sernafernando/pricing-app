"""The 5-minute ERP sync brings the headers of documents whose lines arrived without one, right after the lines and
before the list cost history (so GBP's list rewrite at an old-dated invoice's load is never read as manual)."""

from __future__ import annotations

import asyncio
from unittest.mock import MagicMock

import pytest

from app.scripts import sync_all_incremental as mod


def test_the_missing_headers_step_runs_after_the_lines_and_before_the_list_cost_history(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    orden: list[str] = []

    def registrar(nombre: str):
        async def paso(*args: object, **kwargs: object) -> tuple:
            orden.append(nombre)
            return (0, 0, 0)

        return paso

    for nombre in (
        "sync_erp_master_tables",
        "sync_transacciones_incrementales",
        "sync_item_transactions_incremental",
        "sync_cabeceras_faltantes",
        "sync_details_incremental",
        "_sync_price_list_items_wrapper",
        "_sync_item_storage_wrapper",
        "sync_item_cost_list_incremental",
        "sync_item_cost_history_incremental",
        "sync_ml_orders_incremental",
        "sync_ml_orders_detail_incremental",
        "sync_ml_orders_shipping_updater",
        "sync_items_publicados_incremental",
        "sync_customers_incremental",
        "sync_ml_users_data_incremental",
    ):
        monkeypatch.setattr(mod, nombre, registrar(nombre))
    monkeypatch.setattr(mod, "SessionLocal", MagicMock())

    resultados = asyncio.run(mod.ejecutar_todas_sincronizaciones())

    assert resultados["errores"] == []
    lineas, cabeceras, historia = (
        orden.index("sync_item_transactions_incremental"),
        orden.index("sync_cabeceras_faltantes"),
        orden.index("sync_item_cost_history_incremental"),
    )
    assert lineas < cabeceras < historia
