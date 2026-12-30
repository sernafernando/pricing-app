"""What the shipping of a por fuera Tienda Nube invoice cost us.

Owner 09/12 (handoffs/tn-descuentos-envios-tarea.md L1-L2): "el costo depende del medio, habría que definirlo en base
a lo que nos cobran en el caso de cada envío"; TN orders ship by Flex (our motomensajería: a manual label in Envíos
Flex) or by a courier (EnvioPack); with no real cost, "ponele un estimado en base a envíos anteriores al mismo lugar".

The link (study handoffs/tn-envios-costo-estudio.md): a PDF-loaded operation has no ERP id, only its fiscal key, so
operation -> `tb_commercial_transactions` (letter, point of sale, the digits of `ct_docnumber`, date within
`VENTANA_COMPROBANTE` days) -> ERP order (`ct_soh_id`) -> `tb_tiendanube_orders` -> `tn_orders`. A Flex label does not
carry the ERP order of the TN order: it carries the TN order NUMBER in its comment.

The chain, first hit wins, each answer naming its source:

1. `real_flex` (a Flex order, never an EnvioPack one): the ONE manual label whose comment holds the TN order number as
   a whole token, shipped within `VENTANA_ETIQUETA` of the invoice to the order's postcode, at `costos_de_etiquetas`;
2. `real_enviopack`: an EnvioPack order's `shipping_cost_owner`, the checkout quote (VAT included), net of VAT;
3. `estimado_cp` / `estimado_cordon` / `estimado_localidad`: the median cost of the MANUAL Flex labels (the ones our
   TN and other non-ML shipments get; ML Flex labels are a different service and are not used) shipped in the
   `VENTANA_HISTORIA` days before the invoice to the same postcode / cordon / locality, with at least
   `MINIMO_HISTORIA` shipments. The postcode: the TN shipping address, else the order's label, else the ERP customer;
4. nothing: `CostoEnvio(None, None)`, never a $0.

Read-only, Postgres only (`regexp_replace`).
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from statistics import median
from typing import Iterable, Optional, Sequence

from sqlalchemy import BigInteger, func, tuple_
from sqlalchemy.orm import Session

from app.models.codigo_postal_cordon import CodigoPostalCordon
from app.models.commercial_transaction import CommercialTransaction
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.tb_customer import TBCustomer
from app.models.tienda_nube_order import TiendaNubeOrder
from app.models.tn_order import TnOrder
from app.models.venta_fuera_pdf import VentaFueraOperacion
from app.services.logistica_costo_service import costos_de_etiquetas, normalizar_cordon

FUENTE_REAL_FLEX = "real_flex"
FUENTE_REAL_ENVIOPACK = "real_enviopack"
FUENTE_ESTIMADO_CP = "estimado_cp"
FUENTE_ESTIMADO_CORDON = "estimado_cordon"
FUENTE_ESTIMADO_LOCALIDAD = "estimado_localidad"

# PENDING OWNER OK: TN's `shipping_cost_owner` equals the checkout quote, so it is read as VAT included and netted.
# The single switch for that rule: `Decimal("1")` takes the TN amount as it comes.
IVA_ENVIOPACK = Decimal("1.21")
VENTANA_COMPROBANTE = 3  # days between the por fuera date and the ERP transaction date
VENTANA_ETIQUETA = (timedelta(days=20), timedelta(days=15))  # label shipped from 20 days before to 15 after
VENTANA_HISTORIA = 90
MINIMO_HISTORIA = 3
ENVIOPACK = "enviopack"
_CENTAVO = Decimal("0.01")


@dataclass(frozen=True)
class CostoEnvio:
    """The shipping cost of one operation and where it came from (`None, None`: nothing to go by)."""

    costo: Optional[Decimal]
    fuente: Optional[str]


SIN_COSTO = CostoEnvio(None, None)


def _digitos(valor: object) -> str:
    return re.sub(r"\D", "", str(valor or ""))


def costos_envio(db: Session, operacion_ids: Iterable[int]) -> dict[int, CostoEnvio]:
    """The shipping cost of each por fuera operation, by the chain in the module docstring."""
    ids = sorted(set(operacion_ids))
    if not ids:
        return {}
    operaciones = db.query(VentaFueraOperacion).filter(VentaFueraOperacion.id.in_(ids)).all()
    transacciones = transacciones_erp(db, operaciones)
    ordenes = ordenes_tn(db, transacciones.values())
    etiquetas = _etiquetas_de_ordenes(db, operaciones, transacciones, ordenes)
    reales = costos_de_etiquetas(db, list(etiquetas.values()), {e.id: cp_de_etiqueta(e) for e in etiquetas.values()})
    clientes = _cp_de_clientes(db, [t.cust_id for t in transacciones.values() if t.cust_id is not None])

    resultado: dict[int, CostoEnvio] = {}
    destinos: dict[int, str] = {}
    for op in operaciones:
        tx = transacciones.get(op.id)
        orden = ordenes.get((tx.ct_soh_id, tx.ct_soh_bra_id)) if tx is not None else None
        etiqueta = etiquetas.get(op.id)
        real = _real(orden, etiqueta, reales)
        if real is not None:
            resultado[op.id] = real
            continue
        destino = _cp_de_orden(orden) or (_digitos(etiqueta.manual_zip_code) if etiqueta else "")
        if not destino and tx is not None:
            destino = clientes.get(tx.cust_id, "")
        if destino:
            destinos[op.id] = destino
        resultado[op.id] = SIN_COSTO
    if destinos:
        fechas = {op.id: op.fecha for op in operaciones}
        resultado.update(_estimados(db, {i: (cp, fechas[i]) for i, cp in destinos.items()}))
    return resultado


def costos_de_envios(db: Session, etiquetas: Sequence[EtiquetaEnvio]) -> dict[int, CostoEnvio]:
    """The same chain for labels whose sale is already known: what the carrier charges, or the estimate by postcode."""
    reales = costos_de_etiquetas(db, etiquetas, {e.id: cp_de_etiqueta(e) for e in etiquetas})
    resultado = {
        e.id: SIN_COSTO if (c := reales.get(e.id)) is None else CostoEnvio(c, FUENTE_REAL_FLEX) for e in etiquetas
    }
    destinos = {
        e.id: (_digitos(e.manual_zip_code), e.fecha_envio)
        for e in etiquetas
        if resultado[e.id] is SIN_COSTO and _digitos(e.manual_zip_code)
    }
    return resultado | _estimados(db, destinos) if destinos else resultado


def transacciones_erp(
    db: Session, operaciones: list[VentaFueraOperacion], cust_id: Optional[int] = None
) -> dict[int, CommercialTransaction]:
    """Each operation's ERP transaction by its fiscal key; none when none or several match. `cust_id`: only among that
    customer's transactions GBP still has, for the documents of one customer over any span of dates."""
    if not operaciones:
        return {}
    numero = func.nullif(func.regexp_replace(CommercialTransaction.ct_docNumber, r"\D", "", "g"), "").cast(BigInteger)
    desde = min(op.fecha for op in operaciones) - timedelta(days=VENTANA_COMPROBANTE)
    hasta = max(op.fecha for op in operaciones) + timedelta(days=VENTANA_COMPROBANTE + 1)
    propias = (
        ()
        if cust_id is None
        else (CommercialTransaction.cust_id == cust_id, CommercialTransaction.borrado_en_gbp_at.is_(None))
    )
    filas = (
        db.query(CommercialTransaction, numero.label("numero"))
        .filter(
            tuple_(CommercialTransaction.ct_kindOf, CommercialTransaction.ct_pointOfSale, numero).in_(
                {(op.letra, op.punto_venta, op.numero) for op in operaciones}
            ),
            CommercialTransaction.ct_date >= desde,
            CommercialTransaction.ct_date < hasta,
            *propias,
        )
        .all()
    )
    por_clave: dict[tuple, list[CommercialTransaction]] = defaultdict(list)
    for ct, n in filas:
        por_clave[(ct.ct_kindOf, ct.ct_pointOfSale, n)].append(ct)
    resultado: dict[int, CommercialTransaction] = {}
    for op in operaciones:
        candidatas = [
            ct
            for ct in por_clave.get((op.letra, op.punto_venta, op.numero), [])
            if abs((ct.ct_date.date() - op.fecha).days) <= VENTANA_COMPROBANTE
        ]
        if len(candidatas) == 1:
            resultado[op.id] = candidatas[0]
    return resultado


