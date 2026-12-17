"""Mail signatures (handoffs/mail-firmas-tarea.md).

A signature is a logo (a remote https image, S7) and a text cell with light formatting: bold, italics, links and
colors (S5). The text is sanitized here on an allowlist every time it is stored or sent, whatever the client sent
(R): no script, no event handler, no `javascript:` URL, no image, no style other than a plain color. The mail carries
it in an email-safe table: inline styles only, no class and no external CSS (S7).
"""

from __future__ import annotations

import html
import re
from typing import Optional

import nh3
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.mail_buzon import MailBuzon
from app.models.mail_firma import MailFirma
from app.models.usuario import Usuario

MAX_CONTENIDO = 20_000
MAX_LOGO = 500

_TAGS = {"p", "br", "strong", "b", "em", "i", "u", "s", "a", "span"}
_ATRIBUTOS = {"a": {"href"}, "span": {"style"}}
_ESQUEMAS = {"https", "http", "mailto", "tel"}
# The one style kept: a plain color (what the editor's color button writes). Anything else could load a URL.
_COLOR = re.compile(
    r"^\s*color\s*:\s*(#[0-9a-fA-F]{3}|#[0-9a-fA-F]{6}|rgb\(\s*\d{1,3}\s*,\s*\d{1,3}\s*,\s*\d{1,3}\s*\))\s*;?\s*$"
)
_LOGO = re.compile(r"^https://[A-Za-z0-9\-._~:/?#\[\]@!$&()*+,;=%]+$")

FUENTE = "Arial,Helvetica,sans-serif"
_COLOR_TEXTO = "#1a1a1a"
_COLOR_LINK = "#1a73e8"
_DIVISOR = "#d9d9d9"


def _filtro(tag: str, atributo: str, valor: str) -> Optional[str]:
    if atributo == "style":
        return valor if _COLOR.match(valor) else None
    return valor


def limpiar(contenido: str) -> str:
    """The signature text with only the allowed tags and attributes (the allowlist above)."""
    return nh3.clean(
        contenido or "",
        tags=_TAGS,
        attributes=_ATRIBUTOS,
        url_schemes=_ESQUEMAS,
        link_rel=None,
        strip_comments=True,
        attribute_filter=_filtro,
    )


def logo_valido(url: Optional[str]) -> Optional[str]:
    """The logo URL when it is a remote https image (S7), None when there is no logo; ValueError otherwise."""
    if not url:
        return None
    if len(url) > MAX_LOGO or not _LOGO.match(url):
        raise ValueError("El logo tiene que ser una dirección https")
    return url


def componer(logo_url: Optional[str], contenido: str) -> str:
    """The signature as the mail carries it: logo | divider | text, one table with inline styles (S7)."""
    texto = (
        limpiar(contenido)
        .replace("<p>", '<p style="margin:0;">')
        .replace("<a href=", f'<a style="color:{_COLOR_LINK};text-decoration:none;" href=')
    )
    celdas = []
    logo = logo_valido(logo_url)
    if logo:
        celdas.append(
            '<td valign="middle" style="padding-right:16px;">'
            f'<img src="{html.escape(logo)}" alt="Logo" width="90" '
            'style="display:block;width:90px;height:auto;border:0;outline:none;text-decoration:none;" /></td>'
            f'<td valign="middle" style="border-left:2px solid {_DIVISOR};padding:0;">&nbsp;</td>'
        )
        celdas.append(f'<td valign="middle" style="padding-left:16px;">{texto}</td>')
    else:
        celdas.append(f'<td valign="middle">{texto}</td>')
    return (
        '<table cellpadding="0" cellspacing="0" border="0" role="presentation" '
        f'style="border-collapse:collapse;font-family:{FUENTE};font-size:13px;line-height:1.5;color:{_COLOR_TEXTO};">'
        f"<tr>{''.join(celdas)}</tr></table>"
    )


def texto(contenido: str) -> str:
    """The signature text as plain text, one line per paragraph or line break (the mail's text part)."""
    con_saltos = re.sub(r"<br\s*/?>|</p>", "\n", contenido or "", flags=re.IGNORECASE)
    plano = html.unescape(nh3.clean(con_saltos, tags=set(), clean_content_tags={"script", "style"}))
    return "\n".join(linea.strip() for linea in plano.splitlines() if linea.strip())


