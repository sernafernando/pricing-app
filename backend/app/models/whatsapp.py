"""WhatsApp messages read from WAHA (handoffs/waha-etapa1-diseno.md, section a). Read-only toward WhatsApp."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB

from app.core.database import Base


class WhatsappPhone(Base):
    """One WAHA session = one phone. `sm_id` NULL = a shared phone (e.g. Ventas_General)."""

    __tablename__ = "whatsapp_phones"

    id = Column(Integer, primary_key=True)
    session = Column(String(100), nullable=False, unique=True)
    label = Column(String(100), nullable=False)
    sm_id = Column(Integer, nullable=True)
    active = Column(Boolean, nullable=False, server_default="true")
    reconciled_until = Column(DateTime(timezone=True), nullable=True)
    # An unfinished reconcile pass: where it stopped and the newest message it had seen (NULL = none running).
    pass_offset = Column(Integer, nullable=True)
    pass_newest = Column(DateTime(timezone=True), nullable=True)
    last_reconciled_at = Column(DateTime(timezone=True), nullable=True)
    webhook_last_at = Column(DateTime(timezone=True), nullable=True)
    status = Column(String(30), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class WhatsappChat(Base):
    """A conversation on one phone, keyed by the other side's phone (via WAHA's LID map) or by the group."""

    __tablename__ = "whatsapp_chats"

    id = Column(BigInteger, primary_key=True)
    phone_id = Column(Integer, ForeignKey("whatsapp_phones.id"), nullable=False)
    chat_key = Column(String(100), nullable=False)
    jid = Column(String(100), nullable=False)
    peer_phone = Column(String(20), nullable=True)
    contact_name = Column(String(255), nullable=True)  # WhatsApp contact name (saved or profile), for staff search
    is_group = Column(Boolean, nullable=False)
    last_message_at = Column(DateTime(timezone=True), nullable=True)
    last_inbound_at = Column(DateTime(timezone=True), nullable=True)
    last_outbound_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        UniqueConstraint("phone_id", "chat_key", name="uq_whatsapp_chats_phone_key"),
        Index("ix_whatsapp_chats_peer_phone", "peer_phone"),
    )


class WhatsappMessage(Base):
    """One message, stored once per WAHA id. Media: metadata only, the file is fetched on demand."""

    __tablename__ = "whatsapp_messages"

    id = Column(BigInteger, primary_key=True)
    waha_id = Column(String(255), nullable=False, unique=True)
    phone_id = Column(Integer, ForeignKey("whatsapp_phones.id"), nullable=False)
    chat_id = Column(BigInteger, ForeignKey("whatsapp_chats.id"), nullable=False)
    from_me = Column(Boolean, nullable=False)
    sender_jid = Column(String(100), nullable=True)
    ts = Column(DateTime(timezone=True), nullable=False)
    kind = Column(String(50), nullable=True)
    body = Column(Text, nullable=True)
    reply_to_waha_id = Column(String(255), nullable=True)
    ack = Column(SmallInteger, nullable=True)
    has_media = Column(Boolean, nullable=False, server_default="false")
    media_mimetype = Column(String(100), nullable=True)
    media_size = Column(BigInteger, nullable=True)
    edited_at = Column(DateTime(timezone=True), nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    edit_history = Column(JSONB, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        Index("ix_whatsapp_messages_chat_ts", "chat_id", "ts"),
        Index("ix_whatsapp_messages_phone_ts", "phone_id", "ts"),
    )
