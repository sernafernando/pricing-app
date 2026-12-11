"""A Tienda Nube payment discount line (`ventas.DESCUENTOS_SIN_COSTO`) in Ventas por fuera.

Owner 09/12: "El ítem "Descuento pago tienda nube" es un descuento, no tiene costo técnicamente, lo que hace es bajar el
valor de la factura." Like the stored metrics (#2483, owner decision 2: a no-cost service line keeps its monto in
ganancia, cost and markup "sin costo"), a discount line of a por fuera document:

- has no cost, whatever `precio_costo` a line loaded before #2483 still stores (the placeholder list cost x -1 gave a
  NEGATIVE cost);
- lowers the document's Venta and its Total Gauss by its precio, never its cost or the markup's cost, and is no unit;
- shipping takes its stored carrier cost as is (no Costo D); the other Servicios items keep the stored-cost rule;
- a real product without cost keeps the old rule: out of Total Gauss and markup (S8), never a 0 cost counted.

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
from app.services.ventas_fuera_pdf.costo_erp import recostear, restaurar
from app.services.ventas_fuera_pdf.ventas import DESCUENTOS_SIN_COSTO, VentasPdf
from tests.services.sell._schema import throwaway_schema
from tests.services.ventas_fuera_pdf._mundo import (
    DESDE_PDF as DESDE,
    HASTA_PDF as HASTA,
    STUBS,
    TABLAS,
    TRUNCATE,
    cambio,
    componente,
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
NB, OTRO, DESCUENTO, ENVIO = "7790000000101", "7790000000303", "3551", "3550"
ITEM_DESCUENTO, ITEM_ENVIO = 2954, 2953
# Lines loaded before #2483: GBP's placeholder list cost (USD 0.50) x the line's quantity.
COSTO_VIEJO, COSTO_VIEJO_ENVIO = Decimal("-750.00"), Decimal("795.75")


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
    """Invoice 1: a notebook at USD 1,000 x 1,500, a product without any cost and the Tienda Nube payment discount
    (-1). Invoice 2: the Tienda Nube shipping charge (+1), a Servicios item NOT in `DESCUENTOS_SIN_COSTO` (pending
    owner). Both GBP items carry the USD 0.50 placeholder list cost."""
    with engine.begin() as conn:
        producto(conn, 701, NB, "NOTEBOOK EJEMPLO")
        producto(conn, 703, OTRO, "OTRO EJEMPLO")
        item(conn, ITEM_DESCUENTO, DESCUENTO, descripcion="Descuento pago tienda nube", cat_id=CATEGORIA_SERVICIOS)
        item(conn, ITEM_ENVIO, ENVIO, descripcion="Envio tienda nube", cat_id=CATEGORIA_SERVICIOS)
        costo_erp(conn, 701, "1000", datetime(2026, 9, 1))
        costo_erp(conn, ITEM_DESCUENTO, "0.50", datetime(2026, 9, 1))
        costo_erp(conn, ITEM_ENVIO, "0.50", datetime(2026, 9, 1))
        cambio(conn, date(2026, 9, 4), 1500)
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
            ),
            doc(2, [linea(ENVIO, "Envio tienda nube", precio="9000", costo="795.75")], fecha=VENTA),
        ),
        None,
        "detallada.pdf",
        None,
        usuario_id=7,
    )


def _costos_viejos(engine: Engine) -> None:
    """The discount and shipping lines as #2483 left them in prod: stored with the placeholder cost."""
    with engine.begin() as conn:
        for item_id, costo in ((ITEM_DESCUENTO, COSTO_VIEJO), (ITEM_ENVIO, COSTO_VIEJO_ENVIO)):
            conn.execute(
                text("UPDATE ventas_fuera_operacion_lineas SET precio_costo = :c WHERE item_id = :i"),
                {"c": costo, "i": item_id},
            )


def test_the_discount_list_is_explicit_and_leaves_shipping_out() -> None:
    """Owner 09/12 names the discounts only: the "Descuento pago tienda nube" items and, later the same day ("el
    descuento es un descuento, no importa lo que diga"), the "Descuento cupon tienda nube" items 2956 / 4709. Shipping
    (2953, 460) has its own rule: what the carrier charges (`test_envio_costo_vpf_postgres`)."""
    assert DESCUENTOS_SIN_COSTO == (2954, 2956, 3082, 4708, 4709)


def test_the_load_stores_a_discount_line_without_cost(engine: Engine, documento: None) -> None:
    descuento = lineas(engine)[(1, 3)]

    assert descuento["item_id"] == ITEM_DESCUENTO
    assert descuento["precio_costo"] == Decimal("0.00")  # "sin costo" in this NOT NULL column, never negative
    assert lineas(engine)[(1, 1)]["precio_costo"] == Decimal("1500000.00")  # a real product keeps its cost


