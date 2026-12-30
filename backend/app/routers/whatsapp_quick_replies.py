"""WhatsApp quick replies (owner 30/12): each user who replies (`whatsapp.responder`) has theirs, and
`whatsapp.share_quick_replies` shares them. Also the values of the variables changed in a chat, for whoever may write
in it. Nothing here sends a message."""

from __future__ import annotations

from typing import Annotated, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Response
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permiso
from app.core.database import get_db
from app.models.usuario import Usuario
from app.routers.text_variables import ERRORS, PERMISSION, ValueIn, can_share, http_error
from app.schemas.shared_texts import Ids, SharedIn, SharedOut, shared_fields
from app.services import shared_variables, text_variables
from app.services.cliente_contacto import ContactoError
from app.services.shared_texts import View
from app.services.shared_variables import ReceiversChanged
from app.services.whatsapp import envios, quick_replies
from app.services.whatsapp.quick_replies import REPLIES
from app.services.whatsapp_accesos import lector_de

router = APIRouter(prefix="/whatsapp", tags=["whatsapp"], dependencies=[Depends(require_permiso(PERMISSION))])


def _not_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("El mensaje no puede estar vacío")
    return value


Shortcut = Annotated[str, StringConstraints(min_length=1, max_length=50, pattern=r"^[^\s/\x00][^\s\x00]*$")]
Body = Annotated[str, StringConstraints(max_length=4096, pattern=r"^[^\x00]*$"), AfterValidator(_not_blank)]


class ReplyIn(SharedIn):
    """The whole reply: a change replaces its text and who it is shared with."""

    model_config = ConfigDict(extra="forbid")

    shortcut: Shortcut
    body: Body


class PastedIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shortcut: Shortcut
    body: Body
    replace: bool = False  # one of mine with this shortcut takes this text


class CarriedVariable(BaseModel):
    id: int
    name: str
    value: str
    mine: bool
    shared_by: Optional[str]


class Answer(BaseModel):
    """Whether who receives the reply gets what my variable puts. The receivers: the ones I was shown."""

    model_config = ConfigDict(extra="forbid")

    share: bool
    user_ids: Ids
    role_ids: Ids


class OwnVariable(BaseModel):
    """A private variable of mine in a reply I share. `shared` null: not answered, and its value is given to nobody."""

    id: int
    name: str
    shared: Optional[bool]
    user_ids: List[int]
    role_ids: List[int]
    to: List[str]  # their names


class ReplyOut(SharedOut):
    shortcut: str
    body: str
    variables: List[CarriedVariable]  # the author's, those this user gets with the reply
    own_variables: List[OwnVariable]


class ChatValuesOut(BaseModel):
    nombre: Optional[str]
    variables: Dict[int, str]  # by variable id


class ChatValueIn(ValueIn):
    variable_id: Optional[int] = Field(ge=1, le=2**31 - 1, description="null: {nombre}")


def _http(error: Exception) -> HTTPException:
    return http_error(error, "Respuesta no encontrada")


def _out(db: Session, user: Usuario, sharing: bool, views: List[View]) -> List[ReplyOut]:
    carried = quick_replies.carried(db, user, sharing, views)
    authors = {v.created_by for c in carried.values() for v in c.variables if v.created_by not in (None, user.id)}
    names = dict(db.query(Usuario.id, Usuario.nombre).filter(Usuario.id.in_(authors)).all()) if authors else {}
    return [
        ReplyOut(
            shortcut=view.text.shortcut,
            body=view.text.body,
            variables=[
                CarriedVariable(
                    id=v.id,
                    name=v.name,
                    value=v.value,
                    mine=v.created_by == user.id,
                    shared_by=names.get(v.created_by),
                )
                for v in carried[view.text.id].variables
            ],
            own_variables=[
                OwnVariable(
                    id=o.variable.id,
                    name=o.variable.name,
                    shared=o.shared,
                    user_ids=o.user_ids,
                    role_ids=o.role_ids,
                    to=o.to,
                )
                for o in carried[view.text.id].own
            ],
            **shared_fields(view),
        )
        for view in views
    ]


@router.get("/quick-replies", response_model=List[ReplyOut])
def list_replies(
    db: Session = Depends(get_db), user: Usuario = Depends(get_current_user), sharing: bool = Depends(can_share)
) -> List[ReplyOut]:
    """Mine, the ones shared with me and, for who can share, every shared one (`for_me` false: only to manage it)."""
    return _out(db, user, sharing, REPLIES.visible(db, user, sharing))


