"""The WhatsApp inbox chat list (WAHA bandeja B1; owner L7, L9, L20-L21; design/whatsapp-inbox 01/02). Read-only:
it reads the `whatsapp_*` tables the reconcile fills and never calls WAHA.

Each 1:1 chat with a known number (the linkers' rows) comes with its effective state (`whatsapp_vinculos`: interno,
"volvió a escribir", vinculado...), its last message, the customer it is linked to and its effective vendedor (L9):
the linked customer's vendedor (`cliente_contacto`: GBP's unless generic, else the one assigned in Pricing), else the
phone's owner (`whatsapp_phones.sm_id`; the shared Ventas_General has none), else nobody ("Sin asignar").

Filters, one at a time: `mios` (the effective vendedor is the user's GBP vendedor, `usuarios.sm_id`), `sin_responder`
(the last message is the customer's and is older than an hour; internos and descartados never count), `por_vincular`
(pending, including the discarded that wrote again) and `internos`.

While a colleague answers a lent chat, it waits for them: the line's seller has it neither in `sin_responder` nor in any
count, and once the loan ends it waits for him from that moment (owner 30/12).

Every read is limited to the chats the user may read (`whatsapp_accesos.visible`: the shared line, his own, a read-only
customer grant, or every line with `whatsapp.ver_todas_lineas`); inactive phones and the WAHA test session never
show."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Literal, Optional, Sequence, Set, Tuple, Union

from sqlalchemy import Date, and_, case, exists, false, func, literal, not_, or_, select, union_all
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.functions import FunctionElement
from sqlalchemy.orm import Session

from app.core.constants import BUSINESS_TIMEZONE, SYSTEM_USERNAME
from app.models.auditoria import Auditoria, TipoAccion
from app.models.cliente_contacto import ClienteVendedor
from app.models.crm_clasificacion import CIERRES, CrmClasificacion
from app.models.tb_customer import TBCustomer
from app.models.usuario import Usuario
from app.models.whatsapp import (
    WhatsappChat,
    WhatsappDerivacion,
    WhatsappEnvio,
    WhatsappFamiliar,
    WhatsappMessage,
    WhatsappPhone,
)
from app.models.whatsapp_carpetas import WhatsappCarpeta, WhatsappChatCarpeta, WhatsappChatEtiqueta, WhatsappEtiqueta
from app.services import cliente_contacto
from app.services.cliente_contacto import COMP_ID, ContactoError, genericos
from app.services.clientes_busqueda import condicion_busqueda
from app.services.permisos_service import users_with_permissions, verificar_permiso
from app.services.whatsapp import unread
from app.services.whatsapp.tarjetas import en_texto
from app.services.whatsapp_accesos import (
    SESION_PRUEBA,
    cubierto_por_otro,
    lo_cubre,
    loan_for,
    loans_of,
    TODAS_LINEAS,
    Lector,
    con_acceso,
    lector_de,
    linea_visible,
    oculto_familiar,
    returned_at,
    visible,
)
from app.services.whatsapp_vinculos import busqueda_chat, columnas_estado

Filtro = Literal["mios", "sin_responder", "por_vincular", "internos"]
SIN_RESPONDER = timedelta(hours=1)  # owner design 01: "pasó más de 1 h" (business hours: a later refinement)
LARGO_VISTA = 160  # characters of the last message shown in the list
OTROS_CHATS = 20  # the customer's other chats shown in the chat detail

C = WhatsappChat
M = WhatsappMessage
P = WhatsappPhone
Cu = TBCustomer
Cv = ClienteVendedor
CC = WhatsappChatCarpeta
CE = WhatsappChatEtiqueta
K = CrmClasificacion
E = WhatsappEtiqueta
BANDEJA = "bandeja"  # `carpeta=bandeja`: the chats in none of my folders


@dataclass
class Ultimo:
    de_mi: bool
    tipo: Optional[str]
    texto: Optional[str]
    tiene_media: bool
    eliminado: bool


@dataclass
class Vendedor:
    sm_id: Optional[int]
    nombre: Optional[str]
    fuente: Optional[str]  # gbp | pricing (the customer's) | telefono (the phone's owner) | None = sin asignar


@dataclass
class EtiquetaChat:
    id: int
    nombre: str
    color: str
    global_: bool


@dataclass
class ConteoCarpeta:
    carpeta_id: Optional[int]  # None = the inbox
    total: int
    sin_responder: int


@dataclass
class ChatBandeja:
    chat_id: int
    telefono: str
    nombre: Optional[str]
    phone_id: int
    linea: str
    estado: str
    volvio_a_escribir: bool
    ultimo_mensaje: Optional[datetime]
    sin_responder_desde: Optional[datetime]
    ultimo: Optional[Ultimo]
    cust_id: Optional[int]
    cliente: Optional[str]
    vendedor: Vendedor
    carpeta_id: Optional[int] = None  # the reader's folder (carpetas PR 2); None = the inbox
    etiquetas: List[EtiquetaChat] = field(default_factory=list)  # the globals on it plus the reader's own
    cierre: Optional[str] = None  # contactado_mail / no_correspondia while newer than the customer's last message
    closed_by_system: bool = False  # `cierre` was set by the system (`whatsapp.auto_done`), not by a person
    unread: int = 0  # the customer's messages the reader has not seen (up to 100)
    marked_unread: bool = False  # the reader marked it as unread by hand
    prestado: bool = False  # the reader covers it for a colleague, until `prestado_hasta` (None = no end)
    prestado_hasta: Optional[datetime] = None
    prestado_de: Optional[str] = None  # whom he covers: the line's seller


@dataclass
class Cita:
    """The message a reply quotes; `texto` None when it is not stored (older than the backfill) or was deleted.
    A quote we never stored shows the text WhatsApp sent along with the reply, if any (`de_mi` stays None).
    `media_tipo`: the quoted message's media type, so a photo without caption reads "Foto" like WhatsApp."""

    de_mi: Optional[bool]
    texto: Optional[str]
    media_tipo: Optional[str] = None


