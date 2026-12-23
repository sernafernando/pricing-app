"""A GBP Servicios item (`tb_item.cat_id = 67`: Tienda Nube discounts and shipping, prod 2953, 2954, 2956, 3082) has no
product cost (owner decision on handoffs/descuento-tn-costo-negativo.md): every entry point of `costo_si.lote` resolves
it to unknown (costo, moneda, fuente NULL), never GBP's placeholder list cost (USD 0.50 in `tb_item_cost_list` and
`tb_item_cost_list_history`). A real product with a list cost keeps it. Invented data."""

from __future__ import annotations

import dataclasses
from datetime import date, datetime
from decimal import Decimal
from typing import Iterator

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import sessionmaker

from app.services.costo_si import lote
from app.services.costo_si.lote import Costo
from tests.services.costo_si import _world as w

pytestmark = pytest.mark.postgres

D = Decimal
# DESCUENTO (like prod 2954): a Servicios item with a productos_erp list cost, a list history row and a GBP current list
# cost, all 0.50 USD. ENVIO (like prod 2953): a Servicios item missing from productos_erp, GBP list cost only.
# NORMAL: a real product with the same list cost. COMBO = NORMAL + DESCUENTO.
DESCUENTO, ENVIO, NORMAL, COMBO = 5301, 5302, 5303, 5310
DIA = date(2026, 10, 20)
SERVICIOS = 67  # GBP category "Servicios"


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with w.world("costo_si_lote_servicios") as engine:
        yield engine


@pytest.fixture(autouse=True)
def _clean(engine: Engine) -> Iterator[None]:
    yield
    w.clean(engine)


def _mundo(engine: Engine) -> None:
    w.producto(engine, DESCUENTO, cat_id=SERVICIOS, costo="0.50")
    w.producto(engine, NORMAL, costo="0.50")
    w.producto(engine, COMBO)
    w.run(
        engine,
        "INSERT INTO tb_item (comp_id, item_id, item_code, cat_id) VALUES (1, :i, 'ENVIO', :cat)",
        i=ENVIO,
        cat=SERVICIOS,
    )
    for item in (DESCUENTO, ENVIO, NORMAL):
        w.costo_lista(engine, item, datetime(2026, 10, 1, 9), "0.50")
        w.run(
            engine,
            "INSERT INTO tb_item_cost_list (comp_id, coslis_id, item_id, coslis_price, curr_id) VALUES (1, 1, :i, 0.5, 2)",
            i=item,
        )
    w.run(
        engine,
        "INSERT INTO combo_componentes (combo_item_id, componente_item_id, cantidad) VALUES (:c, :n, 1), (:c, :d, 1)",
        c=COMBO,
        n=NORMAL,
        d=DESCUENTO,
    )
    w.tipo_cambio(engine, date(2026, 10, 1), 1000)


def _db(engine: Engine):
    return sessionmaker(bind=engine, autoflush=False)()


def _nada(item_id: int) -> Costo:
    return Costo(item_id, None, None, None, None, None, None)


def test_a_servicios_item_has_no_cost_on_a_date_never_the_list_placeholder(engine: Engine) -> None:
    _mundo(engine)

    with _db(engine) as db:
        got = lote.en_fechas(db, [(DESCUENTO, DIA), (ENVIO, DIA), (NORMAL, DIA)])

    assert got[(DESCUENTO, DIA)] == _nada(DESCUENTO)
    assert got[(ENVIO, DIA)] == _nada(ENVIO)
    # a real product with the same list history keeps it
    assert (got[(NORMAL, DIA)].costo, got[(NORMAL, DIA)].moneda, got[(NORMAL, DIA)].fuente) == (
        D("0.50"),
        "USD",
        lote.FUENTE_LISTA,
    )
    assert got[(NORMAL, DIA)].costo_ars == D("500")


