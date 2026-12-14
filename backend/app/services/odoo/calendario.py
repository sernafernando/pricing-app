"""The calendar proxy (study §8.3): Pricing's calendar screens read and write Odoo's `calendar.event` AS the logged-in
person, with his own key (`OdooCliente` from P1). Odoo's own rights and record rules decide what he sees and may do;
nothing here widens them.

- Times: Odoo stores naive UTC strings "YYYY-MM-DD HH:MM:SS"; the API takes and returns timezone-aware datetimes
  (the frontend shows them in America/Argentina/Buenos_Aires).
- Descriptions: the API speaks plain text; Odoo stores HTML. Text going in is escaped (newlines become <br>), HTML
  coming out is stripped back to text.
- The calendar needs the Odoo module `pricing_bridge_links` >= 18.0.1.1.0: every read names `pricing_edicion` and every
  create writes it (who may edit: the organizer only, or the attendees too). Deploy `-u pricing_bridge_links` before
  this backend. Its customer/employee link fields (`pricing_cust_id` / `pricing_ref` / `pricing_legajo_id`, §8.2) are
  still named only when the request itself uses `cust_id` / `ref` / `legajo_id`.
- Not in v1: recurrence rules and alarms (recurring events come back as their stored occurrences).
"""

from __future__ import annotations

import html
import re
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from typing import Any, Iterable, Optional, Sequence

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.constants import BUSINESS_TIMEZONE
from app.models.odoo_credencial import OdooCredencial
from app.schemas.odoo_calendario import (
    EventoCalendarioCrear,
    EventoCalendarioEditar,
    EventoCalendarioOut,
    InvitadoEvento,
    PersonaEvento,
    ResumenCalendarioOut,
)
from app.services.odoo.credenciales import OdooCliente, partners_de, usuarios_de_partners
from app.services.odoo.rpc import OdooNoExiste, OdooValidacion

EVENTO = "calendar.event"
ASISTENTE = "calendar.attendee"
LIMITE = 500
FORMATO_ODOO = "%Y-%m-%d %H:%M:%S"
SIN_MAILS = {"no_mail_to_attendees": True}
CAMPOS = [
    "name",
    "start",
    "stop",
    "allday",
    "user_id",
    "attendee_ids",
    "location",
    "description",
    "privacy",
    "recurrency",
    "pricing_edicion",  # pricing_bridge_links >= 18.0.1.1.0: who may edit (organizer only, or attendees too)
]
EDICION_ORGANIZADOR = "organizador"
EDICION_INVITADOS = "invitados"
# `pricing_bridge_links` fields, read only when the request itself uses them: the customer link with `cust_id`/`ref`,
# the employee link only with `legajo_id`, which the router gates by `rrhh.ver` (so a customer filter never reveals
# which employee an event is about).
VINCULO_CLIENTE = ["pricing_cust_id", "pricing_ref"]
VINCULO_LEGAJO = ["pricing_legajo_id"]


def campos_vinculo(cliente: bool, legajo: bool) -> list[str]:
    return (VINCULO_CLIENTE if cliente else []) + (VINCULO_LEGAJO if legajo else [])


def vinculo_de(cambios: dict[str, Any]) -> list[str]:
    """The link fields a create/edit body touched, to read back."""
    return campos_vinculo("cust_id" in cambios or "ref" in cambios, "legajo_id" in cambios)


class InvitadosSinCuenta(ValueError):
    """Some invited Pricing users have no Odoo twin to invite."""

    def __init__(self, usuario_ids: Sequence[int]) -> None:
        self.usuario_ids = sorted(usuario_ids)
        super().__init__(f"Estos usuarios no tienen cuenta en Odoo: {', '.join(str(u) for u in self.usuario_ids)}.")


class SoloOrganizador(PermissionError):
    """Only the organizer deletes an event or chooses whether its attendees may edit it (owner 10/12)."""


# --- pure mapping -----------------------------------------------------------------------------------------------


def a_odoo(momento: datetime) -> str:
    """Aware datetime -> Odoo's naive UTC string."""
    return momento.astimezone(timezone.utc).strftime(FORMATO_ODOO)


