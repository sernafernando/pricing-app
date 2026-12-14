"""Effective customer contact data and vendedor (vpf-vendedores-multi PR3; owner L7, WAHA L10/L14), on top of our GBP
mirror (`tb_customer`, company 1) and our own tables (`clientes_contactos`, `cliente_vendedor`). Nothing here writes
to GBP.

- Contacts: GBP's phones (`cust_phone1`, `cust_cellphone`) and email (`cust_email`) come first and win; ours
  (manual or from a WhatsApp chat) are listed after them. A value of ours equal to a GBP one (normalized) is not
  repeated; one that differs is shown next to it.
- Vendedor: GBP's when it is a person; when GBP has a generic one (`VENDEDORES_GENERICOS`) or none, the one assigned
  in Pricing; else none ("Sin asignar"). Only those customers can be assigned one.

Every write is audited in `auditoria` (who, when, previous and new value), `entidad_id` = the customer's cust_id."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Tuple

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from app.models.auditoria import Auditoria, TipoAccion, de_entidad
from app.models.cliente_contacto import ClienteContacto, ClienteVendedor
from app.models.tb_customer import TBCustomer
from app.models.tb_salesman import TBSalesman
from app.services.telefonos import normalizar as normalizar_telefono

COMP_ID = 1
# GBP's placeholder vendedores (owner L14: "Vendedor ML", "Vendedor Web", "VENDEDOR TN"): a customer with one of
# them (or none) can be assigned a vendedor in Pricing. Not `vendedores_excluidos`: that list holds people too.
VENDEDORES_GENERICOS = frozenset({10, 14, 22})
TIPOS = ("telefono", "email")
FUENTES = ("manual", "whatsapp", "mail")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class ContactoError(ValueError):
    """A write the rules refuse; `status` is the HTTP status the router answers with."""

    def __init__(self, mensaje: str, status: int = 422) -> None:
        super().__init__(mensaje)
        self.status = status


@dataclass
class Contacto:
    tipo: str
    valor: str
    fuente: str  # gbp | manual | whatsapp
    id: Optional[int] = None  # ours only: what a removal names


@dataclass
class VendedorCliente:
    """The effective vendedor (`sm_id`/`nombre`, None = "Sin asignar") and where it comes from (`fuente`: gbp or
    pricing); GBP's own one too (`gbp_*`, a generic placeholder included) so both are shown when they differ.
    `asignable`: GBP's is generic or empty, so Pricing may assign one."""

    sm_id: Optional[int]
    nombre: Optional[str]
    fuente: Optional[str]
    gbp_sm_id: Optional[int]
    gbp_nombre: Optional[str]
    asignable: bool


@dataclass
class DatosCliente:
    telefonos: List[Contacto] = field(default_factory=list)
    emails: List[Contacto] = field(default_factory=list)
    vendedor: Optional[VendedorCliente] = None


def normalizar(tipo: str, valor: str) -> str:
    """The comparable form of a value: an email lowercased; a phone as the Anura calls and the WhatsApp chats compare
    it (`services.telefonos`: country/trunk prefixes and an old `15` dropped)."""
    if tipo == "email":
        return valor.strip().lower()
    return normalizar_telefono(valor)


def texto(value: Optional[str]) -> Optional[str]:
    """A GBP text field trimmed, None when empty."""
    return value.strip() or None if value else None


def nombres_vendedores(db: Session, sm_ids: Iterable[Optional[int]]) -> Dict[int, str]:
    ids = sorted({i for i in sm_ids if i})
    if not ids:
        return {}
    rows = db.execute(
        select(TBSalesman.sm_id, TBSalesman.sm_name).where(TBSalesman.comp_id == COMP_ID, TBSalesman.sm_id.in_(ids))
    )
    return {r.sm_id: (texto(r.sm_name) or f"Vendedor {r.sm_id}") for r in rows}


