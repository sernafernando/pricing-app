"""Unread WhatsApp messages per Pricing user (owner 23/12): what each user has seen of each chat. It lives only here:
WhatsApp is never told, so the customer gets no read receipt from it."""

from sqlalchemy import BigInteger, Boolean, Column, DateTime, ForeignKey, Integer, func

from app.core.database import Base


class WhatsappUnreadStart(Base):
    """From when the user's messages count: the deploy, or for a later user the first time they opened the inbox. Only
    what customers wrote after it can be unread, so everybody starts at 0."""

    __tablename__ = "whatsapp_unread_starts"

    user_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), primary_key=True)
    started_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class WhatsappChatRead(Base):
    """How far the user has seen a chat (no row = nothing yet), and whether they marked it as unread by hand."""

    __tablename__ = "whatsapp_chat_reads"

    user_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), primary_key=True)
    chat_id = Column(BigInteger, ForeignKey("whatsapp_chats.id", ondelete="CASCADE"), primary_key=True, index=True)
    last_read_message_id = Column(BigInteger, nullable=False, server_default="0", default=0)
    marked_unread = Column(Boolean, nullable=False, server_default="false", default=False)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
