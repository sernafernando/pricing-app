"""WhatsApp quick replies (owner 30/12): a shortcut and a text with `{data}`, put in the reply box with "/". Private to
who created it until it is assigned. Who may see and change what: `app.services.shared_texts`."""

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.sql import func

from app.core.database import Base
from app.models.shared_text import one_recipient_args


class WhatsappQuickReply(Base):
    __tablename__ = "whatsapp_quick_replies"

    id = Column(Integer, primary_key=True)
    shortcut = Column(String(50), nullable=False)
    shortcut_key = Column(String(200), nullable=False)  # `text_variables.key_of`: once per person
    body = Column(Text, nullable=False)
    created_by = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_by = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    __table_args__ = (UniqueConstraint("created_by", "shortcut_key", name="uq_whatsapp_quick_replies_shortcut"),)

    def __repr__(self) -> str:
        return f"<WhatsappQuickReply(id={self.id}, shortcut={self.shortcut!r}, created_by={self.created_by})>"


class WhatsappQuickReplyAssignment(Base):
    __tablename__ = "whatsapp_quick_reply_assignments"

    id = Column(Integer, primary_key=True)
    reply_id = Column(Integer, ForeignKey("whatsapp_quick_replies.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=True, index=True)
    role_id = Column(Integer, ForeignKey("roles.id", ondelete="CASCADE"), nullable=True, index=True)

    __table_args__ = one_recipient_args(__tablename__, "reply_id")


class WhatsappQuickReplyVariable(Base):
    """What the owner of a private variable answered: whether who receives their shared reply gets its value. No row:
    not asked yet, and they don't."""

    __tablename__ = "whatsapp_quick_reply_variables"

    reply_id = Column(Integer, ForeignKey("whatsapp_quick_replies.id", ondelete="CASCADE"), primary_key=True)
    variable_id = Column(Integer, ForeignKey("text_variables.id", ondelete="CASCADE"), primary_key=True, index=True)
    shared = Column(Boolean, nullable=False)
    answered_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
