"""The WhatsApp inbox (WAHA bandeja B1; owner L7 Q3 "por ahora ponelo con un permiso", L9, L20-L21): the chats the
reconcile stored, for users with `whatsapp.ver`, limited to the lines each one may read (B1b, owner L-owner-0312-2/4:
`services/whatsapp_accesos`), plus the loans to cover a colleague (`/accesos`). Sends: a text (`POST /chats/{id}/mensajes`, W1), a
file (`POST /chats/{id}/adjuntos`) contact cards (`POST /chats/{id}/contactos`) and a forward (`POST /mensajes/{id}/reenviar`), always from each chat's own line
(or the other line of the loan that covers it),
through `services/whatsapp/envios`; and edits a sent text (`PUT /mensajes/{id}`, `services/whatsapp/edicion`)."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
from pathlib import PurePath
import mimetypes
import re
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Path, Query, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.deps import require_permiso
from app.core.config import settings
from app.core.database import get_db
from app.models.usuario import Usuario
from app.models.whatsapp import WhatsappChat, WhatsappPhone
from app.schemas.cliente_contacto import datos_out
from app.schemas.whatsapp_bandeja import (
    AccesoIn,
    AccesoOut,
    CarpetaConteoOut,
    ChatDetalleOut,
    ChatsDeClientesIn,
    ChatsDeClientesOut,
    ChatsListaOut,
    ContactoOut,
    ContactosIn,
    ContactosOut,
    ConteosOut,
    DerivacionOut,
    DerivarEstadoOut,
    DerivarIn,
    DerivarOut,
    EdicionIn,
    EnvioIn,
    EstadoOut,
    LineaOut,
    MensajeOut,
    MensajesOut,
    OpcionesPrestamoOut,
    PrestamoChatOut,
    ProductoMencionadoOut,
    ProductosMencionadosOut,
    ReenvioIn,
    ReenvioOut,
    ReenvioResultadoOut,
    VistaPreviaOut,
    UnreadChatsOut,
    chat_out,
)
from app.services import cliente_contacto, clientes_alta_pendiente
from app.services import crm_clasificaciones as clasificaciones
from app.services import whatsapp_bandeja as servicio
from app.services import whatsapp_accesos as accesos
from app.services import whatsapp_alta, whatsapp_media
from app.services import whatsapp_productos
from app.services.whatsapp import derivar as derivaciones
from app.services.whatsapp import contactos, edicion, envios, estado, live, unread
from app.services.cliente_contacto import ContactoError
from app.services.crm_actividad import ActividadError
from app.services.permisos_service import verificar_permiso

router = APIRouter(prefix="/whatsapp", tags=["whatsapp"])

PERMISO = "whatsapp.ver"
CONFIG = "whatsapp.config"
RESPONDER = "whatsapp.responder"


# Ids separated by commas, up to `MAX_IDS` (what one live event lists, `live.MAX_MESSAGES`).
IDS = r"^[1-9]\d{0,17}(,[1-9]\d{0,17})*$"
MAX_IDS = 200


def _ids(texto: Optional[str]) -> Optional[List[int]]:
    if not texto:
        return None
    ids = [int(x) for x in texto.split(",")]
    if len(ids) > MAX_IDS:
        raise HTTPException(status_code=422, detail=f"Hasta {MAX_IDS} ids por pedido")
    return ids


def _lector(db: Session, usuario: Usuario) -> accesos.Lector:
    return accesos.lector_de(db, usuario)


def _rechazo(error: ContactoError) -> HTTPException:
    return HTTPException(status_code=error.status, detail=str(error))


@router.get("/chats", response_model=ChatsListaOut)
def listar_chats(
    phone_id: Optional[int] = Query(None, ge=1, description="La línea (teléfono de WhatsApp); vacío = todas"),
    filtro: Optional[servicio.Filtro] = Query(None, description="mios, sin_responder, por_vincular o internos"),
    q: Optional[str] = Query(None, max_length=100, description="Nombre o número de WhatsApp, o el cliente vinculado"),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    carpeta: Optional[str] = Query(
        None, pattern=r"^(bandeja|[1-9]\d{0,8})$", description="Una carpeta propia (id) o 'bandeja'; vacío = todas"
    ),
    etiqueta: Optional[int] = Query(None, ge=1, le=2**31 - 1, description="Una etiqueta global o propia"),
    chat_ids: Optional[str] = Query(None, pattern=IDS, description="Solo estas filas (ids separados por comas)"),
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> ChatsListaOut:
    """The inbox's chats, newest message first, with the count of every filter on the line and the active lines.
    `mios`: chats whose effective vendedor (the linked customer's, else the phone's owner) is the user's GBP
    vendedor, plus the chats whose latest hand-off ("Pasar a mi WhatsApp", W4) went to the user. `carpeta` and `etiqueta` narrow the list and its counts; `carpetas` is the rail of my folders (the
    inbox first) under every filter but the folder. `chat_ids`: only those rows of the list (the live list replaces
    just what changed; one that is missing no longer matches), with the whole list's total and counts. Each chat says
    how many messages this user has not seen (a new user's count starts with this call, at 0)."""
    unread.ensure_start(db, usuario.id)
    try:
        items, total, conteos, lineas, carpetas = servicio.listar_organizado(
            db,
            phone_id=phone_id,
            filtro=filtro,
            q=q,
            lector=_lector(db, usuario),
            limit=limit,
            offset=offset,
            carpeta=carpeta if carpeta in (None, servicio.BANDEJA) else int(carpeta),
            etiqueta=etiqueta,
            chat_ids=_ids(chat_ids),
        )
    except ContactoError as error:
        raise _rechazo(error) from error
    return ChatsListaOut(
        items=[chat_out(c) for c in items],
        total=total,
        conteos=ConteosOut(**conteos),
        lineas=[LineaOut(phone_id=x.phone_id, linea=x.linea) for x in lineas],
        carpetas=[CarpetaConteoOut(**asdict(x)) for x in carpetas],
    )


@router.post("/chats/de-clientes", response_model=ChatsDeClientesOut)
def chats_de_clientes(
    datos: ChatsDeClientesIn,
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> ChatsDeClientesOut:
    """Read-only: each customer's newest inbox chat the user may read (`whatsapp.ver`, same lines as the list), for
    the Métricas por fuera "Clientes" ranking's WhatsApp link. A POST only to carry a long list of customers."""
    return ChatsDeClientesOut(chats=servicio.chats_de_clientes(db, datos.cust_ids, _lector(db, usuario)))


@router.get("/chats/{chat_id}", response_model=ChatDetalleOut)
def ver_chat(
    chat_id: int = Path(..., ge=1),
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> ChatDetalleOut:
    """One inbox chat with the linked customer's effective contacts and vendedor, and the customer's other chats."""
    try:
        actual, otros = servicio.chat(db, chat_id, _lector(db, usuario))
    except ContactoError as error:
        raise _rechazo(error) from error
    datos = (
        cliente_contacto.datos_clientes(db, [actual.cust_id], usuario).get(actual.cust_id) if actual.cust_id else None
    )
    phone = db.get(WhatsappPhone, actual.phone_id)
    responde = verificar_permiso(db, usuario, RESPONDER)
    way = envios.route(db, usuario, db.get(WhatsappChat, chat_id), phone)
    prestamo = _prestamo_out(db, usuario, actual, phone, way)
    linea = envios.motivo_sin_escritura(phone, usuario.sm_id)  # handing off is for one's own line, never a lent one
    familiar = accesos.es_familiar(db, actual.phone_id, actual.telefono)
    motivo = derivaciones.motivo_sin_derivar(db, usuario, responde, str(linea) if linea else None, familiar)
    puede_vincular = verificar_permiso(db, usuario, whatsapp_alta.PERMISO_VINCULAR)
    alta = clientes_alta_pendiente.del_chat(db, chat_id) if puede_vincular and not actual.cust_id else None
    return ChatDetalleOut(
        chat=chat_out(actual),
        cliente=datos_out(datos) if datos else None,
        otros_chats=[chat_out(c) for c in otros],
        puede_responder=responde and way.refusal is None and (way.loan is None or prestamo is not None),
        prestamo=prestamo,
        puede_prestar=accesos.may_lend(db, usuario, phone),
        cliente_de_otro_vendedor=envios.cliente_de_otro_vendedor(db, usuario.sm_id, actual.cust_id, phone, datos),
        familiar=familiar,
        puede_marcar_familiar=phone.owner_usuario_id is not None and phone.owner_usuario_id == usuario.id,
        derivar=DerivarEstadoOut(puede=motivo is None, motivo=motivo),
        adjunto_max_mb=_adjunto_max_mb(),
        derivacion=_derivacion_out(derivaciones.ultima(db, actual.chat_id)),
        alta_pendiente=alta,
    )


def _prestamo_out(
    db: Session, usuario: Usuario, chat: servicio.ChatBandeja, phone: WhatsappPhone, way: envios.Route
) -> Optional[PrestamoChatOut]:
    """The loan by which the user covers this chat, None when he does not."""
    loan = accesos.loan_for(accesos.loans_of(db, usuario.id, usuario.sm_id, [phone.id]), phone.id, chat.cust_id)
    if loan is None:
        return None
    datos = next(iter(accesos.listar(db, usuario, acceso_id=loan.id)), None)
    if datos is None:  # it ended between the two reads
        return None
    return PrestamoChatOut(
        id=loan.id,
        linea_entera=loan.cust_id is None,
        otorgado_por=datos.otorgado_por,
        vendedor=datos.vendedor,
        linea=phone.label,
        motivo=loan.motivo,
        desde=loan.desde,
        hasta=loan.hasta,
        responde=bool(loan.puede_responder),
        otra_linea=way.phone.id != phone.id,
        responde_linea=way.phone.label if loan.puede_responder else None,
        responde_numero=way.phone.numero if loan.puede_responder else None,
        problema=str(way.refusal) if loan.puede_responder and way.refusal else None,
    )


@router.get("/mensajes/{mensaje_id}/media", response_class=FileResponse)
def ver_media(
    mensaje_id: int = Path(..., ge=1),
    miniatura: bool = Query(False, description="Una miniatura JPEG de hasta 320 px (solo imágenes)"),
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> FileResponse:
    """A message's photo, video, audio or document (B3b), from WAHA the first time and then from the disk cache. Same
    visibility as the chat's messages: 404 otherwise. 410 when WhatsApp no longer has it, 413 above the size limit,
    503 when WAHA fails. Types a browser could run are only downloaded (application/octet-stream)."""
    try:
        a = whatsapp_media.archivo(db, mensaje_id, _lector(db, usuario), miniatura=miniatura)
    except ContactoError as error:
        raise _rechazo(error) from error
    return FileResponse(
        a.ruta,
        media_type=a.mimetype,
        filename=a.nombre,
        content_disposition_type="inline" if a.en_linea else "attachment",
        headers={
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox",
            "Cache-Control": "private, max-age=86400",
        },
    )


@router.get("/chats/{chat_id}/productos", response_model=ProductosMencionadosOut)
def ver_productos_mencionados(
    chat_id: int = Path(..., ge=1),
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> ProductosMencionadosOut:
    """Our products the chat mentions (WhatsApp <-> producto): a linked MercadoLibre listing (id or link) or one of our
    EANs in its latest messages, each with its ML list price and stock (never a cost), the listings named and the last
    mention. Same access as the chat itself (owner 2026-12-11: sellers need no `productos.ver`): 404 when the chat is
    not the user's to read, as its messages, familiar rules included."""
    try:
        servicio.chat(db, chat_id, _lector(db, usuario))
    except ContactoError as error:
        raise _rechazo(error) from error
    return ProductosMencionadosOut(
        items=[ProductoMencionadoOut(**p) for p in whatsapp_productos.mencionados(db, chat_id)]
    )


@router.get("/chats/{chat_id}/mensajes", response_model=MensajesOut)
def ver_mensajes(
    chat_id: int = Path(..., ge=1),
    antes_de: Optional[int] = Query(None, ge=1, description="Id del mensaje: trae los anteriores a él"),
    limit: int = Query(50, ge=1, le=200),
    after_id: Optional[int] = Query(None, ge=0, description="Los guardados después de este mensaje (al reconectar)"),
    message_ids: Optional[str] = Query(None, pattern=IDS, description="Solo estos mensajes (ids separados por comas)"),
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> MensajesOut:
    """A page of the chat's stored messages, oldest first (the newest page without `antes_de`). The live chat asks for
    `message_ids` (what an event named) and/or `after_id` (what was stored since): only those, never the whole chat."""
    if antes_de is not None and (after_id is not None or message_ids is not None):
        raise HTTPException(status_code=422, detail="antes_de no se combina con after_id ni message_ids")
    try:
        items, hay_mas = servicio.mensajes(
            db,
            chat_id,
            _lector(db, usuario),
            antes_de=antes_de,
            limit=limit,
            after_id=after_id,
            message_ids=_ids(message_ids),
        )
    except ContactoError as error:
        raise _rechazo(error) from error
    por = envios.enviados_por(db, chat_id, [m.id for m in items])
    return MensajesOut(
        items=[MensajeOut.model_validate({**asdict(m), "enviado_por": por.get(m.id)}) for m in items], hay_mas=hay_mas
    )


@router.post(
    "/chats/{chat_id}/mensajes",
    response_model=MensajeOut,
    status_code=201,
    responses={200: {"model": MensajeOut, "description": "Replay of a sent `client_id`: nothing sent now"}},
)
def enviar_mensaje(
    datos: EnvioIn,
    response: Response,
    chat_id: int = Path(..., ge=1),
    usuario: Usuario = Depends(require_permiso(RESPONDER)),
    db: Session = Depends(get_db),
):
    """Send a text from the line that received the chat, to the chat (W1); 201 with the stored message. The same
    `client_id` (same user, chat, text and `cita_id`) again: 200 with the same message, nothing sent; reused otherwise: 409.
    404: not an inbox chat this user reads. 403: another seller's line. 409: inactive line or the `test` session, or
    a send that may already have gone out (`codigo` envio_incierto, never resent by itself), or another seller's
    customer on the shared line (`codigo` cliente_de_otro_vendedor: resend with `confirmar_cliente_ajeno`). 502: WAHA
    failed (no message is stored; `codigo` envio_incierto when it may have gone out anyway). 504: WAHA did not answer
    (`codigo` envio_incierto). 503: WAHA not configured. 202 without a body when WhatsApp took
    the text but the copy is not stored yet (the reconcile brings it within 5 minutes)."""
    try:
        r = envios.enviar_texto(
            db,
            usuario,
            _lector(db, usuario),
            chat_id,
            datos.texto,
            datos.client_id,
            cita_id=datos.cita_id,
            confirmar_cliente_ajeno=datos.confirmar_cliente_ajeno,
        )
    except ContactoError as error:
        raise _rechazo_envio(error) from error
    if r.mensaje_id is None:
        return JSONResponse(status_code=202, content={"detail": "Mensaje enviado; aparece en el chat en unos minutos"})
    if r.repetido:
        response.status_code = 200
    return _mensaje_enviado(db, chat_id, r.mensaje_id)


_NOMBRE_INVALIDO = re.compile(r"[\x00-\x1f\x7f/\\]")
_MIMETYPE = re.compile(r"^[\w.+-]{1,40}/[\w.+-]{1,59}$")  # fits the 100-character columns that store it


def _adjunto_max_mb() -> int:
    """The largest file the inbox attaches: the attach cap (under the proxy's body limit) and never more than what
    the media cache keeps."""
    return min(settings.WHATSAPP_ADJUNTO_MAX_MB, settings.WHATSAPP_MEDIA_MAX_MB)


def _adjunto(archivo: UploadFile) -> envios.Adjunto:
    """The uploaded file, read up to the size limit (413 above it, 422 when empty), with a clean file name and a
    mimetype (the browser's, else guessed from the name)."""
    maximo = _adjunto_max_mb()
    tope = maximo * whatsapp_media.MB
    datos = archivo.file.read(tope + 1)
    if len(datos) > tope:
        raise HTTPException(status_code=413, detail=f"El archivo supera {maximo} MB")
    if not datos:
        raise HTTPException(status_code=422, detail="El archivo está vacío")
    nombre = _NOMBRE_INVALIDO.sub("_", PurePath(archivo.filename or "").name).strip()[:200] or "archivo"
    tipo = whatsapp_media.tipo_base(archivo.content_type)
    if not _MIMETYPE.match(tipo) or tipo == "application/octet-stream":  # the browser's word, not trusted as is
        adivinado = mimetypes.guess_type(nombre)[0]
        tipo = adivinado if adivinado and _MIMETYPE.match(adivinado) else "application/octet-stream"
    return envios.Adjunto(datos=datos, mimetype=tipo, nombre=nombre)


@router.post(
    "/chats/{chat_id}/adjuntos",
    response_model=MensajeOut,
    status_code=201,
    responses={200: {"model": MensajeOut, "description": "Replay of a sent `client_id`: nothing sent now"}},
)
def enviar_adjunto(
    response: Response,
    chat_id: int = Path(..., ge=1),
    archivo: UploadFile = File(..., description="La foto o el documento"),
    client_id: str = Form(..., min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$"),
    texto: str = Form("", max_length=4096, description="Texto que acompaña al archivo (opcional)"),
    cita_id: Optional[int] = Form(None, ge=1),
    confirmar_cliente_ajeno: bool = Form(False),
    usuario: Usuario = Depends(require_permiso(RESPONDER)),
    db: Session = Depends(get_db),
):
    """Send a file (owner 22/12: "no se pueden adjuntar ni archivos ni documentos") from the chat's own line: a
    photo (JPEG, PNG, WebP) as a photo, anything else as a document, with an optional caption and quote. W1's rules,
    replay and answers (the same `client_id` with the same file: 200; another file: 409), plus 413 above
    `WHATSAPP_ADJUNTO_MAX_MB` (capped by `WHATSAPP_MEDIA_MAX_MB`) and 422 for an empty file, both before WAHA is called. The sent file is cached, so the
    thread shows it at once."""
    adjunto = _adjunto(archivo)
    try:
        r = envios.enviar_texto(
            db,
            usuario,
            _lector(db, usuario),
            chat_id,
            texto.strip(),
            client_id,
            cita_id=cita_id,
            confirmar_cliente_ajeno=confirmar_cliente_ajeno,
            adjunto=adjunto,
        )
    except ContactoError as error:
        raise _rechazo_envio(error) from error
    if r.mensaje_id is None:
        return JSONResponse(status_code=202, content={"detail": "Archivo enviado; aparece en el chat en unos minutos"})
    if r.repetido:
        response.status_code = 200
    return _mensaje_enviado(db, chat_id, r.mensaje_id)


@router.get("/chats/{chat_id}/contactos", response_model=ContactosOut)
def ver_contactos(
    response: Response,
    chat_id: int = Path(..., ge=1),
    usuario: Usuario = Depends(require_permiso(RESPONDER)),
    db: Session = Depends(get_db),
) -> ContactosOut:
    """The contacts of the phone of this chat's line, by name, to choose which to share: read from WhatsApp now
    and not stored. Only for who may answer the chat (404/403/409 as a send). The line's familiar numbers only for its
    owner. 409: the line is down or another phone is connected; 502/504: WhatsApp did not answer."""
    try:
        linea, agenda = contactos.listar(db, usuario, _lector(db, usuario), chat_id)
    except ContactoError as error:
        raise _rechazo_envio(error) from error
    response.headers["Cache-Control"] = "no-store"
    return ContactosOut(linea=linea, items=[ContactoOut(nombre=n, telefono=t) for t, n in agenda.items()])


@router.post(
    "/chats/{chat_id}/contactos",
    response_model=MensajeOut,
    status_code=201,
    responses={200: {"model": MensajeOut, "description": "Replay of a sent `client_id`: nothing sent now"}},
)
def enviar_contactos(
    datos: ContactosIn,
    response: Response,
    chat_id: int = Path(..., ge=1),
    usuario: Usuario = Depends(require_permiso(RESPONDER)),
    db: Session = Depends(get_db),
):
    """Share one or several contacts of the line's phone as contact cards, in one message (owner 28/12). W1's rules,
    replay and answers, plus 422 when one of them is not among the contacts `GET` gives this user. The names are that
    phone's, never the caller's."""
    try:
        r = contactos.enviar(
            db,
            usuario,
            _lector(db, usuario),
            chat_id,
            datos.telefonos,
            datos.client_id,
            cita_id=datos.cita_id,
            confirmar_cliente_ajeno=datos.confirmar_cliente_ajeno,
        )
    except ContactoError as error:
        raise _rechazo_envio(error) from error
    if r.mensaje_id is None:
        return JSONResponse(status_code=202, content={"detail": "Contacto enviado; aparece en el chat en unos minutos"})
    if r.repetido:
        response.status_code = 200
    return _mensaje_enviado(db, chat_id, r.mensaje_id)


@router.put("/mensajes/{mensaje_id}", response_model=MensajeOut)
def editar_mensaje(
    datos: EdicionIn,
    mensaje_id: int = Path(..., ge=1),
    usuario: Usuario = Depends(require_permiso(RESPONDER)),
    db: Session = Depends(get_db),
) -> MensajeOut:
    """Edit a text we sent, up to 15 minutes after sending it, on the line it went out from; answers the message as
    the chat shows it. The text it had stays in its history and in the audit. The same checks as a send. 404: not a
    message this user reads. 422: not a text of ours. 403: another seller's line. 409: too late, the line is not
    ready, or another seller's customer (`codigo` cliente_de_otro_vendedor: again with `confirmar_cliente_ajeno`).
    502: WhatsApp refused and the message stays as it was; 502/504 with `codigo` envio_incierto: it may have been
    edited."""
    try:
        chat_id = edicion.editar_texto(
            db,
            usuario,
            _lector(db, usuario),
            mensaje_id,
            datos.texto,
            confirmar_cliente_ajeno=datos.confirmar_cliente_ajeno,
        )
    except ContactoError as error:
        raise _rechazo_envio(error) from error
    return _mensaje_enviado(db, chat_id, mensaje_id)


@router.post("/mensajes/{mensaje_id}/reenviar", response_model=ReenvioOut)
def reenviar_mensaje(
    datos: ReenvioIn,
    mensaje_id: int = Path(..., ge=1),
    usuario: Usuario = Depends(require_permiso(RESPONDER)),
    db: Session = Depends(get_db),
) -> ReenvioOut:
    """Forward a message the user reads (text, or media with its caption) to one or more chats (owner 22/12: "no se
    puede reenviar msj"), each from its own line, as W1 sends. Media is re-sent from our cache (downloaded once
    when missing): WAHA GOWS has no forward. 404: not a message this user reads; 422: deleted or empty; 410/413/503:
    its file, before anything is sent. Otherwise 200 with one result per chat: a chat failing never stops the rest."""
    lector = _lector(db, usuario)
    try:
        resultados = envios.reenviar(
            db,
            usuario,
            lector,
            mensaje_id,
            datos.chat_ids,
            datos.client_id,
            confirmar_cliente_ajeno=frozenset(datos.confirmar_cliente_ajeno),
        )
    except ContactoError as error:
        raise _rechazo_envio(error) from error
    salida = []
    for x in resultados:
        if x.error is not None:
            cuerpo = _rechazo_envio(x.error).detail
            como = "incierto" if cuerpo.get("codigo") == "envio_incierto" else "error"
            salida.append(ReenvioResultadoOut(chat_id=x.chat_id, estado=como, status=x.error.status, **cuerpo))
        elif x.resultado.mensaje_id is None:
            salida.append(ReenvioResultadoOut(chat_id=x.chat_id, estado="aceptado"))
        else:
            mensaje = _mensaje_enviado(db, x.chat_id, x.resultado.mensaje_id)
            salida.append(ReenvioResultadoOut(chat_id=x.chat_id, estado="enviado", mensaje=mensaje))
    return ReenvioOut(resultados=salida)


def _rechazo_envio(error: ContactoError) -> HTTPException:
    """A send's or hand-off's refusal, at the root of the body (W2/W5's contract; a dict without `code` passes the
    global handler as is): `{detail}`, plus `codigo` (and `vendedor`) for the cases the composer handles itself."""
    if isinstance(error, envios.ClienteAjeno):
        cuerpo = {"codigo": "cliente_de_otro_vendedor", "vendedor": error.vendedor, "detail": str(error)}
    elif isinstance(error, derivaciones.SinWhatsappLegajo):
        cuerpo = {"codigo": "sin_whatsapp_legajo", "detail": str(error)}
    elif isinstance(error, derivaciones.EsFamiliar):
        cuerpo = {"codigo": "es_familiar", "detail": str(error)}
    elif isinstance(error, envios.EnvioIncierto):
        cuerpo = {"codigo": "envio_incierto", "detail": str(error)}
    else:
        cuerpo = {"detail": str(error)}
    return HTTPException(status_code=error.status, detail=cuerpo)


def _mensaje_enviado(db: Session, chat_id: int, mensaje_id: int) -> MensajeOut:
    por = envios.enviados_por(db, chat_id, [mensaje_id])
    enviado = {**asdict(envios.mensaje(db, mensaje_id)), "enviado_por": por.get(mensaje_id)}
    return MensajeOut.model_validate({**enviado, "via_linea": servicio.lines_left_by(db, chat_id).get(mensaje_id)})


def _derivacion_out(d: Optional[derivaciones.Derivacion]) -> Optional[DerivacionOut]:
    return (
        DerivacionOut(vendedor=d.vendedor, usuario_id=d.usuario_id, fecha=d.fecha, incierta=d.incierta) if d else None
    )


@router.get("/chats/{chat_id}/derivar/vista-previa", response_model=VistaPreviaOut)
def vista_previa_derivar(
    chat_id: int = Path(..., ge=1),
    usuario: Usuario = Depends(require_permiso(RESPONDER)),
    db: Session = Depends(get_db),
) -> VistaPreviaOut:
    """The exact text "Pasar a mi WhatsApp" would send now (W4), for the seller to read before confirming. The same
    refusals as the hand-off (404/403/409, 422 `sin_whatsapp_legajo`); WAHA is not asked."""
    try:
        return VistaPreviaOut(texto=derivaciones.vista_previa(db, usuario, _lector(db, usuario), chat_id))
    except ContactoError as error:
        raise _rechazo_envio(error) from error


@router.post(
    "/chats/{chat_id}/derivar",
    response_model=DerivarOut,
    status_code=201,
    responses={200: {"model": DerivarOut, "description": "Replay of a sent `client_id`: nothing sent now"}},
)
def derivar_chat(
    datos: DerivarIn,
    response: Response,
    chat_id: int = Path(..., ge=1),
    usuario: Usuario = Depends(require_permiso(RESPONDER)),
    db: Session = Depends(get_db),
) -> DerivarOut:
    """ "Pasar a mi WhatsApp" (W4, owner L1): tell the customer, from the line that received the chat, that the seller
    continues from his own WhatsApp (his legajo's number), and record the hand-off. W1's send underneath: the same
    rules, `client_id` replay (200, same body), errors and codes; 422 `sin_whatsapp_legajo` without a number."""
    try:
        r = derivaciones.derivar(
            db,
            usuario,
            _lector(db, usuario),
            chat_id,
            datos.client_id,
            confirmar_cliente_ajeno=datos.confirmar_cliente_ajeno,
        )
    except ContactoError as error:
        raise _rechazo_envio(error) from error
    if r.envio.repetido:
        response.status_code = 200
    else:
        live.publish_assigned(db, [chat_id])
    mensaje = _mensaje_enviado(db, chat_id, r.envio.mensaje_id) if r.envio.mensaje_id else None
    return DerivarOut(derivacion=_derivacion_out(r.derivacion), mensaje=mensaje)


@router.get("/accesos", response_model=List[AccesoOut])
def listar_accesos(
    cust_id: Optional[int] = Query(None, ge=1),
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> List[AccesoOut]:
    """The loans, live and still to start: all with `whatsapp.prestar` or `whatsapp.config`; else those on the user's
    own line and the ones he covers."""
    items = accesos.listar(db, usuario, cust_id=cust_id)
    return [AccesoOut.model_validate(asdict(a)) for a in items]


@router.get("/accesos/opciones", response_model=OpcionesPrestamoOut)
def opciones_prestamo(
    usuario: Usuario = Depends(require_permiso(PERMISO)), db: Session = Depends(get_db)
) -> OpcionesPrestamoOut:
    """The lines the user may lend, and who to: each person with the lines they already write on. Empty for who
    lends nothing."""
    lineas, personas = accesos.lending_options(db, usuario)
    return OpcionesPrestamoOut(lineas=[asdict(x) for x in lineas], personas=[asdict(x) for x in personas])


def _avisar_prestamo(db: Session, quien: int, phone_id: int) -> None:
    """Who covers and the line's seller: what waits for an answer moved from one to the other."""
    for usuario_id in {quien, *accesos.sellers_of(db, phone_id)}:
        live.publish_access_changed(usuario_id)


@router.post("/accesos", response_model=AccesoOut, status_code=201)
def otorgar_acceso(
    datos: AccesoIn,
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> AccesoOut:
    """Lend a user one customer's chats on a seller's line, or the whole line, to read and answer (owner 30/12). Only
    the line's seller, `whatsapp.prestar` (never to oneself) or `whatsapp.config`; audited. 409: they already have it."""
    try:
        acceso = accesos.otorgar(db, usuario, **datos.model_dump(exclude={"alcance"}))
    except ContactoError as error:
        raise _rechazo(error) from error
    (creado,) = accesos.listar(db, usuario, acceso_id=acceso.id)
    _avisar_prestamo(db, creado.usuario_id, creado.phone_id)
    return AccesoOut.model_validate(asdict(creado))


@router.get("/estado", response_model=EstadoOut)
def estado_lineas(_: Usuario = Depends(require_permiso(CONFIG)), db: Session = Depends(get_db)) -> EstadoOut:
    """Each line's health for the "Estado de WhatsApp" panel (`whatsapp.config`): active, its vendedor, WAHA's
    session status, the last webhook event, how it is polled now (`webhook` every 30 min, `cada_5_min`, `apagada`),
    the last poll and the last message stored. Read-only: WAHA is only asked each session's status."""
    return EstadoOut(lineas=[asdict(linea) for linea in estado.lineas(db)])


@router.delete("/accesos/{acceso_id}", status_code=204)
def quitar_acceso(
    acceso_id: int = Path(..., ge=1),
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> Response:
    """End a loan now. Only the line's seller, `whatsapp.prestar` or `whatsapp.config`; audited."""
    try:
        whose, phone_id = accesos.revocar(db, usuario, acceso_id)
    except ContactoError as error:
        raise _rechazo(error) from error
    _avisar_prestamo(db, whose, phone_id)
    return Response(status_code=204)


class CierreIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tipo: Optional[Literal["contactado_mail", "no_correspondia"]] = Field(
        ..., description="contactado_mail, no_correspondia (listo, no requiere respuesta) o null (deshacer)"
    )
    ultimo_visto: Optional[int] = Field(
        None, ge=1, description="Último mensaje que mostraba la pantalla: con uno más nuevo del cliente no se marca"
    )


class CierreOut(BaseModel):
    chat_id: int
    cierre: Optional[str] = None
    marcado_por: Optional[int] = None
    marcado_at: Optional[datetime] = None


@router.put("/chats/{chat_id}/cierre", response_model=CierreOut)
def cerrar_chat(
    datos: CierreIn,
    chat_id: int = Path(..., ge=1),
    usuario: Usuario = Depends(require_permiso(RESPONDER)),
    db: Session = Depends(get_db),
) -> CierreOut:
    """Close a chat without a WhatsApp reply ("Contactado por mail" / "Listo (no requiere respuesta)"),
    or reopen it (null, "Deshacer"). The same mark as CRM Mi día, shared, audited. Only a chat the user may read (a
    familiar chat is never his to read: 404), whoever wrote last and whatever class Mi día has for it; a customer
    message the screen had not shown is a 409. A write: `whatsapp.responder` and a line the user may send on (403/409),
    or a chat he covers: by another line too, since the mark sends nothing."""
    if not servicio.chat_legible(db, chat_id, _lector(db, usuario)):
        raise HTTPException(status_code=404, detail="Chat no encontrado")
    # A write: the send's own check, so a read-only loan never closes a chat.
    chat = db.get(WhatsappChat, chat_id)
    way = envios.route(db, usuario, chat, db.get(WhatsappPhone, chat.phone_id))
    if way.refusal is not None and way.loan is None:
        raise HTTPException(status_code=way.refusal.status, detail=str(way.refusal))
    try:
        clase = clasificaciones.marcar_cierre(db, chat, usuario.id, datos.tipo, ultimo_visto=datos.ultimo_visto)
    except ActividadError as error:
        raise HTTPException(status_code=error.status, detail=str(error)) from error
    if clase is None:
        return CierreOut(chat_id=chat_id)
    return CierreOut(
        chat_id=chat_id, cierre=clase.tipo, marcado_por=clase.clasificado_por, marcado_at=clase.clasificado_at
    )


# The browser tab that asks: its own live notice comes back with it, and it skips it.
_ORIGIN = Query(None, pattern=r"^[A-Za-z0-9_-]{1,40}$", description="La pestaña que avisa: ignora su propio aviso")


@router.get("/unread-chats", response_model=UnreadChatsOut)
def list_unread_chats(
    limit: int = Query(8, ge=1, le=20),
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> UnreadChatsOut:
    """For the top bar: how many chats this user has unread (or marked as unread), theirs and the rest of the shared
    lines apart, and the newest ones. Never a familiar chat."""
    available, mine, shared, chats = servicio.unread_chats(db, _lector(db, usuario), limit=limit)
    return UnreadChatsOut(available=available, mine=mine, shared=shared, chats=[chat_out(c) for c in chats])


class ReadIn(BaseModel):
    """The newest message the user has on screen."""

    model_config = ConfigDict(extra="forbid")

    message_id: int = Field(ge=1, le=2**63 - 1)


def _own_chat(db: Session, chat_id: int, usuario: Usuario) -> None:
    if not servicio.chat_legible(db, chat_id, _lector(db, usuario)):
        raise HTTPException(status_code=404, detail="Chat no encontrado")


@router.put("/chats/{chat_id}/read", status_code=204)
def mark_chat_read(
    datos: ReadIn,
    chat_id: int = Path(..., ge=1),
    origin: Optional[str] = _ORIGIN,
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> Response:
    """The user is seeing the chat up to `message_id`: nothing before it is unread for them. It changes only their own
    view; WhatsApp is not told, so the customer gets no read receipt."""
    _own_chat(db, chat_id, usuario)
    if unread.mark_read(db, usuario.id, chat_id, datos.message_id):
        live.publish_seen(usuario.id, chat_id, origin)
    return Response(status_code=204)


@router.put("/chats/{chat_id}/unread", status_code=204)
def mark_chat_unread(
    chat_id: int = Path(..., ge=1),
    origin: Optional[str] = _ORIGIN,
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> Response:
    """Mark the chat as unread ("Marcar como no leído"): a mark on the chat, only for this user, until they see it again."""
    _own_chat(db, chat_id, usuario)
    if unread.mark_unread(db, usuario.id, chat_id):
        live.publish_seen(usuario.id, chat_id, origin)
    return Response(status_code=204)
