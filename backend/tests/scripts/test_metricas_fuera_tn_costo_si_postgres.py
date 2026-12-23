"""sell-in-costo-si T3 PR 9: the GBP sales of Ventas por fuera (anterior) and Tienda Nube cost their product's costo SI,
Costo D (x 1.065) on top: the metric crons (`agregar_metricas_fuera_ml`, `agregar_metricas_tienda_nube`) and the live
listings (`GET /ventas-fuera-ml`, `GET /ventas-tienda-nube`).

Owner L6.2 "costo d va a aplicar sobre costo si"; L18: the cost is in the product's currency; S11: a combo = its
components x quantity; L19: "claro si el combo trae el desglose no tomarlo, si no lo trae sí". The GBP shapes are the
ones read on prod (read-only, 2026-11-20): a combo sold as an association group is a principal line (`it_order` 1,
no item, price 0) plus its component lines; a standalone line has `it_isassociationgroup` false. Invented data.
"""

from __future__ import annotations

import itertools
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Iterator, Optional

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.endpoints import ventas_fuera_ml as ep_fuera

# `.__wrapped__`: the Tienda Nube readers without their ventas_tn.ver_ganancia blanking (tested over HTTP in
# tests/services/metricas_ml_legacy/test_endpoints_http_postgres.py).
from app.api.endpoints import ventas_tienda_nube as ep_tn
from app.models.combo_componente import ComboComponente, ComboComponenteHistorial
from app.models.commercial_transaction import CommercialTransaction
from app.models.costo_d_dirty import CostoDDirty
from app.models.costo_si import CostoSiBackup, CostoSiPaso
from app.models.cur_exch_history import CurExchHistory
from app.models.item_cost_list import ItemCostList
from app.models.item_cost_list_history import ItemCostListHistory
from app.models.item_transaction import ItemTransaction
from app.models.item_transaction_detail import ItemTransactionDetail
from app.models.pricing_constants import PricingConstants
from app.models.producto import ProductoERP
from app.models.tb_branch import TBBranch
from app.models.tb_brand import TBBrand
from app.models.tb_category import TBCategory
from app.models.tb_customer import TBCustomer
from app.models.tb_document_file import TBDocumentFile
from app.models.tb_fiscal_class import TBFiscalClass
from app.models.tb_item import TBItem
from app.models.tb_item_taxes import TBItemTaxes
from app.models.tb_salesman import TBSalesman
from app.models.tb_state import TBState
from app.models.tb_subcategory import TBSubCategory
from app.models.tb_tax_name import TBTaxName
from app.models.tb_tax_number_type import TBTaxNumberType
from app.models.tipo_cambio import TipoCambio
from app.models.vendedor_excluido import VendedorExcluido
from app.models.venta_fuera_ml_metrica import VentaFueraMLMetrica
from app.models.venta_override import VentaFueraMLOverride, VentaTiendaNubeOverride
from app.models.venta_tienda_nube_metrica import VentaTiendaNubeMetrica
from app.scripts import agregar_metricas_fuera_ml as cron_fuera
from app.scripts import agregar_metricas_tienda_nube as cron_tn
from app.services.combos import historial as bom_historial
from app.services.costo_si import despues, lote
from app.services import costo_d_recalculo
from app.services import costo_si_metricas_gbp as metricas_fuera_tn
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

TABLAS = [
    t.__table__
    for t in (
        ItemTransaction,
        CommercialTransaction,
        TBItem,
        ProductoERP,
        TBBrand,
        TBCategory,
        TBSubCategory,
        TBBranch,
        TBSalesman,
        TBCustomer,
        TBDocumentFile,
        TBItemTaxes,
        ItemTransactionDetail,
        TBTaxName,
        TBFiscalClass,
        TBState,
        TBTaxNumberType,
        CurExchHistory,
        TipoCambio,
        ItemCostList,
        ItemCostListHistory,
        CostoSiPaso,
        CostoSiBackup,
        ComboComponente,
        ComboComponenteHistorial,
        VendedorExcluido,
        PricingConstants,
        VentaFueraMLMetrica,
        VentaTiendaNubeMetrica,
        VentaFueraMLOverride,
        VentaTiendaNubeOverride,
        CostoDDirty,
    )
]
STUBS = ["CREATE TABLE usuarios (id INTEGER PRIMARY KEY)"]

DIA = datetime(2026, 10, 5)
DESDE, HASTA = "2026-10-01", "2026-10-31"
DF_FUERA, DF_TN = 1, 113
# NB (USD) costo SI 10 USD, list 12; MOUSE (ARS product, L18) costo SI 5,000 ARS; SIN_SI (USD) list 3 only;
# COMBO = NB + 2 MOUSE (= 20,000 ARS); PC (cat 47) = NB + MOUSE (= 15,000 ARS, L22; its own list 50 USD unused).
# USD at 1,000.
# PC_SIN = NB + SIN_ERP, a component with no `productos_erp` row (unknown cost), like prod PC 4879.
NB, MOUSE, SIN_SI, COMBO, PC, PC_SIN, SIN_ERP = 801, 802, 803, 810, 811, 812, 899
NB_ARS, MOUSE_ARS, COMBO_ARS = Decimal("10000"), Decimal("5000"), Decimal("20000")
D = Decimal("1.065")

_ids = itertools.count(9_000_001)


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema("vf_tn_costo_si", TABLAS, STUBS) as engine:
        yield engine


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    _mundo(engine)
    with sessionmaker(bind=engine, autoflush=False)() as session:
        yield session
    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE tb_item_transactions, tb_commercial_transactions, tb_item, productos_erp, tipo_cambio,"
                " tb_item_cost_list_history, costo_si_pasos, costo_si_backups, combo_componentes, combo_componentes_historial,"
                " ventas_fuera_ml_metricas,"
                " ventas_tienda_nube_metricas, tb_cur_exch_history, ventas_fuera_ml_override,"
                " ventas_tienda_nube_override, pricing_constants, costo_d_dirty"
            )
        )


def _run(engine: Engine, sql: str, **params) -> None:
    with engine.begin() as conn:
        conn.execute(text(sql), params)


def _producto(engine: Engine, item_id: int, moneda: str, lista: Optional[str] = None, cat_id: int = 3) -> None:
    _run(
        engine,
        "INSERT INTO productos_erp (item_id, codigo, descripcion, moneda_costo, costo) VALUES (:i, :c, 'Producto', :m, :l)",
        i=item_id,
        c=f"C{item_id}",
        m=moneda,
        l=lista,
    )
    _run(
        engine,
        "INSERT INTO tb_item (comp_id, item_id, item_code, item_desc, cat_id) VALUES (1, :i, :c, 'Producto Ejemplo', :k)",
        i=item_id,
        c=f"C{item_id}",
        k=cat_id,
    )
    if lista is not None:
        _run(
            engine,
            "INSERT INTO tb_item_cost_list_history (iclh_id, comp_id, coslis_id, item_id, iclh_price, curr_id, iclh_cd)"
            " VALUES (:id, 1, 1, :i, :p, :cu, '2026-09-01')",
            id=next(_ids),
            i=item_id,
            p=Decimal(lista),
            cu=2 if moneda == "USD" else 1,
        )