def ordenes_tn(db: Session, transacciones: Iterable[CommercialTransaction]) -> dict[tuple, TnOrder]:
    """The TN order of each ERP order (`soh_id`, `bra_id`), through the ERP mirror of TN orders."""
    pedidos = {(t.ct_soh_id, t.ct_soh_bra_id) for t in transacciones if t.ct_soh_id is not None}
    if not pedidos:
        return {}
    espejo = (
        db.query(TiendaNubeOrder.soh_id, TiendaNubeOrder.bra_id, TiendaNubeOrder.tno_orderid)
        .filter(tuple_(TiendaNubeOrder.soh_id, TiendaNubeOrder.bra_id).in_(pedidos))
        .order_by(TiendaNubeOrder.tno_id.asc())
        .all()
    )
    orden_de_pedido = {(soh, bra): oid for soh, bra, oid in espejo if oid is not None}  # the latest mirror row wins
    if not orden_de_pedido:
        return {}
    ordenes = {
        o.tn_order_id: o for o in db.query(TnOrder).filter(TnOrder.tn_order_id.in_(set(orden_de_pedido.values()))).all()
    }
    return {pedido: ordenes[oid] for pedido, oid in orden_de_pedido.items() if oid in ordenes}


def _etiquetas_de_ordenes(
    db: Session,
    operaciones: list[VentaFueraOperacion],
    transacciones: dict[int, CommercialTransaction],
    ordenes: dict[tuple, TnOrder],
) -> dict[int, EtiquetaEnvio]:
    """Each Flex operation's label: a manual label whose comment holds its TN order number as a whole token, shipped
    within `VENTANA_ETIQUETA` AND to the order's postcode; none when none or several qualify. An EnvioPack order has
    no Flex label: it is never searched, so a coincidental number in some comment cannot replace its real cost."""
    pendientes: dict[int, tuple[TnOrder, date]] = {}
    for op in operaciones:
        tx = transacciones.get(op.id)
        orden = ordenes.get((tx.ct_soh_id, tx.ct_soh_bra_id)) if tx is not None else None
        if orden is not None and orden.number is not None and not _es_enviopack(orden):
            pendientes[op.id] = (orden, op.fecha)
    if not pendientes:
        return {}
    antes, despues = VENTANA_ETIQUETA
    candidatas = (
        db.query(EtiquetaEnvio)
        .filter(
            EtiquetaEnvio.es_manual.is_(True),
            EtiquetaEnvio.fecha_envio >= min(f for _, f in pendientes.values()) - antes,
            EtiquetaEnvio.fecha_envio <= max(f for _, f in pendientes.values()) + despues,
            func.concat(EtiquetaEnvio.manual_comment, " ", EtiquetaEnvio.manual_deposito_mensaje).op("~")(r"\d"),
        )
        .all()
    )
    resultado: dict[int, EtiquetaEnvio] = {}
    for op_id, (orden, fecha) in pendientes.items():
        patron = re.compile(rf"(^|\D){orden.number}(\D|$)")
        propias = [
            e
            for e in candidatas
            if fecha - antes <= e.fecha_envio <= fecha + despues
            and patron.search(f"{e.manual_comment or ''} {e.manual_deposito_mensaje or ''}")
        ]
        # The number alone can be a phone or a street number: the label must also go to the order's postcode.
        cp = _cp_de_orden(orden)
        propias = [e for e in propias if cp and _digitos(e.manual_zip_code) == cp]
        if len(propias) == 1:
            resultado[op_id] = propias[0]
    return resultado