@dataclass
class Mensaje:
    id: int
    de_mi: bool
    ts: datetime
    tipo: Optional[str]
    texto: Optional[str]
    ack: Optional[int]
    tiene_media: bool
    media_tipo: Optional[str]
    media_bytes: Optional[int]
    editado: bool
    eliminado: bool
    cita: Optional[Cita]
    # Ours only: when the customer's phone received and read it; None = not yet, or not known (never made up).
    delivered_at: Optional[datetime] = None
    read_at: Optional[datetime] = None
    editado_at: Optional[datetime] = None
    editable_hasta: Optional[datetime] = None  # `editable_hasta`: None = never
    contactos: Optional[List[Dict[str, Any]]] = None  # a contact card: `[{"nombre", "telefonos"}]`
    # The label of the line it left by when it was not this chat's own (a lent chat answered by another line).
    via_linea: Optional[str] = None


@dataclass
class Linea:
    phone_id: int
    linea: str


def _vendedor_sql():
    """(sm_id, fuente) of the chat's effective vendedor, in SQL so `mios` filters and counts in the database: the
    customer's in Pricing, else GBP's person (`cliente_contacto._vendedor`), else the line's owner."""
    gbp = func.nullif(Cu.sm_id, 0)
    generico = or_(gbp.is_(None), gbp.in_(genericos()))
    del_cliente = func.coalesce(Cv.sm_id, case((generico, None), else_=gbp))
    tiene = and_(C.cust_id.isnot(None), del_cliente.isnot(None))
    sm_id = case((tiene, del_cliente), else_=P.sm_id)
    fuente = case(
        (and_(tiene, Cv.sm_id.isnot(None)), "pricing"),
        (tiene, "gbp"),
        (P.sm_id.isnot(None), "telefono"),
        else_=None,
    )
    return sm_id, fuente


def derivado_a(usuario_id: int):
    """SQL condition on `C`: the chat's latest hand-off (W4) went to this user."""
    D = WhatsappDerivacion
    ultimo = (
        select(D.usuario_id)
        .where(D.chat_id == C.id)
        .order_by(D.created_at.desc(), D.id.desc())
        .limit(1)
        .correlate(C)
        .scalar_subquery()
    )
    return ultimo == usuario_id


def _derivo_alguna(db: Session, usuario_id: Optional[int]) -> bool:
    """Whether the user ever handed a chat off (W4)."""
    if usuario_id is None:
        return False
    return bool(db.scalar(select(exists().where(WhatsappDerivacion.usuario_id == usuario_id))))


class _DiaNegocio(FunctionElement):
    """The Buenos Aires day of a stored instant: `timezone(BUSINESS_TIMEZONE, x)::date` on Postgres, `date(x, '-3
    hours')` elsewhere (SQLite tests; Argentina keeps UTC-3 all year)."""

    type = Date()
    inherit_cache = True
    name = "dia_negocio"


@compiles(_DiaNegocio)
def _dia_negocio(element: _DiaNegocio, compiler, **kw) -> str:
    return f"date({compiler.process(element.clauses, **kw)}, '-3 hours')"


@compiles(_DiaNegocio, "postgresql")
def _dia_negocio_pg(element: _DiaNegocio, compiler, **kw) -> str:
    return f"CAST(timezone('{BUSINESS_TIMEZONE}', {compiler.process(element.clauses, **kw)}) AS DATE)"


def _cierre_vigente():
    """The chat's closing mark ("Contactado por mail" / "Listo", shared with CRM Mi día) newer than the customer's
    last message, on that message's Buenos Aires day (a past day marked from Mi día never closes a newer message):
    while it holds the chat is not "sin responder"; a new message from the customer reopens it, also one written
    before the mark that reached us after it (nobody saw it). A chat the customer never wrote in keeps its mark."""
    llego_despues = exists().where(
        M.chat_id == C.id,
        M.from_me.is_(False),
        M.created_at > K.clasificado_at,
        _DiaNegocio(M.ts) == K.fecha,  # not old history loaded later
    )
    return select(K.tipo).where(
        K.whatsapp_chat_id == C.id,
        K.tipo.in_(CIERRES),
        or_(
            C.last_inbound_at.is_(None),
            and_(
                K.clasificado_at >= C.last_inbound_at,
                K.fecha == _DiaNegocio(C.last_inbound_at),
                ~llego_despues.correlate(C, K),
            ),
        ),
    )


def _condiciones(estado, sm_id, lector: Lector, ahora: datetime, cubierto=None) -> Dict[str, object]:
    """Each filter in SQL. `cubierto`: the chats that wait for a colleague, not for him (`cubierto_por_otro`)."""
    sm_usuario = lector.sm_id
    sin_responder = and_(
        C.last_inbound_at.isnot(None),
        or_(C.last_outbound_at.is_(None), C.last_inbound_at > C.last_outbound_at),
        C.last_inbound_at <= ahora - SIN_RESPONDER,
        estado.notin_(("interno", "no_cliente")),
        ~exists(_cierre_vigente()),
        *([not_(cubierto)] if cubierto is not None else []),
    )
    return {
        # The user's customers and line (his GBP vendedor), plus the chats last handed off to him (W4).
        "mios": or_(
            sm_id == sm_usuario if sm_usuario else false(),
            derivado_a(lector.usuario_id),
        ),
        "sin_responder": sin_responder,
        "por_vincular": estado == "pendiente",
        "internos": estado == "interno",
    }


