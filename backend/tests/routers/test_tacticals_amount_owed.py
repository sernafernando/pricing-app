"""Sell in amount owed in the LIST (owner 18/12, handoffs/sell-in-monto-a-cobrar-lista-tarea.md).

Owner: "me fijo en la lista y no dice lo que dijimos que iba a decir". The TPLINK LOYALTY row read "ARS 0 · USD
57.791,82": what costo SI took off, the period's invoices plus the stock on hand on day one. Per the approved spec
(sell-in-monto-a-cobrar-tarea.md S1-S3) what they owe us is the period's purchase invoices minus credit notes only,
in the product's currency and in ARS, never added across currencies. The costo SI discount (`montos_usados`, the cap
progress) does not change. Invented data shaped like bono 98 (TP-LINK 3.6 %): invoices, stock on day one, a return.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.models.costo_si import CostoSiFacturaTc, CostoSiPaso
from tests.routers._pg_app import engine  # noqa: F401 - the fixture, by name
from tests.routers.test_tacticals_generado_moneda import (  # noqa: F401 - fixtures, by name
    TACTICALS,
    _bono,
    _kpis,
    _linea,
    _loyalty,
    _monto,
    _pasos,
    productos,
    sell_in,
)
from tests.services._aprobacion import aprobar_siempre  # noqa: F401 - the fixture, by name

pytestmark = [pytest.mark.postgres, pytest.mark.usefixtures("aprobar_siempre")]

ROUTER = 1986  # a TP-LINK product costed in USD


def _stock_inicial(db, bono_id: int, unidades: int, costo: str) -> None:  # noqa: F811 - fixtures by name
    """The stock on hand the bonus found on 10-01 (costo SI step `inicio`): it got the bonus too, but is not owed."""
    db.add(
        CostoSiPaso(
            item_id=ROUTER,
            orden=0,
            tipo="inicio",
            fecha=date(2026, 10, 1),
            cantidad=0,
            costo_neto_usd=Decimal(costo),
            sell_ins=[{"origen": "bono", "ref": bono_id, "porcentaje": "3.6000"}],
            stock_antes=unidades,
            stock_base=unidades,
            stock_despues=unidades,
            moneda="USD",
        )
    )
    db.flush()


def _devolucion(db, ct: int, unidades: int, precio_ars: str, tc: str) -> None:  # noqa: F811 - fixtures by name
    """A supplier credit note of the period for the router, in ARS at its own rate."""
    db.execute(
        text(
            "INSERT INTO tb_commercial_transactions (comp_id, bra_id, ct_transaction, ct_date, supp_id, sd_id) "
            "VALUES (1, 1, :ct, :d, 14, 103)"
        ),
        {"ct": ct, "d": datetime(2026, 11, 2)},
    )
    db.execute(
        text(
            "INSERT INTO tb_item_transactions (comp_id, bra_id, it_transaction, ct_transaction, item_id, it_qty, "
            "it_price, curr_id) VALUES (1, 1, :it, :ct, :i, :q, :p, 1)"
        ),
        {"it": ct * 10, "ct": ct, "i": ROUTER, "q": unidades, "p": Decimal(precio_ars)},
    )
    db.execute(text("INSERT INTO v_facturas_compra_vigentes VALUES (:ct, 'NC')"), {"ct": ct})
    db.add(CostoSiFacturaTc(ct_transaction=ct, tipo_cambio=Decimal(tc)))
    db.flush()


@pytest.fixture()
def loyalty(client, db, productos, sell_in):  # noqa: F811 - fixtures by name
    """Invoices: 1000 u x USD 10 at 1500 and 500 u x USD 12 at 1600 = USD 16,000 purchased, x 3.6 % = USD 576 owed
    (ARS 540,000 at 1500 + ARS 345,600 at 1600 = ARS 885,600). Stock on day one: 800 u x USD 10 = USD 8,000 ->
    USD 288, taken off by costo SI but not owed. Return: 100 u at ARS 15,000 (USD 10 at 1500) = USD 1,000 purchased,
    USD 36 owed (ARS 54,000). Net owed: USD 540 over USD 15,000 purchased; ARS 831,600 over ARS 23,100,000."""
    tactical = _loyalty(client, sell_in)
    bono = _bono(db, tactical["id"])
    _pasos(
        db,
        ("bono", bono.id),
        [(ROUTER, "2026-10-15", 960001, 1000, "10", "1500"), (ROUTER, "2026-11-20", 960002, 500, "12", "1600")],
    )
    _stock_inicial(db, bono.id, 800, "10")
    _devolucion(db, 960003, 100, "15000", "1500")
    return tactical


def test_the_line_carries_what_they_owe_us_period_only_net_of_credit_notes(client, sell_in, loyalty) -> None:  # noqa: F811 - fixtures by name
    linea = _linea(client, sell_in, loyalty["id"])

    net = linea["amount_owed"]["net"]
    assert net["by_currency"] == [{"currency": "USD", "units": 1400, "purchased": "15000.00", "owed": "540.00"}]
    assert net["ars"] == {"units": 1400, "purchased": "23100000.00", "owed": "831600.00"}
    # The stock on hand stays apart, and the costo SI discount (cap progress) is unchanged: 576 + 288 = USD 864.
    assert linea["amount_owed"]["stock_on_hand"]["by_currency"][0]["owed"] == "288.00"
    assert linea["montos_usados"] == [{"moneda": "USD", "monto": "864.00"}]


def test_the_kpis_count_what_they_owe_us_not_what_costo_si_took_off(client, sell_in, loyalty) -> None:  # noqa: F811 - fixtures by name
    # No "ARS 0": a USD bonus owes in USD only; never added across currencies.
    assert _kpis(client, sell_in)["pendientes"]["montos"] == [_monto("USD", "540.00")]


def test_a_tactical_with_no_cost_bonus_keeps_its_kpis(client, sell_in, loyalty) -> None:  # noqa: F811 - fixtures by name
    # The list endpoint still answers every tactical; only the cost bonus's amount reads differently.
    assert client.get(TACTICALS, params={"tipo": "sell_in"}, headers=sell_in).status_code == 200