def _es_enviopack(orden: Optional[TnOrder]) -> bool:
    return orden is not None and ENVIOPACK in (orden.shipping_option_code or "").lower()


def _real(
    orden: Optional[TnOrder], etiqueta: Optional[EtiquetaEnvio], reales: dict[int, Optional[Decimal]]
) -> Optional[CostoEnvio]:
    if etiqueta is not None and reales.get(etiqueta.id) is not None:
        return CostoEnvio(reales[etiqueta.id], FUENTE_REAL_FLEX)
    if _es_enviopack(orden):
        owner = orden.shipping_cost_owner
        if owner is not None and Decimal(str(owner)) > 0:
            return CostoEnvio((Decimal(str(owner)) / IVA_ENVIOPACK).quantize(_CENTAVO), FUENTE_REAL_ENVIOPACK)
    return None


def _cp_de_orden(orden: Optional[TnOrder]) -> str:
    if orden is None:
        return ""
    return _digitos(((orden.raw or {}).get("shipping_address") or {}).get("zipcode"))


def cp_de_etiqueta(etiqueta: EtiquetaEnvio) -> Optional[str]:
    """The postcode that decides a label's cordon: the transport's depot when one is assigned (the carrier is paid
    for THAT trip), else the label's own postcode. Same rule as the ML sales breakdown."""
    if etiqueta.transporte is not None and etiqueta.transporte.cp:
        return str(etiqueta.transporte.cp)
    return _digitos(etiqueta.manual_zip_code) or None