def _paso(engine: Engine, item_id: int, promedio: str, moneda: str, fecha: str = "2026-10-01", orden: int = 0) -> None:
    _run(
        engine,
        "INSERT INTO costo_si_pasos (item_id, orden, tipo, fecha, cantidad, stock_antes, stock_base, stock_despues,"
        " promedio_usd, moneda) VALUES (:i, :o, 'inicio', :f, 0, 0, 0, 0, :p, :m)",
        i=item_id,
        o=orden,
        f=fecha,
        p=Decimal(promedio),
        m=moneda,
    )


def _mundo(engine: Engine) -> None:
    _producto(engine, NB, "USD", "12")
    _producto(engine, MOUSE, "ARS", "6000")
    _producto(engine, SIN_SI, "USD", "3")
    _producto(engine, COMBO, "USD")
    _producto(engine, PC, "USD", "50", cat_id=47)
    _producto(engine, PC_SIN, "USD", "50", cat_id=47)
    _paso(engine, NB, "10", "USD")
    _paso(engine, MOUSE, "5000", "ARS")
    _run(
        engine,
        "INSERT INTO combo_componentes (combo_item_id, componente_item_id, cantidad) VALUES"
        f" ({COMBO}, {NB}, 1), ({COMBO}, {MOUSE}, 2), ({PC}, {NB}, 1), ({PC}, {MOUSE}, 1),"
        f" ({PC_SIN}, {NB}, 1), ({PC_SIN}, {SIN_ERP}, 1)",
    )
    _run(engine, "INSERT INTO tipo_cambio (fecha, moneda, compra, venta) VALUES ('2026-10-01', 'USD', 1000, 1000)")


def _venta(engine: Engine, df_id: int, lineas: list[dict], dia: datetime = DIA) -> list[int]:
    """One GBP invoice of `dia` (default `DIA`) with `lineas` (`item`, `origen`, `qty`, `precio`, `grupo`, `asoc`,
    `orden`; `origen` = the product in `it_item_id_origin`); their it_transaction."""
    ct = next(_ids)
    _run(
        engine,
        "INSERT INTO tb_commercial_transactions (comp_id, bra_id, ct_transaction, ct_date, cust_id, sm_id, df_id, sd_id,"
        " ct_docnumber) VALUES (1, 1, :ct, :d, 500, 50, :df, 1, 'A-0001')",
        ct=ct,
        d=dia,
        df=df_id,
    )
    ids = []
    for ln in lineas:
        it = next(_ids)
        _run(
            engine,
            "INSERT INTO tb_item_transactions (comp_id, bra_id, it_transaction, ct_transaction, item_id, it_item_id_origin,"
            " it_qty, it_price, it_isassociationgroup, it_isassociation, it_order)"
            " VALUES (1, 1, :it, :ct, :i, :origen, :q, :p, :g, :a, :o)",
            it=it,
            ct=ct,
            i=ln.get("item"),
            origen=ln.get("origen"),
            q=Decimal(ln.get("qty", "1")),
            p=Decimal(ln.get("precio", "100000")),
            g=ln.get("grupo", False),
            a=ln.get("asoc", False),
            o=ln.get("orden", 1),
        )
        ids.append(it)
    return ids


def _grupo(combo: Optional[int], partes: list[tuple[int, str]]) -> list[dict]:
    """A combo as GBP sends it: the principal line (price 0) plus one priced line per component."""
    principal = {"item": combo, "precio": "0", "grupo": True, "asoc": True, "orden": 1}
    return [principal] + [
        {"item": i, "qty": q, "precio": "50000", "grupo": True, "asoc": True, "orden": n}
        for n, (i, q) in enumerate(partes, start=2)
    ]


def _desde_origen(lineas: list[dict]) -> list[dict]:
    """The same lines as GBP sends them in prod (e.g. ct 938097): `item_id` NULL, the product in `it_item_id_origin`."""
    return [{**ln, "item": None, "origen": ln.get("item")} for ln in lineas]


def _cron(db: Session, modulo) -> dict[int, tuple[Decimal, Decimal]]:
    obtener = cron_fuera.obtener_ventas_fuera_ml if modulo is cron_fuera else cron_tn.obtener_ventas_tienda_nube
    filas = obtener(db, f"{DESDE} 00:00:00", f"{HASTA} 23:59:59")
    return {f.it_transaction: (Decimal(f.costo_unitario or 0), Decimal(f.costo_total or 0)) for f in filas}


def _filas_listado(db: Session, endpoint) -> dict[int, dict]:
    if endpoint is ep_fuera:
        filas = ep_fuera.get_ventas_fuera_ml(
            sm_alcance=None,
            ocultas=frozenset(),
            from_date=DESDE,
            to_date=HASTA,
            sucursal=None,
            vendedor=None,
            marca=None,
            cliente=None,
            limit=1000,
            offset=0,
            db=db,
            current_user={},
        )
    else:
        filas = ep_tn.get_ventas_tienda_nube.__wrapped__(
            from_date=DESDE,
            to_date=HASTA,
            sucursal=None,
            vendedor=None,
            marca=None,
            cliente=None,
            limit=1000,
            offset=0,
            db=db,
            current_user={},
        )
    filas = [f if isinstance(f, dict) else f.model_dump() for f in filas]
    return {int(f["id_operacion"]): f for f in filas}


def _listado(db: Session, endpoint) -> dict[int, Decimal]:
    return {i: Decimal(str(f["costo_pesos_sin_iva"])) for i, f in _filas_listado(db, endpoint).items()}


