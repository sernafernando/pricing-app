"""Printing a kept label again: Etiquetas ML, Envíos Flex and Checkeo Colecta share this rule.

Our copy goes first, and with a copy ML is not called (owner, 28/12: «para qué consumir una llamada si ya tenemos la
copia?»). A cancelled shipment never comes out, and that is decided with our own data: the shipment row, which every ML
webhook refreshes within seconds, or the ERP mirror. The small window this leaves: a shipment cancelled at ML whose
webhook has not reached us. Only when our data is clearly stale (the activity drain is not working, ML notified a change
we have not read yet, or there is no row) ML is asked how the shipment is; if it does not answer that either, the copy
stays put and ML decides by giving the label or not."""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Iterable, Optional

from fastapi.concurrency import run_in_threadpool
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.database import release_connection
from app.models.mercadolibre_order_shipping import MercadoLibreOrderShipping
from app.services import ml_webhook_service
from app.services.ml_orders_ingestion import shipment_refresh
from app.services.preparacion_etiquetas import copias
from app.services.preparacion_etiquetas.envios import COLECTA, FLEX, TRANSITORIOS, Pedido, envios_por_id, tipo_envio

logger = logging.getLogger(__name__)

CANCELADO = "El envío está cancelado"
SIN_CONFIRMAR = "No se pudo confirmar si el envío está cancelado; reintentá en unos minutos"
SIN_COPIA = "MercadoLibre ya no da esta etiqueta y no hay copia guardada"
TODAVIA_NO = "MercadoLibre todavía no da esta etiqueta: el envío no está listo para imprimir"

ANTES_DE_LISTO = {"pending", "handling"}
# Final: the parcel left, ML cannot cancel it anymore, so the row is right however old it is.
DESPACHADO = {"shipped", "delivered", "not_delivered"}

# ML's reasons to refuse a label, in Spanish.
_MOTIVOS_ML = {
    "invalid_shipment_ff_public": "Los envíos Fulfillment no permiten imprimir etiquetas desde acá",
    "invalid_shipment_mode": "Este envío no es de tipo ME2 (MercadoEnvíos 2)",
    "invalid_shipment_caller": "Usuario no autorizado para este envío",
}
# Failures of the call itself (`ml_webhook_service`), already told in Spanish. Any other code is ML refusing the label.
_FALLAS_DE_LA_LLAMADA = TRANSITORIOS | {
    "EMPTY_ID",
    "UNEXPECTED_JSON",
    "ZIP_NO_ZPL",
    "BAD_ZIP",
    "AUTH_ERROR",
    "ML_CLIENT_ERROR",
    "UNKNOWN_RESPONSE",
    "UNEXPECTED_ERROR",
}
# Longest ML is waited for when our data is stale.
ESTADO_ML_SEGUNDOS = 10.0


@dataclass
class Estado:
    """What our data says of the asked shipments. `con_copia` never holds a cancelled one."""

    con_copia: set[str] = field(default_factory=set)
    cancelados: set[str] = field(default_factory=set)
    # With a copy, but our data is stale: see `confirmar`.
    sin_confirmar: set[str] = field(default_factory=set)
    status: dict[str, str] = field(default_factory=dict)

    @property
    def sirven(self) -> set[str]:
        """The ones to print from our copy."""
        return self.con_copia - self.sin_confirmar


def estado(db: Session, shipment_ids: Iterable[str]) -> Estado:
    ids = {s for s in shipment_ids if s.isascii() and s.isdigit()}
    filas = {str(e.shipment_id): e for e in envios_por_id(db, ids)}
    status = {sid: e.status for sid, e in filas.items()}
    espejo = db.query(MercadoLibreOrderShipping.mlshippingid).filter(
        MercadoLibreOrderShipping.mlshippingid.in_(ids), MercadoLibreOrderShipping.mlstatus == "cancelled"
    )
    cancelados = {sid for sid, st in status.items() if st == "cancelled"} | {sid for (sid,) in espejo}
    try:
        con_copia = copias.con_copia(db, ids) - cancelados
    except SQLAlchemyError as exc:
        # No copy, then: the label is asked to ML, as before there were copies.
        db.rollback()
        logger.error("Etiquetas ML: no se pudo leer la copia de %s: %s", sorted(ids), type(exc).__name__)
        con_copia = set()
    al_dia = shipment_refresh.drain_al_dia(db, datetime.now(timezone.utc))
    frescas = {
        sid
        for sid, e in filas.items()
        if e.status in DESPACHADO or (al_dia and (e.notified_at is None or e.last_synced_at >= e.notified_at))
    }
    sin_confirmar = con_copia - frescas
    return Estado(con_copia, cancelados, sin_confirmar, status)