def plantilla(*, nombre: str, cargo: str, email: str, telefono: str, web: Optional[str] = None) -> str:
    """The template text prefilled from the given data (S9): name, title, mail, optional phone (S8), website."""
    web = settings.MAIL_FIRMA_WEB if web is None else web
    e = html.escape
    lineas = [f"<p><strong>{e(nombre or '')}</strong></p>"]
    if cargo:
        lineas.append(f"<p>{e(cargo)}</p>")
    if email:
        lineas.append(f'<p><a href="mailto:{e(email)}">{e(email)}</a></p>')
    if telefono:
        lineas.append(f'<p><a href="tel:{re.sub(r"[^0-9+]", "", telefono)}">{e(telefono)}</a></p>')
    if web:
        lineas.append(f'<p><a href="{e(web)}">{e(re.sub(r"^https?://", "", web))}</a></p>')
    return "".join(lineas)


def cuerpo_html(cuerpo: str, firma_html: str) -> str:
    """The HTML part of a signed mail: the typed text, escaped as it was written, and the signature below it."""
    escrito = html.escape((cuerpo or "").replace("\r\n", "\n"), quote=False).replace("\n", "<br>")
    return f'<div style="font-family:{FUENTE};font-size:14px;color:{_COLOR_TEXTO};">{escrito}</div><br>{firma_html}'


def cuerpo_texto(cuerpo: str, contenido: str) -> str:
    """The text part of a signed mail: the typed text and the signature after the usual "-- " separator."""
    return f"{(cuerpo or '').rstrip()}\n\n-- \n{texto(contenido)}\n"


# --- stored signatures -------------------------------------------------------------------------------------------


def de_usuario(db: Session, usuario_id: int) -> Optional[MailFirma]:
    return db.query(MailFirma).filter(MailFirma.usuario_id == usuario_id).one_or_none()


def de_buzon(db: Session, buzon_id: int) -> Optional[MailFirma]:
    return db.query(MailFirma).filter(MailFirma.buzon_id == buzon_id).one_or_none()


def correos_de_usuarios(db: Session) -> set[str]:
    """Every user's mail, lower-cased: what tells a personal mailbox from a general one (`general_para`)."""
    return {e.lower() for (e,) in db.query(Usuario.email).filter(Usuario.email.isnot(None)).all()}


def general_para(direccion: str, correos: set[str]) -> bool:
    """A general mailbox (ventas@, compras@) is one whose address is no user's mail; a personal one is someone's."""
    return (direccion or "").lower() not in correos


def es_general(db: Session, buzon: MailBuzon) -> bool:
    """`general_para` for one mailbox, asking only for the user whose mail it could be."""
    direccion = (buzon.direccion or "").lower()
    coincide = db.query(Usuario.email).filter(func.lower(Usuario.email) == direccion).first()
    return general_para(direccion, {coincide[0].lower()} if coincide else set())


def plantilla_de_usuario(usuario: Usuario) -> dict:
    """The unsaved signature of a user: the template prefilled from their data (S9)."""
    return {
        "logo_url": settings.MAIL_FIRMA_LOGO_URL,
        "contenido": plantilla(nombre=usuario.nombre, cargo="", email=usuario.email or "", telefono=""),
        "cargo": None,
        "telefono": None,
    }


def guardar(
    db: Session,
    *,
    usuario_id: Optional[int] = None,
    buzon_id: Optional[int] = None,
    logo_url: Optional[str],
    contenido: str,
    cargo: Optional[str],
    telefono: Optional[str],
    por: int,
) -> MailFirma:
    """Create or replace the signature of one user or one mailbox, sanitized. The caller commits."""
    firma = de_usuario(db, usuario_id) if usuario_id is not None else de_buzon(db, buzon_id)
    if firma is None:
        try:
            with db.begin_nested():
                firma = MailFirma(usuario_id=usuario_id, buzon_id=buzon_id)
                _llenar(firma, logo_url, contenido, cargo, telefono, por)
                db.add(firma)
                db.flush()
            return firma
        except IntegrityError:
            # Another save created it meanwhile (two first saves at once): update that one.
            duenio = MailFirma.usuario_id == usuario_id if usuario_id is not None else MailFirma.buzon_id == buzon_id
            firma = db.query(MailFirma).filter(duenio).one()
    _llenar(firma, logo_url, contenido, cargo, telefono, por)
    db.flush()
    return firma


def _llenar(
    firma: MailFirma,
    logo_url: Optional[str],
    contenido: str,
    cargo: Optional[str],
    telefono: Optional[str],
    por: int,
) -> None:
    firma.logo_url = logo_valido(logo_url)
    firma.contenido = limpiar(contenido)
    firma.cargo, firma.telefono, firma.actualizado_por = cargo or None, telefono or None, por
