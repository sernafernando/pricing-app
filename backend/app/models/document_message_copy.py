"""The copy in Odoo of a message of a document's chat (`models/document_message`): an internal note of its invoice.

`workers/handlers/odoo_messages` makes the row once the document has an invoice, and it stays on that invoice.
"""

from __future__ import annotations

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, SmallInteger, String, false
from sqlalchemy.sql import func

from app.core.database import Base


class DocumentMessageCopy(Base):
    __tablename__ = "document_message_copies"

    message_id = Column(
        Integer, ForeignKey("document_messages.id", ondelete="CASCADE"), primary_key=True, autoincrement=False
    )
    odoo_move_id = Column(Integer, nullable=False)
    # NULL: not copied yet, or deleted in Pricing before it was.
    odoo_note_id = Column(Integer, nullable=True)
    # When the text that Odoo has was written, edited or deleted. Another one in the message: it has to be copied again.
    copied_version = Column(DateTime(timezone=True), nullable=True)
    # What the last failed try wanted to copy. If the message changed since, it is due at `changed_attempt_at` and not at
    # `next_attempt_at`, so what a person deleted does not stay in Odoo for hours. NULL while a run has it.
    failed_version = Column(DateTime(timezone=True), nullable=True)
    changed_attempt_at = Column(DateTime(timezone=True), nullable=True)
    # The note or its invoice was deleted in Odoo: it is not made again.
    stopped = Column(Boolean, nullable=False, default=False, server_default=false())
    attempts = Column(SmallInteger, nullable=False, default=0, server_default="0")
    # Also what a run moves forward to take the message.
    next_attempt_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    last_error = Column(String(300), nullable=True)