def desde_chats(con_ultimo: bool = True):
    """The chats with their phone, linked customer and the customer's Pricing vendedor (1:1 chats with a number),
    plus the chat's last message when `con_ultimo` (counting needs no message)."""

    def desde(consulta):
        consulta = (
            consulta.select_from(C)
            .join(P, P.id == C.phone_id)
            .outerjoin(Cu, and_(Cu.comp_id == COMP_ID, Cu.cust_id == C.cust_id))
            .outerjoin(Cv, Cv.cust_id == C.cust_id)
        )
        if con_ultimo:
            ultimo_id = (
                select(M.id)
                .where(M.chat_id == C.id)
                .order_by(M.ts.desc(), M.id.desc())
                .limit(1)
                .correlate(C)
                .scalar_subquery()
            )
            consulta = consulta.outerjoin(M, M.id == ultimo_id)
        return consulta.where(C.is_group.is_(False), C.peer_phone.isnot(None), _linea_util())

    return desde


def _linea_util():
    """Active phones only, never the WAHA test session (in Python: `whatsapp_accesos.usable`)."""
    return and_(P.active.is_(True), func.lower(P.session) != SESION_PRUEBA)


def _busqueda_bandeja(q: Optional[str]):
    """The linkers' number / WhatsApp name search, or the linked customer by any field (name, CUIT, code...)."""
    q = (q or "").strip()
    if not q:
        return None
    del_chat = busqueda_chat(q)
    del_cliente = and_(C.cust_id.isnot(None), condicion_busqueda(q))
    return or_(del_chat, del_cliente) if del_chat is not None else del_cliente


def _organizar(db: Session, lector: Lector, carpeta, etiqueta: Optional[int]) -> Tuple[list, list]:
    """The conditions for `carpeta` (one of my folders, or BANDEJA: in none of them) and `etiqueta` (a global flag or
    one of mine). Someone else's folder or personal flag does not exist for this user: 404."""
    en_carpeta, con_etiqueta = [], []
    if carpeta is not None:
        mia = select(CC.chat_id).where(CC.usuario_id == lector.usuario_id, CC.chat_id == C.id)
        if carpeta == BANDEJA:
            en_carpeta.append(~mia.exists())
        else:
            propia = db.get(WhatsappCarpeta, carpeta)
            if propia is None or propia.usuario_id != lector.usuario_id:
                raise ContactoError("Carpeta no encontrada", status=404)
            en_carpeta.append(mia.where(CC.carpeta_id == carpeta).exists())
    if etiqueta is not None:
        vista = db.get(E, etiqueta)
        if vista is None or vista.usuario_id not in (None, lector.usuario_id):
            raise ContactoError("Etiqueta no encontrada", status=404)
        con_etiqueta.append(select(CE.chat_id).where(CE.chat_id == C.id, CE.etiqueta_id == etiqueta).exists())
    return en_carpeta, con_etiqueta


def _carpetas(db: Session, desde, filtros, sin_responder, lector: Lector) -> List[ConteoCarpeta]:
    """The rail: the inbox, then each of my folders (in my order, empty ones too), with how many of the chats matching
    `filtros` each holds and how many of them wait an answer. One query for the counts, one for my folders."""
    fila = (
        desde(select(CC.carpeta_id, func.count(C.id), func.sum(case((sin_responder, 1), else_=0))))
        .outerjoin(CC, and_(CC.chat_id == C.id, CC.usuario_id == lector.usuario_id))
        .where(*filtros)
        .group_by(CC.carpeta_id)
    )
    por_carpeta = {carpeta_id: (total, int(espera or 0)) for carpeta_id, total, espera in db.execute(fila)}
    propias = db.scalars(
        select(WhatsappCarpeta.id)
        .where(WhatsappCarpeta.usuario_id == lector.usuario_id)
        .order_by(WhatsappCarpeta.orden, func.lower(WhatsappCarpeta.nombre))
    )
    return [ConteoCarpeta(carpeta_id, *por_carpeta.get(carpeta_id, (0, 0))) for carpeta_id in [None, *propias]]


def _is_mine(lector: Lector, ahora: datetime):
    """SQL condition on `desde_chats`: the chat is this user's (the "Míos" rule: his customer, or handed off to him) or
    came in on his own line, whoever the customer belongs to. Never NULL."""
    mios = _condiciones(columnas_estado()[0], _vendedor_sql()[0], lector, ahora)["mios"]
    own_line = P.sm_id == lector.sm_id if lector.sm_id else false()
    return func.coalesce(or_(mios, own_line), false())