def _cp_de_clientes(db: Session, cust_ids: list[int]) -> dict[int, str]:
    if not cust_ids:
        return {}
    filas = db.query(TBCustomer.cust_id, TBCustomer.cust_zip).filter(TBCustomer.cust_id.in_(set(cust_ids))).all()
    return {cust: _digitos(cp) for cust, cp in filas if _digitos(cp)}


def _estimados(db: Session, destinos: dict[int, tuple[str, date]]) -> dict[int, CostoEnvio]:
    """The median cost of the earlier Flex shipments to the same place, per operation."""
    desde = min(f for _, f in destinos.values()) - timedelta(days=VENTANA_HISTORIA)
    hasta = max(f for _, f in destinos.values())
    historia = (
        db.query(EtiquetaEnvio)
        .filter(
            EtiquetaEnvio.es_manual.is_(True),
            EtiquetaEnvio.fecha_envio >= desde,
            EtiquetaEnvio.fecha_envio < hasta,
            func.coalesce(EtiquetaEnvio.manual_zip_code, "") != "",
        )
        .all()
    )
    costos = costos_de_etiquetas(db, historia, {e.id: cp_de_etiqueta(e) for e in historia})
    cps = {_digitos(e.manual_zip_code) for e in historia} | {cp for cp, _ in destinos.values()}
    lugares = {
        c.codigo_postal: c
        for c in db.query(CodigoPostalCordon).filter(CodigoPostalCordon.codigo_postal.in_(sorted(cps))).all()
    }

    def lugar(cp: str) -> tuple[Optional[str], Optional[str]]:
        fila = lugares.get(cp)
        if fila is None:
            return None, None
        return normalizar_cordon(fila.cordon), (fila.localidad or "").strip().lower() or None

    envios = [
        (e.fecha_envio, _digitos(e.manual_zip_code), *lugar(_digitos(e.manual_zip_code)), costos[e.id])
        for e in historia
        if costos.get(e.id) is not None
    ]
    resultado: dict[int, CostoEnvio] = {}
    for op_id, (cp, fecha) in destinos.items():
        cordon, localidad = lugar(cp)
        recientes = [x for x in envios if fecha - timedelta(days=VENTANA_HISTORIA) <= x[0] < fecha]
        resultado[op_id] = SIN_COSTO
        for fuente, clave, indice in (
            (FUENTE_ESTIMADO_CP, cp, 1),
            (FUENTE_ESTIMADO_CORDON, cordon, 2),
            (FUENTE_ESTIMADO_LOCALIDAD, localidad, 3),
        ):
            if clave is None:
                continue
            muestra = [x[4] for x in recientes if x[indice] == clave]
            if len(muestra) >= MINIMO_HISTORIA:
                resultado[op_id] = CostoEnvio(Decimal(median(muestra)).quantize(_CENTAVO), fuente)
                break
    return resultado
