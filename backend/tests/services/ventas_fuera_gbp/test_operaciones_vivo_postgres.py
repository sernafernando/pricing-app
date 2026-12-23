"""Live-GBP study §10 slice 3: the live loader turns the por fuera GBP documents into operations (origen 'gbp') of
`ventas_fuera_operaciones` / `_lineas`, the tables Métricas, Clientes, offsets and sell in / sell out read.

Owner rules pinned here (handoffs/vpf-pdf-metricas-tarea.md): VENDEDOR TN and the ML series are not por fuera
(L0212-gbp-9 a, the old por fuera filter), a combo is ONE line at the combo price (f), the cheque surcharge is not a
sale (c), a sale's cost is the costo SI of its date and is never rewritten later (L0212-gbp-18), a document flagged as
gone from GBP is never counted and the mirror is never touched (L0212-gbp-8, #2447). Invented data; the products,
costo SI and combos are the world of `test_metricas_fuera_tn_costo_si_postgres`.
"""

from __future__ import annotations

import itertools
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Iterator, Optional

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.mercadolibre_order_header import MercadoLibreOrderHeader
from app.models.ml_venta_metrica import MLVentaMetrica
from app.models.sale_order_header import SaleOrderHeader
from app.models.venta_fuera_pdf import (
    VentaFueraCodigoMapeo,
    VentaFueraGbpRespaldo,
    VentaFueraLineaOverride,
    VentaFueraOperacion,
    VentaFueraOperacionLinea,
    VentaFueraPdfCarga,
)
from app.models.venta_tienda_nube_metrica import VentaTiendaNubeMetrica
from app.services.ventas_fuera_gbp import operaciones as vivo
from app.workers.context import WorkerContext
from tests.scripts.test_metricas_fuera_tn_costo_si_postgres import (
    COMBO,
    MOUSE,
    MOUSE_ARS,
    NB,
    NB_ARS,
    SIN_ERP,
    STUBS,
    TABLAS,
    _mundo,
    _paso,
    _producto,
    _run,
)
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

DIA = datetime(2026, 10, 5, 11, 30)
DESDE, HASTA = date(2026, 10, 1), date(2026, 10, 31)
DF_FC_A, DF_NC_A, DF_ML = 109, 115, 129
VENDEDOR, CLIENTE = 50, 500
_ids = itertools.count(7_000_001)
_numeros = itertools.count(1001)

TABLAS_VIVO = [
    *TABLAS,
    VentaFueraPdfCarga.__table__,
    VentaFueraOperacion.__table__,
    VentaFueraOperacionLinea.__table__,
    VentaFueraLineaOverride.__table__,
    VentaFueraCodigoMapeo.__table__,
    VentaFueraGbpRespaldo.__table__,
    # The other channels `canales.contado_en_otro_canal` asks (incident 11/12 A8).
    MercadoLibreOrderHeader.__table__,
    MLVentaMetrica.__table__,
    VentaTiendaNubeMetrica.__table__,
    SaleOrderHeader.__table__,
]


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema("vf_vivo", TABLAS_VIVO, STUBS) as engine:
        yield engine


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    yield from sesion(engine)


def sesion(engine: Engine) -> Iterator[Session]:
    """The world (products, costo SI, document types, salesperson, customer) and a session; emptied afterwards.
    Shared with the backfill script's tests."""
    _mundo(engine)
    _run(
        engine,
        "INSERT INTO tb_document_file (comp_id, bra_id, df_id, df_desc) VALUES"
        f" (1, 1, {DF_FC_A}, '21.Fc A 00003 Grupo Gauss /anticipada'), (1, 1, {DF_NC_A}, '21.Nc A 0003 Grupo Gauss'),"
        f" (1, 1, {DF_ML}, '21.Fc A 00003 Grupo Gauss mercadolibre'), (1, 1, 65, '02Fc A 0002 Gauss')",
    )
    _run(engine, f"INSERT INTO tb_salesman (comp_id, sm_id, sm_name) VALUES (1, {VENDEDOR}, 'Carla Ejemplo Vendedora')")
    _run(engine, f"INSERT INTO tb_customer (comp_id, cust_id, cust_name) VALUES (1, {CLIENTE}, 'Cliente Ejemplo SA')")
    # A PDF control operation and the GBP one of a document coexist (incident 11/12): GBP operations take ids far
    # from the small explicit ids the tests give PDF ones.
    _run(engine, "SELECT setval(pg_get_serial_sequence('ventas_fuera_operaciones', 'id'), 500000)")
    with sessionmaker(bind=engine, autoflush=False)() as session:
        yield session
    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE ventas_fuera_operacion_lineas, ventas_fuera_operaciones, ventas_fuera_linea_overrides, ventas_fuera_codigo_mapeos,"
                " ventas_fuera_gbp_respaldos, ventas_fuera_pdf_cargas, tb_item_transactions, tb_commercial_transactions, tb_item, productos_erp,"
                " tipo_cambio, tb_item_cost_list_history, costo_si_pasos, combo_componentes, tb_document_file,"
                " tb_salesman, tb_customer, vendedores_excluidos, tb_item_transaction_details, tb_cur_exch_history,"
                " tb_mercadolibre_orders_header, ml_ventas_metricas, ventas_tienda_nube_metricas, tb_sale_order_header"
                " RESTART IDENTITY"
            )
        )


def _doc(
    engine: Engine,
    lineas: list[dict],
    *,
    df: int = DF_FC_A,
    sd: int = 1,
    st: Optional[int] = 1,
    sm: int = VENDEDOR,
    numero: Optional[int] = None,
    subtotal: Optional[str] = None,
    total: Optional[str] = None,
    dia: datetime = DIA,
) -> tuple[int, list[int]]:
    """One GBP document with `lineas` (`item`, `origen`, `qty`, `precio`, `sin_recargo` = it_priceWithOutOthers,
    `grupo`, `asoc`, `costo_gbp`, `desc`). Its subtotal defaults to the lines' qty x price (they add up) and its total
    to the subtotal x 1.21."""
    ct = next(_ids)
    suma = sum(Decimal(ln.get("qty", "1")) * Decimal(ln.get("precio", "100000")) for ln in lineas)
    sub = Decimal(subtotal) if subtotal is not None else suma
    _run(
        engine,
        "INSERT INTO tb_commercial_transactions (comp_id, bra_id, ct_transaction, ct_date, cust_id, sm_id, df_id, sd_id,"
        " ct_kindof, ct_pointofsale, ct_docnumber, st_id, ct_subtotal, ct_discount, ct_total, ct_abalance)"
        " VALUES (1, 1, :ct, :d, :cust, :sm, :df, :sd, 'A', 3, :num, :st, :sub, 0, :tot, :saldo)",
        ct=ct,
        d=dia,
        cust=CLIENTE,
        sm=sm,
        df=df,
        sd=sd,
        num=str(numero if numero is not None else next(_numeros)).zfill(8),
        st=st,
        sub=sub,
        tot=Decimal(total) if total is not None else (sub * Decimal("1.21")).quantize(Decimal("0.01")),
        saldo=Decimal("0"),
    )
    ids = []
    for n, ln in enumerate(lineas, start=1):
        it = next(_ids)
        precio = Decimal(ln.get("precio", "100000"))
        _run(
            engine,
            "INSERT INTO tb_item_transactions (comp_id, bra_id, it_transaction, ct_transaction, item_id,"
            " it_item_id_origin, it_qty, it_price, it_pricewithoothers, it_isassociationgroup, it_isassociation,"
            " it_order, it_priceofcost) VALUES (1, 1, :it, :ct, :i, :o, :q, :p, :pwo, :g, :a, :n, :pc)",
            it=it,
            ct=ct,
            i=ln.get("item"),
            o=ln.get("origen"),
            q=Decimal(ln.get("qty", "1")),
            p=precio,
            pwo=Decimal(ln["sin_recargo"]) if "sin_recargo" in ln else precio,
            g=ln.get("grupo", False),
            a=ln.get("asoc", False),
            n=n,
            pc=Decimal(ln.get("costo_gbp", "100")),
        )
        if ln.get("desc"):
            _run(
                engine,
                "INSERT INTO tb_item_transaction_details (comp_id, bra_id, it_transaction, itm_desc)"
                " VALUES (1, 1, :it, :d)",
                it=it,
                d=ln["desc"],
            )
        ids.append(it)
    return ct, ids


