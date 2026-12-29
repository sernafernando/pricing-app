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
   | nothing: who asked for it has no key left      | stays `enviando`   | the same: somebody who invoices takes it over |
   | a person closed it there, and not here        | stays `enviando`   | the same: the person closes it here too       |

One that was refused, or closed by a person, is looked for in Odoo for about a month (`espera_control`): it is never sent,
but its answer may have come late, or somebody may have issued it in Odoo. If it is there, it is recorded as issued and
told (`registrar`).

An issued document gets its PDF in the next turn; if that fails, only the PDF is asked for again. ARCA's homologation
only: with another `ODOO_ARCA_AMBIENTE` nothing is sent.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models.notificacion import EstadoNotificacion, Notificacion, SeveridadNotificacion
from app.models.usuario import Usuario
from app.models.venta_pedido import (
    CERRADO,
    EMITIDO,
    ENVIANDO,
    FACTURA,
    PRODUCCION,
    RECHAZADO,
    VIVOS,
    VentaDocumento,
    VentaPedido,
)
from app.services import document_history, ventas_fuera_motivos, ventas_pedidos
from app.services import ventas_fuera_precios as precios
from app.services.document_history import SALES_ORDER
from app.services.notificacion_service import crear_notificaciones_para_permisos
from app.services.notificacion_suscripciones import esta_silenciada
from app.services.odoo import facturas, own_key
from app.services.odoo.credenciales import PERMISO_GESTIONAR
from app.services.odoo.facturas import (
    AmbienteInesperado,
    ClaveReutilizada,
    Comprobante,
    Factura,
    FacturaCerrada,
    FacturaNoEmitida,
    Receptor,
    Renglon,
)
from app.services.odoo.rpc import Identidad, OdooCredencialesInvalidas, OdooPermiso
from app.services.pdf_prueba import marcar
from app.services.ventas_pedidos import INTENTOS_AVISO, PRIMER_CONTROL, CambioInvalido

logger = logging.getLogger(__name__)

Sesion = Callable[[], AbstractContextManager[Session]]

TIPO_AVISO = "odoo.factura_sin_respuesta"
TIPO_AVISO_INESPERADA = "odoo.factura_inesperada"
TOPE = timedelta(hours=1)
CONTROLES = 33  # of a refused or closed one: about a month
_ANTES = {RECHAZADO: "rechazada", CERRADO: "cerrada"}
_SIN_REINTENTO = (AmbienteInesperado, ClaveReutilizada, FacturaCerrada, own_key.WithoutKey)
_DEL_USUARIO_DE_ODOO = (OdooCredencialesInvalidas, OdooPermiso)


@dataclass(frozen=True)
class _Trabajo:
    documento_id: int
    clave: str
    ambiente: Optional[str]
    estado: str
    # What its PDF is called, once issued.
    nombre: str
    # Who asked for it: it goes with their key.
    persona: Optional[int] = None
    factura: Optional[Factura] = None
    # Of a credit note: its invoice's `clave`, why, and its products.
    clave_origen: str = ""
    motivo: str = ""
    item_ids: tuple[int, ...] = ()
    # What is wrong now with its customer or its products.
    problemas: str = ""


def espera(intentos: int) -> timedelta:
    """After that many attempts: 1, 2, 4... minutes, at most an hour."""
    return min(timedelta(minutes=2 ** min(intentos - 1, 10)), TOPE)


def espera_control(control: int) -> Optional[timedelta]:
    """Before that look at a refused or closed one: 10 minutes, 1 hour, 6 hours, and then a day; None: no more."""
    if control > CONTROLES:
        return None
    return min(PRIMER_CONTROL * 6 ** min(control - 1, 3), timedelta(days=1))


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
        if trabajo.estado in _ANTES:
            return _controlar(sesion, trabajo)
        return _traer_pdf(sesion, trabajo) if trabajo.estado == EMITIDO else _enviar(sesion, trabajo)
    except CambioInvalido:
        return None  # another worker settled it with the same answer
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
    if d is None:
        return None
    trabajo = {
        "documento_id": d.id,
        "clave": str(d.clave),
        "ambiente": d.ambiente,
        "estado": d.estado,
        "nombre": ventas_pedidos.nombre_impreso(d),
        "persona": d.creado_por_usuario_id,
    }
    if d.estado != ENVIANDO:
        return _Trabajo(**trabajo)
    if d.clase != FACTURA:
        origen = db.get_one(VentaDocumento, d.origen_id)
        return _Trabajo(
            **trabajo,
            clave_origen=str(origen.clave),
            motivo=d.credit_reason or "",
            item_ids=tuple(r.item_id for r in d.lineas),
        )
    pedido = db.get_one(VentaPedido, d.pedido_id)
    problemas = ventas_fuera_motivos.motivos(db, pedido, ventas_fuera_motivos.leer_cliente(db, pedido.pricing_cust_id))
    return _Trabajo(**trabajo, factura=_factura(d), problemas=". ".join(m.texto for m in problemas))


