"""Mail E4 (handoffs/mail-imap-plan.md §9, owner 14/12): which customer or supplier a mail is about.

Automatic: a mail links to the customer whose ABM has its other party's address (GBP's `cust_email` or one of our
`clientes_contactos` emails) and to the supplier whose email or a contact's email is that address. Exact address
only: the owner asked for the ABM, not for domains. When two have the same address, the lowest id wins.

By hand: linking a "Sin vincular" mail ADDS its address to the chosen customer's contacts (`agregar_contacto`, source
`mail`, audited; GBP is never written) or creates a contact of the supplier, then links every mail of that address.
"""

from __future__ import annotations

from typing import Iterable, Optional

from sqlalchemy import and_, func, select, union_all, update
from sqlalchemy.orm import Session

from app.models.auditoria import ENTIDAD_MAIL_MENSAJE, Auditoria, TipoAccion
from app.models.cliente_contacto import ClienteContacto
from app.models.mail_mensaje import MailMensaje
from app.models.proveedor import Proveedor
from app.models.proveedor_contacto import ProveedorContacto
from app.models.tb_customer import TBCustomer
from app.services import cliente_contacto
from app.services.cliente_contacto import COMP_ID, ContactoError

AUTOMATICO = "direccion"
MANUAL = "manual"


def _direcciones_clientes():
    """(address, cust_id) of every customer email: GBP's and ours."""
    gbp = select(func.lower(func.trim(TBCustomer.cust_email)).label("dir"), TBCustomer.cust_id.label("id")).where(
        TBCustomer.comp_id == COMP_ID, TBCustomer.cust_email.isnot(None)
    )
    propios = select(ClienteContacto.valor_normalizado.label("dir"), ClienteContacto.cust_id.label("id")).where(
        ClienteContacto.tipo == "email", ClienteContacto.borrado_at.is_(None)
    )
    return union_all(gbp, propios).subquery()


def _direcciones_proveedores():
    """(address, proveedor_id) of every supplier email and active contact email."""
    propio = select(func.lower(func.trim(Proveedor.email)).label("dir"), Proveedor.id.label("id")).where(
        Proveedor.email.isnot(None)
    )
    contactos = select(
        func.lower(func.trim(ProveedorContacto.email)).label("dir"), ProveedorContacto.proveedor_id.label("id")
    ).where(ProveedorContacto.email.isnot(None), ProveedorContacto.activo.is_(True))
    return union_all(propio, contactos).subquery()


def _vincular(
    db: Session, columna, direcciones, solo: Optional[Iterable[str]] = None, sin_cliente: bool = False
) -> int:
    """Link the unlinked mails whose other party is one of `direcciones` (optionally only these addresses)."""
    elegido = select(func.min(direcciones.c.id)).where(direcciones.c.dir == MailMensaje.contraparte).scalar_subquery()
    condicion = and_(
        columna.is_(None),
        MailMensaje.contraparte.isnot(None),
        MailMensaje.contraparte.in_(select(direcciones.c.dir)),
    )
    if sin_cliente:  # a mail already a customer's is not also a supplier's
        condicion = and_(condicion, MailMensaje.cliente_cust_id.is_(None))
    if solo is not None:
        condicion = and_(condicion, MailMensaje.contraparte.in_(list(solo)))
    resultado = db.execute(
        update(MailMensaje)
        .where(condicion)
        .values({columna: elegido, MailMensaje.vinculo_por: func.coalesce(MailMensaje.vinculo_por, AUTOMATICO)})
        .execution_options(synchronize_session=False)
    )
    return resultado.rowcount or 0


def vincular_pendientes(db: Session, solo: Optional[Iterable[str]] = None) -> int:
    """Link every unlinked mail whose address is in a customer's or supplier's ABM. Returns how many links were set.
    `mail.sync` runs it with `solo` = the new mail's addresses every pass, and over all the unlinked mail once a
    night, so an address added to an ABM elsewhere links its old mail by the next morning."""
    solo = list(solo) if solo is not None else None
    return _vincular(db, MailMensaje.cliente_cust_id, _direcciones_clientes(), solo) + _vincular(
        db, MailMensaje.proveedor_id, _direcciones_proveedores(), solo, sin_cliente=True
    )


