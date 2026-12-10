"""Odoo notices in the Pricing bell (study §9, §9.5; P8). A job every 5 minutes reads Odoo AS each user, with his own
key (`cliente_para`, the same client as the proxies), and creates his `agenda.*` notices:

- `agenda.tarea_asignada`: he was added to a task's assignees by someone else (`write_uid` is not his uid).
- `agenda.tarea_etapa`: a task he is assigned to moved to another stage, by someone else.
- `agenda.tarea_vence`: a task he is assigned to is due today or overdue (not done or canceled); once per task per day,
  from 09:00 Buenos Aires.
- `agenda.evento_pronto`: an event he attends starts within 15 minutes; all-day events at 09:00 Buenos Aires on their
  day. Not when he declined it.
- `agenda.evento_invitacion`: he was added to an event's attendees by someone else (who created his attendee row).

A notice is `tipo`, `item_id` (the Odoo task or event id: the frontend builds the link from both), `user_id` and a
ready `mensaje`. Nothing else is stored on it, and no key or Odoo error text ever reaches it.

Changes are found without `mail.tracking.value` (internal users may not read it): only records written since the
last check (minus a minute) are read and compared with a small per-user snapshot (`odoo_avisos_registros`). A user's
first run only takes the snapshot. Each notice has a dedupe code, stored once per user and pruned after 30 days.

Changes are read oldest first; when a read hits the limit, the user keeps a (second, id) cursor and the next run
continues from there, so even more changes than the limit in one second (a bulk import) never stall the user.

A user without access (no permission or no usable key), whose Odoo call fails or whose run fails in any other way is
skipped for that run, keeping his last check (the others still run); only counts, and for an unexpected failure the
user id and exception class, are logged. Every Odoo read of a user happens before anything is written for him, and his
snapshot, notices and check commit together once, so a failure leaves nothing half-written.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.models.notificacion import SeveridadNotificacion
from app.models.odoo_aviso import OdooAvisoEnviado, OdooAvisoRegistro, OdooAvisoUsuario
from app.models.usuario import Usuario
from app.services.notificacion_service import NotificacionService, resolver_usuarios_con_algun_permiso
from app.services.odoo.calendario import ASISTENTE, EVENTO, _id_m2o, _nombre_m2o, a_odoo, desde_odoo
from app.services.odoo.credenciales import PERMISO_USAR, OdooCliente, OdooSinAcceso, cliente_para, usuarios_de_uids
from app.services.odoo.rpc import OdooError, OdooNoConfigurado
from app.services.odoo.tareas import CERRADAS, LIMITE, TAREA, dominio_mias

logger = logging.getLogger(__name__)

BA = ZoneInfo("America/Argentina/Buenos_Aires")
INTERVALO_SEGUNDOS = 300
MARGEN = timedelta(minutes=1)
VENTANA = timedelta(minutes=15)
HORA_AVISO = time(9, 0)
RETENCION = timedelta(days=30)

TIPO_ASIGNADA = "agenda.tarea_asignada"
TIPO_ETAPA = "agenda.tarea_etapa"
TIPO_VENCE = "agenda.tarea_vence"
TIPO_PRONTO = "agenda.evento_pronto"
TIPO_INVITACION = "agenda.evento_invitacion"

CAMPOS_TAREA = ["name", "project_id", "stage_id", "user_ids", "write_uid", "write_date", "state"]
CAMPOS_VENCE = ["name", "project_id", "date_deadline"]
CAMPOS_EVENTO = ["name", "start", "stop", "allday", "start_date", "partner_ids", "write_uid", "write_date"]
CAMPOS_ASISTENTE = ["event_id", "state", "create_uid"]
# changes are read oldest first: when a read hits LIMITE, the next run continues from the last change read
ORDEN_CAMBIOS = "write_date asc, id asc"
# Odoo stores write_date with microseconds but answers it truncated to the second, so a backlog is continued per
# second, by id (see `_cambios`)
SEGUNDO = timedelta(seconds=1)

Cursor = Optional[tuple[datetime, int]]

ClienteDe = Callable[[Session, Usuario], OdooCliente]


@dataclass(frozen=True)
class _Aviso:
    tipo: str
    item_id: int
    codigo: str
    mensaje: str


# --- text -------------------------------------------------------------------------------------------------------


def _utc(valor: Optional[datetime]) -> Optional[datetime]:
    if valor is None:
        return None
    return valor if valor.tzinfo else valor.replace(tzinfo=timezone.utc)


def _tarea_texto(tarea: dict) -> str:
    """ "Llamar a Quiroga (Ventas)": the task with its project, when it has one."""
    proyecto = _nombre_m2o(tarea.get("project_id"))
    nombre = tarea.get("name") or ""
    return f"{nombre} ({proyecto})" if proyecto else nombre


def _cuando(evento: dict) -> str:
    """ "10/12 10:30" in Buenos Aires, or "10/12, todo el día"."""
    if evento.get("allday") and evento.get("start_date"):
        dia = datetime.strptime(str(evento["start_date"]), "%Y-%m-%d")
        return f"{dia:%d/%m}, todo el día"
    inicio = desde_odoo(evento.get("start"))
    return inicio.astimezone(BA).strftime("%d/%m %H:%M") if inicio else ""


def _por(texto: str, autor: Any, actores: dict[int, str]) -> str:
    """Appends who did it: the Pricing user when the Odoo user is a twin, otherwise his Odoo name."""
    uid = _id_m2o(autor)
    nombre = actores.get(uid) if uid is not None else None
    nombre = nombre or _nombre_m2o(autor)
    return f"{texto}, por {nombre}" if nombre else texto


def _actores(db: Session, uids: set[int]) -> dict[int, str]:
    """Odoo uid -> the Pricing user's name, for the uids that are twins."""
    mapa = usuarios_de_uids(db, sorted(uids))
    if not mapa:
        return {}
    nombres = dict(db.query(Usuario.id, Usuario.nombre).filter(Usuario.id.in_(list(mapa.values()))).all())
    return {uid: nombres[usuario_id] for uid, usuario_id in mapa.items() if usuario_id in nombres}


