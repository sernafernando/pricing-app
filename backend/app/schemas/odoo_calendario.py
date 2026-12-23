"""Calendar proxy schemas (study §8.3). Times are ISO with a timezone in and out.

No schema or field name here contains "odoo": the P1 guard test treats such names as possible key leaks.
"""

from __future__ import annotations

from datetime import datetime
from typing import List, Literal, Optional

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

# Attendees per event: far above a real meeting, low enough that one request cannot fan out without bound.
MAX_INVITADOS = 100


def _validar_rango(inicio: datetime, fin: datetime, todo_el_dia: bool) -> None:
    """An event ends after it starts; an all-day event may start and end on the same day."""
    if fin < inicio or (fin == inicio and not todo_el_dia):
        raise ValueError("fin debe ser posterior a inicio")


class PersonaEvento(BaseModel):
    """The organizer: the Pricing user when he has an Odoo twin, otherwise Odoo's name."""

    usuario_id: Optional[int] = None
    nombre: Optional[str] = None


class PersonaCalendario(BaseModel):
    """A Pricing user the calendar may invite (one with a live Odoo twin): no email, no key, no Odoo ids."""

    usuario_id: int
    nombre: str


class InvitadoEvento(PersonaEvento):
    """An attendee and his answer (Odoo's `calendar.attendee.state`: needsAction, tentative, declined, accepted)."""

    estado: Optional[str] = None


class EventoCalendarioOut(BaseModel):
    """One calendar event as the logged-in person sees it in Odoo."""

    id: int
    nombre: str
    inicio: Optional[AwareDatetime] = None
    fin: Optional[AwareDatetime] = None
    todo_el_dia: bool = False
    organizador: Optional[PersonaEvento] = None
    invitados: List[InvitadoEvento] = Field(default_factory=list)
    ubicacion: Optional[str] = None
    descripcion: Optional[str] = None
    privado: bool = False
    recurrente: bool = False
    cust_id: Optional[int] = None
    ref: Optional[str] = None
    # The employee file (`rrhh_empleados.id`) the event is about; read only when the request used `legajo_id`.
    legajo_id: Optional[int] = None
    # The organizer let the attendees edit it (Odoo `pricing_edicion` = invitados).
    invitados_editan: bool = False
    # The organizer always; an attendee only when `invitados_editan`.
    puede_editar: bool = False
    # Only the organizer deletes the event or changes `invitados_editan`.
    puede_borrar: bool = False


class EventoCalendarioCrear(BaseModel):
    """A new event. The person is always an attendee; `invitados` are Pricing usuario_ids with an Odoo twin."""

    model_config = ConfigDict(extra="forbid")

    nombre: str = Field(min_length=1, max_length=500)
    inicio: AwareDatetime
    fin: AwareDatetime
    todo_el_dia: bool = False
    invitados: List[int] = Field(default_factory=list, max_length=MAX_INVITADOS)
    ubicacion: Optional[str] = Field(None, max_length=500)
    descripcion: Optional[str] = Field(None, max_length=20000, description="Plain text; stored as escaped HTML")
    privado: Optional[bool] = None
    cust_id: Optional[int] = Field(None, ge=1)
    ref: Optional[str] = Field(None, max_length=100)
    legajo_id: Optional[int] = Field(None, ge=1, description="Needs the legajo ficha's permission (rrhh.ver)")
    invitados_editan: bool = Field(False, description="Attendees may edit it too; by default only the organizer")

    @model_validator(mode="after")
    def _fin_despues(self) -> EventoCalendarioCrear:
        _validar_rango(self.inicio, self.fin, self.todo_el_dia)
        return self


class EventoCalendarioEditar(BaseModel):
    """A change to an event: only the fields sent are written (a drag sends only `inicio` and `fin`)."""

    model_config = ConfigDict(extra="forbid")

    nombre: Optional[str] = Field(None, min_length=1, max_length=500)
    inicio: Optional[AwareDatetime] = None
    fin: Optional[AwareDatetime] = None
    todo_el_dia: Optional[bool] = None
    invitados: Optional[List[int]] = Field(None, max_length=MAX_INVITADOS)
    ubicacion: Optional[str] = Field(None, max_length=500)
    descripcion: Optional[str] = Field(None, max_length=20000)
    privado: Optional[bool] = None
    cust_id: Optional[int] = Field(None, ge=1)
    ref: Optional[str] = Field(None, max_length=100)
    legajo_id: Optional[int] = Field(None, ge=1, description="null unlinks; needs rrhh.ver")
    invitados_editan: Optional[bool] = Field(None, description="Only the organizer may change it")

    @field_validator("nombre", "inicio", "fin", "todo_el_dia", "invitados", "privado", "invitados_editan", mode="after")
    @classmethod
    def _no_null(cls, valor: object) -> object:
        """These fields can be left out, but not cleared."""
        if valor is None:
            raise ValueError("no puede ser null")
        return valor

    @model_validator(mode="after")
    def _fin_despues(self) -> EventoCalendarioEditar:
        """Checked when both ends are sent; a one-sided change is left to Odoo, which keeps start <= stop."""
        if self.inicio is not None and self.fin is not None:
            _validar_rango(self.inicio, self.fin, bool(self.todo_el_dia))
        return self


class RespuestaEvento(BaseModel):
    """The person's answer to an invitation, as Odoo's attendee states."""

    model_config = ConfigDict(extra="forbid")

    estado: Literal["accepted", "declined", "tentative"]


class ResumenCalendarioOut(BaseModel):
    """The top bar's calendar icon: today's own events and the invitations received since the panel was last opened."""

    hoy: int
    nuevos: int
    eventos_hoy: List[EventoCalendarioOut] = Field(default_factory=list)
    eventos_nuevos: List[EventoCalendarioOut] = Field(default_factory=list)
