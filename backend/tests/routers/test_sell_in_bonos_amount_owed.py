"""Sell in: purchased total and amount owed per cost bonus (owner 18/12, handoffs/sell-in-monto-a-cobrar-tarea.md).

Owner: "Necesito que los sell in, traigan el total de los productos de las facturas en las que aplica en ese periodo y
cuanto correspondería que nos paguen de sell in, por ejemplo si compramos 100usd, y es un 3% que traiga el 3usd".
Answers: (1) "En el sell in, solo el periodo, si querés un apartado aparte que indique el stock que había en depo
porque no todo aplica" (2) credit notes: "Sí, se restan" (3) currency: "Las dos".

S1: purchased total of the period's purchase invoices and amount owed (total x %); supplier credit notes of the
period subtract from both. S2: the stock on hand on day one, apart, never added. S3: the product's currency and ARS,
each invoice at its own rate, never a sum across currencies. Invented data shaped like bono 98 (TP-LINK 3.6 %).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.models.costo_si import CostoSiFacturaTc, CostoSiPaso
from app.models.producto import ProductoERP, TipoMoneda
from app.models.sell_in import SellInBonoItem, SellInBonoMarca
from app.models.usuario import Usuario
from tests.routers._pg_app import engine  # noqa: F401 - the fixture, by name
from tests.services._aprobacion import aprobar_siempre  # noqa: F401 - the fixture, by name

pytestmark = [pytest.mark.postgres, pytest.mark.usefixtures("aprobar_siempre")]

BONOS = "/api/sell-in/bonos"
TPLINK = "TP-LINK"
ROUTER, CABLE, OTRA = 8101, 8102, 8103  # USD, ARS, another brand


@pytest.fixture()
def productos(db):
    rows = [
        ProductoERP(item_id=ROUTER, codigo="TL-R", descripcion="Router TP", marca=TPLINK, costo=100, iva=21),
        ProductoERP(item_id=CABLE, codigo="TL-C", descripcion="Cable TP", marca=TPLINK, costo=1000, iva=21),
        ProductoERP(item_id=OTRA, codigo="XX-1", descripcion="Otra marca", marca="XEROX", costo=50, iva=21),
    ]
    for row in rows:
        row.moneda_costo = TipoMoneda.ARS if row.item_id == CABLE else TipoMoneda.USD
    db.add_all(rows)
    db.flush()


@pytest.fixture()
def sell_in(db, rol_admin, admin_user, admin_auth_headers, grant_permiso):
    for permiso in ("sell_in.ver", "sell_in.gestionar", "sell_out.ver"):
        grant_permiso(rol_admin, permiso)
    db.flush()
    return admin_auth_headers


def _bono(db, usuario: Usuario, porcentaje: str = "3.6") -> SellInBonoMarca:
    bono = SellInBonoMarca(
        alcance="marca",
        marca=TPLINK,
        tipo="porcentaje",
        porcentaje=Decimal(porcentaje),
        moneda="ARS",
        fecha_desde=date(2026, 10, 1),
        fecha_hasta=date(2026, 12, 31),
        base="costo_venta",
        usuario_id=usuario.id,
    )
    db.add(bono)
    db.flush()
    return bono


_orden: dict[int, int] = {}


def _paso(
    db, bono_id: int, item_id: int, tipo: str, fecha: str, unidades: int, costo: str, moneda: str, ct=None, tc=None
):
    """A costo SI step that got the bonus: a purchase invoice (`compra`, its units) or the stock on hand on the bonus's
    first day (`inicio`, its `stock_base`). An invoice's rate is stored where costo SI reads it."""
    _orden[item_id] = _orden.get(item_id, 0) + 1
    if ct is not None and tc is not None:
        db.add(CostoSiFacturaTc(ct_transaction=ct, tipo_cambio=Decimal(tc)))
    compra = tipo == "compra"
    db.add(
        CostoSiPaso(
            item_id=item_id,
            orden=_orden[item_id],
            tipo=tipo,
            fecha=date.fromisoformat(fecha),
            ct_transaction=ct,
            cantidad=unidades if compra else 0,
            costo_neto_usd=Decimal(costo),
            sell_ins=[{"origen": "bono", "ref": bono_id, "porcentaje": "3.6000"}],
            stock_antes=0 if compra else unidades,
            stock_base=0 if compra else unidades,
            stock_despues=unidades,
            tipo_cambio=Decimal(tc) if tc else None,
            moneda=moneda,
        )
    )
    db.flush()


