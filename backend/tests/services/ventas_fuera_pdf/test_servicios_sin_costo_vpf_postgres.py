"""A GBP Servicios line (Tienda Nube discount or shipping, `costo_si.lote.sql_es_servicio`) in Ventas por fuera.

Owner 09/12: "El ítem "Descuento pago tienda nube" es un descuento, no tiene costo técnicamente, lo que hace es bajar el
valor de la factura." Like the stored metrics (#2483, owner decision 2: a no-cost service line keeps its monto in
ganancia, cost and markup "sin costo"), a Servicios line of a por fuera document:

- has no cost, whatever `precio_costo` a line loaded before #2483 still stores (the placeholder list cost x -1 gave a
  NEGATIVE cost);
- lowers the document's Venta and its Total Gauss by its precio, never its cost or the markup's cost;
- a real product without cost keeps the old rule: out of Total Gauss and markup (S8), never a 0 cost counted.

Real Postgres, documents built in code; every code, article and amount is INVENTED.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Iterator

import pytest
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.services.costo_si.lote import CATEGORIA_SERVICIOS
from app.services.ml_daily_metrics.fuera import FueraScope, fuera_lines
from app.services.ventas_fuera_pdf import listado
from app.services.ventas_fuera_pdf.carga import cargar
from app.services.ventas_fuera_pdf.costo_erp import items_servicios, recostear
from tests.services.sell._schema import throwaway_schema
from tests.services.ventas_fuera_pdf._mundo import (
    DESDE,
    HASTA,
    STUBS,
    TABLAS,
    TRUNCATE,
    cambio,
    costo_erp,
    doc,
    item,
    linea,
    lineas,
    producto,
    reporte,
)

pytestmark = pytest.mark.postgres

VENTA = date(2026, 10, 5)
NB, OTRO, DESCUENTO = "7790000000101", "7790000000303", "3551"
ITEM_DESCUENTO = 2954
# A line loaded before #2483: GBP's placeholder list cost (USD 0.50) x the discount's -1.
COSTO_VIEJO = Decimal("-750.00")


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema("vf_pdf_servicios", TABLAS, STUBS) as engine:
        yield engine


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    with sessionmaker(bind=engine, autoflush=False)() as session:
        yield session
    with engine.begin() as conn:
        conn.execute(text(TRUNCATE))


@pytest.fixture
def documento(engine: Engine, db: Session) -> None:
    """One invoice: a notebook at USD 1,000 x 1,500, a product without any cost and the Tienda Nube payment discount
    (-1), whose GBP item carries the USD 0.50 placeholder list cost."""
    with engine.begin() as conn:
        producto(conn, 701, NB, "NOTEBOOK EJEMPLO")
        producto(conn, 703, OTRO, "OTRO EJEMPLO")
        item(conn, ITEM_DESCUENTO, DESCUENTO, descripcion="Descuento pago tienda nube", cat_id=CATEGORIA_SERVICIOS)
        costo_erp(conn, 701, "1000", datetime(2026, 10, 1))
        costo_erp(conn, ITEM_DESCUENTO, "0.50", datetime(2026, 10, 1))
        cambio(conn, date(2026, 10, 4), 1500)
    cargar(
        db,
        reporte(
            doc(
                1,
                [
                    linea(NB, "NOTEBOOK EJEMPLO", precio="1700000"),
                    linea(OTRO, "OTRO EJEMPLO", precio="5000"),
                    linea(DESCUENTO, "Descuento pago tienda nube", cantidad="-1", precio="-100000", costo="-750"),
                ],
                fecha=VENTA,
            )
        ),
        None,
        "detallada.pdf",
        None,
        usuario_id=7,
    )


def _costo_viejo(engine: Engine) -> None:
    """The discount line as #2483 left it in prod: stored with the negative placeholder cost."""
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE ventas_fuera_operacion_lineas SET precio_costo = :c WHERE item_id = :i"),
            {"c": COSTO_VIEJO, "i": ITEM_DESCUENTO},
        )


def test_the_load_stores_a_discount_line_without_cost(engine: Engine, documento: None) -> None:
    descuento = lineas(engine)[(1, 3)]

    assert descuento["item_id"] == ITEM_DESCUENTO
    assert descuento["precio_costo"] == Decimal("0.00")  # "sin costo" in this NOT NULL column, never negative
    assert lineas(engine)[(1, 1)]["precio_costo"] == Decimal("1500000.00")  # a real product keeps its cost


class TestOperacionesList:
    def test_a_discount_lowers_venta_and_total_gauss_and_has_no_cost(
        self, engine: Engine, db: Session, documento: None
    ) -> None:
        _costo_viejo(engine)

        resultado = listado.listar(db, listado.Filtros(desde=DESDE, hasta=HASTA), ver_ganancia=True)

        (operacion,) = resultado.operaciones
        # Venta = 1,700,000 + 5,000 - 100,000; cost = the notebook's Costo D only (1,500,000 x 1.065).
        assert operacion["venta"] == 1605000.0
        assert operacion["costo"] == 1597500.0
        # Total Gauss = (1,700,000 - 1,597,500) - 100,000; the product without cost stays out (S8).
        assert operacion["total_gauss"] == 2500.0
        assert operacion["markup"] == 0.16
        assert (resultado.totales["costo"], resultado.totales["total_gauss"]) == (1597500.0, 2500.0)
        descuento = next(ln for ln in operacion["lineas"] if ln["item_id"] == ITEM_DESCUENTO)
        assert descuento["costo"] is None
        assert descuento["precio_costo"] is None
        assert descuento["total_gauss"] == -100000.0
        assert descuento["markup"] is None
        sin_costo = next(ln for ln in operacion["lineas"] if ln["codigo"] == OTRO)
        assert (sin_costo["costo"], sin_costo["total_gauss"], sin_costo["markup"]) == (0.0, None, None)


class TestMetricasBoard:
    def test_a_discount_line_counts_its_precio_in_total_gauss_and_no_cost(
        self, engine: Engine, db: Session, documento: None
    ) -> None:
        _costo_viejo(engine)
        lines = fuera_lines(FueraScope(), sqlite=False).subquery()

        tg, mcosto, conocidas = db.execute(
            select(func.sum(lines.c.tg), func.sum(lines.c.mcosto), func.count().filter(lines.c.tg_known))
        ).one()

        assert (tg, mcosto) == (Decimal("2500.00"), Decimal("1597500.00"))
        assert conocidas == 2  # the notebook and the discount; never the product without cost
        descuento = db.execute(select(lines.c.tg, lines.c.mcosto).where(lines.c.product == ITEM_DESCUENTO)).one()
        assert descuento == (Decimal("-100000.00"), 0)


class TestRepair:
    def test_items_servicios_lists_only_category_67(self, engine: Engine, db: Session, documento: None) -> None:
        assert items_servicios(db) == [ITEM_DESCUENTO]

    def test_the_recompute_of_service_items_sets_the_old_negative_cost_to_none(
        self, engine: Engine, db: Session, documento: None
    ) -> None:
        _costo_viejo(engine)

        cambios = recostear(db, items=items_servicios(db))

        assert [(c.item_id, c.antes, c.despues) for c in cambios] == [(ITEM_DESCUENTO, COSTO_VIEJO, Decimal("0"))]
        assert lineas(engine)[(1, 3)]["precio_costo"] == COSTO_VIEJO  # a dry run writes nothing
