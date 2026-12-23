"""Mail E1 (handoffs/mail-imap-plan.md §2): the owner's mailbox ABM, its assignments and "Probar conexión".

The password is encrypted on the way in (`cifrador_mail`) and decrypted only inside `probar`, right before logging in.
No message raised or stored here carries it: a login error from the server is scrubbed before it is kept.
"""

from __future__ import annotations

import imaplib
import re
import smtplib
import ssl
from typing import Iterable, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.secretos import cifrador_mail
from app.models.auditoria import ENTIDAD_MAIL_BUZON, Auditoria, TipoAccion
from app.models.mail_buzon import MailBuzon, MailBuzonAsignacion
from app.models.rol import Rol
from app.models.usuario import Usuario

TIMEOUT_SEGUNDOS = 15
LARGO_ERROR = 300
# Fallback when the server does not flag its Sent folder (RFC 6154 special-use \Sent).
CARPETAS_ENVIADOS = ("Sent", "INBOX.Sent", "Enviados", "INBOX.Enviados", "Sent Items", "Sent Messages")
# One line of an IMAP LIST answer: (flags) "delimiter" name, e.g. (\\HasNoChildren \\Sent) "." "INBOX.Sent".
LINEA_LIST = re.compile(r'^\((?P<flags>[^)]*)\) (?:"[^"]*"|NIL) (?P<nombre>.+)$')
CAMPOS_EDITABLES = (
    "direccion",
    "nombre",
    "imap_host",
    "imap_puerto",
    "smtp_host",
    "smtp_puerto",
    "usuario",
    "activo",
)


class DireccionDuplicada(ValueError):
    """Another mailbox already has this address."""


class AsignacionInvalida(ValueError):
    """An assigned user or role does not exist."""


class FaltaPassword(ValueError):
    """The login moves to another host, port or user without the password being typed again."""


class AsignacionConcurrente(ValueError):
    """Two assignment saves of the same mailbox crossed."""


# Where the stored password is sent at login: changing any of these needs the password again, so "Probar" can never
# hand the stored one to a host the editor picked.
CAMPOS_DE_LOGIN = ("imap_host", "imap_puerto", "smtp_host", "smtp_puerto", "usuario")


def normalizar(direccion: str) -> str:
    return direccion.strip().lower()


def _auditar(db: Session, quien: int, tipo: TipoAccion, buzon_id: int, antes: Optional[dict], despues: dict) -> None:
    db.add(
        Auditoria(
            usuario_id=quien,
            tipo_accion=tipo,
            entidad_tipo=ENTIDAD_MAIL_BUZON,
            entidad_id=buzon_id,
            valores_anteriores=antes,
            valores_nuevos=despues,
        )
    )


def _publico(buzon: MailBuzon) -> dict:
    """What the audit may keep of a mailbox: everything but the password."""
    return {campo: getattr(buzon, campo) for campo in CAMPOS_EDITABLES}


def _verificar_direccion(db: Session, direccion: str, propio_id: Optional[int] = None) -> None:
    otro = db.query(MailBuzon.id).filter(MailBuzon.direccion == direccion).first()
    if otro is not None and otro.id != propio_id:
        raise DireccionDuplicada(direccion)


def _commit_unico(db: Session, direccion: str) -> None:
    """Commit; two saves of the same address racing past `_verificar_direccion` end as a 409, not a 500."""
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise DireccionDuplicada(direccion) from None


def crear(db: Session, datos: dict, quien: int) -> MailBuzon:
    datos = dict(datos)
    password = datos.pop("password")
    datos["direccion"] = normalizar(datos["direccion"])
    _verificar_direccion(db, datos["direccion"])
    token = cifrador_mail().cifrar(password)  # raises SecretosNoConfigurados before anything is stored
    buzon = MailBuzon(**datos, password_cifrada=token, creado_por=quien)
    db.add(buzon)
    db.flush()
    _auditar(db, quien, TipoAccion.MAIL_BUZON_CREADO, buzon.id, None, _publico(buzon))
    _commit_unico(db, datos["direccion"])
    db.refresh(buzon)
    return buzon


def editar(db: Session, buzon: MailBuzon, cambios: dict, quien: int) -> MailBuzon:
    cambios = dict(cambios)
    password = cambios.pop("password", None)
    if "direccion" in cambios:
        cambios["direccion"] = normalizar(cambios["direccion"])
        _verificar_direccion(db, cambios["direccion"], buzon.id)
    if password is None and any(
        campo in cambios and cambios[campo] != getattr(buzon, campo) for campo in CAMPOS_DE_LOGIN
    ):
        raise FaltaPassword()
    token = cifrador_mail().cifrar(password) if password is not None else None  # 503 before touching the row
    antes, despues = {}, {}
    for campo, valor in cambios.items():
        if getattr(buzon, campo) != valor:
            antes[campo], despues[campo] = getattr(buzon, campo), valor
            setattr(buzon, campo, valor)
    if token is not None:
        buzon.password_cifrada = token
        despues["password"] = "cambiada"
    if despues:
        _auditar(db, quien, TipoAccion.MAIL_BUZON_EDITADO, buzon.id, antes, despues)
    _commit_unico(db, buzon.direccion)
    db.refresh(buzon)
    return buzon


