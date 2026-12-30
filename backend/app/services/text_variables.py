"""The users' own variables and the values changed while writing (owner 30/12). Who sees and changes a variable:
`shared_texts`. The system's (`{nombre}`, `{mi_nombre}`, `{fecha}`) are filled in by the screen, which knows the chat;
their names are reserved. Shared by whatever writes texts with variables: the changed values are
kept per WhatsApp chat or per mail address."""

from __future__ import annotations

import re
import unicodedata
from typing import Iterable, Optional

from sqlalchemy import func
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from app.models.text_variable import (
    TextUserName,
    TextVariable,
    TextVariableAssignment,
    TextVariableChatValue,
    TextVariableMailValue,
)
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


def in_texts(db: Session, texts: Iterable[tuple[int, Optional[int], str]]) -> dict[int, list[TextVariable]]:
    """`texts`: (id, author's id, body). The variables each one carries: its author's own, else those shared with them."""
    names = {i: (author, {key_of(f) for f in _FIELD.findall(body)}) for i, author, body in texts}
    authors = {author for author, keys in names.values() if author and keys - RESERVED}
    used = VARIABLES.used_by(db, authors) if authors else {}
    theirs = {author: {v.name_key: v for v in found} for author, found in used.items()}  # the own one is last and wins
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


Values = tuple[Optional[str], dict[int, str]]  # `{nombre}`, and each variable by id


def _values(db: Session, model, usable_ids: Iterable[int], **place) -> Values:
    rows = dict(db.query(model.variable_id, model.value).filter_by(**place).all())
    return rows.get(None), {i: rows[i] for i in usable_ids if i in rows}


def _set_value(
    db: Session, model, user: Usuario, variable_id: Optional[int], value: Optional[str], **place: object
) -> None:
    """Without `variable_id`, `{nombre}`; `value` None: back to the original."""
    if value is None:
        same = model.variable_id.is_not_distinct_from(variable_id)
        db.query(model).filter_by(**place).filter(same).delete(synchronize_session=False)
    else:
        _upsert(
            db,
            model,
            {**place, "variable_id": variable_id, "value": value, "changed_by": user.id},
            index_elements=[*place] if variable_id is None else [*place, "variable_id"],
            index_where=model.variable_id.is_(None) if variable_id is None else model.variable_id.isnot(None),
        )
    db.commit()


def chat_values(db: Session, chat_id: int, usable_ids: Iterable[int]) -> Values:
    """What was changed in this chat; only the `usable_ids`."""
    return _values(db, TextVariableChatValue, usable_ids, chat_id=chat_id)


def set_chat_value(db: Session, user: Usuario, chat_id: int, variable_id: Optional[int], value: Optional[str]) -> None:
    """For whoever replies in the chat from now on."""
    _set_value(db, TextVariableChatValue, user, variable_id, value, chat_id=chat_id)


def mail_values(db: Session, address: str, usable_ids: Iterable[int]) -> Values:
    """What was changed in the mails to this address (lower case); only the `usable_ids`."""
    return _values(db, TextVariableMailValue, usable_ids, address=address)


def set_mail_value(db: Session, user: Usuario, address: str, variable_id: Optional[int], value: Optional[str]) -> None:
    """For whoever writes to the address from now on."""
    _set_value(db, TextVariableMailValue, user, variable_id, value, address=address)
