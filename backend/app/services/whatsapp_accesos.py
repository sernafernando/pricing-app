"""Who reads which WhatsApp line (WAHA bandeja B1b; handoffs/waha-bandeja-plan.md section C).

Owner L-owner-0312-2: everyone reads and writes the shared line; each seller reads only his own line, unless a
customer's history is granted to someone else, read-only (e.g. vacations). L-owner-0312-4: a manager reads every line.

A user with `whatsapp.ver` reads a chat when:
- its line is shared (`whatsapp_phones.sm_id` NULL, e.g. Ventas_General), or
- its line is the user's own (`sm_id` = the user's GBP vendedor), or
- the user has `whatsapp.ver_todas_lineas` (read-only), or
- it is linked to a customer the user holds a live read-only grant for on that line (`whatsapp_accesos_cliente`).

Grants are given and revoked by the line's owner or by `whatsapp.config`, and are audited. Sending (B6) never follows
a grant nor `whatsapp.ver_todas_lineas`."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import List, Optional

from sqlalchemy import and_, exists, false, or_, select, true
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.auditoria import Auditoria, TipoAccion, de_entidad
from app.models.usuario import Usuario
from app.models.whatsapp import WhatsappAccesoCliente, WhatsappChat, WhatsappPhone
from app.services.cliente_contacto import ContactoError, cliente_existente
from app.services.permisos_service import verificar_permiso

A = WhatsappAccesoCliente
C = WhatsappChat
P = WhatsappPhone


@dataclass(frozen=True)
class Lector:
    """The user reading the inbox: id, GBP vendedor (`usuarios.sm_id`) and whether he reads every line."""

    usuario_id: int
    sm_id: Optional[int]
    todas_lineas: bool = False


def _vigente(ahora: datetime):
    return and_(A.revocado_at.is_(None), A.desde <= ahora, or_(A.hasta.is_(None), A.hasta > ahora))


def _linea_abierta(lector: Lector):
    """Lines the user reads whole: the shared ones and his own."""
    propia = P.sm_id == lector.sm_id if lector.sm_id else false()
    return or_(P.sm_id.is_(None), propia)


def visible(lector: Lector, ahora: Optional[datetime] = None):
    """SQL condition on a query joining chats (`C`) and their phone (`P`): the chats this user may read."""
    if lector.todas_lineas:
        return true()
    ahora = ahora or datetime.now(timezone.utc)
    concedido = exists().where(
        A.usuario_id == lector.usuario_id, A.cust_id == C.cust_id, A.phone_id == C.phone_id, _vigente(ahora)
    )
    return or_(_linea_abierta(lector), and_(C.cust_id.isnot(None), concedido))


def linea_visible(lector: Lector, ahora: Optional[datetime] = None):
    """SQL condition on `P`: the lines to show as tabs (read whole, or holding a live grant for this user)."""
    if lector.todas_lineas:
        return true()
    ahora = ahora or datetime.now(timezone.utc)
    concedido = exists().where(A.usuario_id == lector.usuario_id, A.phone_id == P.id, _vigente(ahora))
    return or_(_linea_abierta(lector), concedido)


@dataclass
class Acceso:
    id: int
    usuario_id: int
    usuario: Optional[str]
    cust_id: int
    phone_id: int
    linea: str
    motivo: Optional[str]
    otorgado_por: Optional[str]
    desde: datetime
    hasta: Optional[datetime]


def _puede_administrar(phone: WhatsappPhone, usuario: Usuario, es_config: bool) -> bool:
    return es_config or (phone.sm_id is not None and phone.sm_id == usuario.sm_id)


def listar(
    db: Session,
    usuario: Usuario,
    *,
    es_config: bool,
    cust_id: Optional[int] = None,
    acceso_id: Optional[int] = None,
    ahora: Optional[datetime] = None,
) -> List[Acceso]:
    """The live grants this user may see: all with `whatsapp.config`; else those on his own line and his own."""
    ahora = ahora or datetime.now(timezone.utc)
    Otorgado = Usuario.__table__.alias("otorgado")
    consulta = (
        select(A, P.label, Usuario.nombre, Otorgado.c.nombre)
        .join(P, P.id == A.phone_id)
        .join(Usuario, Usuario.id == A.usuario_id)
        .outerjoin(Otorgado, Otorgado.c.id == A.otorgado_por)
        .where(_vigente(ahora))
        .order_by(A.desde.desc(), A.id.desc())
    )
    if not es_config:
        propia = P.sm_id == usuario.sm_id if usuario.sm_id else false()
        consulta = consulta.where(or_(propia, A.usuario_id == usuario.id))
    if cust_id is not None:
        consulta = consulta.where(A.cust_id == cust_id)
    if acceso_id is not None:
        consulta = consulta.where(A.id == acceso_id)
    return [
        Acceso(a.id, a.usuario_id, nombre, a.cust_id, a.phone_id, linea, a.motivo, otorgante, a.desde, a.hasta)
        for a, linea, nombre, otorgante in db.execute(consulta).all()
    ]


def otorgar(
    db: Session,
    usuario: Usuario,
    *,
    es_config: bool,
    usuario_id: int,
    cust_id: int,
    phone_id: int,
    motivo: Optional[str],
    hasta: Optional[datetime],
    ahora: Optional[datetime] = None,
) -> WhatsappAccesoCliente:
    """Let `usuario_id` read customer `cust_id`'s chats on line `phone_id`, read-only, until `hasta` (None = until
    revoked). Only the line's owner or `whatsapp.config`. Audited; commits."""
    ahora = ahora or datetime.now(timezone.utc)
    phone = db.get(WhatsappPhone, phone_id)
    if phone is None:
        raise ContactoError("Línea no encontrada", status=404)
    if phone.sm_id is None:
        raise ContactoError("La línea compartida ya la leen todos: no hace falta dar acceso")
    if not _puede_administrar(phone, usuario, es_config):
        raise ContactoError("Solo el dueño de la línea o un administrador de WhatsApp puede dar acceso", status=403)
    destino = db.get(Usuario, usuario_id)
    if destino is None or not destino.activo:
        raise ContactoError("Usuario no encontrado", status=404)
    if not verificar_permiso(db, destino, "whatsapp.ver"):
        raise ContactoError("Ese usuario no tiene permiso para ver WhatsApp: el acceso no le serviría")
    cliente_existente(db, cust_id)
    if hasta is not None:
        if hasta.tzinfo is None:
            hasta = hasta.replace(tzinfo=timezone.utc)
        if hasta <= ahora:
            raise ContactoError("La fecha de fin tiene que ser futura")
    if db.scalar(
        select(A.id).where(A.usuario_id == usuario_id, A.cust_id == cust_id, A.phone_id == phone_id, _vigente(ahora))
    ):
        raise ContactoError("Ese usuario ya tiene acceso a ese cliente en esa línea", status=409)
    # An expired grant is closed now, so the new one is the only open row (unique while not revoked).
    for vencido in db.scalars(
        select(A).where(
            A.usuario_id == usuario_id, A.cust_id == cust_id, A.phone_id == phone_id, A.revocado_at.is_(None)
        )
    ):
        vencido.revocado_at = ahora
    motivo = (motivo or "").strip()[:200] or None
    acceso = A(
        usuario_id=usuario_id,
        cust_id=cust_id,
        phone_id=phone_id,
        motivo=motivo,
        otorgado_por=usuario.id,
        desde=ahora,
        hasta=hasta,
    )
    try:
        # A savepoint: a race (the same grant twice at once) undoes only this insert.
        with db.begin_nested():
            db.add(acceso)
    except IntegrityError as error:
        raise ContactoError("Ese usuario ya tiene acceso a ese cliente en esa línea", status=409) from error
    db.add(
        Auditoria(
            **de_entidad(TipoAccion.WHATSAPP_ACCESO_OTORGADO, cust_id),
            usuario_id=usuario.id,
            tipo_accion=TipoAccion.WHATSAPP_ACCESO_OTORGADO,
            valores_anteriores=None,
            valores_nuevos={
                "acceso_id": acceso.id,
                "usuario_id": usuario_id,
                "phone_id": phone_id,
                "hasta": hasta.isoformat() if hasta else None,
                "motivo": motivo,
            },
        )
    )
    db.commit()
    return acceso


