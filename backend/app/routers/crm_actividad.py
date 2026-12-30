"""CRM D4a daily activity per seller (handoffs/crm-d4-plan.md §7), replacing Daniela's ACTIVIDAD_DIARIA sheet.

`crm.cargar_actividad` loads and reads your own days and classifies your own calls; `crm.ver_equipo` reads every
seller's days. A day answers the typed fields when loaded (`estado: cargado`) or `estado: sin_cargar`, and always what
is derived from the seller's calls and their classes (plan §9)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.deps import require_algun_permiso, require_permiso
from app.core.database import get_db
from app.models.usuario import Usuario
from app.models.crm_clasificacion import MARCAS
from app.services import crm_actividad as servicio
from app.services import crm_clasificaciones as clasificaciones
from app.services.permisos_service import PermisosService

router = APIRouter(prefix="/crm", tags=["crm"])

PERMISO_CARGAR = "crm.cargar_actividad"
PERMISO_VER_EQUIPO = "crm.ver_equipo"

Segmento = Literal["CF", "CORPO"]
MAXIMO_CONTADOR = 10_000  # a day's count; above it is a typo, and past INTEGER Postgres would answer a 500
LARGO_OBSERVACIONES = 2000
Contador = Annotated[int, Field(ge=0, le=MAXIMO_CONTADOR)]
Marca = Literal[MARCAS]  # type: ignore[valid-type]  # a class, or no_correspondia on an unanswered chat (owner L5)
Origen = Literal["llamada", "whatsapp", "mail"]


class ActividadCargar(BaseModel):
    """One day of a seller's activity; counters left out are 0. Any other field is a 422: the classified counters
    and nuevos_clientes are derived (plan §9), so a typed value must not look accepted."""

    model_config = ConfigDict(extra="forbid")

    segmento: Segmento
    reuniones: Contador = 0
    emails: Contador = 0
    observaciones: Optional[str] = Field(None, max_length=LARGO_OBSERVACIONES)


class DiaActividad(BaseModel):
    """A day: the loaded fields, or only `fecha` and `estado: sin_cargar` (unset fields are left out)."""

    fecha: date
    estado: Literal["cargado", "sin_cargar"]
    segmento: Optional[Segmento] = None
    reuniones: Optional[int] = None
    emails: Optional[int] = None
    observaciones: Optional[str] = None
    # Never typed (plan §9): the day's Anura calls of the seller's extension (legajo), absent when the seller has
    # none; one counter per class of the seller's classified items; the answered calls still without a class.
    llamadas: Optional[int] = None
    contactos_efectivos: int = 0
    prospectos_nuevos: int = 0
    cotizaciones: int = 0
    seguimientos: int = 0
    incidentes: int = 0
    conversaciones: int = 0  # the seller's WhatsApp conversations (one chat on one day)
    sin_clasificar: int = 0  # answered items without a class plus chats still unanswered and not marked
    # Response time (owner L5), only over chats that required an answer (the customer wrote, not no_correspondia):
    requerian_respuesta: int = 0
    respondidas: int = 0
    respondidas_mail: int = 0  # closed with "Contactado por mail"
    cerradas_sin_respuesta: int = 0  # closed with "Listo (no requiere respuesta)"
    sin_responder: int = 0
    # Medians of minutes to the first reply, WhatsApp and mail apart (crm-mail-tiempo-respuesta S1); null without one.
    # A mail's time counts only for the seller who sent the reply from Pricing (S2).
    mediana_respuesta_whatsapp_min: Optional[float] = None
    mediana_respuesta_mail_min: Optional[float] = None
    # Owner L6: customers whose first purchase is that day on the seller's invoices, and those of them that converted
    # a prospecto still followed up within 90 days.
    nuevos_clientes: int = 0
    conversiones: int = 0


class VendedorActividad(BaseModel):
    usuario_id: int
    nombre: str
    sm_id: Optional[int] = None
    dias: List[DiaActividad]


class SinAtribuir(BaseModel):
    """One day of the sales group's incoming calls that no extension is known to have answered."""

    fecha: date
    llamadas: int


