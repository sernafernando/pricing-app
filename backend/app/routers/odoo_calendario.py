"""Calendar proxy: `/api/odoo/calendario` (study §8.3, tests §8.5).

Every call goes to Odoo AS the logged-in person, with his own key: `get_odoo_cliente` builds the client from the
session user only, and no request parameter can name whose key is used. Odoo's own rights and record rules decide
what he sees and may do. All endpoints need `odoo.calendario_tareas`; seeing other users' events (`usuarios` other
than oneself) also needs `odoo.ver_equipo`. The one exception is `GET /cumpleanos` (L-cumple): it needs only the
Calendario module's own permission (`calendario.ver`, owner 21/12) and reads the birthday events with the Pricing system
operator's key (`ODOO_SISTEMA_*`), never the person's. The Calendario screen's own reads (`/resumen`, `/cumpleanos`,
`/eventos` without `cust_id`/`legajo_id`) need `calendario.ver` too.

`cust_id` / `ref` / `legajo_id` map to `pricing_cust_id` / `pricing_ref` / `pricing_legajo_id` (`cust_id`/`ref` also
need `clientes.ver`, `legajo_id` needs `rrhh.ver`), fields of the Odoo module `pricing_bridge_links` (§8.2, §10), sent
to Odoo only when the request uses them. The calendar needs that module >= 18.0.1.1.0 installed: every call reads or
writes its `pricing_edicion`, the organizer's choice of who may edit an event in Pricing; this API enforces it (and
organizer-only delete) itself, while Odoo keeps its native rules. Times are ISO with a timezone in
and out (UTC out; the frontend shows Buenos Aires time).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response, status
from pydantic import AwareDatetime
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permiso
from app.core.database import get_db
from app.core.secretos import SecretoIlegible, SecretosNoConfigurados
from app.models.usuario import Usuario
from app.schemas.odoo_calendario import (
    EventoCalendarioCrear,
    EventoCalendarioEditar,
    EventoCalendarioOut,
    PersonaCalendario,
    RespuestaEvento,
    ResumenCalendarioOut,
)
from app.services.odoo import calendario as servicio
from app.services.odoo import cumpleanos
from app.services.odoo.credenciales import (
    PERMISO_GESTIONAR,
    PERMISO_USAR,
    OdooCliente,
    OdooSinAcceso,
    cliente_para,
    personas_invitables,
)
from app.services.odoo.rpc import (
    OdooCredencialesInvalidas,
    OdooError,
    OdooNoConfigurado,
    OdooNoExiste,
    OdooNoResponde,
    OdooPermiso,
    OdooValidacion,
)
from app.services.permisos_modulos import PERMISO_CALENDARIO
from app.services.permisos_service import verificar_permiso

router = APIRouter(prefix="/odoo/calendario", tags=["odoo-calendario"])

PERMISO_EQUIPO = "odoo.ver_equipo"
# The permission that opens the legajo ficha (`GET /rrhh/empleados/{id}`): without it nobody may list or link events
# by employee file (study §10; the same gate as the tasks' `legajo_id`).
PERMISO_LEGAJO = "rrhh.ver"
# The customer file's permission: listing events by customer (`?cust_id=`) needs it, like the tasks' `?cust_id=`.
PERMISO_CLIENTES = "clientes.ver"

SIN_CLAVE = "No tenés una clave de Odoo activa."
SIN_PERMISO_ODOO = "No tenés permiso en Odoo para eso."
NO_EXISTE = "No existe en Odoo o no lo podés ver."
NO_RESPONDE = "Odoo no responde, probá en un rato."
CLAVE_RECHAZADA = "Odoo rechazó tu clave; pedí que la renueven."
NO_CONFIGURADO = "Odoo no está configurado."
ERROR_ODOO = "Odoo devolvió un error, probá en un rato."
# Without the system operator's key (`ODOO_SISTEMA_UID` / `ODOO_SISTEMA_KEY`): whoever manages Odoo users
# (`usuarios.gestionar_odoo`) is told what is missing; everybody else, whom to ask.
CUMPLEANOS_OFF = "Los cumpleaños todavía no están disponibles; avisale a sistemas."
CUMPLEANOS_OFF_GESTION = (
    "Falta la clave del operador de sistema de Odoo (ODOO_SISTEMA_UID / ODOO_SISTEMA_KEY): pedila a sistemas."
)
CLAVE_SISTEMA_RECHAZADA = "Odoo rechazó la clave de sistema de los cumpleaños; avisale a sistemas."
SISTEMA_SIN_PERMISO = "Odoo no le deja a la clave de sistema leer los cumpleaños; avisale a sistemas."
RANGO_LARGO = "El rango no puede pasar de 62 días."
# The longest range a calendar view asks for (a month grid is 6 weeks); longer is refused before Odoo.
MAX_DIAS_CUMPLEANOS = 62


def get_odoo_cliente(
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(require_permiso(PERMISO_USAR)),
) -> OdooCliente:
    """The session user's own Odoo client (P1 `cliente_para`); 403 without a usable key, 503 if Odoo is off."""
    try:
        return cliente_para(db, current_user)
    except OdooSinAcceso as error:
        raise HTTPException(status.HTTP_403_FORBIDDEN, SIN_CLAVE) from error
    except (SecretosNoConfigurados, SecretoIlegible) as error:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, NO_CONFIGURADO) from error