CANALES = [pytest.param(cron_fuera, DF_FUERA, id="fuera"), pytest.param(cron_tn, DF_TN, id="tienda_nube")]
LISTADOS = [pytest.param(ep_fuera, DF_FUERA, id="fuera"), pytest.param(ep_tn, DF_TN, id="tienda_nube")]


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_cron_line_costs_costo_si_in_pesos_with_costo_d_on_top(engine: Engine, db: Session, cron, df_id) -> None:
    nb, mouse, sin_si = _venta(engine, df_id, [{"item": NB, "qty": "2"}, {"item": MOUSE, "qty": "3"}, {"item": SIN_SI}])

    costos = _cron(db, cron)

    assert costos[nb] == (NB_ARS * D, NB_ARS * D * 2)  # 10 USD x 1,000 (list 12 would be 12,780)
    assert costos[mouse] == (MOUSE_ARS * D, MOUSE_ARS * D * 3)  # ARS product: no rate (L18)
    assert costos[sin_si] == (Decimal("3000") * D, Decimal("3000") * D)  # no costo SI: list cost (Q1)


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_cron_combo_line_without_its_breakdown_costs_its_components(engine: Engine, db: Session, cron, df_id) -> None:
    """L19 "si no lo trae sí": a combo product sold as one line."""
    (combo,) = _venta(engine, df_id, [{"item": COMBO}])

    assert _cron(db, cron)[combo] == (COMBO_ARS * D, COMBO_ARS * D)


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_cron_combo_line_with_its_breakdown_costs_0(engine: Engine, db: Session, cron, df_id) -> None:
    """L19 "si el combo trae el desglose no tomarlo": the components are lines of the same sale."""
    combo, nb, mouse = _venta(engine, df_id, [{"item": COMBO}, {"item": NB}, {"item": MOUSE, "qty": "2"}])

    costos = _cron(db, cron)

    assert costos[combo] == (Decimal(0), Decimal(0))
    assert (costos[nb][1], costos[mouse][1]) == (NB_ARS * D, MOUSE_ARS * D * 2)


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_cron_combo_line_with_only_one_loose_component_is_not_broken_down(
    engine: Engine, db: Session, cron, df_id, caplog: pytest.LogCaptureFixture
) -> None:
    """L19: one extra mouse sold next to the combo is not its breakdown: the combo keeps its components' cost."""
    combo, mouse = _venta(engine, df_id, [{"item": COMBO}, {"item": MOUSE}])

    costos = _cron(db, cron)

    assert (costos[combo][1], costos[mouse][1]) == (COMBO_ARS * D, MOUSE_ARS * D)
    # the possible double count of the mouse is logged with the group (GBP transaction), never silent
    (ct,) = db.execute(
        text("SELECT ct_transaction FROM tb_item_transactions WHERE it_transaction = :i"), {"i": combo}
    ).one()
    avisos = [r.getMessage() for r in caplog.records if "partially broken down" in r.getMessage()]
    assert avisos == [
        f"{cron.__name__.split('.')[-1].replace('agregar_metricas_', 'ventas_')}: combo {COMBO} partially broken down"
        f" in group (1, {ct}) (missing components [{NB}]): costed whole and its loose components too"
    ]


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_cron_an_association_group_with_part_of_the_combo_is_logged(
    engine: Engine, db: Session, cron, df_id, caplog: pytest.LogCaptureFixture
) -> None:
    """The group's components are hidden under its principal line (not listing rows): they still count, so a group
    naming the combo with only the notebook is logged with its group, never silent."""
    principal, *_ = _venta(engine, df_id, _grupo(COMBO, [(NB, "1")]))
    (ct,) = db.execute(
        text("SELECT ct_transaction FROM tb_item_transactions WHERE it_transaction = :i"), {"i": principal}
    ).one()

    _cron(db, cron)

    avisos = [r.getMessage() for r in caplog.records if "partially broken down" in r.getMessage()]
    assert (
        len(avisos) == 1
        and f"combo {COMBO} partially broken down in group (1, {ct}) (missing components [{MOUSE}])" in avisos[0]
    )


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_cron_a_full_breakdown_or_a_combo_alone_logs_nothing(
    engine: Engine, db: Session, cron, df_id, caplog: pytest.LogCaptureFixture
) -> None:
    _venta(engine, df_id, [{"item": COMBO}, {"item": NB}, {"item": MOUSE, "qty": "2"}])
    _venta(engine, df_id, [{"item": COMBO}])

    _cron(db, cron)

    assert [r for r in caplog.records if "partially broken down" in r.getMessage()] == []


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_cron_group_whose_principal_is_the_combo_sums_only_the_breakdown(
    engine: Engine, db: Session, cron, df_id
) -> None:
    """L19 inside an association group: the principal line names the combo and its components follow."""
    principal, *_ = _venta(engine, df_id, _grupo(COMBO, [(NB, "1"), (MOUSE, "2")]))

    assert _cron(db, cron)[principal][1] == (NB_ARS + 2 * MOUSE_ARS) * D  # the combo itself is not added again


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_cron_group_as_gbp_sends_it_today_costs_its_components(engine: Engine, db: Session, cron, df_id) -> None:
    """The prod shape (principal without item, cost 0): the group = its components' costo SI."""
    principal, *_ = _venta(engine, df_id, _grupo(None, [(NB, "1"), (MOUSE, "2")]))

    assert _cron(db, cron)[principal][1] == (NB_ARS + 2 * MOUSE_ARS) * D


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_cron_group_total_without_costo_si_stays_what_it_was(engine: Engine, db: Session, cron, df_id) -> None:
    """Regression: components with list cost only and a principal that cost 0 -> today's total (list x rate)."""
    _run(engine, "DELETE FROM costo_si_pasos")
    principal, *_ = _venta(engine, df_id, _grupo(None, [(NB, "1"), (SIN_SI, "2")]))

    assert _cron(db, cron)[principal][1] == (Decimal("12000") + 2 * Decimal("3000")) * D


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_cron_a_pc_costs_the_sum_of_its_components(engine: Engine, db: Session, cron, df_id) -> None:
    """L22 ("las pcs son la suma de sus componentes el costo"): a PC sold as one line costs NB + MOUSE, never its own
    list cost (50 USD)."""
    (pc,) = _venta(engine, df_id, [{"item": PC}])

    assert _cron(db, cron)[pc][1] == (NB_ARS + MOUSE_ARS) * D


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_cron_a_pc_sold_with_its_parts_costs_0_like_a_combo(engine: Engine, db: Session, cron, df_id) -> None:
    """L22 + L19: a PC is costed like a combo, so with its parts as lines of the same sale its own line costs 0 and
    the parts carry the cost: never counted twice."""
    pc, nb, mouse = _venta(engine, df_id, [{"item": PC}, {"item": NB}, {"item": MOUSE}])

    costos = _cron(db, cron)

    assert costos[pc] == (Decimal(0), Decimal(0))
    assert (costos[nb][1], costos[mouse][1]) == (NB_ARS * D, MOUSE_ARS * D)


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_cron_group_whose_lines_carry_the_product_only_in_it_item_id_origin_costs_its_components(
    engine: Engine, db: Session, cron, df_id
) -> None:
    """Prod shape (T4 final dry-run, 5 fuera sales costed 0): every line of the group has `item_id` NULL and its
    product in `it_item_id_origin`; the group still costs its components' costo SI, never 0."""
    principal, *_ = _venta(engine, df_id, _desde_origen(_grupo(COMBO, [(NB, "1"), (MOUSE, "2")])))

    assert _cron(db, cron)[principal][1] == (NB_ARS + 2 * MOUSE_ARS) * D


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_cron_pc_group_from_it_item_id_origin_with_an_unknown_component_is_unknown_never_0(
    engine: Engine, db: Session, cron, df_id
) -> None:
    """Prod PC 4879: a PC whose parts come as lines of its group from `it_item_id_origin`, one part with no cost
    anywhere: the group's cost is unknown (NULL), never 0 and never the known part alone."""
    principal, *_ = _venta(engine, df_id, _desde_origen(_grupo(PC_SIN, [(NB, "1"), (SIN_ERP, "1")])))

    assert _cron_nulos(db, cron)[principal] is None


def test_cron_stores_the_costo_si_cost_and_currency(engine: Engine, db: Session) -> None:
    (mouse,) = _venta(engine, DF_FUERA, [{"item": MOUSE, "qty": "2", "precio": "20000"}])

    cron_fuera.process_and_insert(db, cron_fuera.obtener_ventas_fuera_ml(db, f"{DESDE} 00:00:00", f"{HASTA} 23:59:59"))

    fila = db.execute(
        text("SELECT costo_total, moneda_costo FROM ventas_fuera_ml_metricas WHERE it_transaction = :i"), {"i": mouse}
    ).one()
    assert (Decimal(fila.costo_total), fila.moneda_costo) == (MOUSE_ARS * D * 2, "ARS")


@pytest.mark.parametrize("endpoint,df_id", LISTADOS)
def test_live_listing_costs_costo_si_with_costo_d_and_l19(engine: Engine, db: Session, endpoint, df_id) -> None:
    nb, sin_si = _venta(engine, df_id, [{"item": NB, "qty": "2"}, {"item": SIN_SI}])
    (combo,) = _venta(engine, df_id, [{"item": COMBO}])  # alone: no component in its sale
    principal, *_ = _venta(engine, df_id, _grupo(COMBO, [(NB, "1"), (MOUSE, "2")]))
    combo_suelto, nb2, mouse2 = _venta(engine, df_id, [{"item": COMBO}, {"item": NB}, {"item": MOUSE, "qty": "2"}])

    costos = _listado(db, endpoint)

    assert costos[nb] == NB_ARS * D * 2
    assert costos[sin_si] == Decimal("3000") * D
    assert costos[combo] == COMBO_ARS * D  # no breakdown in its sale
    assert costos[principal] == (NB_ARS + 2 * MOUSE_ARS) * D  # group: the combo line is not added again
    assert costos[combo_suelto] == Decimal(0)  # its breakdown is in the same sale
    assert (costos[nb2], costos[mouse2]) == (NB_ARS * D, MOUSE_ARS * D * 2)


