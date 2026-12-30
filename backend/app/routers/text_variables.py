"""The users' own variables (owner 30/12), used as `{name}` when writing in WhatsApp or in Mail: who writes in either
makes theirs, and `whatsapp.share_quick_replies` shares them, as the quick replies. The rules are in
`services/text_variables`."""

from __future__ import annotations

from typing import Annotated, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Response
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_algun_permiso, require_permiso
from app.core.database import get_db
from app.models.usuario import Usuario
from app.schemas.shared_texts import Recipients, SharedIn, SharedOut, recipients_out, shared_fields
from app.services import shared_texts, text_variables
from app.services.permisos_service import verificar_permiso
from app.services.text_variables import RESERVED, VARIABLES, Repeated, key_of

PERMISSION = "whatsapp.responder"
MAIL_PERMISSION = "mail.ver"
SHARE_PERMISSION = "whatsapp.share_quick_replies"

router = APIRouter(
    prefix="/text-variables",
    tags=["whatsapp", "mail"],
    dependencies=[Depends(require_algun_permiso([PERMISSION, MAIL_PERMISSION]))],
)


def _free(name: str) -> str:
    if key_of(name) in RESERVED:
        raise ValueError(f"{{{name}}} ya existe y se completa sola: elegí otro nombre")
    return name


# Trimmed, never blank nor with NUL (Postgres refuses it).
Value = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500, pattern=r"^[^\x00]*$")]


class VariableChange(SharedIn):
    """A plain text: no other variable inside. The name stays: the texts call it by it."""

    model_config = ConfigDict(extra="forbid")

    value: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500, pattern=r"^[^\x00{}]*$")
    ]


class VariableIn(VariableChange):
    name: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=50, pattern=r"^[^\x00-\x1f{}]*$"),
        AfterValidator(_free),
    ]


class VariableOut(SharedOut):
    name: str
    value: str


class VariablesOut(BaseModel):
    my_name: Optional[str]  # what {mi_nombre} puts, when the user changed it
    variables: List[VariableOut]


class ValueIn(BaseModel):
    """null: back to the original."""

    model_config = ConfigDict(extra="forbid")

    value: Optional[Value]


class PlaceValueIn(ValueIn):
    """A value changed while writing in one place (a chat, a mail address)."""

    variable_id: Optional[int] = Field(ge=1, le=2**31 - 1, description="null: {nombre}")


def can_share(db: Session = Depends(get_db), user: Usuario = Depends(get_current_user)) -> bool:
    return verificar_permiso(db, user, SHARE_PERMISSION)


ERRORS = (shared_texts.NotFound, shared_texts.NotAllowed, shared_texts.WrongRecipients, Repeated, IntegrityError)


def http_error(error: Exception, not_found: str) -> HTTPException:
    if isinstance(error, shared_texts.NotFound):
        return HTTPException(status_code=404, detail=not_found)
    if isinstance(error, shared_texts.NotAllowed):
        return HTTPException(status_code=403, detail="No tenés permiso para compartir ni cambiar lo compartido")
    if isinstance(error, Repeated):
        return HTTPException(status_code=409, detail=str(error))
    if isinstance(error, IntegrityError):  # saved twice at the same time, or somebody it goes to was just deleted
        return HTTPException(status_code=409, detail="Cambió mientras guardabas: recargá y probá de nuevo")
    return HTTPException(status_code=422, detail=str(error))


def _http(error: Exception) -> HTTPException:
    return http_error(error, "Variable no encontrada")


def _out(view: shared_texts.View) -> VariableOut:
    return VariableOut(name=view.text.name, value=view.text.value, **shared_fields(view))


@router.get("", response_model=VariablesOut)
def list_variables(
    db: Session = Depends(get_db), user: Usuario = Depends(get_current_user), sharing: bool = Depends(can_share)
) -> VariablesOut:
    """Mine, the ones shared with me and, for who can share, every shared one (`for_me` false: only to manage it)."""
    variables = [_out(v) for v in VARIABLES.visible(db, user, sharing)]
    return VariablesOut(my_name=text_variables.my_name(db, user), variables=variables)


@router.get("/recipients", response_model=Recipients, dependencies=[Depends(require_permiso(SHARE_PERMISSION))])
def list_recipients(db: Session = Depends(get_db)) -> Recipients:
    """The active users and roles a variable or a quick reply can be shared with."""
    return recipients_out(shared_texts.recipients(db))


@router.post("", response_model=VariableOut, status_code=201)
def create_variable(
    data: VariableIn,
    db: Session = Depends(get_db),
    user: Usuario = Depends(get_current_user),
    sharing: bool = Depends(can_share),
) -> VariableOut:
    """409: this user already has one with that name (capitals and accents don't count)."""
    try:
        return _out(text_variables.create(db, user, sharing, **data.model_dump()))
    except ERRORS as error:
        raise _http(error) from error


@router.put("/my-name", status_code=204)
def set_my_name(data: ValueIn, db: Session = Depends(get_db), user: Usuario = Depends(get_current_user)) -> Response:
    """What `{mi_nombre}` puts for this user from now on, in every chat and mail."""
    text_variables.set_my_name(db, user, data.value)
    return Response(status_code=204)


@router.put("/{variable_id}", response_model=VariableOut)
def change_variable(
    data: VariableChange,
    variable_id: int = Path(..., ge=1, le=2**31 - 1),
    db: Session = Depends(get_db),
    user: Usuario = Depends(get_current_user),
    sharing: bool = Depends(can_share),
) -> VariableOut:
    try:
        return _out(VARIABLES.save(db, user, sharing, text_id=variable_id, **data.model_dump()))
    except ERRORS as error:
        raise _http(error) from error


@router.delete("/{variable_id}", status_code=204)
def delete_variable(
    variable_id: int = Path(..., ge=1, le=2**31 - 1),
    db: Session = Depends(get_db),
    user: Usuario = Depends(get_current_user),
    sharing: bool = Depends(can_share),
) -> Response:
    """The texts that use it are not changed: they ask for it from now on."""
    try:
        VARIABLES.delete(db, user, sharing, variable_id)
    except ERRORS as error:
        raise _http(error) from error
    return Response(status_code=204)