def clientes_de(db: Session, direcciones: Iterable[str]) -> set[int]:
    """The customers whose ABM has any of these addresses."""
    dirs = sorted({d.strip().lower() for d in direcciones if d})
    if not dirs:
        return set()
    tabla = _direcciones_clientes()
    return {i for (i,) in db.execute(select(tabla.c.id).where(tabla.c.dir.in_(dirs)))}


def _auditar(db: Session, usuario_id: int, m: MailMensaje, valores: dict) -> None:
    db.add(
        Auditoria(
            usuario_id=usuario_id,
            tipo_accion=TipoAccion.MAIL_VINCULADO,
            entidad_tipo=ENTIDAD_MAIL_MENSAJE,
            entidad_id=m.id,
            valores_nuevos=valores,
        )
    )


class VinculoError(ValueError):
    def __init__(self, mensaje: str, status: int = 422):
        super().__init__(mensaje)
        self.status = status


def vincular_a_cliente(db: Session, m: MailMensaje, cust_id: int, usuario_id: int) -> None:
    direccion = m.contraparte
    if not direccion:
        raise VinculoError("El mail no tiene una dirección para vincular")
    try:
        cliente_contacto.agregar_contacto(db, cust_id, "email", direccion, usuario_id, fuente="mail", commit=False)
    except ContactoError as e:
        if e.status != 409:  # 409 = the customer already has it: linking is still what was asked
            raise VinculoError(str(e), e.status) from None
    m.cliente_cust_id, m.vinculo_por = cust_id, MANUAL
    db.flush()
    vincular_pendientes(db, solo=[direccion])
    _auditar(db, usuario_id, m, {"cliente_cust_id": cust_id, "direccion": direccion})
    db.commit()


def vincular_a_proveedor(db: Session, m: MailMensaje, proveedor_id: int, usuario_id: int) -> None:
    direccion = m.contraparte
    if not direccion:
        raise VinculoError("El mail no tiene una dirección para vincular")
    proveedor = db.get(Proveedor, proveedor_id)
    if proveedor is None:
        raise VinculoError("Proveedor no encontrado", 404)
    ya = (
        db.query(ProveedorContacto.id)
        .filter(
            ProveedorContacto.proveedor_id == proveedor_id,
            func.lower(func.trim(ProveedorContacto.email)) == direccion,
            ProveedorContacto.activo.is_(True),
        )
        .first()
    )
    if ya is None and (proveedor.email or "").strip().lower() != direccion:
        db.add(
            ProveedorContacto(
                proveedor_id=proveedor_id,
                nombre=(m.de_nombre if m.entrante and m.de_nombre else direccion)[:255],
                email=direccion,
                rol="Mail",
            )
        )
    m.proveedor_id, m.vinculo_por = proveedor_id, MANUAL
    db.flush()
    vincular_pendientes(db, solo=[direccion])
    _auditar(db, usuario_id, m, {"proveedor_id": proveedor_id, "direccion": direccion})
    db.commit()


def nombres(db: Session, mensajes: list[MailMensaje]) -> tuple[dict[int, str], dict[int, str]]:
    """Names of the linked customers and suppliers of a page, in two queries."""
    cust_ids = {m.cliente_cust_id for m in mensajes if m.cliente_cust_id}
    prov_ids = {m.proveedor_id for m in mensajes if m.proveedor_id}
    clientes = (
        {
            i: cliente_contacto.texto(n)
            for i, n in db.query(TBCustomer.cust_id, TBCustomer.cust_name).filter(
                TBCustomer.comp_id == COMP_ID, TBCustomer.cust_id.in_(cust_ids)
            )
        }
        if cust_ids
        else {}
    )
    proveedores = dict(db.query(Proveedor.id, Proveedor.nombre).filter(Proveedor.id.in_(prov_ids))) if prov_ids else {}
    return clientes, proveedores
