"""Sending the invoices and credit notes that Pricing wrote down to Odoo and ARCA (odoo-roadmap track C, P6). The
`odoo.invoices` job calls `enviar_pendientes`; nobody else does.

One document at a time, with no session open while Odoo is called (up to a couple of minutes):

1. `apartar` takes it for 5 minutes. If this process dies, it is taken again after that, with the same `clave`: Odoo
   returns the one that was issued, or issues it if it was not. Two at once end in the same document too.
2. What it says is read from the document's own copy, so every attempt sends the same content.
3. The answer is saved. What each failure means:

   | Odoo said                                     | The document       | Then                                          |
   |-----------------------------------------------|--------------------|-----------------------------------------------|
   | not issued (`FacturaNoEmitida`)               | `rechazado`        | the operator corrects it                      |
   | nothing, or it failed                         | stays `enviando`   | again in 1, 2, 4... min, up to an hour; a     |
   |                                               |                    | bell at the 5th                               |
   | the operator's key or rights are wrong        | stays `enviando`   | the same, with the bell at once               |
   | another ARCA, or the key has other content    | stays `enviando`   | nothing by itself: a bell at once             |

An issued document gets its PDF in the next turn; if that fails, only the PDF is asked for again. ARCA's homologation
only: with another `ODOO_ARCA_AMBIENTE` nothing is sent.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Optional

from sqlalchemy.orm import Session, selectinload

from app.core.config import settings
from app.models.notificacion import EstadoNotificacion, Notificacion, SeveridadNotificacion
from app.models.usuario import Usuario
from app.models.venta_pedido import EMITIDO, ENVIANDO, FACTURA, PRODUCCION, VentaDocumento, VentaPedido
from app.services import document_history, ventas_fuera_motivos, ventas_pedidos
from app.services import ventas_fuera_precios as precios
from app.services.document_history import SALES_ORDER
from app.services.notificacion_service import crear_notificaciones_para_permisos
from app.services.notificacion_suscripciones import esta_silenciada
from app.services.odoo import facturas
from app.services.odoo.credenciales import PERMISO_GESTIONAR
from app.services.odoo.facturas import (
    AmbienteInesperado,
    ClaveReutilizada,
    Comprobante,
    Factura,
    FacturaNoEmitida,
    Receptor,
    Renglon,
)
from app.services.odoo.rpc import OdooCredencialesInvalidas, OdooPermiso
from app.services.pdf_prueba import marcar
from app.services.ventas_pedidos import INTENTOS_AVISO, CambioInvalido

logger = logging.getLogger(__name__)

Sesion = Callable[[], AbstractContextManager[Session]]

TIPO_AVISO = "odoo.factura_sin_respuesta"
TOPE = timedelta(hours=1)
_SIN_REINTENTO = (AmbienteInesperado, ClaveReutilizada)
_DEL_USUARIO_DE_ODOO = (OdooCredencialesInvalidas, OdooPermiso)
_NOMBRES = {FACTURA: "factura"}


@dataclass(frozen=True)
class _Trabajo:
    documento_id: int
    clave: str
    ambiente: Optional[str]
    emitido: bool
    # What its PDF is called, once issued.
    nombre: str
    factura: Optional[Factura] = None
    # Of a credit note: its invoice's `clave`, and why.
    clave_origen: str = ""
    motivo: str = ""
    # What is wrong now with its customer or its products.
    problemas: str = ""


def espera(intentos: int) -> timedelta:
    """After that many attempts: 1, 2, 4... minutes, at most an hour."""
    return min(timedelta(minutes=2 ** min(intentos - 1, 10)), TOPE)


def enviar_pendientes(sesion: Sesion, seguir: Callable[[], bool]) -> dict[str, int]:
    """Send every document that is due, while `seguir` says so. How many ended in each way; `held`: the ones that wait
    for Odoo to be configured, or for ARCA's homologation."""
    with sesion() as db:
        ids = ventas_pedidos.documentos_pendientes(db, datetime.now(UTC))
    if ids and ventas_fuera_motivos.sin_habilitar():
        return {"held": len(ids)}
    cuenta: dict[str, int] = {}
    for documento_id in ids:
        if not seguir():
            break
        if resultado := _procesar(sesion, documento_id):
            cuenta[resultado] = cuenta.get(resultado, 0) + 1
    return cuenta