def asignaciones_de(db: Session, buzon_ids: list[int]) -> dict[int, tuple[list[int], list[int]]]:
    """The users and roles of each mailbox, in one query."""
    por_buzon: dict[int, tuple[list[int], list[int]]] = {i: ([], []) for i in buzon_ids}
    if buzon_ids:
        for f in db.query(MailBuzonAsignacion).filter(MailBuzonAsignacion.buzon_id.in_(buzon_ids)).all():
            usuarios, roles = por_buzon[f.buzon_id]
            (usuarios if f.usuario_id is not None else roles).append(f.usuario_id or f.rol_id)
    return {i: (sorted(u), sorted(r)) for i, (u, r) in por_buzon.items()}


def asignaciones(db: Session, buzon_id: int) -> tuple[list[int], list[int]]:
    return asignaciones_de(db, [buzon_id])[buzon_id]


def _existen(db: Session, modelo, ids: Iterable[int]) -> bool:
    ids = set(ids)
    return not ids or db.query(modelo.id).filter(modelo.id.in_(ids)).count() == len(ids)


def asignar(db: Session, buzon: MailBuzon, usuario_ids: list[int], rol_ids: list[int], quien: int) -> None:
    usuario_ids, rol_ids = sorted(set(usuario_ids)), sorted(set(rol_ids))
    if not _existen(db, Usuario, usuario_ids) or not _existen(db, Rol, rol_ids):
        raise AsignacionInvalida()
    antes_u, antes_r = asignaciones(db, buzon.id)
    if (antes_u, antes_r) == (usuario_ids, rol_ids):
        return
    db.query(MailBuzonAsignacion).filter(MailBuzonAsignacion.buzon_id == buzon.id).delete()
    db.add_all(MailBuzonAsignacion(buzon_id=buzon.id, usuario_id=u) for u in usuario_ids)
    db.add_all(MailBuzonAsignacion(buzon_id=buzon.id, rol_id=r) for r in rol_ids)
    _auditar(
        db,
        quien,
        TipoAccion.MAIL_BUZON_ASIGNADO,
        buzon.id,
        {"usuario_ids": antes_u, "rol_ids": antes_r},
        {"usuario_ids": usuario_ids, "rol_ids": rol_ids},
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise AsignacionConcurrente() from None


def probar_imap(host: str, puerto: int, usuario: str, password: str) -> Optional[str]:
    """Log into IMAP and return the Sent folder's name (None when none is found)."""
    # Implicit TLS only (993): the schema takes no other port.
    conexion = imaplib.IMAP4_SSL(host, puerto, ssl_context=ssl.create_default_context(), timeout=TIMEOUT_SEGUNDOS)
    try:
        conexion.login(usuario, password)
        _, carpetas = conexion.list()
        nombres = []
        for linea in carpetas or []:
            texto = linea.decode(errors="replace") if isinstance(linea, bytes) else str(linea)
            partes = LINEA_LIST.match(texto)
            if partes is None:
                continue
            nombre = partes["nombre"].strip().strip('"')
            if "\\sent" in partes["flags"].lower().split():
                return nombre
            nombres.append(nombre)
        return next((n for n in CARPETAS_ENVIADOS if n in nombres), None)
    finally:
        try:
            conexion.logout()
        except Exception:  # noqa: BLE001 - closing a dead session must not hide the real outcome
            pass


def probar_smtp(host: str, puerto: int, usuario: str, password: str) -> None:
    contexto = ssl.create_default_context()
    if puerto == 465:
        conexion = smtplib.SMTP_SSL(host, puerto, context=contexto, timeout=TIMEOUT_SEGUNDOS)
    else:
        conexion = smtplib.SMTP(host, puerto, timeout=TIMEOUT_SEGUNDOS)
    try:
        if puerto != 465:
            conexion.starttls(context=contexto)
        conexion.login(usuario, password)
    finally:
        try:
            conexion.quit()
        except Exception:  # noqa: BLE001
            pass


def _sin_password(error: Exception, password: str) -> str:
    texto = str(error) or type(error).__name__
    if password:
        texto = texto.replace(password, "***")
    return texto[:LARGO_ERROR]


def probar(db: Session, buzon: MailBuzon) -> dict:
    password = cifrador_mail().descifrar(buzon.password_cifrada)
    imap = (buzon.imap_host, buzon.imap_puerto, buzon.usuario)
    smtp = (buzon.smtp_host, buzon.smtp_puerto, buzon.usuario)
    carpeta = buzon.carpeta_enviados
    db.commit()  # give the connection back to the pool while the logins run (up to 2 x TIMEOUT_SEGUNDOS)
    errores: list[str] = []
    imap_ok = smtp_ok = False
    try:
        carpeta = probar_imap(*imap, password) or carpeta
        imap_ok = True
    except Exception as e:  # noqa: BLE001 - any failure is the answer the owner needs, never a 500
        errores.append(f"IMAP: {_sin_password(e, password)}")
    try:
        probar_smtp(*smtp, password)
        smtp_ok = True
    except Exception as e:  # noqa: BLE001
        errores.append(f"SMTP: {_sin_password(e, password)}")
    error = " · ".join(errores)[:500] or None
    buzon.carpeta_enviados = carpeta
    buzon.ultimo_error = error
    db.commit()
    return {"imap_ok": imap_ok, "smtp_ok": smtp_ok, "carpeta_enviados": carpeta, "error": error}
