"""A stored ML sale is re-costed only by a costo SI change effective on or before its sale date (owner L0212-gbp-18,
handoffs/vpf-pdf-metricas-tarea.md: "lo que puede pasar es que si hoy cambia el costo me recalcules una venta de
ayer"), and a recompute that lands on the same costo SI by cents re-costs nothing (handoffs/costo-ml-cambios-post-
rollout.md: the daily 06:05 recalc churned thousands of rows by cents).

Writers of `ml_ventas_metricas` (handoffs/costo-venta-snapshot-inventario.md §2 G/H/I/J): the metrics crons
(`agregar_metricas_ml_incremental`, `_diario` through it, `_local`) and the costo SI follow-up
(`despues.metricas_ml_legacy.recostear`). Invented data."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Iterator

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.scripts import agregar_metricas_ml_incremental as incremental
from app.scripts import agregar_metricas_ml_local as local
from app.services.costo_si import despues
from tests.services.metricas_ml_legacy import _world as w

pytestmark = pytest.mark.postgres

D = Decimal
A, COMBO = 6401, 6411
DESDE, HASTA = datetime(2026, 9, 1), datetime(2026, 10, 31, 23, 59, 59)
HOY = date(2026, 10, 20)  # "today" in this world: every sale below but the last one is earlier
CRONS = pytest.mark.parametrize("modulo", [incremental, local], ids=["incremental", "local"])


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with w.world("metricas_ml_fecha_venta") as engine:
        yield engine


@pytest.fixture(autouse=True)
def _clean(engine: Engine) -> Iterator[None]:
    yield
    w.clean(engine)


@pytest.fixture()
def db(engine: Engine) -> Iterator[Session]:
    with sessionmaker(bind=engine)() as session:
        yield session


def _mundo(engine: Engine) -> None:
    """A (USD): costo SI 25 from 10-01. COMBO = 2 A. USD rate 1000."""
    w.producto(engine, A, costo="30")
    w.producto(engine, COMBO)
    w.combo(engine, COMBO, {A: 2})
    w.paso(engine, A, 0, date(2026, 10, 1), "25.00000")
    w.tipo_cambio(engine, date(2026, 9, 1), 1000)


def _cron(db: Session, modulo=incremental) -> None:
    modulo.process_and_insert(db, modulo.calcular_metricas_locales(db, DESDE, HASTA))
    db.commit()


def _seguimiento(db: Session, item_id: int, desde: date) -> None:
    """What the costo SI drain dispatches after a recompute whose history changed from `desde`."""
    despues.despachar(db, item_id, desde)
    db.commit()


def _costo(engine: Engine, mlo_id: int) -> Decimal:
    return w.metrica(engine, mlo_id)["costo_unitario_sin_iva"]


def _backups(engine: Engine) -> int:
    return len(w.rows(engine, "SELECT 1 FROM costo_si_backups"))


@CRONS
def test_a_change_effective_today_never_recosts_an_earlier_sale(engine: Engine, db: Session, modulo) -> None:
    """Today a new costo SI step, a new USD rate and a new bill of materials for the combo: the sales of 10-05 keep
    the cost of their day through a cron rerun and the follow-up from today; only their non-cost fields refresh."""
    _mundo(engine)
    venta = w.venta_ml(engine, A, datetime(2026, 10, 5, 15))
    combo = w.venta_ml(engine, COMBO, datetime(2026, 10, 5, 15))
    _cron(db, modulo)
    antes = {v: w.metrica(engine, v) for v in (venta, combo)}
    assert (antes[venta]["costo_unitario_sin_iva"], antes[combo]["costo_unitario_sin_iva"]) == (D("25000"), D("50000"))

    w.paso(engine, A, 1, HOY, "40.00000")
    w.tipo_cambio(engine, HOY, 1500)
    w.run(engine, "UPDATE combo_componentes SET cantidad = 3 WHERE combo_item_id = :c", c=COMBO)
    _seguimiento(db, A, HOY)
    w.run(engine, "UPDATE tb_mercadolibre_orders_detail SET mlo_unit_price = 120000 WHERE mlo_id = :o", o=venta)
    _cron(db, modulo)

    for v in (venta, combo):
        m = w.metrica(engine, v)
        assert m["costo_unitario_sin_iva"] == antes[v]["costo_unitario_sin_iva"]
        assert m["costo_total_sin_iva"] == antes[v]["costo_total_sin_iva"]
        assert m["ganancia"] == m["monto_limpio"] - m["costo_total_sin_iva"]
    assert w.metrica(engine, venta)["monto_total"] == D("120000")  # the non-cost fields keep refreshing
    nueva = w.venta_ml(engine, A, datetime(2026, 10, 21, 10))  # a sale from today on takes the new cost
    _cron(db, modulo)
    assert _costo(engine, nueva) == D("60000")


def test_a_change_effective_from_n_recosts_the_sales_from_n_only(engine: Engine, db: Session) -> None:
    _mundo(engine)
    previa = w.venta_ml(engine, A, datetime(2026, 10, 5, 15))
    posterior = w.venta_ml(engine, A, datetime(2026, 10, 25, 11), cantidad=2)
    _cron(db)

    w.paso(engine, A, 1, HOY, "40.00000")
    _seguimiento(db, A, HOY)

    assert _costo(engine, previa) == D("25000")
    m = w.metrica(engine, posterior)
    assert (m["costo_unitario_sin_iva"], m["costo_total_sin_iva"]) == (D("40000"), D("80000"))
    assert m["ganancia"] == m["monto_limpio"] - D("80000")
    _cron(db)  # a cron rerun keeps both
    assert (_costo(engine, previa), _costo(engine, posterior)) == (D("25000"), D("40000"))


def test_the_follow_up_never_rewrites_a_cost_by_cents(engine: Engine, db: Session) -> None:
    """The daily recompute lands on the same costo SI by cents (25 -> 25.0001 USD, 0.0004 %): no rewrite, no backup."""
    _mundo(engine)
    venta = w.venta_ml(engine, A, datetime(2026, 10, 5, 15))
    _cron(db)

    w.run(engine, "UPDATE costo_si_pasos SET promedio_usd = 25.0001 WHERE item_id = :i", i=A)
    _seguimiento(db, A, date(2026, 10, 1))

    assert _costo(engine, venta) == D("25000")
    assert _backups(engine) == 0


@CRONS
def test_a_cron_rerun_never_rewrites_a_cost_by_cents(engine: Engine, db: Session, modulo) -> None:
    _mundo(engine)
    venta = w.venta_ml(engine, A, datetime(2026, 10, 5, 15))
    _cron(db, modulo)

    w.run(engine, "UPDATE costo_si_pasos SET promedio_usd = 25.0001 WHERE item_id = :i", i=A)
    _cron(db, modulo)

    assert _costo(engine, venta) == D("25000")


@CRONS
def test_a_cron_fills_an_unknown_stored_cost(engine: Engine, db: Session, modulo) -> None:
    """An unknown cost (NULL, never 0: interface §7) is not a snapshot: the cron fills it with the sale date's."""
    _mundo(engine)
    venta = w.venta_ml(engine, A, datetime(2026, 10, 5, 15))
    _cron(db, modulo)
    w.run(engine, "UPDATE ml_ventas_metricas SET costo_unitario_sin_iva = NULL WHERE id_operacion = :o", o=venta)

    _cron(db, modulo)

    assert _costo(engine, venta) == D("25000")