def _factura(d: VentaDocumento) -> Factura:
    return Factura(
        clave=str(d.clave),
        receptor=Receptor(
            d.receptor_cust_id, d.receptor_documento_tipo, d.receptor_documento, d.receptor_condicion_iva
        ),
        renglones=tuple(
            Renglon(r.item_id, r.descripcion, r.cantidad, r.precio_neto, r.iva, r.waived_price) for r in d.lineas
        ),
        total=precios.sumar([(r.iva, r.precio_neto * r.cantidad) for r in d.lineas]).total,
        moneda=d.moneda,
        cotizacion=d.cotizacion,
        referencia=f"Venta por fuera {d.pedido_id}",
    )


def _emitir(trabajo: _Trabajo, persona: Optional[Identidad]) -> Comprobante:
    if trabajo.factura is None:
        return facturas.acreditar(trabajo.clave, trabajo.clave_origen, trabajo.motivo, trabajo.item_ids, persona)
    if trabajo.problemas:
        # An earlier attempt may have issued it: only Odoo knows.
        if (emitida := facturas.consultar(trabajo.clave, persona)) is None:
            raise FacturaNoEmitida(f"{trabajo.problemas}.")
        return emitida
    return facturas.emitir(trabajo.factura, persona)


def _enviar(sesion: Sesion, trabajo: _Trabajo) -> str:
    try:
        comprobante = own_key.act(sesion, trabajo.persona, lambda persona: _emitir(trabajo, persona))
    except FacturaNoEmitida as error:
        with sesion() as db:
            pedido_id = ventas_pedidos.registrar_rechazo(db, trabajo.documento_id, str(error)).pedido_id
        document_history.publish(SALES_ORDER, pedido_id)
        return "refused"
    except Exception as error:  # noqa: BLE001 - whatever it is, it may have been issued: it is asked again
        logger.warning("document %s has no answer: %s", trabajo.documento_id, type(error).__name__)
        return _sin_respuesta(sesion, trabajo.documento_id, error)
    return _emitido(sesion, trabajo, comprobante)


def _emitido(sesion: Sesion, trabajo: _Trabajo, comprobante: Comprobante) -> str:
    with sesion() as db:
        pedido_id, inesperado = registrar(db, trabajo.documento_id, comprobante)
    document_history.publish(SALES_ORDER, pedido_id)
    return "issued_late" if inesperado else "issued"


def _controlar(sesion: Sesion, trabajo: _Trabajo) -> str:
    """One refused or closed: whether Odoo has it as issued after all."""
    comprobante = None
    try:
        comprobante = facturas.buscar_emitida(trabajo.clave)
    except Exception as error:  # noqa: BLE001 - nothing is known: it is looked for again
        logger.warning("document %s could not be checked: %s", trabajo.documento_id, type(error).__name__)
    if comprobante is not None:
        return _emitido(sesion, trabajo, comprobante)
    with sesion() as db:
        ventas_pedidos.controlar_despues(db, trabajo.documento_id, _proximo_control)
    return "checked"


def _proximo_control(hechos: int) -> Optional[datetime]:
    falta = espera_control(hechos + 1)
    return datetime.now(UTC) + falta if falta else None


