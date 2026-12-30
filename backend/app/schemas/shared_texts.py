"""What the texts a user makes and shares have in common (`services/shared_texts`)."""

from __future__ import annotations

from typing import Annotated, Any, List, Optional

from pydantic import BaseModel, Field

from app.services import shared_texts

Ids = Annotated[List[int], Field(max_length=1000)]


class SharedIn(BaseModel):
    """Who it is shared with: nobody, and it is private."""

    user_ids: Ids = Field(default_factory=list)
    role_ids: Ids = Field(default_factory=list)


class SharedOut(BaseModel):
    id: int
    mine: bool
    for_me: bool  # offered to use; false: only seen to manage it
    can_edit: bool
    shared_by: Optional[str]
    user_ids: List[int]  # who it is shared with, only for who can change it
    role_ids: List[int]


def shared_fields(view: shared_texts.View) -> dict[str, Any]:
    return {
        "id": view.text.id,
        "mine": view.mine,
        "for_me": view.for_me,
        "can_edit": view.can_edit,
        "shared_by": view.shared_by,
        "user_ids": view.user_ids,
        "role_ids": view.role_ids,
    }


class Recipient(BaseModel):
    id: int
    name: str


class Recipients(BaseModel):
    users: List[Recipient]
    roles: List[Recipient]


def recipients_out(found: dict[str, list[Any]]) -> Recipients:
    return Recipients(**{kind: [Recipient(id=x.id, name=x.nombre) for x in rows] for kind, rows in found.items()})