def _procesar(sesion: Sesion, documento_id: int) -> Optional[str]:
    try:
        with sesion() as db:
            if not ventas_pedidos.apartar(db, documento_id, datetime.now(UTC)):
                return None  # another worker has it
        with sesion() as db:
            trabajo = _leer(db, documento_id)
        if trabajo is None:
            return None
        return _traer_pdf(sesion, trabajo) if trabajo.emitido else _enviar(sesion, trabajo)
    except CambioInvalido:
        return None  # settled meanwhile, by another worker or by a person
    except Exception as error:  # noqa: BLE001 - one document never stops the others
        logger.error("document %s: %s", documento_id, type(error).__name__)
        _contar_fallo(sesion, documento_id, error)
        return "error"


def _contar_fallo(sesion: Sesion, documento_id: int, error: Exception) -> None:
    """Pricing itself failed, maybe after ARCA issued it: it counts as an attempt without an answer, and is told as one.
    If not even this can be saved, it is due again in 5 minutes."""
    # The class only: a database error's text carries the row.
    fallo = RuntimeError(f"Pricing no pudo guardar la respuesta ({type(error).__name__})")
    try:
        with sesion() as db:
            emitido = db.get_one(VentaDocumento, documento_id).estado == EMITIDO
        if emitido:
            _sin_pdf(sesion, documento_id, fallo)
        else:
            _sin_respuesta(sesion, documento_id, fallo)
    except Exception as otro:  # noqa: BLE001 - the database is not taking anything
        logger.error("document %s: the failure was not counted: %s", documento_id, type(otro).__name__)


def _leer(db: Session, documento_id: int) -> Optional[_Trabajo]:
    d = db.get(VentaDocumento, documento_id, options=[selectinload(VentaDocumento.lineas)])
    if d is None or d.estado not in (ENVIANDO, EMITIDO):
        return None
    trabajo = {
        "documento_id": d.id,
        "clave": str(d.clave),
        "ambiente": d.ambiente,
        "emitido": d.estado == EMITIDO,
        "nombre": ventas_pedidos.nombre_impreso(d),
    }
    if d.clase != FACTURA:
        origen = db.get_one(VentaDocumento, d.origen_id)
        return _Trabajo(**trabajo, clave_origen=str(origen.clave), motivo=d.credit_reason or "")
    problemas = []
    if d.estado == ENVIANDO:
        pedido = db.get_one(VentaPedido, d.pedido_id)
        problemas = ventas_fuera_motivos.motivos(
            db, pedido, ventas_fuera_motivos.leer_cliente(db, pedido.pricing_cust_id)
        )
    return _Trabajo(**trabajo, factura=_factura(d), problemas=". ".join(m.texto for m in problemas))


def _factura(d: VentaDocumento) -> Factura:
    return Factura(
        clave=str(d.clave),
        receptor=Receptor(
            d.receptor_cust_id, d.receptor_documento_tipo, d.receptor_documento, d.receptor_condicion_iva
        ),
        renglones=tuple(Renglon(r.item_id, r.descripcion, r.cantidad, r.precio_neto, r.iva) for r in d.lineas),
        total=precios.sumar([(r.iva, r.precio_neto * r.cantidad) for r in d.lineas]).total,
        moneda=d.moneda,
        cotizacion=d.cotizacion,
        referencia=f"Venta por fuera {d.pedido_id}",
    )


def _emitir(trabajo: _Trabajo) -> Comprobante:
    if trabajo.factura is None:
        return facturas.acreditar(trabajo.clave, trabajo.clave_origen, trabajo.motivo)
    if trabajo.problemas:
        # An earlier attempt may have issued it: only Odoo knows.
        if (emitida := facturas.consultar(trabajo.clave)) is None:
            raise FacturaNoEmitida(f"{trabajo.problemas}.")
        return emitida
    return facturas.emitir(trabajo.factura)


def _enviar(sesion: Sesion, trabajo: _Trabajo) -> str:
    try:
        comprobante = _emitir(trabajo)
    except FacturaNoEmitida as error:
        with sesion() as db:
            pedido_id = ventas_pedidos.registrar_rechazo(db, trabajo.documento_id, str(error)).pedido_id
        document_history.publish(SALES_ORDER, pedido_id)
        return "refused"
    except Exception as error:  # noqa: BLE001 - whatever it is, it may have been issued: it is asked again
        logger.warning("document %s has no answer: %s", trabajo.documento_id, type(error).__name__)
        return _sin_respuesta(sesion, trabajo.documento_id, error)
    with sesion() as db:
        pedido_id = ventas_pedidos.registrar_emision(
            db, trabajo.documento_id, qr=comprobante.qr, **_datos(comprobante)
        ).pedido_id
    document_history.publish(SALES_ORDER, pedido_id)
    return "issued"


