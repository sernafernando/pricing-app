"""What `{nombre}` and the users' variables put in the mails to one address (owner 30/12: "hacelo en mails también")."""

from __future__ import annotations

from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import AfterValidator
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permiso
from app.core.database import get_db
from app.models.usuario import Usuario
from app.routers.text_variables import MAIL_PERMISSION, PlaceValueIn
from app.schemas.shared_texts import ValuesOut
from app.services import shared_variables, text_variables
from app.services.mail import sugerencias
from app.services.mail.templates import TEMPLATES

router = APIRouter(prefix="/mail/text-values", tags=["mail"], dependencies=[Depends(require_permiso(MAIL_PERMISSION))])

# As it is kept: one address, whatever its capitals.
Address = Annotated[
    str,
    Query(max_length=320, pattern=r"^\s*[^\s@\x00]+@[^\s@\x00]+\s*$"),
    AfterValidator(lambda value: value.strip().lower()),
]


class MailValuesOut(ValuesOut):
    """`nombre`: the changed one. The other two, what is known of the address."""

    contact: Optional[str]  # the person's name
    company: Optional[str]  # the customer's or supplier's, for who may see them


@router.get("", response_model=MailValuesOut)
def mail_values(
    address: Address, db: Session = Depends(get_db), user: Usuario = Depends(get_current_user)
) -> MailValuesOut:
    """Only the variables this user can use, and only what the address suggestions would tell them."""
    who = sugerencias.de_direccion(db, user, address)
    nombre, variables = text_variables.mail_values(db, address, shared_variables.usable(db, user, TEMPLATES))
    return MailValuesOut(
        contact=who.nombre if who else None,
        company=who.empresa if who else None,
        nombre=nombre,
        variables=variables,
    )


@router.put("", status_code=204)
def set_mail_value(
    address: Address,
    data: PlaceValueIn,
    db: Session = Depends(get_db),
    user: Usuario = Depends(get_current_user),
) -> Response:
    """Changed while writing: from now on it is used in every mail to this address, whoever writes. Neither the customer,
    nor the contact, nor the variable itself changes."""
    if data.variable_id is not None and data.variable_id not in shared_variables.usable(db, user, TEMPLATES):
        raise HTTPException(status_code=404, detail="Variable no encontrada")
    text_variables.set_mail_value(db, user, address, data.variable_id, data.value)
    return Response(status_code=204)