@pytest.mark.parametrize("cron", [pytest.param(cron_fuera, id="fuera"), pytest.param(cron_tn, id="tienda_nube")])
def test_cron_stores_the_same_rate_it_costs_with(engine: Engine, db: Session, cron) -> None:
    """One rate per row: a later rate row with venta 0 is skipped by the cost AND by cotizacion_dolar; without any
    rate on or before the date neither has one: the cost is unknown (NULL, interface §7), never 0."""
    _run(engine, "INSERT INTO tipo_cambio (fecha, moneda, compra, venta) VALUES ('2026-10-04', 'USD', 0, 0)")
    df_id = DF_FUERA if cron is cron_fuera else DF_TN
    (nb,) = _venta(engine, df_id, [{"item": NB}])
    obtener = cron.obtener_ventas_fuera_ml if cron is cron_fuera else cron.obtener_ventas_tienda_nube
    (fila,) = [f for f in obtener(db, f"{DESDE} 00:00:00", f"{HASTA} 23:59:59") if f.it_transaction == nb]

    assert (Decimal(fila.cotizacion_dolar), Decimal(fila.costo_unitario)) == (Decimal("1000"), NB_ARS * D)

    _run(engine, "DELETE FROM tipo_cambio")
    (fila,) = [f for f in obtener(db, f"{DESDE} 00:00:00", f"{HASTA} 23:59:59") if f.it_transaction == nb]

    assert (fila.cotizacion_dolar, fila.costo_unitario, fila.costo_total) == (None, None, None)


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_cron_an_unknown_cost_is_stored_null_without_ganancia_and_logged(
    engine: Engine, db: Session, cron, df_id, caplog: pytest.LogCaptureFixture
) -> None:
    """Interface §7: no USD rate on the sale date -> a USD product's cost is unknown: NULL cost, ganancia and markup in
    the metrics row, a warning naming the line; never a 0 cost (which read as a 100% margin)."""
    _run(engine, "DELETE FROM tipo_cambio")
    (nb,) = _venta(engine, df_id, [{"item": NB, "precio": "20000"}])
    tabla = "ventas_fuera_ml_metricas" if cron is cron_fuera else "ventas_tienda_nube_metricas"
    obtener = cron.obtener_ventas_fuera_ml if cron is cron_fuera else cron.obtener_ventas_tienda_nube

    cron.process_and_insert(db, obtener(db, f"{DESDE} 00:00:00", f"{HASTA} 23:59:59"))

    fila = db.execute(
        text(f"SELECT costo_unitario, costo_total, ganancia, markup_porcentaje FROM {tabla} WHERE it_transaction = :i"),
        {"i": nb},
    ).one()
    assert tuple(fila) == (None, None, None, None)
    assert any(
        f"unknown cost for item {NB} in transaction" in r.getMessage() and f"(line {nb})" in r.getMessage()
        for r in caplog.records
    )


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_cron_a_group_with_one_unknown_component_has_an_unknown_cost_not_a_partial_sum(
    engine: Engine, db: Session, cron, df_id
) -> None:
    """A group whose components are NB (USD, no rate now) and MOUSE (ARS, known): its cost is unknown, never the
    mouse alone (the notebook passed as 0)."""
    _run(engine, "DELETE FROM tipo_cambio")
    principal, *_ = _venta(engine, df_id, _grupo(None, [(NB, "1"), (MOUSE, "2")]))

    assert _cron_nulos(db, cron)[principal] is None


@pytest.mark.parametrize("endpoint,df_id", LISTADOS)
def test_live_listing_an_unknown_cost_stays_none(engine: Engine, db: Session, endpoint, df_id) -> None:
    _run(engine, "DELETE FROM tipo_cambio")
    (nb,) = _venta(engine, df_id, [{"item": NB}])
    (mouse,) = _venta(engine, df_id, [{"item": MOUSE}])

    filas = _filas_listado(db, endpoint)

    assert filas[nb]["costo_pesos_sin_iva"] is None and filas[nb]["markup"] is None
    assert Decimal(str(filas[mouse]["costo_pesos_sin_iva"])) == MOUSE_ARS * D  # ARS product: no rate needed (L18)
    if endpoint is ep_tn:
        assert filas[nb]["ganancia"] is None


def _cron_nulos(db: Session, modulo) -> dict[int, Optional[Decimal]]:
    obtener = cron_fuera.obtener_ventas_fuera_ml if modulo is cron_fuera else cron_tn.obtener_ventas_tienda_nube
    filas = obtener(db, f"{DESDE} 00:00:00", f"{HASTA} 23:59:59")
    return {f.it_transaction: f.costo_total for f in filas}


def _operaciones(db: Session, cron) -> tuple[list[dict], type]:
    if cron is cron_fuera:
        filas = ep_fuera.get_operaciones_desde_metricas(
            sm_alcance=None,
            ocultas=frozenset(),
            from_date=DESDE,
            to_date=HASTA,
            sucursal=None,
            vendedor=None,
            marca=None,
            solo_sin_costo=False,
            search=None,
            limit=1000,
            offset=0,
            db=db,
            current_user={},
        )
        return filas, ep_fuera.OperacionFueraMLResponse
    filas = ep_tn.get_operaciones_tn_desde_metricas.__wrapped__(
        from_date=DESDE,
        to_date=HASTA,
        sucursal=None,
        vendedor=None,
        marca=None,
        solo_sin_costo=False,
        search=None,
        limit=1000,
        offset=0,
        db=db,
        current_user={},
    )
    return filas, ep_tn.OperacionTiendaNubeResponse


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_operations_list_and_detail_show_an_unknown_cost_as_unknown_not_0(
    engine: Engine, db: Session, cron, df_id
) -> None:
    """The metrics-based list and detail return None for an unknown cost and its ganancia (the screen shows sin costo
    / —), through the response schema; a known cost keeps its value."""
    _run(engine, "DELETE FROM tipo_cambio")
    (nb,) = _venta(engine, df_id, [{"item": NB, "precio": "20000"}])  # USD, no rate: unknown
    (mouse,) = _venta(engine, df_id, [{"item": MOUSE, "precio": "20000"}])  # ARS: known
    obtener = cron.obtener_ventas_fuera_ml if cron is cron_fuera else cron.obtener_ventas_tienda_nube
    cron.process_and_insert(db, obtener(db, f"{DESDE} 00:00:00", f"{HASTA} 23:59:59"))

    filas, esquema = _operaciones(db, cron)
    por_id = {f["id_operacion"]: esquema.model_validate(f) for f in filas}

    assert (por_id[nb].costo_unitario, por_id[nb].costo_pesos_sin_iva, por_id[nb].ganancia) == (None, None, None)
    assert por_id[mouse].costo_pesos_sin_iva == pytest.approx(float(MOUSE_ARS * D))
    assert por_id[mouse].ganancia is not None

    tabla = "ventas_fuera_ml_metricas" if cron is cron_fuera else "ventas_tienda_nube_metricas"
    (metrica_id,) = db.execute(text(f"SELECT id FROM {tabla} WHERE it_transaction = :i"), {"i": nb}).one()
    alcance = (
        {"sm_alcance": None, "ocultas": frozenset()} if cron is cron_fuera else {}
    )  # every seller (S2 has its own tests)
    detalle = (ep_fuera.get_metrica_detalle if cron is cron_fuera else ep_tn.get_metrica_detalle_tn.__wrapped__)(
        metrica_id=metrica_id, db=db, current_user={}, **alcance
    )
    assert (detalle["costo_unitario"], detalle["costo_total"], detalle["ganancia"]) == (None, None, None)


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_operations_list_keeps_a_stored_0_cost_as_0(engine: Engine, db: Session, cron, df_id) -> None:
    """Rows stored before this change carry 0 for "sin costo": they still read 0 (the screen already shows it as sin
    costo); only NULL reads as None."""
    (mouse,) = _venta(engine, df_id, [{"item": MOUSE, "precio": "20000"}])
    obtener = cron.obtener_ventas_fuera_ml if cron is cron_fuera else cron.obtener_ventas_tienda_nube
    cron.process_and_insert(db, obtener(db, f"{DESDE} 00:00:00", f"{HASTA} 23:59:59"))
    tabla = "ventas_fuera_ml_metricas" if cron is cron_fuera else "ventas_tienda_nube_metricas"
    _run(engine, f"UPDATE {tabla} SET costo_unitario = 0, costo_total = 0 WHERE it_transaction = :i", i=mouse)

    filas, _ = _operaciones(db, cron)

    (fila,) = [f for f in filas if f["id_operacion"] == mouse]
    assert (fila["costo_unitario"], fila["costo_pesos_sin_iva"]) == (0.0, 0.0)