def _datos(c: Comprobante) -> dict[str, Any]:
    return {
        "odoo_move_id": c.odoo_id,
        # `facturas` returns nothing of any other.
        "ambiente": settings.ODOO_ARCA_AMBIENTE,
        "tipo": c.tipo,
        "letra": c.letra,
        "numero": c.numero,
        "fecha": c.fecha,
        "cae": c.cae,
        "cae_vence": c.cae_vence,
        "neto": c.neto,
        "importe_iva": c.total - c.neto,
        "total": c.total,
    }


def _sin_respuesta(sesion: Sesion, documento_id: int, error: Exception) -> str:
    con_reintento = not isinstance(error, _SIN_REINTENTO)
    with sesion() as db:
        documento = db.get_one(VentaDocumento, documento_id)
        intentos, anterior = documento.intentos + 1, documento.ultimo_error
        cuando = datetime.now(UTC) + espera(intentos) if con_reintento else None
        ventas_pedidos.reintentar_documento(db, documento.id, str(error), cuando)
        # One that a person has to solve is told at once, and once for each different problem.
        de_una_persona = isinstance(error, _SIN_REINTENTO + _DEL_USUARIO_DE_ODOO)
        if documento.ultimo_error != anterior if de_una_persona else intentos == INTENTOS_AVISO:
            try:
                with db.begin_nested():
                    _avisar(db, documento, con_reintento)
            except Exception as fallo:  # noqa: BLE001 - the attempt is counted all the same: the page says it
                logger.error("document %s: nobody was told: %s", documento_id, type(fallo).__name__)
        pedido_id = documento.pedido_id
    document_history.publish(SALES_ORDER, pedido_id)
    return "unanswered"


def _avisar(db: Session, documento: VentaDocumento, con_reintento: bool) -> None:
    """To the administrators of Odoo and to who asked for it."""
    mensaje = (
        f"No sabemos si se emitió la {_NOMBRES.get(documento.clase, 'nota de crédito')} de la venta por fuera "
        f"N° {documento.pedido_id}: {documento.ultimo_error}. "
        + ("Se sigue preguntando sola" if con_reintento else "No se reintenta sola: hay que revisarla en Odoo")
        + ". No la factures en otro lado."
    )
    datos = {"tipo": TIPO_AVISO, "item_id": documento.pedido_id, "mensaje": mensaje}
    critica = SeveridadNotificacion.CRITICAL
    avisados = crear_notificaciones_para_permisos(
        db, permisos_requeridos=[PERMISO_GESTIONAR], severidad=critica, **datos
    )
    autor = db.get(Usuario, documento.creado_por_usuario_id) if documento.creado_por_usuario_id else None
    if autor is None or not autor.activo or autor.id in {n.user_id for n in avisados}:
        return
    if not esta_silenciada(db, autor.id, TIPO_AVISO):
        db.add(Notificacion(user_id=autor.id, severidad=critica, estado=EstadoNotificacion.PENDIENTE, **datos))


def _traer_pdf(sesion: Sesion, trabajo: _Trabajo) -> str:
    try:
        contenido = facturas.pdf(trabajo.clave)
        if trabajo.ambiente != PRODUCCION:
            contenido = marcar(contenido, trabajo.nombre)  # never kept without it
    except Exception as error:  # noqa: BLE001 - the document is issued: only its PDF is missing
        logger.warning("the PDF of document %s did not come: %s", trabajo.documento_id, type(error).__name__)
        return _sin_pdf(sesion, trabajo.documento_id, error)
    with sesion() as db:
        ventas_pedidos.guardar_pdf(db, trabajo.documento_id, contenido)
    return "pdf"


def _sin_pdf(sesion: Sesion, documento_id: int, error: Exception) -> str:
    with sesion() as db:
        intentos = db.get_one(VentaDocumento, documento_id).intentos + 1
        ventas_pedidos.reintentar_pdf(db, documento_id, type(error).__name__, datetime.now(UTC) + espera(intentos))
    return "without_pdf"
