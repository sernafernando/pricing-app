"""Manual sale cost edits of ventas por fuera (Métricas por fuera, `ventas_fuera_ml`) and of Tienda Nube
(`ventas_tienda_nube`) need `ventas.editar_costo` and leave an `auditoria` row (who, when, the sale, old and new cost,
optional reason) in the same transaction.

Owner rule L0212-gbp-14 (handoffs/vpf-pdf-metricas-tarea.md): "manual edit (permission-gated, logged) is the only way
to change a stored cost" ... "Same for TN". The four writers of each channel: PUT /metricas/{id}/costo, PATCH
/metricas/{id} with a cost, POST /override with a cost and DELETE /override of an override holding a cost. Edits
without a cost keep needing only a login.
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
from app.api.endpoints import ventas_fuera_ml, ventas_tienda_nube
from app.core.database import get_async_db, get_db
from app.models.auditoria import Auditoria
from app.models.venta_fuera_ml_metrica import VentaFueraMLMetrica
from app.models.venta_override import VentaFueraMLOverride, VentaTiendaNubeOverride
from app.models.venta_tienda_nube_metrica import VentaTiendaNubeMetrica
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

EDITAR = "ventas.editar_costo"
BASE = "/api/ventas-fuera-ml"
IT, ITEM = 900001, 5501
STUBS = [
    "CREATE TABLE usuarios (id INTEGER PRIMARY KEY, nombre VARCHAR(255) NOT NULL)",
    "INSERT INTO usuarios VALUES (7, 'Usuaria Ejemplo')",
]


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    tablas = [
        VentaFueraMLMetrica.__table__,
        VentaFueraMLOverride.__table__,
        VentaTiendaNubeMetrica.__table__,
        VentaTiendaNubeOverride.__table__,
        Auditoria.__table__,
    ]
    with throwaway_schema("vf_costo_permiso", tablas, STUBS) as engine:
        yield engine


@pytest.fixture(autouse=True)
def _clean(engine: Engine) -> Iterator[None]:
    yield
    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE ventas_fuera_ml_metricas, ventas_fuera_ml_override, ventas_tienda_nube_metricas, "
                "ventas_tienda_nube_override, auditoria"
            )
        )


def _client(engine: Engine, permisos: set[str], usuario_id: int = 7) -> TestClient:
    app = FastAPI()
    app.include_router(ventas_fuera_ml.router, prefix="/api")
    app.include_router(ventas_tienda_nube.router, prefix="/api")
    factory = sessionmaker(bind=engine, autoflush=False)

    def db() -> Iterator:
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = db
    app.dependency_overrides[get_async_db] = db
    # Every seller's sales and their cost: whose sale (S2) and seeing the cost (S3) have their own tests; Tienda Nube's
    # dashboard and its cost (`ventas_tn.*`, tested in tests/services/metricas_ml_legacy/test_endpoints_http_postgres.py).
    vistas = {
        "ventas_fuera.ver_dashboard",
        "ventas_fuera.ver_todos_vendedores",
        "ventas_fuera.ver_costo",
        "ventas_tn.ver_dashboard",
        "ventas_tn.ver_ganancia",
    }
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=usuario_id, es_superadmin=False, _permisos_cache=permisos | vistas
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
        assert fila["tipo_accion"] == "VENTA_COSTO_EDITADO"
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


# ---------------------------------------------------------------------------------------------------------------------
# Tienda Nube: the same four writers, the same permission and audit (owner L0212-gbp-14: "Same for TN").
# ---------------------------------------------------------------------------------------------------------------------

TN = "/api/ventas-tienda-nube"
IT_TN = 700001


def _metrica_tn(engine: Engine) -> int:
    """A TN sale of 2 units for 3000 with a commission of 300 and a stored cost of 1000 per unit."""
    with engine.begin() as conn:
        return conn.execute(
            text(
                "INSERT INTO ventas_tienda_nube_metricas (it_transaction, item_id, codigo, tipo_comprobante, "
                "numero_comprobante, fecha_venta, cantidad, monto_total, comision_monto, costo_unitario, costo_total, "
                "ganancia, moneda_costo) VALUES (:it, :item, 'COD-TN', 'FAC B', '0002-00000077', '2026-10-05 12:00', "
                "2, 3000, 300, 1000, 2000, 700, 'ARS') RETURNING id"
            ),
            {"it": IT_TN, "item": ITEM},
        ).scalar_one()


def _override_tn(engine: Engine, costo: str | None) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO ventas_tienda_nube_override (it_transaction, marca, costo_unitario) VALUES (:it, 'M', :c)"
            ),
            {"it": IT_TN, "c": costo},
        )


def _costos_tn(engine: Engine) -> tuple:
    with engine.connect() as conn:
        metrica = conn.execute(
            text("SELECT costo_unitario, costo_total, ganancia FROM ventas_tienda_nube_metricas")
        ).all()
        override = conn.execute(text("SELECT costo_unitario FROM ventas_tienda_nube_override")).all()
    return [tuple(r) for r in metrica], [tuple(r) for r in override]


class TestTiendaNube:
    def test_every_cost_edit_without_the_permission_is_403_and_changes_nothing(self, engine: Engine) -> None:
        metrica_id = _metrica_tn(engine)
        _override_tn(engine, "1200")
        client = _client(engine, set())
        antes = _costos_tn(engine)

        assert client.put(f"{TN}/metricas/{metrica_id}/costo", json={"costo_unitario": 1500}).status_code == 403
        assert client.patch(f"{TN}/metricas/{metrica_id}", json={"costo_unitario": 1500}).status_code == 403
        assert client.post(f"{TN}/override", json={"it_transaction": IT_TN, "costo_unitario": 1500}).status_code == 403
        assert client.delete(f"{TN}/override/{IT_TN}").status_code == 403

        assert _costos_tn(engine) == antes
        assert _auditoria(engine) == []

    def test_edits_without_a_cost_need_editar_overrides_but_not_editar_costo(self, engine: Engine) -> None:
        # A sale's other fields are guarded by `ventas_tn.editar_overrides` (orchestrator 09/12), never by the cost's.
        metrica_id = _metrica_tn(engine)
        _override_tn(engine, None)
        client = _client(engine, {"ventas_tn.editar_overrides"})

        assert client.patch(f"{TN}/metricas/{metrica_id}", json={"marca": "Otra Marca"}).status_code == 200
        assert client.post(f"{TN}/override", json={"it_transaction": IT_TN, "marca": "Otra"}).status_code == 200
        assert client.delete(f"{TN}/override/{IT_TN}").status_code == 200
        assert _auditoria(engine) == []

    def test_put_costo_recomputes_with_the_commission_and_is_logged(self, engine: Engine) -> None:
        metrica_id = _metrica_tn(engine)

        response = _client(engine, {EDITAR}).put(
            f"{TN}/metricas/{metrica_id}/costo", json={"costo_unitario": 1200, "motivo": "Costo de importación"}
        )

        assert response.status_code == 200, response.text
        # ganancia = 3000 - 2400 - 300 (TN commission)
        assert _costos_tn(engine)[0] == [(Decimal("1200.000000"), Decimal("2400.00"), Decimal("300.00"))]
        [fila] = _auditoria(engine)
        venta = {
            "origen": "tn_metrica",
            "metrica_id": metrica_id,
            "it_transaction": IT_TN,
            "tipo_comprobante": "FAC B",
            "numero_comprobante": "0002-00000077",
        }
        assert (fila["usuario_id"], fila["item_id"], fila["tipo_accion"], fila["comentario"]) == (
            7,
            ITEM,
            "VENTA_COSTO_EDITADO",
            "Costo de importación",
        )
        assert fila["valores_anteriores"] == {"venta": venta, "costo_unitario": "1000", "costo_total": "2000"}
        assert fila["valores_nuevos"] == {"venta": venta, "costo_unitario": "1200", "costo_total": "2400"}

    def test_patch_and_override_set_and_removed_are_logged(self, engine: Engine) -> None:
        metrica_id = _metrica_tn(engine)
        client = _client(engine, {EDITAR})

        assert client.patch(f"{TN}/metricas/{metrica_id}", json={"costo_unitario": 900}).status_code == 200
        assert client.post(f"{TN}/override", json={"it_transaction": IT_TN, "costo_unitario": 1100}).status_code == 200
        assert client.delete(f"{TN}/override/{IT_TN}", params={"motivo": "Error de carga"}).status_code == 200

        parche, puesto, quitado = _auditoria(engine)
        assert (parche["valores_anteriores"]["costo_unitario"], parche["valores_nuevos"]["costo_unitario"]) == (
            "1000",
            "900",
        )
        venta = {"origen": "tn_override", "it_transaction": IT_TN}
        assert (puesto["valores_anteriores"], puesto["valores_nuevos"], puesto["item_id"]) == (
            {"venta": venta, "costo_unitario": None},
            {"venta": venta, "costo_unitario": "1100"},
            ITEM,
        )
        assert (quitado["valores_anteriores"], quitado["valores_nuevos"], quitado["comentario"]) == (
            {"venta": venta, "costo_unitario": "1100"},
            {"venta": venta, "costo_unitario": None},
            "Error de carga",
        )

    @pytest.mark.parametrize("costo", [0, -5, "abc"])
    def test_a_rejected_cost_is_422_and_leaves_the_data_unchanged(self, engine: Engine, costo) -> None:
        metrica_id = _metrica_tn(engine)
        client = _client(engine, {EDITAR})
        antes = _costos_tn(engine)

        assert client.put(f"{TN}/metricas/{metrica_id}/costo", json={"costo_unitario": costo}).status_code == 422
        assert client.patch(f"{TN}/metricas/{metrica_id}", json={"costo_unitario": costo}).status_code == 422
        assert client.post(f"{TN}/override", json={"it_transaction": IT_TN, "costo_unitario": costo}).status_code == 422

        assert _costos_tn(engine) == antes
        assert _auditoria(engine) == []
