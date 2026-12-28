"""The manual shipment of a venta por fuera whose document charges no shipping, and its real cost.

Owner 28/12: these sales showed no shipping cost at all. From `VIVO_DESDE` on, a GBP invoice is tied to the manual
labels of Envíos Flex, and what the label really cost us (`logistica_costo_service.costos_de_etiquetas`, never an
estimate) counts in a row of its own:

- `seguro`: the label carries the invoice's order number and branch, and does not name another customer;
- `probable`: same customer, a label WITHOUT order number shipped from `VENTANA_PROBABLE[0]` days before the invoice to
  `VENTANA_PROBABLE[1]` after, and that is the only invoice and the only label that fit each other. It counts nothing
  until somebody confirms it (`responder`); a rejected pair is not proposed again. A shipment loaded from a sale of
  Pricing (`sale_order_id`, `services/sale_shipments`) is never proposed: that sale's markup already counts it;
- a cancelled label (`flag_envio`), a supplier pick-up and an RMA shipment are never a sale's. A cancelled label takes its
  cost away and keeps the tie, so undoing the cancellation brings it back.

One label of several invoices is split by their sale, to the cent, unless one of them charges the shipping: that one
already carries it all and the others get nothing; several labels of one invoice add up. A credit note
is never tied, so the invoice keeps its cost, until the order is invoiced again: then the shipment moves to the new
invoice (`_reemplazos`), a confirmed one too.

`planificar` always reads every invoice (a split and "the only one" need them all). `sincronizar` writes only the recent
ones unless `todo`: the past is filled by `app/scripts/vincular_envios_ventas_fuera.py`.

`filas()` is THE one SQL source of the rows that count, read by the operations list and by Métricas. A document that
charges shipping with a cost of its own (`cobra_envio`) has none, checked when it is read, so its shipping is never
counted twice.

A shipping line without a cost does not stop it (owner 28/12, "sí, como en todos los casos de envío"): one typed by hand
at $ 0 or $ 1, or a shipping item (`ventas.ENVIOS`) whose carrier cost nobody knows (0, `envios.costear_envios`). The
real cost goes on that line, in place of the symbolic one (`filas().linea_id`, `en_lineas`), so its charge counts too,
as on any line with a cost. It is replaced when read: the stored line stays as it was. So two invoices of one order that
charge the same shipment split it, and a credit note takes nothing of it back. A shipping item with a carrier cost
stored (a Tienda Nube sale's) is not touched.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Any, Optional

from sqlalchemy import and_, delete, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, joinedload, lazyload

from app.models.commercial_transaction import CommercialTransaction
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.rma_caso_item import RmaCasoItem
from app.models.venta_fuera_envio import VentaFueraEnvio
from app.models.venta_fuera_pdf import VentaFueraOperacion, VentaFueraOperacionLinea
from app.services import ventas_costo_manual as costo_manual
from app.services.logistica_costo_service import costos_de_etiquetas
from app.services.ventas_fuera_gbp.borrado_en_gbp import documento_presente
from app.services.ventas_fuera_gbp.vigencia import ORIGEN_GBP, VIVO_DESDE
from app.services.ventas_fuera_pdf.costo_erp import costo_manual_aplicado
from app.services.ventas_fuera_pdf.tn_envio import cp_de_etiqueta
from app.services.ventas_fuera_pdf.ventas import es_envio

SEGURO, PROBABLE, CONFIRMADO, RECHAZADO = "seguro", "probable", "confirmado", "rechazado"
CUENTAN = (SEGURO, CONFIRMADO)
ARTICULO = "Gastos de envío"
FUENTE = "real_manual"
FACTURA = "Fc"
VENTANA_PROBABLE = (timedelta(days=5), timedelta(days=15))
# A label may ship before its invoice is made: how far back the labels are read.
ANTES = timedelta(days=90)
# What the worker ties by itself; anything older is the script's.
RECIENTE = timedelta(days=7)
CENTAVO = Decimal("0.01")
# A shipping line typed by hand up to this cost has none: GBP asks for a number.
COSTO_SIMBOLICO = 1

EV = VentaFueraEnvio.__table__
OP = VentaFueraOperacion.__table__
LN = VentaFueraOperacionLinea.__table__


class EnvioNoEncontrado(Exception):
    """No such tie, or not of a seller the user may see."""


class EnvioYaRespondido(Exception):
    """The tie is not waiting for an answer."""


def _a_mano() -> Any:
    """SQL: a shipping line typed by hand: no product, and named envío."""
    nombre = or_(*(LN.c.articulo.ilike(f"%{palabra}%") for palabra in ("envio", "envío", "ENVÍO")))
    return and_(LN.c.item_id.is_(None), nombre)


def _de_envio() -> Any:
    """SQL: a line that charges the shipping: an item of the catalogue or one typed by hand."""
    return or_(es_envio(LN.c.item_id), _a_mano())


def _simbolico() -> Any:
    """SQL (inside a query over `OP`): the line's cost is not a cost: $ 0 or $ 1, and not a user's fix, which is never
    replaced whatever it says."""
    # Tied to THIS document: two levels below its query, SQLAlchemy would not do it by itself.
    a_usuario = costo_manual_aplicado().correlate(OP, LN)
    return and_(LN.c.moneda == "ARS", func.abs(LN.c.precio_costo) <= COSTO_SIMBOLICO, ~a_usuario)


def cobra_envio(operacion_id: Any) -> Any:
    """SQL: the document already has its shipping's cost: a shipping line with a cost of its own."""
    return select(LN.c.id).where(LN.c.operacion_id == operacion_id, _de_envio(), ~_simbolico()).exists()


