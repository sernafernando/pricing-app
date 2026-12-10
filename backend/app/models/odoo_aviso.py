"""State of the Odoo bell notices (study §9, P8): what the 5-minute job saw last time for each user, and which
notices it already sent. No Odoo data beyond record ids, stage ids and dates is kept.
"""

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.sql import func

from app.core.database import Base


class OdooAvisoUsuario(Base):
    """A user the job has already read once; `revisado_el` is their last check. No row = first run. A change read
    that hit the limit leaves a cursor (the second of its last change and an id) where the next run continues."""

    __tablename__ = "odoo_avisos_usuarios"

    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), primary_key=True)
    revisado_el = Column(DateTime(timezone=True), nullable=False)
    tareas_cursor_el = Column(DateTime(timezone=True), nullable=True)
    tareas_cursor_id = Column(Integer, nullable=True)
    eventos_cursor_el = Column(DateTime(timezone=True), nullable=True)
    eventos_cursor_id = Column(Integer, nullable=True)


class OdooAvisoRegistro(Base):
    """The per-user snapshot: a row means the user was assigned to the task (`modelo` "tarea", with its last seen
    stage) or attends the event (`modelo` "evento", with its end, to forget it once it is over)."""

    __tablename__ = "odoo_avisos_registros"

    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), primary_key=True)
    modelo = Column(String(10), primary_key=True)
    registro_id = Column(Integer, primary_key=True)
    etapa_id = Column(Integer, nullable=True)
    fin = Column(DateTime(timezone=True), nullable=True)


class OdooAvisoEnviado(Base):
    """Dedupe: one row per notice sent to a user (`codigo` like "tarea_asignada:9"). Pruned after 30 days."""

    __tablename__ = "odoo_avisos_enviados"

    id = Column(Integer, primary_key=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False)
    codigo = Column(String(120), nullable=False)
    creado_el = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), index=True)

    __table_args__ = (UniqueConstraint("usuario_id", "codigo", name="uq_odoo_avisos_enviados_usuario_codigo"),)
