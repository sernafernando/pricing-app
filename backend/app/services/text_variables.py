"""The users' own variables and the values changed while writing (owner 30/12). Who sees and changes a variable:
`shared_texts`. The system's (`{nombre}`, `{mi_nombre}`, `{fecha}`) are filled in by the screen, which knows the chat;
their names are reserved. Shared by whatever writes texts with variables: nothing here is WhatsApp's but the values
kept per chat."""

from __future__ import annotations

import re
import unicodedata
from typing import Iterable, Optional

from sqlalchemy import func
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from app.models.text_variable import TextUserName, TextVariable, TextVariableAssignment, TextVariableChatValue
from app.models.usuario import Usuario
from app.services.shared_texts import SharedTexts, View

VARIABLES = SharedTexts(TextVariable, TextVariableAssignment, parent="variable_id", order="name")
RESERVED = frozenset({"nombre", "mi_nombre", "fecha"})
# Anything between braces on one line, as the screen reads it (frontend/src/components/mail/knownFields.js).
_FIELD = re.compile(r"\{([^{}\n]+)\}")  # linear; the blank ones match no name
_ACCENTS = re.compile("[\u0300-\u036f]")


def key_of(name: str) -> str:
    """A name as it is compared: capitals and accents don't matter (`plain` in the screen's variables.js)."""
    return _ACCENTS.sub("", unicodedata.normalize("NFD", name.strip().lower()))


class Repeated(ValueError):
    """The user already has one with that name."""


def create(db: Session, user: Usuario, can_share: bool, *, name: str, **data) -> View:
    key = key_of(name)
    if db.query(TextVariable.id).filter_by(created_by=user.id, name_key=key).first():
        raise Repeated(f"Ya tenés una variable {{{name}}}")
    return VARIABLES.save(db, user, can_share, name=name, name_key=key, **data)


def in_texts(db: Session, texts: Iterable[tuple[int, Optional[int], str]]) -> dict[int, list[View]]:
    """`texts`: (id, author's id, body). The variables each one carries: its author's own, else those shared with them."""
    names = {i: (author, {key_of(f) for f in _FIELD.findall(body)}) for i, author, body in texts}
    authors = {author for author, keys in names.values() if author and keys - RESERVED}
    theirs: dict[int, dict[str, View]] = {}
    for author in db.query(Usuario).filter(Usuario.id.in_(authors)):
        views = VARIABLES.visible(db, author, can_share=False)
        theirs[author.id] = {v.text.name_key: v for v in sorted(views, key=lambda v: v.mine)}  # the own one wins
    return {i: [v for k, v in theirs.get(author, {}).items() if k in keys] for i, (author, keys) in names.items()}


def _upsert(db: Session, model, values: dict, **conflict) -> None:
    insert = (postgresql if db.get_bind().dialect.name == "postgresql" else sqlite).insert
    changes = {k: v for k, v in values.items() if k in ("value", "changed_by")}
    if hasattr(model, "changed_at"):
        changes["changed_at"] = func.now()
    db.execute(insert(model).values(**values).on_conflict_do_update(set_=changes, **conflict))


def my_name(db: Session, user: Usuario) -> Optional[str]:
    return db.query(TextUserName.value).filter_by(user_id=user.id).scalar()


def set_my_name(db: Session, user: Usuario, value: Optional[str]) -> None:
    """None: back to the user's name in Pricing."""
    if value is None:
        db.query(TextUserName).filter_by(user_id=user.id).delete()
    else:
        _upsert(db, TextUserName, {"user_id": user.id, "value": value}, index_elements=["user_id"])
    db.commit()


def chat_values(db: Session, chat_id: int, usable: Iterable[int]) -> tuple[Optional[str], dict[int, str]]:
    """What was changed in this chat: `{nombre}`, and each of the `usable` variables by id."""
    rows = dict(
        db.query(TextVariableChatValue.variable_id, TextVariableChatValue.value).filter_by(chat_id=chat_id).all()
    )
    return rows.get(None), {i: rows[i] for i in usable if i in rows}


def set_chat_value(db: Session, user: Usuario, chat_id: int, variable_id: Optional[int], value: Optional[str]) -> None:
    """For whoever replies in the chat from now on. Without `variable_id`, `{nombre}`; `value` None: back to the original."""
    t = TextVariableChatValue
    if value is None:
        db.query(t).filter(t.chat_id == chat_id, t.variable_id.is_not_distinct_from(variable_id)).delete()
    else:
        _upsert(
            db,
            t,
            {"chat_id": chat_id, "variable_id": variable_id, "value": value, "changed_by": user.id},
            index_elements=["chat_id"] if variable_id is None else ["chat_id", "variable_id"],
            index_where=t.variable_id.is_(None) if variable_id is None else t.variable_id.isnot(None),
        )
    db.commit()