def _linea_simbolica(operacion_id: Any, columna: Any) -> Any:
    """SQL: `columna` of the document's shipping line that takes the real cost: of those with a symbolic one, the
    catalogue's first (2953 before 460, as `envios.lleva_el_envio`), then by renglon; NULL without one."""
    return (
        select(columna)
        .where(LN.c.operacion_id == operacion_id, _de_envio(), _simbolico())
        .order_by(LN.c.item_id.desc().nulls_last(), LN.c.renglon, LN.c.id)
        .limit(1)
        .correlate(OP)
        .scalar_subquery()
    )


def filas() -> Any:
    """SQL: the shipments that count: `envio_id`, `operacion_id`, `etiqueta_id`, `costo`, and `linea_id`, the
    shipping line that takes the cost (NULL: a row of its own); one row per shipment."""
    return (
        select(
            EV.c.id.label("envio_id"),
            OP.c.id.label("operacion_id"),
            EV.c.etiqueta_id,
            EV.c.costo,
            _linea_simbolica(OP.c.id, LN.c.id).label("linea_id"),
        )
        .select_from(EV.join(OP, and_(OP.c.ct_transaction == EV.c.ct_transaction, OP.c.origen == ORIGEN_GBP)))
        .where(EV.c.estado.in_(CUENTAN), EV.c.costo > 0, ~cobra_envio(OP.c.id))
        .subquery("vf_envios_vinculados")
    )


def en_lineas() -> Any:
    """SQL: `linea_id`, `costo`: the real cost each shipping line without one takes."""
    f = filas()
    return (
        select(f.c.linea_id, func.sum(f.c.costo).label("costo"))
        .where(f.c.linea_id.is_not(None))
        .group_by(f.c.linea_id)
        .subquery("vf_envios_en_lineas")
    )


def por_confirmar(operacion: Any) -> Any:
    """SQL: the document `operacion` (the operations table or an alias) has a shipment waiting for an answer."""
    return and_(
        select(EV.c.id).where(EV.c.ct_transaction == operacion.c.ct_transaction, EV.c.estado == PROBABLE).exists(),
        ~cobra_envio(operacion.c.id),
    )


@dataclass(frozen=True)
class Factura:
    ct: int
    fecha: date
    total: Decimal
    pedido: Optional[tuple[int, int]]
    cliente: Optional[int]
    importe: Optional[Decimal]
    cobra_envio: bool
    # Its shipping line with a symbolic cost: that cost and what it charges.
    en_linea: Optional[tuple[Decimal, Decimal]] = None


@dataclass(frozen=True)
class Cambio:
    ct: int
    etiqueta_id: int
    antes: Optional[tuple[str, Optional[Decimal]]]
    despues: Optional[tuple[str, Optional[Decimal]]]

    @property
    def suma(self) -> Decimal:
        """What the change adds to the shipping cost that counts."""

        def cuenta(valor: Optional[tuple[str, Optional[Decimal]]]) -> Decimal:
            return (valor[1] or Decimal("0")) if valor and valor[0] in CUENTAN else Decimal("0")

        return cuenta(self.despues) - cuenta(self.antes)


@dataclass
class Plan:
    facturas: dict[int, Factura] = field(default_factory=dict)
    cambios: list[Cambio] = field(default_factory=list)
    # The shipping cost that counts on each invoice: stored now, and once the changes are written.
    antes: dict[int, Decimal] = field(default_factory=dict)
    despues: dict[int, Decimal] = field(default_factory=dict)