def _cargar(db: Session, *, tomar_pdf: bool = True) -> vivo.Plan:
    """A load as after a completed backfill (`tomar_pdf`): it may take over the PDF operations."""
    plan = vivo.planificar(db, DESDE, HASTA)
    vivo.aplicar(db, plan, DESDE, HASTA, tomar_pdf=tomar_pdf)
    db.commit()
    return plan


def _op(db: Session, ct: int) -> Optional[VentaFueraOperacion]:
    db.expire_all()
    return db.scalar(select(VentaFueraOperacion).where(VentaFueraOperacion.ct_transaction == ct))


def _lineas(op: VentaFueraOperacion) -> list[tuple]:
    return [(ln.it_transaction, ln.item_id, ln.cantidad, ln.precio, ln.precio_costo) for ln in op.lineas]


def test_an_invoice_becomes_one_gbp_operation_with_its_header_and_costo_si_lines(engine: Engine, db: Session) -> None:
    ct, (nb, mouse) = _doc(engine, [{"item": NB, "qty": "2", "precio": "30000"}, {"item": MOUSE, "precio": "9000"}])

    _cargar(db)

    op = _op(db, ct)
    assert (op.origen, op.carga_id, op.empresa) == ("gbp", None, vivo.EMPRESA_GBP)
    assert (op.tipo, op.letra, op.punto_venta, op.fecha) == ("Fc", "A", 3, date(2026, 10, 5))
    assert (op.vendedor, op.cliente, op.cliente_codigo) == ("Carla Ejemplo Vendedora", "Cliente Ejemplo SA", "500")
    assert op.condicion_venta == "01-Contado"
    assert (op.importe, op.total_lineas, op.recargo_financiero) == (Decimal("83490.00"), Decimal("69000"), 0)
    # costo SI of the sale date, WITHOUT Costo D (the readers put it on top, as for the PDF lines)
    assert _lineas(op) == [
        (nb, NB, Decimal("2"), Decimal("60000"), 2 * NB_ARS),
        (mouse, MOUSE, Decimal("1"), Decimal("9000"), MOUSE_ARS),
    ]
    assert [ln.renglon for ln in op.lineas] == [1, 2]
    assert op.lineas[0].codigo == f"C{NB}"


def test_a_combo_is_one_line_at_the_combo_price_costed_by_its_components(engine: Engine, db: Session) -> None:
    """Owner f: "una sola línea. ya hablamos que los combos son entidades a la hora de la venta."""
    cabecera = {"origen": COMBO, "precio": "0", "grupo": True, "asoc": True, "costo_gbp": "0"}
    partes = [
        {"origen": NB, "precio": "30000", "grupo": True, "asoc": True},
        {"origen": MOUSE, "qty": "2", "precio": "0", "grupo": True, "asoc": True},
    ]
    ct, (cab, *_) = _doc(engine, [cabecera, *partes])

    _cargar(db)

    assert _lineas(_op(db, ct)) == [(cab, COMBO, Decimal("1"), Decimal("30000"), NB_ARS + 2 * MOUSE_ARS)]


def test_the_cheque_surcharge_is_not_a_sale(engine: Engine, db: Session) -> None:
    """Owner c: "No es venta, es recargo por pago con cheque." The 4% inside the line price and an explicit
    surcharge line both go to `recargo_financiero`, never to the sale."""
    ct, (nb, _) = _doc(
        engine,
        [
            {"item": NB, "qty": "2", "precio": "104000", "sin_recargo": "100000"},
            {"item": None, "precio": "5000", "desc": "RECARGO POR ECHEQ A 30 DIAS"},
        ],
        st=27,
    )

    _cargar(db)

    op = _op(db, ct)
    assert op.condicion_venta == "CHEQUE 30 D"
    assert (op.total_lineas, op.recargo_financiero) == (Decimal("200000"), Decimal("13000"))
    assert _lineas(op) == [(nb, NB, Decimal("2"), Decimal("200000"), 2 * NB_ARS)]


def test_the_shipping_line_is_a_sale_of_the_gbp_operation(engine: Engine, db: Session) -> None:
    """Owner 11/12: "shipping COUNTS as venta por fuera" (as the PDF did). The shape of Fc A 3-29863: a product line
    and an item-less "Envio" line; both are lines of the GBP operation and the net is their sum."""
    ct, (nb, envio) = _doc(
        engine,
        [
            {"item": NB, "qty": "4", "precio": "43736.3348"},
            {"item": None, "precio": "5785.1240", "desc": "Envio a domicilio"},
        ],
    )

    _cargar(db)

    op = _op(db, ct)
    assert [ln.it_transaction for ln in op.lineas] == [nb, envio]
    assert op.lineas[1].precio == Decimal("5785.12")
    assert op.total_lineas == Decimal("174945.34") + Decimal("5785.12")


def test_the_fuera_ml_metrics_still_leave_shipping_out(engine: Engine, db: Session) -> None:
    """The shared line reader keeps its default for the fuera ML metrics: "Envio" lines stay out there."""
    from app.scripts import agregar_metricas_fuera_ml as cron_fuera

    ct, (nb, _) = _doc(
        engine,
        [{"item": NB, "precio": "30000"}, {"item": None, "precio": "5000", "desc": "Envio"}],
    )

    lineas = cron_fuera.obtener_lineas_fuera_ml(db, DESDE, datetime.combine(HASTA, datetime.max.time()), [ct])

    assert [ln.it_transaction for ln in lineas] == [nb]


def test_a_credit_note_keeps_the_pdf_sign_convention(engine: Engine, db: Session) -> None:
    ct, (nb,) = _doc(engine, [{"item": NB, "precio": "30000"}], df=DF_NC_A, sd=3)

    _cargar(db)

    op = _op(db, ct)
    assert (op.tipo, op.importe, op.total_lineas) == ("Nc", Decimal("-36300.00"), Decimal("-30000"))
    assert _lineas(op) == [(nb, NB, Decimal("-1"), Decimal("-30000"), -NB_ARS)]


