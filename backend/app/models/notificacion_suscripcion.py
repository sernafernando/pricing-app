from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String
from sqlalchemy.sql import func

from app.core.database import Base


class NotificacionSuscripcion(Base):
    """Per user x notification tipo override of who receives what.

    Only overrides are stored: no row means the user gets exactly what he got before
    (the creator's own recipient rule). ``recibir=False`` mutes the tipo for the user;
    ``recibir=True`` adds the user to permission fan-outs even without the permission.
    """

    __tablename__ = "notificacion_suscripciones"

    user_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), primary_key=True)
    tipo = Column(String(50), primary_key=True, index=True)
    recibir = Column(Boolean, nullable=False)
    actualizado_por_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    def __repr__(self) -> str:
        return f"<NotificacionSuscripcion user={self.user_id} tipo={self.tipo} recibir={self.recibir}>"