def _facturas(db: Session) -> list[Factura]:
    CT = CommercialTransaction.__table__
    consulta = (
        select(
            OP.c.ct_transaction,
            OP.c.fecha,
            OP.c.total_lineas,
            CT.c.ct_soh_id,
            CT.c.ct_soh_bra_id,
            CT.c.cust_id,
            CT.c.ct_total,
            cobra_envio(OP.c.id),
            _linea_simbolica(OP.c.id, LN.c.precio_costo),
            _linea_simbolica(OP.c.id, LN.c.precio),
        )
        .select_from(OP.join(CT, CT.c.ct_transaction == OP.c.ct_transaction))
        .where(OP.c.origen == ORIGEN_GBP, OP.c.tipo == FACTURA, OP.c.fecha >= VIVO_DESDE)
        .order_by(OP.c.ct_transaction)
    )
    return [
        Factura(
            ct,
            fecha,
            total,
            (soh, bra) if soh and bra is not None else None,
            cliente,
            importe,
            cobra,
            None if simbolico is None else (simbolico, precio),
        )
        for ct, fecha, total, soh, bra, cliente, importe, cobra, simbolico, precio in db.execute(consulta)
    ]


def con_costo_propio(db: Session) -> list[Any]:
    """The invoices' shipping lines typed by hand with a cost that is not symbolic: nobody knows if it is the real one,
    so they are left out and the script lists them."""
    return list(
        db.execute(
            select(OP.c.letra, OP.c.punto_venta, OP.c.numero, LN.c.articulo, LN.c.moneda, LN.c.precio_costo)
            .select_from(OP.join(LN, LN.c.operacion_id == OP.c.id))
            .where(OP.c.origen == ORIGEN_GBP, OP.c.tipo == FACTURA, OP.c.fecha >= VIVO_DESDE, _a_mano(), ~_simbolico())
            .order_by(OP.c.fecha, OP.c.id, LN.c.renglon)
        )
    )


_NOTAS_DE_CREDITO = f"""
SELECT ct.ct_transaction, ct.cust_id, abs(ct.ct_total) AS importe, ct.ct_soh_id, ct.ct_soh_bra_id
FROM tb_commercial_transactions ct
JOIN tb_document_file tdf ON tdf.comp_id = ct.comp_id AND tdf.bra_id = ct.bra_id AND tdf.df_id = ct.df_id
WHERE ct.comp_id = 1 AND ct.cust_id = ANY(:clientes) AND ct.ct_date >= :desde AND ct.ct_total IS NOT NULL
  AND tdf.df_desc ~ 'Nc\\s' AND {documento_presente("ct")}
ORDER BY ct.ct_transaction
"""


def _reemplazos(db: Session, por_pedido: dict[tuple[int, int], list[Factura]]) -> dict[int, list[int]]:
    """`{cancelled invoice: the invoices of its order that stand}`, of the orders invoiced more than once.

    GBP does not say which invoice a credit note cancels. As the loader does (owner 14/12,
    `operaciones._anular_dobles_con_nc_de_otra_serie`): one of the same customer and amount, from any series. Here also
    later than the invoice, and of the same order when it carries one; each cancels the oldest invoice that fits, none
    when it could be of two orders. When every invoice of the order is cancelled, the last one stands: the shipping was
    paid all the same."""
    varias = {pedido: facturas for pedido, facturas in por_pedido.items() if len(facturas) > 1}
    clientes = sorted({f.cliente for facturas in varias.values() for f in facturas if f.cliente is not None})
    if not clientes:
        return {}
    notas = db.execute(text(_NOTAS_DE_CREDITO), {"clientes": clientes, "desde": VIVO_DESDE}).all()
    quedan = {pedido: list(facturas) for pedido, facturas in varias.items()}

    def anula(nota: Any, factura: Factura) -> bool:
        misma = (factura.cliente, factura.importe) == (nota.cust_id, nota.importe)
        return misma and factura.ct < nota.ct_transaction

    # The notes that name their order first. One without order may only be of one, and leaves it an invoice standing.
    for nota in sorted(notas, key=lambda n: not n.ct_soh_id):
        if nota.ct_soh_id:
            pedidos = [(nota.ct_soh_id, nota.ct_soh_bra_id)]
        else:
            pedidos = [pedido for pedido, facturas in quedan.items() if len(facturas) > 1]
        anuladas = [f for pedido in pedidos for f in quedan.get(pedido, ()) if anula(nota, f)]
        if anuladas and len({f.pedido for f in anuladas}) == 1:
            quedan[anuladas[0].pedido].remove(anuladas[0])

    reemplazos: dict[int, list[int]] = {}
    for pedido, facturas in varias.items():
        vigentes = [f.ct for f in quedan[pedido] or facturas[-1:]]
        reemplazos.update((f.ct, vigentes) for f in facturas if f.ct not in vigentes)
    return reemplazos