def test_documents_outside_the_por_fuera_scope_are_not_loaded(engine: Engine, db: Session) -> None:
    """Owner a: VENDEDOR TN goes to the Tienda Nube view; excluded salespeople and a document gone from GBP never count.
    Premise changed by incident 11/12 A8 (owner): an ML-series document is por fuera unless ML metrics count its order,
    so the ML-series document here (no ML order) IS loaded; the ML-counted cases are the `canal` tests below."""
    _run(engine, "INSERT INTO vendedores_excluidos (sm_id, sm_name) VALUES (22, 'VENDEDOR TN')")
    tn, _ = _doc(engine, [{"item": NB}], sm=22)
    ml, _ = _doc(engine, [{"item": NB}], df=DF_ML)
    vendedor_ml, _ = _doc(engine, [{"item": NB}], sm=10)
    borrado, _ = _doc(engine, [{"item": NB}])
    _run(
        engine, "UPDATE tb_commercial_transactions SET borrado_en_gbp_at = now() WHERE ct_transaction = :ct", ct=borrado
    )
    ok, _ = _doc(engine, [{"item": NB}])

    _cargar(db)

    assert [_op(db, ct) is not None for ct in (tn, ml, vendedor_ml, borrado, ok)] == [False, True, False, False, True]
    assert db.scalar(select(text("count(*)")).select_from(text("tb_commercial_transactions"))) == 5  # mirror intact


ORDEN_ML = "2000000000000001"  # invented 16-digit ML order ids
ORDEN_ML_2 = "2000000000000002"


def _en_ml(engine: Engine, orden: str) -> None:
    _run(
        engine,
        "INSERT INTO ml_ventas_metricas (id_operacion, ml_order_id, fecha_venta, cantidad, monto_total)"
        " VALUES (:id, :orden, :d, 1, 1000)",
        id=int(orden[-6:]),
        orden=orden,
        d=DIA,
    )


def test_canal_an_ml_series_document_whose_ml_order_ml_metrics_count_is_not_por_fuera(
    engine: Engine, db: Session
) -> None:
    """A8 (owner): a df-129 document linked by `ct.mlo_id` to an ML order that `ml_ventas_metricas` counts is an ML sale:
    left out as EN_OTRO_CANAL, never a por fuera operation (no document counts in two channels)."""
    ct, _ = _doc(engine, [{"item": NB}], df=DF_ML)
    _run(engine, "UPDATE tb_commercial_transactions SET mlo_id = 91 WHERE ct_transaction = :ct", ct=ct)
    _run(
        engine, "INSERT INTO tb_mercadolibre_orders_header (comp_id, mlo_id, mlorder_id) VALUES (1, 91, :o)", o=ORDEN_ML
    )
    _en_ml(engine, ORDEN_ML)

    plan = _cargar(db)

    assert _op(db, ct) is None
    [doc] = [d for d in plan.documentos if d.ct_transaction == ct]
    assert (doc.estado, doc.canal) == (vivo.EN_OTRO_CANAL, "ml")


def test_canal_a_document_whose_line_note_names_an_ml_order_ml_metrics_count_is_not_por_fuera(
    engine: Engine, db: Session
) -> None:
    """A8 link 2: no `mlo_id`, but a line's `it_note2` holds `Orden#<id>` of an order ML metrics count."""
    ct, (it,) = _doc(engine, [{"item": NB}], df=DF_ML)
    _run(
        engine,
        "UPDATE tb_item_transactions SET it_note2 = :n WHERE it_transaction = :it",
        n=f"Venta ML Orden#{ORDEN_ML_2} pack",
        it=it,
    )
    _en_ml(engine, ORDEN_ML_2)

    plan = _cargar(db)

    assert _op(db, ct) is None
    assert [d.estado for d in plan.documentos if d.ct_transaction == ct] == [vivo.EN_OTRO_CANAL]


def test_canal_an_ml_series_document_whose_order_ml_metrics_do_not_count_is_por_fuera(
    engine: Engine, db: Session
) -> None:
    """A8: "If it is not counted in ML, it IS por fuera": linked to an order ML metrics do not have, it loads like any
    por fuera document (nothing lost)."""
    ct, _ = _doc(engine, [{"item": NB, "precio": "50000"}], df=DF_ML)
    _run(engine, "UPDATE tb_commercial_transactions SET mlo_id = 92 WHERE ct_transaction = :ct", ct=ct)
    _run(
        engine, "INSERT INTO tb_mercadolibre_orders_header (comp_id, mlo_id, mlorder_id) VALUES (1, 92, :o)", o=ORDEN_ML
    )

    _cargar(db)

    op = _op(db, ct)
    assert (op.origen, op.total_lineas) == ("gbp", Decimal("50000"))


def test_canal_a_document_tienda_nube_metrics_count_is_not_por_fuera(engine: Engine, db: Session) -> None:
    """A8: TN keeps its rule: a document whose `ct_transaction` is in `ventas_tienda_nube_metricas` is a TN sale."""
    ct, (it,) = _doc(engine, [{"item": NB}])
    _run(
        engine,
        "INSERT INTO ventas_tienda_nube_metricas (it_transaction, ct_transaction, fecha_venta, cantidad, monto_total)"
        " VALUES (:it, :ct, :d, 1, 1000)",
        it=it,
        ct=ct,
        d=DIA,
    )

    plan = _cargar(db)

    assert _op(db, ct) is None
    [doc] = [d for d in plan.documentos if d.ct_transaction == ct]
    assert (doc.estado, doc.canal) == (vivo.EN_OTRO_CANAL, "tn")


def test_a_document_that_fails_a_check_is_listed_and_not_counted(engine: Engine, db: Session) -> None:
    """Study §8.4 / §11.1: no lines, lines that do not add up to the header (beyond max($1, 0.005 x lines)) and a
    fiscal key held by two documents are left out and listed; a rounding gap within tolerance is loaded."""
    sin_lineas, _ = _doc(engine, [], subtotal="55099.17")
    no_cuadra, _ = _doc(engine, [{"item": NB, "precio": "1000"}], subtotal="1500")
    redondeo, _ = _doc(engine, [{"item": NB, "qty": "15", "precio": "42961.983972"}], subtotal="644429.70")
    doble_a, _ = _doc(engine, [{"item": NB}], numero=777)
    doble_b, _ = _doc(engine, [{"item": MOUSE}], numero=777)

    plan = _cargar(db)

    assert {d.ct_transaction: d.estado for d in plan.excluidos} == {
        sin_lineas: vivo.SIN_LINEAS,
        no_cuadra: vivo.NO_CUADRA,
        doble_a: vivo.CLAVE_DUPLICADA,
        doble_b: vivo.CLAVE_DUPLICADA,
    }
    assert [_op(db, ct) is not None for ct in (sin_lineas, no_cuadra, redondeo, doble_a, doble_b)] == [
        False,
        False,
        True,
        False,
        False,
    ]