def unread_chats(
    db: Session, lector: Lector, *, limit: int, ahora: Optional[datetime] = None
) -> Tuple[bool, int, int, List[ChatBandeja]]:
    """The top bar's WhatsApp icon: whether this user sees any line, his own unread chats (`_is_mine`), the other unread
    ones on the shared lines (no owner: unassigned or another seller's) or covered for a colleague while the grant
    lasts, and the newest of both. One of his that a colleague answers now is not his either. The rest of another seller's own line is neither, for who reads every line. A familiar chat is left out for everyone, its line's owner included."""
    ahora = ahora or datetime.now(timezone.utc)
    if db.scalar(select(P.id).where(_linea_util(), linea_visible(lector, ahora)).limit(1)) is None:
        return False, 0, 0, []
    unread.ensure_start(db, lector.usuario_id)
    mine = _is_mine(lector, ahora)
    rows = db.execute(
        desde_chats(con_ultimo=False)(select(C.id, mine))
        .where(
            visible(lector, ahora),
            not_(oculto_familiar(None)),
            not_(cubierto_por_otro(db, lector, ahora)),
            or_(P.sm_id.is_(None), con_acceso(lector, ahora), mine),
            unread.is_unread(db, lector.usuario_id),
        )
        .order_by(C.last_message_at.desc().nulls_last(), C.id.desc())
    ).all()
    if not rows:
        return True, 0, 0, []
    own = sum(1 for _, is_mine in rows if is_mine)
    chats = _chats(db, [C.id.in_([chat_id for chat_id, _ in rows[:limit]])], lector, ahora)
    _sin_leer(db, chats, lector)
    return True, own, len(rows) - own, chats


def _sin_leer(db: Session, chats: List[ChatBandeja], lector: Lector) -> None:
    """Each chat's unread messages for this reader."""
    por_chat = unread.counts(db, lector.usuario_id, [c.chat_id for c in chats])
    for c in chats:
        c.unread, c.marked_unread = por_chat.get(c.chat_id, (0, False))


def _prestados(db: Session, chats: List[ChatBandeja], lector: Lector, ahora: datetime) -> None:
    """Which chats the reader covers, for whom and until when: one query per page, and the names if there are any."""
    loans = loans_of(db, lector.usuario_id, lector.sm_id, [c.phone_id for c in chats], ahora)
    for c in chats:
        loan = loan_for(loans, c.phone_id, c.cust_id)
        if loan is not None:
            c.prestado, c.prestado_hasta = True, loan.hasta
    lines = {c.phone_id for c in chats if c.prestado}
    if lines:
        sellers = dict(db.execute(select(P.id, P.sm_id).where(P.id.in_(lines))).all())
        names = cliente_contacto.nombres_vendedores(db, list(sellers.values()))
        for c in chats:
            if c.prestado:
                c.prestado_de = names.get(sellers[c.phone_id])


def _organizacion(db: Session, chats: List[ChatBandeja], lector: Lector) -> None:
    """Each chat's folder in my view and the flags on it I see (globals first, then by name): two queries per page."""
    ids = [c.chat_id for c in chats]
    if not ids:
        return
    carpeta_de = dict(
        db.execute(
            select(CC.chat_id, CC.carpeta_id).where(CC.usuario_id == lector.usuario_id, CC.chat_id.in_(ids))
        ).all()
    )
    puestas: Dict[int, List[EtiquetaChat]] = {}
    filas = db.execute(
        select(CE.chat_id, E.id, E.nombre, E.color, E.usuario_id)
        .join(E, E.id == CE.etiqueta_id)
        .where(CE.chat_id.in_(ids), or_(E.usuario_id.is_(None), E.usuario_id == lector.usuario_id))
        .order_by(E.usuario_id.isnot(None), func.lower(E.nombre))
    )
    for chat_id, etiqueta_id, nombre, color, dueno in filas:
        puestas.setdefault(chat_id, []).append(EtiquetaChat(etiqueta_id, nombre, color, dueno is None))
    for c in chats:
        c.carpeta_id = carpeta_de.get(c.chat_id)
        c.etiquetas = puestas.get(c.chat_id, [])


def listar_chats(
    db: Session,
    *,
    phone_id: Optional[int],
    filtro: Optional[str],
    q: Optional[str],
    lector: Lector,
    limit: int,
    offset: int,
    ahora: Optional[datetime] = None,
) -> Tuple[List[ChatBandeja], int, Dict[str, Optional[int]], List[Linea]]:
    """One page of the inbox, newest message first, its total, the count of every filter on the line (`mios` is
    None when the user is no GBP vendedor and never handed a chat off) and the active lines."""
    items, total, conteos, lineas, _ = listar_organizado(
        db,
        phone_id=phone_id,
        filtro=filtro,
        q=q,
        lector=lector,
        limit=limit,
        offset=offset,
        ahora=ahora,
        organizar=False,
    )
    return items, total, conteos, lineas


