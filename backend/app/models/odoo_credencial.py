"""Each Pricing user's own Odoo API key, encrypted at rest (handoffs/odoo-calendario-tareas-estudio.md §3; owner L4:
every user acts in Odoo under his own identity).

`key_cifrada` is a Fernet token (`app.core.secretos.cifrador_odoo`); no plaintext, hash or prefix of the key is stored
anywhere else. Only `app.services.odoo.credenciales` decrypts it, right before a call. No schema exposes this model's
key, and its repr leaves the key out.
"""

from sqlalchemy import Column, DateTime, ForeignKey, Integer, LargeBinary, SmallInteger, UniqueConstraint
from sqlalchemy.sql import func

from app.core.database import Base


class OdooCredencial(Base):
    """One row per Pricing user with an Odoo twin. `revocada_el` set (and `key_cifrada` erased) when revoked."""

    __tablename__ = "odoo_credenciales"

    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), primary_key=True)
    odoo_user_id = Column(Integer, nullable=False)
    key_cifrada = Column(LargeBinary, nullable=True)
    emitida_el = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    vence_el = Column(DateTime(timezone=True), nullable=True)
    revocada_el = Column(DateTime(timezone=True), nullable=True)
    version_cifrado = Column(SmallInteger, nullable=False, server_default="1")

    __table_args__ = (UniqueConstraint("odoo_user_id", name="uq_odoo_credenciales_odoo_user_id"),)

    def __repr__(self) -> str:
        return (
            f"<OdooCredencial(usuario_id={self.usuario_id}, odoo_user_id={self.odoo_user_id}, "
            f"vence_el={self.vence_el}, revocada_el={self.revocada_el})>"
        )