def desde_odoo(valor: Any) -> Optional[datetime]:
    """Odoo's naive UTC string (or False) -> aware UTC datetime (or None)."""
    if not valor:
        return None
    return datetime.strptime(str(valor), FORMATO_ODOO).replace(tzinfo=timezone.utc)


def texto_a_html(texto: str) -> str:
    """Plain text -> HTML Odoo can store: escaped, newlines as <br>."""
    return html.escape(texto).replace("\r\n", "\n").replace("\n", "<br>")


_SALTOS = re.compile(r"<br\s*/?>|</p\s*>|</div\s*>|</li\s*>", re.IGNORECASE)
_ETIQUETAS = re.compile(r"<[^>]+>")


def html_a_texto(valor: Any) -> Optional[str]:
    """Odoo's HTML (or False) -> plain text (or None)."""
    if not valor:
        return None
    texto = html.unescape(_ETIQUETAS.sub("", _SALTOS.sub("\n", str(valor)))).strip()
    return texto or None


def _id_m2o(valor: Any) -> Optional[int]:
    return int(valor[0]) if isinstance(valor, (list, tuple)) and valor else None


def _nombre_m2o(valor: Any) -> Optional[str]:
    return str(valor[1]) if isinstance(valor, (list, tuple)) and len(valor) > 1 else None


def dominio_eventos(
    desde: datetime,
    hasta: datetime,
    partner_ids: Optional[Sequence[int]],
    cust_id: Optional[int],
    legajo_id: Optional[int] = None,
    sin_organizador: Optional[int] = None,
) -> list:
    """Events overlapping [desde, hasta), optionally of some attendees and/or linked to a customer or employee.
    `sin_organizador` leaves out one organizer's events (the system operator's birthdays, listed apart)."""
    dominio: list = [("start", "<", a_odoo(hasta)), ("stop", ">", a_odoo(desde))]
    if partner_ids is not None:
        dominio.append(("partner_ids", "in", list(partner_ids)))
    if cust_id is not None:
        dominio.append(("pricing_cust_id", "=", cust_id))
    if legajo_id is not None:
        dominio.append(("pricing_legajo_id", "=", legajo_id))
    if sin_organizador is not None:
        dominio.append(("user_id", "!=", sin_organizador))
    return dominio


def valores_evento(cambios: dict[str, Any], partner_ids: Optional[list[int]]) -> dict[str, Any]:
    """The API's fields that were sent -> Odoo `calendar.event` values. `partner_ids` replaces the attendees."""
    valores: dict[str, Any] = {}
    if "nombre" in cambios:
        valores["name"] = cambios["nombre"]
    if "inicio" in cambios:
        valores["start"] = a_odoo(cambios["inicio"])
    if "fin" in cambios:
        valores["stop"] = a_odoo(cambios["fin"])
    if "todo_el_dia" in cambios:
        valores["allday"] = bool(cambios["todo_el_dia"])
    if "ubicacion" in cambios:
        valores["location"] = cambios["ubicacion"] or False
    if "descripcion" in cambios:
        valores["description"] = texto_a_html(cambios["descripcion"]) if cambios["descripcion"] else False
    if cambios.get("privado") is not None:
        valores["privacy"] = "private" if cambios["privado"] else "public"
    if cambios.get("invitados_editan") is not None:
        valores["pricing_edicion"] = EDICION_INVITADOS if cambios["invitados_editan"] else EDICION_ORGANIZADOR
    if "cust_id" in cambios:
        valores["pricing_cust_id"] = cambios["cust_id"] if cambios["cust_id"] is not None else False
    if "ref" in cambios:
        valores["pricing_ref"] = cambios["ref"] or False
    if "legajo_id" in cambios:
        valores["pricing_legajo_id"] = cambios["legajo_id"] if cambios["legajo_id"] is not None else False
    if partner_ids is not None:
        valores["partner_ids"] = [(6, 0, partner_ids)]
    return valores


def _organizadores(db: Session, uids: Iterable[int]) -> dict[int, int]:
    """Odoo res.users id -> Pricing usuario_id, for the organizers that are twins."""
    uids = list(set(uids))
    if not uids:
        return {}
    filas = (
        db.query(OdooCredencial.odoo_user_id, OdooCredencial.usuario_id)
        .filter(OdooCredencial.odoo_user_id.in_(uids))
        .all()
    )
    return {uid: usuario_id for uid, usuario_id in filas}