@contextmanager
def _errores_odoo() -> Iterator[None]:
    """Odoo's typed errors -> HTTP (study §8.1). Only Odoo's own validation message reaches the person."""
    try:
        yield
    except servicio.InvitadosSinCuenta as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error
    except servicio.SoloOrganizador as error:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(error)) from error
    except OdooSinAcceso as error:
        # e.g. a key re-issue disabled the user mid-request (P2): no usable key now
        raise HTTPException(status.HTTP_403_FORBIDDEN, SIN_CLAVE) from error
    except OdooPermiso as error:
        raise HTTPException(status.HTTP_403_FORBIDDEN, SIN_PERMISO_ODOO) from error
    except OdooNoExiste as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NO_EXISTE) from error
    except OdooValidacion as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, error.mensaje_odoo) from error
    except OdooNoResponde as error:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, NO_RESPONDE) from error
    except OdooCredencialesInvalidas as error:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, CLAVE_RECHAZADA) from error
    except OdooNoConfigurado as error:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, NO_CONFIGURADO) from error
    except OdooError as error:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, ERROR_ODOO) from error


def _exigir_permiso(db: Session, usuario: Usuario, permiso: str) -> None:
    """403 naming the permission unless the person has it; checked before any Odoo call."""
    if not verificar_permiso(db, usuario, permiso):
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Permiso requerido: {permiso}")


def _exigir_permiso_legajo(db: Session, usuario: Usuario) -> None:
    """403 unless the person may open the legajo ficha; checked before any Odoo call."""
    _exigir_permiso(db, usuario, PERMISO_LEGAJO)


def _mio_id(db: Session, usuario: Usuario) -> Optional[int]:
    """None with the team view; otherwise the person, so a single event must be theirs (organizer or attendee)."""
    return None if verificar_permiso(db, usuario, PERMISO_EQUIPO) else usuario.id


def _usuarios(texto: Optional[str]) -> Optional[list[int]]:
    """`"1,2"` -> [1, 2]; 422 when it is not a list of ids."""
    if texto is None:
        return None
    try:
        return [int(parte) for parte in texto.split(",") if parte.strip()]
    except ValueError as error:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "usuarios: lista de ids separados por coma"
        ) from error


@router.get("/personas", response_model=List[PersonaCalendario])
def listar_personas(
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(require_permiso(PERMISO_USAR)),
) -> List[PersonaCalendario]:
    """The other active Pricing users with a live Odoo twin, by name: whom the attendee and team pickers offer. Read
    from Pricing only (no Odoo call, so no own key needed); no emails, keys or Odoo ids."""
    return [
        PersonaCalendario(usuario_id=uid, nombre=nombre) for uid, nombre in personas_invitables(db, current_user.id)
    ]


_CALENDARIO = [Depends(require_permiso(PERMISO_CALENDARIO))]