def test_a_servicios_item_has_no_current_cost_in_any_reader(engine: Engine) -> None:
    _mundo(engine)
    ids = [DESCUENTO, ENVIO, NORMAL]
    fila = text(
        "SELECT v.item_id, cs.* FROM unnest(CAST(:ids AS integer[])) v(item_id)"
        f" LEFT JOIN LATERAL ({lote.sql_actual_fila('v.item_id')}) cs ON true"
    )
    conjunto = text(
        f"SELECT cs.* FROM ({lote.sql_actual_conjunto('SELECT unnest(CAST(:ids AS integer[])) AS item_id')}) cs"
    )
    ordenar = text(
        f"SELECT v.item_id, ({lote.sql_actual('v.item_id')}) FROM unnest(CAST(:ids AS integer[])) v(item_id)"
    )
    catalogo = text(
        f"SELECT v.item_id, {lote.sql_actual_catalogo('v.item_id')} FROM unnest(CAST(:ids AS integer[])) v(item_id)"
    )

    with _db(engine) as db:
        actuales = lote.actuales(db, ids)
        por_fila = {r[0]: tuple(r[1:]) for r in db.execute(fila, {"ids": ids})}
        por_conjunto = {r[0]: tuple(r[1:]) for r in db.execute(conjunto, {"ids": ids})}
        orden = dict(db.execute(ordenar, {"ids": ids}).all())
        cat = dict(db.execute(catalogo, {"ids": ids}).all())
        sub = lote.actual()
        en_subquery = dict(db.execute(text(f"SELECT item_id, costo_si_costo FROM ({sub.element}) s")).all())

    assert actuales[DESCUENTO] == _nada(DESCUENTO)
    assert actuales[ENVIO] == _nada(ENVIO)
    assert (actuales[NORMAL].costo, actuales[NORMAL].fuente) == (D("0.50"), lote.FUENTE_LISTA)
    campos = [f.name for f in dataclasses.fields(Costo)][1:]
    assert por_fila == por_conjunto == {i: tuple(getattr(actuales[i], c) for c in campos) for i in ids}
    assert orden[DESCUENTO] is None and orden[ENVIO] is None and orden[NORMAL] == D("500")
    assert cat[DESCUENTO] is None and cat[ENVIO] is None and cat[NORMAL] == D("500")
    assert en_subquery[DESCUENTO] is None and en_subquery[NORMAL] == D("0.50")


def test_a_servicios_item_ignores_even_a_costo_si_step(engine: Engine) -> None:
    """The rule is the category: a Servicios item has no product cost, whatever source would give one."""
    _mundo(engine)
    w.run(
        engine,
        "INSERT INTO costo_si_pasos (item_id, orden, tipo, fecha, cantidad, stock_antes, stock_base, stock_despues,"
        " promedio_usd, moneda) VALUES (:i, 0, 'inicio', '2026-10-01', 0, 0, 0, 0, 0.5, 'USD')",
        i=DESCUENTO,
    )

    with _db(engine) as db:
        assert lote.en_fechas(db, [(DESCUENTO, DIA)])[(DESCUENTO, DIA)] == _nada(DESCUENTO)
        assert lote.actuales(db, [DESCUENTO])[DESCUENTO] == _nada(DESCUENTO)


def test_a_combo_with_a_servicios_component_never_takes_the_placeholder(engine: Engine) -> None:
    """A component with no cost leaves the combo unknown (interfaz §7), never NORMAL + the placeholder 0.50."""
    _mundo(engine)

    with _db(engine) as db:
        en_fecha = lote.en_fechas(db, [(COMBO, DIA)])[(COMBO, DIA)]
        actual = lote.actuales(db, [COMBO])[COMBO]
        conjunto = db.execute(
            text(f"SELECT cs.costo_si_costo FROM ({lote.sql_actual_conjunto(f'SELECT {COMBO} AS item_id')}) cs")
        ).scalar_one()

    assert en_fecha == _nada(COMBO)
    assert actual == _nada(COMBO)
    assert conjunto is None


def test_the_servicios_predicate_is_one_sql_helper() -> None:
    assert lote.CATEGORIA_SERVICIOS == SERVICIOS
    sql = lote.sql_es_servicio("x.item_id")
    assert "tb_item" in sql and "x.item_id" in sql and "67" in sql
