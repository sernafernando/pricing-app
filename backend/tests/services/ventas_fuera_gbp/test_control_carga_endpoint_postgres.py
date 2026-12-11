"""`GET /ventas-fuera-pdf/cargas/{id}/control` (incident 11/12 B1): an upload's PDF documents against GBP's of its
range by document identity (no empresa): faltan, sobran (with why) and difieren. Same access as the upload history.
Invented data, the world of `test_operaciones_vivo_postgres`."""

from __future__ import annotations

from typing import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import get_current_user
from app.core.database import get_async_db, get_db
from app.routers import ventas_fuera_pdf
from tests.routers.test_ventas_fuera_pdf_cargas_postgres import SimpleUser
from tests.routers.test_ventas_fuera_pdf_postgres import SUBIR, VER
from tests.services.sell._schema import throwaway_schema
from tests.services.ventas_fuera_gbp.test_operaciones_vivo_postgres import (
    NB,
    STUBS,
    TABLAS_VIVO,
    _cargar,
    _doc,
    _run,
    sesion,
)

pytestmark = pytest.mark.postgres


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema("vf_pdf_control", TABLAS_VIVO, STUBS) as engine:
        yield engine


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    yield from sesion(engine)


def _client(engine: Engine, permisos: set[str]) -> TestClient:
    app = FastAPI()
    app.include_router(ventas_fuera_pdf.router, prefix="/api")
    factory = sessionmaker(bind=engine, autoflush=False)

    def db() -> Iterator:
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = db
    app.dependency_overrides[get_async_db] = db
    app.dependency_overrides[get_current_user] = lambda: SimpleUser(permisos)
    return TestClient(app)


def _pdf(engine: Engine, op_id: int, numero: int, *, cantidad: int = 1, empresa: str = "EMPRESA NORTE SRL") -> None:
    _run(
        engine,
        "INSERT INTO ventas_fuera_operaciones (id, carga_id, empresa, vendedor, cliente, tipo, letra, punto_venta,"
        " numero, fecha, importe, saldo, total_lineas, recargo_financiero) VALUES (:i, 1, :e, 'Carla Ejempl',"
        " 'Cliente Ejemplo SA', 'Fc', 'A', 3, :n, '2026-10-05', 121000, 0, 100000, 0)",
        i=op_id,
        e=empresa,
        n=numero,
    )
    _run(
        engine,
        "INSERT INTO ventas_fuera_operacion_lineas (operacion_id, renglon, articulo, cantidad, moneda, precio,"
        " precio_costo, precio_costo_pp, item_id) VALUES (:i, 1, 'Notebook', :q, 'ARS', 100000, 0, 0, :nb)",
        i=op_id,
        q=cantidad,
        nb=NB,
    )


def test_the_control_lists_missing_extra_and_mismatched_documents(engine: Engine, db: Session) -> None:
    """The upload is labelled another empresa: identity has no empresa, so its matching document still matches."""
    for numero in (8100, 8101, 8102):
        _doc(engine, [{"item": NB}], numero=numero)
    _cargar(db)
    _run(
        engine,
        "INSERT INTO ventas_fuera_pdf_cargas (id, empresa, desde, hasta, documentos, reemplazados, avisos)"
        " VALUES (1, 'EMPRESA NORTE SRL', '2026-10-01', '2026-10-31', 3, 0, '[]')",
    )
    _pdf(engine, 81, 8100)  # matches
    _pdf(engine, 82, 8101, cantidad=2)  # differs in units
    _pdf(engine, 83, 8199)  # not in GBP; 8102 is missing from the PDF

    respuesta = _client(engine, {SUBIR}).get("/api/ventas-fuera-pdf/cargas/1/control")

    assert respuesta.status_code == 200, respuesta.text
    body = respuesta.json()
    assert (body["coinciden"], body["empresa"]) == (1, "EMPRESA NORTE SRL")
    assert [d["documento"] for d in body["faltan"]] == ["Fc A 0003-00008102"]
    assert [(d["documento"], d["motivo"]) for d in body["sobran"]] == [("Fc A 0003-00008199", "no está en GBP")]
    [difiere] = body["difieren"]
    assert (difiere["documento"], [x["motivo"] for x in difiere["diferencias"]]) == (
        "Fc A 0003-00008101",
        ["unidades distintas"],
    )
    assert body["por_mes"] == [{"mes": "2026-10", "coinciden": 1, "difieren": 1, "sobran": 1, "faltan": 1}]


def test_the_control_of_an_unknown_upload_is_404_and_needs_the_history_access(engine: Engine, db: Session) -> None:
    assert _client(engine, {SUBIR}).get("/api/ventas-fuera-pdf/cargas/999/control").status_code == 404
    assert _client(engine, {VER}).get("/api/ventas-fuera-pdf/cargas/999/control").status_code == 403