def _calendario_si_es_la_vista(
    cust_id: Optional[int] = Query(None),
    legajo_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> None:
    """The Calendario screen's own listing needs `calendario.ver`; the events of a customer or legajo file (`cust_id`,
    `legajo_id`) keep that file's permission only, so hiding the screen never hides them from the file."""
    if cust_id is None and legajo_id is None:
        _exigir_permiso(db, current_user, PERMISO_CALENDARIO)


def _ahora() -> datetime:
    return datetime.now(timezone.utc)


@router.get("/resumen", response_model=ResumenCalendarioOut, dependencies=_CALENDARIO)
def resumen(
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
    cliente: OdooCliente = Depends(get_odoo_cliente),
) -> ResumenCalendarioOut:
    """The top bar's calendar icon (owner: "un ícono de calendario que anuncie ahí los eventos nuevos y cuantos
    eventos tenés para el día"): the person's own events of today (Buenos Aires; organizer or attendee) and the
    invitations from someone else received since the panel was last opened (`POST /resumen/visto`; never opened ->
    since the key was issued). Read with the person's own key and reused for 60 s; Odoo errors answer like the rest
    of the calendar (the icon then shows no badge)."""
    with _errores_odoo():
        return servicio.resumen_calendario(db, cliente, current_user.id, _ahora())


@router.post("/resumen/visto", status_code=status.HTTP_204_NO_CONTENT, dependencies=_CALENDARIO)
def marcar_resumen_visto(
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(require_permiso(PERMISO_USAR)),
) -> Response:
    """The person opened the icon's panel: invitations received until now stop counting as new. No Odoo call."""
    servicio.marcar_visto(db, current_user.id, _ahora())
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/eventos",
    response_model=List[EventoCalendarioOut],
    dependencies=[Depends(_calendario_si_es_la_vista)],
)
def listar_eventos(
    desde: AwareDatetime = Query(..., description="ISO con zona horaria"),
    hasta: AwareDatetime = Query(..., description="ISO con zona horaria"),
    usuarios: Optional[str] = Query(None, description="usuario_ids separados por coma"),
    cust_id: Optional[int] = Query(None, ge=1, description="Needs clientes.ver"),
    legajo_id: Optional[int] = Query(None, ge=1, description="Needs rrhh.ver"),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
    cliente: OdooCliente = Depends(get_odoo_cliente),
) -> List[EventoCalendarioOut]:
    """Events overlapping [desde, hasta) that the person may see in Odoo (at most 500).

    Without `odoo.ver_equipo` only the person's own events (those they attend) are returned, whatever the filters;
    naming anyone else in `usuarios` answers 403. With it, `usuarios` narrows to those users' events and leaving it
    out returns every event the person's twin may read; Odoo still hides other people's private events. `cust_id`
    narrows to events linked to that customer (with the customer file's permission, `clientes.ver`), and `legajo_id`
    (with the legajo ficha's permission) to an employee file.
    """
    if cust_id is not None:
        _exigir_permiso(db, current_user, PERMISO_CLIENTES)
    if legajo_id is not None:
        _exigir_permiso_legajo(db, current_user)
    usuario_ids = _usuarios(usuarios)
    if not verificar_permiso(db, current_user, PERMISO_EQUIPO):
        # Without the team view the person only ever sees events they attend: naming anyone else is refused, and
        # leaving `usuarios` out (or filtering only by `cust_id`) still narrows to their own partner.
        if usuario_ids and any(u != current_user.id for u in usuario_ids):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Permiso requerido: {PERMISO_EQUIPO}")
        usuario_ids = [current_user.id]
    with _errores_odoo():
        return servicio.listar_eventos(db, cliente, desde, hasta, usuario_ids, cust_id, legajo_id)


@router.get("/cumpleanos", response_model=List[EventoCalendarioOut], dependencies=_CALENDARIO)
def listar_cumpleanos(
    desde: AwareDatetime = Query(..., description="ISO con zona horaria"),
    hasta: AwareDatetime = Query(..., description="ISO con zona horaria"),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> List[EventoCalendarioOut]:
    """The birthday events overlapping [desde, hasta), for any user with the Calendario module's own permission
    (`calendario.ver`, owner 21/12), with or without an Odoo account: they are read with the Pricing system operator's
    own key, never the person's. Read-only rows (no organizer, attendees or edit rights). 503 when the system key or the
    "Cumpleaños" tag is missing; 422 for a range longer than 62 days."""
    if hasta - desde > timedelta(days=MAX_DIAS_CUMPLEANOS):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, RANGO_LARGO)
    with _errores_odoo():
        try:
            return cumpleanos.listar(desde, hasta)
        except cumpleanos.SistemaNoConfigurado as error:
            gestiona = verificar_permiso(db, current_user, PERMISO_GESTIONAR)
            mensaje = CUMPLEANOS_OFF_GESTION if gestiona else CUMPLEANOS_OFF
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, mensaje) from error
        except OdooCredencialesInvalidas as error:
            # The system operator's key, not the person's: never "pedí que renueven tu clave".
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, CLAVE_SISTEMA_RECHAZADA) from error
        except OdooPermiso as error:
            # Odoo's rights of the system operator, not the person's: never "No tenés permiso en Odoo".
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, SISTEMA_SIN_PERMISO) from error