# --- one user ---------------------------------------------------------------------------------------------------


def _con_snapshot(campo: str, mio: Any, snapshot: list[int]) -> list:
    """`campo in [mio]`, or also any record of the snapshot (to see that it stopped being mine)."""
    if snapshot:
        return ["|", (campo, "in", [mio]), ("id", "in", snapshot)]
    return [(campo, "in", [mio])]


def _cambios(
    cliente: OdooCliente, modelo: str, base: list, desde: str, cursor: Cursor, campos: list[str]
) -> tuple[list[dict], Cursor]:
    """The changed records matching `base`, oldest first, and where the next run must continue (None: all read).

    Without a cursor: everything written after `desde`. When that read hits LIMITE, the cursor is the second of its
    last change with id 0. With a cursor (second, id): first that second's records after the id, by id (Odoo cannot
    order inside a second the way it answers write_date), then, if that second is done, everything from the next
    second on. A second with more than LIMITE changes is so read LIMITE ids at a time and never stalls the user;
    records read twice are harmless (the snapshot and the dedupe rows absorb them)."""
    tanda: list[dict] = []
    if cursor is None:
        dominio = [("write_date", ">", desde)] + base
    else:
        segundo, ultimo_id = cursor
        en_el_segundo = [
            ("write_date", ">=", a_odoo(segundo)),
            ("write_date", "<", a_odoo(segundo + SEGUNDO)),
            ("id", ">", ultimo_id),
        ]
        tanda = cliente.call(modelo, "search_read", en_el_segundo + base, fields=campos, order="id asc", limit=LIMITE)
        tanda = tanda or []
        if len(tanda) >= LIMITE:
            return tanda, (segundo, tanda[-1]["id"])
        dominio = [("write_date", ">=", a_odoo(segundo + SEGUNDO))] + base
    filas = cliente.call(modelo, "search_read", dominio, fields=campos, order=ORDEN_CAMBIOS, limit=LIMITE) or []
    if len(filas) >= LIMITE:
        ultimo = desde_odoo(filas[-1].get("write_date"))
        if ultimo is not None:
            return tanda + filas, (ultimo, 0)
    return tanda + filas, None