# --- After a costo SI recompute (owner L15): the stored metrics of the product are re-costed from the changed date ---

CAMBIO = date(2026, 10, 4)  # NB's costo SI goes from 10 to 20 USD on this date
ANTES, DESPUES = datetime(2026, 10, 3), datetime(2026, 10, 5)


def _tabla(cron) -> str:
    return "ventas_fuera_ml_metricas" if cron is cron_fuera else "ventas_tienda_nube_metricas"


def _guardar(db: Session, cron) -> None:
    obtener = cron.obtener_ventas_fuera_ml if cron is cron_fuera else cron.obtener_ventas_tienda_nube
    cron.process_and_insert(db, obtener(db, f"{DESDE} 00:00:00", f"{HASTA} 23:59:59"))


def _fila(db: Session, cron, it: int):
    return db.execute(
        text(
            "SELECT costo_unitario, costo_total, moneda_costo, cotizacion_dolar, ganancia, markup_porcentaje,"
            f" monto_total, {'comision_monto' if cron is cron_tn else 'NULL'} AS comision FROM {_tabla(cron)}"
            " WHERE it_transaction = :i"
        ),
        {"i": it},
    ).one()


def _backups(db: Session) -> list:
    return db.execute(text("SELECT item_id, desde, motivo, pasos FROM costo_si_backups ORDER BY id")).all()


def _recostear(db: Session, cron, item_id: int = NB, desde: date = CAMBIO) -> None:
    fn = metricas_fuera_tn.recostear_fuera if cron is cron_fuera else metricas_fuera_tn.recostear_tn
    fn(db, item_id, desde)
    db.commit()


def _esperado(cron, fila, costo_total: Decimal) -> tuple[Decimal, Decimal]:
    """The cron's own ganancia and markup for `costo_total` (fuera: venta - costo; TN: minus its stored commission)."""
    base = costo_total + (fila.comision or 0)
    return (fila.monto_total - base).quantize(Decimal("0.01")), ((fila.monto_total / base - 1) * 100).quantize(
        Decimal("0.01")
    )


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_despues_recosts_the_stored_metrics_of_the_product_from_the_changed_date(
    engine: Engine, db: Session, cron, df_id
) -> None:
    (antes,) = _venta(engine, df_id, [{"item": NB, "precio": "30000"}], dia=ANTES)
    (despues_,) = _venta(engine, df_id, [{"item": NB, "precio": "30000"}], dia=DESPUES)
    (otro,) = _venta(engine, df_id, [{"item": MOUSE, "precio": "30000"}], dia=DESPUES)
    _guardar(db, cron)
    previa, del_otro = _fila(db, cron, despues_), _fila(db, cron, otro)
    _paso(engine, NB, "20", "USD", fecha="2026-10-04", orden=1)
    # a sentinel on the earlier sale: re-costing it would be visible
    _run(engine, f"UPDATE {_tabla(cron)} SET costo_total = 1 WHERE it_transaction = :i", i=antes)

    _recostear(db, cron)

    nueva = _fila(db, cron, despues_)
    costo = Decimal("20000") * D
    assert (nueva.costo_unitario, nueva.costo_total, nueva.moneda_costo, nueva.cotizacion_dolar) == (
        costo,
        costo,
        "USD",
        Decimal("1000"),
    )
    assert (nueva.ganancia, nueva.markup_porcentaje) == _esperado(cron, nueva, costo)
    # D4: the sale itself is untouched (price, commission)
    assert (nueva.monto_total, nueva.comision) == (previa.monto_total, previa.comision)
    # before the changed date, and another product: untouched
    assert _fila(db, cron, antes).costo_total == Decimal("1.00")
    assert tuple(_fila(db, cron, otro)) == tuple(del_otro)
    # the previous values were backed up first
    ((item_id, desde, motivo, pasos),) = _backups(db)
    assert (item_id, desde, motivo) == (NB, CAMBIO, _tabla(cron))
    assert [(p["it_transaction"], Decimal(str(p["costo_total"])), Decimal(str(p["ganancia"]))) for p in pasos] == [
        (despues_, previa.costo_total, previa.ganancia)
    ]


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_despues_recosts_only_the_product_lines_of_a_shared_invoice(engine: Engine, db: Session, cron, df_id) -> None:
    """Another product on the same invoice keeps its stored cost (a manual one included); a GBP group whose
    components include the product is re-costed, even when its principal is not a combo of it."""
    nb, otro, principal, *_ = _venta(
        engine,
        df_id,
        [{"item": NB, "precio": "30000"}, {"item": MOUSE, "precio": "30000"}] + _grupo(None, [(NB, "1"), (MOUSE, "2")]),
        dia=DESPUES,
    )
    _guardar(db, cron)
    _run(engine, f"UPDATE {_tabla(cron)} SET costo_total = 7 WHERE it_transaction = :i", i=otro)  # a manual cost
    del_otro = _fila(db, cron, otro)
    _paso(engine, NB, "20", "USD", fecha="2026-10-04", orden=1)

    _recostear(db, cron)

    assert tuple(_fila(db, cron, otro)) == tuple(del_otro)
    assert _fila(db, cron, nb).costo_total == Decimal("20000") * D
    assert _fila(db, cron, principal).costo_total == _cron(db, cron)[principal][1].quantize(Decimal("0.01"))
    ((_, _, _, pasos),) = _backups(db)
    assert otro not in {p["it_transaction"] for p in pasos}


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_despues_a_price_0_ungrouped_line_keeps_its_own_cost(engine: Engine, db: Session, cron, df_id) -> None:
    """Live-GBP study §8: a $0 line outside any combo is its own row at its own costo SI (the free mouse of a notebook
    sale), so a new cost of the notebook does not move it."""
    _, cero = _venta(engine, df_id, [{"item": NB, "precio": "30000"}, {"item": MOUSE, "precio": "0"}], dia=DESPUES)
    _guardar(db, cron)
    _paso(engine, NB, "20", "USD", fecha="2026-10-04", orden=1)

    _recostear(db, cron)

    assert _fila(db, cron, cero).costo_total == (MOUSE_ARS * D).quantize(Decimal("0.01"))


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_despues_a_second_call_with_nothing_changed_writes_nothing(engine: Engine, db: Session, cron, df_id) -> None:
    _venta(engine, df_id, [{"item": NB, "precio": "30000"}], dia=DESPUES)
    _guardar(db, cron)
    _paso(engine, NB, "20", "USD", fecha="2026-10-04", orden=1)
    _recostear(db, cron)

    _recostear(db, cron)

    assert len(_backups(db)) == 1


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_despues_recosts_the_combos_that_contain_the_product(engine: Engine, db: Session, cron, df_id) -> None:
    """S11: a loose combo and a GBP group naming the combo are costed from NB's costo SI, so they move with it."""
    (suelto,) = _venta(engine, df_id, [{"item": COMBO}], dia=DESPUES)
    principal, *_ = _venta(engine, df_id, _grupo(COMBO, [(NB, "1"), (MOUSE, "2")]), dia=DESPUES)
    _guardar(db, cron)
    _paso(engine, NB, "20", "USD", fecha="2026-10-04", orden=1)

    _recostear(db, cron)

    # COMBO = NB (20 USD x 1,000) + 2 MOUSE (5,000 ARS), with Costo D
    assert _fila(db, cron, suelto).costo_total == Decimal("30000") * D
    assert _fila(db, cron, principal).costo_total == Decimal("30000") * D


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_despues_recosts_a_group_from_it_item_id_origin_to_its_components_never_0(
    engine: Engine, db: Session, cron, df_id
) -> None:
    """What the T4 deploy does to prod's 5 fuera sales: a stored group whose lines carry the product only in
    `it_item_id_origin` is re-costed to its components' new costo SI, not overwritten with 0."""
    principal, *_ = _venta(engine, df_id, _desde_origen(_grupo(COMBO, [(NB, "1"), (MOUSE, "2")])), dia=DESPUES)
    _guardar(db, cron)
    _paso(engine, NB, "20", "USD", fecha="2026-10-04", orden=1)

    _recostear(db, cron)

    assert _fila(db, cron, principal).costo_total == Decimal("30000") * D


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_despues_an_unknown_new_cost_is_stored_null_never_0(engine: Engine, db: Session, cron, df_id) -> None:
    """Interface §7: without a USD rate the new cost is unknown: NULL cost, ganancia and markup, not 0."""
    (venta,) = _venta(engine, df_id, [{"item": NB, "precio": "30000"}], dia=DESPUES)
    _guardar(db, cron)
    _run(engine, "DELETE FROM tipo_cambio")

    _recostear(db, cron)

    fila = _fila(db, cron, venta)
    assert (fila.costo_unitario, fila.costo_total, fila.cotizacion_dolar, fila.ganancia, fila.markup_porcentaje) == (
        None,
        None,
        None,
        None,
        None,
    )
    assert len(_backups(db)) == 1


