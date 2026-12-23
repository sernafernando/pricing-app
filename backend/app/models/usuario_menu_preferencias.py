"""Personal sidebar menu of each user (ODD menu-personal S1-S5).

`UsuarioMenuPreferencias`: one row per user with the sidebar entries the user hid (`ocultos`, the entries' paths,
query included) and the page chosen as home (`inicio`, NULL = the first permitted page). Nothing here grants or
removes access: hiding only shortens the sidebar, and the frontend ignores a home the user can no longer open.
No row = the defaults (everything visible, no chosen home).
"""

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, func
from sqlalchemy.dialects.postgresql import JSONB

from app.core.database import Base


class UsuarioMenuPreferencias(Base):
    """The hidden sidebar entries and the chosen home page of one user."""

    __tablename__ = "usuario_menu_preferencias"

    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), primary_key=True)
    ocultos = Column(JSONB, nullable=False, default=list)  # the migration also defaults it to [] in the database
    inicio = Column(String(255), nullable=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
