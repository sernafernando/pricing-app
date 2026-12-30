"""What the texts a user makes and shares have in common (`services/shared_texts`)."""

from __future__ import annotations

from typing import Annotated, Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.models.usuario import Usuario
from app.services import shared_texts, shared_variables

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


class CarriedVariable(BaseModel):
    id: int
    name: str
    value: str
    mine: bool
    shared_by: Optional[str]


class OwnVariable(BaseModel):
    """A private variable of mine in a text I share. `shared` null: not answered, and its value is given to nobody."""

    id: int
    name: str
    shared: Optional[bool]
    user_ids: List[int]
    role_ids: List[int]
    to: List[str]  # their names


class CarriedOut(SharedOut):
    variables: List[CarriedVariable]  # the author's, those this user gets with the text
    own_variables: List[OwnVariable]


def carried_fields(
    db: Session, user: Usuario, can_share: bool, kind: shared_texts.SharedTexts, views: List[shared_texts.View]
) -> dict[int, dict[str, Any]]:
    """`CarriedOut`'s own fields, by text id."""
    carried = shared_variables.carried(db, user, can_share, kind, views)
    authors = {v.created_by for c in carried.values() for v in c.variables if v.created_by not in (None, user.id)}
    names = dict(db.query(Usuario.id, Usuario.nombre).filter(Usuario.id.in_(authors)).all()) if authors else {}
    return {
        text_id: {
            "variables": [
                CarriedVariable(
                    id=v.id, name=v.name, value=v.value, mine=v.created_by == user.id, shared_by=names.get(v.created_by)
                )
                for v in found.variables
            ],
            "own_variables": [
                OwnVariable(
                    id=o.variable.id,
                    name=o.variable.name,
                    shared=o.shared,
                    user_ids=o.user_ids,
                    role_ids=o.role_ids,
                    to=o.to,
                )
                for o in found.own
            ],
        }
        for text_id, found in carried.items()
    }


class Answer(BaseModel):
    """Whether who receives the text gets what my variable puts. The receivers: the ones I was shown."""

    model_config = ConfigDict(extra="forbid")

    share: bool
    user_ids: Ids
    role_ids: Ids


class ValuesOut(BaseModel):
    """What was changed while writing in one place (a chat, a mail address)."""

    nombre: Optional[str]
    variables: Dict[int, str]  # by variable id
