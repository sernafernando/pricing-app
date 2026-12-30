"""The variables a shared text carries. A private variable's value reaches somebody else only after its owner says yes for
that text and those receivers; meanwhile, as with any other `{data}`, whoever uses the text is asked for it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional, Sequence

from sqlalchemy.orm import Session

from app.models.rol import Rol
from app.models.text_variable import TextVariable
from app.models.usuario import Usuario
from app.services import text_variables
from app.services.shared_texts import NotFound, SharedTexts, View


class ReceiversChanged(Exception):
    """The answer was about other receivers than the ones it has now."""


@dataclass(frozen=True)
class Own:
    """A private variable of mine in a text I share. `shared`: my answer; None, not answered."""

    variable: TextVariable
    shared: Optional[bool]
    user_ids: list[int]
    role_ids: list[int]
    to: list[str]


@dataclass(frozen=True)
class Carried:
    variables: list[TextVariable]  # those this user gets with the text
    own: list[Own]


def _named(db: Session, kind: SharedTexts, texts: Sequence[Any]) -> dict[int, list[TextVariable]]:
    """What each text means by its {data}: its author's variables, whoever reads it."""
    found = text_variables.in_texts(
        db, [(t.id, t.created_by, "\n".join(getattr(t, c) for c in kind.columns)) for t in texts]
    )
    return {i: [v for v in variables if v.name_key not in kind.screen_names] for i, variables in found.items()}


def carried(
    db: Session, user: Usuario, can_share: bool, kind: SharedTexts, views: Sequence[View]
) -> dict[int, Carried]:
    """By text id. `kind`: the texts' rules, with `answers`."""
    named = _named(db, kind, [v.text for v in views])
    seen = {v.text.id for v in text_variables.VARIABLES.visible(db, user, can_share)} if any(named.values()) else set()
    answers = kind.answers
    of_text = getattr(answers, kind.parent)
    said = {
        (text_id, variable_id): shared
        for text_id, variable_id, shared in db.query(of_text, answers.variable_id, answers.shared).filter(
            of_text.in_([i for i, found in named.items() if found])
        )
    }
    result = {
        v.text.id: Carried(
            [x for x in named[v.text.id] if x.id in seen or (v.for_me and said.get((v.text.id, x.id)))], []
        )
        for v in views
    }
    mine = {v.text.id: [x for x in named[v.text.id] if x.created_by == user.id] for v in views if v.mine}
    receivers = kind.receivers(db, [i for i, found in mine.items() if found])
    has_it = text_variables.VARIABLES.receivers(db, {x.id for i in receivers for x in mine[i]})
    users = _names(db, Usuario, {u for found, _ in receivers.values() for u in found})
    roles = _names(db, Rol, {r for _, found in receivers.values() for r in found})
    for text_id, (user_ids, role_ids) in receivers.items():
        to = sorted(users[u] for u in user_ids) + sorted(f"rol {roles[r]}" for r in role_ids)
        for x in mine[text_id]:
            if user_ids - has_it[x.id][0] or role_ids - has_it[x.id][1]:
                shared = said.get((text_id, x.id))
                result[text_id].own.append(Own(x, shared, sorted(user_ids), sorted(role_ids), to))
    return result


def usable(db: Session, user: Usuario, kind: SharedTexts) -> set[int]:
    """The ids of the variables this user can put in what they write with `kind`: mine, the shared ones and those I get with
    one of these texts."""
    direct = {v.text.id for v in text_variables.VARIABLES.visible(db, user, can_share=False)}
    texts = carried(db, user, False, kind, kind.visible(db, user, can_share=False))
    return direct | {v.id for found in texts.values() for v in found.variables}


def _names(db: Session, model: Any, ids: set[int]) -> dict[int, str]:
    return dict(db.query(model.id, model.nombre).filter(model.id.in_(ids)).all()) if ids else {}


def answer(
    db: Session,
    user: Usuario,
    kind: SharedTexts,
    text_id: int,
    variable_id: int,
    *,
    share: bool,
    user_ids: Sequence[int],
    role_ids: Sequence[int],
) -> None:
    """The owner's yes or no, to the receivers they were shown. The row lock is the one a save of the text takes, so
    nobody is added in between."""
    text = kind.text
    row = db.query(text).filter(text.id == text_id, text.created_by == user.id).populate_existing().with_for_update()
    found = row.one_or_none()
    if found is None or not any(
        v.id == variable_id and v.created_by == user.id for v in _named(db, kind, [found])[text_id]
    ):
        raise NotFound()
    if kind.receivers(db, [text_id])[text_id] != (set(user_ids), set(role_ids)):
        raise ReceiversChanged()
    key = {kind.parent: text_id, "variable_id": variable_id}
    said = db.query(kind.answers).filter_by(**key).one_or_none() or kind.answers(**key)
    said.shared = share
    db.add(said)
    db.commit()