def filas_evento(
    db: Session,
    mi_uid: int,
    eventos: list[dict],
    asistentes: list[dict],
    vinculo: Sequence[str] = (),
    mi_partner: Optional[int] = None,
) -> list[EventoCalendarioOut]:
    """Odoo rows (events + their attendee rows) -> API rows, with twins shown as Pricing usuario_ids.

    The organizer may edit and delete; an attendee (`mi_partner` among them) may edit only when the organizer let
    attendees edit (`pricing_edicion` = invitados) and never deletes. Pricing's API enforces this; Odoo itself keeps its
    native rules (owner 10/12)."""
    por_id = {a["id"]: a for a in asistentes}
    partners = [p for p in (_id_m2o(a.get("partner_id")) for a in asistentes) if p is not None]
    usuario_de_partner = usuarios_de_partners(db, partners)
    usuario_de_uid = _organizadores(db, [u for u in (_id_m2o(e.get("user_id")) for e in eventos) if u is not None])

    filas: list[EventoCalendarioOut] = []
    for evento in eventos:
        uid = _id_m2o(evento.get("user_id"))
        organizador = None
        if uid is not None:
            organizador = (
                PersonaEvento(usuario_id=usuario_de_uid[uid])
                if uid in usuario_de_uid
                else PersonaEvento(nombre=_nombre_m2o(evento.get("user_id")))
            )
        invitados: list[InvitadoEvento] = []
        asisto = False
        for asistente_id in evento.get("attendee_ids") or []:
            asistente = por_id.get(asistente_id)
            if asistente is None:
                continue
            partner = _id_m2o(asistente.get("partner_id"))
            asisto = asisto or (mi_partner is not None and partner == mi_partner)
            estado = asistente.get("state") or None
            if partner in usuario_de_partner:
                invitados.append(InvitadoEvento(usuario_id=usuario_de_partner[partner], estado=estado))
            else:
                invitados.append(InvitadoEvento(nombre=_nombre_m2o(asistente.get("partner_id")), estado=estado))
        organizo = uid is not None and uid == mi_uid
        invitados_editan = evento.get("pricing_edicion") == EDICION_INVITADOS
        filas.append(
            EventoCalendarioOut(
                id=evento["id"],
                nombre=evento.get("name") or "",
                inicio=desde_odoo(evento.get("start")),
                fin=desde_odoo(evento.get("stop")),
                todo_el_dia=bool(evento.get("allday")),
                organizador=organizador,
                invitados=invitados,
                ubicacion=evento.get("location") or None,
                descripcion=html_a_texto(evento.get("description")),
                privado=evento.get("privacy") == "private",
                recurrente=bool(evento.get("recurrency")),
                cust_id=(evento.get("pricing_cust_id") or None) if "pricing_cust_id" in vinculo else None,
                ref=(evento.get("pricing_ref") or None) if "pricing_ref" in vinculo else None,
                legajo_id=(evento.get("pricing_legajo_id") or None) if "pricing_legajo_id" in vinculo else None,
                invitados_editan=invitados_editan,
                puede_editar=organizo or (invitados_editan and asisto),
                puede_borrar=organizo,
            )
        )
    return filas


# --- Odoo calls -------------------------------------------------------------------------------------------------


def _con_asistentes(
    db: Session, cliente: OdooCliente, eventos: list[dict], vinculo: Sequence[str]
) -> list[EventoCalendarioOut]:
    """Reads every attendee row of `eventos` in ONE extra call and maps the rows."""
    return filas_evento(db, cliente.uid, eventos, _asistentes(cliente, eventos), vinculo, cliente.partner_id)


def _asistentes(cliente: OdooCliente, eventos: list[dict]) -> list[dict]:
    """The attendee rows (`partner_id`, `state`) of `eventos`, in one call."""
    ids = sorted({a for e in eventos for a in (e.get("attendee_ids") or [])})
    if not ids:
        return []
    return cliente.call(ASISTENTE, "search_read", [("id", "in", ids)], fields=["partner_id", "state"]) or []


