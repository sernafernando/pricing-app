"""Effective customer contact data (vpf-vendedores-multi PR3; owner L7), on top of our GBP mirror (`tb_customer`,
company 1) and our own table (`clientes_contactos`). Nothing here writes to GBP.

- Contacts: GBP's phones (`cust_phone1`, `cust_cellphone`) and email (`cust_email`) come first and win; ours
  (manual or from a WhatsApp chat) are listed after them. A value of ours equal to a GBP one (normalized) is not
  repeated; one that differs is shown next to it.

Every write is audited in `auditoria` (who, when, previous and new value), `item_id` = the customer's cust_id."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.auditoria import Auditoria, TipoAccion
from app.models.cliente_contacto import ClienteContacto
from app.models.tb_customer import TBCustomer

COMP_ID = 1
TIPOS = ("telefono", "email")
FUENTES = ("manual", "whatsapp")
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
class DatosCliente:
    telefonos: List[Contacto] = field(default_factory=list)
    emails: List[Contacto] = field(default_factory=list)


def normalizar(tipo: str, valor: str) -> str:
    """The comparable form of a value: an email lowercased; a phone's digits with the country/trunk prefixes dropped
    (`549`/`54` + 10 digits, `0` + 10 digits), as the WhatsApp linking compares them."""
    if tipo == "email":
        return valor.strip().lower()
    digits = re.sub(r"\D", "", valor)
    for prefix in ("549", "54", "0"):
        if digits.startswith(prefix) and len(digits) == len(prefix) + 10:
            return digits[len(prefix) :]
    return digits


def texto(value: Optional[str]) -> Optional[str]:
    """A GBP text field trimmed, None when empty."""
    return value.strip() or None if value else None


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


def datos_clientes(db: Session, cust_ids: Iterable[int]) -> Dict[int, DatosCliente]:
    """The effective phones and emails of GBP customers (those in our mirror; others are absent)."""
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
            ).where(TBCustomer.comp_id == COMP_ID, TBCustomer.cust_id.in_(ids))
        )
    }
    propios = _propios(db, list(gbp))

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
        out[cust_id] = datos
    return out


def _cliente(db: Session, cust_id: int) -> TBCustomer:
    cliente = db.scalar(select(TBCustomer).where(TBCustomer.comp_id == COMP_ID, TBCustomer.cust_id == cust_id))
    if cliente is None:
        raise ContactoError("Cliente no encontrado", status=404)
    return cliente


def _auditar(
    db: Session, usuario_id: int, tipo: TipoAccion, cust_id: int, antes: Optional[dict], despues: Optional[dict]
) -> None:
    db.add(
        Auditoria(
            item_id=cust_id,
            usuario_id=usuario_id,
            tipo_accion=tipo,
            valores_anteriores=antes,
            valores_nuevos=despues,
        )
    )


def agregar_contacto(
    db: Session, cust_id: int, tipo: str, valor: str, usuario_id: int, fuente: str = "manual"
) -> ClienteContacto:
    """Add a phone or email to a GBP customer (ours; GBP untouched). Refused when invalid or already there (GBP's or
    ours, normalized). Audited. Commits."""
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
    _cliente(db, cust_id)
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
    db.commit()
    return contacto


def borrar_contacto(db: Session, cust_id: int, contacto_id: int, usuario_id: int) -> None:
    """Remove one of our contacts of the customer (kept as removed). GBP's cannot be removed here. Audited. Commits."""
    _cliente(db, cust_id)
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
    db.commit()