def listar_organizado(
    db: Session,
    *,
    phone_id: Optional[int],
    filtro: Optional[str],
    q: Optional[str],
    lector: Lector,
    limit: int,
    offset: int,
    carpeta: Union[int, str, None] = None,
    etiqueta: Optional[int] = None,
    ahora: Optional[datetime] = None,
    organizar: bool = True,
    chat_ids: Optional[Sequence[int]] = None,
) -> Tuple[List[ChatBandeja], int, Dict[str, Optional[int]], List[Linea], List[ConteoCarpeta]]:
    """`listar_chats` plus the rail of my folders (carpetas PR 2). `carpeta` (one of my folders or BANDEJA) and
    `etiqueta` narrow the page, its total and the counts; the rail takes every filter but `carpeta`. Everything stays
    within `visible()`, so the chats it hides (e.g. familiar ones) never show nor count. `organizar` False skips the
    rail and each chat's folder and flags (the plain list of `listar_chats`). `chat_ids`: only those rows, among the
    ones matching (the live list updates just what changed); the total and the counts stay whole."""
    ahora = ahora or datetime.now(timezone.utc)
    estado, _, _, _ = columnas_estado()
    sm_id, _ = _vendedor_sql()
    sm_usuario = lector.sm_id
    condiciones = _condiciones(estado, sm_id, lector, ahora, cubierto_por_otro(db, lector, ahora))
    desde = desde_chats(con_ultimo=False)  # counting needs no last message
    # Every filter, plus "míos" that wait for an answer (Inicio's "Mis pendientes"; not a filter of its own), the ones
    # he answers for a colleague included.
    cubre = lo_cubre(lector, ahora)
    pendientes = and_(or_(condiciones["mios"], cubre), condiciones["sin_responder"])
    contados = {**condiciones, "mios_sin_responder": pendientes}
    en_carpeta, con_etiqueta = _organizar(db, lector, carpeta, etiqueta)

    en_linea = [visible(lector, ahora)] + ([P.id == phone_id] if phone_id else []) + con_etiqueta
    busqueda = _busqueda_bandeja(q)
    sin_carpeta = list(en_linea)
    if filtro:
        sin_carpeta.append(condiciones[filtro])
    if busqueda is not None:
        sin_carpeta.append(busqueda)
    carpetas = _carpetas(db, desde, sin_carpeta, condiciones["sin_responder"], lector) if organizar else []
    en_linea += en_carpeta

    conteos_row = db.execute(
        desde(select(func.count(C.id), *(func.sum(case((c, 1), else_=0)) for c in contados.values()))).where(*en_linea)
    ).one()
    conteos: Dict[str, Optional[int]] = {"todos": conteos_row[0]}
    conteos.update({k: int(v or 0) for k, v in zip(contados, conteos_row[1:])})
    # "Míos" is no filter for a user with no GBP vendedor who never handed a chat off; one who did keeps it on every
    # line (0 where none of his are), so it does not vanish when he switches lines.
    if not sm_usuario and not _derivo_alguna(db, lector.usuario_id):
        conteos["mios"] = None
        if not db.scalar(desde(select(C.id)).where(cubre).limit(1)):
            conteos["mios_sin_responder"] = None

    filtros = sin_carpeta + en_carpeta

    total = db.execute(desde(select(func.count(C.id))).where(*filtros)).scalar_one()
    solo = [C.id.in_(set(chat_ids))] if chat_ids is not None else []
    items = _chats(db, filtros + solo, lector, ahora, limit=limit, offset=offset)
    if organizar:
        _organizacion(db, items, lector)
        _sin_leer(db, items, lector)
        _prestados(db, items, lector, ahora)
    lineas = [
        Linea(p.id, p.label)
        for p in db.scalars(select(P).where(_linea_util(), linea_visible(lector, ahora)).order_by(P.id))
    ]
    return items, total, conteos, lineas, carpetas


def _chats(
    db: Session, filtros, lector: Lector, ahora: datetime, *, limit: Optional[int] = None, offset: int = 0
) -> List[ChatBandeja]:
    """The inbox rows matching `filtros`, newest message first, as this reader sees them."""
    estado, volvio, _, _ = columnas_estado()
    sm_id, fuente = _vendedor_sql()
    sin_responder = _condiciones(estado, sm_id, lector, ahora, cubierto_por_otro(db, lector, ahora))["sin_responder"]
    sistema = select(Usuario.id).where(Usuario.username == SYSTEM_USERNAME).scalar_subquery()
    consulta = (
        desde_chats()(
            select(
                C.id,
                C.peer_phone,
                C.contact_name,
                P.id.label("phone_id"),
                P.label.label("linea"),
                estado.label("estado"),
                and_(volvio, estado == "pendiente").label("volvio"),
                C.last_message_at,
                C.last_inbound_at,
                sin_responder.label("sin_responder"),
                _cierre_vigente().order_by(K.clasificado_at.desc()).limit(1).scalar_subquery().label("cierre"),
                exists(_cierre_vigente().where(K.clasificado_por == sistema)).label("closed_by_system"),
                M.id.label("m_id"),
                M.from_me,
                M.kind,
                M.body,
                M.has_media,
                M.revoked_at,
                C.cust_id,
                Cu.cust_name,
                sm_id.label("sm_id"),
                fuente.label("fuente"),
            )
        )
        .where(*filtros)
        .order_by(C.last_message_at.desc().nulls_last(), C.id.desc())
        .offset(offset)
    )
    if limit is not None:
        consulta = consulta.limit(limit)
    rows = db.execute(consulta).all()
    nombres = cliente_contacto.nombres_vendedores(db, [r.sm_id for r in rows])
    vueltos = returned_at(db, lector, [(r.id, r.phone_id, r.cust_id) for r in rows if r.sin_responder], ahora)
    return [
        ChatBandeja(
            chat_id=r.id,
            telefono=r.peer_phone,
            nombre=r.contact_name,
            phone_id=r.phone_id,
            linea=r.linea,
            estado=r.estado,
            volvio_a_escribir=bool(r.volvio),
            ultimo_mensaje=r.last_message_at,
            sin_responder_desde=_later(r.last_inbound_at, vueltos.get(r.id)) if r.sin_responder else None,
            cierre=r.cierre,
            closed_by_system=bool(r.closed_by_system),
            ultimo=_ultimo(r) if r.m_id is not None else None,
            cust_id=r.cust_id,
            cliente=cliente_contacto.texto(r.cust_name) if r.cust_id else None,
            vendedor=Vendedor(r.sm_id, nombres.get(r.sm_id) if r.sm_id else None, r.fuente if r.sm_id else None),
        )
        for r in rows
    ]


def _later(cuando: datetime, otro: Optional[datetime]) -> datetime:
    comparable = cuando.replace(tzinfo=timezone.utc) if cuando.tzinfo is None else cuando
    return otro if otro is not None and otro > comparable else cuando


