"""Birthdays as Odoo calendar events (owner L-cumple, handoffs/odoo-setup-tarea.md): one calendar for everyone, where
the birthdays are events and a filter hides them.

- Source: the employee files only (`services/rrhh_cumpleanos.empleados_con_cumpleanos`); Odoo `hr` is not used.
- Who writes: the Pricing SYSTEM operator in Odoo, with its own key (`ODOO_SISTEMA_UID` / `ODOO_SISTEMA_KEY`), the
  owner's exception to "no service user" for system integrations (Q1). Nobody's personal key is used.
- What: one NATIVE Odoo yearly recurrence per person, bounded to `ANIOS` occurrences from this year's birthday (an
  open-ended one would make Odoo store up to 720 records). Each occurrence is all day, public, free (it blocks nobody's
  availability), has no attendees (no invitation or mail), is tagged "Cumpleaños" (the `pricing_bridge_links` data
  record) and is linked to its file by `pricing_legajo_id`. Its name has no age, and the birth
  year never reaches Odoo. A 29 February birthday recurs on 28 February (a yearly rule on the 29th skips 3 years in 4).
- Odoo stays native: its own calendar shows these public events to every internal user and its own tag filter hides
  them. Nothing in Odoo is overridden.
- Ownership: only the system user's own events that carry the tag AND a file link, from this year on, are touched;
  plus the system user's tagged events with NO link (orphans of a series whose linking failed, which only the
  operator writes), deleted on every run.
- `reconciliar` is idempotent and runs daily (and when a file changes): a person whose series is missing, renamed, on
  another day, split in several series, not a recurrence, or ending before next year gets those events deleted and a
  fresh series; files that are gone (a leave, a removed date) lose theirs. Past years are history and stay.
"""

from __future__ import annotations

import logging

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Iterable

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.schemas.odoo_calendario import EventoCalendarioOut
from app.services.odoo.calendario import EVENTO, SIN_MAILS, a_odoo, desde_odoo
from app.services.odoo.rpc import Identidad, OdooError, OdooNoConfigurado, cliente
from app.services.rrhh_cumpleanos import empleados_con_cumpleanos

logger = logging.getLogger(__name__)

JOB = "odoo.cumpleanos"
ETIQUETA = "Cumpleaños"
TIPO_EVENTO = "calendar.event.type"
CAMPOS_SYNC = ["name", "start_date", "pricing_legajo_id", "recurrence_id"]
CAMPOS_LISTA = ["name", "start", "stop", "allday"]
ANIOS = 10  # occurrences per series; the daily reconcile starts a new one before it runs out
FALTA_ETIQUETA = 'Odoo has no "Cumpleaños" event tag: upgrade pricing_bridge_links (-u) to 18.0.1.2.0'

Persona = tuple[int, str, str, date]  # (legajo id, nombre, apellido, fecha de nacimiento)


class SistemaNoConfigurado(OdooNoConfigurado):
    """`ODOO_SISTEMA_UID` / `ODOO_SISTEMA_KEY` unset: the system integrations are off."""


@dataclass(frozen=True)
class Cumple:
    legajo_id: int
    nombre: str
    fecha: date


@dataclass
class Plan:
    crear: list[Cumple] = field(default_factory=list)
    borrar: list[int] = field(default_factory=list)


# --- pure -------------------------------------------------------------------------------------------------------


def _ancla(nacimiento: date, anio: int) -> date:
    """The series' day in `anio`; a 29 February birthday is anchored on 28 February, every year."""
    dia = 28 if (nacimiento.month, nacimiento.day) == (2, 29) else nacimiento.day
    return date(anio, nacimiento.month, dia)


def deseados(personas: Iterable[Persona], hoy: date) -> dict[int, Cumple]:
    """legajo id -> the series it should have, starting on this year's birthday."""
    return {
        legajo_id: Cumple(legajo_id, f"{ETIQUETA}: {nombre} {apellido}".strip(), _ancla(nacimiento, hoy.year))
        for legajo_id, nombre, apellido, nacimiento in personas
    }


def _id_m2o(valor: Any) -> Any:
    return valor[0] if isinstance(valor, (list, tuple)) and valor else None


def _serie_buena(filas: list[dict[str, Any]], quiero: Cumple, hoy: date) -> bool:
    """One recurrence, the right name, on the right day every year, and still running next year."""
    recurrencias = {_id_m2o(f.get("recurrence_id")) for f in filas}
    if len(recurrencias) != 1 or None in recurrencias:
        return False
    dias = [date.fromisoformat(str(f["start_date"])) for f in filas if f.get("start_date")]
    if len(dias) != len(filas) or any(f.get("name") != quiero.nombre for f in filas):
        return False
    if any((d.month, d.day) != (quiero.fecha.month, quiero.fecha.day) for d in dias):
        return False
    return max(d.year for d in dias) >= hoy.year + 1