class RespuestaEquipo(BaseModel):
    """The whole team's calls (an internal call between two sellers once: their own days both show it) and response
    time on one day (S1): every conversation once; the mail replies sent outside
    Pricing have no seller and count here as "sin asignar" (S2)."""

    fecha: date
    llamadas: int = 0
    mediana_respuesta_whatsapp_min: Optional[float] = None
    mediana_respuesta_mail_min: Optional[float] = None
    mail_respondidos_sin_asignar: int = 0
    mediana_respuesta_mail_sin_asignar_min: Optional[float] = None


class ActividadEquipo(BaseModel):
    desde: date
    hasta: date
    # "Grupo Ventas (sin atribuir)": only in the whole team's view, days with at least one such call.
    sin_atribuir: List[SinAtribuir] = []
    # Only in the whole team's view: the days with a response time.
    equipo: List[RespuestaEquipo] = []
    vendedores: List[VendedorActividad]


class Item(BaseModel):
    """One item of the seller's day, with its class when it has one: an Anura call (`id` is the call) or a WhatsApp
    conversation (`id` is the chat; `hora` is the customer's first message of the day, no `direccion`; `atendida`
    says whether it got a reply, or only the seller wrote). `pendiente`: it still needs a class or, for an unanswered
    chat, a reply or the mark `no_correspondia`."""

    origen: Origen
    id: int
    hora: Optional[datetime] = None
    contacto: Optional[str] = None
    direccion: Optional[str] = None
    atendida: bool
    clasificable: bool
    pendiente: bool
    # False: a call that adds nothing to `llamadas`: a second record of a call that already had a class, or a record that
    # could not be joined to its call.
    suma: bool = True
    tipo: Optional[Marca] = None
    cust_id: Optional[int] = None
    # WhatsApp only (owner L5): the customer wrote that day and it was not marked no_correspondia; it got a reply;
    # whole minutes from the customer's first message to the reply.
    requiere_respuesta: Optional[bool] = None
    respondida: Optional[bool] = None
    minutos_respuesta: Optional[int] = None
    # A closing mark (no_correspondia / contactado_mail): who set it and when; it may come from the WhatsApp inbox.
    marcado_por: Optional[int] = None
    marcado_at: Optional[datetime] = None
    # WhatsApp only: the system set it, because the customer only wrote "gracias", "ok" or a sticker.
    closed_by_system: bool = False


class ItemsDia(BaseModel):
    fecha: date
    editable: bool  # inside the rolling correction window
    items: List[Item]


class Clasificar(BaseModel):
    tipo: Optional[Marca] = Field(
        ...,
        description=(
            "La clase; o, en un chat sin responder, no_correspondia (listo, no requiere respuesta) o contactado_mail;"
            " null la quita"
        ),
    )
    cust_id: Optional[int] = Field(None, ge=1)


DESCRIPCION_VENDEDOR = "Otro vendedor (su usuario); requiere crm.ver_equipo"


def _vendedor(db: Session, user: Usuario, usuario_id: Optional[int]) -> int:
    """Whose Mi día: your own (needs crm.cargar_actividad), or another seller's with crm.ver_equipo (else a 403; an
    unknown user is a 404)."""
    permisos = PermisosService(db)
    if usuario_id is None or usuario_id == user.id:
        if not permisos.tiene_permiso(user, PERMISO_CARGAR):
            raise HTTPException(status_code=403, detail=f"Permiso requerido: {PERMISO_CARGAR}")
        return user.id
    if not permisos.tiene_permiso(user, PERMISO_VER_EQUIPO):
        raise HTTPException(status_code=403, detail=f"Permiso requerido: {PERMISO_VER_EQUIPO}")
    if db.get(Usuario, usuario_id) is None:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    return usuario_id


def _rechazo(error: servicio.ActividadError) -> HTTPException:
    return HTTPException(status_code=error.status, detail=str(error))