def test_a_rerun_changes_nothing_and_never_rewrites_a_stored_cost(engine: Engine, db: Session) -> None:
    """L0212-gbp-18: "lo que puede pasar es que si hoy cambia el costo me recalcules una venta de ayer". The same
    rows are kept (same ids, no churn for the sell triggers) and the cost stays the one of the first load."""
    ct, _ = _doc(engine, [{"item": NB, "precio": "30000"}])
    _cargar(db)
    antes = _op(db, ct)
    ids, costo = (antes.id, [ln.id for ln in antes.lineas]), antes.lineas[0].precio_costo
    _paso(engine, NB, "20", "USD", fecha="2026-10-02", orden=1)  # a costo SI change the loader must not apply

    _cargar(db)

    despues = _op(db, ct)
    assert (despues.id, [ln.id for ln in despues.lineas]) == ids
    assert despues.lineas[0].precio_costo == costo == NB_ARS


def test_an_unknown_cost_is_filled_once_it_becomes_known(engine: Engine, db: Session) -> None:
    """L0212-gbp-14: an unknown cost (stored 0, "sin costo") may be filled once; a line with no product stays 0."""
    ct, _ = _doc(engine, [{"item": None, "precio": "5000", "desc": "Monitor armado a mano"}, {"item": SIN_ERP}])
    _cargar(db)
    assert [ln.precio_costo for ln in _op(db, ct).lineas] == [0, 0]
    _producto(engine, SIN_ERP, "ARS")
    _paso(engine, SIN_ERP, "7000", "ARS")

    _cargar(db)

    op = _op(db, ct)
    assert [ln.precio_costo for ln in op.lineas] == [0, Decimal("7000")]
    assert op.lineas[0].articulo == "Monitor armado a mano"


def test_a_gbp_document_coexists_with_the_pdf_operation_and_takes_its_manual_cost(engine: Engine, db: Session) -> None:
    """Owner d: the PDF only reconciles. Premise changed by incident 11/12 (owner: "PDFs are a CONTROL source: don't
    delete them"): the PDF operation of the same document STAYS next to the GBP one (metrics count the GBP one), and a
    cost typed by hand on its line (L0212-gbp-12) moves to the GBP line of the same item (A5), keyed 'gbp'."""
    ct, (nb,) = _doc(engine, [{"item": NB, "qty": "2", "precio": "30000"}], numero=4321)
    _run(
        engine,
        "INSERT INTO ventas_fuera_pdf_cargas (id, empresa, desde, hasta, documentos, reemplazados, avisos)"
        " VALUES (1, 'GRUPO GAUSS SRL', '2026-10-01', '2026-10-31', 1, 0, '[]')",
    )
    _run(
        engine,
        "INSERT INTO ventas_fuera_operaciones (id, carga_id, empresa, vendedor, cliente, tipo, letra, punto_venta,"
        " numero, fecha, importe, saldo, total_lineas, recargo_financiero) VALUES (1, 1, 'GRUPO GAUSS SRL',"
        " 'Carla Ejempl', 'Cliente Ejemplo SA', 'Fc', 'A', 3, 4321, '2026-10-05', 72600, 0, 60000, 0)",
    )
    _run(
        engine,
        "INSERT INTO ventas_fuera_operacion_lineas (operacion_id, renglon, codigo, item_id, articulo, cantidad, moneda,"
        " precio, precio_costo, precio_costo_pp) VALUES (1, 4, :c, :i, 'NB del PDF', 2, 'ARS', 60000, 30000, 0)",
        c=f"C{NB}",
        i=NB,
    )
    _run(
        engine,
        "INSERT INTO ventas_fuera_linea_overrides (empresa, tipo, letra, punto_venta, numero, renglon, costo_unitario,"
        " codigo, articulo, cantidad, precio, estado) VALUES ('GRUPO GAUSS SRL', 'Fc', 'A', 3, 4321, 4, 15000, :c,"
        " 'NB del PDF', 2, 60000, 'aplicado')",
        c=f"C{NB}",
    )

    _cargar(db)

    op = _op(db, ct)
    assert sorted(db.scalars(select(VentaFueraOperacion.origen))) == ["gbp", "pdf"]
    assert _lineas(op) == [(nb, NB, Decimal("2"), Decimal("60000"), Decimal("30000.00"))]  # 15,000 x 2 by hand
    assert op.lineas[0].override_estado == "aplicado"
    (override,) = db.scalars(select(VentaFueraLineaOverride)).all()
    assert (override.origen, override.empresa, override.renglon) == ("gbp", vivo.EMPRESA_GBP, 1)


def test_a_document_flagged_as_gone_after_loading_leaves_the_operations(engine: Engine, db: Session) -> None:
    ct, _ = _doc(engine, [{"item": NB}])
    _cargar(db)
    _run(engine, "UPDATE tb_commercial_transactions SET borrado_en_gbp_at = now() WHERE ct_transaction = :ct", ct=ct)

    _cargar(db)

    assert _op(db, ct) is None
    assert db.scalar(text("SELECT count(*) FROM tb_item_transactions WHERE ct_transaction = :ct"), {"ct": ct}) == 1


def test_an_unknown_sale_condition_is_named_by_its_id_never_blank(engine: Engine, db: Session) -> None:
    ct, _ = _doc(engine, [{"item": NB}], st=99)

    _cargar(db)

    assert _op(db, ct).condicion_venta == "st_id 99"


def test_a_possible_double_invoice_is_only_a_warning(engine: Engine, db: Session) -> None:
    """Study §7.4: same customer, day, amount and lines: both are counted and listed for a person to confirm."""
    a, _ = _doc(engine, [{"item": NB, "precio": "1776471.75"}])
    b, _ = _doc(engine, [{"item": NB, "precio": "1776471.75"}])

    plan = _cargar(db)

    assert _op(db, a) is not None and _op(db, b) is not None
    assert plan.posibles_dobles == [(a, b)]


DF_NC_OTRA_SERIE, VENDEDOR_OTRO = 116, 10


def _dobles_de_68000(engine: Engine) -> tuple[int, int]:
    """The prod case (owner, 14/12): two anticipated Fc B of the same customer and day for $68,000 each (net
    $56,198.35), from two por fuera series."""
    a, _ = _doc(engine, [{"item": NB, "precio": "56198.35"}], df=DF_FC_A, total="68000.00")
    b, _ = _doc(engine, [{"item": NB, "precio": "56198.35"}], df=65, total="68000.00")
    return a, b


def _nc_otra_serie(engine: Engine, *, cliente: int = CLIENTE, dia: datetime = DIA) -> int:
    """A Nc B of another series and seller, outside the por fuera documents the loader reads."""
    _run(
        engine,
        f"INSERT INTO tb_document_file (comp_id, bra_id, df_id, df_desc) VALUES (1, 1, {DF_NC_OTRA_SERIE},"
        " '21.Nc B 0003 Grupo Gauss') ON CONFLICT DO NOTHING",
    )
    nc, _ = _doc(
        engine,
        [{"item": NB, "precio": "56198.35"}],
        df=DF_NC_OTRA_SERIE,
        sd=3,
        sm=VENDEDOR_OTRO,
        total="68000.00",
        dia=dia,
    )
    if cliente != CLIENTE:
        _run(engine, "UPDATE tb_commercial_transactions SET cust_id = :c WHERE ct_transaction = :ct", c=cliente, ct=nc)
    return nc


