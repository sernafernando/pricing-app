"""Notification subscriptions: which notification tipos a user receives (owner L47/L48).

- With ``notificaciones.ver`` (the module's own permission) a user sees his own subscriptions (read-only without
  another permission).
- ``notificaciones.gestionar_propias``: change only your own.
- ``notificaciones.gestionar``: see and change anyone's.

A change is enforced here; the read-only screen only mirrors it.
"""

from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permiso
from app.core.database import get_db
from app.core.sse import sse_publish
from app.models.usuario import Usuario
from app.services.notificacion_suscripciones import (
    PERMISO_GESTIONAR,
    PERMISO_GESTIONAR_PROPIAS,
    TIPOS,
    estado_suscripciones,
    guardar_suscripcion,
)
from app.services.permisos_modulos import PERMISO_NOTIFICACIONES
from app.services.permisos_service import PermisosService

router = APIRouter()


class SuscripcionTipo(BaseModel):
    tipo: str
    label: str
    familia: str
    por_defecto: Optional[bool]
    override: Optional[bool]
    recibe: Optional[bool]


class SuscripcionesUsuario(BaseModel):
    usuario_id: int
    usuario_nombre: str
    puede_editar: bool
    tipos: List[SuscripcionTipo]


class SuscripcionCambio(BaseModel):
    tipo: str
    recibir: Optional[bool]  # None resets the user to what he gets by default


class SuscripcionCambioResultado(BaseModel):
    suscripciones: SuscripcionesUsuario
    marcadas_leidas: int


def _respuesta(db: Session, usuario: Usuario, puede_editar: bool) -> SuscripcionesUsuario:
    return SuscripcionesUsuario(
        usuario_id=usuario.id,
        usuario_nombre=usuario.nombre or usuario.username,
        puede_editar=puede_editar,
        tipos=[SuscripcionTipo(**vars(e)) for e in estado_suscripciones(db, usuario)],
    )


def _puede_editar_propias(db: Session, user: Usuario) -> bool:
    return PermisosService(db).tiene_algun_permiso(user, [PERMISO_GESTIONAR_PROPIAS, PERMISO_GESTIONAR])


def _exigir_gestionar(db: Session, user: Usuario) -> None:
    if not PermisosService(db).tiene_permiso(user, PERMISO_GESTIONAR):
        raise HTTPException(403, f"Requiere el permiso {PERMISO_GESTIONAR}")


def _usuario_o_404(db: Session, usuario_id: int) -> Usuario:
    usuario = db.get(Usuario, usuario_id)
    if usuario is None:
        raise HTTPException(404, "Usuario no encontrado")
    return usuario


async def _guardar(db: Session, usuario: Usuario, cambio: SuscripcionCambio, actor: Usuario) -> int:
    if cambio.tipo not in TIPOS:
        raise HTTPException(422, f"Tipo de notificación desconocido: {cambio.tipo}")
    marcadas = guardar_suscripcion(db, usuario=usuario, tipo=cambio.tipo, recibir=cambio.recibir, actor=actor)
    db.commit()
    await sse_publish("notificaciones:updated", {"hint": "reload"})
    return marcadas


@router.get(
    "/notificaciones/suscripciones/me",
    response_model=SuscripcionesUsuario,
    # Your own subscriptions belong to the Notificaciones module; the Admin panel ones below do not.
    dependencies=[Depends(require_permiso(PERMISO_NOTIFICACIONES))],
)
def mis_suscripciones(
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> SuscripcionesUsuario:
    """Every notification tipo with what the current user receives; ``puede_editar`` says whether he may change it."""
    return _respuesta(db, current_user, _puede_editar_propias(db, current_user))


@router.put(
    "/notificaciones/suscripciones/me",
    response_model=SuscripcionCambioResultado,
    # Your own subscriptions belong to the Notificaciones module; the Admin panel ones below do not.
    dependencies=[Depends(require_permiso(PERMISO_NOTIFICACIONES))],
)
async def cambiar_mis_suscripciones(
    cambio: SuscripcionCambio,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> SuscripcionCambioResultado:
    """Mute or unmute one tipo for the current user. Needs gestionar_propias or gestionar; muting marks his unread rows of it read."""
    if not _puede_editar_propias(db, current_user):
        raise HTTPException(403, f"Requiere el permiso {PERMISO_GESTIONAR_PROPIAS}")
    marcadas = await _guardar(db, current_user, cambio, current_user)
    return SuscripcionCambioResultado(suscripciones=_respuesta(db, current_user, True), marcadas_leidas=marcadas)


@router.get("/notificaciones/suscripciones/usuarios/{usuario_id}", response_model=SuscripcionesUsuario)
def suscripciones_de_usuario(
    usuario_id: int,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> SuscripcionesUsuario:
    """Any user's subscriptions, for the admin users screen. Needs notificaciones.gestionar."""
    _exigir_gestionar(db, current_user)
    return _respuesta(db, _usuario_o_404(db, usuario_id), True)


@router.put("/notificaciones/suscripciones/usuarios/{usuario_id}", response_model=SuscripcionCambioResultado)
async def cambiar_suscripciones_de_usuario(
    usuario_id: int,
    cambio: SuscripcionCambio,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> SuscripcionCambioResultado:
    """Mute or unmute one tipo for any user. Needs notificaciones.gestionar."""
    _exigir_gestionar(db, current_user)
    usuario = _usuario_o_404(db, usuario_id)
    marcadas = await _guardar(db, usuario, cambio, current_user)
    return SuscripcionCambioResultado(suscripciones=_respuesta(db, usuario, True), marcadas_leidas=marcadas)
