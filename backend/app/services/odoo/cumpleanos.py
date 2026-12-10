"""Birthdays as Odoo calendar events (owner L-cumple, handoffs/odoo-setup-tarea.md): one calendar for everyone, where
the birthdays are events and a filter hides them.

- Source: the employee files only (`services/rrhh_cumpleanos.empleados_con_cumpleanos`); Odoo `hr` is not used.
- Who writes: the Pricing SYSTEM operator in Odoo, with its own key (`ODOO_SISTEMA_UID` / `ODOO_SISTEMA_KEY`), the
  owner's exception to "no service user" for system integrations (Q1). Nobody's personal key is used.
- What: one event per person and year, this year and the next (not an Odoo recurrence: Odoo stores each occurrence
  as its own record, up to 720 for a "forever" one). Each is all day, public, free (it blocks nobody's availability),
  has no attendees (no invitation or mail), is tagged "Cumpleaños" (shipped by `pricing_bridge_links` >= 18.0.1.2.0)
  and is linked to its file by `pricing_legajo_id`. Its name has no age, and the birth year never reaches Odoo.
- Odoo stays native: its own calendar shows these public events to every internal user and its own tag filter hides
  them. Nothing in Odoo is overridden.
- `reconciliar` is idempotent: it creates the missing events, rewrites the changed ones and deletes the rest (a leave,
  a removed date, a duplicate). Only the system user's own events from this year on are touched (tagged, or linked to
  a file: one someone untagged in Odoo gets its tag back).
"""

from __future__ import annotations

import calendar as calendario_py
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Iterable

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.schemas.odoo_calendario import EventoCalendarioOut
from app.services.odoo.calendario import EVENTO, SIN_MAILS, a_odoo, desde_odoo
from app.services.odoo.rpc import Identidad, OdooNoConfigurado, cliente
from app.services.rrhh_cumpleanos import empleados_con_cumpleanos

CANAL = "odoo_cumpleanos"
ETIQUETA = "Cumpleaños"
TIPO_EVENTO = "calendar.event.type"
CAMPOS_SYNC = ["name", "start_date", "pricing_legajo_id", "categ_ids"]
CAMPOS_LISTA = ["name", "start", "stop", "allday"]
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
    editar: list[tuple[int, Cumple]] = field(default_factory=list)
    borrar: list[int] = field(default_factory=list)


# --- pure -------------------------------------------------------------------------------------------------------


def _en_anio(nacimiento: date, anio: int) -> date:
    """The birthday in `anio`; a 29 February one falls on 28 February in a common year."""
    dia = min(nacimiento.day, calendario_py.monthrange(anio, nacimiento.month)[1])
    return date(anio, nacimiento.month, dia)


def deseados(personas: Iterable[Persona], hoy: date) -> dict[tuple[int, int], Cumple]:
    """(legajo id, year) -> the event it should have, for this year and the next."""
    resultado: dict[tuple[int, int], Cumple] = {}
    for legajo_id, nombre, apellido, nacimiento in personas:
        for anio in (hoy.year, hoy.year + 1):
            resultado[(legajo_id, anio)] = Cumple(
                legajo_id, f"{ETIQUETA}: {nombre} {apellido}".strip(), _en_anio(nacimiento, anio)
            )
    return resultado


def planificar(deseado: dict[tuple[int, int], Cumple], existentes: list[dict[str, Any]], etiqueta_id: int) -> Plan:
    """What to create, rewrite and delete so that Odoo holds exactly `deseado` (first event kept per key). An event
    someone untagged in Odoo is rewritten with its tag back, never duplicated."""
    plan = Plan()
    vistos: set[tuple[int, int]] = set()
    for fila in sorted(existentes, key=lambda f: f["id"]):
        legajo_id = fila.get("pricing_legajo_id") or None
        inicio = date.fromisoformat(str(fila["start_date"])) if fila.get("start_date") else None
        clave = (legajo_id, inicio.year) if legajo_id and inicio else None
        if clave is None or clave not in deseado or clave in vistos:
            plan.borrar.append(fila["id"])
            continue
        vistos.add(clave)
        quiero = deseado[clave]
        sin_etiqueta = etiqueta_id not in (fila.get("categ_ids") or [])
        if fila.get("name") != quiero.nombre or inicio != quiero.fecha or sin_etiqueta:
            plan.editar.append((fila["id"], quiero))
    plan.crear = [deseado[clave] for clave in sorted(deseado) if clave not in vistos]
    return plan


def _valores_cambio(cumple: Cumple, etiqueta_id: int) -> dict[str, Any]:
    """A rewrite: name and day, and the tag back in case someone removed it in Odoo."""
    dia = cumple.fecha.isoformat()
    return {"name": cumple.nombre, "start_date": dia, "stop_date": dia, "categ_ids": [(6, 0, [etiqueta_id])]}


def valores(cumple: Cumple, etiqueta_id: int) -> dict[str, Any]:
    """A new birthday event: all day, public, free, without attendees, tagged and linked to its file."""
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
    """The "Cumpleaños" tag's id; `OdooNoConfigurado` when the addon that ships it is not upgraded yet."""
    filas = _llamar(identidad, TIPO_EVENTO, "search_read", [("name", "=", ETIQUETA)], fields=["name"], limit=1)
    if not filas:
        raise OdooNoConfigurado(FALTA_ETIQUETA)
    return int(filas[0]["id"])


def personas(db: Session) -> list[Persona]:
    """The employee files with a birthday, read in one short query."""
    filas = empleados_con_cumpleanos(db).order_by(None).all()
    return [(e.id, e.nombre or "", e.apellido or "", e.fecha_nacimiento) for e in filas]


def sincronizar(gente: list[Persona], hoy: date) -> dict[str, int]:
    """Makes Odoo hold exactly this year's and next year's birthday events of `gente`."""
    identidad = identidad_sistema()
    etiqueta = etiqueta_id(identidad)
    existentes = _llamar(
        identidad,
        EVENTO,
        "search_read",
        # Only the system user's own events; tagged OR linked to a file, so one someone untagged in Odoo is still found.
        [
            ("user_id", "=", identidad.uid),
            ("start", ">=", a_odoo_fecha(date(hoy.year, 1, 1))),
            "|",
            ("categ_ids", "in", [etiqueta]),
            ("pricing_legajo_id", "!=", False),
        ],
        fields=CAMPOS_SYNC,
    )
    plan = planificar(deseados(gente, hoy), existentes or [], etiqueta)
    if plan.crear:
        _llamar(identidad, EVENTO, "create", [valores(c, etiqueta) for c in plan.crear], context=SIN_MAILS)
    for evento_id, cumple in plan.editar:
        _llamar(identidad, EVENTO, "write", [evento_id], _valores_cambio(cumple, etiqueta), context=SIN_MAILS)
    if plan.borrar:
        _llamar(identidad, EVENTO, "unlink", plan.borrar)
    return {"creados": len(plan.crear), "editados": len(plan.editar), "borrados": len(plan.borrar)}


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
    """Wakes the `odoo.cumpleanos` job when the caller's transaction commits (a file was created, edited or left);
    a no-op off Postgres (tests on SQLite)."""
    if db.get_bind().dialect.name != "postgresql":
        return
    db.execute(text("SELECT pg_notify(:canal, '')"), {"canal": CANAL})