def registrar(db: Session, documento_id: int, comprobante: Comprobante) -> tuple[int, bool]:
    """Save an issued document, whatever Pricing believed of it. Its sale, and whether it was not expected: Pricing had
    it as refused or closed. That, and a total that is not Pricing's, are told."""
    documento = db.get_one(VentaDocumento, documento_id)
    ventas_pedidos.tomar(db, documento.pedido_id)
    db.refresh(documento)
    antes = _ANTES.get(documento.estado)
    esperado = precios.sumar([(r.iva, r.precio_neto * r.cantidad) for r in documento.lineas]).total
    ventas_pedidos.registrar_emision(db, documento_id, qr=comprobante.qr, **_datos(comprobante))
    if antes or comprobante.total != esperado:
        try:
            with db.begin_nested():
                _avisar(db, documento, _inesperado(db, documento, antes, esperado), TIPO_AVISO_INESPERADA)
        except Exception as fallo:  # noqa: BLE001 - it is recorded all the same, and its history says it
            logger.error("document %s: nobody was told: %s", documento_id, type(fallo).__name__)
    return documento.pedido_id, antes is not None


def _inesperado(db: Session, documento: VentaDocumento, antes: Optional[str], esperado: Decimal) -> str:
    partes = [
        f"ARCA emitió la {ventas_pedidos.nombre(documento)} {documento.letra} {documento.numero} de la venta por fuera "
        f"N° {documento.pedido_id}" + (f", que en Pricing estaba {antes}." if antes else ".")
    ]
    if documento.total != esperado:
        partes.append(f"Su total es {documento.total} y en Pricing era {esperado}.")
    otra = db.scalar(
        select(VentaDocumento.id)
        .where(
            VentaDocumento.pedido_id == documento.pedido_id,
            VentaDocumento.id != documento.id,
            VentaDocumento.clase == documento.clase,
            VentaDocumento.origen_id.is_not_distinct_from(documento.origen_id),
            VentaDocumento.estado.in_(VIVOS),
        )
        .limit(1)
    )
    if otra is not None:
        partes.append(
            "La venta tiene otra factura: revisá cuál va y hacé la nota de crédito de la otra."
            if documento.clase == FACTURA
            else "Esa factura tiene otra nota de crédito: revisalas."
        )
    elif documento.clase == FACTURA:
        partes.append("Revisá que la venta sea la misma; si no va, hacé la nota de crédito.")
    return " ".join(partes)


def _datos(c: Comprobante) -> dict[str, Any]:
    return {
        "odoo_move_id": c.odoo_id,
        "ambiente": c.ambiente,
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
                    _avisar(db, documento, _sin_noticias(documento, error), TIPO_AVISO)
            except Exception as fallo:  # noqa: BLE001 - the attempt is counted all the same: the page says it
                logger.error("document %s: nobody was told: %s", documento_id, type(fallo).__name__)
        pedido_id = documento.pedido_id
    document_history.publish(SALES_ORDER, pedido_id)
    return "unanswered"


def _sin_noticias(documento: VentaDocumento, error: Exception) -> str:
    con_reintento = not isinstance(error, _SIN_REINTENTO)
    if isinstance(error, FacturaCerrada):
        return (
            f"La {ventas_pedidos.nombre(documento)} de la venta por fuera N° {documento.pedido_id} quedó a medio cerrar. "
            f"{error}."
        )
    que_sigue = "Se sigue preguntando sola" if con_reintento else "No se reintenta sola: hay que revisarla en Odoo"
    if isinstance(error, own_key.WithoutKey):
        que_sigue = (
            "No se reintenta sola: alguien que facture y tenga clave de Odoo tiene que abrir la venta y tocar "
            "Preguntar de nuevo"
        )
    return (
        f"No sabemos si se emitió la {ventas_pedidos.nombre(documento)} de la venta por fuera "
        f"N° {documento.pedido_id}: {documento.ultimo_error}. {que_sigue}. No la factures en otro lado."
    )


def _avisar(db: Session, documento: VentaDocumento, mensaje: str, tipo: str) -> None:
    """To the administrators of Odoo and to who asked for it."""
    datos = {"tipo": tipo, "item_id": documento.pedido_id, "mensaje": mensaje}
    critica = SeveridadNotificacion.CRITICAL
    avisados = crear_notificaciones_para_permisos(
        db, permisos_requeridos=[PERMISO_GESTIONAR], severidad=critica, **datos
    )
    autor = db.get(Usuario, documento.creado_por_usuario_id) if documento.creado_por_usuario_id else None
    if autor is None or not autor.activo or autor.id in {n.user_id for n in avisados}:
        return
    if not esta_silenciada(db, autor.id, tipo):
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