def test_an_nc_of_the_customer_from_another_series_and_seller_cancels_one_of_two_equal_invoices(
    engine: Engine, db: Session
) -> None:
    """Owner, 14/12: 'Si una venta se factura dos veces tiene que tener una nc sino son 2 facturas por más que sean
    iguales.' The NC cancels the duplicate whatever its series or seller: only one invoice counts."""
    a, b = _dobles_de_68000(engine)
    nc = _nc_otra_serie(engine)

    plan = _cargar(db)

    assert _op(db, a) is not None
    assert _op(db, b) is None
    assert _op(db, nc) is None  # out of the por fuera documents: it only cancels, it is not loaded
    assert {d.ct_transaction: d.estado for d in plan.documentos if d.ct_transaction in (a, b)} == {
        a: vivo.OK,
        b: vivo.ANULADA_POR_NC,
    }
    assert plan.posibles_dobles == []


def test_an_nc_issued_after_both_invoices_were_loaded_takes_the_duplicate_out(engine: Engine, db: Session) -> None:
    """The NC always comes after the invoices: the next load drops the duplicate already loaded."""
    a, b = _dobles_de_68000(engine)
    _cargar(db)
    assert _op(db, b) is not None

    _nc_otra_serie(engine)
    plan = _cargar(db)

    assert _op(db, a) is not None
    assert _op(db, b) is None
    assert plan.posibles_dobles == []


def test_an_nc_without_total_does_not_break_the_load(engine: Engine, db: Session) -> None:
    a, b = _dobles_de_68000(engine)
    nc = _nc_otra_serie(engine)
    _run(engine, "UPDATE tb_commercial_transactions SET ct_total = NULL WHERE ct_transaction = :ct", ct=nc)

    plan = _cargar(db)

    assert _op(db, a) is not None and _op(db, b) is not None
    assert plan.posibles_dobles == [(a, b)]


def test_an_nc_of_another_customer_does_not_cancel_the_duplicate(engine: Engine, db: Session) -> None:
    a, b = _dobles_de_68000(engine)
    _nc_otra_serie(engine, cliente=CLIENTE + 1)

    plan = _cargar(db)

    assert _op(db, a) is not None and _op(db, b) is not None
    assert plan.posibles_dobles == [(a, b)]


def test_an_nc_of_another_day_does_not_cancel_the_duplicate(engine: Engine, db: Session) -> None:
    a, b = _dobles_de_68000(engine)
    _nc_otra_serie(engine, dia=DIA + timedelta(days=1))

    plan = _cargar(db)

    assert _op(db, a) is not None and _op(db, b) is not None
    assert plan.posibles_dobles == [(a, b)]


def _ctx() -> WorkerContext:
    return WorkerContext(deadline=datetime.now(UTC) + timedelta(seconds=60), worker_name="w")