def _propios(db: Session, cust_ids: List[int]) -> Dict[int, List[ClienteContacto]]:
    """Our active contacts of the customers, oldest first."""
    propios: Dict[int, List[ClienteContacto]] = {}
    for c in db.scalars(
        select(ClienteContacto)
        .where(ClienteContacto.cust_id.in_(cust_ids), ClienteContacto.borrado_at.is_(None))
        .order_by(ClienteContacto.creado_at, ClienteContacto.id)
    ):
        propios.setdefault(c.cust_id, []).append(c)
    return propios


def _asignados(db: Session, cust_ids: List[int]) -> Dict[int, int]:
    """The vendedor assigned in Pricing to the customers."""
    rows = db.scalars(select(ClienteVendedor).where(ClienteVendedor.cust_id.in_(cust_ids)))
    return {a.cust_id: a.sm_id for a in rows}


def datos_clientes(db: Session, cust_ids: Iterable[int]) -> Dict[int, DatosCliente]:
    """The effective phones, emails and vendedor of GBP customers (those in our mirror; others are absent)."""
    ids = sorted(set(cust_ids))
    if not ids:
        return {}
    gbp = {
        r.cust_id: r
        for r in db.execute(
            select(
                TBCustomer.cust_id,
                TBCustomer.cust_phone1,
                TBCustomer.cust_cellphone,
                TBCustomer.cust_email,
                TBCustomer.sm_id,
            ).where(TBCustomer.comp_id == COMP_ID, TBCustomer.cust_id.in_(ids))
        )
    }
    propios = _propios(db, list(gbp))
    asignados = _asignados(db, list(gbp))
    nombres = nombres_vendedores(db, [r.sm_id for r in gbp.values()] + list(asignados.values()))

    out: Dict[int, DatosCliente] = {}
    for cust_id, r in gbp.items():
        datos = DatosCliente()
        for tipo, valores, lista in (
            ("telefono", (r.cust_phone1, r.cust_cellphone), datos.telefonos),
            ("email", (r.cust_email,), datos.emails),
        ):
            vistos = set()
            for valor in filter(None, map(texto, valores)):
                clave = normalizar(tipo, valor)
                if clave not in vistos:
                    vistos.add(clave)
                    lista.append(Contacto(tipo, valor, "gbp"))
            for c in propios.get(cust_id, []):
                if c.tipo == tipo and c.valor_normalizado not in vistos:
                    vistos.add(c.valor_normalizado)
                    lista.append(Contacto(tipo, c.valor, c.fuente, c.id))
        datos.vendedor = _vendedor(r.sm_id, asignados.get(cust_id), nombres)
        out[cust_id] = datos
    return out


def _vendedor(gbp_sm_id: Optional[int], asignado: Optional[int], nombres: Dict[int, str]) -> VendedorCliente:
    gbp_sm_id = gbp_sm_id or None
    asignable = gbp_sm_id is None or gbp_sm_id in VENDEDORES_GENERICOS
    if not asignable:
        sm_id, fuente = gbp_sm_id, "gbp"
    elif asignado:
        sm_id, fuente = asignado, "pricing"
    else:
        sm_id, fuente = None, None
    return VendedorCliente(
        sm_id=sm_id,
        nombre=nombres.get(sm_id) if sm_id else None,
        fuente=fuente,
        gbp_sm_id=gbp_sm_id,
        gbp_nombre=nombres.get(gbp_sm_id) if gbp_sm_id else None,
        asignable=asignable,
    )


def _asignable():
    """Who can be a customer's Pricing vendedor: company 1's enabled people (an unknown `sm_disabled` counts as
    enabled), never a generic placeholder."""
    return (
        TBSalesman.comp_id == COMP_ID,
        TBSalesman.sm_disabled.isnot(True),
        TBSalesman.sm_id.notin_(VENDEDORES_GENERICOS),
    )