@router.post("/quick-replies", response_model=ReplyOut, status_code=201)
def create_reply(
    data: ReplyIn,
    db: Session = Depends(get_db),
    user: Usuario = Depends(get_current_user),
    sharing: bool = Depends(can_share),
) -> ReplyOut:
    """409: this user already has that shortcut (capitals and accents don't count)."""
    try:
        return _out(db, user, sharing, [quick_replies.save(db, user, sharing, **data.model_dump())])[0]
    except ERRORS as error:
        raise _http(error) from error


@router.post("/quick-replies/many", status_code=204)
def create_many(
    rows: Annotated[List[PastedIn], Field(min_length=1, max_length=200)],
    db: Session = Depends(get_db),
    user: Usuario = Depends(get_current_user),
    sharing: bool = Depends(can_share),
) -> Response:
    """The pasted ones, all or none. 409: a shortcut twice, or one I already have without `replace`."""
    try:
        quick_replies.save_many(db, user, sharing, [quick_replies.Pasted(**r.model_dump()) for r in rows])
    except ERRORS as error:
        raise _http(error) from error
    return Response(status_code=204)


@router.put("/quick-replies/{reply_id}", response_model=ReplyOut)
def change_reply(
    data: ReplyIn,
    reply_id: int = Path(..., ge=1, le=2**31 - 1),
    db: Session = Depends(get_db),
    user: Usuario = Depends(get_current_user),
    sharing: bool = Depends(can_share),
) -> ReplyOut:
    try:
        return _out(db, user, sharing, [quick_replies.save(db, user, sharing, reply_id=reply_id, **data.model_dump())])[
            0
        ]
    except ERRORS as error:
        raise _http(error) from error


@router.delete("/quick-replies/{reply_id}", status_code=204)
def delete_reply(
    reply_id: int = Path(..., ge=1, le=2**31 - 1),
    db: Session = Depends(get_db),
    user: Usuario = Depends(get_current_user),
    sharing: bool = Depends(can_share),
) -> Response:
    try:
        REPLIES.delete(db, user, sharing, reply_id)
    except ERRORS as error:
        raise _http(error) from error
    return Response(status_code=204)


@router.put("/quick-replies/{reply_id}/variables/{variable_id}", status_code=204)
def answer(
    data: Answer,
    reply_id: int = Path(..., ge=1, le=2**31 - 1),
    variable_id: int = Path(..., ge=1, le=2**31 - 1),
    db: Session = Depends(get_db),
    user: Usuario = Depends(get_current_user),
) -> Response:
    """Whether who receives my reply gets what my variable puts; until I say so they are asked for it. 409: it goes to
    others now."""
    try:
        shared_variables.answer(db, user, REPLIES, reply_id, variable_id, **data.model_dump())
    except ReceiversChanged as error:
        raise HTTPException(
            status_code=409, detail="Cambió quiénes reciben la respuesta: recargá y contestá de nuevo"
        ) from error
    except ERRORS as error:
        raise _http(error) from error
    return Response(status_code=204)


def _writable(
    chat_id: int = Path(..., ge=1, le=2**63 - 1),
    db: Session = Depends(get_db),
    user: Usuario = Depends(get_current_user),
) -> int:
    """The chat, if this user may send there: the send's own check (404/403/409)."""
    try:
        envios.chat_and_route(db, user, lector_de(db, user), chat_id)
    except ContactoError as error:
        raise HTTPException(status_code=error.status, detail=str(error)) from error
    return chat_id


@router.get("/chats/{chat_id}/text-values", response_model=ChatValuesOut)
def chat_values(
    chat_id: int = Depends(_writable), db: Session = Depends(get_db), user: Usuario = Depends(get_current_user)
) -> ChatValuesOut:
    """What the variables put in this chat after somebody changed them there; only those this user can use."""
    nombre, variables = text_variables.chat_values(db, chat_id, quick_replies.usable_variables(db, user))
    return ChatValuesOut(nombre=nombre, variables=variables)


@router.put("/chats/{chat_id}/text-values", status_code=204)
def set_chat_value(
    data: ChatValueIn,
    chat_id: int = Depends(_writable),
    db: Session = Depends(get_db),
    user: Usuario = Depends(get_current_user),
) -> Response:
    """Changed while writing: from now on it is used in this chat, whoever replies. Neither the customer, nor the
    contact, nor the variable itself changes."""
    if data.variable_id is not None and data.variable_id not in quick_replies.usable_variables(db, user):
        raise HTTPException(status_code=404, detail="Variable no encontrada")
    text_variables.set_chat_value(db, user, chat_id, data.variable_id, data.value)
    return Response(status_code=204)