@router.get("/actividad", response_model=ActividadEquipo, response_model_exclude_unset=True)
def listar_actividad(
    desde: date = Query(..., description="Primer día (incluido)"),
    hasta: date = Query(..., description="Último día (incluido); a lo sumo 93 días desde `desde`"),
    usuario_id: Optional[int] = Query(None, ge=1, description="Un solo vendedor; sin crm.ver_equipo, solo el propio"),
    user: Usuario = Depends(require_algun_permiso([PERMISO_CARGAR, PERMISO_VER_EQUIPO])),
    db: Session = Depends(get_db),
) -> ActividadEquipo:
    """Each seller's days in the range: every weekday loaded or `sin_cargar`, weekends only when loaded, nothing
    pending after today. With crm.ver_equipo, the active users linked to a GBP vendedor plus anyone who loaded a day
    in the range; without it, only your own (another `usuario_id` is a 403)."""
    if not PermisosService(db).tiene_permiso(user, PERMISO_VER_EQUIPO):
        if usuario_id is not None and usuario_id != user.id:
            raise HTTPException(status_code=403, detail=f"Permiso requerido: {PERMISO_VER_EQUIPO}")
        usuario_id = user.id
    try:
        return ActividadEquipo.model_validate(servicio.listar(db, desde, hasta, usuario_id))
    except servicio.ActividadError as error:
        raise _rechazo(error) from error


@router.get("/actividad/{fecha}", response_model=DiaActividad, response_model_exclude_unset=True)
def leer_actividad(
    fecha: date,
    usuario_id: Optional[int] = Query(None, ge=1, description=DESCRIPCION_VENDEDOR),
    user: Usuario = Depends(require_algun_permiso([PERMISO_CARGAR, PERMISO_VER_EQUIPO])),
    db: Session = Depends(get_db),
) -> DiaActividad:
    """Your own day, or with crm.ver_equipo another seller's (`usuario_id`), or `{fecha, estado: sin_cargar}`.
    Reading writes nothing."""
    return DiaActividad.model_validate(servicio.leer_dia(db, _vendedor(db, user, usuario_id), fecha))


@router.put("/actividad/{fecha}", response_model=DiaActividad, response_model_exclude_unset=True)
def cargar_actividad(
    fecha: date,
    datos: ActividadCargar,
    user: Usuario = Depends(require_permiso(PERMISO_CARGAR)),
    db: Session = Depends(get_db),
) -> DiaActividad:
    """Load or correct your own day (up to 7 days back; an older or future date is a 422). Answers the saved day."""
    try:
        return DiaActividad.model_validate(servicio.guardar_dia(db, user.id, fecha, datos.model_dump()))
    except servicio.ActividadError as error:
        raise _rechazo(error) from error


@router.get("/actividad/{fecha}/items", response_model=ItemsDia)
def items_actividad(
    fecha: date,
    usuario_id: Optional[int] = Query(None, ge=1, description=DESCRIPCION_VENDEDOR),
    user: Usuario = Depends(require_algun_permiso([PERMISO_CARGAR, PERMISO_VER_EQUIPO])),
    db: Session = Depends(get_db),
) -> ItemsDia:
    """The seller's calls of the day (their extension, through their legajo), oldest first, then their WhatsApp
    conversations, each with its class: yours, or with crm.ver_equipo another seller's (`usuario_id`). Reading writes
    nothing (no read marks)."""
    return ItemsDia.model_validate(clasificaciones.items(db, _vendedor(db, user, usuario_id), fecha))


@router.put("/actividad/{fecha}/items/{origen}/{item_id}", response_model=Item)
def clasificar_item(
    fecha: date,
    origen: Origen,
    item_id: int,
    datos: Clasificar,
    usuario_id: Optional[int] = Query(None, ge=1, description=DESCRIPCION_VENDEDOR),
    user: Usuario = Depends(require_algun_permiso([PERMISO_CARGAR, PERMISO_VER_EQUIPO])),
    db: Session = Depends(get_db),
) -> Item:
    """Classify one of your answered calls or conversations of the day, mark an unanswered chat `no_correspondia`, or
    clear either with `tipo: null`. Someone else's item or another day's is a 404; an unanswered call, a class on an
    unanswered chat, `no_correspondia` on a call or an answered chat, or a day past the 7-day window is a 422. A mail
    item takes only `no_correspondia` ("Listo") while unanswered, or `null` to reopen it.
    With crm.ver_equipo, `usuario_id` acts on another seller's item: the mark is theirs (it counts for them) and the
    audit names you as the one who set it."""
    vendedor = _vendedor(db, user, usuario_id)
    try:
        return Item.model_validate(
            clasificaciones.clasificar(db, vendedor, fecha, origen, item_id, datos.tipo, datos.cust_id, actor=user.id)
        )
    except servicio.ActividadError as error:
        raise _rechazo(error) from error