def vendedores_asignables(db: Session) -> List[Tuple[int, str]]:
    """The choices of the vendedor selector, by name: exactly what `asignar_vendedor` accepts."""
    rows = db.execute(select(TBSalesman.sm_id, TBSalesman.sm_name).where(*_asignable()))
    return sorted(((r.sm_id, texto(r.sm_name) or f"Vendedor {r.sm_id}") for r in rows), key=lambda v: v[1].lower())


def cliente_existente(db: Session, cust_id: int) -> TBCustomer:
    """The GBP customer (company 1), else ContactoError 404."""
    cliente = db.scalar(select(TBCustomer).where(TBCustomer.comp_id == COMP_ID, TBCustomer.cust_id == cust_id))
    if cliente is None:
        raise ContactoError("Cliente no encontrado", status=404)
    return cliente


def _auditar(
    db: Session, usuario_id: int, tipo: TipoAccion, cust_id: int, antes: Optional[dict], despues: Optional[dict]
) -> None:
    db.add(
        Auditoria(
            **de_entidad(tipo, cust_id),
            usuario_id=usuario_id,
            tipo_accion=tipo,
            valores_anteriores=antes,
            valores_nuevos=despues,
        )
    )


def agregar_contacto(
    db: Session, cust_id: int, tipo: str, valor: str, usuario_id: int, fuente: str = "manual", commit: bool = True
) -> ClienteContacto:
    """Add a phone or email to a GBP customer (ours; GBP untouched). Refused when invalid or already there (GBP's or
    ours, normalized). Audited. Commits, unless `commit` is False (a caller's larger change, e.g. a WhatsApp link)."""
    if tipo not in TIPOS:
        raise ContactoError("Tipo de contacto inválido")
    if fuente not in FUENTES:
        raise ContactoError("Fuente de contacto inválida")
    valor = (valor or "").strip()
    clave = normalizar(tipo, valor)
    if tipo == "email" and not _EMAIL.match(valor):
        raise ContactoError("El email no es válido")
    if tipo == "telefono" and len(clave) < 8:
        raise ContactoError("El teléfono necesita al menos 8 dígitos")
    cliente_existente(db, cust_id)
    datos = datos_clientes(db, [cust_id])[cust_id]
    existentes = datos.telefonos if tipo == "telefono" else datos.emails
    if any(normalizar(tipo, c.valor) == clave for c in existentes):
        raise ContactoError("El cliente ya tiene ese dato", status=409)
    contacto = ClienteContacto(
        cust_id=cust_id, tipo=tipo, valor=valor, valor_normalizado=clave, fuente=fuente, creado_por=usuario_id
    )
    try:
        # A savepoint: a race undoes only this insert, never earlier work of the session.
        with db.begin_nested():
            db.add(contacto)
    except IntegrityError as error:
        # Another user added the same value between the check and the insert (the active-value unique index).
        raise ContactoError("El cliente ya tiene ese dato", status=409) from error
    _auditar(
        db,
        usuario_id,
        TipoAccion.CLIENTE_CONTACTO_AGREGADO,
        cust_id,
        None,
        {"contacto_id": contacto.id, "tipo": tipo, "valor": valor, "fuente": fuente},
    )
    if commit:
        db.commit()
    return contacto


def borrar_contacto(db: Session, cust_id: int, contacto_id: int, usuario_id: int, commit: bool = True) -> None:
    """Remove one of our contacts of the customer (kept as removed). GBP's cannot be removed here. Audited. Commits,
    unless `commit` is False (a caller's larger change, e.g. undoing a WhatsApp link)."""
    cliente_existente(db, cust_id)
    contacto = db.scalar(
        select(ClienteContacto).where(
            ClienteContacto.id == contacto_id,
            ClienteContacto.cust_id == cust_id,
            ClienteContacto.borrado_at.is_(None),
        )
    )
    if contacto is None:
        raise ContactoError("Contacto no encontrado", status=404)
    # Checked by its row count: another user may have removed it since it was read (one audit per removal).
    marcadas = db.execute(
        update(ClienteContacto)
        .where(ClienteContacto.id == contacto.id, ClienteContacto.borrado_at.is_(None))
        .values(borrado_at=datetime.now(timezone.utc), borrado_por=usuario_id)
        .execution_options(synchronize_session=False)
    ).rowcount
    if marcadas == 0:
        raise ContactoError("Contacto no encontrado", status=404)
    _auditar(
        db,
        usuario_id,
        TipoAccion.CLIENTE_CONTACTO_BORRADO,
        cust_id,
        {"contacto_id": contacto.id, "tipo": contacto.tipo, "valor": contacto.valor, "fuente": contacto.fuente},
        None,
    )
    if commit:
        db.commit()


