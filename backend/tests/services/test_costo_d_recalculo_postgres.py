"""A changed Costo D % (owner 11/12: "hace meses no es 1.065", so past dates are allowed) queues the recomputation of
what is stored with the old factor over the dates whose factor moved (`app.services.costo_d_recalculo`): the ventas
por fuera lines in `sell_dirty`, and the products of the stored ventas fuera ML / Tienda Nube metrics in
`costo_d_dirty` from the first changed date: only their Costo D re-cost, never a costo SI recompute or its other
follow-ups (`costo_si_dirty` stays empty). A version that does not change the factor queues nothing. Real Postgres; the admin endpoints are called directly; every name and amount is INVENTED."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Iterator

import pytest
from fastapi import HTTPException
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.api.endpoints import configuracion
from app.models.costo_d_dirty import CostoDDirty, CostoDGrupoDirty
from app.models.costo_si import CostoSiDirty
from app.models.offset_ganancia import OffsetGanancia
from app.models.offset_grupo import OffsetGrupo
from app.models.pricing_constants import PricingConstants
from app.models.producto import ProductoERP
from app.models.sell_dirty import SellDirty
from app.models.venta_fuera_pdf import VentaFueraOperacion, VentaFueraOperacionLinea, VentaFueraPdfCarga
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

_STUBS = [
    "CREATE TABLE usuarios (id INTEGER PRIMARY KEY)",
    "INSERT INTO usuarios VALUES (7)",
    # Only the columns the recompute reads.
    "CREATE TABLE ventas_tienda_nube_metricas (id SERIAL PRIMARY KEY, item_id INTEGER, fecha_venta TIMESTAMPTZ)",
    "CREATE TABLE ventas_fuera_ml_metricas (id SERIAL PRIMARY KEY, item_id INTEGER, fecha_venta TIMESTAMPTZ)",
]
_TABLAS = [
    PricingConstants.__table__,
    VentaFueraPdfCarga.__table__,
    VentaFueraOperacion.__table__,
    VentaFueraOperacionLinea.__table__,
    SellDirty.__table__,
    CostoSiDirty.__table__,
    CostoDDirty.__table__,
    CostoDGrupoDirty.__table__,
    # the offset groups a change rebuilds (none here: `test_offset_grupo_recalcular_pdf_postgres`)
    ProductoERP.__table__,
    OffsetGrupo.__table__,
    OffsetGanancia.__table__,
]
ADMIN = SimpleNamespace(id=7)
CUERPO = dict(
    monto_tier1=15000,
    monto_tier2=24000,
    monto_tier3=33000,
    comision_tier1=1095,
    comision_tier2=2190,
    comision_tier3=2628,
    varios_porcentaje=6.5,
    grupo_comision_default=1,
    markup_adicional_cuotas=4,
)
JULIO, SETIEMBRE, NOVIEMBRE = date(2026, 7, 10), date(2026, 9, 15), date(2026, 11, 20)


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema("costo_d_recalculo", _TABLAS, _STUBS) as engine:
        yield engine


@pytest.fixture()
def db(engine: Engine) -> Iterator[Session]:
    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE pricing_constants, ventas_fuera_operacion_lineas, ventas_fuera_operaciones, "
                "ventas_fuera_pdf_cargas, sell_dirty, costo_si_dirty, costo_d_dirty, costo_d_grupos_dirty, ventas_tienda_nube_metricas, "
                "ventas_fuera_ml_metricas RESTART IDENTITY CASCADE"
            )
        )
    session = Session(bind=engine)
    session.add(PricingConstants(**CUERPO, fecha_desde=date(2026, 1, 1), costo_d_porcentaje=Decimal("6.5")))
    for numero, (fecha, item_id) in enumerate(((JULIO, 501), (SETIEMBRE, 502), (NOVIEMBRE, 503)), start=1):
        _doc(session, numero, fecha, item_id)
    _doc(session, 9, SETIEMBRE, None)  # a line "sin producto" is never a sale
    session.execute(
        text(
            "INSERT INTO ventas_tienda_nube_metricas (item_id, fecha_venta) VALUES "
            "(601, '2026-07-10 12:00-03'), (602, '2026-09-15 12:00-03')"
        )
    )
    session.execute(
        text(
            "INSERT INTO ventas_fuera_ml_metricas (item_id, fecha_venta) VALUES "
            "(701, '2026-08-01 12:00-03'), (702, '2026-11-20 12:00-03')"
        )
    )
    session.commit()
    yield session
    session.close()


def _doc(db: Session, numero: int, fecha: date, item_id) -> None:
    carga = VentaFueraPdfCarga(
        empresa="EMPRESA EJEMPLO", vendedor=None, desde=fecha, hasta=fecha, documentos=1, reemplazados=0, avisos=[]
    )
    db.add(carga)
    db.flush()
    op = VentaFueraOperacion(
        carga_id=carga.id,
        empresa="EMPRESA EJEMPLO",
        vendedor="VENDEDOR EJEMPLO",
        cliente="CLIENTE EJEMPLO",
        tipo="Fc",
        letra="A",
        punto_venta=9,
        numero=numero,
        fecha=fecha,
        condicion_venta="01-Contado",
        importe=Decimal("1000"),
        saldo=Decimal("0"),
        total_lineas=Decimal("1000"),
        recargo_financiero=Decimal("0"),
    )
    db.add(op)
    db.flush()
    db.add(
        VentaFueraOperacionLinea(
            operacion_id=op.id,
            renglon=1,
            codigo=None,
            item_id=item_id,
            articulo="Articulo Ejemplo",
            cantidad=Decimal("1"),
            moneda="ARS",
            precio=Decimal("1000"),
            precio_costo=Decimal("800"),
            precio_costo_pp=Decimal("800"),
        )
    )
    db.flush()


def _encolado(db: Session) -> tuple:
    lineas = db.execute(text("SELECT d.item_id FROM sell_dirty d WHERE d.canal = 'fuera' ORDER BY d.item_id")).scalars()
    productos = db.execute(text("SELECT item_id, desde FROM costo_d_dirty ORDER BY item_id")).all()
    # never a costo SI recompute with all its follow-ups: only the Costo D re-cost
    assert db.execute(text("SELECT count(*) FROM costo_si_dirty")).scalar() == 0
    return list(lineas), [tuple(p) for p in productos]


def test_a_new_percentage_from_a_past_date_queues_everything_stored_from_that_date(db: Session) -> None:
    respuesta = configuracion.crear_pricing_constants(
        configuracion.PricingConstantsCreate(**CUERPO, costo_d_porcentaje=8, fecha_desde=date(2026, 8, 1)),
        db,
        ADMIN,
    )

    lineas, productos = _encolado(db)
    assert lineas == [502, 503]
    assert productos == [(602, date(2026, 8, 1)), (701, date(2026, 8, 1)), (702, date(2026, 8, 1))]
    assert respuesta["recalculando"] == {"lineas_fuera": 2, "productos_metricas": 3, "grupos_offsets": 0}


def test_a_new_version_with_the_same_percentage_queues_nothing(db: Session) -> None:
    respuesta = configuracion.crear_pricing_constants(
        configuracion.PricingConstantsCreate(**CUERPO, costo_d_porcentaje=6.5, fecha_desde=date(2026, 8, 1)),
        db,
        ADMIN,
    )

    assert _encolado(db) == ([], [])
    assert respuesta["recalculando"] is None


def test_editing_the_percentage_of_a_closed_version_queues_only_its_window(db: Session) -> None:
    configuracion.crear_pricing_constants(
        configuracion.PricingConstantsCreate(**CUERPO, costo_d_porcentaje=6.5, fecha_desde=date(2026, 10, 1)),
        db,
        ADMIN,
    )
    cerrada = db.query(PricingConstants).filter(PricingConstants.fecha_desde == date(2026, 1, 1)).one()

    configuracion.actualizar_pricing_constants(
        cerrada.id,
        configuracion.PricingConstantsCreate(**CUERPO, costo_d_porcentaje=7, fecha_desde=date(2026, 1, 1)),
        db,
        ADMIN,
    )

    # 2026-01-01 .. 2026-10-01: July and September, not November.
    lineas, productos = _encolado(db)
    assert lineas == [501, 502]
    assert [p[0] for p in productos] == [601, 602, 701]
    assert {p[1] for p in productos} == {date(2026, 1, 1)}


def test_deleting_the_current_version_queues_its_window_back_to_the_previous_percentage(db: Session) -> None:
    configuracion.crear_pricing_constants(
        configuracion.PricingConstantsCreate(**CUERPO, costo_d_porcentaje=8, fecha_desde=date(2026, 11, 1)),
        db,
        ADMIN,
    )
    db.execute(text("TRUNCATE sell_dirty, costo_d_dirty"))
    db.commit()
    vigente = db.query(PricingConstants).filter(PricingConstants.fecha_desde == date(2026, 11, 1)).one()

    configuracion.eliminar_pricing_constants(vigente.id, db, ADMIN)

    lineas, productos = _encolado(db)
    assert lineas == [503]
    assert productos == [(702, date(2026, 11, 1))]


def test_deleting_a_closed_version_queues_its_window_now_at_the_default(db: Session) -> None:
    for porcentaje, desde in ((8, date(2026, 8, 1)), (6.5, date(2026, 10, 1))):
        configuracion.crear_pricing_constants(
            configuracion.PricingConstantsCreate(**CUERPO, costo_d_porcentaje=porcentaje, fecha_desde=desde),
            db,
            ADMIN,
        )
    db.execute(text("TRUNCATE sell_dirty, costo_d_dirty"))
    db.commit()
    cerrada = db.query(PricingConstants).filter(PricingConstants.fecha_desde == date(2026, 8, 1)).one()

    configuracion.eliminar_pricing_constants(cerrada.id, db, ADMIN)

    # 2026-08-01 .. 2026-10-01 back to 6.5%: September's line, the August and September metrics.
    lineas, productos = _encolado(db)
    assert lineas == [502]
    assert productos == [(602, date(2026, 8, 1)), (701, date(2026, 8, 1))]


def test_a_product_queued_again_keeps_its_earliest_date(db: Session) -> None:
    for porcentaje, desde in ((8, date(2026, 8, 1)), (7, date(2026, 10, 1))):
        configuracion.crear_pricing_constants(
            configuracion.PricingConstantsCreate(**CUERPO, costo_d_porcentaje=porcentaje, fecha_desde=desde),
            db,
            ADMIN,
            aplicar_a_posteriores=None,
        )

    # November's 702 was queued from August first, then from October: August stays
    _lineas, productos = _encolado(db)
    assert productos == [(602, date(2026, 8, 1)), (701, date(2026, 8, 1)), (702, date(2026, 8, 1))]


def test_a_gap_at_the_default_inside_the_new_window_is_queued_even_when_its_first_day_had_the_new_factor(
    db: Session,
) -> None:
    """January at 8% closed on March 1st, nothing until September (the default 6.5% in between), September at 8%.
    A new 8% from February only until September changes the gap's days: they are queued."""
    enero = db.query(PricingConstants).one()
    enero.costo_d_porcentaje, enero.fecha_hasta = Decimal("8"), date(2026, 3, 1)
    db.add(PricingConstants(**CUERPO, fecha_desde=date(2026, 9, 1), costo_d_porcentaje=Decimal("8")))
    db.commit()

    configuracion.crear_pricing_constants(
        configuracion.PricingConstantsCreate(**CUERPO, costo_d_porcentaje=8, fecha_desde=date(2026, 2, 1)),
        db,
        ADMIN,
        aplicar_a_posteriores=False,
    )

    lineas, productos = _encolado(db)
    assert lineas == [501]
    assert productos == [(601, date(2026, 2, 1)), (701, date(2026, 2, 1))]


def test_a_queue_row_held_past_the_lock_timeout_refuses_the_change_and_saves_nothing(
    engine: Engine, db: Session
) -> None:
    """The drain holds November's product (`FOR UPDATE`): after the lock timeout the change answers 409 and nothing
    is saved, neither the new version nor any queue row."""
    db.execute(text("INSERT INTO costo_d_dirty (item_id, desde) VALUES (702, '2026-11-01')"))
    db.commit()
    with engine.connect() as drain:
        drain.execute(text("SELECT 1 FROM costo_d_dirty WHERE item_id = 702 FOR UPDATE"))

        with pytest.raises(HTTPException) as exc:
            configuracion.crear_pricing_constants(
                configuracion.PricingConstantsCreate(**CUERPO, costo_d_porcentaje=8, fecha_desde=date(2026, 8, 1)),
                db,
                ADMIN,
            )

        drain.rollback()

    assert exc.value.status_code == 409
    db.rollback()
    versiones = db.execute(text("SELECT fecha_desde, fecha_hasta, costo_d_porcentaje FROM pricing_constants")).all()
    assert [tuple(v) for v in versiones] == [(date(2026, 1, 1), None, Decimal("6.50"))]
    assert _encolado(db) == ([], [(702, date(2026, 11, 1))])
