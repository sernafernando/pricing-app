"""CRM D4a daily activity (handoffs/crm-d4-plan.md §7): each seller loads their own day; the team view lists every
seller's weekdays, loaded or `sin_cargar`. Weekends appear only when loaded (Saturdays are not required) and days
after today are never pending. `llamadas` is never typed: each day counts the Anura calls of the seller's extension
(legajo → `anura_cuenta_id`, D4a 2b). Four queries per listing, whatever the number of sellers: the sellers, the loaded
rows, their extensions and the range's calls."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.constants import BUSINESS_TIMEZONE
from app.models.anura import AnuraLlamada
from app.models.crm_actividad import CONTADORES, CrmActividadDiaria
from app.models.rrhh_empleado import RRHHEmpleado
from app.models.usuario import Usuario

MAX_DIAS = 93
DIAS_CORRECCION = 7  # rolling window for loading or correcting a past day (owner 10/12)
CARGADO = "cargado"
SIN_CARGAR = "sin_cargar"


class ActividadError(Exception):
    """A request the rules refuse, with the HTTP status to answer."""

    def __init__(self, status: int, mensaje: str) -> None:
        super().__init__(mensaje)
        self.status = status


def hoy() -> date:
    """Today in the business timezone (Buenos Aires)."""
    return datetime.now(ZoneInfo(BUSINESS_TIMEZONE)).date()


def validar_rango(desde: date, hasta: date) -> None:
    """`desde` up to `hasta`, both included, at most MAX_DIAS days."""
    if desde > hasta:
        raise ActividadError(422, "'desde' no puede ser posterior a 'hasta'")
    if (hasta - desde).days + 1 > MAX_DIAS:
        raise ActividadError(422, f"El rango no puede superar {MAX_DIAS} días")


def dia_cargado(fila: CrmActividadDiaria) -> dict[str, Any]:
    """A loaded day as the API answers it."""
    return {
        "fecha": fila.fecha,
        "estado": CARGADO,
        "segmento": fila.segmento,
        **{c: getattr(fila, c) for c in CONTADORES},
        "observaciones": fila.observaciones,
    }


def dia_sin_cargar(fecha: date) -> dict[str, Any]:
    return {"fecha": fecha, "estado": SIN_CARGAR}


def _fila(db: Session, usuario_id: int, fecha: date) -> CrmActividadDiaria | None:
    return db.execute(
        select(CrmActividadDiaria).where(CrmActividadDiaria.usuario_id == usuario_id, CrmActividadDiaria.fecha == fecha)
    ).scalar_one_or_none()


def _cuentas(db: Session, usuario_ids: list[int]) -> dict[int, int]:
    """Each user's Anura extension, through their legajo (D4 §6); users without legajo or extension are left out."""
    if not usuario_ids:
        return {}
    filas = db.execute(
        select(RRHHEmpleado.usuario_id, RRHHEmpleado.anura_cuenta_id).where(
            RRHHEmpleado.usuario_id.in_(usuario_ids), RRHHEmpleado.anura_cuenta_id.isnot(None)
        )
    )
    return {usuario_id: cuenta for usuario_id, cuenta in filas}


def _llamadas(db: Session, cuentas: list[int], desde: date, hasta: date) -> dict[tuple[int, date], int]:
    """How many Anura calls (incoming and outgoing) each extension had on each business day of the range: one query,
    counted here by the Buenos Aires day so a late call stays on its own day."""
    if not cuentas:
        return {}
    zona = ZoneInfo(BUSINESS_TIMEZONE)
    inicio = datetime.combine(desde, time.min, zona)
    fin = datetime.combine(hasta + timedelta(days=1), time.min, zona)
    filas = db.execute(
        select(AnuraLlamada.cuenta_id, AnuraLlamada.fecha).where(
            AnuraLlamada.cuenta_id.in_(cuentas), AnuraLlamada.fecha >= inicio, AnuraLlamada.fecha < fin
        )
    )
    conteo: Counter[tuple[int, date]] = Counter()
    for cuenta, momento in filas:
        momento = momento.replace(tzinfo=UTC) if momento.tzinfo is None else momento  # a driver may hand it back naive
        conteo[(cuenta, momento.astimezone(zona).date())] += 1
    return conteo


def _con_llamadas(dia: dict[str, Any], cuenta: int | None, llamadas: dict[tuple[int, date], int]) -> dict[str, Any]:
    """The day with its calls; a seller without an extension carries no `llamadas` at all (never typed, D4a 2b)."""
    if cuenta is not None:
        dia["llamadas"] = llamadas.get((cuenta, dia["fecha"]), 0)
    return dia


