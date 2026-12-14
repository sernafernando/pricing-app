"""`NotificacionService.crear_notificacion` commits by default; `commit=False` leaves the row in the caller's
transaction (the Odoo notices job commits a user's whole run once)."""

from __future__ import annotations

from app.models.notificacion import Notificacion
from app.services.notificacion_service import NotificacionService


def _filas(db, usuario_id: int) -> list[str]:
    return [n.mensaje for n in db.query(Notificacion).filter_by(user_id=usuario_id)]


def test_by_default_the_notification_is_committed(db, active_user):
    usuario_id = active_user.id
    creada = NotificacionService(db).crear_notificacion(user_id=usuario_id, tipo="x.prueba", mensaje="hola")

    db.rollback()

    assert creada is not None
    assert _filas(db, usuario_id) == ["hola"]


def test_without_commit_it_is_flushed_and_the_caller_decides(db, active_user):
    usuario_id = active_user.id
    creada = NotificacionService(db).crear_notificacion(
        user_id=usuario_id, tipo="x.prueba", mensaje="hola", commit=False
    )

    assert creada is not None and creada.id is not None
    db.rollback()
    assert _filas(db, usuario_id) == []
