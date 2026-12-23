"""Mail E5 (handoffs/mail-imap-plan.md §2): send from an assigned mailbox, and the drafts kept in Pricing.

The mail goes out by SMTP with the mailbox's own login, then a copy is appended to the server's Sent folder (IMAP
APPEND, marked as seen), so Ferozo's webmail shows it too. A copy that fails to append does not undo the send: the
result says so. A reply carries In-Reply-To and References.

Hidden recipients (CCO) travel only in the SMTP envelope: no header of the mail that goes out names them. Only the copy
for the Sent folder carries a Bcc header, so the sender (and the webmail) sees them there.

The sent mail is in Enviados right away (owner 15/12: before, it showed only once `mail.sync` read it back, up to two
minutes later): the send stores it under the UID the server answered (APPENDUID), else under `UIDVALIDITY_LOCAL` until
the sync takes it over by its Message-ID. Both store through `sync.guardar`, so the mail is never stored twice.

No mass mail: at most `MAX_DESTINATARIOS` per field. The DB session is released while the servers are called. Every
attempt is recorded in `mail_envios`; a sent one is audited. No error kept or answered carries the password.
"""

from __future__ import annotations

import imaplib
import logging
import re
import smtplib
import ssl
from datetime import UTC, datetime
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid
from typing import Optional, Sequence

from sqlalchemy.orm import Session

from app.core.secretos import cifrador_mail
from app.core.sse import sse_publish_any_process
from app.models.auditoria import ENTIDAD_MAIL_BUZON, Auditoria, TipoAccion
from app.models.mail_buzon import MailBuzon
from app.models.mail_envio import MailBorrador, MailEnvio
from app.models.mail_mensaje import MailMensaje
from app.services.mail import bandeja, compose_body, firmas, sync, vinculos
from app.services.mail.attachments import Adjunto
from app.services.mail.sync import CARPETA_SIN_SERVIDOR, UIDVALIDITY_LOCAL

logger = logging.getLogger(__name__)

MAX_DESTINATARIOS = 10
TIMEOUT_SEGUNDOS = 30
LARGO_ERROR = 300
_APPENDUID = re.compile(rb"APPENDUID (\d+) (\d+)")


class EnvioError(RuntimeError):
    """The SMTP server refused or failed: the message (password scrubbed) is what the user sees."""


def enviar_smtp(
    host: str, puerto: int, usuario: str, password: str, desde: str, destinatarios: list[str], crudo: bytes
) -> None:
    contexto = ssl.create_default_context()
    if puerto == 465:
        conexion = smtplib.SMTP_SSL(host, puerto, context=contexto, timeout=TIMEOUT_SEGUNDOS)
    else:
        conexion = smtplib.SMTP(host, puerto, timeout=TIMEOUT_SEGUNDOS)
    try:
        if puerto != 465:
            conexion.starttls(context=contexto)
        conexion.login(usuario, password)
        conexion.sendmail(desde, destinatarios, crudo)
    finally:
        try:
            conexion.quit()
        except Exception:  # noqa: BLE001
            pass


def appenduid(datos) -> Optional[tuple[int, int]]:
    """(UIDVALIDITY, UID) out of an APPEND answer when the server has UIDPLUS (`[APPENDUID 38505 3955] ...`)."""
    for linea in datos or ():
        if isinstance(linea, (bytes, bytearray)) and (m := _APPENDUID.search(linea)):
            return int(m.group(1)), int(m.group(2))
    return None


def copiar_a_enviados(
    host: str, puerto: int, usuario: str, password: str, carpeta: str, crudo: bytes
) -> Optional[tuple[int, int]]:
    """APPEND to the Sent folder. Returns the server's (UIDVALIDITY, UID) of the copy, or None when it does not say."""
    conexion = imaplib.IMAP4_SSL(host, puerto, ssl_context=ssl.create_default_context(), timeout=TIMEOUT_SEGUNDOS)
    try:
        conexion.login(usuario, password)
        carpeta_imap = f'"{carpeta}"' if " " in carpeta else carpeta
        estado, datos = conexion.append(carpeta_imap, "(\\Seen)", imaplib.Time2Internaldate(datetime.now(UTC)), crudo)
        if estado != "OK":
            raise RuntimeError(f"APPEND {estado}")
        return appenduid(datos)
    finally:
        try:
            conexion.logout()
        except Exception:  # noqa: BLE001
            pass


