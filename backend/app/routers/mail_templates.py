"""Mail templates (owner 17/12): each mail user (`mail.ver`) makes their own; `mail.share_templates` makes them for
others, by user or by role. The rules are in `app.services.shared_texts`."""

from __future__ import annotations

from typing import Annotated, List

from fastapi import APIRouter, Depends, HTTPException, Path, Response
from pydantic import AfterValidator, ConfigDict, StringConstraints
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permiso
from app.core.database import get_db
from app.models.usuario import Usuario
from app.routers.mail_envio import PERMISO_VER, Asunto
from app.schemas.shared_texts import (
    Answer,
    CarriedOut,
    Recipients,
    SharedIn,
    carried_fields,
    recipients_out,
    shared_fields,
)
from app.services import shared_texts, shared_variables
from app.services.mail.templates import TEMPLATES
from app.services.permisos_service import PermisosService

SHARE_PERMISSION = "mail.share_templates"

router = APIRouter(prefix="/mail/templates", tags=["mail"], dependencies=[Depends(require_permiso(PERMISO_VER))])


def _not_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("El mensaje no puede estar vacío")
    return value


class TemplateIn(SharedIn):
    """The whole template: a change replaces its text and who it is shared with."""

    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    subject: Asunto = ""
    body: Annotated[str, StringConstraints(max_length=20_000), AfterValidator(_not_blank)]


class TemplateOut(CarriedOut):
    name: str
    subject: str
    body: str


def can_share(db: Session = Depends(get_db), user: Usuario = Depends(get_current_user)) -> bool:
    return PermisosService(db).tiene_permiso(user, SHARE_PERMISSION)


def _out(db: Session, user: Usuario, sharing: bool, views: List[shared_texts.View]) -> List[TemplateOut]:
    carried = carried_fields(db, user, sharing, TEMPLATES, views)
    return [
        TemplateOut(
            name=view.text.name,
            subject=view.text.subject,
            body=view.text.body,
            **carried[view.text.id],
            **shared_fields(view),
        )
        for view in views
    ]


def _http(error: Exception) -> HTTPException:
    if isinstance(error, shared_texts.NotFound):
        return HTTPException(status_code=404, detail="Plantilla no encontrada")
    if isinstance(error, shared_texts.NotAllowed):
        return HTTPException(
            status_code=403, detail="No tenés permiso para compartir ni cambiar plantillas compartidas"
        )
    return HTTPException(status_code=422, detail=str(error))


_ERRORS = (shared_texts.NotFound, shared_texts.NotAllowed, shared_texts.WrongRecipients)


@router.get("", response_model=List[TemplateOut])
def list_templates(
    db: Session = Depends(get_db), user: Usuario = Depends(get_current_user), sharing: bool = Depends(can_share)
) -> List[TemplateOut]:
    return _out(db, user, sharing, TEMPLATES.visible(db, user, sharing))


@router.get("/recipients", response_model=Recipients, dependencies=[Depends(require_permiso(SHARE_PERMISSION))])
def recipients(db: Session = Depends(get_db)) -> Recipients:
    """Who a template can be shared with: the active users and roles."""
    return recipients_out(shared_texts.recipients(db))


@router.post("", response_model=TemplateOut, status_code=201)
def create_template(
    data: TemplateIn,
    db: Session = Depends(get_db),
    user: Usuario = Depends(get_current_user),
    sharing: bool = Depends(can_share),
) -> TemplateOut:
    try:
        return _out(db, user, sharing, [TEMPLATES.save(db, user, sharing, **data.model_dump())])[0]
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
        return _out(db, user, sharing, [TEMPLATES.save(db, user, sharing, text_id=template_id, **data.model_dump())])[0]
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
        TEMPLATES.delete(db, user, sharing, template_id)
    except _ERRORS as error:
        raise _http(error) from None


@router.put("/{template_id}/variables/{variable_id}", status_code=204)
def answer(
    data: Answer,
    template_id: int = Path(..., ge=1, le=2**31 - 1),
    variable_id: int = Path(..., ge=1, le=2**31 - 1),
    db: Session = Depends(get_db),
    user: Usuario = Depends(get_current_user),
) -> Response:
    """Whether who receives my template gets what my variable puts; until I say so they are asked for it. 409: it goes to
    others now."""
    try:
        shared_variables.answer(db, user, TEMPLATES, template_id, variable_id, **data.model_dump())
    except shared_variables.ReceiversChanged as error:
        raise HTTPException(
            status_code=409, detail="Cambió quiénes reciben la plantilla: recargá y contestá de nuevo"
        ) from error
    except _ERRORS as error:
        raise _http(error) from None
    return Response(status_code=204)
