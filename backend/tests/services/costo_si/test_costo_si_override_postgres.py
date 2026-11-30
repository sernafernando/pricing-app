"""Costo SI override (owner L69-L74, odd/tasks/costo-si-override.md S2-S6) through the recompute's public entry
(`recompute.recalcular`) on Postgres: an override is a reset at 00:00 of its day, like a #2410 manual list change;
ticked (`se_actualiza`) later purchases, GBP manual changes and the sell ins not excluded move it again; unticked
(fijo) nothing does until the next override. Excluded sell in is not netted and does not use up a capped line.
Removing it is as if it never existed. Invented data."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Iterator, Optional, Sequence

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import sessionmaker

from app.models.costo_si import CostoSiOverride
from app.services.costo_si import fuentes, recompute
from tests.services.costo_si import _world as w
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

D = Decimal
P, OTRO, SIN_SELL_IN = 5201, 5202, 5203


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema("costo_si_ovr", [*w.TABLES, CostoSiOverride.__table__], w.STUBS, after=w.install) as engine:
        yield engine


@pytest.fixture(autouse=True)
def _clean(engine: Engine) -> Iterator[None]:
    yield
    w.run(engine, "DELETE FROM costo_si_overrides")
    w.clean(engine)


def _recalcular(engine: Engine, item_id: int) -> recompute.Resultado:
    with sessionmaker(bind=engine, autoflush=False)() as db:
        resultado = recompute.recalcular(db, item_id, motivo="test")
        db.commit()
    return resultado


def _override(
    engine: Engine,
    item_id: int,
    desde: date,
    costo: str,
    *,
    se_actualiza: bool = True,
    alcances: Sequence[str] = (),
    bonos: Sequence[int] = (),
    compras: Sequence[int] = (),
    moneda: str = "USD",
    creado: Optional[datetime] = None,
) -> int:
    """`creado`: when it was typed (Buenos Aires local time); default now."""
    extra = {"created_at": creado.replace(tzinfo=fuentes.ZONA)} if creado is not None else {}
    with engine.begin() as conn:
        return conn.execute(
            CostoSiOverride.__table__.insert()
            .values(
                **extra,
                item_id=item_id,
                fecha_desde=desde,
                costo=D(costo),
                moneda=moneda,
                se_actualiza=se_actualiza,
                sell_in_alcances_excluidos=list(alcances),
                sell_in_bonos_excluidos=list(bonos),
                sell_in_compras_excluidas=list(compras),
                sell_out_tipos_excluidos=[],
                sell_out_campanas_excluidas=[],
                motivo="test",
                usuario_id=7,
            )
            .returning(CostoSiOverride.__table__.c.id)
        ).scalar()


def _anular(engine: Engine, override_id: int) -> None:
    w.run(
        engine,
        "UPDATE costo_si_overrides SET anulado_at = now(), anulado_por = 7, anulado_motivo = 'error' WHERE id = :o",
        o=override_id,
    )


def _todo(engine: Engine, item_id: int) -> list:
    """Every stored column of every step: what 'identical' means."""
    return w.rows(
        engine,
        "SELECT orden, tipo, fecha, ct_transaction, cantidad, costo_neto_usd, sell_ins, sell_in_pct, "
        "costo_neto_neto_usd, stock_antes, stock_base, stock_despues, promedio_usd, tipo_cambio, fuente_tc, "
        "en_compras, moneda, inicio_fuente, inicio_ref FROM costo_si_pasos WHERE item_id = :i ORDER BY orden",
        i=item_id,
    )


def _resumen(engine: Engine, item_id: int) -> list:
    """(tipo, fecha, net-net, sell in %, average) of every step."""
    return w.rows(
        engine,
        "SELECT tipo, fecha, costo_neto_neto_usd, sell_in_pct, promedio_usd FROM costo_si_pasos WHERE item_id = :i "
        "ORDER BY orden",
        i=item_id,
    )


def _sin_sell_in(engine: Engine) -> None:
    """No sell in: start 11-01 at list 25 with 200 in stock; an invoice of 100 at 22 on 11-05 (stock before 200)."""
    w.producto(engine, SIN_SELL_IN)
    w.costo_lista(engine, SIN_SELL_IN, datetime(2026, 10, 21, 9, 0), "25")
    w.factura(engine, SIN_SELL_IN, date(2026, 10, 20), datetime(2026, 10, 20, 10), 50, "30", previo=150)
    w.factura(engine, SIN_SELL_IN, date(2026, 11, 5), datetime(2026, 11, 5, 10), 100, "22", previo=200, pedido=7)
    w.run(engine, "DELETE FROM costo_si_dirty")


def _l1(engine: Engine) -> dict:
    """Alejandro's L1 table: 200 at 25 on 11-02 (first sell in); A 100 at 22 with 2.5 % on 11-02, a sale of 20, B 50
    at 20 with 5 % on 11-03, C 50 at 21 with 2 % on 11-04. Returns the Compras sell in ids."""
    w.producto(engine, P)
    w.costo_lista(engine, P, datetime(2026, 10, 15, 9, 0), "25")
    w.factura(engine, P, date(2026, 11, 2), datetime(2026, 11, 2, 10), 100, "22", previo=200, pedido=1)
    w.movimiento(engine, P, datetime(2026, 11, 2, 15), 20, previo=300)
    w.factura(engine, P, date(2026, 11, 3), datetime(2026, 11, 3, 10), 50, "20", previo=280, pedido=2)
    w.factura(engine, P, date(2026, 11, 4), datetime(2026, 11, 4, 10), 50, "21", previo=330, pedido=3)
    ids = {
        "a": w.sell_in_compra(engine, P, 1, "2.5", date(2026, 11, 2)),
        "b": w.sell_in_compra(engine, P, 2, "5", date(2026, 11, 3)),
        "c": w.sell_in_compra(engine, P, 3, "2", date(2026, 11, 4)),
    }
    w.run(engine, "DELETE FROM costo_si_dirty")
    return ids


L1 = [
    ("inicio", date(2026, 11, 2), D("25.00000"), D("0"), D("25.00000")),
    ("compra", date(2026, 11, 2), D("21.45000"), D("2.5"), D("23.81667")),
    ("compra", date(2026, 11, 3), D("19.00000"), D("5"), D("23.08687")),
    ("compra", date(2026, 11, 4), D("20.58000"), D("2"), D("22.75702")),
]


# ------------------------------------------------------------------------------------------- ticked: se actualiza


def test_an_override_resets_the_costo_si_from_00_00_of_its_day_and_later_purchases_average_from_it(
    engine: Engine,
) -> None:
    """S2: the typed 30 is the costo SI from 11-03 (a step with that day's stock, 200); the 11-05 invoice of 100 at 22
    averages in from it: (200 x 30 + 100 x 22) / 300 = 27.33333."""
    _sin_sell_in(engine)
    _override(engine, SIN_SELL_IN, date(2026, 11, 3), "30")

    _recalcular(engine, SIN_SELL_IN)

    assert w.pasos(engine, SIN_SELL_IN) == [
        ("inicio", date(2026, 11, 1), 200, 200, D("25.00000"), D("25.00000")),
        ("override", date(2026, 11, 3), 200, 200, D("30.00000"), D("30.00000")),
        ("compra", date(2026, 11, 5), 100, 200, D("22.00000"), D("27.33333")),
    ]


def test_ticked_a_later_gbp_manual_list_change_resets_it_again(engine: Engine) -> None:
    """S3 ticked: a manual GBP change after the override (#2410) has the last word from its instant."""
    _sin_sell_in(engine)
    _override(engine, SIN_SELL_IN, date(2026, 11, 3), "30")
    w.costo_lista(engine, SIN_SELL_IN, datetime(2026, 11, 7, 9, 0), "26")

    _recalcular(engine, SIN_SELL_IN)

    assert [(p[0], p[1], p[5]) for p in w.pasos(engine, SIN_SELL_IN)] == [
        ("inicio", date(2026, 11, 1), D("25.00000")),
        ("override", date(2026, 11, 3), D("30.00000")),
        ("compra", date(2026, 11, 5), D("27.33333")),
        ("lista", date(2026, 11, 7), D("26.00000")),
    ]


def test_ticked_the_sell_ins_not_excluded_still_apply(engine: Engine) -> None:
    """S3 ticked, S4 default: with nothing excluded B keeps its 5 % and C its 2 %, from the typed 23."""
    _l1(engine)
    _override(engine, P, date(2026, 11, 3), "23")

    _recalcular(engine, P)

    assert _resumen(engine, P) == [
        *L1[:2],
        ("override", date(2026, 11, 3), D("23.00000"), D("0"), D("23.00000")),
        ("compra", date(2026, 11, 3), D("19.00000"), D("5"), D("22.39394")),
        ("compra", date(2026, 11, 4), D("20.58000"), D("2"), D("22.15526")),
    ]


# ----------------------------------------------------------------------------------------------- unticked: fijo


def test_fijo_ignores_later_purchases_gbp_manual_changes_and_sell_ins_until_the_next_override(engine: Engine) -> None:
    """S3 unticked: from 11-03 the costo SI stays 23.5. B and C still add their units to the stock, without their sell
    in; the manual GBP 26 of 11-03 14:00 is skipped. The next override (11-10 at 22, ticked) takes over."""
    _l1(engine)
    _override(engine, P, date(2026, 11, 3), "23.5", se_actualiza=False)
    w.costo_lista(engine, P, datetime(2026, 11, 3, 14, 0), "26")

    _recalcular(engine, P)

    pasos = _todo(engine, P)
    assert [(p[1], p[2], p[8], p[7], p[11], p[12]) for p in pasos] == [
        ("inicio", date(2026, 11, 2), D("25.00000"), D("0"), 200, D("25.00000")),
        ("compra", date(2026, 11, 2), D("21.45000"), D("2.5"), 300, D("23.81667")),
        ("override", date(2026, 11, 3), D("23.50000"), D("0"), 280, D("23.50000")),
        ("compra", date(2026, 11, 3), D("20.00000"), D("0"), 330, D("23.50000")),
        ("compra", date(2026, 11, 4), D("21.00000"), D("0"), 380, D("23.50000")),
    ]
    assert [p[6] for p in pasos[3:]] == [[], []]


def test_fijo_ends_at_the_next_override(engine: Engine) -> None:
    """A ticked override after a fijo one: C (11-04) averages in again from it, with its 2 %."""
    _l1(engine)
    _override(engine, P, date(2026, 11, 3), "23.5", se_actualiza=False)
    _override(engine, P, date(2026, 11, 4), "22")

    _recalcular(engine, P)

    assert _resumen(engine, P)[3:] == [
        ("compra", date(2026, 11, 3), D("20.00000"), D("0"), D("23.50000")),
        ("override", date(2026, 11, 4), D("22.00000"), D("0"), D("22.00000")),
        ("compra", date(2026, 11, 4), D("20.58000"), D("2"), D("21.81316")),
    ]


# ------------------------------------------------------------------------------------------ sell in exclusions


def test_excluding_factura_drops_every_compras_sell_in_in_the_window(engine: Engine) -> None:
    """S4: Factura covers the per-purchase sell ins (`sell_in_compras`): B and C enter at their plain net."""
    _l1(engine)
    _override(engine, P, date(2026, 11, 3), "23", alcances=["factura"])

    _recalcular(engine, P)

    pasos = _todo(engine, P)
    assert [(p[1], p[8], p[7], p[12]) for p in pasos][2:] == [
        ("override", D("23.00000"), D("0"), D("23.00000")),
        ("compra", D("20.00000"), D("0"), D("22.54545")),
        ("compra", D("21.00000"), D("0"), D("22.34210")),
    ]
    assert [p[6] for p in pasos[3:]] == [[], []]
    assert pasos[1][7] == D("2.5")  # before the override: untouched


def test_excluding_one_compras_sell_in_by_id_keeps_the_others(engine: Engine) -> None:
    """S4 by line: only B's 5 % is excluded; C keeps its 2 %."""
    ids = _l1(engine)
    _override(engine, P, date(2026, 11, 3), "23", compras=[ids["b"]])

    _recalcular(engine, P)

    assert [(r[2], r[3]) for r in _resumen(engine, P)[3:]] == [
        (D("20.00000"), D("0")),
        (D("20.58000"), D("2")),
    ]


@pytest.mark.parametrize(
    ("alcance", "alcances", "por_linea", "b_pct", "c_pct"),
    [
        ("marca", ["marca"], False, D("0"), D("2")),
        ("modelos", ["productos"], False, D("0"), D("2")),
        ("categoria", ["categoria"], False, D("0"), D("2")),
        ("marca", [], True, D("0"), D("2")),
        ("marca", ["factura"], False, D("5"), D("0")),
        ("marca", ["productos", "categoria"], False, D("5"), D("2")),
        ("factura", ["factura"], False, D("0"), D("0")),
        ("factura", ["marca", "productos", "categoria"], False, D("5"), D("2")),
    ],
    ids=[
        "marca-line-by-marca",
        "productos-line-by-productos",
        "categoria-line-by-categoria",
        "marca-line-by-its-id",
        "marca-line-not-by-factura",
        "marca-line-not-by-other-modes",
        "factura-line-by-factura",
        "factura-line-not-by-other-modes",
    ],
)
def test_an_invoice_based_line_answers_to_the_alcance_it_was_loaded_with_and_to_its_line_id(
    engine: Engine, alcance: str, alcances: list, por_linea: bool, b_pct: Decimal, c_pct: Decimal
) -> None:
    """S4/L72: B's 5 % comes from an invoice-based line (base 'factura') loaded as `alcance`; C's 2 % is a sell in
    loaded directly in Compras (Factura). Each answers to its own Alcance label, and B also to its line's id (the
    `sell_in_bonos_marca.id` the panel offers), never to the Factura of the purchase it generated."""
    ids = _l1(engine)
    bono = w.bono_factura(engine, alcance, ids["b"], 2)
    _override(engine, P, date(2026, 11, 3), "23", alcances=alcances, bonos=[bono] if por_linea else [])

    _recalcular(engine, P)

    assert [(r[0], r[3]) for r in _resumen(engine, P)[3:]] == [("compra", b_pct), ("compra", c_pct)]


def _loyalty(engine: Engine) -> int:
    """P with the brand 3.6 % loyalty from 10-01 (alcance Marca) and an invoice of 10 at 100 on 10-08."""
    w.producto(engine, P)
    w.costo_lista(engine, P, datetime(2026, 9, 1), "100")
    bono = w.bono_marca(engine, "3.6", date(2026, 10, 1), date(2026, 12, 31))
    w.factura(engine, P, date(2026, 10, 8), datetime(2026, 10, 9), 10, "100", previo=0, supp_id=19)
    w.run(engine, "DELETE FROM costo_si_dirty")
    return bono


@pytest.mark.parametrize(
    ("alcances", "por_id", "neto"),
    [
        (["marca"], False, D("100.00000")),
        ([], True, D("100.00000")),
        (["productos", "categoria", "factura"], False, D("96.40000")),
    ],
    ids=["alcance-marca", "bono-id", "other-alcances"],
)
def test_a_brand_line_is_excluded_by_its_alcance_or_its_id_only(
    engine: Engine, alcances: list, por_id: bool, neto: Decimal
) -> None:
    """S4: the loyalty is a Marca line. Excluding Marca or its id drops it from the 10-08 invoice; excluding the other
    load modes leaves it."""
    bono = _loyalty(engine)
    _override(engine, P, date(2026, 10, 5), "100", alcances=alcances, bonos=[bono] if por_id else [])

    _recalcular(engine, P)

    assert _resumen(engine, P)[-1][2] == neto


def test_an_excluded_product_does_not_use_up_a_capped_lines_units(engine: Engine) -> None:
    """S4 caps: 6 % over P and OTRO capped at 15 units. OTRO's 10 units invoiced on 10-05 would take 10 of them (P then
    gets 97 and 100); OTRO's override excludes Productos from 10-01, so its invoice is outside the line: P's 10-08
    invoice gets the whole 6 % (94) and the 10-15 one 6 % on its 5 last units (97). OTRO itself gets nothing."""
    w.producto(engine, P)
    w.producto(engine, OTRO, marca="OTRA")
    w.costo_lista(engine, P, datetime(2026, 9, 1), "100")
    w.costo_lista(engine, OTRO, datetime(2026, 9, 1), "100")
    w.bono_modelos(engine, [P, OTRO], "porcentaje", "6", date(2026, 10, 1), date(2026, 12, 31), tope_unidades=15)
    w.factura(engine, OTRO, date(2026, 10, 5), datetime(2026, 10, 5), 10, "100", previo=0)
    w.factura(engine, P, date(2026, 10, 8), datetime(2026, 10, 8), 10, "100", previo=0)
    w.factura(engine, P, date(2026, 10, 15), datetime(2026, 10, 15), 10, "100", previo=0)
    w.run(engine, "DELETE FROM costo_si_dirty")
    _override(engine, OTRO, date(2026, 10, 1), "100", alcances=["productos"])

    _recalcular(engine, P)
    _recalcular(engine, OTRO)

    assert [r[2] for r in _resumen(engine, P) if r[0] == "compra"] == [D("94.00000"), D("97.00000")]
    assert [(r[2], r[3]) for r in _resumen(engine, OTRO) if r[0] == "compra"] == [(D("100.00000"), D("0"))]


def test_a_fijo_product_does_not_use_up_a_capped_line_either(engine: Engine) -> None:
    """S3 unticked ignores every sell in, so its invoices are outside the capped line too."""
    w.producto(engine, P)
    w.producto(engine, OTRO, marca="OTRA")
    w.costo_lista(engine, P, datetime(2026, 9, 1), "100")
    w.bono_modelos(engine, [P, OTRO], "porcentaje", "6", date(2026, 10, 1), date(2026, 12, 31), tope_unidades=15)
    w.factura(engine, OTRO, date(2026, 10, 5), datetime(2026, 10, 5), 10, "100", previo=0)
    w.factura(engine, P, date(2026, 10, 8), datetime(2026, 10, 8), 10, "100", previo=0)
    w.run(engine, "DELETE FROM costo_si_dirty")
    _override(engine, OTRO, date(2026, 10, 1), "90", se_actualiza=False)

    _recalcular(engine, P)

    assert [r[2] for r in _resumen(engine, P) if r[0] == "compra"] == [D("94.00000")]


# ------------------------------------------------------------------------------ removal, no override, before start


def test_removing_an_override_gives_the_same_steps_as_never_having_had_it(engine: Engine) -> None:
    """S6: a removed override does not exist: every stored column is as before it was loaded."""
    _l1(engine)
    _recalcular(engine, P)
    antes = _todo(engine, P)
    override = _override(engine, P, date(2026, 11, 3), "23.5", se_actualiza=False, alcances=["factura"])
    _recalcular(engine, P)
    assert _todo(engine, P) != antes

    _anular(engine, override)
    _recalcular(engine, P)

    assert _todo(engine, P) == antes


def test_another_products_override_changes_nothing_here(engine: Engine) -> None:
    """Fast path: no override of its own, the L1 history exactly as without the feature."""
    _l1(engine)
    w.producto(engine, OTRO, marca="OTRA")
    _override(engine, OTRO, date(2026, 11, 3), "1")

    _recalcular(engine, P)

    assert _resumen(engine, P) == L1


@pytest.mark.parametrize("desde", [date(2026, 11, 1), date(2099, 1, 1)], ids=["before-start", "future"])
def test_an_override_before_the_start_or_in_the_future_is_ignored(engine: Engine, desde: date) -> None:
    """S5 (A2): the API refuses them; if the start later moves past one, the engine ignores it."""
    _l1(engine)
    _override(engine, P, desde, "1")

    _recalcular(engine, P)

    assert _resumen(engine, P) == L1


def test_an_override_in_another_currency_than_the_products_is_ignored(engine: Engine) -> None:
    """Never a cost read in the wrong currency: the product's cost currency changed after the override was loaded."""
    _l1(engine)
    _override(engine, P, date(2026, 11, 3), "23000", moneda="ARS")

    _recalcular(engine, P)

    assert _resumen(engine, P) == L1


def _paso_en(engine: Engine, item_id: int, tipo: str) -> Optional[tuple]:
    filas = [p for p in w.pasos(engine, item_id) if p[0] == tipo]
    return filas[0] if filas else None


def test_two_overrides_on_the_same_day_the_last_one_loaded_wins(engine: Engine) -> None:
    _sin_sell_in(engine)
    _override(engine, SIN_SELL_IN, date(2026, 11, 3), "30")
    _override(engine, SIN_SELL_IN, date(2026, 11, 3), "31")

    _recalcular(engine, SIN_SELL_IN)

    assert [p[0] for p in w.pasos(engine, SIN_SELL_IN)] == ["inicio", "override", "compra"]
    assert _paso_en(engine, SIN_SELL_IN, "override")[5] == D("31.00000")


@pytest.mark.parametrize(
    ("creado", "tipos", "promedio"),
    [
        (datetime(2026, 11, 3, 15, 0), ["lista", "override"], D("27.33333")),
        (datetime(2026, 11, 3, 8, 0), ["override", "lista"], D("24.66667")),
        (datetime(2026, 11, 5, 9, 0), ["override", "lista"], D("24.66667")),
    ],
    ids=["typed-after-the-gbp-change", "typed-before-it", "back-dated"],
)
def test_on_the_same_day_as_a_gbp_manual_change_the_later_instant_wins(
    engine: Engine, creado: datetime, tipos: list, promedio: Decimal
) -> None:
    """S2 ("como una carga manual en gbp"): an override typed on its own day counts from the instant it was typed, so
    against a GBP manual change (#2410, 11-03 10:00 at 26) that day the later one has the last word. A back-dated one
    (typed on a later day) governs from 00:00 of its day, before that day's changes, as before."""
    _sin_sell_in(engine)
    w.costo_lista(engine, SIN_SELL_IN, datetime(2026, 11, 3, 10, 0), "26")
    _override(engine, SIN_SELL_IN, date(2026, 11, 3), "30", creado=creado)

    _recalcular(engine, SIN_SELL_IN)

    pasos = w.pasos(engine, SIN_SELL_IN)
    assert [p[0] for p in pasos] == ["inicio", *tipos, "compra"]
    assert pasos[-1][5] == promedio


@pytest.mark.parametrize(
    ("creado", "kwargs", "compras"),
    [
        (
            datetime(2026, 11, 3, 15, 0),
            {"alcances": ["factura"]},
            [(date(2026, 11, 3), D("5")), (date(2026, 11, 4), D("0"))],
        ),
        (
            datetime(2026, 11, 3, 15, 0),
            {"se_actualiza": False},
            [(date(2026, 11, 3), D("5")), (date(2026, 11, 4), D("0"))],
        ),
        (
            datetime(2026, 11, 3, 8, 0),
            {"alcances": ["factura"]},
            [(date(2026, 11, 3), D("0")), (date(2026, 11, 4), D("0"))],
        ),
        (
            datetime(2026, 11, 5, 9, 0),
            {"alcances": ["factura"]},
            [(date(2026, 11, 3), D("0")), (date(2026, 11, 4), D("0"))],
        ),
    ],
    ids=["typed-after-the-goods-entry", "fijo-typed-after-it", "typed-before-it", "back-dated"],
)
def test_a_same_day_overrides_sell_in_exclusions_start_at_the_instant_of_its_reset(
    engine: Engine, creado: datetime, kwargs: dict, compras: list
) -> None:
    """Typed on its own day, an override's exclusions (and fijo) start where its reset does, at the instant it was
    typed: B's goods entered on 11-03 at 10:00, before an override typed at 15:00, so B keeps its 5 % (no override
    governed it yet) and averages in before the reset; C (11-04) is excluded. Typed at 08:00, or back-dated (from
    00:00), B is excluded too."""
    _l1(engine)
    _override(engine, P, date(2026, 11, 3), "23", creado=creado, **kwargs)

    _recalcular(engine, P)

    assert [(r[1], r[3]) for r in _resumen(engine, P) if r[0] == "compra"][1:] == compras


@pytest.mark.parametrize(
    ("creado", "p_netos"),
    [(datetime(2026, 10, 5, 12, 0), [D("97.00000"), D("100.00000")]), (None, [D("94.00000"), D("97.00000")])],
    ids=["typed-after-the-goods-entry", "back-dated"],
)
def test_a_same_day_override_leaves_a_capped_line_from_the_instant_of_its_reset(
    engine: Engine, creado: Optional[datetime], p_netos: list
) -> None:
    """OTRO's 10-05 invoice entered at 10:00; its override excluding Productos was typed on 10-05 at 12:00, so that
    invoice is still in the capped line and takes 10 of its 15 units (P: 97, then 100), as with no override.
    Back-dated, OTRO is out of the line from 00:00 and P gets the whole cap (94, 97)."""
    w.producto(engine, P)
    w.producto(engine, OTRO, marca="OTRA")
    w.costo_lista(engine, P, datetime(2026, 9, 1), "100")
    w.costo_lista(engine, OTRO, datetime(2026, 9, 1), "100")
    w.bono_modelos(engine, [P, OTRO], "porcentaje", "6", date(2026, 10, 1), date(2026, 12, 31), tope_unidades=15)
    w.factura(engine, OTRO, date(2026, 10, 5), datetime(2026, 10, 5, 10), 10, "100", previo=0)
    w.factura(engine, P, date(2026, 10, 8), datetime(2026, 10, 8), 10, "100", previo=0)
    w.factura(engine, P, date(2026, 10, 15), datetime(2026, 10, 15), 10, "100", previo=0)
    w.run(engine, "DELETE FROM costo_si_dirty")
    _override(engine, OTRO, date(2026, 10, 5), "100", alcances=["productos"], creado=creado or datetime(2026, 11, 1))

    _recalcular(engine, P)

    assert [r[2] for r in _resumen(engine, P) if r[0] == "compra"] == p_netos