def _propio(db: Session, usuario_id: int, dia: dict[str, Any]) -> dict[str, Any]:
    cuenta = _cuentas(db, [usuario_id]).get(usuario_id)
    llamadas = _llamadas(db, [cuenta], dia["fecha"], dia["fecha"]) if cuenta is not None else {}
    return _con_llamadas(dia, cuenta, llamadas)


def leer_dia(db: Session, usuario_id: int, fecha: date) -> dict[str, Any]:
    """The user's own day, or `sin_cargar`, with the day's calls of their extension."""
    fila = _fila(db, usuario_id, fecha)
    return _propio(db, usuario_id, dia_cargado(fila) if fila else dia_sin_cargar(fecha))


def guardar_dia(db: Session, usuario_id: int, fecha: date, datos: dict[str, Any]) -> dict[str, Any]:
    """Upsert the user's own day (up to DIAS_CORRECCION days back, for corrections); a future date is refused. The audit keeps who
    changed it last and when."""
    if fecha > hoy():
        raise ActividadError(422, "No se puede cargar actividad de un día futuro")
    if fecha < hoy() - timedelta(days=DIAS_CORRECCION):
        raise ActividadError(422, f"Solo se puede corregir la actividad de los últimos {DIAS_CORRECCION} días")

    def completar(fila: CrmActividadDiaria) -> CrmActividadDiaria:
        for campo, valor in datos.items():
            setattr(fila, campo, valor)
        fila.actualizado_por = usuario_id
        fila.actualizado_at = datetime.now(UTC)
        return fila

    fila = _fila(db, usuario_id, fecha)
    if fila is None:
        try:
            with db.begin_nested():  # only this insert rolls back if it loses the race
                fila = completar(CrmActividadDiaria(usuario_id=usuario_id, fecha=fecha))
                db.add(fila)
        except IntegrityError:
            # A double click: the other request inserted this day first (its unique pair); this one updates it.
            fila = _fila(db, usuario_id, fecha)
    completar(fila)
    db.commit()
    db.refresh(fila)
    return _propio(db, usuario_id, dia_cargado(fila))


def _vendedores(db: Session, desde: date, hasta: date, usuario_id: int | None) -> list[Usuario]:
    """One user when `usuario_id` is given; otherwise the active users linked to a GBP vendedor plus anyone who loaded
    a day in the range."""
    consulta = select(Usuario)
    if usuario_id is not None:
        consulta = consulta.where(Usuario.id == usuario_id)
    else:
        cargaron = select(CrmActividadDiaria.usuario_id).where(CrmActividadDiaria.fecha.between(desde, hasta))
        consulta = consulta.where(or_(Usuario.activo.is_(True) & Usuario.sm_id.isnot(None), Usuario.id.in_(cargaron)))
    return list(db.execute(consulta.order_by(Usuario.nombre, Usuario.id)).scalars())


def _dias(desde: date, hasta: date, cargados: dict[date, CrmActividadDiaria], tope: date) -> list[dict[str, Any]]:
    dias = []
    fecha = desde
    while fecha <= hasta:
        if fecha in cargados:
            dias.append(dia_cargado(cargados[fecha]))
        elif fecha.weekday() < 5 and fecha <= tope:
            dias.append(dia_sin_cargar(fecha))
        fecha += timedelta(days=1)
    return dias


def listar(db: Session, desde: date, hasta: date, usuario_id: int | None) -> dict[str, Any]:
    """Each seller's days in the range: weekdays loaded or `sin_cargar`, weekends only when loaded, nothing pending
    after today. `usuario_id` narrows to one user (404 when unknown); None is the whole team."""
    validar_rango(desde, hasta)
    vendedores = _vendedores(db, desde, hasta, usuario_id)
    if usuario_id is not None and not vendedores:
        raise ActividadError(404, "Usuario no encontrado")
    filas = db.execute(
        select(CrmActividadDiaria).where(
            CrmActividadDiaria.usuario_id.in_([v.id for v in vendedores]),
            CrmActividadDiaria.fecha.between(desde, hasta),
        )
    ).scalars()
    por_usuario: dict[int, dict[date, CrmActividadDiaria]] = {}
    for fila in filas:
        por_usuario.setdefault(fila.usuario_id, {})[fila.fecha] = fila
    tope = hoy()
    cuentas = _cuentas(db, [v.id for v in vendedores])
    llamadas = _llamadas(db, sorted(set(cuentas.values())), desde, hasta)
    return {
        "desde": desde,
        "hasta": hasta,
        "vendedores": [
            {
                "usuario_id": v.id,
                "nombre": v.nombre,
                "sm_id": v.sm_id,
                "dias": [
                    _con_llamadas(d, cuentas.get(v.id), llamadas)
                    for d in _dias(desde, hasta, por_usuario.get(v.id, {}), tope)
                ],
            }
            for v in vendedores
        ],
    }