def _cursor(fecha: Optional[datetime], registro_id: Optional[int]) -> Cursor:
    return (_utc(fecha), registro_id or 0) if fecha is not None else None


def _revisar_usuario(db: Session, usuario: Usuario, cliente: OdooCliente, ahora: datetime) -> int:
    """Reads the user's Odoo changes, updates his snapshot and sends his notices. Returns how many were created."""
    estado = db.get(OdooAvisoUsuario, usuario.id)
    primera = estado is None
    previas = {(r.modelo, r.registro_id): r for r in db.query(OdooAvisoRegistro).filter_by(usuario_id=usuario.id).all()}
    uid, partner = cliente.uid, cliente.partner_id
    local = ahora.astimezone(BA)
    desde_las_9 = local.time() >= HORA_AVISO
    desde = None if primera else a_odoo(_utc(estado.revisado_el) - MARGEN)

    # 1. every read first: an Odoo failure leaves nothing half-written for this user
    cursor_tareas: Cursor = None
    cursor_eventos: Cursor = None
    if primera:
        tareas = (
            cliente.call(
                TAREA, "search_read", dominio_mias(uid, None), fields=CAMPOS_TAREA, order=ORDEN_CAMBIOS, limit=LIMITE
            )
            or []
        )
    else:
        snapshot = sorted(i for modelo, i in previas if modelo == "tarea")
        tareas, cursor_tareas = _cambios(
            cliente,
            TAREA,
            _con_snapshot("user_ids", uid, snapshot),
            desde,
            _cursor(estado.tareas_cursor_el, estado.tareas_cursor_id),
            CAMPOS_TAREA,
        )

    eventos: list[dict] = []
    pronto: list[dict] = []
    asistencias: dict[int, dict] = {}
    if partner is not None:
        dominio_eventos: list = [("stop", ">=", a_odoo(ahora))]
        if primera:
            dominio_eventos.append(("partner_ids", "in", [partner]))
            eventos = (
                cliente.call(
                    EVENTO, "search_read", dominio_eventos, fields=CAMPOS_EVENTO, order=ORDEN_CAMBIOS, limit=LIMITE
                )
                or []
            )
        else:
            snapshot = sorted(i for modelo, i in previas if modelo == "evento")
            eventos, cursor_eventos = _cambios(
                cliente,
                EVENTO,
                dominio_eventos + _con_snapshot("partner_ids", partner, snapshot),
                desde,
                _cursor(estado.eventos_cursor_el, estado.eventos_cursor_id),
                CAMPOS_EVENTO,
            )
        if not primera:
            pronto = (
                cliente.call(
                    EVENTO,
                    "search_read",
                    [
                        ("partner_ids", "in", [partner]),
                        ("allday", "=", False),
                        ("start", ">", a_odoo(ahora)),
                        ("start", "<=", a_odoo(ahora + VENTANA)),
                    ],
                    fields=CAMPOS_EVENTO,
                    limit=LIMITE,
                )
                or []
            )
            if desde_las_9:
                pronto += (
                    cliente.call(
                        EVENTO,
                        "search_read",
                        [
                            ("partner_ids", "in", [partner]),
                            ("allday", "=", True),
                            ("start_date", "=", local.date().isoformat()),
                        ],
                        fields=CAMPOS_EVENTO,
                        limit=LIMITE,
                    )
                    or []
                )
            ids = sorted({e["id"] for e in eventos + pronto})
            if ids:
                filas = cliente.call(
                    ASISTENTE,
                    "search_read",
                    [("event_id", "in", ids), ("partner_id", "=", partner)],
                    fields=CAMPOS_ASISTENTE,
                )
                asistencias = {_id_m2o(a.get("event_id")): a for a in filas or []}

    vencen: list[dict] = []
    if not primera and desde_las_9:
        manana = datetime.combine(local.date() + timedelta(days=1), time(0), BA)
        vencen = (
            cliente.call(
                TAREA,
                "search_read",
                [
                    ("user_ids", "in", [uid]),
                    ("state", "not in", list(CERRADAS)),
                    ("date_deadline", "!=", False),
                    ("date_deadline", "<", a_odoo(manana)),
                ],
                fields=CAMPOS_VENCE,
                limit=LIMITE,
            )
            or []
        )

    # 2. compare with the snapshot and build the notices
    autores = {_id_m2o(t.get("write_uid")) for t in tareas} | {_id_m2o(e.get("write_uid")) for e in eventos}
    autores |= {_id_m2o(a.get("create_uid")) for a in asistencias.values()}
    actores = _actores(db, {a for a in autores if a is not None})
    avisos: list[_Aviso] = []

    for tarea in tareas:
        tarea_id = tarea["id"]
        previa = previas.get(("tarea", tarea_id))
        asignado = uid in (tarea.get("user_ids") or [])
        etapa = _id_m2o(tarea.get("stage_id"))
        autor = tarea.get("write_uid")
        if not primera and asignado and _id_m2o(autor) != uid:
            if previa is None:
                texto = f"Te asignaron una tarea: {_tarea_texto(tarea)}"
                codigo = f"tarea_asignada:{tarea_id}"
                avisos.append(_Aviso(TIPO_ASIGNADA, tarea_id, codigo, _por(texto, autor, actores)))
            elif previa.etapa_id != etapa:
                texto = f"Tarea movida a {_nombre_m2o(tarea.get('stage_id')) or 'otra etapa'}: {_tarea_texto(tarea)}"
                codigo = f"tarea_etapa:{tarea_id}:{etapa}:{tarea.get('write_date')}"
                avisos.append(_Aviso(TIPO_ETAPA, tarea_id, codigo, _por(texto, autor, actores)))
        # the snapshot keeps only open tasks he is assigned to
        if asignado and tarea.get("state") not in CERRADAS:
            if previa is None:
                db.add(OdooAvisoRegistro(usuario_id=usuario.id, modelo="tarea", registro_id=tarea_id, etapa_id=etapa))
            else:
                previa.etapa_id = etapa
        elif previa is not None:
            db.delete(previa)

    for evento in eventos:
        evento_id = evento["id"]
        previa = previas.get(("evento", evento_id))
        asiste = partner in (evento.get("partner_ids") or [])
        if not primera and asiste and previa is None:
            mia = asistencias.get(evento_id)
            autor = mia.get("create_uid") if mia else evento.get("write_uid")
            if _id_m2o(autor) != uid:
                texto = f"Te invitaron a un evento: {evento.get('name') or ''}, {_cuando(evento)}"
                codigo = f"evento_invitacion:{evento_id}"
                avisos.append(_Aviso(TIPO_INVITACION, evento_id, codigo, _por(texto, autor, actores)))
        if asiste:
            fin = desde_odoo(evento.get("stop"))
            if previa is None:
                db.add(OdooAvisoRegistro(usuario_id=usuario.id, modelo="evento", registro_id=evento_id, fin=fin))
            else:
                previa.fin = fin
        elif previa is not None:
            db.delete(previa)

    for evento in pronto:
        mia = asistencias.get(evento["id"])
        if mia is not None and mia.get("state") == "declined":
            continue
        nombre = evento.get("name") or ""
        if evento.get("allday"):
            texto, inicio = f"Hoy: {nombre}, todo el día", evento.get("start_date")
        else:
            momento = desde_odoo(evento.get("start"))
            if momento is None:  # Odoo may answer `start: False`: nothing to say when
                continue
            texto, inicio = f"En 15 min: {nombre}, {momento.astimezone(BA):%H:%M}", evento.get("start")
        avisos.append(_Aviso(TIPO_PRONTO, evento["id"], f"evento_pronto:{evento['id']}:{inicio}", texto))

    inicio_hoy = datetime.combine(local.date(), time(0), BA)
    for tarea in vencen:
        vence = desde_odoo(tarea.get("date_deadline"))
        if vence is None:
            continue
        prefijo = "Vence hoy" if vence >= inicio_hoy else "Vencida"
        codigo = f"tarea_vence:{tarea['id']}:{local.date().isoformat()}"
        avisos.append(_Aviso(TIPO_VENCE, tarea["id"], codigo, f"{prefijo}: {_tarea_texto(tarea)}"))

    # 3. send (deduped) and close the check: snapshot, dedupe rows, notices and the check commit together, once
    creados = sum(1 for aviso in avisos if _avisar(db, usuario.id, aviso, ahora))
    if estado is None:
        estado = OdooAvisoUsuario(usuario_id=usuario.id)
        db.add(estado)
    # a backlog left by a read that hit LIMITE goes on from its cursor; the rest is complete up to `ahora`
    estado.revisado_el = ahora
    estado.tareas_cursor_el, estado.tareas_cursor_id = cursor_tareas or (None, None)
    estado.eventos_cursor_el, estado.eventos_cursor_id = cursor_eventos or (None, None)
    db.commit()
    return creados


