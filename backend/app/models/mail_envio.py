"""Mail E5 (handoffs/mail-imap-plan.md §3): drafts kept in Pricing (from the inbox or a user's MCP) and the record of
every mail sent from Pricing. A sent mail itself is read back from the server's Sent folder by `mail.sync`."""

from sqlalchemy import JSON, BigInteger, Column, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.sql import func

from app.core.database import Base


class MailBorrador(Base):
    __tablename__ = "mail_borradores"

    id = Column(Integer, primary_key=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False, index=True)
    buzon_id = Column(Integer, ForeignKey("mail_buzones.id", ondelete="CASCADE"), nullable=False)
    en_respuesta_a = Column(
        BigInteger().with_variant(Integer, "sqlite"), ForeignKey("mail_mensajes.id", ondelete="SET NULL"), nullable=True
    )
    para = Column(JSON, nullable=False, default=list)
    cc = Column(JSON, nullable=False, default=list)
    bcc = Column(JSON, nullable=True)  # hidden recipients (CCO)
    asunto = Column(String(998), nullable=True)
    cuerpo = Column(Text, nullable=True)
    # The signature the mail goes out with, `{logo_url, contenido}` (already sanitized), or None for none.
    firma = Column(JSON, nullable=True)
    origen = Column(String(8), nullable=False, default="ui")  # ui | mcp
    creado_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    actualizado_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class MailEnvio(Base):
    __tablename__ = "mail_envios"

    id = Column(Integer, primary_key=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True, index=True)
    buzon_id = Column(Integer, ForeignKey("mail_buzones.id", ondelete="CASCADE"), nullable=False, index=True)
    en_respuesta_a = Column(
        BigInteger().with_variant(Integer, "sqlite"), ForeignKey("mail_mensajes.id", ondelete="SET NULL"), nullable=True
    )
    message_id = Column(String(255), nullable=True)
    para = Column(JSON, nullable=False, default=list)
    cc = Column(JSON, nullable=False, default=list)
    bcc = Column(JSON, nullable=True)  # hidden recipients (CCO)
    asunto = Column(String(998), nullable=True)
    origen = Column(String(8), nullable=False, default="ui")
    resultado = Column(String(16), nullable=False)  # ok | error
    error = Column(String(500), nullable=True)
    copia_en_enviados = Column(String(8), nullable=True)  # si | no (the IMAP APPEND)
    enviado_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