async def confirmar(actual: Estado, segundos: float = ESTADO_ML_SEGUNDOS) -> None:
    """Ask ML how the shipments our stale data cannot settle are. The ones it does not answer stay `sin_confirmar`.
    Call it with no transaction open."""
    if not actual.sin_confirmar:
        return
    lectura = await shipment_refresh.fetch_shipments([int(s) for s in actual.sin_confirmar], segundos, (1.0,))
    for shipment_id, envio in lectura.payloads.items():
        sid = str(shipment_id)
        if not envio.get("status"):
            continue
        actual.sin_confirmar.discard(sid)
        if envio["status"] == "cancelled":
            actual.con_copia.discard(sid)
            actual.cancelados.add(sid)


def sumar_copias(db: Session, pedido: Pedido, actual: Estado) -> dict[str, str]:
    """The copies a reprint delivers, in the order asked. Their shipments leave `pedido.validos` (what is
    asked to ML), their type and family go into `pedido`, and `pedido.errores` says why the rest is not printed."""
    envios = {str(e.shipment_id): e for e in envios_por_id(db, actual.sirven)}
    de_copia = copias.leer(db, [sid for sid in pedido.pedidos if sid in envios])
    for sid in de_copia:
        pedido.tipos[sid] = tipo_envio(envios[sid])
        pedido.familia[sid] = COLECTA if pedido.tipos[sid] == COLECTA else FLEX
    pedido.validos = [sid for sid in pedido.validos if sid not in actual.sirven | actual.cancelados]
    salen = {*pedido.validos, *de_copia}
    pedido.errores = [{"shipment_id": sid, "error": _motivo(sid, actual)} for sid in pedido.pedidos if sid not in salen]
    return de_copia


def _motivo(sid: str, actual: Estado) -> str:
    if sid in actual.cancelados:
        return CANCELADO
    if sid in actual.sin_confirmar:
        return SIN_CONFIRMAR
    return TODAVIA_NO if actual.status.get(sid) in ANTES_DE_LISTO else SIN_COPIA


async def reimprimir(db: Session, shipping_id: str) -> dict:
    """The label of one shipment, for the printer button of a row: {ok, zpl}, with copia: true when it is our copy, or
    {ok: false, error, code}. What ML gives leaves its copy; printing the copy renews it."""
    actual = estado(db, [shipping_id])
    engine = db.get_bind()
    release_connection(db)
    await confirmar(actual)
    if shipping_id in actual.cancelados:
        return {"ok": False, "error": f"{CANCELADO}: no se imprime su etiqueta", "code": "CANCELLED"}
    copia: Optional[str] = copias.leer(db, actual.sirven).get(shipping_id)
    release_connection(db)
    if copia:
        await run_in_threadpool(copias.guardar_impresas, engine, [copia], [shipping_id])
        return {"ok": True, "zpl": copia, "copia": True}

    resultado = await ml_webhook_service.fetch_shipment_label_zpl(shipping_id)
    if resultado["ok"]:
        await run_in_threadpool(copias.guardar_impresas, engine, [resultado["zpl"]], [shipping_id])
        return resultado
    code = resultado.get("code", "")
    if code in _FALLAS_DE_LA_LLAMADA:
        return {"ok": False, "error": resultado.get("error", "Error desconocido"), "code": code}
    logger.warning("ML no dio la etiqueta de %s: %s (%s)", shipping_id, code, resultado.get("error"))
    return {"ok": False, "error": _MOTIVOS_ML.get(code) or _motivo(shipping_id, actual), "code": code}