class TestOperacionesList:
    def test_a_discount_lowers_venta_and_total_gauss_and_has_no_cost(
        self, engine: Engine, db: Session, documento: None
    ) -> None:
        _costos_viejos(engine)

        resultado = listado.listar(db, listado.Filtros(desde=DESDE, hasta=HASTA), ver_ganancia=True)

        operacion = next(op for op in resultado.operaciones if op["numero"] == 1)
        # Venta = 1,700,000 + 5,000 - 100,000; cost = the notebook's Costo D only (1,500,000 x 1.065).
        assert operacion["venta"] == 1605000.0
        assert operacion["costo"] == 1597500.0
        # Total Gauss = (1,700,000 - 1,597,500) - 100,000; the product without cost stays out (S8).
        assert operacion["total_gauss"] == 2500.0
        assert operacion["markup"] == 0.16
        descuento = next(ln for ln in operacion["lineas"] if ln["item_id"] == ITEM_DESCUENTO)
        assert descuento["costo"] is None
        assert descuento["precio_costo"] is None
        assert descuento["precio_costo_pdf"] is None  # never the old placeholder cost as a reference
        assert descuento["total_gauss"] == -100000.0
        assert descuento["markup"] is None
        sin_costo = next(ln for ln in operacion["lineas"] if ln["codigo"] == OTRO)
        assert (sin_costo["costo"], sin_costo["total_gauss"], sin_costo["markup"]) == (0.0, None, None)

    def test_shipping_takes_its_stored_carrier_cost_as_is(self, engine: Engine, db: Session, documento: None) -> None:
        """Owner 09/12: a shipping line's cost is what the carrier charges (`test_envio_costo_vpf_postgres`): its
        stored cost, with no Costo D factor; it stays out of the discount rule."""
        _costos_viejos(engine)

        resultado = listado.listar(db, listado.Filtros(desde=DESDE, hasta=HASTA), ver_ganancia=True)

        envio = next(op for op in resultado.operaciones if op["numero"] == 2)
        assert envio["costo"] == 795.75
        assert envio["lineas"][0]["precio_costo"] == 795.75

    def test_discount_line_not_counted_in_units(self, engine: Engine, db: Session, documento: None) -> None:
        resultado = listado.listar(db, listado.Filtros(desde=DESDE, hasta=HASTA), ver_ganancia=True)

        # The notebook, the other product and the shipping line; the -1 discount is no unit.
        assert resultado.totales["unidades"] == 3.0


class TestMetricasBoard:
    def test_a_discount_line_counts_its_precio_in_total_gauss_and_no_cost(
        self, engine: Engine, db: Session, documento: None
    ) -> None:
        _costos_viejos(engine)
        lines = fuera_lines(FueraScope(), sqlite=False).subquery()

        descuento = db.execute(
            select(lines.c.tg, lines.c.mcosto, lines.c.tg_known).where(lines.c.product == ITEM_DESCUENTO)
        ).one()
        notebook = db.execute(select(lines.c.tg, lines.c.mcosto).where(lines.c.product == 701)).one()
        sin_costo = db.execute(select(lines.c.tg_known).where(lines.c.product == 703)).scalar_one()

        assert descuento == (Decimal("-100000.00"), 0, True)
        assert notebook == (Decimal("102500.00"), Decimal("1597500.00"))
        assert sin_costo is False  # a real product without cost stays out (S8)

    def test_discount_line_not_counted_in_units(self, engine: Engine, db: Session, documento: None) -> None:
        lines = fuera_lines(FueraScope(), sqlite=False).subquery()

        unidades = dict(db.execute(select(lines.c.product, lines.c.qty)).all())

        assert unidades[ITEM_DESCUENTO] == 0
        assert (unidades[701], unidades[703], unidades[ITEM_ENVIO]) == (1, 1, 1)


COMBO = "7790000000102X1"  # an invented combo of one NOTEBOOK EJEMPLO


