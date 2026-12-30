"""CRM D4a daily activity (handoffs/crm-d4-plan.md §7): each seller loads their own day; the team view lists every
seller's weekdays, loaded or `sin_cargar`. Weekends appear only when loaded (Saturdays are not required) and days
after today are never pending. Nothing derived is typed (D4a 2b, plan §9): `llamadas` counts the real calls (`crm_llamadas`: an internal one for each end, once in the team total) of the
seller's internos (legajo → `rrhh_empleado_internos`, several per person); the five classified counters count the classes of the items the
seller's day lists (`crm_clasificaciones`): a class whose chat is now familiar or on someone else's line, or whose call
is now on another seller's extension, no longer counts for them. `conversaciones` the seller's WhatsApp conversations (one chat on one day) and
`sin_clasificar` the answered calls and conversations still without a class plus the chats still unanswered (owner L5:
an unanswered chat stays pending until answered or marked `no_correspondia`). Response time counts only the chats that
required an answer: `requerian_respuesta`, `respondidas`, `sin_responder`, and the medians apart for WhatsApp and mail
(`mediana_respuesta_whatsapp_min`, `mediana_respuesta_mail_min`, crm-mail-tiempo-respuesta S1; the team's per day in
`equipo`). `nuevos_clientes`
and `conversiones` count the customers whose first purchase is that day, for the seller on that invoice
(`crm_nuevos_clientes`, owner L6). A fixed number of
queries per listing, whatever the number of sellers: sellers, loaded rows, extensions, calls (with their classes),
conversations and the chats' classes."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from statistics import median
from typing import Any, TypeVar
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.constants import BUSINESS_TIMEZONE
from app.core.config import settings
from app.models.crm_actividad import CONTADORES, CrmActividadDiaria
from app.models.crm_clasificacion import (
    CIERRES,
    CONTACTADO_MAIL,
    MAIL,
    NO_CORRESPONDIA,
    TIPOS,
    WHATSAPP,
    CrmClasificacion,
)
from app.models.rrhh_empleado import RRHHEmpleado, RRHHEmpleadoInterno
from app.models.usuario import Usuario
from app.services import crm_llamadas
from app.services import crm_nuevos_clientes as nuevos
from app.services import crm_mail_conversaciones as mail
from app.services import crm_whatsapp_conversaciones as whatsapp
from app.services.whatsapp_covers import spans

MAX_DIAS = 93
DIAS_CORRECCION = 7  # rolling window for loading or correcting a past day (owner 10/12)
CARGADO = "cargado"
SIN_CARGAR = "sin_cargar"
T = TypeVar("T")

# Each class of crm_clasificaciones is the counter of the day with this name.
CONTADOR_DE_TIPO = {
    "contacto_efectivo": "contactos_efectivos",
    "prospecto_nuevo": "prospectos_nuevos",
    "cotizacion": "cotizaciones",
    "seguimiento": "seguimientos",
    "incidente": "incidentes",
}
assert set(CONTADOR_DE_TIPO) == set(TIPOS)


class ActividadError(Exception):
    """A request the rules refuse, with the HTTP status to answer."""

    def __init__(self, status: int, mensaje: str) -> None:
        super().__init__(mensaje)
        self.status = status


def hoy() -> date:
    """Today in the business timezone (Buenos Aires)."""
    return datetime.now(ZoneInfo(BUSINESS_TIMEZONE)).date()


def validar_correccion(fecha: date) -> None:
    """A day can be loaded, corrected or classified from DIAS_CORRECCION days back up to today (owner 10/12)."""
    if fecha > hoy():
        raise ActividadError(422, "No se puede cargar actividad de un día futuro")
    if fecha < hoy() - timedelta(days=DIAS_CORRECCION):
        raise ActividadError(422, f"Solo se puede corregir la actividad de los últimos {DIAS_CORRECCION} días")


def editable(fecha: date) -> bool:
    try:
        validar_correccion(fecha)
    except ActividadError:
        return False
    return True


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


def cuentas(db: Session, usuario_ids: list[int]) -> dict[int, list[int]]:
    """Each user's Anura internos (sorted), through their legajo (D4 §6; several per person, owner 14/12); users
    without legajo or interno are left out. One query whatever the number of users."""
    if not usuario_ids:
        return {}
    filas = db.execute(
        select(RRHHEmpleado.usuario_id, RRHHEmpleadoInterno.anura_cuenta_id)
        .join(RRHHEmpleadoInterno, RRHHEmpleadoInterno.empleado_id == RRHHEmpleado.id)
        .where(RRHHEmpleado.usuario_id.in_(usuario_ids))
        .order_by(RRHHEmpleadoInterno.anura_cuenta_id)
    )
    out: dict[int, list[int]] = {}
    for usuario_id, cuenta in filas:
        out.setdefault(usuario_id, []).append(cuenta)
    return out


def dia_de(momento: datetime) -> date:
    """The Buenos Aires day of a stored instant; a driver may hand a timestamp back naive (it is UTC)."""
    momento = momento.replace(tzinfo=UTC) if momento.tzinfo is None else momento
    return momento.astimezone(ZoneInfo(BUSINESS_TIMEZONE)).date()


def limites(desde: date, hasta: date) -> tuple[datetime, datetime]:
    """The instants that bound the Buenos Aires days `desde`..`hasta` (the end excluded), in UTC like the stored
    timestamps: a bound with another offset compares wrong wherever timestamps are compared as text."""
    zona = ZoneInfo(BUSINESS_TIMEZONE)
    inicio = datetime.combine(desde, time.min, zona)
    fin = datetime.combine(hasta + timedelta(days=1), time.min, zona)
    return inicio.astimezone(UTC), fin.astimezone(UTC)


@dataclass
class _DiaLlamadas:
    total: int = 0
    pendientes: int = 0  # answered and still without a class
    clases: Counter[str] = field(default_factory=Counter)


def _llamadas_por_dia(
    llamadas: list[crm_llamadas.Llamada], cuentas_: dict[int, list[int]]
) -> tuple[dict[tuple[int, date], _DiaLlamadas], Counter[date]]:
    """Per seller and Buenos Aires day: how many real calls (incoming and outgoing, answered or not), how many
    answered ones still have no class, and the classes of the classified ones (whoever classified them, as the item
    list shows). And per day, the calls of all of them together, one between two sellers counted once."""
    dueno = {c: usuario_id for usuario_id, propias in cuentas_.items() for c in propias}
    dias: dict[tuple[int, date], _DiaLlamadas] = {}
    del_equipo: Counter[date] = Counter()
    for llamada in llamadas:
        fecha = dia_de(llamada.fecha)
        if llamada.suma and any(c in dueno for c in llamada.cuentas):
            del_equipo[fecha] += 1
        for usuario_id in {dueno[c] for c in llamada.todas_las_cuentas if c in dueno}:
            for item in llamada.items(cuentas_[usuario_id]):
                dia = dias.setdefault((usuario_id, fecha), _DiaLlamadas())
                dia.total += item.suma
                if item.clase is not None:
                    dia.clases[item.clase.tipo] += 1
                elif item.atendida:
                    dia.pendientes += 1
    return dias, del_equipo


def sin_atribuir(db: Session, llamadas: list[crm_llamadas.Llamada]) -> list[dict[str, Any]]:
    """Per Buenos Aires day, the incoming calls of the sales group (`ANURA_GRUPO_VENTAS`) that no extension is known
    to have answered (Anura did not say who, or the call was missed): the "Grupo Ventas (sin atribuir)" row of the
    team's activity, shown apart so they are never lost. A call counts here unless it counts for a legajo (one of
    its extensions is a legajo's interno): then it is that seller's, never counted twice, and one answered by an
    account without a legajo still shows here."""
    de_legajos = set(db.scalars(select(RRHHEmpleadoInterno.anura_cuenta_id)))
    grupo = settings.ANURA_GRUPO_VENTAS.lower()
    por_dia = Counter(
        dia_de(x.fecha) for x in llamadas if x.suma and x.entrante_a(grupo) and not x.cuentas & de_legajos
    )
    return [{"fecha": fecha, "llamadas": por_dia[fecha]} for fecha in sorted(por_dia)]


def _chats_clasificados(
    db: Session, usuario_ids: list[int], desde: date, hasta: date, chats: list[whatsapp.Conversacion]
) -> tuple[dict[tuple[int, int, date], str], dict[tuple[int, int, date], str]]:
    """(classes, closing marks) of the range's (seller, chat, day): a class shows only to the seller who set it; a
    closing mark (`CIERRES`, shared with the WhatsApp inbox) shows to whichever seller the chat is on that day."""
    if not usuario_ids:
        return {}, {}
    cierres = db.execute(
        select(
            CrmClasificacion.whatsapp_chat_id,
            CrmClasificacion.fecha,
            CrmClasificacion.tipo,
            CrmClasificacion.clasificado_at,
        ).where(
            CrmClasificacion.origen == WHATSAPP,
            CrmClasificacion.tipo.in_(CIERRES),
            or_(
                CrmClasificacion.fecha.between(desde, hasta),
                CrmClasificacion.fecha.in_({c.dia_cierre for c in chats if c.dia_cierre}),
            ),
            CrmClasificacion.whatsapp_chat_id.in_({c.whatsapp_chat_id for c in chats}),
        )
    )
    del_dia = {(chat_id, fecha): (tipo, cuando) for chat_id, fecha, tipo, cuando in cierres}
    marcas = {}
    for c in chats:
        tipo, cuando = del_dia.get((c.whatsapp_chat_id, c.fecha_cierre), (None, None))
        if tipo is not None and c.vale_cierre(cuando):
            marcas[(c.usuario_id, c.whatsapp_chat_id, c.fecha)] = tipo
    filas = db.execute(
        select(
            CrmClasificacion.usuario_id,
            CrmClasificacion.whatsapp_chat_id,
            CrmClasificacion.fecha,
            CrmClasificacion.tipo,
        ).where(
            CrmClasificacion.origen == WHATSAPP,
            CrmClasificacion.usuario_id.in_(usuario_ids),
            CrmClasificacion.fecha.between(desde, hasta),
        )
    )
    clases = {(usuario_id, chat_id, fecha): tipo for usuario_id, chat_id, fecha, tipo in filas if tipo in TIPOS}
    return clases, marcas


@dataclass(frozen=True)
class EstadoChat:
    """Where a conversation stands for the seller (owner L5). `requiere_respuesta`: the customer wrote that day and
    the chat was not marked `no_correspondia`. `tipo` is its class, or `no_correspondia` while it has no reply (a later
    reply wins over the mark, which is then ignored). `pendiente`: still asks the seller for something, a class or an
    answer. `minutos_respuesta`: from the customer's first message of the day to the seller's first reply after it."""

    tipo: str | None
    requiere_respuesta: bool
    respondida: bool
    pendiente: bool
    minutos_respuesta: int | None
    por_mail: bool = False  # answered by mail ("Contactado por mail"): required an answer, got one, never timed


def la_que_vale(conversacion: whatsapp.Conversacion, clase: T | None, cierre: T | None) -> T | None:
    """Which of a conversation's two rows its item shows and counts: the class of an answered one, the closing mark of
    an unanswered one; the other when that one is missing (`estado_chat` ignores the mark of an answered chat)."""
    return (clase or cierre) if conversacion.tuvo_respuesta else (cierre or clase)


def estado_chat(conversacion: whatsapp.Conversacion, tipo: str | None) -> EstadoChat:
    entrante, respuesta = conversacion.primer_entrante, conversacion.primera_respuesta
    respondida = entrante is not None and respuesta is not None
    cerrada = tipo in CIERRES and entrante is not None and respuesta is None
    tipo = tipo if tipo in TIPOS or cerrada else None
    por_mail = cerrada and tipo == CONTACTADO_MAIL
    requiere = entrante is not None and not (cerrada and tipo == NO_CORRESPONDIA)
    if conversacion.tuvo_respuesta:  # answered, or only the seller wrote: it takes a class
        pendiente = tipo is None
    else:
        pendiente = not cerrada
    return EstadoChat(tipo, requiere, respondida, pendiente, conversacion.minutos_respuesta, por_mail)


def cierres_de_mail(db: Session, mail_ids: list[int]) -> dict[tuple[int, date], str]:
    """{(mail item, day): close} of these mail items: shared by every seller of the mailbox."""
    ids = sorted({i for i in mail_ids if i is not None})
    if not ids:
        return {}
    filas = db.execute(
        select(CrmClasificacion.mail_mensaje_id, CrmClasificacion.fecha, CrmClasificacion.tipo).where(
            CrmClasificacion.origen == MAIL, CrmClasificacion.mail_mensaje_id.in_(ids)
        )
    )
    return {(m, f): t for m, f, t in filas}


class _Derivados:
    """What a range's days carry besides what was typed, read once for every seller of the range."""

    def __init__(self, db: Session, usuario_ids: list[int], desde: date, hasta: date, *, equipo: bool = False) -> None:
        self.cuentas = cuentas(db, usuario_ids)
        # The whole team's view also needs the calls that are nobody's (`sin_atribuir`).
        self.llamadas = crm_llamadas.leer(db, *limites(desde, hasta)) if self.cuentas or equipo else []
        self.dias_llamadas, self.llamadas_equipo = _llamadas_por_dia(self.llamadas, self.cuentas)
        self.clases_chats: dict[tuple[int, date], Counter[str]] = {}
        self.nuevos, self.conversiones_clientes = nuevos.conteo(nuevos.primeras_compras(db, desde, hasta))
        chats = whatsapp.conversaciones(db, usuario_ids, desde, hasta)
        clases, cierres = _chats_clasificados(db, usuario_ids, desde, hasta, chats)
        hilos = mail.conversaciones(db, usuario_ids, desde, hasta)
        cierres_mail = cierres_de_mail(db, [c.mail_id for c in hilos])
        self.conversaciones: Counter[tuple[int, date]] = Counter()
        self.chats_pendientes: Counter[tuple[int, date]] = Counter()
        self.requerian: Counter[tuple[int, date]] = Counter()
        self.respondidas: Counter[tuple[int, date]] = Counter()
        self.por_mail: Counter[tuple[int, date]] = Counter()
        self.cerradas: Counter[tuple[int, date]] = Counter()
        # Response time, WhatsApp and mail apart (crm-mail-tiempo-respuesta S1). A mail's time is only for the seller
        # who sent the reply from Pricing (S2); the team's medians take every conversation once, and the mail replies
        # sent elsewhere are its "sin asignar".
        self.usuarios = set(usuario_ids)
        self.minutos_whatsapp: dict[tuple[int, date], list[int]] = {}
        self.minutos_mail: dict[tuple[int, date], list[int]] = {}
        self.equipo_whatsapp: dict[date, list[int]] = {}
        self.equipo_mail: dict[date, list[int]] = {}
        self.equipo_mail_sin_asignar: dict[date, list[int]] = {}
        # Every chat with a message that day is an item: answered ones take a class, unanswered ones stay pending
        # until answered or marked `no_correspondia` (owner L5).
        for c in chats:
            clave = (c.usuario_id, c.fecha)
            item = (c.usuario_id, c.whatsapp_chat_id, c.fecha)
            estado = estado_chat(c, la_que_vale(c, clases.get(item), cierres.get(item)))
            if estado.tipo in CONTADOR_DE_TIPO:
                self.clases_chats.setdefault(clave, Counter())[estado.tipo] += 1
            self.conversaciones[clave] += 1
            self.chats_pendientes[clave] += int(estado.pendiente)
            self.requerian[clave] += int(estado.requiere_respuesta)
            self.respondidas[clave] += int(estado.respondida)
            self.por_mail[clave] += int(estado.por_mail)
            self.cerradas[clave] += int(estado.tipo == NO_CORRESPONDIA)
            if estado.minutos_respuesta is not None:
                self.minutos_whatsapp.setdefault(clave, []).append(estado.minutos_respuesta)
                self.equipo_whatsapp.setdefault(c.fecha, []).append(estado.minutos_respuesta)
        # A customer's mail thread requires an answer like a chat; it takes no class (never "sin clasificar"), only
        # the shared close "Listo" (owner 14/12).
        for c in hilos:
            clave = (c.usuario_id, c.fecha)
            estado = estado_chat(c, cierres_mail.get((c.mail_id, c.fecha)))
            self.requerian[clave] += int(estado.requiere_respuesta)
            self.respondidas[clave] += int(estado.respondida)
            self.cerradas[clave] += int(estado.tipo == NO_CORRESPONDIA)
        cronometradas: set[int] = set()
        for c in hilos:  # listed once per seller of the mailbox: timed once
            if c.minutos_respuesta is None or c.mail_id in cronometradas:
                continue
            cronometradas.add(c.mail_id)
            self.equipo_mail.setdefault(c.fecha, []).append(c.minutos_respuesta)
            if c.respondio_usuario_id is None:
                self.equipo_mail_sin_asignar.setdefault(c.fecha, []).append(c.minutos_respuesta)
            elif c.respondio_usuario_id in self.usuarios:
                self.minutos_mail.setdefault((c.respondio_usuario_id, c.fecha), []).append(c.minutos_respuesta)

    def completar(self, usuario_id: int, dia: dict[str, Any]) -> dict[str, Any]:
        """The day with its classified counters and `sin_clasificar`, counted over the items its list shows;
        `llamadas` only when the seller has an interno (a seller without one shows "sin interno", never 0). The calls of
        all the seller's internos add up, a call between two of them once."""
        clave = (usuario_id, dia["fecha"])
        propias = self.cuentas.get(usuario_id)
        llamadas = self.dias_llamadas.get(clave, _DiaLlamadas())
        clases = llamadas.clases + self.clases_chats.get(clave, Counter())
        for tipo, contador in CONTADOR_DE_TIPO.items():
            dia[contador] = clases[tipo]
        if propias:
            dia["llamadas"] = llamadas.total
        pendientes = llamadas.pendientes
        dia["conversaciones"] = self.conversaciones[clave]
        dia["sin_clasificar"] = pendientes + self.chats_pendientes[clave]
        # Response time (owner L5): only chats that required an answer; pending ones are counted, never timed.
        dia["requerian_respuesta"] = self.requerian[clave]
        dia["respondidas"] = self.respondidas[clave]
        # Owner: closed without a WhatsApp reply is counted apart, never hidden work.
        dia["respondidas_mail"] = self.por_mail[clave]
        dia["cerradas_sin_respuesta"] = self.cerradas[clave]
        dia["sin_responder"] = self.requerian[clave] - self.respondidas[clave] - self.por_mail[clave]
        dia["mediana_respuesta_whatsapp_min"] = _mediana(self.minutos_whatsapp.get(clave))
        dia["mediana_respuesta_mail_min"] = _mediana(self.minutos_mail.get(clave))
        # Owner L6: first purchases that day on the seller's invoices, and those that converted a live prospecto.
        dia["nuevos_clientes"] = self.nuevos[clave]
        dia["conversiones"] = self.conversiones_clientes[clave]
        return dia

    def equipo(self) -> list[dict[str, Any]]:
        """The whole team's calls per day, one between two sellers counted once (the sellers' own days may both show
        it, so they do not add up to this), and its response time (S1), with the mail replies sent outside Pricing
        apart (S2): only the days that have any."""
        dias = sorted({*self.equipo_whatsapp, *self.equipo_mail, *self.llamadas_equipo})
        return [
            {
                "fecha": fecha,
                "llamadas": self.llamadas_equipo[fecha],
                "mediana_respuesta_whatsapp_min": _mediana(self.equipo_whatsapp.get(fecha)),
                "mediana_respuesta_mail_min": _mediana(self.equipo_mail.get(fecha)),
                "mail_respondidos_sin_asignar": len(self.equipo_mail_sin_asignar.get(fecha, [])),
                "mediana_respuesta_mail_sin_asignar_min": _mediana(self.equipo_mail_sin_asignar.get(fecha)),
            }
            for fecha in dias
        ]


