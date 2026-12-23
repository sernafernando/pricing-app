"""Each Pricing user's own Odoo API key, encrypted at rest (handoffs/odoo-calendario-tareas-estudio.md §3; owner L4:
every user acts in Odoo under his own identity).

`key_cifrada` is a Fernet token (`app.core.secretos.cifrador_odoo`); no plaintext, hash or prefix of the key is stored
anywhere else. Only `app.services.odoo.credenciales` decrypts it, right before a call. No schema exposes this model's
key, and its repr leaves the key out.
"""

from sqlalchemy import Column, DateTime, ForeignKey, Integer, LargeBinary, SmallInteger, String, UniqueConstraint
from sqlalchemy.sql import func

from app.core.database import Base


class OdooCredencial(Base):
    """One row per Pricing user with an Odoo twin. `revocada_el` set (and `key_cifrada` erased) when revoked."""

    __tablename__ = "odoo_credenciales"

    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), primary_key=True)
    odoo_user_id = Column(Integer, nullable=False)
    # The twin's res.partner (attendees, "my tasks"), cached when the key is issued.
    odoo_partner_id = Column(Integer, nullable=True)
    key_cifrada = Column(LargeBinary, nullable=True)
    emitida_el = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    vence_el = Column(DateTime(timezone=True), nullable=True)
    revocada_el = Column(DateTime(timezone=True), nullable=True)
    version_cifrado = Column(SmallInteger, nullable=False, server_default="1")
    # When the person last opened the calendar icon's panel: invitations received after it are "new" (NULL = never).
    calendario_visto_el = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (UniqueConstraint("odoo_user_id", name="uq_odoo_credenciales_odoo_user_id"),)

    def __repr__(self) -> str:
        return (
            f"<OdooCredencial(usuario_id={self.usuario_id}, odoo_user_id={self.odoo_user_id}, "
            f"odoo_partner_id={self.odoo_partner_id}, vence_el={self.vence_el}, revocada_el={self.revocada_el})>"
        )


class OdooSyncPendiente(Base):
    """A Pricing user whose Odoo twin must be brought in line (create, re-key, disable): the `odoo_sync_usuario` queue.

    No FK to `usuarios`: a deleted user still needs his twin disabled. One row per user; enqueuing again resets the
    attempts. `proximo_intento_el` is the backoff.
    """

    __tablename__ = "odoo_sync_pendientes"

    usuario_id = Column(Integer, primary_key=True)
    encolado_el = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    proximo_intento_el = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), index=True)
    intentos = Column(SmallInteger, nullable=False, server_default="0")
    ultimo_error = Column(String(300), nullable=True)