@pytest.fixture
def con_combo(engine: Engine, db: Session) -> None:
    """One invoice with the three kinds of line at once: a combo printed at $0 above its component (owner L19, #2512
    `ventas.combo_desglosado`), the component with the price and the Tienda Nube payment discount (-1)."""
    with engine.begin() as conn:
        producto(conn, 701, NB, "NOTEBOOK EJEMPLO")
        producto(conn, 702, COMBO, "COMBO NOTEBOOK EJEMPLO")
        componente(conn, 702, 701, "1")
        item(conn, ITEM_DESCUENTO, DESCUENTO, descripcion="Descuento pago tienda nube", cat_id=CATEGORIA_SERVICIOS)
        costo_erp(conn, 701, "1000", datetime(2026, 9, 1))
        costo_erp(conn, ITEM_DESCUENTO, "0.50", datetime(2026, 9, 1))
        cambio(conn, date(2026, 9, 4), 1500)
    cargar(
        db,
        reporte(
            doc(
                3,
                [
                    linea(None, f"{COMBO} COMBO NOTEBOOK EJEMPLO", precio="0", costo="0"),
                    linea(NB, "NOTEBOOK EJEMPLO", precio="1700000"),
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


class TestDescuentoYComboEnUnDocumento:
    """The discount rule (`es_descuento`) and the $0 combo rule (`combo_desglosado`) on the same document: the combo
    is no sale at all, the discount lowers Venta and Total Gauss with no cost and no unit, the notebook is the only
    unit and the only cost."""

    def test_the_operations_list(self, engine: Engine, db: Session, con_combo: None) -> None:
        resultado = listado.listar(db, listado.Filtros(desde=DESDE, hasta=HASTA), ver_ganancia=True)

        [operacion] = resultado.operaciones
        # Venta = 1,700,000 - 100,000; cost = the notebook's Costo D only (1,500,000 x 1.065).
        assert (operacion["venta"], operacion["costo"], operacion["total_gauss"]) == (1600000.0, 1597500.0, 2500.0)
        assert resultado.totales["unidades"] == 1.0
        assert resultado.totales["lineas"] == 3  # the combo line is still listed

    def test_the_metricas_board(self, engine: Engine, db: Session, con_combo: None) -> None:
        lines = fuera_lines(FueraScope(), sqlite=False).subquery()

        filas = {p: (q, tg) for p, q, tg in db.execute(select(lines.c.product, lines.c.qty, lines.c.tg)).all()}

        assert filas == {701: (1, Decimal("102500.00")), ITEM_DESCUENTO: (0, Decimal("-100000.00"))}

    def test_sell_and_offsets_read_the_notebook_and_the_discount_never_the_combo(
        self, engine: Engine, db: Session, con_combo: None
    ) -> None:
        items = sorted(db.execute(select(VentasPdf.item_id)).scalars().all())

        assert items == sorted([701, ITEM_DESCUENTO])


class TestRepair:
    def test_the_dry_run_sets_the_old_negative_cost_to_none_and_writes_nothing(
        self, engine: Engine, db: Session, documento: None
    ) -> None:
        _costos_viejos(engine)

        cambios = recostear(db, items=DESCUENTOS_SIN_COSTO)

        assert [(c.item_id, c.antes, c.despues) for c in cambios] == [(ITEM_DESCUENTO, COSTO_VIEJO, Decimal("0"))]
        assert lineas(engine)[(1, 3)]["precio_costo"] == COSTO_VIEJO

    def test_aplicar_writes_only_the_discount_lines(self, engine: Engine, db: Session, documento: None) -> None:
        """Only the discount lines: neither the shipping line nor a product line whose stored cost
        differs from today's ERP cost."""
        _costos_viejos(engine)
        with engine.begin() as conn:
            conn.execute(text("UPDATE ventas_fuera_operacion_lineas SET precio_costo = 1400000 WHERE item_id = 701"))
        respaldos: list = []

        cambios = recostear(db, items=DESCUENTOS_SIN_COSTO, aplicar=True, respaldo=respaldos.append)

        assert [(c.item_id, c.antes, c.despues) for c in cambios] == [(ITEM_DESCUENTO, COSTO_VIEJO, Decimal("0"))]
        assert respaldos == [cambios]
        filas = lineas(engine)
        assert filas[(1, 3)]["precio_costo"] == Decimal("0.00")
        assert filas[(1, 1)]["precio_costo"] == Decimal("1400000.00")
        assert filas[(2, 1)]["precio_costo"] == COSTO_VIEJO_ENVIO

    def test_restaurar_writes_the_backup_back(self, engine: Engine, db: Session, documento: None) -> None:
        _costos_viejos(engine)
        cambios = recostear(db, items=DESCUENTOS_SIN_COSTO, aplicar=True)
        backup = [{"id": c.linea_id, "precio_costo": str(c.antes)} for c in cambios]

        assert restaurar(db, backup) == 1

        assert lineas(engine)[(1, 3)]["precio_costo"] == COSTO_VIEJO

    def test_restaurar_writes_nothing_when_a_backed_up_line_is_gone(
        self, engine: Engine, db: Session, documento: None
    ) -> None:
        descuento = lineas(engine)[(1, 3)]

        with pytest.raises(LookupError):
            restaurar(db, [{"id": descuento["id"], "precio_costo": "-750"}, {"id": 999999, "precio_costo": "1"}])

        assert lineas(engine)[(1, 3)]["precio_costo"] == Decimal("0.00")


CUPON, CUPON_10 = "3552", "3552-10"  # invented codes of the two coupon items
ITEM_CUPON, ITEM_CUPON_10 = 2956, 4709


@pytest.fixture
def con_cupon(engine: Engine, db: Session) -> None:
    """One invoice: a notebook and the two Tienda Nube coupon discount items (-1 each), both with the USD 0.50
    placeholder list cost."""
    with engine.begin() as conn:
        producto(conn, 701, NB, "NOTEBOOK EJEMPLO")
        for item_id, codigo in ((ITEM_CUPON, CUPON), (ITEM_CUPON_10, CUPON_10)):
            item(conn, item_id, codigo, descripcion="Descuento cupon tienda nube", cat_id=CATEGORIA_SERVICIOS)
            costo_erp(conn, item_id, "0.50", datetime(2026, 9, 1))
        costo_erp(conn, 701, "1000", datetime(2026, 9, 1))
        cambio(conn, date(2026, 9, 4), 1500)
    cargar(
        db,
        reporte(
            doc(
                4,
                [
                    linea(NB, "NOTEBOOK EJEMPLO", precio="1700000"),
                    linea(CUPON, "Descuento cupon tienda nube", cantidad="-1", precio="-60000", costo="-750"),
                    linea(CUPON_10, "Descuento cupon tienda nube", cantidad="-1", precio="-40000", costo="-750"),
                ],
                fecha=VENTA,
            )
        ),
        None,
        "detallada.pdf",
        None,
        usuario_id=7,
    )


class TestCuponTiendaNube:
    """Owner 09/12: "el descuento es un descuento, no importa lo que diga". The coupon discount lines (2956, 4709)
    follow the payment discount rule: no cost, no unit, they only lower Venta and Total Gauss."""

    def test_the_load_stores_the_coupon_lines_without_cost(self, engine: Engine, con_cupon: None) -> None:
        filas = lineas(engine)

        assert (filas[(4, 2)]["precio_costo"], filas[(4, 3)]["precio_costo"]) == (Decimal("0.00"), Decimal("0.00"))

    def test_the_operations_list(self, engine: Engine, db: Session, con_cupon: None) -> None:
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE ventas_fuera_operacion_lineas SET precio_costo = :c WHERE item_id IN (2956, 4709)"),
                {"c": COSTO_VIEJO},
            )

        resultado = listado.listar(db, listado.Filtros(desde=DESDE, hasta=HASTA), ver_ganancia=True)

        [operacion] = resultado.operaciones
        # Venta = 1,700,000 - 60,000 - 40,000; cost = the notebook's Costo D only (1,500,000 x 1.065).
        assert (operacion["venta"], operacion["costo"], operacion["total_gauss"]) == (1600000.0, 1597500.0, 2500.0)
        cupones = [ln for ln in operacion["lineas"] if ln["item_id"] in (ITEM_CUPON, ITEM_CUPON_10)]
        assert [(ln["costo"], ln["total_gauss"]) for ln in cupones] == [(None, -60000.0), (None, -40000.0)]
        assert resultado.totales["unidades"] == 1.0

    def test_the_metricas_board(self, engine: Engine, db: Session, con_cupon: None) -> None:
        lines = fuera_lines(FueraScope(), sqlite=False).subquery()

        filas = {
            p: (q, tg, c)
            for p, q, tg, c in db.execute(select(lines.c.product, lines.c.qty, lines.c.tg, lines.c.mcosto)).all()
        }

        assert filas[ITEM_CUPON] == (0, Decimal("-60000.00"), 0)
        assert filas[ITEM_CUPON_10] == (0, Decimal("-40000.00"), 0)
        # The invoice's totals: 1 unit (the notebook), its Costo D only, Total Gauss 102,500 - 100,000 of coupons.
        unidades = sum(q for q, _, _ in filas.values())
        total_gauss = sum(tg for _, tg, _ in filas.values())
        costo = sum(c for _, _, c in filas.values())
        assert (unidades, total_gauss, costo) == (1, Decimal("2500.00"), Decimal("1597500.00"))

    def test_the_repair_covers_the_coupon_lines(self, engine: Engine, db: Session, con_cupon: None) -> None:
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE ventas_fuera_operacion_lineas SET precio_costo = :c WHERE item_id IN (2956, 4709)"),
                {"c": COSTO_VIEJO},
            )

        cambios = recostear(db, items=DESCUENTOS_SIN_COSTO, aplicar=True)

        assert sorted((c.item_id, c.antes, c.despues) for c in cambios) == [
            (ITEM_CUPON, COSTO_VIEJO, Decimal("0")),
            (ITEM_CUPON_10, COSTO_VIEJO, Decimal("0")),
        ]
        filas = lineas(engine)
        assert (filas[(4, 2)]["precio_costo"], filas[(4, 3)]["precio_costo"]) == (Decimal("0.00"), Decimal("0.00"))
        assert filas[(4, 1)]["precio_costo"] == Decimal("1500000.00")