def planificar(deseado: dict[int, Cumple], existentes: list[dict[str, Any]], hoy: date) -> Plan:
    """What to delete and which series to create so that Odoo holds exactly one good series per wanted file."""
    por_legajo: dict[int, list[dict[str, Any]]] = {}
    for fila in existentes:
        por_legajo.setdefault(fila.get("pricing_legajo_id"), []).append(fila)
    plan = Plan()
    buenas: set[int] = set()
    for legajo_id, filas in por_legajo.items():
        quiero = deseado.get(legajo_id)
        if quiero is not None and _serie_buena(filas, quiero, hoy):
            buenas.add(legajo_id)
        else:
            plan.borrar.extend(f["id"] for f in filas)
    plan.crear = [deseado[legajo] for legajo in sorted(deseado) if legajo not in buenas]
    plan.borrar.sort()
    return plan


def valores(cumple: Cumple, etiqueta_id: int) -> dict[str, Any]:
    """A new series: a native Odoo yearly recurrence of `ANIOS` all-day, public, free events without attendees,
    tagged and linked to its file."""
    dia = cumple.fecha.isoformat()
    return {
        "name": cumple.nombre,
        "allday": True,
        "start_date": dia,
        "stop_date": dia,
        "privacy": "public",
        "show_as": "free",
        "partner_ids": [(6, 0, [])],
        "categ_ids": [(6, 0, [etiqueta_id])],
        "pricing_legajo_id": cumple.legajo_id,
        "recurrency": True,
        "rrule_type": "yearly",
        "interval": 1,
        "end_type": "count",
        "count": ANIOS,
    }


# --- Odoo calls, as the system operator --------------------------------------------------------------------------


def identidad_sistema() -> Identidad:
    """The system operator's Odoo identity (its repr hides the key); `SistemaNoConfigurado` when unset."""
    if not settings.ODOO_SISTEMA_UID or not settings.ODOO_SISTEMA_KEY:
        raise SistemaNoConfigurado("ODOO_SISTEMA_UID / ODOO_SISTEMA_KEY are not set")
    return Identidad(int(settings.ODOO_SISTEMA_UID), settings.ODOO_SISTEMA_KEY)


def _llamar(identidad: Identidad, model: str, method: str, *args: Any, **kwargs: Any) -> Any:
    return cliente().execute_kw(identidad, model, method, args, kwargs)


def etiqueta_id(identidad: Identidad) -> int:
    """The "Cumpleaños" tag's id (the `pricing_bridge_links` data record); `OdooNoConfigurado` when the addon that
    ships it is not upgraded yet. Found by name: a plain internal user cannot read `ir.model.data` (AccessError on
    CT110), so the xml id cannot be resolved with the system operator's key."""
    filas = _llamar(
        identidad, TIPO_EVENTO, "search_read", [("name", "=", ETIQUETA)], fields=["name"], order="id asc", limit=2
    )
    if not filas:
        raise OdooNoConfigurado(FALTA_ETIQUETA)
    if len(filas) > 1:
        # Someone made another tag with that name in Odoo: the addon's record is the oldest one.
        logger.warning(
            "odoo.cumpleanos: more than one Cumpleaños tag in Odoo; using the oldest (id %s)", filas[0]["id"]
        )
    return int(filas[0]["id"])


def personas(db: Session) -> list[Persona]:
    """The employee files with a birthday, read in one short query."""
    filas = empleados_con_cumpleanos(db).order_by(None).all()
    return [(e.id, e.nombre or "", e.apellido or "", e.fecha_nacimiento) for e in filas]


def _huerfanos(identidad: Identidad, etiqueta: int) -> list[int]:
    """The system user's tagged events WITHOUT a file link: occurrences of a series whose linking failed (only the
    operator writes those). The sync never sees them otherwise (tag AND link), so every run deletes them."""
    filas = _llamar(
        identidad,
        EVENTO,
        "search_read",
        [("user_id", "=", identidad.uid), ("categ_ids", "in", [etiqueta]), ("pricing_legajo_id", "=", False)],
        fields=["id"],
    )
    return [int(f["id"]) for f in filas or []]


def _deshacer_serie(identidad: Identidad, evento_id: int, recurrencia: Any, etiqueta: int) -> None:
    """Deletes a series that could not be linked: by its recurrence when it is known, else its first event by id plus
    the orphans. Best effort: what a failure here leaves behind, the next run's orphan sweep removes."""
    try:
        if recurrencia:
            ids = list(_llamar(identidad, EVENTO, "search", [("recurrence_id", "=", recurrencia)]) or [evento_id])
        else:
            ids = [evento_id] + [h for h in _huerfanos(identidad, etiqueta) if h != evento_id]
        _llamar(identidad, EVENTO, "unlink", ids)
    except OdooError:
        logger.warning("odoo.cumpleanos: could not delete a series left unlinked (event %s)", evento_id)


