"""Mail templates (owner 17/12): each mail user (`mail.ver`) makes their own; `mail.share_templates` makes them for
others, by user or by role. The rules are in `app.services.mail.templates`."""

from __future__ import annotations

from typing import Annotated, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permiso
from app.core.database import get_db
from app.models.rol import Rol
from app.models.usuario import Usuario
from app.routers.mail_envio import PERMISO_VER, Asunto
from app.services.mail import templates
from app.services.permisos_service import PermisosService

SHARE_PERMISSION = "mail.share_templates"

router = APIRouter(prefix="/mail/templates", tags=["mail"], dependencies=[Depends(require_permiso(PERMISO_VER))])


def _not_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("El mensaje no puede estar vacío")
    return value


Ids = Annotated[List[int], Field(max_length=1000)]


class TemplateIn(BaseModel):
    """The whole template: a change replaces its text and who it is shared with."""

    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    subject: Asunto = ""
    body: Annotated[str, StringConstraints(max_length=20_000), AfterValidator(_not_blank)]
    user_ids: Ids = Field(default_factory=list)
    role_ids: Ids = Field(default_factory=list)


class TemplateOut(BaseModel):
    id: int
    name: str
    subject: str
    body: str
    mine: bool
    for_me: bool  # offered in the composer; false: only seen to manage it
    can_edit: bool
    shared_by: Optional[str]
    user_ids: List[int]  # who it is shared with, only for who can change it
    role_ids: List[int]


class Recipient(BaseModel):
    id: int
    name: str


class Recipients(BaseModel):
    users: List[Recipient]
    roles: List[Recipient]


def can_share(db: Session = Depends(get_db), user: Usuario = Depends(get_current_user)) -> bool:
    return PermisosService(db).tiene_permiso(user, SHARE_PERMISSION)


def _out(view: templates.View) -> TemplateOut:
    t = view.template
    return TemplateOut(
        id=t.id,
        name=t.name,
        subject=t.subject,
        body=t.body,
        mine=view.mine,
        for_me=view.for_me,
        can_edit=view.can_edit,
        shared_by=view.shared_by,
        user_ids=view.user_ids,
        role_ids=view.role_ids,
    )


def _http(error: Exception) -> HTTPException:
    if isinstance(error, templates.NotFound):
        return HTTPException(status_code=404, detail="Plantilla no encontrada")
    if isinstance(error, templates.NotAllowed):
        return HTTPException(
            status_code=403, detail="No tenés permiso para compartir ni cambiar plantillas compartidas"
        )
    return HTTPException(status_code=422, detail=str(error))


_ERRORS = (templates.NotFound, templates.NotAllowed, templates.WrongRecipients)


@router.get("", response_model=List[TemplateOut])
def list_templates(
    db: Session = Depends(get_db), user: Usuario = Depends(get_current_user), sharing: bool = Depends(can_share)
) -> List[TemplateOut]:
    return [_out(v) for v in templates.visible(db, user, sharing)]


@router.get("/recipients", response_model=Recipients, dependencies=[Depends(require_permiso(SHARE_PERMISSION))])
def recipients(db: Session = Depends(get_db)) -> Recipients:
    """Who a template can be shared with: the active users and roles."""
    users = db.query(Usuario).filter(Usuario.activo.is_(True)).order_by(Usuario.nombre, Usuario.id)
    roles = db.query(Rol).filter(Rol.activo.is_(True)).order_by(Rol.nombre, Rol.id)
    return Recipients(
        users=[Recipient(id=u.id, name=u.nombre) for u in users],
        roles=[Recipient(id=r.id, name=r.nombre) for r in roles],
    )


@router.post("", response_model=TemplateOut, status_code=201)
def create_template(
    data: TemplateIn,
    db: Session = Depends(get_db),
    user: Usuario = Depends(get_current_user),
    sharing: bool = Depends(can_share),
) -> TemplateOut:
    try:
        return _out(templates.save(db, user, sharing, **data.model_dump()))
    except _ERRORS as error:
        raise _http(error) from None


@router.put("/{template_id}", response_model=TemplateOut)
def update_template(
    template_id: int,
    data: TemplateIn,
    db: Session = Depends(get_db),
    user: Usuario = Depends(get_current_user),
    sharing: bool = Depends(can_share),
) -> TemplateOut:
    try:
        return _out(templates.save(db, user, sharing, template_id=template_id, **data.model_dump()))
    except _ERRORS as error:
        raise _http(error) from None


@router.delete("/{template_id}", status_code=204)
def delete_template(
    template_id: int,
    db: Session = Depends(get_db),
    user: Usuario = Depends(get_current_user),
    sharing: bool = Depends(can_share),
) -> None:
    try:
        templates.delete(db, user, sharing, template_id)
    except _ERRORS as error:
        raise _http(error) from None