def _etiquetas(db: Session) -> list[EtiquetaEnvio]:
    """The manual labels that ship something to a customer, cancelled ones left out."""
    rma = [
        select(RmaCasoItem.id).where(columna == EtiquetaEnvio.shipping_id).exists()
        for columna in (RmaCasoItem.shipping_id, RmaCasoItem.shipping_cliente_id)
    ]
    return (
        db.query(EtiquetaEnvio)
        .options(lazyload("*"), joinedload(EtiquetaEnvio.transporte))
        .filter(
            EtiquetaEnvio.es_manual.is_(True),
            EtiquetaEnvio.flag_envio.is_(None),
            EtiquetaEnvio.tipo_envio != "retiro_proveedor",
            EtiquetaEnvio.fecha_envio >= VIVO_DESDE - ANTES,
            or_(EtiquetaEnvio.manual_soh_id.isnot(None), EtiquetaEnvio.manual_cust_id.isnot(None)),
            ~func.upper(EtiquetaEnvio.shipping_id).like(r"RMA\_%", escape="\\"),
            ~func.upper(EtiquetaEnvio.shipping_id).like(r"RMACLI\_%", escape="\\"),
            ~or_(*rma),
        )
        .order_by(EtiquetaEnvio.id)
        .all()
    )


def repartir(costo: Decimal, ventas: list[Decimal]) -> list[Decimal]:
    """`costo` split by `ventas`, to the cent (equal parts when there is no sale to go by); the last takes the rest."""
    pesos = ventas if all(v >= 0 for v in ventas) and sum(ventas) > 0 else [Decimal(1)] * len(ventas)
    partes = [(costo * peso / sum(pesos)).quantize(CENTAVO, ROUND_DOWN) for peso in pesos]
    partes[-1] += costo.quantize(CENTAVO) - sum(partes)
    return partes


def _probables(
    facturas: list[Factura], etiquetas: list[EtiquetaEnvio], rechazados: set[tuple[int, int]]
) -> list[tuple[int, int]]:
    """The (invoice, label) pairs of one customer where each is the only one that fits the other."""
    por_cliente: dict[int, list[Factura]] = defaultdict(list)
    for factura in facturas:
        if factura.cliente is not None:
            por_cliente[factura.cliente].append(factura)
    antes, despues = VENTANA_PROBABLE
    de_factura: dict[int, list[int]] = defaultdict(list)
    de_etiqueta: dict[int, list[int]] = defaultdict(list)
    for etiqueta in etiquetas:
        for factura in por_cliente.get(etiqueta.manual_cust_id, ()):
            cerca = factura.fecha - antes <= etiqueta.fecha_envio <= factura.fecha + despues
            if cerca and (factura.ct, etiqueta.id) not in rechazados:
                de_factura[factura.ct].append(etiqueta.id)
                de_etiqueta[etiqueta.id].append(factura.ct)
    return [
        (cts[0], etiqueta_id)
        for etiqueta_id, cts in de_etiqueta.items()
        if len(cts) == 1 and len(de_factura[cts[0]]) == 1
    ]


