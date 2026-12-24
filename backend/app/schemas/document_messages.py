"""Schemas of a document's chat (`/api/document-messages`)."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class PersonOut(BaseModel):
    id: int
    name: str


class ChangeOut(BaseModel):
    label: str
    before: Optional[str] = None
    after: Optional[str] = None


class AttachmentOut(BaseModel):
    id: int
    filename: str
    mime_type: str
    size_bytes: int


class MessageOut(BaseModel):
    id: int
    kind: str  # message | event
    # None: Pricing did it by itself.
    author: Optional[PersonOut] = None
    # The reader wrote it: only then it can be edited or deleted.
    mine: bool
    body: str
    changes: list[ChangeOut] = []
    mentions: list[PersonOut] = []
    attachments: list[AttachmentOut] = []
    created_at: datetime
    edited_at: Optional[datetime] = None
    deleted: bool = False


class MessagesOut(BaseModel):
    messages: list[MessageOut]
    has_more: bool


class MessageEditIn(BaseModel):
    body: str = Field(max_length=5000)
    mentions: list[int] = Field(default=[], max_length=50)
