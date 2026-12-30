"""Texts each user makes and may share: Mail's templates (owner 17/12) and WhatsApp's quick replies (owner 30/12).

- Private (no assignments): only its creator, for everything.
- Shared: its creator and the assigned users and roles use it. Only who holds the module's sharing permission shares,
  and changes or deletes any shared one: what others receive never depends on one person staying in the company.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Collection, Optional

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.rol import Rol
from app.models.usuario import Usuario
from app.models.usuario_rol_adicional import UsuarioRolAdicional
from app.services.mail.bandeja import rol_ids


class NotFound(LookupError):
    """There is no such text for this user."""


class NotAllowed(PermissionError):
    """The user sees the text, or wants to share one, without the right to."""


class WrongRecipients(ValueError):
    pass


@dataclass(frozen=True)
class View:
    """A text as one user sees it."""

    text: Any
    mine: bool
    for_me: bool
    can_edit: bool
    shared_by: Optional[str]
    user_ids: list[int]
    role_ids: list[int]


@dataclass(frozen=True)
class SharedTexts:
    """The rules over one pair of tables. `text`: with `created_by` and `updated_by`. `assignment`: one user or role per
    row, and `parent`, the name of its column with the text's id. `order`: how they are listed. `answers`: what the owners
    of the private variables in these texts said about giving them (`services/shared_variables`). `columns`: where they
    have `{data}`. `screen_names`: the data that the screen of these texts fills in by itself, besides the reserved
    ones: a user's variable with that name doesn't take its place there."""

    text: Any
    assignment: Any
    parent: str
    order: str
    answers: Any = None
    columns: tuple[str, ...] = ("body",)
    screen_names: frozenset[str] = frozenset()

    @property
    def _parent(self):
        return getattr(self.assignment, self.parent)

    def visible(self, db: Session, user: Usuario, can_share: bool, text_id: Optional[int] = None) -> list[View]:
        """The texts this user uses, plus the other shared ones when they can manage them."""
        text, assignment, parent = self.text, self.assignment, self._parent
        to_me = or_(assignment.user_id == user.id, assignment.role_id.in_(rol_ids(db, user)))
        mine_or_shared = or_(
            text.created_by == user.id, text.id.in_(db.query(parent).filter(True if can_share else to_me))
        )
        query = db.query(text, Usuario.nombre).outerjoin(Usuario, Usuario.id == text.created_by).filter(mine_or_shared)
        if text_id is not None:
            query = query.filter(text.id == text_id)
        rows = query.order_by(getattr(text, self.order), text.id).all()
        ids = [t.id for t, _ in rows]
        assigned: dict[int, tuple[list[int], list[int]]] = {t: ([], []) for t in ids}
        for a in db.query(assignment).filter(parent.in_(ids)).order_by(assignment.id):
            assigned[getattr(a, self.parent)][0 if a.user_id is not None else 1].append(a.user_id or a.role_id)
        used = {t for (t,) in db.query(parent).filter(parent.in_(ids), to_me)}

        views = []
        for row, creator in rows:
            users, roles = assigned[row.id]
            mine = row.created_by == user.id
            can_edit = can_share if users or roles else mine
            views.append(
                View(
                    text=row,
                    mine=mine,
                    for_me=mine or row.id in used,
                    can_edit=can_edit,
                    shared_by=None if mine else creator,
                    user_ids=sorted(users) if can_edit else [],
                    role_ids=sorted(roles) if can_edit else [],
                )
            )
        return views

    def used_by(self, db: Session, user_ids: Collection[int]) -> dict[int, list[Any]]:
        """The texts each of these users uses (`for_me`), theirs last."""
        text, a, parent = self.text, self.assignment, self._parent
        roles = (
            db.query(Usuario.id.label("user_id"), Usuario.rol_id.label("role_id"))
            .filter(Usuario.id.in_(user_ids))
            .union(
                db.query(UsuarioRolAdicional.usuario_id, UsuarioRolAdicional.rol_id).filter(
                    UsuarioRolAdicional.usuario_id.in_(user_ids)
                )
            )
            .subquery()
        )
        shared = set(db.query(a.user_id, parent).filter(a.user_id.in_(user_ids)))
        shared |= set(db.query(roles.c.user_id, parent).join(a, a.role_id == roles.c.role_id))
        rows = {
            t.id: t
            for t in db.query(text).filter(or_(text.created_by.in_(user_ids), text.id.in_({t for _, t in shared})))
        }
        used: dict[int, list[Any]] = {u: [] for u in user_ids}
        for user_id, text_id in sorted(tuple(pair) for pair in shared):
            if text_id in rows and rows[text_id].created_by != user_id:  # one deleted meanwhile is not there
                used[user_id].append(rows[text_id])
        for row in rows.values():
            if row.created_by in used:
                used[row.created_by].append(row)
        return used

    def one(self, db: Session, user: Usuario, can_share: bool, text_id: int) -> View:
        found = self.visible(db, user, can_share, text_id)
        if not found:
            raise NotFound()
        return found[0]

    def to_change(self, db: Session, user: Usuario, can_share: bool, text_id: int) -> View:
        # The row lock puts two saves of the same text one after the other, and what an earlier read of this request
        # left in the session is read again: the text and its assignments are replaced whole.
        db.query(self.text).filter(self.text.id == text_id).populate_existing().with_for_update().first()
        view = self.one(db, user, can_share, text_id)
        if not view.can_edit:
            raise NotAllowed()
        return view

    def mine_to_change(self, db: Session, user: Usuario, can_share: bool, *which: Any) -> list[Any]:
        """This user's texts that match `which`, locked in one order, to change them together."""
        query = db.query(self.text).filter(self.text.created_by == user.id, *which).order_by(self.text.id)
        rows = query.populate_existing().with_for_update().all()
        shared = db.query(self._parent).filter(self._parent.in_([r.id for r in rows]))
        if not can_share and shared.first():
            raise NotAllowed()
        return rows

    def save(
        self,
        db: Session,
        user: Usuario,
        can_share: bool,
        *,
        user_ids: Collection[int],
        role_ids: Collection[int],
        text_id: Optional[int] = None,
        **values: Any,
    ) -> View:
        """Create it, or replace all of it: `values` and assignments."""
        users, roles = set(user_ids), set(role_ids)
        if (users or roles) and not can_share:
            raise NotAllowed()
        if text_id is None:
            row = self.text(created_by=user.id)
        else:
            view = self.to_change(db, user, can_share, text_id)
            if not (users or roles or view.mine):
                raise WrongRecipients("Elegí para quién es, o borrala")  # it would become private to somebody else
            row = view.text
        for model, ids in ((Usuario, users), (Rol, roles)):
            if ids and db.query(model.id).filter(model.id.in_(ids)).count() != len(ids):
                raise WrongRecipients("Hay un usuario o un rol que ya no existe: recargá")
        for name, value in values.items():
            setattr(row, name, value)
        row.updated_by = user.id
        db.add(row)
        db.flush()
        self._ask_again(db, row.id, users, roles)
        self._unassign(db, row.id)
        db.add_all(self.assignment(**{self.parent: row.id}, user_id=u) for u in sorted(users))
        db.add_all(self.assignment(**{self.parent: row.id}, role_id=r) for r in sorted(roles))
        db.commit()
        return self.one(db, user, can_share, row.id)

    def delete(self, db: Session, user: Usuario, can_share: bool, text_id: int) -> None:
        row = self.to_change(db, user, can_share, text_id).text
        self._unassign(db, row.id)
        db.delete(row)
        db.commit()

    def receivers(self, db: Session, text_ids: Collection[int]) -> dict[int, tuple[set[int], set[int]]]:
        """The users and roles each text is shared with."""
        found: dict[int, tuple[set[int], set[int]]] = {t: (set(), set()) for t in text_ids}
        a = self.assignment
        for text_id, user_id, role_id in db.query(self._parent, a.user_id, a.role_id).filter(self._parent.in_(found)):
            found[text_id][0 if user_id is not None else 1].add(user_id or role_id)
        return found

    def _ask_again(self, db: Session, text_id: int, users: set[int], roles: set[int]) -> None:
        """A yes was to who received it then: with somebody new it is no answer. In the same transaction as the change."""
        if self.answers is None:
            return
        old_users, old_roles = self.receivers(db, [text_id])[text_id]
        if users - old_users or roles - old_roles:
            of_text = getattr(self.answers, self.parent) == text_id
            db.query(self.answers).filter(of_text, self.answers.shared.is_(True)).delete()

    def _unassign(self, db: Session, text_id: int) -> None:
        db.query(self.assignment).filter(self._parent == text_id).delete()


def recipients(db: Session) -> dict[str, list[Any]]:
    """Who a text can be shared with: the active users and roles."""
    return {
        "users": db.query(Usuario).filter(Usuario.activo.is_(True)).order_by(Usuario.nombre, Usuario.id).all(),
        "roles": db.query(Rol).filter(Rol.activo.is_(True)).order_by(Rol.nombre, Rol.id).all(),
    }