def planificar(db: Session, hoy: date, *, todo: bool = False) -> Plan:
    """What `sincronizar` would write: the ties as they should be against the stored ones. Reads only.

    Without `todo`, only the invoices of the last `RECIENTE` days, the ones already tied (or whose label is), and the
    ones whose label ships from those days on."""
    lista = _facturas(db)
    facturas = {f.ct: f for f in lista}
    etiquetas = {e.id: e for e in _etiquetas(db)}
    guardados = {
        (ct, etiqueta_id): (estado, costo)
        for ct, etiqueta_id, estado, costo in db.execute(
            select(EV.c.ct_transaction, EV.c.etiqueta_id, EV.c.estado, EV.c.costo)
        )
    }
    por_pedido: dict[tuple[int, int], list[Factura]] = defaultdict(list)
    for factura in lista:
        if factura.pedido is not None:
            por_pedido[factura.pedido].append(factura)

    reemplazos = _reemplazos(db, por_pedido)
    confirmados = [par for par, (estado, _) in guardados.items() if estado == CONFIRMADO]
    estados = dict.fromkeys(confirmados, CONFIRMADO)
    for ct, etiqueta_id in confirmados:
        for vigente in reemplazos.get(ct, ()):
            estados.setdefault((vigente, etiqueta_id), SEGURO)
    for etiqueta in etiquetas.values():
        for factura in por_pedido.get((etiqueta.manual_soh_id, etiqueta.manual_bra_id), ()):
            if factura.ct in reemplazos:
                continue
            if etiqueta.manual_cust_id and factura.cliente and etiqueta.manual_cust_id != factura.cliente:
                continue
            estados.setdefault((factura.ct, etiqueta.id), SEGURO)

    atadas = {ct for ct, _ in estados}
    usadas = {etiqueta_id for _, etiqueta_id in estados}
    rechazados = {par for par, (estado, _) in guardados.items() if estado == RECHAZADO}
    for par in _probables(
        [f for f in lista if f.ct not in atadas and f.ct not in reemplazos and not f.cobra_envio],
        [e for e in etiquetas.values() if e.manual_soh_id is None and e.sale_order_id is None and e.id not in usadas],
        rechazados,
    ):
        estados[par] = PROBABLE

    de_etiqueta: dict[int, list[int]] = defaultdict(list)
    for ct, etiqueta_id in sorted(estados):
        # Neither an invoice gone from GBP or invoiced again nor a cancelled label takes a part.
        if ct in facturas and ct not in reemplazos and etiqueta_id in etiquetas:
            de_etiqueta[etiqueta_id].append(ct)
    usar = [etiquetas[i] for i in de_etiqueta]
    reales = costos_de_etiquetas(db, usar, {e.id: cp_de_etiqueta(e) for e in usar})
    debidos: dict[tuple[int, int], tuple[str, Optional[Decimal]]] = {
        par: (estado, None) for par, estado in estados.items()
    }
    for etiqueta_id, cts in de_etiqueta.items():
        real = reales.get(etiqueta_id)
        if real is not None:
            # An invoice that charges the shipping already carries all of it: the others of the shipment get no part.
            cts = [ct for ct in cts if facturas[ct].cobra_envio] or cts
            for ct, parte in zip(cts, repartir(Decimal(real), [facturas[ct].total for ct in cts])):
                debidos[ct, etiqueta_id] = (estados[ct, etiqueta_id], parte)

    # A sure tie that no longer holds (cancelled label, order number changed) stays without cost, so it comes back by
    # itself when that is undone, however old the sale is.
    for par, (estado, _) in guardados.items():
        if estado == SEGURO:
            debidos.setdefault(par, (SEGURO, None))

    desde = hoy - RECIENTE
    ya_atadas = {ct for ct, _ in guardados}
    ya_usadas = {etiqueta_id for _, etiqueta_id in guardados}

    def en_alcance(ct: int, etiqueta_id: int) -> bool:
        return (
            todo
            or ct in ya_atadas
            or etiqueta_id in ya_usadas
            or facturas[ct].fecha >= desde
            or (etiqueta_id in etiquetas and etiquetas[etiqueta_id].fecha_envio >= desde)
        )

    plan = Plan(facturas)
    for par in sorted(debidos.keys() | guardados.keys()):
        antes, despues = guardados.get(par), debidos.get(par)
        if antes == despues or (despues is None and antes[0] == RECHAZADO):
            continue
        if antes is None and not en_alcance(*par):
            continue
        plan.cambios.append(Cambio(*par, antes, despues))
    plan.antes = defaultdict(Decimal)
    for (ct, _), (estado, costo) in guardados.items():
        if estado in CUENTAN:
            plan.antes[ct] += costo or 0
    plan.despues = plan.antes.copy()
    for cambio in plan.cambios:
        plan.despues[cambio.ct] += cambio.suma
    return plan


def sincronizar(db: Session, hoy: date, *, todo: bool = False) -> Plan:
    """Writes `planificar`'s changes (no commit). Each one only over the state it was planned from, so an answer somebody
    gave meanwhile is never overwritten."""
    plan = planificar(db, hoy, todo=todo)
    for cambio in plan.cambios:
        if cambio.antes is None:
            estado, costo = cambio.despues
            db.execute(
                insert(EV)
                .values(ct_transaction=cambio.ct, etiqueta_id=cambio.etiqueta_id, estado=estado, costo=costo)
                .on_conflict_do_nothing()
            )
            continue
        misma = and_(
            EV.c.ct_transaction == cambio.ct,
            EV.c.etiqueta_id == cambio.etiqueta_id,
            EV.c.estado == cambio.antes[0],
        )
        if cambio.despues is None:
            db.execute(delete(EV).where(misma))
        else:
            estado, costo = cambio.despues
            db.execute(update(EV).where(misma).values(estado=estado, costo=costo, updated_at=func.now()))
    return plan


