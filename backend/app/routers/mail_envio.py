"""Mail E5 (handoffs/mail-imap-plan.md §2): send (`mail.escribir`) and drafts (`mail.ver`, each user's own), only from
the user's assigned mailboxes. A mailbox or mail that is not the user's answers 404."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Annotated, List, Literal, Optional, Sequence

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, Field, StringConstraints, ValidationError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException

from fastapi.security import HTTPAuthorizationCredentials

from app.api.deps import get_current_user, require_permiso, security
from app.core.security import decode_token
from app.core.database import get_db
from app.core.secretos import SecretoIlegible, SecretosNoConfigurados
from app.models.mail_buzon import MailBuzon
from app.models.mail_envio import MailBorrador
from app.models.mail_mensaje import MailMensaje
from app.models.usuario import Usuario
from app.services import crm_actividad as actividad
from app.services import crm_mail_conversaciones as crm_mail
from app.services.mail import attachments, bandeja
from app.services.mail import vinculos
from app.services.mail import envio as servicio
from app.services.mail import firmas

logger = logging.getLogger(__name__)

PERMISO_VER = "mail.ver"
PERMISO_ESCRIBIR = "mail.escribir"

router = APIRouter(prefix="/mail", tags=["mail"])


def _una_linea(valor: Optional[str]) -> Optional[str]:
    if valor is not None and ("\r" in valor or "\n" in valor):
        raise ValueError("El asunto no puede tener saltos de línea")
    return valor


Asunto = Annotated[str, StringConstraints(max_length=500), AfterValidator(_una_linea)]
Destinatarios = Annotated[List[EmailStr], Field(max_length=servicio.MAX_DESTINATARIOS)]
Cuerpo = Annotated[str, StringConstraints(max_length=200_000)]


class FirmaMail(BaseModel):
    """The signature a mail goes out with: the logo (https only) and the text cell, sanitized by the server
    (handoffs/mail-firmas-tarea.md). None or absent: no signature."""

    model_config = ConfigDict(extra="forbid")

    logo_url: Annotated[Optional[str], AfterValidator(firmas.logo_valido)] = None
    contenido: Annotated[str, StringConstraints(max_length=firmas.MAX_CONTENIDO)] = ""


def _firma_limpia(firma: Optional[FirmaMail]) -> Optional[dict]:
    if firma is None:
        return None
    return {"logo_url": firma.logo_url, "contenido": firmas.limpiar(firma.contenido)}


class Redaccion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    buzon_id: int
    para: Annotated[List[EmailStr], Field(min_length=1, max_length=servicio.MAX_DESTINATARIOS)]
    cc: Destinatarios = Field(default_factory=list)
    bcc: Destinatarios = Field(default_factory=list)
    asunto: Asunto = ""
    cuerpo: Cuerpo = ""
    en_respuesta_a: Optional[int] = None
    firma: Optional[FirmaMail] = None


class Envio(BaseModel):
    """A new mail, or `borrador_id` to send one of my drafts. `cuerpo_html` (S3) is the formatted body of either: the
    server sanitizes it and sends it as the HTML part, with `cuerpo` (or the draft's text) as the plain-text part.
    Drafts keep only the plain text."""

    model_config = ConfigDict(extra="forbid")

    borrador_id: Optional[int] = None
    buzon_id: Optional[int] = None
    para: Optional[Annotated[List[EmailStr], Field(min_length=1, max_length=servicio.MAX_DESTINATARIOS)]] = None
    cc: Destinatarios = Field(default_factory=list)
    bcc: Destinatarios = Field(default_factory=list)
    asunto: Asunto = ""
    cuerpo: Cuerpo = ""
    en_respuesta_a: Optional[int] = None
    firma: Optional[FirmaMail] = None
    cuerpo_html: Optional[Cuerpo] = None


class BorradorCambio(BaseModel):
    """Only the fields sent change; `firma: null` removes the draft's signature."""

    model_config = ConfigDict(extra="forbid")

    para: Optional[Destinatarios] = None
    cc: Optional[Destinatarios] = None
    bcc: Optional[Destinatarios] = None
    asunto: Optional[Asunto] = None
    cuerpo: Optional[Cuerpo] = None
    firma: Optional[FirmaMail] = None


class BorradorOut(BaseModel):
    id: int
    buzon_id: int
    en_respuesta_a: Optional[int]
    para: List[str]
    cc: List[str]
    bcc: List[str]
    asunto: Optional[str]
    cuerpo: Optional[str]
    firma: Optional[dict]
    origen: Literal["ui", "mcp"]
    actualizado_at: Optional[datetime]


class ChatSinResponder(BaseModel):
    chat_id: int
    fecha: date
    contacto: Optional[str]


class EnvioOut(BaseModel):
    message_id: Optional[str]
    copia_en_enviados: bool
    # The recipient customers' unanswered WhatsApp chats in my days: the app OFFERS to mark them "Contactado por
    # mail" (owner 14/12: never automatic).
    whatsapp_sin_responder: List[ChatSinResponder] = Field(default_factory=list)


def _borrador_out(b: MailBorrador) -> BorradorOut:
    return BorradorOut(
        id=b.id,
        buzon_id=b.buzon_id,
        en_respuesta_a=b.en_respuesta_a,
        para=b.para or [],
        cc=b.cc or [],
        bcc=b.bcc or [],
        asunto=b.asunto,
        cuerpo=b.cuerpo,
        firma=b.firma,
        origen=b.origen,
        actualizado_at=b.actualizado_at,
    )


def origen_llamada(credentials: HTTPAuthorizationCredentials = Depends(security)) -> str:
    """'mcp' when the call comes from the user's AI through the MCP loopback (its token says so), else 'ui'. Set by
    the server, never taken from the request body."""
    claims = decode_token(credentials.credentials) or {}
    return "mcp" if claims.get("via") == "mcp" else "ui"


def mi_buzon(db: Session, usuario: Usuario, buzon_id: int) -> MailBuzon:
    if buzon_id not in bandeja.buzon_ids(db, usuario):
        raise HTTPException(status_code=404, detail="Buzón no encontrado")
    return db.get(MailBuzon, buzon_id)


def original_de(db: Session, usuario: Usuario, buzon: MailBuzon, mensaje_id: Optional[int]) -> Optional[MailMensaje]:
    if mensaje_id is None:
        return None
    m = bandeja.mensaje_visible(db, usuario, mensaje_id)
    if m is None or m.buzon_id != buzon.id:
        raise HTTPException(status_code=404, detail="Mail no encontrado")
    return m


def _mi_borrador(db: Session, usuario: Usuario, borrador_id: int) -> MailBorrador:
    b = db.get(MailBorrador, borrador_id)
    if b is None or b.usuario_id != usuario.id:
        raise HTTPException(status_code=404, detail="Borrador no encontrado")
    return b


def enviar_ahora(
    db: Session,
    usuario: Usuario,
    buzon: MailBuzon,
    *,
    para: list[str],
    cc: list[str],
    asunto: str,
    cuerpo: str,
    original: Optional[MailMensaje],
    origen: str,
    firma: Optional[dict] = None,
    adjuntos: Sequence[attachments.Adjunto] = (),
    cuerpo_html: Optional[str] = None,
    bcc: Sequence[str] = (),
) -> EnvioOut:
    """Shared by the inbox and the MCP: HTTP errors without the password."""
    try:
        registro = servicio.enviar(
            db,
            usuario.id,
            buzon,
            para=para,
            cc=cc,
            asunto=asunto,
            cuerpo=cuerpo,
            original=original,
            origen=origen,
            firma=firma,
            adjuntos=adjuntos,
            cuerpo_html=cuerpo_html,
            bcc=bcc,
        )
    except servicio.EnvioError as e:
        raise HTTPException(status_code=502, detail=f"El servidor de mail no aceptó el envío: {e}") from None
    except (SecretosNoConfigurados, SecretoIlegible):
        raise HTTPException(status_code=503, detail="No se puede leer la contraseña del buzón") from None
    return EnvioOut(message_id=registro.message_id, copia_en_enviados=registro.copia_en_enviados == "si")


@router.post("/enviar", response_model=EnvioOut, dependencies=[Depends(require_permiso(PERMISO_ESCRIBIR))])
def enviar(
    pedido: Envio,
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(get_current_user),
    origen: str = Depends(origen_llamada),
) -> EnvioOut:
    return _enviar(db, usuario, origen, pedido)


# The JSON `datos` and multipart framing ride on top of the files (the body text is up to 200k characters).
_MAX_PEDIDO = attachments.MAX_BYTES + 2 * 1024 * 1024


@router.post("/enviar-con-adjuntos", response_model=EnvioOut, dependencies=[Depends(require_permiso(PERMISO_ESCRIBIR))])
async def enviar_con_adjuntos(
    request: Request,
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(get_current_user),
    origen: str = Depends(origen_llamada),
) -> EnvioOut:
    """S2: the same send as /enviar with files attached: multipart `datos` (the /enviar JSON) and repeated
    `archivos`. The body is read only after auth and permission pass, and the limits are checked before the mailbox
    password is read or anything is sent. Not open to the MCP loopback."""
    largo = request.headers.get("content-length", "")
    if largo.isdigit() and int(largo) > _MAX_PEDIDO:
        raise HTTPException(status_code=413, detail=attachments.ERROR_TAMANO)
    try:
        formulario = await request.form(
            max_files=attachments.MAX_ARCHIVOS, max_fields=1, max_part_size=_MAX_PEDIDO - attachments.MAX_BYTES
        )
    except StarletteHTTPException as e:  # Starlette's English multipart limit errors, said in Spanish
        if "Too many files" in str(e.detail):
            raise HTTPException(status_code=413, detail=attachments.ERROR_CANTIDAD) from None
        raise HTTPException(status_code=400, detail="No se pudo leer el mail con adjuntos") from None
    try:
        datos = formulario.get("datos")
        partes = formulario.getlist("archivos")
        archivos = [a for a in partes if isinstance(a, UploadFile)]
        if not isinstance(datos, str) or len(archivos) != len(partes):
            raise HTTPException(status_code=422, detail="Faltan los datos del mail o los archivos no son válidos")
        try:
            pedido = Envio.model_validate_json(datos)
        except ValidationError as e:
            raise RequestValidationError(
                e.errors(include_url=False, include_context=False, include_input=False)
            ) from None
        try:
            adjuntos = await attachments.leer(archivos)
        except attachments.AdjuntoInvalido as e:
            raise HTTPException(status_code=e.estado, detail=str(e)) from None
    finally:
        await formulario.close()  # the spooled uploads go away whatever happens
    return await run_in_threadpool(_enviar, db, usuario, origen, pedido, adjuntos)


def _enviar(
    db: Session, usuario: Usuario, origen: str, pedido: Envio, adjuntos: Sequence[attachments.Adjunto] = ()
) -> EnvioOut:
    """One send for both routes: my draft or a new mail, from my mailbox, then the draft goes and the WhatsApp offer."""
    borrador = None
    if pedido.borrador_id is not None:
        borrador = _mi_borrador(db, usuario, pedido.borrador_id)
        buzon_id, para, cc = borrador.buzon_id, list(borrador.para or []), list(borrador.cc or [])
        asunto, cuerpo, respuesta = borrador.asunto or "", borrador.cuerpo or "", borrador.en_respuesta_a
        firma, bcc = borrador.firma, list(borrador.bcc or [])
        if not para:
            raise HTTPException(status_code=422, detail="El borrador no tiene destinatario")
    else:
        if pedido.buzon_id is None or not pedido.para:
            raise HTTPException(status_code=422, detail="Faltan el buzón o el destinatario")
        buzon_id, para, cc = pedido.buzon_id, [str(p) for p in pedido.para], [str(c) for c in pedido.cc]
        asunto, cuerpo, respuesta = pedido.asunto, pedido.cuerpo, pedido.en_respuesta_a
        firma, bcc = _firma_limpia(pedido.firma), [str(c) for c in pedido.bcc]
    buzon = mi_buzon(db, usuario, buzon_id)
    original = original_de(db, usuario, buzon, respuesta)
    borrador_id = borrador.id if borrador is not None else None
    cliente_original = original.cliente_cust_id if original is not None else None
    resultado = enviar_ahora(
        db,
        usuario,
        buzon,
        para=para,
        cc=cc,
        asunto=asunto,
        cuerpo=cuerpo,
        original=original,
        origen=origen,
        firma=firma,
        adjuntos=adjuntos,
        cuerpo_html=pedido.cuerpo_html,
        bcc=bcc,
    )
    if borrador_id is not None:
        db.query(MailBorrador).filter(MailBorrador.id == borrador_id).delete()
        db.commit()
    try:
        resultado.whatsapp_sin_responder = chats_a_ofrecer(db, usuario, para + cc + bcc, cliente_original)
    except Exception as e:  # noqa: BLE001 - the mail is out: an offer that fails must not look like a failed send
        db.rollback()
        logger.warning("mail: no se pudieron buscar los WhatsApp sin responder: %s", type(e).__name__)
    return resultado


def chats_a_ofrecer(
    db: Session, usuario: Usuario, direcciones: list[str], cliente: Optional[int]
) -> List[ChatSinResponder]:
    """The unanswered WhatsApp chats of the mailed customers in the user's days still open to corrections."""
    custs = vinculos.clientes_de(db, direcciones) | ({cliente} if cliente else set())
    hasta = actividad.hoy()
    desde = hasta - timedelta(days=actividad.DIAS_CORRECCION)
    return [
        ChatSinResponder(chat_id=c.whatsapp_chat_id, fecha=c.fecha, contacto=c.nombre)
        for c in crm_mail.chats_sin_responder(db, usuario.id, custs, desde, hasta)
    ]


@router.get("/borradores", response_model=List[BorradorOut], dependencies=[Depends(require_permiso(PERMISO_VER))])
def listar_borradores(db: Session = Depends(get_db), usuario: Usuario = Depends(get_current_user)) -> List[BorradorOut]:
    return [_borrador_out(b) for b in servicio.borradores(db, usuario.id)]


@router.post(
    "/borradores", response_model=BorradorOut, status_code=201, dependencies=[Depends(require_permiso(PERMISO_VER))]
)
def crear_borrador(
    pedido: Redaccion,
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(get_current_user),
    origen: str = Depends(origen_llamada),
) -> BorradorOut:
    buzon = mi_buzon(db, usuario, pedido.buzon_id)
    original = original_de(db, usuario, buzon, pedido.en_respuesta_a)
    b = MailBorrador(
        usuario_id=usuario.id,
        buzon_id=buzon.id,
        en_respuesta_a=original.id if original else None,
        para=[str(p) for p in pedido.para],
        cc=[str(c) for c in pedido.cc],
        bcc=[str(c) for c in pedido.bcc],
        asunto=pedido.asunto,
        cuerpo=pedido.cuerpo,
        firma=_firma_limpia(pedido.firma),
        origen=origen,
    )
    db.add(b)
    db.commit()
    db.refresh(b)
    return _borrador_out(b)


@router.put(
    "/borradores/{borrador_id}", response_model=BorradorOut, dependencies=[Depends(require_permiso(PERMISO_VER))]
)
def editar_borrador(
    borrador_id: int,
    cambio: BorradorCambio,
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(get_current_user),
) -> BorradorOut:
    b = _mi_borrador(db, usuario, borrador_id)
    for campo, valor in cambio.model_dump(exclude_none=True, exclude={"firma"}).items():
        setattr(b, campo, [str(v) for v in valor] if campo in ("para", "cc", "bcc") else valor)
    if "firma" in cambio.model_fields_set:
        b.firma = _firma_limpia(cambio.firma)
    db.commit()
    db.refresh(b)
    return _borrador_out(b)


@router.delete("/borradores/{borrador_id}", status_code=204, dependencies=[Depends(require_permiso(PERMISO_VER))])
def borrar_borrador(borrador_id: int, db: Session = Depends(get_db), usuario: Usuario = Depends(get_current_user)):
    db.delete(_mi_borrador(db, usuario, borrador_id))
    db.commit()
