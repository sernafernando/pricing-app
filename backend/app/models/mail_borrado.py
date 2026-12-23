"""Mail bulk actions S4 (handoffs/mail-acciones-masivas-tarea.md): every mail deleted from Pricing, kept even after the
server's Trash is emptied and when the user or the mailbox is gone. Owner: "si puede escribir puede borrar, pero queda
un log con lo borrado"."""

from sqlalchemy import JSON, BigInteger, Column, DateTime, ForeignKey, Integer, String
from sqlalchemy.sql import func

from app.core.database import Base


class MailBorrado(Base):
    __tablename__ = "mail_borrados"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True, index=True)
    buzon_id = Column(Integer, ForeignKey("mail_buzones.id", ondelete="SET NULL"), nullable=True, index=True)
    buzon_direccion = Column(String(255), nullable=False)  # the mailbox, readable after it is deleted
    carpeta = Column(String(255), nullable=False)
    uidvalidity = Column(BigInteger, nullable=False)
    uid = Column(BigInteger, nullable=False)
    message_id = Column(String(255), nullable=True)
    de = Column(String(320), nullable=True)
    para = Column(JSON, nullable=False, default=list)
    cc = Column(JSON, nullable=False, default=list)
    bcc = Column(JSON, nullable=True)
    asunto = Column(String(998), nullable=True)
    fecha = Column(DateTime(timezone=True), nullable=True)  # the mail's own date
    destino = Column(String(270), nullable=False)  # "papelera:<folder>" | "expunge" (gone for good)
    # "pendiente" while the server acts (written before it), "confirmado" once Pricing removed the mail; a pending row
    # left by a failure after the server acted is settled by the next `mail.sync` pass.
    estado = Column(String(12), nullable=False, default="confirmado", server_default="confirmado")
    borrado_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), index=True)