def asignar_vendedor(db: Session, cust_id: int, sm_id: Optional[int], usuario_id: int) -> None:
    """Assign (or with None, remove) the Pricing vendedor of a customer whose GBP vendedor is generic or empty. The
    vendedor must be an enabled person (not a generic placeholder). Removing is always allowed, so an assignment left
    from when GBP's was generic can be cleared. Audited with the previous one. Commits."""
    cliente = cliente_existente(db, cust_id)
    # A real GBP vendedor wins; an assignment left from when GBP's was generic can still be removed.
    if sm_id is not None and cliente.sm_id and cliente.sm_id not in VENDEDORES_GENERICOS:
        raise ContactoError("El cliente ya tiene vendedor en GBP: se cambia en GBP", status=409)
    if sm_id is not None:
        if sm_id in VENDEDORES_GENERICOS:
            raise ContactoError("Elegí un vendedor, no uno genérico")
        activo = db.scalar(select(TBSalesman.sm_id).where(*_asignable(), TBSalesman.sm_id == sm_id).limit(1))
        if activo is None:
            raise ContactoError("Vendedor inexistente o deshabilitado")
    actual = db.get(ClienteVendedor, cust_id)
    anterior = actual.sm_id if actual else None
    if anterior == sm_id:
        return
    try:
        # A savepoint: a race undoes only this change, never earlier work of the session.
        with db.begin_nested():
            if sm_id is None:
                # Checked by its row count: another user may have removed it since it was read.
                borradas = db.execute(
                    delete(ClienteVendedor).where(ClienteVendedor.cust_id == cust_id, ClienteVendedor.sm_id == anterior)
                ).rowcount
                if borradas == 0:
                    raise ContactoError("Otro usuario acaba de cambiar el vendedor: recargá la vista", status=409)
            elif actual is None:
                db.add(ClienteVendedor(cust_id=cust_id, sm_id=sm_id, asignado_por=usuario_id))
            else:
                # Conditioned on the vendedor read: another user may have reassigned it since.
                cambiadas = db.execute(
                    update(ClienteVendedor)
                    .where(ClienteVendedor.cust_id == cust_id, ClienteVendedor.sm_id == anterior)
                    .values(sm_id=sm_id, asignado_por=usuario_id, asignado_at=datetime.now(timezone.utc))
                    .execution_options(synchronize_session=False)
                ).rowcount
                if cambiadas == 0:
                    raise ContactoError("Otro usuario acaba de cambiar el vendedor: recargá la vista", status=409)
                db.expire(actual)
    except (IntegrityError, StaleDataError) as error:
        # Another user assigned (primary key) or removed (row gone) this customer's vendedor since it was read.
        raise ContactoError("Otro usuario acaba de asignar el vendedor: recargá la vista", status=409) from error
    nombres = nombres_vendedores(db, [anterior, sm_id])
    _auditar(
        db,
        usuario_id,
        TipoAccion.CLIENTE_VENDEDOR_ASIGNADO,
        cust_id,
        {"sm_id": anterior, "vendedor": nombres.get(anterior)} if anterior else None,
        {"sm_id": sm_id, "vendedor": nombres.get(sm_id)} if sm_id else None,
    )
    db.commit()