def revocar(
    db: Session, usuario: Usuario, acceso_id: int, *, es_config: bool, ahora: Optional[datetime] = None
) -> None:
    """End a grant now. Only the line's owner or `whatsapp.config`. Audited; commits."""
    ahora = ahora or datetime.now(timezone.utc)
    acceso = db.get(A, acceso_id)
    if acceso is None:
        raise ContactoError("Acceso no encontrado", status=404)
    if not _puede_administrar(db.get(WhatsappPhone, acceso.phone_id), usuario, es_config):
        raise ContactoError(
            "Solo el dueño de la línea o un administrador de WhatsApp puede quitar el acceso", status=403
        )
    if acceso.revocado_at is not None:
        raise ContactoError("El acceso ya estaba quitado", status=409)
    acceso.revocado_at = ahora
    acceso.revocado_por = usuario.id
    db.add(
        Auditoria(
            **de_entidad(TipoAccion.WHATSAPP_ACCESO_REVOCADO, acceso.cust_id),
            usuario_id=usuario.id,
            tipo_accion=TipoAccion.WHATSAPP_ACCESO_REVOCADO,
            valores_anteriores={"acceso_id": acceso.id, "usuario_id": acceso.usuario_id, "phone_id": acceso.phone_id},
            valores_nuevos=None,
        )
    )
    db.commit()