def _nota_de_credito(db, ct: int, item_id: int, fecha: str, unidades: int, precio: str, curr_id: int, tc: str) -> None:
    """A supplier credit note (a return) of `unidades` at `precio` in `curr_id` (1 ARS, 2 USD), dated `fecha`."""
    db.execute(
        text(
            "INSERT INTO tb_commercial_transactions (comp_id, bra_id, ct_transaction, ct_date, supp_id, sd_id) "
            "VALUES (1, 1, :ct, :d, 14, 103)"
        ),
        {"ct": ct, "d": datetime.fromisoformat(fecha)},
    )
    db.execute(
        text(
            "INSERT INTO tb_item_transactions (comp_id, bra_id, it_transaction, ct_transaction, item_id, it_qty, "
            "it_price, curr_id) VALUES (1, 1, :it, :ct, :i, :q, :p, :c)"
        ),
        {"it": ct * 10, "ct": ct, "i": item_id, "q": unidades, "p": Decimal(precio), "c": curr_id},
    )
    db.execute(text("INSERT INTO v_facturas_compra_vigentes VALUES (:ct, 'NC')"), {"ct": ct})
    db.add(CostoSiFacturaTc(ct_transaction=ct, tipo_cambio=Decimal(tc)))
    db.flush()


def _fila(client, headers, bono_id: int) -> dict:
    [fila] = [f for f in client.get(BONOS, headers=headers).json()["items"] if f["id"] == bono_id]
    return fila["amount_owed"]


def _moneda(parte: dict, moneda: str) -> dict:
    [fila] = [f for f in parte["by_currency"] if f["currency"] == moneda]
    return fila


def test_s1_the_period_invoices_give_the_purchased_total_and_the_amount_owed(
    client, db, productos, sell_in, admin_user
) -> None:
    """S1: "si compramos 100usd, y es un 3% que traiga el 3usd". Two invoices of the period: 100 u x USD 200 and
    50 u x USD 100 = USD 25,000 purchased; x 3.6 % = USD 900 owed."""
    bono = _bono(db, admin_user)
    _paso(db, bono.id, ROUTER, "compra", "2026-10-15", 100, "200", "USD", ct=900001, tc="1500")
    _paso(db, bono.id, ROUTER, "compra", "2026-11-20", 50, "100", "USD", ct=900002, tc="1600")

    owed = _fila(client, sell_in, bono.id)

    usd = _moneda(owed["invoices"], "USD")
    assert (usd["units"], usd["purchased"], usd["owed"]) == (150, "25000.00", "900.00")
    assert _moneda(owed["net"], "USD")["owed"] == "900.00"


def test_s1_a_credit_note_of_the_period_subtracts_from_the_total_and_the_amount(
    client, db, productos, sell_in, admin_user
) -> None:
    """S1, owner: credit notes "Sí, se restan". A return of 10 u at USD 200 (ARS 300,000 each at 1500) subtracts
    USD 2,000 purchased and USD 72 owed; one dated outside the period, or of another brand, does not."""
    bono = _bono(db, admin_user)
    _paso(db, bono.id, ROUTER, "compra", "2026-10-15", 100, "200", "USD", ct=900001, tc="1500")
    _nota_de_credito(db, 900010, ROUTER, "2026-10-20", 10, "300000", curr_id=1, tc="1500")
    _nota_de_credito(db, 900011, ROUTER, "2027-01-05", 5, "200", curr_id=2, tc="1500")
    _nota_de_credito(db, 900012, OTRA, "2026-10-20", 5, "50", curr_id=2, tc="1500")

    owed = _fila(client, sell_in, bono.id)

    nc = _moneda(owed["credit_notes"], "USD")
    assert (nc["units"], nc["purchased"], nc["owed"]) == (10, "2000.00", "72.00")
    net = _moneda(owed["net"], "USD")
    assert (net["units"], net["purchased"], net["owed"]) == (90, "18000.00", "648.00")


def test_s2_the_stock_on_hand_on_day_one_is_shown_apart_and_never_owed(
    client, db, productos, sell_in, admin_user
) -> None:
    """S2: "un apartado aparte que indique el stock que había en depo porque no todo aplica". 40 u on hand at
    USD 150 on 10-01 = USD 6,000 x 3.6 % = USD 216, apart; the amount owed is the invoices' only."""
    bono = _bono(db, admin_user)
    _paso(db, bono.id, ROUTER, "inicio", "2026-10-01", 40, "150", "USD")
    _paso(db, bono.id, ROUTER, "compra", "2026-10-15", 100, "200", "USD", ct=900001, tc="1500")

    owed = _fila(client, sell_in, bono.id)

    stock = _moneda(owed["stock_on_hand"], "USD")
    assert (stock["units"], stock["purchased"], stock["owed"]) == (40, "6000.00", "216.00")
    net = _moneda(owed["net"], "USD")
    assert (net["units"], net["purchased"], net["owed"]) == (100, "20000.00", "720.00")


