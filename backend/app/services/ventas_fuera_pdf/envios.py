"""The Tienda Nube shipping lines' cost (`ventas.ENVIOS`): what the carrier charged for the document's shipment.

Owner 09/12: "el costo depende del medio, habría que definirlo en base a lo que nos cobran en el caso de cada envío";
"ponele un estimado en base a envíos anteriores al mismo lugar". The TN shipping resolver (`tn_envio.costos_envio`)
gives each document ONE shipment cost (real Flex label, real EnvioPack charge or an estimate), net of VAT and final
(no Costo D factor: every reader takes a shipping line's `precio_costo` as is). Here it is stored:

- on ONE shipping line of the document: 2953 "Envio tienda nube" first, else 460 "Gastos de Envio", the first by
  renglon; any other shipping line of the document stores 0 (the shipment is counted once);
- with the line's sign: a credit note line (negative quantity) reverses it;
- 0 when the resolver has no cost: an UNKNOWN cost (`precio_costo` is NOT NULL), out of Total Gauss and markup like any
  line without cost, never a cost of 0. On a rerun with no cost found, the line keeps a carrier cost stored before
  (never downgraded to 0), but GBP's placeholder from before this rule (the PDF's cost, `_heredado`) goes to 0;
- never on a line with a manual cost applied (`costo_erp.costo_manual_aplicado`), and a manual cost on ANY shipping
  line of the document is its shipment's cost: the other shipping lines then store 0.

A sale of Pricing is not of Tienda Nube: `services/sale_operations` gives it its shipping cost, never this.

`costear_envios` recomputes every shipping line in scope and returns only those that change, so it can run again at
any time: an estimate is replaced by the real cost once the Flex label shows up (`recostear_ventas_fuera_erp
--envios`), and a run with nothing new changes nothing. The load (`carga`) calls it for the documents it stores.
"""

from __future__ import annotations

import logging
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Callable, Iterable, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.venta_fuera_pdf import VentaFueraOperacion, VentaFueraOperacionLinea
from app.services.ventas_fuera_gbp.vigencia import ORIGEN_PRICING
from app.services.ventas_fuera_pdf.costo_erp import (
    CENTAVO,
    CERO,
    Recosteo,
    costo_manual_aplicado,
    escribir,
)
from app.services.ventas_fuera_pdf.tn_envio import CostoEnvio, costos_envio
from app.services.ventas_fuera_pdf.ventas import ENVIOS

logger = logging.getLogger(__name__)

# The shipping item that carries the shipment when a document has both: "Envio tienda nube".
ENVIO_TIENDA_NUBE = 2953
# `fuentes`: the line's stored cost is not the resolver's today (recompute with `recostear --envios`).
FUENTE_PENDIENTE = "pendiente"
# `fuentes`: nobody knows the shipment's cost yet (stored 0 and the resolver has none either).
FUENTE_DESCONOCIDO = "desconocido"
# `fuentes`: the shipment is costed by hand on this line (a manual cost), so no other shipping line carries it.
FUENTE_MANUAL = "manual"