def de_operaciones(db: Session, operacion_ids: list[int]) -> tuple[dict[int, list[dict]], dict[int, dict]]:
    """Of a page of documents: the shipments that count of each, and the one waiting for an answer."""
    if not operacion_ids:
        return {}, {}
    f = filas()
    cuentan = db.execute(
        select(f.c.operacion_id, f.c.envio_id, f.c.etiqueta_id, f.c.costo, f.c.linea_id, EV.c.estado)
        .join(EV, EV.c.id == f.c.envio_id)
        .where(f.c.operacion_id.in_(operacion_ids))
        .order_by(f.c.envio_id)
    ).all()
    esperan = db.execute(
        select(OP.c.id, EV.c.id, EV.c.etiqueta_id, EV.c.costo, EV.c.estado)
        .join(EV, and_(EV.c.ct_transaction == OP.c.ct_transaction, EV.c.estado == PROBABLE))
        .where(OP.c.id.in_(operacion_ids), OP.c.origen == ORIGEN_GBP, ~cobra_envio(OP.c.id))
        .order_by(EV.c.id)
    ).all()
    ids = {fila.etiqueta_id for fila in [*cuentan, *esperan]}
    if not ids:
        return {}, {}
    etiquetas = {
        i: {"shipping_id": shipping_id, "fecha_envio": fecha}
        for i, shipping_id, fecha in db.execute(
            select(EtiquetaEnvio.id, EtiquetaEnvio.shipping_id, EtiquetaEnvio.fecha_envio).where(
                EtiquetaEnvio.id.in_(ids)
            )
        )
    }
    por_op: dict[int, list[dict]] = defaultdict(list)
    for operacion_id, envio_id, etiqueta_id, costo, linea_id, estado in cuentan:
        via = "pedido" if estado == SEGURO else "cliente"
        por_op[operacion_id].append(
            {"id": envio_id, "costo": costo, "linea_id": linea_id, "via": via, **etiquetas[etiqueta_id]}
        )
    pregunta = {
        operacion_id: {"id": envio_id, "costo": costo, **etiquetas[etiqueta_id]}
        for operacion_id, envio_id, etiqueta_id, costo, _ in esperan
    }
    return dict(por_op), pregunta


def responder(
    db: Session, envio_id: int, *, es_de_esta_venta: bool, usuario_id: int, alcance: Optional[tuple[str, ...]]
) -> str:
    """Somebody's answer to a probable tie, audited like a manual cost (it changes the sale's cost). Commits. `alcance`:
    the seller names the user may see (None: every seller)."""
    envio = db.execute(
        select(VentaFueraEnvio).where(VentaFueraEnvio.id == envio_id).with_for_update()
    ).scalar_one_or_none()
    operacion = (
        envio
        and db.execute(
            select(VentaFueraOperacion).where(
                VentaFueraOperacion.ct_transaction == envio.ct_transaction, VentaFueraOperacion.origen == ORIGEN_GBP
            )
        ).scalar_one_or_none()
    )
    if operacion is None or (alcance is not None and operacion.vendedor not in alcance):
        raise EnvioNoEncontrado(envio_id)
    if envio.estado != PROBABLE:
        raise EnvioYaRespondido(envio.estado)
    envio.estado = CONFIRMADO if es_de_esta_venta else RECHAZADO
    envio.usuario_id = usuario_id
    envio.decidido_at = func.now()
    costo_manual.auditar(
        db,
        usuario_id=usuario_id,
        venta={
            "origen": "envio_por_fuera",
            "envio_id": envio.id,
            "etiqueta_id": envio.etiqueta_id,
            "tipo": operacion.tipo,
            "letra": operacion.letra,
            "punto_venta": operacion.punto_venta,
            "numero": operacion.numero,
        },
        item_id=None,
        antes={"envio": PROBABLE, "costo_envio": None},
        despues={
            "envio": envio.estado,
            "costo_envio": costo_manual.monto(envio.costo) if es_de_esta_venta else None,
        },
        motivo=None,
    )
    estado = envio.estado
    db.commit()
    return estado
