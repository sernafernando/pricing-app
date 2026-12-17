"""Mail signatures (handoffs/mail-firmas-tarea.md): one per user (S2) or per mailbox (S3), never both.

`contenido` is the signature's text cell, already sanitized (`app.services.mail.firmas.limpiar`); the mail wraps it with
the logo in an email-safe table (`firmas.componer`). `cargo` and `telefono` are what the template was prefilled with
(S8, S9), kept so the form shows them again.
"""

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.sql import func

from app.core.database import Base


class MailFirma(Base):
    __tablename__ = "mail_firmas"

    id = Column(Integer, primary_key=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=True)
    buzon_id = Column(Integer, ForeignKey("mail_buzones.id", ondelete="CASCADE"), nullable=True)
    logo_url = Column(String(500), nullable=True)  # https only; None = no logo
    contenido = Column(Text, nullable=False)
    cargo = Column(String(100), nullable=True)
    telefono = Column(String(50), nullable=True)
    actualizado_por = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    actualizado_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint("(usuario_id IS NULL) <> (buzon_id IS NULL)", name="ck_mail_firmas_duenio"),
        UniqueConstraint("usuario_id", name="uq_mail_firmas_usuario_id"),
        UniqueConstraint("buzon_id", name="uq_mail_firmas_buzon_id"),
    )

    def __repr__(self) -> str:
        return f"<MailFirma(id={self.id}, usuario_id={self.usuario_id}, buzon_id={self.buzon_id})>"