def _ultimo(r) -> Ultimo:
    eliminado = r.revoked_at is not None
    texto = None if eliminado or not r.body else r.body[:LARGO_VISTA]
    return Ultimo(de_mi=bool(r.from_me), tipo=r.kind, texto=texto, tiene_media=bool(r.has_media), eliminado=eliminado)


def legibles(db: Session, chat_ids: Sequence[int], lector: Lector, ahora: Optional[datetime] = None) -> Set[int]:
    """Which of `chat_ids` are inbox chats this user may read (the list's own rule, `visible()`), in one query: for
    other screens that point at a chat (e.g. a CRM opportunity's origin) and must not reveal one the user cannot
    open."""
    if not chat_ids:
        return set()
    consulta = desde_chats(con_ultimo=False)(select(C.id)).where(C.id.in_(set(chat_ids)), visible(lector, ahora))
    return set(db.scalars(consulta))


def auditoria_sin_texto(db: Session, usuario: Usuario, filas: Sequence[Auditoria]) -> Set[int]:
    """The audit rows whose message text this user may not read (owner 28/12: "Solo el que tiene acceso al
    whatsapp"): an edited message of a chat that is not in his inbox, or whose chat is gone."""
    ediciones = {f.id: f.entidad_id for f in filas if f.tipo_accion == TipoAccion.WHATSAPP_MENSAJE_EDITADO}
    if not ediciones:
        return set()
    if not verificar_permiso(db, usuario, "whatsapp.ver"):
        return set(ediciones)
    lee = legibles(db, [c for c in ediciones.values() if c is not None], lector_de(db, usuario))
    return {fila for fila, chat_id in ediciones.items() if chat_id not in lee}


