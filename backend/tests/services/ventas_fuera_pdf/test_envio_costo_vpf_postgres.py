"""A Tienda Nube shipping line (`ventas.ENVIOS`: 2953 "Envio tienda nube", 460 "Gastos de Envio") in Ventas por fuera.

Owner 09/12: "el costo depende del medio, habría que definirlo en base a lo que nos cobran en el caso de cada envío".
Its `precio_costo` holds what the carrier charges us (the TN shipping resolver), so every reader takes it as is:
- no Costo D factor (x 1.065) on it, in the operations list, the Métricas board and the offsets / sell rows;
- `precio_costo` 0 is an UNKNOWN cost, as for any other line: out of Total Gauss and markup, never a cost of 0.

Real Postgres, documents built in code; every code, article and amount is INVENTED.

Incident 11/12 A1: metrics read a PDF operation only before VIVO_DESDE (2026-10-01), so this world is dated in
September (`_mundo.doc_pdf` / `reporte_pdf`)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Iterator

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.services.costo_si.lote import CATEGORIA_SERVICIOS
from app.services.ml_daily_metrics.fuera import FueraScope, fuera_lines
from app.services.ventas_fuera_pdf import listado
from app.services.ventas_fuera_pdf.carga import cargar
from app.services.ventas_fuera_pdf.ventas import ENVIOS, VENTAS_FUERA_OFFSETS_SQL, VentasPdf
from tests.services.sell._schema import throwaway_schema
from tests.services.ventas_fuera_pdf._mundo import (
    DESDE_PDF as DESDE,
    HASTA_PDF as HASTA,
    STUBS,
    TABLAS,
    TRUNCATE,
    cambio,
    costo_erp,
    doc_pdf as doc,
    item,
    linea,
    lineas,
    producto,
    reporte_pdf as reporte,
)

pytestmark = pytest.mark.postgres

VENTA = date(2026, 9, 5)
NB, ENVIO, GASTOS = "7790000000101", "3550", "0460"
ITEM_NB, ITEM_ENVIO, ITEM_GASTOS = 701, 2953, 460
# What the carrier charged for each shipment (the resolver's cost, stored in `precio_costo`).
FLETE, FLETE_GASTOS = Decimal("6000.00"), Decimal("4000.00")


@pytest.fixture
def engine() -> Iterator[Engine]:
    with throwaway_schema("vf_pdf_envios", TABLAS, STUBS) as engine:
        yield engine


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    with sessionmaker(bind=engine, autoflush=False)() as session:
        yield session
    with engine.begin() as conn:
        conn.execute(text(TRUNCATE))


@pytest.fixture
def documentos(engine: Engine, db: Session) -> None:
    """Invoice 1: a notebook (USD 1,000 x 1,500) and "Envio tienda nube" charged at 9,000. Invoice 2: the notebook and
    "Gastos de Envio" charged at 5,000. The shipping items are products too, so the offsets rows read them."""
    with engine.begin() as conn:
        producto(conn, ITEM_NB, NB, "NOTEBOOK EJEMPLO")
        for item_id, codigo, descripcion in (
            (ITEM_ENVIO, ENVIO, "Envio tienda nube"),
            (ITEM_GASTOS, GASTOS, "Gastos de Envio"),
        ):
            producto(conn, item_id, codigo, descripcion)
            item(conn, item_id, codigo, descripcion=descripcion, cat_id=CATEGORIA_SERVICIOS)
        costo_erp(conn, ITEM_NB, "1000", datetime(2026, 9, 1))
        cambio(conn, date(2026, 9, 4), 1500)
    cargar(
        db,
        reporte(
            doc(1, [linea(NB, "NOTEBOOK EJEMPLO", precio="1700000"), linea(ENVIO, "Envio tienda nube", precio="9000")]),
            doc(2, [linea(NB, "NOTEBOOK EJEMPLO", precio="1700000"), linea(GASTOS, "Gastos de Envio", precio="5000")]),
        ),
        None,
        "detallada.pdf",
        None,
        usuario_id=7,
    )


def _costo_envio(engine: Engine, item_id: int, costo: Decimal) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE ventas_fuera_operacion_lineas SET precio_costo = :c WHERE item_id = :i"),
            {"c": costo, "i": item_id},
        )


def _resueltos(engine: Engine) -> None:
    _costo_envio(engine, ITEM_ENVIO, FLETE)
    _costo_envio(engine, ITEM_GASTOS, FLETE_GASTOS)


def test_the_shipping_items_are_explicit() -> None:
    assert ENVIOS == (460, 2953)


class TestOperacionesList:
    def test_a_resolved_shipping_cost_is_taken_as_is_without_the_costo_d_factor(
        self, engine: Engine, db: Session, documentos: None
    ) -> None:
        _resueltos(engine)

        resultado = listado.listar(db, listado.Filtros(desde=DESDE, hasta=HASTA), ver_ganancia=True)

        operaciones = {op["numero"]: op for op in resultado.operaciones}
        # Cost = the notebook's Costo D (1,500,000 x 1.065) + the carrier's 6,000 (no factor).
        assert operaciones[1]["costo"] == 1603500.0
        assert operaciones[1]["total_gauss"] == 105500.0  # 1,709,000 - 1,603,500
        assert operaciones[2]["costo"] == 1601500.0
        envio = next(ln for ln in operaciones[1]["lineas"] if ln["item_id"] == ITEM_ENVIO)
        gastos = next(ln for ln in operaciones[2]["lineas"] if ln["item_id"] == ITEM_GASTOS)
        assert (envio["costo"], envio["total_gauss"]) == (6000.0, 3000.0)
        assert (gastos["costo"], gastos["total_gauss"]) == (4000.0, 1000.0)

    def test_an_unresolved_shipping_line_is_out_of_total_gauss_not_a_cost_of_0(
        self, engine: Engine, db: Session, documentos: None
    ) -> None:
        _costo_envio(engine, ITEM_ENVIO, Decimal("0"))

        resultado = listado.listar(db, listado.Filtros(desde=DESDE, hasta=HASTA), ver_ganancia=True)

        operacion = next(op for op in resultado.operaciones if op["numero"] == 1)
        # Venta keeps the shipping charge; cost and Total Gauss ignore the line (it is unknown, not free).
        assert (operacion["venta"], operacion["costo"]) == (1709000.0, 1597500.0)
        assert operacion["total_gauss"] == 102500.0
        envio = next(ln for ln in operacion["lineas"] if ln["item_id"] == ITEM_ENVIO)
        assert (envio["total_gauss"], envio["markup"]) == (None, None)


class TestMetricasBoard:
    def test_a_resolved_shipping_cost_is_taken_as_is_without_the_costo_d_factor(
        self, engine: Engine, db: Session, documentos: None
    ) -> None:
        _resueltos(engine)
        lines = fuera_lines(FueraScope(), sqlite=False).subquery()

        filas = dict(
            (p, (tg, c, known))
            for p, tg, c, known in db.execute(
                select(lines.c.product, lines.c.tg, lines.c.mcosto, lines.c.tg_known).where(
                    lines.c.product.in_((ITEM_ENVIO, ITEM_GASTOS))
                )
            ).all()
        )

        assert filas[ITEM_ENVIO] == (Decimal("3000.00"), FLETE, True)
        assert filas[ITEM_GASTOS] == (Decimal("1000.00"), FLETE_GASTOS, True)

    def test_an_unresolved_shipping_line_is_out_of_total_gauss_not_a_cost_of_0(
        self, engine: Engine, db: Session, documentos: None
    ) -> None:
        _costo_envio(engine, ITEM_ENVIO, Decimal("0"))
        lines = fuera_lines(FueraScope(), sqlite=False).subquery()

        tg, costo, known = db.execute(
            select(lines.c.tg, lines.c.mcosto, lines.c.tg_known).where(lines.c.product == ITEM_ENVIO)
        ).one()

        assert (tg, costo, known) == (0, 0, False)


class TestOffsetsYSell:
    def test_the_offsets_rows_take_the_shipping_cost_without_the_costo_d_factor(
        self, engine: Engine, db: Session, documentos: None
    ) -> None:
        _resueltos(engine)

        with engine.connect() as conn:
            costos = dict(conn.execute(text(f"SELECT item_id, costo_total FROM {VENTAS_FUERA_OFFSETS_SQL} v")).all())

        assert costos[ITEM_ENVIO] == FLETE
        assert costos[ITEM_GASTOS] == FLETE_GASTOS
        assert costos[ITEM_NB] == Decimal("1597500.00")

    def test_the_sell_rows_take_the_shipping_cost_without_the_costo_d_factor(
        self, engine: Engine, db: Session, documentos: None
    ) -> None:
        _resueltos(engine)

        costos = dict(db.execute(select(VentasPdf.item_id, VentasPdf.costo_total)).all())

        assert costos[ITEM_ENVIO] == FLETE
        assert costos[ITEM_GASTOS] == FLETE_GASTOS


def test_the_stored_lines_keep_the_carrier_cost(engine: Engine, db: Session, documentos: None) -> None:
    _resueltos(engine)

    filas = {fila["item_id"]: fila["precio_costo"] for fila in lineas(engine).values()}

    assert (filas[ITEM_ENVIO], filas[ITEM_GASTOS]) == (FLETE, FLETE_GASTOS)