def _fuera_de_pricing(db: Session, asistentes: list[dict]) -> list[int]:
    """The attendees' partners with no Pricing user: the API cannot name them, so a new list keeps them."""
    partners = list(dict.fromkeys(p for p in (_id_m2o(a.get("partner_id")) for a in asistentes) if p is not None))
    de_pricing = usuarios_de_partners(db, partners)
    return [p for p in partners if p not in de_pricing]


def _leer_odoo(cliente: OdooCliente, evento_id: int, vinculo: Sequence[str]) -> dict:
    """The raw Odoo row of one event (with its `user_id`), or `OdooNoExiste`."""
    eventos = cliente.call(EVENTO, "read", [evento_id], fields=CAMPOS + list(vinculo))
    if not eventos:
        raise OdooNoExiste(f"{EVENTO}.read", "missing")
    return eventos[0]


def _leer(db: Session, cliente: OdooCliente, evento_id: int, vinculo: Sequence[str]) -> EventoCalendarioOut:
    return _con_asistentes(db, cliente, [_leer_odoo(cliente, evento_id, vinculo)], vinculo)[0]


def _exigir_mio(fila: EventoCalendarioOut, mio_id: Optional[int]) -> None:
    """With `mio_id` (no team view) an event that person neither organizes nor attends is reported as missing,
    like the listing, which never shows it either."""
    if mio_id is None:
        return
    personas = [fila.organizador] + list(fila.invitados) if fila.organizador else list(fila.invitados)
    if all(p.usuario_id != mio_id for p in personas):
        raise OdooNoExiste(f"{EVENTO}.read", "not an event of the person")


def _partners_invitados(db: Session, cliente: OdooCliente, invitados: Sequence[int]) -> list[int]:
    """The person's own partner first, then each invited user's twin partner; refuses users without a twin."""
    pedidos = list(dict.fromkeys(invitados))
    mapa = partners_de(db, pedidos)
    faltan = [u for u in pedidos if u not in mapa]
    if faltan:
        raise InvitadosSinCuenta(faltan)
    partners: list[int] = [cliente.partner_id] if cliente.partner_id is not None else []
    for usuario_id in pedidos:
        if mapa[usuario_id] not in partners:
            partners.append(mapa[usuario_id])
    return partners


def _partner_organizador(cliente: OdooCliente, uid: Optional[int]) -> Optional[int]:
    """The partner of the event's organizer (`uid`, the event's `user_id`), which an attendee's new list must keep;
    None when the event has no organizer. Odoo answering no partner for an organizer is refused (422), never a silent
    drop."""
    if uid is None:
        return None
    usuarios = cliente.call("res.users", "read", [uid], fields=["partner_id"])
    partner = _id_m2o(usuarios[0].get("partner_id")) if usuarios else None
    if partner is None:
        raise OdooValidacion(
            "res.users.read", "No se pudo leer el contacto del organizador; no se cambiaron los asistentes."
        )
    return partner


def listar_eventos(
    db: Session,
    cliente: OdooCliente,
    desde: datetime,
    hasta: datetime,
    usuario_ids: Optional[Sequence[int]] = None,
    cust_id: Optional[int] = None,
    legajo_id: Optional[int] = None,
) -> list[EventoCalendarioOut]:
    """Events between `desde` and `hasta` the person may see, optionally of some users (their twin partners). The
    system operator's events (the birthdays, L-cumple) are left out: everyone reads them apart, `cumpleanos.listar`."""
    partners = None
    if usuario_ids is not None:
        mapa = partners_de(db, usuario_ids)
        partners = sorted(set(mapa.values()))
    vinculo = campos_vinculo(cust_id is not None, legajo_id is not None)
    eventos = cliente.call(
        EVENTO,
        "search_read",
        dominio_eventos(desde, hasta, partners, cust_id, legajo_id, settings.ODOO_SISTEMA_UID or None),
        fields=CAMPOS + vinculo,
        limit=LIMITE,
        order="start asc",
    )
    return _con_asistentes(db, cliente, eventos or [], vinculo)


