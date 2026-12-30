"""Effective customer contact data and vendedor (vpf-vendedores-multi PR3; owner L7, WAHA L10/L14), on top of our GBP
mirror (`tb_customer`, company 1) and our own tables (`clientes_contactos`, `cliente_vendedor`). Nothing here writes
to GBP.

- Contacts: GBP's phones (`cust_phone1`, `cust_cellphone`) and email (`cust_email`) come first and win; ours
  (manual or from a WhatsApp chat) are listed after them. A value of ours equal to a GBP one (normalized) is not
  repeated; one that differs is shown next to it.
- Vendedor: the one assigned in Pricing (`cliente_vendedor`) wins; else GBP's when it is a person; else none ("Sin
  asignar"). Any customer can be assigned one (owner 17/12: "Que los usuarios que ya existe se puede sobreescribir el
  vendedor, por lo menos con un permiso especial", e.g. customers of sellers who left), by whoever has
  `clientes.asignar_vendedor`, or by the customer's current seller handing it to another ("También el vendedor que lo
  tiene"). Customers created from Pricing get their real seller here: GBP gives them "Pricing".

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

from app.core.config import settings
from app.models.auditoria import Auditoria, TipoAccion, de_entidad
from app.models.cliente_contacto import ClienteContacto, ClienteVendedor
from app.models.tb_customer import TBCustomer
from app.models.tb_salesman import TBSalesman
from app.models.usuario import Usuario
from app.services.odoo import customer_edits
from app.services.permisos_service import PermisosService
from app.services.telefonos import normalizar as normalizar_telefono

COMP_ID = 1
# GBP's placeholder vendedores (owner L14: "Vendedor ML", "Vendedor Web", "VENDEDOR TN"): a customer with one of
# them (or none) can be assigned a vendedor in Pricing. Not `vendedores_excluidos`: that list holds people too.
VENDEDORES_GENERICOS = frozenset({10, 14, 22})


def genericos() -> frozenset[int]:
    """GBP's placeholder vendedores: the fixed ones plus GBP's "Pricing" seller when configured
    (`GBP_VENDEDOR_PRICING_SM_ID`, the general WS user's cliente base gives it to every customer created from Pricing)."""
    pricing = settings.GBP_VENDEDOR_PRICING_SM_ID
    return VENDEDORES_GENERICOS | {pricing} if pricing else VENDEDORES_GENERICOS


PERMISO_VENDEDOR = "clientes.asignar_vendedor"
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
    `asignable`: the user asking may change it (`clientes.asignar_vendedor`, or it is their own customer)."""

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


def puede_asignar_todos(db: Session, usuario: Optional[Usuario]) -> bool:
    return usuario is not None and PermisosService(db).tiene_permiso(usuario, PERMISO_VENDEDOR)


def datos_clientes(db: Session, cust_ids: Iterable[int], usuario: Optional[Usuario] = None) -> Dict[int, DatosCliente]:
    """The effective phones, emails and vendedor of GBP customers (those in our mirror; others are absent). With
    `usuario`, each vendedor tells whether that user may change it; without one, nobody may."""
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
    para_usuario(db, out.values(), usuario)
    return out


def para_usuario(db: Session, datos: Iterable[Optional[DatosCliente]], usuario: Optional[Usuario]) -> None:
    """Set each vendedor's `asignable` for this user: `clientes.asignar_vendedor`, or it is their own customer."""
    todos = puede_asignar_todos(db, usuario)
    propio = getattr(usuario, "sm_id", None)
    for d in datos:
        if d is not None and d.vendedor is not None:
            d.vendedor.asignable = todos or (propio is not None and propio == d.vendedor.sm_id)


def _vendedor(gbp_sm_id: Optional[int], asignado: Optional[int], nombres: Dict[int, str]) -> VendedorCliente:
    """Pricing's wins; else GBP's person; else none. `asignable` is the caller's to set."""
    gbp_sm_id = gbp_sm_id or None
    if asignado:
        sm_id, fuente = asignado, "pricing"
    elif gbp_sm_id is not None and gbp_sm_id not in genericos():
        sm_id, fuente = gbp_sm_id, "gbp"
    else:
        sm_id, fuente = None, None
    return VendedorCliente(
        sm_id=sm_id,
        nombre=nombres.get(sm_id) if sm_id else None,
        fuente=fuente,
        gbp_sm_id=gbp_sm_id,
        gbp_nombre=nombres.get(gbp_sm_id) if gbp_sm_id else None,
        asignable=False,
    )


def _asignable():
    """Who can be a customer's Pricing vendedor: company 1's enabled people (an unknown `sm_disabled` counts as
    enabled), never a generic placeholder."""
    return (
        TBSalesman.comp_id == COMP_ID,
        TBSalesman.sm_disabled.isnot(True),
        TBSalesman.sm_id.notin_(genericos()),
    )


def vendedores_asignables(db: Session) -> List[Tuple[int, str]]:
    """The choices of the vendedor selector, by name: exactly what `asignar_vendedor` accepts."""
    rows = db.execute(select(TBSalesman.sm_id, TBSalesman.sm_name).where(*_asignable()))
    return sorted(((r.sm_id, texto(r.sm_name) or f"Vendedor {r.sm_id}") for r in rows), key=lambda v: v[1].lower())


def es_asignable(db: Session, sm_id: int) -> bool:
    """`sm_id` is an enabled person of company 1 (what the selector offers)."""
    return db.scalar(select(TBSalesman.sm_id).where(*_asignable(), TBSalesman.sm_id == sm_id).limit(1)) is not None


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
    db: Session,
    cust_id: int,
    tipo: str,
    valor: str,
    usuario_id: int,
    fuente: str = "manual",
    commit: bool = True,
    waits: bool = False,
) -> ClienteContacto:
    """Add a phone or email to a GBP customer (ours; GBP untouched). Refused when invalid or already there (GBP's or
    ours, normalized). Audited. Commits, unless `commit` is False (a caller's larger change, e.g. a WhatsApp link).
    `waits` and `own_key.Refused`: as `customer_edits.recording`, when it changes what Odoo has."""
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
        with customer_edits.recording(db, cust_id, usuario_id, waits=waits), db.begin_nested():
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
    with customer_edits.recording(db, cust_id, usuario_id):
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


def asignar_vendedor(db: Session, cust_id: int, sm_id: Optional[int], usuario: Usuario) -> None:
    """Assign (or with None, remove) the Pricing vendedor of a customer, over GBP's whatever it is (owner 17/12). With
    `clientes.asignar_vendedor` any customer; without it, only the customer's current vendedor, handing it to another
    one (403 otherwise, and for removing). The vendedor must be an enabled person (not a generic placeholder).
    Audited with the previous one. Commits."""
    cliente = cliente_existente(db, cust_id)
    actual = db.get(ClienteVendedor, cust_id)
    anterior = actual.sm_id if actual else None
    if not puede_asignar_todos(db, usuario):
        efectivo = _vendedor(cliente.sm_id, anterior, {}).sm_id
        if sm_id is None or usuario.sm_id is None or usuario.sm_id != efectivo:
            raise ContactoError(
                "Solo el vendedor del cliente o quien tenga el permiso de asignar vendedores lo puede cambiar",
                status=403,
            )
    if sm_id is not None:
        if sm_id in genericos():
            raise ContactoError("Elegí un vendedor, no uno genérico")
        if not es_asignable(db, sm_id):
            raise ContactoError("Vendedor inexistente o deshabilitado")
    usuario_id = usuario.id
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
