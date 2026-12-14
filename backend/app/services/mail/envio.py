"""Mail E5 (handoffs/mail-imap-plan.md §2): send from an assigned mailbox, and the drafts kept in Pricing.

The mail goes out by SMTP with the mailbox's own login, then a copy is appended to the server's Sent folder (IMAP
APPEND, marked as seen), so Ferozo's webmail shows it too and `mail.sync` reads it back like any sent mail. A copy
that fails to append does not undo the send: the result says so. A reply carries In-Reply-To and References.

No mass mail: at most `MAX_DESTINATARIOS` per field. The DB session is released while the servers are called. Every
attempt is recorded in `mail_envios`; a sent one is audited. No error kept or answered carries the password.
"""

from __future__ import annotations

import imaplib
import smtplib
import ssl
from datetime import UTC, datetime
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid
from typing import Optional

from sqlalchemy.orm import Session

from app.core.secretos import cifrador_mail
from app.models.auditoria import ENTIDAD_MAIL_BUZON, Auditoria, TipoAccion
from app.models.mail_buzon import MailBuzon
from app.models.mail_envio import MailBorrador, MailEnvio
from app.models.mail_mensaje import MailMensaje

MAX_DESTINATARIOS = 10
TIMEOUT_SEGUNDOS = 30
LARGO_ERROR = 300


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


def copiar_a_enviados(host: str, puerto: int, usuario: str, password: str, carpeta: str, crudo: bytes) -> None:
    conexion = imaplib.IMAP4_SSL(host, puerto, ssl_context=ssl.create_default_context(), timeout=TIMEOUT_SEGUNDOS)
    try:
        conexion.login(usuario, password)
        carpeta_imap = f'"{carpeta}"' if " " in carpeta else carpeta
        estado, _ = conexion.append(carpeta_imap, "(\\Seen)", imaplib.Time2Internaldate(datetime.now(UTC)), crudo)
        if estado != "OK":
            raise RuntimeError(f"APPEND {estado}")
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
) -> EmailMessage:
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
    m.set_content(cuerpo or "")
    return m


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
) -> MailEnvio:
    """Send now. Raises EnvioError (recorded) when the SMTP server fails."""
    password = cifrador_mail().descifrar(buzon.password_cifrada)
    mensaje = armar(buzon, para, cc, asunto, cuerpo, original)
    crudo = mensaje.as_bytes()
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
        asunto=asunto,
        origen=origen,
    )
    try:
        enviar_smtp(*smtp, password, desde, para + cc, crudo)
    except Exception as e:  # noqa: BLE001 - any failure is recorded and answered without the password
        registro.resultado, registro.error = "error", _sin_password(e, password)
        db.add(registro)
        db.commit()
        raise EnvioError(registro.error) from None
    copia = False
    if enviados:
        try:
            copiar_a_enviados(*imap, password, enviados, crudo)
            copia = True
        except Exception:  # noqa: BLE001 - the mail is out; only Ferozo's Sent folder misses it
            copia = False
    registro.resultado, registro.copia_en_enviados = "ok", ("si" if copia else "no")
    db.add(registro)
    db.add(
        Auditoria(
            usuario_id=usuario_id,
            tipo_accion=TipoAccion.MAIL_ENVIADO,
            entidad_tipo=ENTIDAD_MAIL_BUZON,
            entidad_id=buzon_id,
            valores_nuevos={"para": para, "cc": cc, "asunto": asunto, "origen": origen, "en_respuesta_a": original_id},
        )
    )
    db.commit()
    return registro


def borradores(db: Session, usuario_id: int) -> list[MailBorrador]:
    return (
        db.query(MailBorrador)
        .filter(MailBorrador.usuario_id == usuario_id)
        .order_by(MailBorrador.actualizado_at.desc(), MailBorrador.id.desc())
        .all()
    )
