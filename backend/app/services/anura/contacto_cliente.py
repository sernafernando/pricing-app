"""A GBP customer's calls and last contact (anura-etapa1 S2, S3; Daniela D4b).

A call belongs to a customer when its outside number is exactly one of the customer's normalized phones
(`app.services.telefonos`; never a suffix match): GBP's `cust_phone1` / `cust_cellphone` and our own contacts
(`clientes_contactos`, #2456) when that table exists. Linked at read time, so a phone added later links the past calls
too, and a number several customers share shows in each.

The last contact is the newest of those calls and of the 1:1 WhatsApp chats (`whatsapp_chats`, #2448, when it exists)
with the same phones. No number or name is returned.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import List, Optional, Tuple

from sqlalchemy import Select, bindparam, inspect, select, text
from sqlalchemy.orm import Session

from app.models.anura import AnuraLlamada
from app.models.tb_customer import TBCustomer
from app.services import cliente_contacto, telefonos
from app.services.anura.llamadas import ART, atendida

LIMITE_LLAMADAS = 200


@dataclass(frozen=True)
class Llamada:
    anura_id: int
    fecha: datetime
    entrante: bool
    atendida: bool
    duracion_seg: int
    cuenta: Optional[str]
    grabada: bool


@dataclass
class ContactoCliente:
    llamadas: List[Llamada] = field(default_factory=list)
    ultimo_contacto: Optional[datetime] = None
    ultimo_contacto_canal: Optional[str] = None
    dias_sin_contacto: Optional[int] = None


def _utc(momento: Optional[datetime]) -> Optional[datetime]:
    """A stored moment as an aware UTC datetime (a driver may hand a timestamptz back naive, in UTC)."""
    return momento.replace(tzinfo=UTC) if momento is not None and momento.tzinfo is None else momento


def _existe(db: Session, tabla: str) -> bool:
    return inspect(db.get_bind()).has_table(tabla)


def telefonos_cliente(db: Session, cust_id: int) -> List[str]:
    """Every normalized phone of the customer: GBP's first, then ours that are not removed."""
    campos: List[Optional[str]] = []
    for phone1, cell in db.execute(
        select(TBCustomer.cust_phone1, TBCustomer.cust_cellphone).where(
            TBCustomer.comp_id == cliente_contacto.COMP_ID, TBCustomer.cust_id == cust_id
        )
    ):
        campos += [phone1, cell]
    if _existe(db, "clientes_contactos"):
        campos += db.scalars(
            text(
                "SELECT valor FROM clientes_contactos"
                " WHERE cust_id = :c AND tipo = 'telefono' AND borrado_at IS NULL ORDER BY id"
            ),
            {"c": cust_id},
        ).all()
    out: List[str] = []
    for campo in campos:
        out += [n for n in telefonos.numeros(campo) if n not in out]
    return out


def _ultimo_whatsapp(db: Session, numeros: List[str]) -> Optional[datetime]:
    if not _existe(db, "whatsapp_chats"):
        return None
    # `peer_phone` is E.164 digits: a national number n is stored as 549n (mobile) or 54n, compared exactly.
    formas = sorted({forma for n in numeros for forma in (f"549{n}", f"54{n}", n)})
    sql = "SELECT max(c.last_message_at) FROM whatsapp_chats c WHERE NOT c.is_group AND c.peer_phone IN :formas"
    if _existe(db, "whatsapp_familiares"):
        # A familiar chat (whatsapp-familiar-plan) is seen only by its line's owner: never a customer's last contact.
        sql += (
            " AND NOT EXISTS (SELECT 1 FROM whatsapp_familiares f"
            " WHERE f.phone_id = c.phone_id AND f.numero = c.peer_phone)"
        )
    return db.scalar(text(sql).bindparams(bindparam("formas", expanding=True)), {"formas": formas})


def _llamadas(db: Session, numeros: List[str]) -> Select:
    return (
        select(AnuraLlamada)
        .where(AnuraLlamada.numero_externo.in_(numeros))
        .order_by(AnuraLlamada.fecha.desc(), AnuraLlamada.anura_id.desc())
        .limit(LIMITE_LLAMADAS)
    )


def _mas_reciente(*candidatos: Tuple[Optional[datetime], str]) -> Tuple[Optional[datetime], Optional[str]]:
    presentes = [(momento, canal) for momento, canal in candidatos if momento is not None]
    return max(presentes, key=lambda c: c[0]) if presentes else (None, None)


def llamada_grabada(db: Session, cust_id: int, anura_id: int) -> bool:
    """Whether `anura_id` is a recorded call of this customer: linked by its phones exactly like `contacto`, so only
    one of the customer's own calls can be played (anura stage 2, S7). Any of them, also one older than the
    `LIMITE_LLAMADAS` the panel lists."""
    numeros = telefonos_cliente(db, cust_id)
    if not numeros:
        return False
    return (
        db.scalar(
            select(AnuraLlamada.anura_id).where(
                AnuraLlamada.anura_id == anura_id,
                AnuraLlamada.grabada.is_(True),
                AnuraLlamada.numero_externo.in_(numeros),
            )
        )
        is not None
    )


def contacto(db: Session, cust_id: int, *, hoy: date) -> ContactoCliente:
    """The customer's calls (newest first, at most `LIMITE_LLAMADAS`) and its last contact by call or WhatsApp."""
    numeros = telefonos_cliente(db, cust_id)
    if not numeros:
        return ContactoCliente()
    llamadas = [
        Llamada(
            anura_id=c.anura_id,
            fecha=_utc(c.fecha),
            entrante=c.direccion == "IN",
            atendida=atendida(c.estado, c.segundos_facturados),
            duracion_seg=c.duracion_seg,
            cuenta=c.cuenta_nombre,
            grabada=c.grabada,
        )
        for c in db.scalars(_llamadas(db, numeros))
    ]
    momento, canal = _mas_reciente(
        (llamadas[0].fecha if llamadas else None, "llamada"),
        (_utc(_ultimo_whatsapp(db, numeros)), "whatsapp"),
    )
    dias = (hoy - momento.astimezone(ART).date()).days if momento else None
    return ContactoCliente(llamadas, momento, canal, dias)
