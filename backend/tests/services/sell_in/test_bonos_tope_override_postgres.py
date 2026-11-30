"""An invoice-based sell in line's shared cap under a costo SI override (owner L74, odd/tasks/costo-si-override.md
S4): "an excluded sell in [...] this product's invoices do not use up that line's cap". While a product's override
governs an invoice's day and excludes the line (by its Alcance, by its id, or fijo: every line), that product's
invoiced units are out of the line's cap walk: they take nothing, and the line's other products get what they free.
No override, or one that does not exclude the line: the allocation is exactly today's. Through the public reconcile
(`bonos.reconciliar`), Postgres only, in a throwaway schema (`_bono_world` plus what the costo SI start reads)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Iterator, Sequence

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import sessionmaker

from app.models.costo_si import CostoSiOverride
from app.models.commercial_transaction import CommercialTransaction
from app.models.item_transaction import ItemTransaction
from app.services.sell_in import bonos
from tests.services.sell._schema import throwaway_schema
from tests.services.sell_in import _bono_world as b

pytestmark = pytest.mark.postgres

D = Decimal
ARS_ITEM, USD_ITEM = 2270, 2964  # both TP-LINK; 2270's cost currency is ARS, 2964's USD
STUBS = [
    *b.STUBS,
    # The view of live purchase invoices, as a plain table: the costo SI start reads `clasificacion` only.
    "CREATE TABLE v_facturas_compra_vigentes (ct_transaction BIGINT PRIMARY KEY, clasificacion TEXT)",
]


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    tablas = [*b.TABLES, CommercialTransaction.__table__, ItemTransaction.__table__, CostoSiOverride.__table__]
    with throwaway_schema("sell_in_tope_ovr", tablas, STUBS, after=b._install) as engine:
        yield engine


@pytest.fixture(autouse=True)
def _clean(engine: Engine) -> Iterator[None]:
    yield
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM costo_si_overrides"))
    b.clean(engine)


def _reconciliar(engine: Engine, **kwargs) -> bonos.ReconcileResult:
    with sessionmaker(bind=engine)() as db:
        result = bonos.reconciliar(db, **kwargs)
        db.commit()
    return result


def _override(
    engine: Engine,
    item_id: int,
    desde: date,
    *,
    se_actualiza: bool = True,
    alcances: Sequence[str] = (),
    bonos_: Sequence[int] = (),
    anulado: bool = False,
) -> int:
    with engine.begin() as conn:
        return conn.execute(
            CostoSiOverride.__table__.insert()
            .values(
                item_id=item_id,
                fecha_desde=desde,
                costo=D("10"),
                moneda="ARS" if item_id == ARS_ITEM else "USD",
                se_actualiza=se_actualiza,
                sell_in_alcances_excluidos=list(alcances),
                sell_in_bonos_excluidos=list(bonos_),
                sell_in_compras_excluidas=[],
                sell_out_tipos_excluidos=[],
                sell_out_campanas_excluidas=[],
                motivo="test",
                usuario_id=7,
                anulado_at=text("now()") if anulado else None,
                anulado_por=7 if anulado else None,
                anulado_motivo="error" if anulado else None,
            )
            .returning(CostoSiOverride.__table__.c.id)
        ).scalar()


def _capped(engine: Engine) -> tuple:
    """A TP-LINK line (Alcance Marca, on invoices) of 2.00 per unit in November, capped at 4 units: ARS_ITEM invoices
    3 units on 11-05 and USD_ITEM 3 on 11-10. Today ARS_ITEM takes 3 and USD_ITEM the 1 left."""
    bono = b.bono(engine, desde=date(2026, 11, 1), hasta=date(2026, 11, 30))
    b.update_bono(engine, bono, tope_unidades=4)
    primero = b.pedido(engine, {ARS_ITEM: 3}, date(2026, 11, 5))
    segundo = b.pedido(engine, {USD_ITEM: 3}, date(2026, 11, 10))
    return bono, primero, segundo


HOY = [[(ARS_ITEM, 3, D("6.00"))], [(USD_ITEM, 1, D("2.00"))]]
LIBERADO = [[], [(USD_ITEM, 3, D("6.00"))]]


def _reparto(engine: Engine, bono: int, *pedidos: int) -> list:
    return [b.items_de(engine, bono, p) for p in pedidos]


@pytest.mark.parametrize(
    ("override", "esperado"),
    [
        ({"alcances": ["marca"]}, LIBERADO),
        ({"bonos_": "linea"}, LIBERADO),
        ({"se_actualiza": False}, LIBERADO),
        ({"alcances": ["factura", "productos", "categoria"]}, HOY),
        ({"alcances": ["marca"], "desde": date(2026, 11, 6)}, HOY),
        ({"alcances": ["marca"], "anulado": True}, HOY),
        (None, HOY),
    ],
    ids=[
        "excluded-by-alcance",
        "excluded-by-line-id",
        "fijo",
        "other-alcances-change-nothing",
        "not-governing-the-invoice-day",
        "removed-override",
        "no-override",
    ],
)
def test_an_excluded_products_invoices_do_not_use_up_the_lines_cap(engine: Engine, override, esperado) -> None:
    bono, primero, segundo = _capped(engine)
    if override is not None:
        override = dict(override)
        if override.get("bonos_") == "linea":
            override["bonos_"] = [bono]
        _override(engine, ARS_ITEM, override.pop("desde", date(2026, 11, 1)), **override)

    result = _reconciliar(engine, bono_ids=[bono])

    assert result.fallidas == {}
    assert _reparto(engine, bono, primero, segundo) == esperado
    # An operation left with nothing has no purchase; the other one's header carries what it got.
    activas = {(g[1], g[4]) for g in b.generadas(engine) if g[2] == "activa"}
    assert activas == {(p, sum(m for _, _, m in lineas)) for p, lineas in zip((primero, segundo), esperado) if lineas}


def test_an_uncapped_line_keeps_an_excluded_products_purchase_as_it_is(engine: Engine) -> None:
    """Without a cap nothing is shared: the excluded product's purchase is generated as today (costo SI is what leaves
    it out of the average)."""
    bono = b.bono(engine, desde=date(2026, 11, 1), hasta=date(2026, 11, 30))
    pedido = b.pedido(engine, {ARS_ITEM: 3, USD_ITEM: 2}, date(2026, 11, 5))
    _override(engine, ARS_ITEM, date(2026, 11, 1), alcances=["marca"])

    _reconciliar(engine, bono_ids=[bono])

    assert b.items_de(engine, bono, pedido) == [(ARS_ITEM, 3, D("6.00")), (USD_ITEM, 2, D("4.00"))]