SERVICIO = 820  # a GBP Servicios item (cat 67) with a placeholder list cost, like 2954 'Descuento pago tienda nube'


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_despues_a_service_row_with_an_old_cost_gets_no_cost_and_keeps_its_monto_in_ganancia(
    engine: Engine, db: Session, cron, df_id
) -> None:
    """handoffs/descuento-tn-costo-negativo.md decision (2): re-costing a Servicios row still holding the old
    placeholder cost (before the repair) stores cost and markup NULL and ganancia = monto (TN: less the commission),
    never a NULL ganancia and never a cost <= 0."""
    _producto(engine, SERVICIO, "USD", "0.5", cat_id=67)
    (venta,) = _venta(engine, df_id, [{"item": SERVICIO, "qty": "-1", "precio": "5000"}], dia=DESPUES)
    _guardar(db, cron)
    _run(
        engine,
        f"UPDATE {_tabla(cron)} SET costo_unitario = 532.5, costo_total = -532.5, moneda_costo = 'USD',"
        " ganancia = monto_total + 532.5, markup_porcentaje = NULL WHERE it_transaction = :i",
        i=venta,
    )

    _recostear(db, cron, item_id=SERVICIO)

    fila = _fila(db, cron, venta)
    assert (fila.costo_unitario, fila.costo_total, fila.markup_porcentaje) == (None, None, None)
    assert fila.ganancia == (fila.monto_total - (fila.comision or 0)).quantize(Decimal("0.01"))
    assert fila.monto_total == Decimal("-5000.00")


def test_despues_both_metrics_callbacks_are_registered() -> None:
    despues._cargar()

    assert despues._CALLBACKS["ventas_fuera_ml_metricas"] is metricas_fuera_tn.recostear_fuera
    assert despues._CALLBACKS["ventas_tienda_nube_metricas"] is metricas_fuera_tn.recostear_tn


# --- Owner L0212-gbp-18: "lo que puede pasar es que si hoy cambia el costo me recalcules una venta de ayer". A stored
# sale is re-costed only by a change effective on or before its date; a change effective later never touches it. ---

LUEGO = "2026-10-06"  # the day after DIA's sales ("today" for a sale of "yesterday")