def _avisar(db: Session, usuario_id: int, aviso: _Aviso, ahora: datetime) -> bool:
    """Adds the notice unless this user already got this code. Nothing commits here: the user's run commits once."""
    ya = db.query(OdooAvisoEnviado.id).filter_by(usuario_id=usuario_id, codigo=aviso.codigo).first()
    if ya is not None:
        return False
    db.add(OdooAvisoEnviado(usuario_id=usuario_id, codigo=aviso.codigo, creado_el=ahora))
    db.flush()
    creada = NotificacionService(db).crear_notificacion(
        user_id=usuario_id,
        tipo=aviso.tipo,
        mensaje=aviso.mensaje,
        severidad=SeveridadNotificacion.INFO,
        item_id=aviso.item_id,
        commit=False,
    )
    return creada is not None


# --- the job ----------------------------------------------------------------------------------------------------


def revisar_avisos(
    db: Session, ahora: Optional[datetime] = None, cliente_de: Optional[ClienteDe] = None
) -> dict[str, int]:
    """One run of the job over every active user with `odoo.calendario_tareas`. Returns (and logs) counts only."""
    ahora = ahora or datetime.now(timezone.utc)
    cliente_de = cliente_de or cliente_para
    db.query(OdooAvisoEnviado).filter(OdooAvisoEnviado.creado_el < ahora - RETENCION).delete(synchronize_session=False)
    db.query(OdooAvisoRegistro).filter(OdooAvisoRegistro.modelo == "evento", OdooAvisoRegistro.fin < ahora).delete(
        synchronize_session=False
    )
    db.commit()

    usuarios = resolver_usuarios_con_algun_permiso(db, permisos_requeridos=[PERMISO_USAR])
    omitidos = creados = 0
    for usuario in usuarios:
        usuario_id = usuario.id
        try:
            creados += _revisar_usuario(db, usuario, cliente_de(db, usuario), ahora)
        except (OdooSinAcceso, OdooError, OdooNoConfigurado):
            db.rollback()
            omitidos += 1
        except Exception as exc:  # noqa: BLE001 - one user's bad data or setup must not stop the others
            # only the class: the message may carry Odoo text or a key
            db.rollback()
            omitidos += 1
            logger.warning("Odoo notices: usuario %d skipped (%s)", usuario_id, type(exc).__name__)
    resultado = {"usuarios": len(usuarios), "omitidos": omitidos, "avisos": creados}
    logger.info("Odoo notices: usuarios=%d omitidos=%d avisos=%d", len(usuarios), omitidos, creados)
    return resultado


def correr_avisos() -> dict[str, int]:
    """Entry point of the background job (`app.main`): one run with its own session."""
    from app.core.database import get_background_db

    with get_background_db() as db:
        return revisar_avisos(db)
