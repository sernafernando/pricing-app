"""The chat of a document (owner 23/12: "podemos agregarle el chat que tiene odoo en cada pedido?"): what people write on
it, and the history of what changed in it, in one list. Internal: nothing of it goes to a customer.

A document is `document_kind` + `document_id` (now only `sales_order`, `ventas_pedidos.id`), so another one needs no
new table. `services/document_messages` holds who may see each kind, and `services/document_history` writes the history.
"""

from __future__ import annotations

from sqlalchemy import JSON, CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.core.database import Base

MESSAGE = "message"  # a person wrote it, and may edit or delete it
EVENT = "event"  # Pricing wrote it: it never changes

_JSON = JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")


class DocumentMessage(Base):
    __tablename__ = "document_messages"

    id = Column(Integer, primary_key=True)
    document_kind = Column(String(30), nullable=False)
    document_id = Column(Integer, nullable=False)
    kind = Column(String(10), nullable=False)
    body = Column(Text, nullable=False)
    # Of an event: [{"label", "before", "after"}], as they are shown.
    changes = Column(_JSON, nullable=True)
    # Of a message: [{"id", "name"}] of the users it mentions, `@name` in the body.
    mentions = Column(_JSON, nullable=True)
    # NULL: Pricing did it by itself.
    author_user_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    edited_at = Column(DateTime(timezone=True), nullable=True)
    # The row stays, without its text nor its files.
    deleted_at = Column(DateTime(timezone=True), nullable=True)

    author = relationship("Usuario")
    attachments = relationship(
        "DocumentMessageAttachment",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="DocumentMessageAttachment.id",
    )

    __table_args__ = (
        CheckConstraint(f"kind IN ('{MESSAGE}', '{EVENT}')", name="ck_document_messages_kind"),
        CheckConstraint(
            f"kind = '{MESSAGE}' OR (edited_at IS NULL AND deleted_at IS NULL)", name="ck_document_messages_history"
        ),
        Index("ix_document_messages_document", "document_kind", "document_id", "id"),
        Index("ix_document_messages_author", "author_user_id"),
    )


class DocumentMessageAttachment(Base):
    __tablename__ = "document_message_attachments"

    id = Column(Integer, primary_key=True)
    message_id = Column(Integer, ForeignKey("document_messages.id", ondelete="CASCADE"), nullable=False)
    filename = Column(String(255), nullable=False)
    # Relative to `COMPRAS_UPLOADS_DIR`.
    path = Column(String(300), nullable=False)
    # Told by its content, never by who uploaded it.
    mime_type = Column(String(100), nullable=False)
    size_bytes = Column(Integer, nullable=False)

    __table_args__ = (Index("ix_document_message_attachments_message", "message_id"),)