def _costos_guardados(db: Session, cron, it: int) -> tuple:
    f = _fila(db, cron, it)
    return (f.costo_unitario, f.costo_total, f.moneda_costo, f.cotizacion_dolar, f.ganancia, f.markup_porcentaje)


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_rule_a_costo_si_change_effective_after_the_sale_leaves_it_on_cron_rerun_and_follow_up(
    engine: Engine, db: Session, cron, df_id
) -> None:
    (venta,) = _venta(engine, df_id, [{"item": NB, "precio": "30000"}])
    _guardar(db, cron)
    previa = _costos_guardados(db, cron, venta)
    _paso(engine, NB, "20", "USD", fecha=LUEGO, orden=1)

    _guardar(db, cron)
    _recostear(db, cron, desde=date.fromisoformat(LUEGO))

    assert _costos_guardados(db, cron, venta) == previa
    assert _backups(db) == []


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_rule_a_costo_si_change_effective_from_n_recosts_the_sales_from_n_only(
    engine: Engine, db: Session, cron, df_id
) -> None:
    (antes,) = _venta(engine, df_id, [{"item": NB, "precio": "30000"}], dia=ANTES)
    (desde_n,) = _venta(engine, df_id, [{"item": NB, "precio": "30000"}], dia=DESPUES)
    _guardar(db, cron)
    previa = _costos_guardados(db, cron, antes)
    _paso(engine, NB, "20", "USD", fecha=CAMBIO.isoformat(), orden=1)

    _guardar(db, cron)

    assert _costos_guardados(db, cron, antes) == previa
    assert _fila(db, cron, desde_n).costo_total == Decimal("20000") * D


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_rule_a_usd_rate_dated_after_the_sale_leaves_it(engine: Engine, db: Session, cron, df_id) -> None:
    (venta,) = _venta(engine, df_id, [{"item": NB, "precio": "30000"}])
    _guardar(db, cron)
    previa = _costos_guardados(db, cron, venta)
    _run(engine, f"INSERT INTO tipo_cambio (fecha, moneda, compra, venta) VALUES ('{LUEGO}', 'USD', 1500, 1500)")

    _guardar(db, cron)

    assert _costos_guardados(db, cron, venta) == previa


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_rule_a_list_cost_dated_after_the_sale_leaves_it(engine: Engine, db: Session, cron, df_id) -> None:
    (venta,) = _venta(engine, df_id, [{"item": SIN_SI, "precio": "30000"}])
    _guardar(db, cron)
    previa = _costos_guardados(db, cron, venta)
    _run(
        engine,
        "INSERT INTO tb_item_cost_list_history (iclh_id, comp_id, coslis_id, item_id, iclh_price, curr_id, iclh_cd)"
        f" VALUES (:id, 1, 1, :i, 9, 2, '{LUEGO}')",
        id=next(_ids),
        i=SIN_SI,
    )

    _guardar(db, cron)

    assert _costos_guardados(db, cron, venta) == previa


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_rule_a_cents_drift_of_the_same_costo_si_rewrites_nothing(engine: Engine, db: Session, cron, df_id) -> None:
    """handoffs/costo-ml-cambios-post-rollout.md: the daily costo SI recompute rewrites a step with a precision
    drift (22.7531 -> 22.7527 USD, same rate). The same costo SI and rate on the sale date: the stored cost stays."""
    (venta,) = _venta(engine, df_id, [{"item": NB, "precio": "30000"}])
    _guardar(db, cron)
    previa = _costos_guardados(db, cron, venta)
    _run(engine, "UPDATE costo_si_pasos SET promedio_usd = 10.0004 WHERE item_id = :i", i=NB)

    _guardar(db, cron)
    _recostear(db, cron, desde=date(2026, 10, 1))

    assert _costos_guardados(db, cron, venta) == previa
    assert _backups(db) == []


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_rule_a_real_costo_si_change_on_the_sale_date_still_recosts(engine: Engine, db: Session, cron, df_id) -> None:
    """The drift tolerance (0.01 %) never hides a real change of the sale date's costo SI."""
    (venta,) = _venta(engine, df_id, [{"item": NB, "precio": "30000"}])
    _guardar(db, cron)
    _run(engine, "UPDATE costo_si_pasos SET promedio_usd = 10.01 WHERE item_id = :i", i=NB)

    _recostear(db, cron, desde=date(2026, 10, 1))

    assert _fila(db, cron, venta).costo_total == Decimal("10010") * D


def test_rule_tn_rerun_keeps_the_commission_in_force_on_the_sale_date(engine: Engine, db: Session) -> None:
    """The Tienda Nube commission of a sale is the one in force on its date, not today's (L0212-gbp-18)."""
    db.add_all(
        [
            PricingConstants(fecha_desde=date(2026, 1, 1), comision_tienda_nube=Decimal("2")),
            PricingConstants(fecha_desde=date.fromisoformat(LUEGO), comision_tienda_nube=Decimal("5")),
        ]
    )
    db.commit()
    (venta,) = _venta(engine, DF_TN, [{"item": NB, "precio": "30000"}])

    _guardar(db, cron_tn)

    fila = _fila(db, cron_tn, venta)
    assert fila.comision == Decimal("600.00")  # 2 % of 30,000
    assert (fila.ganancia, fila.markup_porcentaje) == _esperado(cron_tn, fila, fila.costo_total)


@pytest.fixture
def bom_con_historia(engine: Engine) -> Iterator[None]:
    """The bill of materials with its dated history, as the migration leaves it: today's pairs in force since always,
    and the trigger that dates every later edit (`combos.historial`). Removed afterwards: the other tests run without
    history (the reader then falls back to `combo_componentes`)."""
    _run(engine, bom_historial.BACKFILL_SQL)
    _run(engine, bom_historial.UPGRADE_SQL)
    try:
        yield
    finally:
        _run(engine, bom_historial.DOWNGRADE_SQL)


def _editar_bom(engine: Engine) -> None:
    """Today the combo takes 5 MOUSE instead of 2 (NB + 5 MOUSE = 35,000 ARS)."""
    _run(
        engine,
        "UPDATE combo_componentes SET cantidad = 5 WHERE combo_item_id = :c AND componente_item_id = :m",
        c=COMBO,
        m=MOUSE,
    )


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_rule_a_bom_edited_after_the_sale_leaves_the_combo_sale(
    engine: Engine, db: Session, bom_con_historia, cron, df_id
) -> None:
    """A bill of materials edited today is not a cost change in force on an earlier sale date (L0212-gbp-18): neither
    the cron rerun nor the costo SI follow-up re-costs yesterday's combo sale."""
    (venta,) = _venta(engine, df_id, [{"item": COMBO}])
    _guardar(db, cron)
    previa = _costos_guardados(db, cron, venta)
    assert _fila(db, cron, venta).costo_total == COMBO_ARS * D

    _editar_bom(engine)
    _guardar(db, cron)
    _recostear(db, cron, item_id=COMBO, desde=date(2026, 10, 1))

    assert _costos_guardados(db, cron, venta) == previa
    assert db.execute(text("SELECT count(*) FROM costo_si_backups")).scalar() == 0


@pytest.mark.parametrize("paso", ["cron", "seguimiento"])
@pytest.mark.parametrize("cron,df_id", CANALES)
def test_rule_a_quantity_change_at_the_same_unit_cost_rewrites_the_total(
    engine: Engine, db: Session, cron, df_id, paso
) -> None:
    """The drift guard compares the whole cost, not only the unit one: the same unit cost on a line whose quantity
    changed (1 -> 2) is a new total, written by the cron rerun and by the costo SI follow-up alike."""
    (venta,) = _venta(engine, df_id, [{"item": NB, "precio": "30000"}])
    _guardar(db, cron)
    assert _fila(db, cron, venta).costo_total == NB_ARS * D
    _run(engine, "UPDATE tb_item_transactions SET it_qty = 2 WHERE it_transaction = :t", t=venta)

    if paso == "cron":
        _guardar(db, cron)
    else:
        _recostear(db, cron, desde=date(2026, 10, 1))

    fila = _fila(db, cron, venta)
    assert fila.costo_total == 2 * NB_ARS * D
    assert fila.costo_unitario * 2 == fila.costo_total


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_rule_a_bom_edited_today_costs_todays_combo_sale_with_it(
    engine: Engine, db: Session, bom_con_historia, cron, df_id
) -> None:
    """The edit is in force from today: a combo sold today is costed with the new bill of materials."""
    hoy = datetime.combine(date.today(), time(12))
    (venta,) = _venta(engine, df_id, [{"item": COMBO}], dia=hoy)
    _editar_bom(engine)

    obtener = cron.obtener_ventas_fuera_ml if cron is cron_fuera else cron.obtener_ventas_tienda_nube
    cron.process_and_insert(db, obtener(db, f"{hoy.date()} 00:00:00", f"{hoy.date()} 23:59:59"))

    assert _fila(db, cron, venta).costo_total == Decimal("35000") * D


