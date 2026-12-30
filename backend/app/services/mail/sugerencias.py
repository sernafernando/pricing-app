"""Address suggestions of the composer's Para / CC / CCO (owner 23/12: "sí, que sugiera direcciones").

Who the user wrote to or heard from in the mailboxes they read, first the most used and recent; then customers (with
`clientes.ver`), suppliers (with a permiso that reads them) and active Pricing users. An address of a customer or
supplier the user may not see is only what the mail itself says: no company, no kind.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from threading import Lock
from typing import Optional

from cachetools import TTLCache, cached
from sqlalchemy import ColumnElement, and_, func, true
from sqlalchemy.orm import Session

from app.models.cliente_contacto import ClienteContacto
from app.models.mail_mensaje import MailMensaje
from app.models.proveedor import Proveedor
from app.models.proveedor_contacto import ProveedorContacto
from app.models.tb_customer import TBCustomer
from app.models.usuario import Usuario
from app.services.cliente_contacto import COMP_ID, texto
from app.services.mail import bandeja
from app.services.permisos_service import verificar_permiso

LIMITE = 20
# shortcut: only the newest mail counts (5 ms for 5,000); a table of addresses kept by the sync if that is ever short.
MAILS_RECIENTES = 5000
DIAS_MEDIO_PESO = 30  # a mail this old counts half as much as one of today
PERMISO_CLIENTES = "clientes.ver"
PERMISOS_PROVEEDORES = (  # any of them reads the suppliers' list (administracion_proveedores)
    "administracion.ver_proveedores",
    "administracion.ver_ordenes_compra",
    "administracion.gestionar_ordenes_compra",
)

_DIRECCION = re.compile(r"[^\s@<>()\[\]\\,;:\"]+@[^\s@<>()\[\]\\,;:\"]+\.[^\s@<>()\[\]\\,;:\".]+")
_AUTOMATICA = re.compile(
    r"(^|[^a-z])(no|do[-_.]?not)[-_.]?(reply|responder|responda|contestar)|^(mailer-daemon|postmaster|bounces?)\b"
)


@dataclass
class Sugerencia:
    direccion: str
    nombre: Optional[str] = None  # the person
    empresa: Optional[str] = None  # the customer or supplier
    tipo: str = "mail"  # mail | cliente | proveedor | usuario
    puntaje: float = 0
    nombres: set[str] = field(default_factory=set)  # every name it goes by: what `q` is searched in


def _plano(valor: str) -> str:
    """Lower case, without accents: how names are compared."""
    if valor.isascii():
        return valor.lower()
    return "".join(c for c in unicodedata.normalize("NFKD", valor.lower()) if not unicodedata.combining(c))


def _util(direccion: str) -> bool:
    return bool(_DIRECCION.fullmatch(direccion)) and not _AUTOMATICA.search(direccion.split("@")[0])


class _Encontradas(dict[str, Optional[Sugerencia]]):
    """By address, each one checked once: None for those never suggested."""

    def sumar(self, direccion: Optional[str], *nombres: Optional[str]) -> Optional[Sugerencia]:
        direccion = (direccion or "").strip().lower()
        if direccion not in self:
            self[direccion] = Sugerencia(direccion) if _util(direccion) else None
        s = self[direccion]
        if s:
            s.nombres.update(n for n in nombres if n)
        return s

    def con(self, palabras: list[str]) -> list[Sugerencia]:
        """Those with every word in the address or a name."""

        def coincide(s: Sugerencia) -> bool:
            donde = _plano("\n".join((s.direccion, *s.nombres)))
            return all(p in donde for p in palabras)

        return [s for s in self.values() if s and coincide(s)]


# Adding up the mail takes most of the time and typing asks again on every pause: kept for a minute, by the mailboxes
# read, never by user: who loses a mailbox stops getting its people on the next search.
_leidas: TTLCache = TTLCache(maxsize=64, ttl=60)


@cached(_leidas, key=lambda _db, propias: tuple(sorted(propias.items())), lock=Lock())
def _de_buzones(db: Session, propias: dict[int, str]) -> list[Sugerencia]:
    """Everyone in the newest mail of these mailboxes ({id: address}), without Trash and Spam."""
    encontradas = _Encontradas()
    ahora = datetime.now(UTC)
    mails = db.query(
        MailMensaje.buzon_id,
        MailMensaje.de,
        MailMensaje.de_nombre,
        MailMensaje.para,
        MailMensaje.cc,
        MailMensaje.bcc,
        MailMensaje.fecha,
    ).filter(MailMensaje.buzon_id.in_(propias))
    for buzon_id, carpetas in bandeja._apartadas(db, list(propias)).items():
        mails = mails.filter(~and_(MailMensaje.buzon_id == buzon_id, MailMensaje.carpeta.in_(carpetas)))
    for m in mails.order_by(*bandeja.NUEVOS_PRIMERO).limit(MAILS_RECIENTES):
        fecha = m.fecha.replace(tzinfo=UTC) if m.fecha and m.fecha.tzinfo is None else m.fecha
        peso = 1 / (1 + max(0, (ahora - fecha).days) / DIAS_MEDIO_PESO) if fecha else 0
        for direccion in {m.de, *(m.para or []), *(m.cc or []), *(m.bcc or [])} - {propias[m.buzon_id]}:
            nombre = m.de_nombre if direccion == m.de and "@" not in (m.de_nombre or "") else None
            s = encontradas.sumar(direccion, nombre)
            if s:
                s.puntaje += peso
                s.nombre = s.nombre or nombre  # newest first: their latest name
    return [s for s in encontradas.values() if s]


def _de_mails(db: Session, usuario: Usuario, encontradas: _Encontradas) -> None:
    propias = {b.id: b.direccion.lower() for b in bandeja.mis_buzones(db, usuario)}
    if propias:
        # copies: what the search adds (a customer's name) must not stay in the kept ones
        encontradas.update((s.direccion, replace(s, nombres=set(s.nombres))) for s in _de_buzones(db, propias))


def _empresa(s: Optional[Sugerencia], tipo: str, empresa: Optional[str], nombre: Optional[str] = None) -> None:
    if s and s.tipo == "mail":  # a customer that is also a supplier or a user stays a customer
        s.tipo, s.empresa, s.nombre = tipo, empresa, s.nombre or nombre


def _solo(columna: ColumnElement, direccion: Optional[str]) -> ColumnElement[bool]:
    """Only the rows that can be this address, as `sumar` reads it. None: all of them."""
    return func.lower(columna).contains(direccion, autoescape=True) if direccion else true()


def _de_clientes(db: Session, encontradas: _Encontradas, solo: Optional[str] = None) -> None:
    nombres = (TBCustomer.cust_name, TBCustomer.cust_name1)
    # shortcut: reads every customer with an email (`ix_tb_customer_con_email`: under 4,000 of 400,000); match in SQL
    # if they are ever tens of thousands.
    del_abm = db.query(TBCustomer.cust_email, *nombres).filter(
        TBCustomer.comp_id == COMP_ID, TBCustomer.cust_email != "", _solo(TBCustomer.cust_email, solo)
    )
    propios = (
        db.query(ClienteContacto.valor_normalizado, *nombres)
        .join(TBCustomer, and_(TBCustomer.cust_id == ClienteContacto.cust_id, TBCustomer.comp_id == COMP_ID))
        .filter(ClienteContacto.tipo == "email", ClienteContacto.borrado_at.is_(None))
        .filter(_solo(ClienteContacto.valor_normalizado, solo))
    )
    for consulta in (del_abm, propios):
        # the lowest id names a shared address, as in `vinculos`
        for direccion, nombre, nombre1 in consulta.order_by(TBCustomer.cust_id):
            _empresa(encontradas.sumar(direccion, nombre, nombre1), "cliente", texto(nombre) or texto(nombre1))


def _de_proveedores(db: Session, encontradas: _Encontradas, solo: Optional[str] = None) -> None:
    for direccion, nombre in db.query(Proveedor.email, Proveedor.nombre).filter(
        Proveedor.activo.is_(True), Proveedor.email.isnot(None), _solo(Proveedor.email, solo)
    ):
        _empresa(encontradas.sumar(direccion, nombre), "proveedor", nombre)
    contactos = (
        db.query(ProveedorContacto.email, ProveedorContacto.nombre, Proveedor.nombre)
        .join(Proveedor, Proveedor.id == ProveedorContacto.proveedor_id)
        .filter(Proveedor.activo.is_(True), ProveedorContacto.activo.is_(True), ProveedorContacto.email.isnot(None))
        .filter(_solo(ProveedorContacto.email, solo))
    )
    for direccion, nombre, empresa in contactos:
        _empresa(encontradas.sumar(direccion, nombre, empresa), "proveedor", empresa, nombre)


def _de_usuarios(db: Session, encontradas: _Encontradas, solo: Optional[str] = None) -> None:
    for direccion, nombre in db.query(Usuario.email, Usuario.nombre).filter(
        Usuario.activo.is_(True), Usuario.email.isnot(None), _solo(Usuario.email, solo)
    ):
        _empresa(encontradas.sumar(direccion, nombre), "usuario", None, nombre)


def _todas(db: Session, usuario: Usuario, solo: Optional[str] = None) -> _Encontradas:
    """Everyone this user may be suggested. `solo`: outside the mail, only who has this address."""
    encontradas = _Encontradas()
    _de_mails(db, usuario, encontradas)
    if verificar_permiso(db, usuario, PERMISO_CLIENTES):
        _de_clientes(db, encontradas, solo)
    if any(verificar_permiso(db, usuario, p) for p in PERMISOS_PROVEEDORES):
        _de_proveedores(db, encontradas, solo)
    _de_usuarios(db, encontradas, solo)
    return encontradas


def de_direccion(db: Session, usuario: Usuario, direccion: str) -> Optional[Sugerencia]:
    """Who an address is, as far as this user may know."""
    direccion = direccion.strip().lower()
    return _todas(db, usuario, direccion).get(direccion)


def buscar(db: Session, usuario: Usuario, q: str) -> list[Sugerencia]:
    """Up to `LIMITE` addresses where every word of `q` is in the address, the person's name or the company's."""
    palabras = _plano(q).split()
    if not palabras:
        return []
    return sorted(
        _todas(db, usuario).con(palabras), key=lambda s: (-s.puntaje, s.empresa or s.nombre or "", s.direccion)
    )[:LIMITE]
