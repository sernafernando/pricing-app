"""Manual sale cost edits of ventas por fuera (Métricas por fuera, `ventas_fuera_ml`) need `ventas_fuera.editar_costo`
and leave an `auditoria` row (who, when, the sale, old and new cost, optional reason) in the same transaction.

Owner rule L0212-gbp-14 (handoffs/vpf-pdf-metricas-tarea.md): "manual edit (permission-gated, logged) is the only way
to change a stored cost". The four writers: PUT /metricas/{id}/costo, PATCH /metricas/{id} with a cost, POST /override
with a cost and DELETE /override of an override holding a cost. Edits without a cost keep needing only a login.
Real Postgres, throwaway schema. Every name, code and amount is INVENTED.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.api.deps import get_current_user
from app.api.endpoints import ventas_fuera_ml
from app.core.database import get_async_db, get_db
from app.models.auditoria import Auditoria
from app.models.venta_fuera_ml_metrica import VentaFueraMLMetrica
from app.models.venta_override import VentaFueraMLOverride
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

EDITAR = "ventas_fuera.editar_costo"
BASE = "/api/ventas-fuera-ml"
IT, ITEM = 900001, 5501
STUBS = [
    "CREATE TABLE usuarios (id INTEGER PRIMARY KEY, nombre VARCHAR(255) NOT NULL)",
    "INSERT INTO usuarios VALUES (7, 'Usuaria Ejemplo')",
]


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    tablas = [VentaFueraMLMetrica.__table__, VentaFueraMLOverride.__table__, Auditoria.__table__]
    with throwaway_schema("vf_costo_permiso", tablas, STUBS) as engine:
        yield engine


@pytest.fixture(autouse=True)
def _clean(engine: Engine) -> Iterator[None]:
    yield
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE ventas_fuera_ml_metricas, ventas_fuera_ml_override, auditoria"))


def _client(engine: Engine, permisos: set[str], usuario_id: int = 7) -> TestClient:
    app = FastAPI()
    app.include_router(ventas_fuera_ml.router, prefix="/api")
    factory = sessionmaker(bind=engine, autoflush=False)

    def db() -> Iterator:
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = db
    app.dependency_overrides[get_async_db] = db
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=usuario_id, es_superadmin=False, _permisos_cache=permisos
    )
    return TestClient(app)


def _metrica(engine: Engine) -> int:
    """A sale of 2 units for 3000 with a stored cost of 1000 per unit."""
    with engine.begin() as conn:
        return conn.execute(
            text(
                "INSERT INTO ventas_fuera_ml_metricas (it_transaction, item_id, codigo, marca, tipo_comprobante, "
                "numero_comprobante, fecha_venta, cantidad, monto_total, costo_unitario, costo_total, ganancia, "
                "moneda_costo) VALUES (:it, :item, 'COD-1', 'Marca Ejemplo', 'FAC A', '0001-00000042', "
                "'2026-10-05 12:00', 2, 3000, 1000, 2000, 1000, 'ARS') RETURNING id"
            ),
            {"it": IT, "item": ITEM},
        ).scalar_one()


def _override(engine: Engine, costo: str | None) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO ventas_fuera_ml_override (it_transaction, marca, costo_unitario) VALUES (:it, 'M', :c)"),
            {"it": IT, "c": costo},
        )


def _costos(engine: Engine) -> tuple:
    with engine.connect() as conn:
        metrica = conn.execute(text("SELECT costo_unitario, costo_total, ganancia FROM ventas_fuera_ml_metricas")).all()
        override = conn.execute(text("SELECT costo_unitario FROM ventas_fuera_ml_override")).all()
    return [tuple(r) for r in metrica], [tuple(r) for r in override]


def _auditoria(engine: Engine) -> list[dict]:
    with engine.connect() as conn:
        return [
            dict(r._mapping)
            for r in conn.execute(
                text(
                    "SELECT usuario_id, item_id, tipo_accion, valores_anteriores, valores_nuevos, comentario, fecha "
                    "FROM auditoria ORDER BY id"
                )
            )
        ]


VENTA_METRICA = {
    "origen": "metrica",
    "it_transaction": IT,
    "tipo_comprobante": "FAC A",
    "numero_comprobante": "0001-00000042",
}


class TestPermiso:
    def test_every_cost_edit_without_the_permission_is_403_and_changes_nothing(self, engine: Engine) -> None:
        metrica_id = _metrica(engine)
        _override(engine, "1200")
        client = _client(engine, set())
        antes = _costos(engine)

        assert client.put(f"{BASE}/metricas/{metrica_id}/costo", json={"costo_unitario": 1500}).status_code == 403
        assert client.patch(f"{BASE}/metricas/{metrica_id}", json={"costo_unitario": 1500}).status_code == 403
        assert client.post(f"{BASE}/override", json={"it_transaction": IT, "costo_unitario": 1500}).status_code == 403
        assert client.delete(f"{BASE}/override/{IT}").status_code == 403

        assert _costos(engine) == antes
        assert _auditoria(engine) == []

    def test_edits_without_a_cost_keep_needing_only_a_login(self, engine: Engine) -> None:
        metrica_id = _metrica(engine)
        _override(engine, None)
        client = _client(engine, set())

        assert client.patch(f"{BASE}/metricas/{metrica_id}", json={"marca": "Otra Marca"}).status_code == 200
        assert client.post(f"{BASE}/override", json={"it_transaction": IT, "marca": "Otra"}).status_code == 200
        assert client.delete(f"{BASE}/override/{IT}").status_code == 200
        assert _auditoria(engine) == []


class TestAuditoria:
    def test_put_costo_writes_who_when_the_sale_old_and_new_cost_and_the_reason(self, engine: Engine) -> None:
        metrica_id = _metrica(engine)

        response = _client(engine, {EDITAR}).put(
            f"{BASE}/metricas/{metrica_id}/costo", json={"costo_unitario": 1500, "motivo": "Factura de compra 123"}
        )

        assert response.status_code == 200, response.text
        assert _costos(engine)[0] == [(Decimal("1500.000000"), Decimal("3000.00"), Decimal("0.00"))]
        [fila] = _auditoria(engine)
        venta = {**VENTA_METRICA, "metrica_id": metrica_id}
        assert fila["usuario_id"] == 7
        assert fila["item_id"] == ITEM
        assert fila["tipo_accion"] == "VENTAS_FUERA_COSTO_EDITADO"
        assert fila["valores_anteriores"] == {"venta": venta, "costo_unitario": "1000", "costo_total": "2000"}
        assert fila["valores_nuevos"] == {"venta": venta, "costo_unitario": "1500", "costo_total": "3000"}
        assert fila["comentario"] == "Factura de compra 123"
        assert isinstance(fila["fecha"], datetime)

    def test_patch_with_a_cost_is_logged_without_a_reason(self, engine: Engine) -> None:
        metrica_id = _metrica(engine)

        response = _client(engine, {EDITAR}).patch(f"{BASE}/metricas/{metrica_id}", json={"costo_unitario": 800})

        assert response.status_code == 200, response.text
        [fila] = _auditoria(engine)
        assert (fila["valores_anteriores"]["costo_unitario"], fila["valores_nuevos"]["costo_unitario"]) == (
            "1000",
            "800",
        )
        assert fila["comentario"] is None

    def test_override_set_and_removed_are_logged(self, engine: Engine) -> None:
        _metrica(engine)
        client = _client(engine, {EDITAR})

        assert client.post(f"{BASE}/override", json={"it_transaction": IT, "costo_unitario": 1100}).status_code == 200
        assert client.delete(f"{BASE}/override/{IT}", params={"motivo": "Error de carga"}).status_code == 200

        venta = {"origen": "override", "it_transaction": IT}
        puesto, quitado = _auditoria(engine)
        assert (puesto["valores_anteriores"], puesto["valores_nuevos"]) == (
            {"venta": venta, "costo_unitario": None},
            {"venta": venta, "costo_unitario": "1100"},
        )
        assert puesto["item_id"] == ITEM
        assert (quitado["valores_anteriores"], quitado["valores_nuevos"], quitado["comentario"]) == (
            {"venta": venta, "costo_unitario": "1100"},
            {"venta": venta, "costo_unitario": None},
            "Error de carga",
        )

    def test_the_audit_row_shares_the_transaction_of_the_change(self, engine: Engine) -> None:
        """A user the audit row cannot reference (no such usuario): the audit insert fails, so the cost is not
        changed either."""
        metrica_id = _metrica(engine)
        antes = _costos(engine)

        with pytest.raises(IntegrityError):
            _client(engine, {EDITAR}, usuario_id=999).put(
                f"{BASE}/metricas/{metrica_id}/costo", json={"costo_unitario": 1500}
            )

        assert _costos(engine) == antes


class TestEntradaRechazada:
    @pytest.mark.parametrize("costo", [0, -5, "abc", None])
    def test_a_rejected_cost_is_422_and_leaves_the_data_unchanged(self, engine: Engine, costo) -> None:
        metrica_id = _metrica(engine)
        client = _client(engine, {EDITAR})
        antes = _costos(engine)

        assert client.put(f"{BASE}/metricas/{metrica_id}/costo", json={"costo_unitario": costo}).status_code == 422
        if costo is not None:
            assert client.patch(f"{BASE}/metricas/{metrica_id}", json={"costo_unitario": costo}).status_code == 422
            override = {"it_transaction": IT, "costo_unitario": costo}
            assert client.post(f"{BASE}/override", json=override).status_code == 422

        assert _costos(engine) == antes
        assert _auditoria(engine) == []

    def test_a_reason_over_500_characters_is_422(self, engine: Engine) -> None:
        metrica_id = _metrica(engine)

        response = _client(engine, {EDITAR}).put(
            f"{BASE}/metricas/{metrica_id}/costo", json={"costo_unitario": 1500, "motivo": "x" * 501}
        )

        assert response.status_code == 422
        assert _auditoria(engine) == []
