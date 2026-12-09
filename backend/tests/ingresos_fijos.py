"""A stand-in for the D3d arrivals reader (`app.services.ingresos_stock.items_con_ingreso`), whose SQL reads the ERP
movements with Postgres-only window functions (its own Postgres tests: `tests/services/test_ingresos_stock_postgres.py`).
Every list, stats, export and Publicaciones ML filter goes through `condicion_ingreso`, which calls the reader by
module name, so patching it here tells which (tipo, dias) a surface asked for and makes it answer a fixed set."""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest
from sqlalchemy import select

from app.models.producto import ProductoERP
from app.services import ingresos_stock


@dataclass
class IngresosFijos:
    nuevos: set[int] = field(default_factory=set)
    reingresos: set[int] = field(default_factory=set)
    pedidos: list[tuple[str, int]] = field(default_factory=list)

    def __call__(self, tipo: str, dias: int | None = None):
        self.pedidos.append((tipo, ingresos_stock.dias_validos(dias)))
        ids = self.nuevos if tipo == ingresos_stock.NUEVOS else self.reingresos
        return select(ProductoERP.item_id.label("item_id")).where(ProductoERP.item_id.in_(sorted(ids))).subquery()


@pytest.fixture
def ingresos_fijos(monkeypatch) -> IngresosFijos:
    fijos = IngresosFijos()
    monkeypatch.setattr(ingresos_stock, "items_con_ingreso", fijos)
    return fijos