@router.get("/eventos/{evento_id}", response_model=EventoCalendarioOut)
def leer_evento(
    evento_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
    cliente: OdooCliente = Depends(get_odoo_cliente),
) -> EventoCalendarioOut:
    """One event, as its listing row (the bell opens events by id, study §9.5). 404 when it is gone or Odoo hides it;
    without `odoo.ver_equipo` also when the person neither organizes nor attends it, as the listing would not show it.
    """
    with _errores_odoo():
        return servicio.leer_evento(db, cliente, evento_id, _mio_id(db, current_user))


@router.post("/eventos", response_model=EventoCalendarioOut, status_code=status.HTTP_201_CREATED)
def crear_evento(
    datos: EventoCalendarioCrear,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
    cliente: OdooCliente = Depends(get_odoo_cliente),
) -> EventoCalendarioOut:
    """Creates an event as the person, who is always an attendee. Odoo sends no invitation mails (bell only in v1).

    `invitados` are Pricing usuario_ids; any without an Odoo twin answers 422 naming them. `cust_id`/`ref` need the
    customer file's permission (`clientes.ver`) and `legajo_id` the legajo ficha's. By default only the organizer edits
    it; `invitados_editan` lets the attendees edit it too.
    """
    if {"cust_id", "ref"} & datos.model_fields_set:
        _exigir_permiso(db, current_user, PERMISO_CLIENTES)
    if datos.legajo_id is not None:
        _exigir_permiso_legajo(db, current_user)
    with _errores_odoo():
        return servicio.crear_evento(db, cliente, datos)


@router.patch("/eventos/{evento_id}", response_model=EventoCalendarioOut)
def editar_evento(
    datos: EventoCalendarioEditar,
    evento_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
    cliente: OdooCliente = Depends(get_odoo_cliente),
) -> EventoCalendarioOut:
    """Changes only the fields sent (a drag sends only `inicio` and `fin`). Only the organizer edits, or an attendee
    when the organizer let attendees edit (403 otherwise, a rule of Pricing's own: Odoo keeps its native rules).
    Without `odoo.ver_equipo` an event the person neither organizes nor attends is 404, as in GET. Only the organizer
    changes `invitados_editan` (403 otherwise). A new `invitados` list from an attendee always keeps the organizer
    (422 if Odoo hides the organizer's contact).
    Sending `cust_id`/`ref` (even null) needs `clientes.ver`; `legajo_id` (even null, to unlink) the legajo ficha's."""
    if {"cust_id", "ref"} & datos.model_fields_set:
        _exigir_permiso(db, current_user, PERMISO_CLIENTES)
    if "legajo_id" in datos.model_fields_set:
        _exigir_permiso_legajo(db, current_user)
    with _errores_odoo():
        return servicio.editar_evento(db, cliente, evento_id, datos, _mio_id(db, current_user))


@router.delete("/eventos/{evento_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
def borrar_evento(
    evento_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
    cliente: OdooCliente = Depends(get_odoo_cliente),
) -> Response:
    """Deletes the event; only its organizer may (403 otherwise, even with `odoo.ver_equipo`). Without
    `odoo.ver_equipo` an event the person neither organizes nor attends is 404, as in GET."""
    with _errores_odoo():
        servicio.borrar_evento(db, cliente, evento_id, _mio_id(db, current_user))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch("/eventos/{evento_id}/respuesta", response_model=EventoCalendarioOut)
def responder_evento(
    datos: RespuestaEvento,
    evento_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
    cliente: OdooCliente = Depends(get_odoo_cliente),
) -> EventoCalendarioOut:
    """The person accepts, declines or answers "maybe" (`accepted`/`declined`/`tentative`) to an event he is invited
    to. Odoo's own attendee action runs on his attendee row only, with his own key; any attendee may answer, whoever
    may edit the event. 404 when he is not an attendee. Answers with the event row."""
    with _errores_odoo():
        return servicio.responder_evento(db, cliente, evento_id, datos.estado)