def _sin_password(error: Exception, password: str) -> str:
    texto = str(error) or type(error).__name__
    if password:
        texto = texto.replace(password, "***")
    return texto[:LARGO_ERROR]


def armar(
    buzon: MailBuzon,
    para: list[str],
    cc: list[str],
    asunto: str,
    cuerpo: str,
    original: Optional[MailMensaje],
    firma: Optional[dict] = None,
    adjuntos: Sequence[Adjunto] = (),
    cuerpo_html: Optional[str] = None,
) -> EmailMessage:
    """The mail as it goes out. Without a signature or formatting, plain text as always; with either, text + HTML
    alternatives: the typed text (and the signature, `firmas.cuerpo_texto`), then the formatted body sanitized by
    `compose_body.render_email_html` or the escaped text (`firmas.cuerpo_html`), with the signature below. Attached files
    (already vetted by `attachments.leer`) make it multipart/mixed; their names travel only inside
    Content-Disposition."""
    formatted_body = compose_body.render_email_html(cuerpo_html) if cuerpo_html else None
    m = EmailMessage()
    usuario, _, dominio = buzon.direccion.partition("@")
    m["From"] = Address(display_name=buzon.nombre, username=usuario, domain=dominio)
    m["To"] = ", ".join(para)
    if cc:
        m["Cc"] = ", ".join(cc)
    m["Subject"] = asunto
    m["Date"] = format_datetime(datetime.now(UTC))
    m["Message-ID"] = make_msgid(domain=dominio)
    if original is not None and original.message_id:
        m["In-Reply-To"] = original.message_id
        # The thread is the first References id, else In-Reply-To (`sync._hilo`): keep it first.
        m["References"] = " ".join(filter(None, [original.referencias or original.in_reply_to, original.message_id]))
    if not firma:
        m.set_content(cuerpo or "")
        if formatted_body:
            m.add_alternative(formatted_body, subtype="html")
    else:
        m.set_content(firmas.cuerpo_texto(cuerpo, firma["contenido"]))
        firma_html = firmas.componer(firma.get("logo_url"), firma["contenido"])
        html = f"{formatted_body}<br>{firma_html}" if formatted_body else firmas.cuerpo_html(cuerpo, firma_html)
        m.add_alternative(html, subtype="html")
    for adjunto in adjuntos:
        tipo, _, subtipo = adjunto.tipo.partition("/")
        m.add_attachment(adjunto.datos, maintype=tipo, subtype=subtipo, filename=adjunto.nombre)
    return m


def guardar_en_enviados(
    db: Session, buzon_id: int, carpeta: str, crudo: bytes, uid: Optional[tuple[int, int]], *, envio_id: int
) -> None:
    """The sent mail's own copy in Enviados, in the caller's transaction (it holds the folder's lock until it ends).
    Without the server's UID it goes under `UIDVALIDITY_LOCAL` and a negative UID unique per send; when `mail.sync`
    reads it from the Sent folder it finds it by Message-ID and gives it the server's numbers."""
    uidvalidity, numero = uid or (UIDVALIDITY_LOCAL, -envio_id)
    sync.guardar(db, [sync.mensaje(buzon_id, carpeta, uidvalidity, numero, crudo, entrante=False)])


