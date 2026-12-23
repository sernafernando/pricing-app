"""Mail templates: who sees, uses and changes each one (owner 17/12).

- Private (no assignments): only its creator, for everything.
- Shared: its creator and the assigned users and roles use it. Only who holds `mail.share_templates` shares, and
  changes or deletes any shared one: what others receive never depends on one person staying in the company.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.mail_template import MailTemplate, MailTemplateAssignment
from app.models.rol import Rol
from app.models.usuario import Usuario
from app.services.mail.bandeja import rol_ids


class NotFound(LookupError):
    """There is no such template for this user."""


class NotAllowed(PermissionError):
    """The user sees the template, or wants to share one, without the right to."""


class WrongRecipients(ValueError):
    pass


@dataclass(frozen=True)
class View:
    """A template as one user sees it."""

    template: MailTemplate
    mine: bool
    for_me: bool
    can_edit: bool
    shared_by: Optional[str]
    user_ids: list[int]
    role_ids: list[int]


def visible(db: Session, user: Usuario, can_share: bool, template_id: Optional[int] = None) -> list[View]:
    """The templates this user uses, plus the other shared ones when they can manage them."""
    assignment = MailTemplateAssignment
    to_me = or_(assignment.user_id == user.id, assignment.role_id.in_(rol_ids(db, user)))
    mine_or_shared = or_(
        MailTemplate.created_by == user.id,
        MailTemplate.id.in_(db.query(assignment.template_id).filter(True if can_share else to_me)),
    )
    query = (
        db.query(MailTemplate, Usuario.nombre)
        .outerjoin(Usuario, Usuario.id == MailTemplate.created_by)
        .filter(mine_or_shared)
    )
    if template_id is not None:
        query = query.filter(MailTemplate.id == template_id)
    rows = query.order_by(MailTemplate.name, MailTemplate.id).all()
    ids = [t.id for t, _ in rows]
    assigned = {t: ([], []) for t in ids}
    for a in db.query(assignment).filter(assignment.template_id.in_(ids)).order_by(assignment.id):
        assigned[a.template_id][0 if a.user_id is not None else 1].append(a.user_id or a.role_id)
    used = {t for (t,) in db.query(assignment.template_id).filter(assignment.template_id.in_(ids), to_me)}

    views = []
    for template, creator in rows:
        users, roles = assigned[template.id]
        mine = template.created_by == user.id
        can_edit = can_share if users or roles else mine
        views.append(
            View(
                template=template,
                mine=mine,
                for_me=mine or template.id in used,
                can_edit=can_edit,
                shared_by=None if mine else creator,
                user_ids=sorted(users) if can_edit else [],
                role_ids=sorted(roles) if can_edit else [],
            )
        )
    return views


def _one(db: Session, user: Usuario, can_share: bool, template_id: int) -> View:
    found = visible(db, user, can_share, template_id)
    if not found:
        raise NotFound()
    return found[0]


def _to_change(db: Session, user: Usuario, can_share: bool, template_id: int) -> View:
    # The row lock puts two saves of the same template one after the other: the assignments are replaced whole.
    db.query(MailTemplate.id).filter(MailTemplate.id == template_id).with_for_update().first()
    view = _one(db, user, can_share, template_id)
    if not view.can_edit:
        raise NotAllowed()
    return view


def save(
    db: Session,
    user: Usuario,
    can_share: bool,
    *,
    name: str,
    subject: str,
    body: str,
    user_ids: list[int],
    role_ids: list[int],
    template_id: Optional[int] = None,
) -> View:
    """Create it, or replace all of it: text and assignments."""
    users, roles = set(user_ids), set(role_ids)
    if (users or roles) and not can_share:
        raise NotAllowed()
    if template_id is None:
        template = MailTemplate(created_by=user.id)
    else:
        view = _to_change(db, user, can_share, template_id)
        if not (users or roles or view.mine):
            raise WrongRecipients("Elegí para quién es, o borrala")  # it would become private to somebody else
        template = view.template
    for model, ids in ((Usuario, users), (Rol, roles)):
        if ids and db.query(model.id).filter(model.id.in_(ids)).count() != len(ids):
            raise WrongRecipients("Hay un usuario o un rol que ya no existe: recargá")
    template.name, template.subject, template.body, template.updated_by = name, subject, body, user.id
    db.add(template)
    db.flush()
    db.query(MailTemplateAssignment).filter(MailTemplateAssignment.template_id == template.id).delete()
    db.add_all(MailTemplateAssignment(template_id=template.id, user_id=u) for u in sorted(users))
    db.add_all(MailTemplateAssignment(template_id=template.id, role_id=r) for r in sorted(roles))
    db.commit()
    return _one(db, user, can_share, template.id)


def delete(db: Session, user: Usuario, can_share: bool, template_id: int) -> None:
    template = _to_change(db, user, can_share, template_id).template
    db.query(MailTemplateAssignment).filter(MailTemplateAssignment.template_id == template.id).delete()
    db.delete(template)
    db.commit()
