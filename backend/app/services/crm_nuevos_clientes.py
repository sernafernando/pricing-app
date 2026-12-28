"""CRM D4a new customers and prospecto conversions (handoffs/crm-d4-plan.md, owner L6 and its reading), read at
request time, nothing stored.

A customer's first purchase is the day of its first por fuera document (`ventas_fuera_operaciones`, every loaded
document: credit notes and consumidor final are no purchase), keyed by GBP's customer code. It counts on that day for
the seller on that first invoice (its GBP header's `sm_id`, or the operation's when it was invoiced from Pricing ->
the user with that `usuarios.sm_id`) as a new customer, and also as a conversion when a `prospecto_nuevo` of that customer came on or before that day and the customer was
still followed up (any classified call or chat with its `cust_id`, by any seller; a chat now familiar counts for
nothing) within the 90 days before it. A
prospecto may stay open without limit while followed up ("aparece y desaparece"); only the last follow-up before the
purchase matters. A customer who bought before its prospecto converts nothing: its first purchase was the new
customer, back then. The history starts at the first loaded document, so a customer whose purchases all predate it
looks new."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Iterable

from sqlalchemy import and_, case, func, not_, or_, select, tuple_
from sqlalchemy.orm import Session

from app.models.commercial_transaction import CommercialTransaction
from app.models.crm_clasificacion import CIERRES, CrmClasificacion
from app.models.usuario import Usuario
from app.models.venta_fuera_pdf import VentaFueraOperacion
from app.models.whatsapp import WhatsappChat, WhatsappPhone
from app.services.ml_daily_metrics.fuera import CONSUMIDOR_FINAL, NOTA_CREDITO
from app.services.whatsapp_accesos import oculto_familiar

PROSPECTO = "prospecto_nuevo"
DIAS_SEGUIMIENTO = 90  # owner L6: a prospecto lapses after 90 days without the seller's follow-up

OP = VentaFueraOperacion


@dataclass(frozen=True)
class PrimeraCompra:
    cust_id: int
    fecha: date
    usuario_id: int | None  # the seller on the first invoice, None when it links to no user
    conversion: bool


def _compras():
    """Por fuera documents that are a purchase of an identified customer."""
    return and_(
        OP.tipo != NOTA_CREDITO,
        OP.cliente_codigo.isnot(None),
        func.upper(func.trim(OP.cliente)).notlike(f"{CONSUMIDOR_FINAL}%"),
    )


def _primeras(db: Session, desde: date, hasta: date) -> dict[str, date]:
    """Customer code -> day of its first purchase, for the customers whose first purchase falls in the range."""
    primera = func.min(OP.fecha)
    filas = db.execute(
        select(OP.cliente_codigo, primera)
        .where(_compras())
        .group_by(OP.cliente_codigo)
        .having(primera.between(desde, hasta))
    )
    return {codigo: fecha for codigo, fecha in filas}


def _vendedores(db: Session, primeras: dict[str, date]) -> dict[str, int]:
    """Customer code -> GBP `sm_id` on its first-day invoice (a sale of Pricing has no GBP header: its own); the oldest
    loaded document (lowest id) decides when the day has several."""
    filas = db.execute(
        select(OP.cliente_codigo, case((OP.ct_transaction.is_(None), OP.sm_id), else_=CommercialTransaction.sm_id))
        .outerjoin(CommercialTransaction, CommercialTransaction.ct_transaction == OP.ct_transaction)
        .where(_compras(), tuple_(OP.cliente_codigo, OP.fecha).in_(list(primeras.items())))
        .order_by(OP.cliente_codigo, OP.id)
    )
    vendedores: dict[str, int] = {}
    for codigo, sm_id in filas:
        if sm_id is not None:
            vendedores.setdefault(codigo, sm_id)
    return vendedores


def _usuarios(db: Session, sm_ids: Iterable[int]) -> dict[int, int]:
    """GBP `sm_id` -> its Pricing user (the active one first, then the oldest, if several share it)."""
    ids = sorted(set(sm_ids))
    if not ids:
        return {}
    filas = db.execute(
        select(Usuario.sm_id, Usuario.id).where(Usuario.sm_id.in_(ids)).order_by(Usuario.activo.desc(), Usuario.id)
    )
    usuarios: dict[int, int] = {}
    for sm_id, usuario_id in filas:
        usuarios.setdefault(sm_id, usuario_id)
    return usuarios


def _convierte(clases: list[tuple[date, str]], compra: date) -> bool:
    """Whether a prospecto of the customer was still live on its first purchase: a prospecto on or before it and a
    follow-up within the DIAS_SEGUIMIENTO days before it."""
    previas = [(fecha, tipo) for fecha, tipo in clases if fecha <= compra]
    if not any(tipo == PROSPECTO for _, tipo in previas):
        return False
    return max(fecha for fecha, _ in previas) >= compra - timedelta(days=DIAS_SEGUIMIENTO)


def primeras_compras(db: Session, desde: date, hasta: date) -> list[PrimeraCompra]:
    """The customers whose first purchase falls between `desde` and `hasta`, each with its seller and whether it
    converted a prospecto. A fixed number of queries, whatever the number of customers or sellers."""
    primeras = {codigo: fecha for codigo, fecha in _primeras(db, desde, hasta).items() if codigo.strip().isdigit()}
    if not primeras:
        return []
    vendedores = _vendedores(db, primeras)
    usuarios = _usuarios(db, vendedores.values())
    cust_ids = {codigo: int(codigo) for codigo in primeras}
    clases: dict[int, list[tuple[date, str]]] = {}
    for cust_id, fecha, tipo in db.execute(
        select(CrmClasificacion.cust_id, CrmClasificacion.fecha, CrmClasificacion.tipo)
        .outerjoin(WhatsappChat, WhatsappChat.id == CrmClasificacion.whatsapp_chat_id)
        .outerjoin(WhatsappPhone, WhatsappPhone.id == WhatsappChat.phone_id)
        .where(
            CrmClasificacion.cust_id.in_(sorted(cust_ids.values())),
            CrmClasificacion.tipo.notin_(CIERRES),
            CrmClasificacion.fecha <= hasta,
            # A chat now familiar is nobody's item any more (same invariant as the day's counters): its class neither
            # opens nor follows up a prospecto.
            or_(CrmClasificacion.whatsapp_chat_id.is_(None), not_(oculto_familiar(None))),
        )
    ):
        clases.setdefault(cust_id, []).append((fecha, tipo))
    return [
        PrimeraCompra(
            cust_id=cust_ids[codigo],
            fecha=fecha,
            usuario_id=usuarios.get(vendedores[codigo]) if codigo in vendedores else None,
            conversion=_convierte(clases.get(cust_ids[codigo], []), fecha),
        )
        for codigo, fecha in sorted(primeras.items())
    ]


def conteo(compras: Iterable[PrimeraCompra]) -> tuple[Counter[tuple[int, date]], Counter[tuple[int, date]]]:
    """New customers and conversions per (seller, day); first purchases that link to no user count for nobody."""
    nuevos: Counter[tuple[int, date]] = Counter()
    conversiones: Counter[tuple[int, date]] = Counter()
    for compra in compras:
        if compra.usuario_id is None:
            continue
        nuevos[(compra.usuario_id, compra.fecha)] += 1
        conversiones[(compra.usuario_id, compra.fecha)] += int(compra.conversion)
    return nuevos, conversiones