def test_s3_amounts_in_the_products_currency_and_in_ars_each_invoice_at_its_rate(
    client, db, productos, sell_in, admin_user
) -> None:
    """S3, owner: "Las dos". USD 20,000 at 1500 and USD 5,000 at 1600 = ARS 38,000,000 purchased, ARS 1,368,000 owed;
    an ARS product stays ARS and adds to ARS only, never to the USD amount."""
    bono = _bono(db, admin_user)
    _paso(db, bono.id, ROUTER, "compra", "2026-10-15", 100, "200", "USD", ct=900001, tc="1500")
    _paso(db, bono.id, ROUTER, "compra", "2026-11-20", 50, "100", "USD", ct=900002, tc="1600")
    _paso(db, bono.id, CABLE, "compra", "2026-11-20", 10, "1000", "ARS", ct=900003, tc="1600")

    owed = _fila(client, sell_in, bono.id)

    assert sorted(f["currency"] for f in owed["invoices"]["by_currency"]) == ["ARS", "USD"]
    assert _moneda(owed["invoices"], "USD")["purchased"] == "25000.00"
    assert _moneda(owed["invoices"], "ARS")["purchased"] == "10000.00"
    # Every invoice in ARS at its own rate: 30,000,000 + 8,000,000 + 10,000 = 38,010,000; x 3.6 % = 1,368,360.
    assert (owed["invoices"]["ars"]["purchased"], owed["invoices"]["ars"]["owed"]) == ("38010000.00", "1368360.00")


def test_a_bonus_with_nothing_yet_reports_empty_parts(client, db, productos, sell_in, admin_user) -> None:
    bono = _bono(db, admin_user)

    owed = _fila(client, sell_in, bono.id)

    assert owed["invoices"]["by_currency"] == [] and owed["stock_on_hand"]["by_currency"] == []
    assert owed["net"]["ars"] == {"units": 0, "purchased": "0.00", "owed": "0.00"}


def test_s1_a_models_bonus_subtracts_only_its_own_models_credit_notes(
    client, db, productos, sell_in, admin_user
) -> None:
    """A bonus loaded by models reaches its items only, at the model's own %: a credit note of another product of the
    same brand does not subtract."""
    bono = _bono(db, admin_user)
    bono.alcance, bono.marca = "modelos", None
    db.add(SellInBonoItem(bono_id=bono.id, item_id=ROUTER, porcentaje=Decimal("5")))
    db.flush()
    _nota_de_credito(db, 900020, ROUTER, "2026-10-20", 2, "100", curr_id=2, tc="1500")
    _nota_de_credito(db, 900021, CABLE, "2026-10-20", 3, "1000", curr_id=1, tc="1500")

    owed = _fila(client, sell_in, bono.id)

    assert owed["credit_notes"]["by_currency"] == [
        {"currency": "USD", "units": 2, "purchased": "200.00", "owed": "10.00"}
    ]


def test_s1_a_capped_bonus_subtracts_a_credit_note_at_the_rate_its_invoices_really_got(
    client, db, productos, sell_in, admin_user
) -> None:
    """GGA advisory: a capped bonus that ran out inside an invoice got less than its full % there (costo SI cut it);
    a return of those units subtracts at that same effective rate, never more than they added. 100 u x USD 200 at an
    effective 1.8 % (cap half used) = USD 360; a return of 10 u at USD 200 subtracts USD 36, not USD 72."""
    bono = _bono(db, admin_user)
    bono.tope_unidades = 50
    db.flush()
    _paso(db, bono.id, ROUTER, "compra", "2026-10-15", 100, "200", "USD", ct=900001, tc="1500")
    db.query(CostoSiPaso).filter(CostoSiPaso.ct_transaction == 900001).update(
        {"sell_ins": [{"origen": "bono", "ref": bono.id, "porcentaje": "1.8000"}]}, synchronize_session=False
    )
    _nota_de_credito(db, 900030, ROUTER, "2026-10-20", 10, "200", curr_id=2, tc="1500")

    owed = _fila(client, sell_in, bono.id)

    assert _moneda(owed["invoices"], "USD")["owed"] == "360.00"
    assert _moneda(owed["credit_notes"], "USD")["owed"] == "36.00"


def test_a_voided_bonus_owes_nothing_and_carries_no_amount(client, db, productos, sell_in, admin_user) -> None:
    """GGA: costo SI applies active bonuses only, so a voided one has no invoices left; its period's credit notes must
    not turn into a negative amount owed."""
    bono = _bono(db, admin_user)
    bono.estado = "anulada"
    db.flush()
    _nota_de_credito(db, 900040, ROUTER, "2026-10-20", 10, "200", curr_id=2, tc="1500")

    [fila] = [
        f
        for f in client.get(BONOS, headers=sell_in, params={"estado": "anulada"}).json()["items"]
        if f["id"] == bono.id
    ]

    assert "amount_owed" not in fila