def crear_evento(db: Session, cliente: OdooCliente, datos: EventoCalendarioCrear) -> EventoCalendarioOut:
    """Creates the event with the person always invited; Odoo's invitation mails are off (bell only in v1)."""
    cambios = datos.model_dump(exclude={"invitados"}, exclude_none=True)
    valores = valores_evento(cambios, _partners_invitados(db, cliente, datos.invitados))
    creado = cliente.call(EVENTO, "create", valores, context=SIN_MAILS)
    evento_id = creado[0] if isinstance(creado, list) else creado
    return _leer(db, cliente, int(evento_id), vinculo_de(cambios))


def editar_evento(
    db: Session,
    cliente: OdooCliente,
    evento_id: int,
    datos: EventoCalendarioEditar,
    mio_id: Optional[int] = None,
) -> EventoCalendarioOut:
    """Writes only the fields that were sent; a new `invitados` list replaces the Pricing attendees (the person stays,
    so does the organizer when an attendee sends it, and so do the guests outside Pricing, whom the API cannot name). With `mio_id` (no team view) someone else's event is missing before
    anything is written. Changing `invitados_editan` is the organizer's alone; any other change, the attendee list
    included, needs `puede_editar` (the organizer, or an attendee when the organizer allowed it), else
    `SoloOrganizador`. Pricing enforces this itself: Odoo keeps its native rules (owner 10/12)."""
    cambios = datos.model_dump(exclude_unset=True)
    evento = _leer_odoo(cliente, evento_id, ())
    asistentes = _asistentes(cliente, [evento])
    fila = filas_evento(db, cliente.uid, [evento], asistentes, (), cliente.partner_id)[0]
    _exigir_mio(fila, mio_id)
    if "invitados_editan" in cambios and not fila.puede_borrar:
        raise SoloOrganizador("Solo el organizador elige si los invitados pueden editar el evento.")
    if not fila.puede_editar:
        raise SoloOrganizador("Solo el organizador (o los invitados, si él lo permite) puede editar el evento.")
    invitados = cambios.pop("invitados", None)
    partners = None
    if invitados is not None:
        partners = _partners_invitados(db, cliente, invitados)
        organizador = None if fila.puede_borrar else _partner_organizador(cliente, _id_m2o(evento.get("user_id")))
        if organizador is not None and organizador not in partners:
            partners.append(organizador)
        partners += [p for p in _fuera_de_pricing(db, asistentes) if p not in partners]
    valores = valores_evento(cambios, partners)
    if valores:
        cliente.call(EVENTO, "write", [evento_id], valores, context=SIN_MAILS)
    return _leer(db, cliente, evento_id, vinculo_de(cambios))


def leer_evento(db: Session, cliente: OdooCliente, evento_id: int, mio_id: Optional[int]) -> EventoCalendarioOut:
    """One event as the listing row (no customer/employee link fields). With `mio_id`
    (no team view) an event that person neither organizes nor attends is reported as missing, like the listing,
    which never shows it either."""
    fila = _leer(db, cliente, evento_id, ())
    _exigir_mio(fila, mio_id)
    return fila


def borrar_evento(db: Session, cliente: OdooCliente, evento_id: int, mio_id: Optional[int] = None) -> None:
    """Deletes the event; only its organizer may (`SoloOrganizador`, even with the team view), a rule of Pricing's own.
    With `mio_id` (no team view) someone else's event is missing and nothing is deleted."""
    fila = leer_evento(db, cliente, evento_id, mio_id)
    if not fila.puede_borrar:
        raise SoloOrganizador("Solo el organizador puede borrar el evento.")
    cliente.call(EVENTO, "unlink", [evento_id])


# Odoo's own attendee actions: they set the state on the attendee row and post the answer on the event, as in Odoo.
ACCION_RESPUESTA = {"accepted": "do_accept", "declined": "do_decline", "tentative": "do_tentative"}


def responder_evento(db: Session, cliente: OdooCliente, evento_id: int, estado: str) -> EventoCalendarioOut:
    """The person accepts, declines or answers "maybe": Odoo's native action on HIS OWN attendee row of the event,
    with his key (no Pricing rule, no Odoo override). Not an attendee -> `OdooNoExiste` and nothing is answered."""
    mios = (
        cliente.call(ASISTENTE, "search", [("event_id", "=", evento_id), ("partner_id", "=", cliente.partner_id)])
        if cliente.partner_id is not None
        else []
    )
    if not mios:
        raise OdooNoExiste(f"{ASISTENTE}.search", "not an attendee of the event")
    cliente.call(ASISTENTE, ACCION_RESPUESTA[estado], list(mios))
    return _leer(db, cliente, evento_id, ())