def fuentes(db: Session, lineas: Iterable[VentaFueraOperacionLinea]) -> dict[int, Optional[str]]:
    """Read time, for the list's order chip and tooltip: `{linea_id: fuente}` of the shipping lines among `lineas` that
    carry their document's shipment cost: `FUENTE_MANUAL` on a line with a manual cost (its document's other shipping
    lines carry nothing); else the resolver's source (real / estimado) when the stored cost is today's,
    `FUENTE_DESCONOCIDO` when it is 0 and the resolver has none, or `FUENTE_PENDIENTE` when it differs. A line not
    carrying the shipment, or whose stored cost the resolver no longer finds (`costear_envios` keeps it), is left out.
    One resolver call; if it fails the list still shows (no source), in a savepoint."""
    operaciones = {linea.operacion_id for linea in lineas if linea.item_id in ENVIOS}
    if not operaciones:
        return {}
    try:
        with db.begin_nested():
            # Per document, never per page: every shipping line of those documents (a fix's answer reads one line),
            # the carrier picked as `costear_envios` picks it: none in a document costed by hand.
            LN, OP = VentaFueraOperacionLinea, VentaFueraOperacion
            todas = db.execute(
                select(LN, costo_manual_aplicado().label("manual"))
                .join(OP, OP.id == LN.operacion_id)
                .where(LN.operacion_id.in_(sorted(operaciones)), LN.item_id.in_(ENVIOS))
            ).all()
            de_envio = [linea for linea, _ in todas]
            manuales = {linea.id for linea, manual in todas if manual}
            a_mano = {linea.operacion_id for linea in de_envio if linea.id in manuales}
            portadoras: dict[int, VentaFueraOperacionLinea] = {}
            for linea in de_envio:
                if linea.operacion_id in a_mano:
                    continue
                actual = portadoras.get(linea.operacion_id)
                if actual is None or _orden(linea) < _orden(actual):
                    portadoras[linea.operacion_id] = linea
            costos = costos_envio(db, list(portadoras)) if portadoras else {}
    except Exception:  # noqa: BLE001 - as in `costear_sin_bloquear`: a tooltip never breaks the list
        logger.warning("ventas por fuera: shipping cost source not resolved for the list", exc_info=True)
        return {}
    resultado: dict[int, Optional[str]] = dict.fromkeys(manuales, FUENTE_MANUAL)
    for op, linea in portadoras.items():
        envio = costos.get(op)
        sin_fuente = envio is None or envio.fuente is None
        if Decimal(linea.precio_costo) == 0:
            # 0 is the unknown cost: still unknown, or known now and waiting for `recostear --envios`.
            resultado[linea.id] = FUENTE_DESCONOCIDO if sin_fuente or not envio.costo else FUENTE_PENDIENTE
        elif sin_fuente:
            continue  # kept by `costear_envios`, its source unknown today
        elif _con_signo(envio.costo, linea.cantidad) == Decimal(linea.precio_costo):
            resultado[linea.id] = envio.fuente
        else:
            resultado[linea.id] = FUENTE_PENDIENTE
    return resultado


def _orden(linea: Any) -> tuple:
    """Which shipping line of a document carries its shipment's cost: the first in this order."""
    return (linea.item_id != ENVIO_TIENDA_NUBE, linea.renglon)


def lleva_el_envio(lineas: Iterable[Any]) -> Optional[Any]:
    """The line that carries the shipment's cost, of a document's or a pedido's; None when it charges no shipping."""
    return min((linea for linea in lineas if linea.item_id in ENVIOS), key=_orden, default=None)


def _sin_fuente(envio: Optional[CostoEnvio]) -> bool:
    return envio is None or envio.fuente is None


def _heredado(linea: VentaFueraOperacionLinea) -> bool:
    """The shipping line's stored cost is GBP's placeholder from before this rule, never a carrier charge: the PDF's
    Precio Costo (equal to `precio_costo_pdf`, or every line stored before that column). The ERP list cost cannot be
    one: costo SI has no cost for a Servicios item (`costo_si.lote`), so the ERP recompute stored 0 on them."""
    return linea.precio_costo_pdf is None or Decimal(linea.precio_costo) == Decimal(linea.precio_costo_pdf)


def _con_signo(costo: Optional[Decimal], cantidad: Decimal) -> Decimal:
    if costo is None:
        return CERO
    valor = Decimal(costo) if Decimal(cantidad) >= 0 else -Decimal(costo)
    return valor.quantize(CENTAVO, rounding=ROUND_HALF_UP)


def costear_sin_bloquear(db: Session, lineas: Iterable[VentaFueraOperacionLinea], motivo: str) -> None:
    """After a load or a fix: `costear_envios` (applied, no commit) for the documents of `lineas` that have a shipping
    line, in a savepoint. Whatever the resolver raises, the load or fix still goes through: those lines keep what they
    had (0 = unknown on a new line) and `recostear_ventas_fuera_erp --envios` fills them later. Any exception on
    purpose: the resolver reads several tables and outside data, and none of its failures may cost the user's upload
    or fix (logged with `motivo`)."""
    operacion_ids = sorted({ln.operacion_id for ln in lineas if ln.item_id in ENVIOS and ln.operacion_id is not None})
    if not operacion_ids:
        return
    try:
        with db.begin_nested():
            costear_envios(db, operacion_ids, aplicar=True, commit=False)
    except Exception:  # noqa: BLE001 - see the docstring: a resolver failure never blocks the caller
        logger.warning(
            "ventas por fuera: shipping cost not resolved (%s); run recostear --envios", motivo, exc_info=True
        )


