"""
Regression: the nightly backfill (`agregar_metricas_ml_local`) must persist
`mlp_official_store_id` in `ml_ventas_metricas`, exactly like the incremental job.

Incident (2026-12): ~7-9% of ML operations (all sold after 21:00, when the
incremental/diario crons are off) were inserted by the 05:00 backfill with
`mlp_official_store_id = NULL`, because `_local` neither selected the column
nor put it in the persisted dict.

These tests need no database: the SQL is captured through a fake session and
`process_and_insert` runs against a mocked session.
"""

from __future__ import annotations

import inspect
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

import app.scripts.agregar_metricas_ml_incremental as incremental
import app.scripts.agregar_metricas_ml_local as local

STORE_ID = 57997


def _capture_sql(module: Any) -> str:
    """Run `calcular_metricas_locales` against a fake session and return the SQL text."""
    db = MagicMock()
    db.execute.return_value.fetchall.return_value = []
    module.calcular_metricas_locales(db, date(2026, 12, 1), date(2026, 12, 2))
    return str(db.execute.call_args.args[0])


def _row(official_store_id: int | None) -> SimpleNamespace:
    """Minimal fake result row with every attribute `process_and_insert` reads."""
    return SimpleNamespace(
        id_operacion=1001,
        ml_id=2000001,
        pack_id=None,
        item_id=123,
        codigo="COD-1",
        descripcion="Producto",
        marca="Marca",
        categoria="Cat",
        subcategoria="Sub",
        fecha_venta=datetime(2026, 12, 20, 22, 30),
        cantidad=1,
        monto_unitario=1000,
        monto_total=1000,
        costo_sin_iva=500,
        tipo_logistica="self_service",
        mlp_id=777,
        mlp_official_store_id=official_store_id,
        pricelist_id=4,
        comision_base_porcentaje=13,
    )


_METRICAS = {
    "costo_total_sin_iva": 500,
    "comision_ml": 130,
    "costo_envio": 0,
    "monto_limpio": 870,
    "ganancia": 370,
    "markup_porcentaje": 74,
    "offset_flex": 0,
}


def _run_process_and_insert(monkeypatch: pytest.MonkeyPatch, row: SimpleNamespace) -> Any:
    """Run `local.process_and_insert` for one row and return the persisted MLVentaMetrica."""
    monkeypatch.setattr(local, "con_costo_guardado", lambda r, existente: r)
    monkeypatch.setattr(local, "calcular_metricas_adicionales", lambda r, n, d: dict(_METRICAS))
    monkeypatch.setattr(local, "crear_notificacion_markup_bajo", lambda *a, **k: False)
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None  # no existing metric -> insert
    local.process_and_insert(db, [row])
    db.add.assert_called_once()
    return db.add.call_args.args[0]


class TestLocalPersistsOfficialStore:
    def test_select_includes_official_store(self) -> None:
        """The backfill SELECT must read the store from the published item."""
        assert "tmlip.mlp_official_store_id" in _capture_sql(local)

    def test_process_and_insert_persists_store(self, monkeypatch: pytest.MonkeyPatch) -> None:
        metrica = _run_process_and_insert(monkeypatch, _row(STORE_ID))
        assert metrica.mlp_official_store_id == STORE_ID

    def test_process_and_insert_keeps_mla_id_and_amounts(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Previous behavior untouched: mla_id still stores the internal mlp_id."""
        metrica = _run_process_and_insert(monkeypatch, _row(STORE_ID))
        assert metrica.mla_id == "777"
        assert metrica.monto_total == Decimal("1000")

    def test_process_and_insert_store_none_stays_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A publication without store (normal ML listing) is persisted as NULL."""
        metrica = _run_process_and_insert(monkeypatch, _row(None))
        assert metrica.mlp_official_store_id is None


class TestLocalAndIncrementalParity:
    """Guard against the two writers of ml_ventas_metricas diverging again."""

    def test_both_scripts_select_official_store(self) -> None:
        assert "tmlip.mlp_official_store_id" in _capture_sql(incremental)
        assert "tmlip.mlp_official_store_id" in _capture_sql(local)

    def test_both_scripts_persist_official_store(self) -> None:
        for module in (incremental, local):
            assert '"mlp_official_store_id"' in inspect.getsource(module.process_and_insert), module.__name__