def _crear_serie(identidad: Identidad, cumple: Cumple, etiqueta: int) -> None:
    """Creates the series, then links every occurrence to its file: Odoo generates the occurrences by copying the
    first one, and `pricing_legajo_id` is `copy=False`. Until that write only the first occurrence is linked: if a
    step after the create fails, the series is deleted (`_deshacer_serie`) before the error goes on."""
    creado = _llamar(identidad, EVENTO, "create", valores(cumple, etiqueta), context=SIN_MAILS)
    evento_id = int(creado[0] if isinstance(creado, list) else creado)
    recurrencia = None
    try:
        leidos = _llamar(identidad, EVENTO, "read", [evento_id], fields=["recurrence_id"])
        recurrencia = _id_m2o(leidos[0].get("recurrence_id")) if leidos else None
        ids = [evento_id]
        if recurrencia:
            ids = list(_llamar(identidad, EVENTO, "search", [("recurrence_id", "=", recurrencia)]) or ids)
        _llamar(identidad, EVENTO, "write", ids, {"pricing_legajo_id": cumple.legajo_id})
    except OdooError:
        _deshacer_serie(identidad, evento_id, recurrencia, etiqueta)
        raise


def sincronizar(gente: list[Persona], hoy: date) -> dict[str, int]:
    """Makes Odoo hold exactly one good yearly series per person of `gente` (see the module docstring)."""
    identidad = identidad_sistema()
    etiqueta = etiqueta_id(identidad)
    existentes = _llamar(
        identidad,
        EVENTO,
        "search_read",
        [
            ("user_id", "=", identidad.uid),
            ("categ_ids", "in", [etiqueta]),
            ("pricing_legajo_id", "!=", False),
            ("start", ">=", a_odoo_fecha(date(hoy.year, 1, 1))),
        ],
        fields=CAMPOS_SYNC,
    )
    plan = planificar(deseados(gente, hoy), existentes or [], hoy)
    plan.borrar = sorted(set(plan.borrar) | set(_huerfanos(identidad, etiqueta)))
    if plan.borrar:
        _llamar(identidad, EVENTO, "unlink", plan.borrar)
    for cumple in plan.crear:
        _crear_serie(identidad, cumple, etiqueta)
    return {"creados": len(plan.crear), "borrados": len(plan.borrar)}


def reconciliar(db: Session, hoy: date) -> dict[str, int]:
    """Reads the files, then syncs Odoo (`sincronizar`)."""
    identidad_sistema()  # refuses before reading the files when the system key is unset
    return sincronizar(personas(db), hoy)


def a_odoo_fecha(dia: date) -> str:
    """Midnight UTC of `dia` as Odoo's naive string (the lower bound of the synced years)."""
    return f"{dia.isoformat()} 00:00:00"


def listar(desde: datetime, hasta: datetime) -> list[EventoCalendarioOut]:
    """The birthday events overlapping [desde, hasta), read with the system key, as read-only rows."""
    identidad = identidad_sistema()
    etiqueta = etiqueta_id(identidad)
    filas = _llamar(
        identidad,
        EVENTO,
        "search_read",
        [
            ("user_id", "=", identidad.uid),
            ("categ_ids", "in", [etiqueta]),
            ("start", "<", a_odoo(hasta)),
            ("stop", ">", a_odoo(desde)),
        ],
        fields=CAMPOS_LISTA,
        order="start asc",
    )
    return [
        EventoCalendarioOut(
            id=fila["id"],
            nombre=fila.get("name") or "",
            inicio=desde_odoo(fila.get("start")),
            fin=desde_odoo(fila.get("stop")),
            todo_el_dia=bool(fila.get("allday")),
        )
        for fila in filas or []
    ]


def notificar(db: Session) -> None:
    """Asks the worker for an `odoo.cumpleanos` run when the caller's transaction commits (a file was created, edited
    or left). The job is daily, so a bare notify after today's slot would wait until tomorrow: the request goes through
    the runtime's own `requested` flag instead, which runs the job on the next pass whatever its schedule and is cleared
    only after a successful run. It also bumps `detail.pedidos`, so a run sees a request that arrived during its Odoo
    calls (`pedidos`) and goes again. A no-op off Postgres (tests on SQLite)."""
    if db.get_bind().dialect.name != "postgresql":
        return
    db.execute(
        text(
            "INSERT INTO worker_job_state (name, state, detail) "
            "VALUES (:name, 'requested', jsonb_build_object('pedidos', 1)) "
            "ON CONFLICT (name) DO UPDATE SET state = 'requested', "
            "detail = COALESCE(worker_job_state.detail, '{}'::jsonb) || jsonb_build_object("
            "'pedidos', COALESCE((worker_job_state.detail->>'pedidos')::bigint, 0) + 1)"
        ),
        {"name": JOB},
    )
    db.execute(text("SELECT pg_notify('worker_jobs', :name)"), {"name": JOB})


def pedidos(db: Session) -> int:
    """How many runs were requested so far (`notificar`); 0 off Postgres."""
    if db.get_bind().dialect.name != "postgresql":
        return 0
    valor = db.execute(
        text("SELECT (detail->>'pedidos')::bigint FROM worker_job_state WHERE name = :name"), {"name": JOB}
    ).scalar()
    return int(valor or 0)
