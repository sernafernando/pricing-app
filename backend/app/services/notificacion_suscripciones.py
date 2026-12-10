"""Notification subscriptions: which notification tipos each user receives.

Owner L47/L48: a manager of the notifications each user receives, behind a special permission so
nobody drops one they must keep.

- Only overrides are stored (``notificacion_suscripciones``). No row = the creator's own rule.
- ``recibir=False`` mutes a tipo for a user: the creators skip him (filter at creation time, so a
  muted tipo never reaches the bell, the banners or the counts).
- ``recibir=True`` adds the user to the fan-out of a tipo even without its permission.
- ``notificaciones.gestionar_propias`` lets a user change his own rows; ``notificaciones.gestionar``
  anyone's. Without either a user only sees his subscriptions.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final, Optional, Sequence

from sqlalchemy.orm import Session

from app.models.notificacion import Notificacion
from app.models.notificacion_suscripcion import NotificacionSuscripcion
from app.models.usuario import Usuario

PERMISO_GESTIONAR_PROPIAS: Final[str] = "notificaciones.gestionar_propias"
PERMISO_GESTIONAR: Final[str] = "notificaciones.gestionar"


@dataclass(frozen=True)
class TipoNotificacion:
    """A notification tipo users can subscribe to.

    ``permisos``: the permissions its creator fans out to (OR); empty when the creator targets one
    user itself (e.g. the pedido's responsable), so there is no "receives by default" to show.
    """

    tipo: str
    label: str
    familia: str
    permisos: tuple[str, ...] = ()


CATALOGO: Final[tuple[TipoNotificacion, ...]] = (
    TipoNotificacion(
        "compras.factura_cargada",
        "Factura cargada en un pedido de compra",
        "compras",
        ("administracion.ver_alertas_factura",),
    ),
    TipoNotificacion(
        "compras.pedido_monto_difiere_factura",
        "Monto del pedido distinto de la factura",
        "compras",
        ("administracion.gestionar_ordenes_compra", "administracion.ver_cuentas_corrientes"),
    ),
    TipoNotificacion(
        "compras.nc_monto_difiere_factura",
        "Monto de la NC distinto de la factura",
        "compras",
        ("administracion.gestionar_ordenes_compra", "administracion.ver_cuentas_corrientes"),
    ),
    TipoNotificacion("compras.faltantes", "Faltantes en un pedido a cargo", "compras"),
    TipoNotificacion(
        "compras.faltantes_resuelto",
        "Faltantes resueltos",
        "compras",
        ("deposito.recibir_mercaderia",),
    ),
    TipoNotificacion(
        "cc_reconciliacion_divergencia",
        "Divergencia en la conciliación de cuenta corriente",
        "otras",
        ("administracion.gestionar_ordenes_compra", "administracion.ver_cuentas_corrientes"),
    ),
    TipoNotificacion(
        "compras_catalogo_vacio",
        "Catálogo de compras vacío",
        "otras",
        ("administracion.gestionar_ordenes_compra",),
    ),
    TipoNotificacion(
        "markup_bajo",
        "Venta con markup bajo",
        "markup",
        ("reportes.recibir_notificaciones_markup",),
    ),
    TipoNotificacion(
        "tickets.vikunja_sync_error",
        "Error de sincronización con Vikunja",
        "tecnicas",
        ("tickets.gestionar",),
    ),
    TipoNotificacion(
        "odoo.sync_error",
        "Error de sincronización de un usuario con Odoo",
        "tecnicas",
        ("usuarios.gestionar_odoo",),
    ),
    TipoNotificacion(
        "odoo.reconcile_drift",
        "Diferencias entre usuarios de Pricing y Odoo",
        "tecnicas",
        ("usuarios.gestionar_odoo",),
    ),
)

TIPOS: Final[dict[str, TipoNotificacion]] = {t.tipo: t for t in CATALOGO}


def _overrides(session: Session, tipo: str) -> dict[int, bool]:
    rows = session.query(NotificacionSuscripcion).filter(NotificacionSuscripcion.tipo == tipo).all()
    return {int(r.user_id): bool(r.recibir) for r in rows}


def aplicar_suscripciones(session: Session, tipo: str, destinatarios: Sequence[Usuario]) -> list[Usuario]:
    """Recipients of a fan-out after the subscriptions of ``tipo``.

    Drops users who muted it and appends active users who opted in (sorted by id), keeping the
    original order otherwise. With no rows for ``tipo`` it returns the same users.
    """
    overrides = _overrides(session, tipo)
    if not overrides:
        return list(destinatarios)
    resultado = [u for u in destinatarios if overrides.get(int(u.id), True)]
    presentes = {int(u.id) for u in resultado}
    extra_ids = sorted(uid for uid, recibir in overrides.items() if recibir and uid not in presentes)
    if extra_ids:
        extras = (
            session.query(Usuario)
            .filter(Usuario.id.in_(extra_ids), Usuario.activo.is_(True))
            .order_by(Usuario.id)
            .all()
        )
        resultado.extend(extras)
    return resultado


def esta_silenciada(session: Session, user_id: int, tipo: str) -> bool:
    """Whether ``user_id`` muted ``tipo`` (for creators that target one user)."""
    row = session.get(NotificacionSuscripcion, (user_id, tipo))
    return row is not None and row.recibir is False


@dataclass(frozen=True)
class EstadoSuscripcion:
    tipo: str
    label: str
    familia: str
    por_defecto: Optional[bool]  # None: the creator targets the user itself
    override: Optional[bool]
    recibe: Optional[bool]  # None: depends on the event (e.g. being the pedido's responsable)


def estado_suscripciones(session: Session, usuario: Usuario) -> list[EstadoSuscripcion]:
    """Every catalog tipo with what ``usuario`` receives by default, his override and the result."""
    from app.services.permisos_service import PermisosService  # noqa: PLC0415

    svc = PermisosService(session)
    rows = session.query(NotificacionSuscripcion).filter(NotificacionSuscripcion.user_id == usuario.id).all()
    overrides = {r.tipo: bool(r.recibir) for r in rows}
    estados: list[EstadoSuscripcion] = []
    for t in CATALOGO:
        por_defecto = svc.tiene_algun_permiso(usuario, list(t.permisos)) if t.permisos else None
        override = overrides.get(t.tipo)
        if override is not None:
            recibe: Optional[bool] = override if t.permisos or override is False else None
        else:
            recibe = por_defecto
        estados.append(EstadoSuscripcion(t.tipo, t.label, t.familia, por_defecto, override, recibe))
    return estados


def guardar_suscripcion(
    session: Session,
    *,
    usuario: Usuario,
    tipo: str,
    recibir: Optional[bool],
    actor: Usuario,
) -> int:
    """Set (``True``/``False``) or reset (``None``) one override. Does not commit.

    Only overrides are stored: a value equal to what the user gets by default (or ``True`` on a tipo
    whose creator targets the user itself) removes the row instead. Muting marks the user's unread
    notifications of the tipo as read (they stop showing as banners) and returns how many it marked, also
    when no row is stored because he does not get the tipo by default (old rows from before he lost it).
    """
    if tipo not in TIPOS:
        raise ValueError(f"Unknown notification tipo: {tipo}")
    silenciar = recibir is False
    if recibir is not None:
        from app.services.permisos_service import PermisosService  # noqa: PLC0415

        permisos = TIPOS[tipo].permisos
        por_defecto = PermisosService(session).tiene_algun_permiso(usuario, list(permisos)) if permisos else True
        if recibir == por_defecto:
            recibir = None
    row = session.get(NotificacionSuscripcion, (usuario.id, tipo))
    if recibir is None:
        if row is not None:
            session.delete(row)
    else:
        if row is None:
            row = NotificacionSuscripcion(user_id=usuario.id, tipo=tipo)
            session.add(row)
        row.recibir = recibir
        row.actualizado_por_id = actor.id
        row.updated_at = datetime.now(UTC)
    if not silenciar:
        return 0
    return (
        session.query(Notificacion)
        .filter(Notificacion.user_id == usuario.id, Notificacion.tipo == tipo, Notificacion.leida.is_(False))
        .update({Notificacion.leida: True, Notificacion.fecha_lectura: datetime.now(UTC)}, synchronize_session=False)
    )