def costear_envios(
    db: Session,
    operacion_ids: Optional[Iterable[int]] = None,
    desde: Optional[date] = None,
    hasta: Optional[date] = None,
    *,
    aplicar: bool = False,
    respaldo: Optional[Callable[[list[Recosteo]], None]] = None,
    commit: bool = True,
) -> list[Recosteo]:
    """The shipping lines (of the documents `operacion_ids`, or of those dated in `[desde, hasta]`, open ends
    allowed) whose stored `precio_costo` differs from the shipment cost (module docstring). `aplicar=False`
    (default) only reports; `aplicar=True` locks the lines, hands the changes to `respaldo` before writing and writes
    them (`costo_erp.escribir`: `commit=False` only flushes, inside the caller's transaction, as the load does). The
    resolver is asked once, for every document in scope."""
    LN, OP = VentaFueraOperacionLinea, VentaFueraOperacion
    query = (
        select(LN, OP.fecha, costo_manual_aplicado().label("manual"))
        .join(OP, OP.id == LN.operacion_id)
        .where(LN.item_id.in_(ENVIOS), OP.origen != ORIGEN_PRICING)
        .order_by(OP.fecha, LN.operacion_id, LN.renglon)
    )
    if operacion_ids is not None:
        query = query.where(LN.operacion_id.in_(sorted({int(i) for i in operacion_ids})))
    if desde is not None:
        query = query.where(OP.fecha >= desde)
    if hasta is not None:
        query = query.where(OP.fecha <= hasta)
    if aplicar:
        query = query.with_for_update(of=LN)
    todas = db.execute(query).all()
    # One cost per shipment: a manual cost on any shipping line of a document already costs its shipment, so the
    # resolver is not asked for it and its other shipping lines hold 0. A manual line itself is never written.
    costeadas_a_mano = {linea.operacion_id for linea, _, manual in todas if manual}
    filas = [(linea, fecha) for linea, fecha, manual in todas if not manual]
    if not filas:
        return []
    por_operacion: dict[int, list[VentaFueraOperacionLinea]] = {}
    for linea, _ in filas:
        if linea.operacion_id not in costeadas_a_mano:
            por_operacion.setdefault(linea.operacion_id, []).append(linea)
    costos = costos_envio(db, list(por_operacion)) if por_operacion else {}
    portadoras = {op: min(lineas, key=_orden).id for op, lineas in por_operacion.items()}
    cambios = []
    for linea, fecha in filas:
        envio = costos.get(linea.operacion_id)
        if portadoras.get(linea.operacion_id) != linea.id or (_sin_fuente(envio) and _heredado(linea)):
            despues = CERO
        elif _sin_fuente(envio):
            # The resolver found nothing today: keep a carrier cost stored before (never downgraded to 0).
            continue
        else:
            despues = _con_signo(envio.costo, linea.cantidad)
        if Decimal(linea.precio_costo) != despues:
            cambios.append(
                Recosteo(
                    linea.id,
                    fecha,
                    linea.item_id,
                    Decimal(linea.cantidad),
                    Decimal(linea.precio),
                    Decimal(linea.precio_costo),
                    despues,
                )
            )
    if aplicar and cambios:
        lineas = {linea.id: linea for linea, _ in filas}
        for cambio in cambios:
            # A line from before `precio_costo_pdf` (NULL: the PDF's cost IS `precio_costo`) keeps that cost as the
            # PDF's, so `_heredado` never takes the carrier's charge written now for GBP's placeholder. Same reading
            # for every reader (NULL and the old cost both mean "the PDF's").
            if lineas[cambio.linea_id].precio_costo_pdf is None:
                lineas[cambio.linea_id].precio_costo_pdf = cambio.antes
        escribir(db, cambios, lineas, respaldo, commit)
    return cambios