def enviar(
    db: Session,
    usuario_id: int,
    buzon: MailBuzon,
    *,
    para: list[str],
    cc: list[str],
    asunto: str,
    cuerpo: str,
    original: Optional[MailMensaje] = None,
    origen: str = "ui",
    firma: Optional[dict] = None,
    adjuntos: Sequence[Adjunto] = (),
    cuerpo_html: Optional[str] = None,
    bcc: Sequence[str] = (),
) -> MailEnvio:
    """Send now. Raises EnvioError (recorded) when the SMTP server fails. SMTP and Sent get the same bytes, except the
    Bcc header, which only the Sent copy carries."""
    password = cifrador_mail().descifrar(buzon.password_cifrada)
    mensaje = armar(buzon, para, cc, asunto, cuerpo, original, firma, adjuntos, cuerpo_html)
    crudo = mensaje.as_bytes()  # what goes out: it never carries `bcc`
    bcc, crudo_enviados = list(bcc), crudo
    if bcc:
        mensaje["Bcc"] = ", ".join(bcc)
        crudo_enviados = mensaje.as_bytes()
    smtp = (buzon.smtp_host, buzon.smtp_puerto, buzon.usuario)
    imap = (buzon.imap_host, buzon.imap_puerto, buzon.usuario)
    enviados, buzon_id, desde = buzon.carpeta_enviados, buzon.id, buzon.direccion
    original_id = original.id if original is not None else None
    db.commit()  # give the connection back to the pool while the servers answer

    registro = MailEnvio(
        usuario_id=usuario_id,
        buzon_id=buzon_id,
        en_respuesta_a=original_id,
        message_id=mensaje["Message-ID"],
        para=para,
        cc=cc,
        bcc=bcc or None,
        asunto=asunto,
        origen=origen,
    )
    try:
        enviar_smtp(*smtp, password, desde, para + cc + bcc, crudo)
    except Exception as e:  # noqa: BLE001 - any failure is recorded and answered without the password
        registro.resultado, registro.error = "error", _sin_password(e, password)
        db.add(registro)
        db.commit()
        raise EnvioError(registro.error) from None
    copia, uid = False, None
    if enviados:
        try:
            uid = copiar_a_enviados(*imap, password, enviados, crudo_enviados)
            copia = True
        except Exception:  # noqa: BLE001 - the mail is out; only Ferozo's Sent folder misses it
            copia = False
    registro.resultado, registro.copia_en_enviados = "ok", ("si" if copia else "no")
    db.add(registro)
    db.flush()
    try:
        with db.begin_nested():
            guardar_en_enviados(
                db,
                buzon_id,
                enviados or CARPETA_SIN_SERVIDOR,
                crudo_enviados,
                uid if copia else None,
                envio_id=registro.id,
            )
            vinculos.vincular_pendientes(db, solo=[a.lower() for a in para + cc])
    except Exception as e:  # noqa: BLE001 - the mail is out: the sync still stores it from the Sent folder
        logger.warning("mail: el envío %s no quedó en Enviados al toque: %s", registro.id, type(e).__name__)
    db.add(
        Auditoria(
            usuario_id=usuario_id,
            tipo_accion=TipoAccion.MAIL_ENVIADO,
            entidad_tipo=ENTIDAD_MAIL_BUZON,
            entidad_id=buzon_id,
            valores_nuevos={
                "para": para,
                "cc": cc,
                "bcc_count": len(bcc),  # never who: the audit log is read without the mailbox
                "asunto": asunto,
                "origen": origen,
                "en_respuesta_a": original_id,
            },
        )
    )
    db.commit()
    try:
        usuarios = sorted(bandeja.usuarios_del_buzon(db, buzon_id))  # only who sees the mailbox
    except Exception as e:  # noqa: BLE001 - the mail is out; the inbox reloads on the next sync
        logger.warning("mail: no se pudo avisar a la bandeja del envío %s: %s", registro.id, type(e).__name__)
        usuarios = []
    for usuario in usuarios:
        sse_publish_any_process(sync.CANAL_SSE, {"hint": "reload"}, usuario_id=usuario)  # best-effort, never raises
    return registro


def borradores(db: Session, usuario_id: int) -> list[MailBorrador]:
    return (
        db.query(MailBorrador)
        .filter(MailBorrador.usuario_id == usuario_id)
        .order_by(MailBorrador.actualizado_at.desc(), MailBorrador.id.desc())
        .all()
    )
