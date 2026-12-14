"""Company mailboxes on Ferozo (handoffs/mail-imap-plan.md §3), loaded only by `mail.administrar` (the owner).

`password_cifrada` is a Fernet token (`app.core.secretos.cifrador_mail`): no plaintext, hash or prefix of the password
is stored anywhere else, no schema exposes it and the repr leaves it out. Only `app.services.mail` decrypts it, right
before logging into IMAP or SMTP.

A mailbox is seen by the users and roles in `mail_buzon_asignaciones` (one of the two per row).
"""

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    text,
)
from sqlalchemy.sql import func

from app.core.database import Base


class MailBuzon(Base):
    __tablename__ = "mail_buzones"

    id = Column(Integer, primary_key=True)
    direccion = Column(String(255), nullable=False, unique=True)  # lower-cased
    nombre = Column(String(100), nullable=False)
    imap_host = Column(String(255), nullable=False)
    imap_puerto = Column(Integer, nullable=False)
    smtp_host = Column(String(255), nullable=False)
    smtp_puerto = Column(Integer, nullable=False)
    usuario = Column(String(255), nullable=False)
    password_cifrada = Column(LargeBinary, nullable=False)
    # The Sent folder as the server names it (special-use \Sent), found by "Probar conexión".
    carpeta_enviados = Column(String(255), nullable=True)
    activo = Column(Boolean, nullable=False, server_default=text("true"))
    ultimo_error = Column(String(500), nullable=True)
    creado_por = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    creado_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    actualizado_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    def __repr__(self) -> str:
        return f"<MailBuzon(id={self.id}, direccion={self.direccion!r}, activo={self.activo})>"


class MailBuzonAsignacion(Base):
    __tablename__ = "mail_buzon_asignaciones"

    id = Column(Integer, primary_key=True)
    buzon_id = Column(Integer, ForeignKey("mail_buzones.id", ondelete="CASCADE"), nullable=False, index=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=True, index=True)
    rol_id = Column(Integer, ForeignKey("roles.id", ondelete="CASCADE"), nullable=True, index=True)

    __table_args__ = (
        CheckConstraint("(usuario_id IS NULL) <> (rol_id IS NULL)", name="ck_mail_buzon_asignaciones_uno"),
        Index(
            "uq_mail_buzon_asignaciones_usuario",
            "buzon_id",
            "usuario_id",
            unique=True,
            postgresql_where=text("usuario_id IS NOT NULL"),
            sqlite_where=text("usuario_id IS NOT NULL"),
        ),
        Index(
            "uq_mail_buzon_asignaciones_rol",
            "buzon_id",
            "rol_id",
            unique=True,
            postgresql_where=text("rol_id IS NOT NULL"),
            sqlite_where=text("rol_id IS NOT NULL"),
        ),
    )