def _mediana(minutos: list[int] | None) -> float | None:
    return round(median(minutos), 1) if minutos else None


def _propio(db: Session, usuario_id: int, dia: dict[str, Any]) -> dict[str, Any]:
    return _Derivados(db, [usuario_id], dia["fecha"], dia["fecha"]).completar(usuario_id, dia)


def leer_dia(db: Session, usuario_id: int, fecha: date) -> dict[str, Any]:
    """The user's own day, or `sin_cargar`, with what is derived from their calls and classes."""
    fila = _fila(db, usuario_id, fecha)
    return _propio(db, usuario_id, dia_cargado(fila) if fila else dia_sin_cargar(fecha))


def guardar_dia(db: Session, usuario_id: int, fecha: date, datos: dict[str, Any]) -> dict[str, Any]:
    """Upsert the user's own day (up to DIAS_CORRECCION days back, for corrections); a future date is refused. The
    audit keeps who changed it last and when."""
    validar_correccion(fecha)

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
    a day in the range or covered a colleague's chats in it (what they had pending shows somewhere)."""
    consulta = select(Usuario)
    if usuario_id is not None:
        consulta = consulta.where(Usuario.id == usuario_id)
    else:
        cargaron = select(CrmActividadDiaria.usuario_id).where(CrmActividadDiaria.fecha.between(desde, hasta))
        cubrieron = {t.user_id for t in spans(db, *limites(desde, hasta))}
        vendedor = Usuario.activo.is_(True) & Usuario.sm_id.isnot(None)
        consulta = consulta.where(or_(vendedor, Usuario.id.in_(cargaron), Usuario.id.in_(cubrieron)))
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
    derivados = _Derivados(db, [v.id for v in vendedores], desde, hasta, equipo=usuario_id is None)
    return {
        "desde": desde,
        "hasta": hasta,
        # The whole team's view only: one seller's view never shows the group's calls.
        "sin_atribuir": sin_atribuir(db, derivados.llamadas) if usuario_id is None else [],
        "equipo": derivados.equipo() if usuario_id is None else [],
        "vendedores": [
            {
                "usuario_id": v.id,
                "nombre": v.nombre,
                "sm_id": v.sm_id,
                "dias": [derivados.completar(v.id, d) for d in _dias(desde, hasta, por_usuario.get(v.id, {}), tope)],
            }
            for v in vendedores
        ],
    }