def test_the_worker_loads_the_last_days_and_never_before_the_live_start(
    engine: Engine, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The existing worker (REGISTRY, every 5 minutes), no cron: the window is the last 7 days, cut at VIVO_DESDE (and
    at the `--aplicar` marker's date, incident 11/12; here the marker starts on VIVO_DESDE)."""
    from app.core.config import settings
    from app.workers.handlers.ventas_fuera_gbp_vivo import VentasFueraGbpVivoHandler
    from app.workers.registry import REGISTRY

    monkeypatch.setattr("app.core.database.SessionLocal", sessionmaker(bind=engine, autoflush=False))
    monkeypatch.setattr(settings, "VENTAS_FUERA_GBP_VIVO_ENABLED", True)
    dentro, _ = _doc(engine, [{"item": NB}], dia=datetime(2026, 10, 2, 9))
    antes_del_vivo, _ = _doc(engine, [{"item": NB}], dia=datetime(2026, 9, 30, 9))
    viejo, _ = _doc(engine, [{"item": NB}], dia=datetime(2026, 10, 2, 9))
    _run(
        engine,
        "UPDATE tb_commercial_transactions SET ct_date = '2026-10-01 10:00' WHERE ct_transaction = :ct",
        ct=viejo,
    )
    _aplicado(engine)
    handler = VentasFueraGbpVivoHandler(hoy=lambda: date(2026, 10, 9))

    resultado = handler.run(_ctx())

    assert resultado.success and resultado.detail["desde"] == "2026-10-02"
    assert [_op(db, ct) is not None for ct in (dentro, antes_del_vivo, viejo)] == [True, False, False]
    assert VentasFueraGbpVivoHandler(hoy=lambda: date(2026, 10, 3)).run(_ctx()).detail["desde"] == "2026-10-01"
    (registrado,) = [h for h in REGISTRY if h.name == "ventas_fuera.gbp_vivo"]
    assert (registrado.interval.total_seconds(), registrado.channels) == (300, ())


def test_a_hand_typed_gbp_line_gets_its_product_like_a_pdf_line(engine: Engine, db: Session) -> None:
    """A GBP manual item (no item id) is resolved by the PDF lines' resolver: a remembered mapping, or the article's
    first word as a product code; it then has the product's costo SI. Unresolved, it stays sin producto at cost 0."""
    _run(
        engine,
        "INSERT INTO ventas_fuera_codigo_mapeos (clave, item_id) VALUES ('a:NOTEBOOK ARMADA A MEDIDA', :i)",
        i=NB,
    )
    ct, (por_prefijo, por_mapeo, suelta) = _doc(
        engine,
        [
            {"item": None, "precio": "9000", "desc": f"C{MOUSE} mouse inalambrico"},
            {"item": None, "precio": "30000", "desc": "Notebook armada a medida"},
            {"item": None, "precio": "500", "desc": "Servicio Tecnico"},
        ],
    )

    _cargar(db)

    op = _op(db, ct)
    assert [(ln.it_transaction, ln.item_id, ln.item_origen, ln.precio_costo) for ln in op.lineas] == [
        (por_prefijo, MOUSE, "prefijo", MOUSE_ARS),
        (por_mapeo, NB, "mapeo", NB_ARS),
        (suelta, None, None, 0),
    ]


def test_a_manual_cost_on_a_hand_typed_pdf_line_follows_the_gbp_line_of_the_same_article(
    engine: Engine, db: Session
) -> None:
    """L0212-gbp-12: the PDF line had no code nor product (a manual item, "(Manual)" mark); of the two GBP lines typed
    by hand with that quantity, the one with the same article takes its manual cost."""
    ct, (_, servicio, _flete) = _doc(
        engine,
        [
            {"item": NB},
            {"item": None, "qty": "3", "precio": "2000", "desc": "Servicio Tecnico"},
            {"item": None, "qty": "3", "precio": "100", "desc": "Flete"},
        ],
        numero=4400,
    )
    _run(
        engine,
        "INSERT INTO ventas_fuera_pdf_cargas (id, empresa, desde, hasta, documentos, reemplazados, avisos)"
        " VALUES (1, 'GRUPO GAUSS SRL', '2026-10-01', '2026-10-31', 1, 0, '[]')",
    )
    _run(
        engine,
        "INSERT INTO ventas_fuera_operaciones (id, carga_id, empresa, vendedor, cliente, tipo, letra, punto_venta,"
        " numero, fecha, importe, saldo, total_lineas, recargo_financiero) VALUES (1, 1, 'GRUPO GAUSS SRL',"
        " 'Carla Ejempl', 'Cliente Ejemplo SA', 'Fc', 'A', 3, 4400, '2026-10-05', 1, 0, 1, 0)",
    )
    _run(
        engine,
        "INSERT INTO ventas_fuera_operacion_lineas (operacion_id, renglon, codigo, articulo, cantidad, moneda,"
        " precio, precio_costo, precio_costo_pp) VALUES (1, 5, NULL, 'Servicio Tecnico (Manual)', 3, 'ARS', 6000, 0, 0)",
    )
    _run(
        engine,
        "INSERT INTO ventas_fuera_linea_overrides (empresa, tipo, letra, punto_venta, numero, renglon, costo_unitario,"
        " articulo, cantidad, precio, estado) VALUES ('GRUPO GAUSS SRL', 'Fc', 'A', 3, 4400, 5, 1000,"
        " 'SERVICIO TECNICO ', 3, 6000, 'aplicado')",
    )

    _cargar(db)

    linea = {ln.it_transaction: ln for ln in _op(db, ct).lineas}[servicio]
    assert (linea.precio_costo, linea.override_estado) == (Decimal("3000.00"), "aplicado")


# PDF operations get explicit ids far from the serial sequence the GBP operations take (the sequence is not reset
# between tests, so a small explicit id clashes with a GBP operation depending on the test order).
PDF_ID = 900_001


def _pdf_op(engine: Engine, numero: int, *, op_id: int = PDF_ID, renglon_override: Optional[int] = None) -> None:
    """A PDF operation of Fc A 3-`numero` (one line, renglon 1), optionally with a manual cost on that line."""
    _run(
        engine,
        "INSERT INTO ventas_fuera_pdf_cargas (id, empresa, desde, hasta, documentos, reemplazados, avisos)"
        " VALUES (:i, 'GRUPO GAUSS SRL', '2026-10-01', '2026-10-31', 1, 0, '[]') ON CONFLICT DO NOTHING",
        i=op_id,
    )
    _run(
        engine,
        "INSERT INTO ventas_fuera_operaciones (id, carga_id, empresa, vendedor, cliente, tipo, letra, punto_venta,"
        " numero, fecha, importe, saldo, total_lineas, recargo_financiero) VALUES (:i, :i, 'GRUPO GAUSS SRL',"
        " 'Carla Ejempl', 'Cliente Ejemplo SA', 'Fc', 'A', 3, :n, '2026-10-05', 1, 0, 1, 0)",
        i=op_id,
        n=numero,
    )
    _run(
        engine,
        "INSERT INTO ventas_fuera_operacion_lineas (operacion_id, renglon, codigo, articulo, cantidad, moneda,"
        " precio, precio_costo, precio_costo_pp, item_id) VALUES (:i, 1, NULL, 'Notebook', 1, 'ARS', 100000, 0, 0, :nb)",
        i=op_id,
        nb=NB,
    )
    if renglon_override is not None:
        _run(
            engine,
            "INSERT INTO ventas_fuera_linea_overrides (empresa, tipo, letra, punto_venta, numero, renglon,"
            " costo_unitario, articulo, cantidad, precio, estado) VALUES ('GRUPO GAUSS SRL', 'Fc', 'A', 3, :n, :r,"
            " 1000, 'Notebook', 1, 100000, 'aplicado')",
            n=numero,
            r=renglon_override,
        )


def _renumerar(engine: Engine, ct: int, numero: int) -> None:
    _run(
        engine,
        "UPDATE tb_commercial_transactions SET ct_docnumber = :n WHERE ct_transaction = :ct",
        n=str(numero).zfill(8),
        ct=ct,
    )


def test_a_gbp_document_renumbered_onto_a_pdf_one_takes_it_over_instead_of_failing(engine: Engine, db: Session) -> None:
    """GGA 4: GBP changes a loaded document's number to one a PDF operation holds: the GBP one takes the number
    instead of hitting the unique key and failing every 5 minutes. Premise changed by incident 11/12: the PDF
    operation is not deleted, it stays as the control of that number (one per origin)."""
    ct, _ = _doc(engine, [{"item": NB}], numero=5000)
    _cargar(db)
    _pdf_op(engine, 6000)
    _renumerar(engine, ct, 6000)

    _cargar(db)

    db.expire_all()
    assert sorted((op.origen, op.numero) for op in db.scalars(select(VentaFueraOperacion))) == [
        ("gbp", 6000),
        ("pdf", 6000),
    ]


def test_a_gbp_document_renumbered_onto_another_gbp_one_outside_the_window_is_skipped(
    engine: Engine, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GGA 4: the new number belongs to another GBP operation the run does not see (older date): the document is
    left out as CLAVE_DUPLICADA, both operations stay (also when the write is retried because another document does
    not add up) and the run goes on."""
    otro_dia = DIA + timedelta(days=2)
    viejo, _ = _doc(engine, [{"item": NB}], numero=7001)
    movido, _ = _doc(engine, [{"item": NB}], numero=7000, dia=otro_dia)
    sigue, _ = _doc(engine, [{"item": MOUSE, "precio": "9000"}], numero=7002, dia=otro_dia)
    _cargar(db)
    _renumerar(engine, movido, 7001)
    _run(engine, "UPDATE tb_item_transactions SET it_qty = 2 WHERE ct_transaction = :ct", ct=sigue)
    _run(
        engine,
        "UPDATE tb_commercial_transactions SET ct_subtotal = 18000, ct_total = 21780 WHERE ct_transaction = :ct",
        ct=sigue,
    )

    plan = vivo.planificar(db, otro_dia.date(), otro_dia.date())
    # GGA: a retry (another document does not add up) must keep protecting the renumbered one's operation.
    real = vivo.descuadres
    monkeypatch.setattr(
        vivo,
        "descuadres",
        lambda esperado, escrito, filas: [
            *real(esperado, escrito, filas),
            *([SimpleNamespace(ct_transaction=sigue, escrito=1, esperado=2)] if sigue in escrito else []),
        ],
    )
    vivo.aplicar(db, plan, otro_dia.date(), otro_dia.date())
    db.commit()

    estados = {d.ct_transaction: d.estado for d in plan.documentos}
    assert (estados[movido], estados[sigue]) == (vivo.CLAVE_DUPLICADA, vivo.NO_CUADRA_AGREGADO)
    # The one that does not add up keeps its last good version (quantity 1), fail closed.
    assert (_op(db, viejo).numero, _op(db, movido).numero, _op(db, sigue).lineas[0].cantidad) == (7001, 7000, 1)


def test_writing_more_documents_runs_no_more_reads(engine: Engine, db: Session) -> None:
    """GGA 5 (AGENTS.md: no queries in loops): the reads of `aplicar` do not grow with the documents."""
    from sqlalchemy import event

    lecturas: list[str] = []

    def contar(conn, cursor, statement, *args) -> None:
        if statement.lstrip().upper().startswith("SELECT"):
            lecturas.append(statement)

    def leer(dia: datetime, n: int) -> int:
        for i in range(n):
            _pdf_op(engine, 8000 + 10 * dia.day + i, op_id=PDF_ID + 100 + 10 * dia.day + i)
            _doc(engine, [{"item": NB}], numero=8000 + 10 * dia.day + i, dia=dia)
        plan = vivo.planificar(db, dia.date(), dia.date())
        lecturas.clear()
        event.listen(engine, "before_cursor_execute", contar)
        try:
            vivo.aplicar(db, plan, dia.date(), dia.date())
        finally:
            event.remove(engine, "before_cursor_execute", contar)
        db.commit()
        return len(lecturas)

    assert leer(datetime(2026, 10, 6, 9), 1) == leer(datetime(2026, 10, 7, 9), 4)


def test_the_worker_does_nothing_while_its_flag_is_off(
    engine: Engine, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GGA 2 + verify FAIL-1: `VENTAS_FUERA_GBP_VIVO_ENABLED` is born OFF (turned on only after `--aplicar`, with the
    owner's OK) and while off the live load writes nothing, so a backfill rollback holds."""
    from app.core.config import Settings, settings
    from app.workers.handlers.ventas_fuera_gbp_vivo import VentasFueraGbpVivoHandler

    assert Settings.model_fields["VENTAS_FUERA_GBP_VIVO_ENABLED"].default is False
    monkeypatch.setattr("app.core.database.SessionLocal", sessionmaker(bind=engine, autoflush=False))
    monkeypatch.setattr(settings, "VENTAS_FUERA_GBP_VIVO_ENABLED", False)
    ct, _ = _doc(engine, [{"item": NB}], dia=datetime(2026, 10, 8, 9))

    resultado = VentasFueraGbpVivoHandler(hoy=lambda: date(2026, 10, 9)).run(_ctx())

    assert resultado.success is False and _op(db, ct) is None


def test_a_pdf_operation_is_only_let_go_when_its_gbp_one_adds_up(
    engine: Engine, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GGA (fail closed): the GBP operation that takes over a PDF one does not pass the post-write check: neither is
    lost, the PDF operation stays and the document is left out as NO_CUADRA_AGREGADO; the other documents load."""
    malo, _ = _doc(engine, [{"item": NB}], numero=9100)
    bueno, _ = _doc(engine, [{"item": NB}], numero=9101)
    _pdf_op(engine, 9100)
    real = vivo.descuadres
    monkeypatch.setattr(
        vivo,
        "descuadres",
        lambda esperado, escrito, filas: [
            *real(esperado, escrito, filas),
            *([SimpleNamespace(ct_transaction=malo, escrito=1, esperado=2)] if malo in escrito else []),
        ],
    )

    plan = _cargar(db)

    db.expire_all()
    assert {d.ct_transaction: d.estado for d in plan.documentos}[malo] == vivo.NO_CUADRA_AGREGADO
    assert sorted((op.origen, op.numero) for op in db.scalars(select(VentaFueraOperacion))) == [
        ("gbp", 9101),
        ("pdf", 9100),
    ]
    assert _op(db, bueno) is not None


def test_only_a_cheque_document_splits_a_surcharge_off_the_line_price(engine: Engine, db: Session) -> None:
    """GGA (measured in prod: from October only CHEQUE 30 D lines have it_pricewithoothers below it_price, 1-4 %;
    older Contado lines had 21-33 % that is no surcharge): a non-cheque document keeps its line price whole, and a
    zero it_pricewithoothers never empties a sale."""
    contado, _ = _doc(engine, [{"item": NB, "precio": "121000", "sin_recargo": "100000"}], st=1)
    cero, _ = _doc(engine, [{"item": NB, "precio": "104000", "sin_recargo": "0"}], st=27)

    _cargar(db)

    assert (_op(db, contado).total_lineas, _op(db, contado).recargo_financiero) == (Decimal("121000"), 0)
    assert (_op(db, cero).total_lineas, _op(db, cero).recargo_financiero) == (Decimal("104000"), 0)


def test_a_loaded_document_a_check_later_leaves_out_keeps_its_last_good_operation(engine: Engine, db: Session) -> None:
    """GGA (fail closed): once GBP took a document over, a later failed check (here NO_CUADRA) does not make the sale
    vanish: its last good operation stays until the document adds up again."""
    ct, _ = _doc(engine, [{"item": NB, "precio": "30000"}])
    _cargar(db)
    _run(engine, "UPDATE tb_commercial_transactions SET ct_subtotal = 1 WHERE ct_transaction = :ct", ct=ct)

    plan = _cargar(db)

    assert {d.ct_transaction: d.estado for d in plan.documentos}[ct] == vivo.NO_CUADRA
    assert _op(db, ct).total_lineas == Decimal("30000")


def test_without_a_completed_backfill_the_manual_fixes_stay_on_the_pdf_line(engine: Engine, db: Session) -> None:
    """Verify FAIL-1 (belt and braces), premise changed by incident 11/12: the load never takes a PDF operation over
    (it stays as a control); until `--aplicar` has backed the fixes up, a manual cost of a PDF line is not carried to
    the GBP line (the GBP operation loads with its costo SI cost) and is not reported as unmatched either."""
    ct, _ = _doc(engine, [{"item": NB}], numero=9200)
    _pdf_op(engine, 9200, renglon_override=1)

    plan = vivo.planificar(db, DESDE, HASTA)
    resultado = vivo.aplicar(db, plan, DESDE, HASTA, tomar_pdf=False)
    db.commit()

    assert [d.estado for d in plan.documentos] == [vivo.OK]
    assert (resultado.creadas, resultado.overrides_llevados, resultado.overrides_sin_llevar) == (1, 0, [])
    assert sorted(db.scalars(select(VentaFueraOperacion.origen))) == ["gbp", "pdf"]
    assert _op(db, ct).lineas[0].override_estado is None
    assert db.scalar(select(VentaFueraLineaOverride.origen)) == "pdf"


def _aplicado(engine: Engine, desde: str = "2026-10-01", restaurado: bool = False) -> None:
    """The backup `--aplicar` writes with the load: applied and not restored, it is THE metrics marker."""
    _run(
        engine,
        "INSERT INTO ventas_fuera_gbp_respaldos (desde, hasta, datos, aplicado_at, restaurado_at)"
        f" VALUES (:d, '2026-12-31', '{{}}', now(), {'now()' if restaurado else 'NULL'})",
        d=desde,
    )


def test_the_worker_loads_nothing_until_aplicar_and_then_carries_the_manual_fixes(
    engine: Engine, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Owner (incident 11/12): "Make the switch atomic with --aplicar ... deploy alone changes nothing visible". With
    the live load on but no marker (none, or only a restored backup) the worker loads nothing (a GBP operation would
    count next to the PDF one); once `--aplicar`'s backup is there it loads and carries the PDF line's manual fix, and
    never deletes the PDF operation."""
    from app.core.config import settings
    from app.workers.handlers.ventas_fuera_gbp_vivo import VentasFueraGbpVivoHandler

    monkeypatch.setattr("app.core.database.SessionLocal", sessionmaker(bind=engine, autoflush=False))
    monkeypatch.setattr(settings, "VENTAS_FUERA_GBP_VIVO_ENABLED", True)
    ct, _ = _doc(engine, [{"item": NB}], numero=9300, dia=datetime(2026, 10, 8, 9))
    _pdf_op(engine, 9300, renglon_override=1)
    handler = VentasFueraGbpVivoHandler(hoy=lambda: date(2026, 10, 9))

    assert handler.run(_ctx()).detail == {"skipped": "sin_aplicar"}
    _aplicado(engine, restaurado=True)
    assert handler.run(_ctx()).detail == {"skipped": "sin_aplicar"}
    assert _op(db, ct) is None

    _aplicado(engine)
    assert handler.run(_ctx()).detail["overrides_llevados"] == 1

    db.expire_all()
    assert db.get(VentaFueraOperacion, PDF_ID) is not None
    assert (_op(db, ct).lineas[0].precio_costo, _op(db, ct).lineas[0].override_estado) == (
        Decimal("1000.00"),
        "aplicado",
    )


def test_a_manual_cost_moved_by_a_renumbering_is_applied_even_when_the_lines_did_not_change(
    engine: Engine, db: Session
) -> None:
    """GGA (#2460 round 6): GBP renumbers a loaded document onto a PDF operation with a cost typed by hand; the fix
    follows its line and is applied at once, not when the line changes some day."""
    ct, _ = _doc(engine, [{"item": NB}], numero=9400)
    _cargar(db)
    _pdf_op(engine, 9401, renglon_override=1)
    _renumerar(engine, ct, 9401)

    _cargar(db)

    db.expire_all()
    (linea,) = _op(db, ct).lineas
    assert (linea.precio_costo, linea.override_estado) == (Decimal("1000.00"), "aplicado")


def test_the_worker_skips_a_run_with_no_time_left_before_its_deadline(
    engine: Engine, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GGA (#2460 round 6): the worker Protocol asks a handler to respect `ctx.deadline`."""
    from app.core.config import settings
    from app.workers.handlers.ventas_fuera_gbp_vivo import VentasFueraGbpVivoHandler

    monkeypatch.setattr("app.core.database.SessionLocal", sessionmaker(bind=engine, autoflush=False))
    monkeypatch.setattr(settings, "VENTAS_FUERA_GBP_VIVO_ENABLED", True)
    ct, _ = _doc(engine, [{"item": NB}], dia=datetime(2026, 10, 8, 9))
    casi = WorkerContext(deadline=datetime.now(UTC) + timedelta(seconds=1), worker_name="w")

    resultado = VentasFueraGbpVivoHandler(hoy=lambda: date(2026, 10, 9)).run(casi)

    assert (resultado.success, resultado.detail) == (True, {"skipped": "deadline"}) and _op(db, ct) is None


def _pdf_op_de(engine: Engine, op_id: int, empresa: str, numero: int, lineas: list[tuple]) -> None:
    """A PDF operation of Fc A 3-`numero` under `empresa` with `lineas` = (renglon, item, cantidad)."""
    _run(
        engine,
        "INSERT INTO ventas_fuera_pdf_cargas (id, empresa, desde, hasta, documentos, reemplazados, avisos)"
        " VALUES (:i, :e, '2026-10-01', '2026-10-31', 1, 0, '[]') ON CONFLICT DO NOTHING",
        i=op_id,
        e=empresa,
    )
    _run(
        engine,
        "INSERT INTO ventas_fuera_operaciones (id, carga_id, empresa, vendedor, cliente, tipo, letra, punto_venta,"
        " numero, fecha, importe, saldo, total_lineas, recargo_financiero) VALUES (:i, :i, :e,"
        " 'Carla Ejempl', 'Cliente Ejemplo SA', 'Fc', 'A', 3, :n, '2026-10-05', 1, 0, 1, 0)",
        i=op_id,
        e=empresa,
        n=numero,
    )
    for renglon, item, cantidad in lineas:
        _run(
            engine,
            "INSERT INTO ventas_fuera_operacion_lineas (operacion_id, renglon, articulo, cantidad, moneda, precio,"
            " precio_costo, precio_costo_pp, item_id) VALUES (:i, :r, 'Articulo', :q, 'ARS', 1000, 0, 0, :it)",
            i=op_id,
            r=renglon,
            q=cantidad,
            it=item,
        )


def _override(engine: Engine, empresa: str, numero: int, renglon: int, *, item: Optional[int] = None) -> None:
    _run(
        engine,
        "INSERT INTO ventas_fuera_linea_overrides (empresa, tipo, letra, punto_venta, numero, renglon, item_id,"
        " costo_unitario, articulo, cantidad, precio, estado) VALUES (:e, 'Fc', 'A', 3, :n, :r, :it, 1000,"
        " 'Articulo', 1, 1000, 'aplicado')",
        e=empresa,
        n=numero,
        r=renglon,
        it=item,
    )


def test_a5_manual_fixes_follow_the_gbp_line_of_their_item_whatever_the_pdf_empresa_and_the_rest_are_listed(
    engine: Engine, db: Session
) -> None:
    """A5 (incident 11/12): matched by document identity WITHOUT empresa, each fix of a PDF line goes to the GBP line of
    the same item (by renglon when that item is on several lines); one that cannot is reported with its reason: the
    item is not on the GBP document, or it is ambiguous."""
    ct, (_nb1, mouse, _nb2) = _doc(engine, [{"item": NB}, {"item": MOUSE, "precio": "9000"}, {"item": NB}], numero=9600)
    # The PDF of another empresa label: renglon 1 MOUSE (unique on GBP: carried), 2 NB (twice on GBP, renglon 2 is a
    # MOUSE line: ambiguous), 3 SIN_ERP (not on GBP: missing).
    _pdf_op_de(engine, PDF_ID + 600, "OTRA RAZON SOCIAL SA", 9600, [(1, MOUSE, 1), (2, NB, 1), (3, SIN_ERP, 1)])
    for renglon in (1, 2, 3):
        _override(engine, "OTRA RAZON SOCIAL SA", 9600, renglon)

    plan = vivo.planificar(db, DESDE, HASTA)
    resultado = vivo.aplicar(db, plan, DESDE, HASTA, tomar_pdf=True)
    db.commit()

    assert resultado.overrides_llevados == 1
    assert sorted((o.renglon, motivo) for o, motivo in resultado.overrides_sin_llevar) == [
        (2, vivo.ITEM_AMBIGUO),
        (3, vivo.ITEM_AUSENTE),
    ]
    linea = {ln.it_transaction: ln for ln in _op(db, ct).lineas}[mouse]
    assert (linea.precio_costo, linea.override_estado) == (Decimal("1000.00"), "aplicado")
    llevado = db.scalar(select(VentaFueraLineaOverride).where(VentaFueraLineaOverride.origen == "gbp"))
    assert (llevado.empresa, llevado.renglon) == (vivo.EMPRESA_GBP, 2)