def sin_texto(valores: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """An audit row's values without the message's text, saying that it is hidden."""
    if not isinstance(valores, dict) or "texto" not in valores:
        return valores
    return {**{k: v for k, v in valores.items() if k != "texto"}, "texto_oculto": True}


def ids_de_cliente(db: Session, cust_id: int) -> List[int]:
    """The chats linked to a customer, ids only."""
    return list(db.scalars(select(C.id).where(C.cust_id == cust_id)))


_CHATS_PER_READ = 200


def readers_by_user(db: Session, chat_ids: Sequence[int]) -> Dict[int, Set[int]]:
    """Who may read which of `chat_ids`, as `{user_id: {chat_id}}`: every active user with `whatsapp.ver`, each under
    the inbox's own rule (`visible()`), in one query per `_CHATS_PER_READ` chats. For the live events: a user absent
    here must not learn that the chat changed."""
    con_permiso = users_with_permissions(db, ["whatsapp.ver", TODAS_LINEAS])
    sm_ids = db.execute(select(Usuario.id, Usuario.sm_id).where(Usuario.id.in_(con_permiso["whatsapp.ver"]))).all()
    lectores = [Lector(uid, sm_id, uid in con_permiso[TODAS_LINEAS]) for uid, sm_id in sm_ids]
    ids = sorted(set(chat_ids))
    resultado: Dict[int, Set[int]] = {}
    if not lectores:
        return resultado
    ahora = datetime.now(timezone.utc)
    for i in range(0, len(ids), _CHATS_PER_READ):
        tanda = ids[i : i + _CHATS_PER_READ]
        consulta = union_all(
            *(
                desde_chats(con_ultimo=False)(select(literal(x.usuario_id), C.id)).where(
                    C.id.in_(tanda), visible(x, ahora)
                )
                for x in lectores
            )
        )
        for usuario_id, chat_id in db.execute(consulta):
            resultado.setdefault(usuario_id, set()).add(chat_id)
    return resultado


def chat(
    db: Session, chat_id: int, lector: Lector, ahora: Optional[datetime] = None
) -> Tuple[ChatBandeja, List[ChatBandeja]]:
    """One inbox chat and the customer's other chats (design 01 "Otros chats de este cliente"): the same linked
    customer on any line, or the same number on another line, newest first and at most `OTROS_CHATS`; both only
    among the chats this user may read. 404 when it is not an inbox chat or not his to read."""
    ahora = ahora or datetime.now(timezone.utc)
    puede = visible(lector, ahora)
    encontrado = _chats(db, [C.id == chat_id, puede], lector, ahora)
    if not encontrado:
        raise ContactoError("Chat no encontrado", status=404)
    actual = encontrado[0]
    mismo = [C.peer_phone == actual.telefono]
    if actual.cust_id is not None:
        mismo.append(C.cust_id == actual.cust_id)
    return actual, _chats(db, [C.id != chat_id, or_(*mismo), puede], lector, ahora, limit=OTROS_CHATS)


def chats_de_clientes(
    db: Session, cust_ids: Sequence[int], lector: Lector, ahora: Optional[datetime] = None
) -> Dict[int, int]:
    """Each customer's newest linked inbox chat this user may read, as `{cust_id: chat_id}` (the Métricas por fuera
    "Clientes" ranking links a customer to its chat, metricas-fuera-ranking-clientes L2). Customers without one are
    left out. Same reach as the inbox list: 1:1 chats on active lines, never the test session, only readable ones."""
    if not cust_ids:
        return {}
    consulta = (
        desde_chats(con_ultimo=False)(select(C.cust_id, C.id))
        .where(C.cust_id.in_(set(cust_ids)), visible(lector, ahora))
        .order_by(C.cust_id, C.last_message_at.desc().nulls_last(), C.id.desc())
    )
    chats: Dict[int, int] = {}
    for cust_id, chat_id in db.execute(consulta):
        chats.setdefault(cust_id, chat_id)
    return chats


def mensajes(
    db: Session,
    chat_id: int,
    lector: Lector,
    *,
    antes_de: Optional[int],
    limit: int,
    after_id: Optional[int] = None,
    message_ids: Optional[Sequence[int]] = None,
) -> Tuple[List[Mensaje], bool]:
    """The chat's `limit` messages before message `antes_de` (None = the newest), oldest first, and whether older ones
    exist. Replies carry the quoted message when it is stored. 404 when the chat is not this user's to read.
    The live chat asks instead for `message_ids` (the ones that changed) and/or `after_id` (what it missed while
    disconnected: the messages stored after that one, whatever their time); then the second value says whether more
    were stored after the last one returned."""
    legible = desde_chats(con_ultimo=False)(select(C.id)).where(C.id == chat_id, visible(lector))
    if not db.scalar(legible):
        raise ContactoError("Chat no encontrado", status=404)
    por_otra = lines_left_by(db, chat_id)
    # Without any (nearly every chat) the plain condition keeps the page on its index.
    del_chat = or_(M.chat_id == chat_id, M.id.in_(por_otra)) if por_otra else M.chat_id == chat_id
    consulta = select(M).where(del_chat)
    if antes_de is not None:
        cursor = db.scalar(select(M.ts).where(M.id == antes_de, del_chat))
        if cursor is None:
            raise ContactoError("Mensaje no encontrado", status=404)
        consulta = consulta.where(or_(M.ts < cursor, and_(M.ts == cursor, M.id < antes_de)))
    if after_id is not None or message_ids is not None:
        pedidos = [M.id.in_(message_ids or [])]
        if after_id is not None:
            pedidos.append(M.id > after_id)
        filas = list(db.scalars(consulta.where(or_(*pedidos)).order_by(M.id).limit(limit + 1)))
        hay_mas = len(filas) > limit
        filas = sorted(filas[:limit], key=lambda m: (m.ts, m.id))
    else:
        filas = list(db.scalars(consulta.order_by(M.ts.desc(), M.id.desc()).limit(limit + 1)))
        hay_mas = len(filas) > limit
        filas = list(reversed(filas[:limit]))

    citados = _citados(db, chat_id, {m.reply_to_waha_id for m in filas if m.reply_to_waha_id})
    items = [_mensaje(m, citados) for m in filas]
    for item in items:
        item.via_linea = por_otra.get(item.id)
    return items, hay_mas


def lent_chats_showing(db: Session, mensaje_ids: Sequence[int]) -> List[Tuple[int, int]]:
    """`(lent chat, message)` of those of these messages that were written from a lent chat and left by another line.
    Whether it is shown there is `lines_left_by`'s to say (a familiar of that line is not)."""
    filas = db.execute(
        select(WhatsappEnvio.chat_id, WhatsappEnvio.mensaje_id).where(
            WhatsappEnvio.mensaje_id.in_(mensaje_ids), WhatsappEnvio.via_phone_id.is_not(None)
        )
    )
    return [(chat_id, mensaje_id) for chat_id, mensaje_id in filas]


def lines_left_by(db: Session, chat_id: int) -> Dict[int, str]:
    """The messages of ours written from this chat that left by another line (it was lent), as `{message_id: line}`:
    they are stored in that line's chat and shown here too. Never one to a number that line has as a familiar."""
    filas = db.execute(
        select(WhatsappEnvio.mensaje_id, P.label)
        .join(P, P.id == WhatsappEnvio.via_phone_id)
        .join(C, C.id == WhatsappEnvio.chat_id)
        .where(
            WhatsappEnvio.chat_id == chat_id,
            WhatsappEnvio.via_phone_id.is_not(None),
            WhatsappEnvio.mensaje_id.is_not(None),
            not_(exists().where(WhatsappFamiliar.phone_id == P.id, WhatsappFamiliar.numero == C.peer_phone)),
        )
    )
    return {mensaje_id: linea for mensaje_id, linea in filas}


def _id_whatsapp(waha_id: str) -> str:
    """The bare WhatsApp message id inside a stored `waha_id` (`<fromMe>_<chat jid>_<id>[_<participant>]`), which is
    what a reply's `replyTo.id` carries; any other shape is returned as is."""
    partes = waha_id.split("_")
    return partes[2] if len(partes) >= 3 and partes[0] in ("true", "false") else waha_id


def _like_literal(texto: str) -> str:
    return texto.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _citados(db: Session, chat_id: int, ids: Set[str]) -> Dict[str, List[WhatsappMessage]]:
    """The chat's stored messages that may be quoted by `ids`, keyed by the quoted id, oldest first: a reply carries
    the bare WhatsApp id (WAHA GOWS), older rows may carry the full `waha_id`. Resolved on read, so the stored quotes
    need no rewrite. Two rows may share a bare id; `_cita_de` picks one of them."""
    if not ids:
        return {}
    condiciones = []
    for rid in ids:
        lit = _like_literal(rid)
        condiciones += [
            M.waha_id == rid,
            M.waha_id.like(f"%\\_{lit}", escape="\\"),
            M.waha_id.like(f"%\\_{lit}\\_%", escape="\\"),
        ]
    citados: Dict[str, List[WhatsappMessage]] = {}
    consulta = select(M).where(M.chat_id == chat_id, or_(*condiciones)).order_by(M.ts, M.id)
    for q in db.scalars(consulta):
        for clave in {q.waha_id, _id_whatsapp(q.waha_id)} & ids:
            citados.setdefault(clave, []).append(q)
    return citados


def _cita_de(m: WhatsappMessage, candidatos: List[WhatsappMessage]) -> Optional[WhatsappMessage]:
    """The quoted row among `candidatos` (oldest first), the same on every read: the one whose full `waha_id` is the
    quote, else the oldest sent by the other side of the reply (a reply answers the other party), else the oldest."""
    exacto = next((q for q in candidatos if q.waha_id == m.reply_to_waha_id), None)
    if exacto is not None:
        return exacto
    otro_lado = next((q for q in candidatos if bool(q.from_me) != bool(m.from_me)), None)
    return otro_lado or (candidatos[0] if candidatos else None)


def mensajes_con_media_desde(
    db: Session, desde: datetime, tipos: Sequence[str]
) -> List[Tuple[str, str, str, Optional[int]]]:
    """(waha_id, session, chat jid, size) of the messages with media of kinds `tipos` since `desde`, newest first, on
    the inbox's chats and lines (1:1 with a number, active phones, never the test session), deleted ones left out.
    For the worker's prefetch: not scoped to a user."""
    consulta = (
        select(M.waha_id, P.session, C.jid, M.media_size)
        .select_from(M)
        .join(C, C.id == M.chat_id)
        .join(P, P.id == C.phone_id)
        .where(
            M.has_media.is_(True),
            M.kind.in_(tipos),
            M.ts >= desde,
            M.revoked_at.is_(None),
            C.is_group.is_(False),
            C.peer_phone.isnot(None),
            _linea_util(),
        )
        .order_by(M.ts.desc(), M.id.desc())
    )
    return [tuple(f) for f in db.execute(consulta).all()]


def mensaje_con_media(db: Session, mensaje_id: int, lector: Lector) -> Optional[Tuple[WhatsappMessage, str, str]]:
    """Message `mensaje_id` with media, its phone's WAHA session and its chat's jid, when the user may read its chat
    (the same condition as `mensajes`: an inbox chat on a line he may read); None otherwise."""
    fila = mensaje_legible(db, mensaje_id, lector)
    return fila if fila and fila[0].has_media else None


def mensaje_legible(db: Session, mensaje_id: int, lector: Lector) -> Optional[Tuple[WhatsappMessage, str, str]]:
    """Message `mensaje_id` (text or media), its phone's WAHA session and its chat's jid, when the user may read its
    chat, or the lent chat that shows it (the same rule as `mensajes`); None otherwise. What a forward may re-send."""
    consulta = desde_chats(con_ultimo=False)(select(M, P.session, C.jid)).join(M, M.chat_id == C.id)
    fila = db.execute(consulta.where(M.id == mensaje_id, visible(lector))).first()
    if fila is None and _shown_in_lent_chat(db, mensaje_id, lector):
        fila = db.execute(consulta.where(M.id == mensaje_id)).first()
    return tuple(fila) if fila else None


def _shown_in_lent_chat(db: Session, mensaje_id: int, lector: Lector) -> bool:
    """Whether the user reads the lent chat this message was written from, having left by another line."""
    desde = [chat_id for chat_id, _ in lent_chats_showing(db, [mensaje_id])]
    return any(mensaje_id in lines_left_by(db, chat_id) for chat_id in legibles(db, desde, lector))


PLAZO_EDICION = timedelta(minutes=15)  # WhatsApp's own limit
TIPOS_TEXTO = ("conversation", "extendedTextMessage")


def editable_hasta(m: WhatsappMessage) -> Optional[datetime]:
    """Until when WhatsApp lets us edit it; None when it is not a text of ours, or was deleted."""
    if not m.from_me or m.has_media or m.revoked_at is not None or m.kind not in TIPOS_TEXTO or not m.body:
        return None
    return m.ts + PLAZO_EDICION


def _mensaje(m: WhatsappMessage, citados: Dict[str, List[WhatsappMessage]]) -> Mensaje:
    eliminado = m.revoked_at is not None
    cita = None
    if m.reply_to_waha_id:
        q = _cita_de(m, citados.get(m.reply_to_waha_id, []))
        if q is not None:
            borrado = q.revoked_at is not None
            texto = None if borrado else (q.body or en_texto(q.contactos))
            cita = Cita(
                de_mi=bool(q.from_me),
                texto=texto[:LARGO_VISTA] if texto else None,
                media_tipo=None if borrado or not q.has_media else (q.media_mimetype or "application/octet-stream"),
            )
        else:
            cita = Cita(de_mi=None, texto=m.reply_to_body[:LARGO_VISTA] if m.reply_to_body else None)
    return Mensaje(
        id=m.id,
        de_mi=bool(m.from_me),
        ts=m.ts,
        tipo=m.kind,
        texto=None if eliminado else m.body,
        ack=m.ack,
        tiene_media=bool(m.has_media),
        media_tipo=m.media_mimetype,
        media_bytes=m.media_size,
        editado=m.edited_at is not None,
        eliminado=eliminado,
        cita=cita,
        delivered_at=m.delivered_at,
        read_at=m.read_at,
        editado_at=m.edited_at,
        editable_hasta=editable_hasta(m),
        contactos=None if eliminado else m.contactos,
    )


def chat_legible(db: Session, chat_id: int, lector: Lector) -> bool:
    """Whether the chat is in this user's inbox (a 1:1 chat on a usable line he may read), as the list shows it."""
    return db.scalar(desde_chats(con_ultimo=False)(select(C.id)).where(C.id == chat_id, visible(lector))) is not None