def test_bom_history_dates_every_edit_and_keeps_the_last_of_the_day(
    engine: Engine, db: Session, bom_con_historia
) -> None:
    """The trigger: a change closes the old version today and opens the new one; a second change the same day
    replaces today's version; a removal closes it; a write that changes nothing adds no version."""
    _editar_bom(engine)
    _run(
        engine,
        "UPDATE combo_componentes SET cantidad = 7 WHERE combo_item_id = :c AND componente_item_id = :m",
        c=COMBO,
        m=MOUSE,
    )
    _run(engine, "UPDATE combo_componentes SET updated_at = now() WHERE combo_item_id = :c", c=COMBO)
    _run(engine, "DELETE FROM combo_componentes WHERE combo_item_id = :c AND componente_item_id = :n", c=COMBO, n=NB)

    hoy = date.today()
    filas = db.execute(
        text(
            "SELECT componente_item_id, cantidad, desde, hasta FROM combo_componentes_historial"
            " WHERE combo_item_id = :c ORDER BY componente_item_id, desde NULLS FIRST"
        ),
        {"c": COMBO},
    ).all()
    assert [tuple(f) for f in filas] == [
        (NB, Decimal("1.0000"), None, hoy),
        (MOUSE, Decimal("2.0000"), None, hoy),
        (MOUSE, Decimal("7.0000"), hoy, None),
    ]


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_rule_a_combo_first_written_today_still_costs_an_earlier_sale_with_its_parts(
    engine: Engine, db: Session, bom_con_historia, cron, df_id
) -> None:
    """A combo `combos.sync` writes for the first time today (created in the ERP late yesterday, or new with older
    sales) has no version in force before today: its first version counts since always, so yesterday's sale is still
    a combo costed with its parts, not with the combo's own list cost."""
    _run(engine, "DELETE FROM combo_componentes_historial WHERE combo_item_id = :c", c=COMBO)
    _run(engine, "CREATE TABLE bom_copia AS SELECT * FROM combo_componentes WHERE combo_item_id = :c", c=COMBO)
    _run(engine, "DELETE FROM combo_componentes WHERE combo_item_id = :c", c=COMBO)
    _run(engine, "INSERT INTO combo_componentes SELECT * FROM bom_copia")
    _run(engine, "DROP TABLE bom_copia")
    with engine.connect() as conn:  # never in `db`: an open read would block the fixture's DROP TRIGGER
        assert conn.execute(
            text("SELECT bool_and(desde = current_date) FROM combo_componentes_historial WHERE combo_item_id = :c"),
            {"c": COMBO},
        ).scalar()
    (venta,) = _venta(engine, df_id, [{"item": COMBO}])

    _guardar(db, cron)

    assert _fila(db, cron, venta).costo_total == COMBO_ARS * D


def test_sum_of_components_follows_the_bill_of_materials_in_force_on_the_date(
    engine: Engine, db: Session, bom_con_historia
) -> None:
    """`sql_suma_componentes` with a date reads the version in force that day (the ML re-freeze labels and selects
    with it): a combo whose bill of materials was removed today was still a combo yesterday, and is none now."""
    _run(engine, "DELETE FROM combo_componentes WHERE combo_item_id = :c", c=COMBO)
    ayer = f"DATE '{date.today() - timedelta(days=1)}'"

    def es_suma(fecha) -> bool:
        with engine.connect() as conn:  # never in `db`: an open read would block the fixture's DROP TRIGGER
            return conn.execute(text(f"SELECT {lote.sql_suma_componentes(str(COMBO), fecha)}")).scalar()

    assert es_suma(ayer) is True
    assert es_suma(None) is False


# --- A changed dated Costo D % (owner 11/12): the drain re-costs exactly and never a cost typed by hand ---


def _manual(db: Session, cron, it: int, costo: str, monkeypatch) -> None:
    """A cost typed by hand on the row, as `ventas.editar_costo` saves it (its audit row aside)."""
    monkeypatch.setattr(ep_fuera.costo_manual, "auditar", lambda *a, **k: None)
    modelo, aplicar = (
        (VentaFueraMLMetrica, ep_fuera._aplicar_costo_metrica)
        if cron is cron_fuera
        else (VentaTiendaNubeMetrica, ep_tn._aplicar_costo_metrica_tn)
    )
    aplicar(db, db.query(modelo).filter(modelo.it_transaction == it).one(), float(costo), 7, None)
    db.commit()


def _costo_d(engine: Engine, porcentaje: str, desde: str = "2026-10-01") -> None:
    """A new dated Costo D % and the product queued from its date, as `costo_d_recalculo.encolar` leaves them."""
    with sessionmaker(bind=engine)() as db:
        db.add(PricingConstants(fecha_desde=date.fromisoformat(desde), costo_d_porcentaje=Decimal(porcentaje)))
        db.commit()
    _run(engine, "INSERT INTO costo_d_dirty (item_id, desde) VALUES (:i, :d)", i=NB, d=desde)


def _drenar(engine: Engine) -> costo_d_recalculo.Drenado:
    drenado = costo_d_recalculo.drenar(
        sessionmaker(bind=engine), datetime.now(timezone.utc) + timedelta(minutes=1), is_transient=lambda exc: False
    )
    assert drenado.fallidos == {}
    return drenado


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_costo_d_the_smallest_step_is_not_swallowed_by_the_drift_tolerance(
    engine: Engine, db: Session, cron, df_id
) -> None:
    """6.50 -> 6.51 moves 10,650.00 to 10,651.00: below the costo SI cents tolerance, still a real change."""
    (venta,) = _venta(engine, df_id, [{"item": NB, "precio": "30000"}], dia=DESPUES)
    _guardar(db, cron)
    assert _fila(db, cron, venta).costo_total == Decimal("10650.00")
    _costo_d(engine, "6.51")

    assert _drenar(engine).productos == 1

    db.expire_all()
    fila = _fila(db, cron, venta)
    assert fila.costo_total == Decimal("10651.00")
    assert (fila.ganancia, fila.markup_porcentaje) == _esperado(cron, fila, Decimal("10651.00"))
    assert db.execute(text("SELECT count(*) FROM costo_d_dirty")).scalar() == 0


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_costo_d_a_cost_typed_by_hand_is_kept_and_the_others_are_recosted(
    engine: Engine, db: Session, cron, df_id, monkeypatch
) -> None:
    manual, automatica = _venta(
        engine, df_id, [{"item": NB, "precio": "30000"}, {"item": NB, "precio": "30000"}], dia=DESPUES
    )
    _guardar(db, cron)
    _manual(db, cron, manual, "7777", monkeypatch)
    a_mano = tuple(_fila(db, cron, manual))
    _costo_d(engine, "8")

    _drenar(engine)

    db.expire_all()
    assert tuple(_fila(db, cron, manual)) == a_mano
    assert _fila(db, cron, automatica).costo_total == Decimal("10800.00")


@pytest.mark.parametrize("cron,df_id", CANALES)
def test_a_cost_typed_by_hand_survives_the_cron_and_a_costo_si_recost(
    engine: Engine, db: Session, cron, df_id, monkeypatch
) -> None:
    (venta,) = _venta(engine, df_id, [{"item": NB, "precio": "30000"}], dia=DESPUES)
    _guardar(db, cron)
    _manual(db, cron, venta, "7777", monkeypatch)
    a_mano = _fila(db, cron, venta)
    assert (a_mano.costo_unitario, a_mano.costo_total) == (Decimal("7777"), Decimal("7777"))
    _paso(engine, NB, "20", "USD", fecha="2026-10-04", orden=1)

    _recostear(db, cron)
    _guardar(db, cron)
    db.commit()

    db.expire_all()
    fila = _fila(db, cron, venta)
    assert (fila.costo_unitario, fila.costo_total, fila.moneda_costo) == (Decimal("7777"), Decimal("7777"), "ARS")