# --- Top bar icon (owner: "un ícono de calendario que anuncie ahí los eventos nuevos y cuantos eventos tenés para el
# día") ------------------------------------------------------------------------------------------------------------

VIGENCIA_RESUMEN = 60.0  # seconds a person's summary is reused: the icon polls, Odoo is read at most once a minute
LIMITE_NUEVOS = 20
_resumenes: dict[int, tuple[float, ResumenCalendarioOut]] = {}


def olvidar_resumenes(usuario_id: Optional[int] = None) -> None:
    """Drops one person's cached summary (or all of them)."""
    if usuario_id is None:
        _resumenes.clear()
    else:
        _resumenes.pop(usuario_id, None)


def _dia_de(ahora: datetime) -> tuple[datetime, datetime]:
    """Today in Buenos Aires as [00:00, next 00:00)."""
    local = ahora.astimezone(ZoneInfo(BUSINESS_TIMEZONE))
    desde = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return desde, desde + timedelta(days=1)


def _visto_desde(db: Session, usuario_id: int) -> datetime:
    """When the person last opened the panel; never opened -> when the key was issued (older invites are not new)."""
    credencial = db.get(OdooCredencial, usuario_id)
    momento = (credencial.calendario_visto_el or credencial.emitida_el) if credencial else None
    if momento is None:
        return datetime.now(timezone.utc)
    return momento if momento.tzinfo else momento.replace(tzinfo=timezone.utc)


def _invitaciones_nuevas(
    db: Session, cliente: OdooCliente, desde: datetime, ahora: datetime
) -> list[EventoCalendarioOut]:
    """Events someone else organizes where the person was added as attendee after `desde`, not over yet."""
    if cliente.partner_id is None:
        return []
    filas = cliente.call(
        ASISTENTE,
        "search_read",
        [
            ("partner_id", "=", cliente.partner_id),
            ("create_date", ">", a_odoo(desde)),
            ("event_id.user_id", "!=", cliente.uid),
            ("event_id.stop", ">", a_odoo(ahora)),
        ],
        fields=["event_id"],
        order="create_date desc",
        limit=LIMITE_NUEVOS,
    )
    ids = list(dict.fromkeys(i for i in (_id_m2o(f.get("event_id")) for f in filas or []) if i is not None))
    if not ids:
        return []
    eventos = cliente.call(EVENTO, "search_read", [("id", "in", ids)], fields=CAMPOS, order="start asc")
    return _con_asistentes(db, cliente, eventos or [], ())


def resumen_calendario(db: Session, cliente: OdooCliente, usuario_id: int, ahora: datetime) -> ResumenCalendarioOut:
    """Today's own events (organizer or attendee) and the new invitations, with the person's own key; reused for
    `VIGENCIA_RESUMEN` seconds. An Odoo error propagates and nothing is cached."""
    guardado = _resumenes.get(usuario_id)
    if guardado is not None and guardado[0] > time.monotonic():
        return guardado[1]
    desde, hasta = _dia_de(ahora)
    hoy = listar_eventos(db, cliente, desde, hasta, [usuario_id])
    nuevos = _invitaciones_nuevas(db, cliente, _visto_desde(db, usuario_id), ahora)
    resumen = ResumenCalendarioOut(hoy=len(hoy), nuevos=len(nuevos), eventos_hoy=hoy, eventos_nuevos=nuevos)
    _resumenes[usuario_id] = (time.monotonic() + VIGENCIA_RESUMEN, resumen)
    return resumen


def marcar_visto(db: Session, usuario_id: int, ahora: datetime) -> None:
    """The person opened the panel: invitations up to `ahora` are no longer new."""
    credencial = db.get(OdooCredencial, usuario_id)
    if credencial is not None:
        credencial.calendario_visto_el = ahora
        db.commit()
    olvidar_resumenes(usuario_id)
