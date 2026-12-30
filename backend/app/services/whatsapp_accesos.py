"""Who reads which WhatsApp line (WAHA bandeja B1b; handoffs/waha-bandeja-plan.md section C).

Owner L-owner-0312-2: everyone reads and writes the shared line; each seller reads only his own line, unless its chats
are lent to someone else (e.g. vacations). L-owner-0312-4: a manager reads every line.

A user with `whatsapp.ver` reads a chat when:
- its line is shared (`whatsapp_phones.sm_id` NULL, e.g. Ventas_General), or
- its line is the user's own (`sm_id` = the user's GBP vendedor), or
- the user has `whatsapp.ver_todas_lineas` (read-only), or
- he covers a colleague: a live loan of that line, or of the customer it is linked to on that line
  (`whatsapp_accesos_cliente`).

Owner 30/12 ("también contesta o la opción de contestarlo con otra línea", "prestar el acceso a la línea", "Daniela
puede"): a loan is of one customer or of the whole line (new and unlinked chats too), and who covers answers from the lent line or
by another line he may already write on (`loan_for` / `services/whatsapp/envios.route`). Loans are given and taken away
by the line's owner, `whatsapp.prestar` or `whatsapp.config`, and are audited. `whatsapp.ver_todas_lineas` never writes.

Familiar chats (owner L10, L12; handoffs/whatsapp-familiar-plan.md): a number in `whatsapp_familiares` for a line hides
its chat on that line from everyone but the line's owner (`whatsapp_phones.owner_usuario_id`), every-line readers and
who covers him included, and only while the mark is bound to him (`whatsapp_familiares.duenio_usuario_id`). A mark bound
to nobody or to a previous owner is inherited: its chat is hidden from everyone, the new owner included, until he
adopts or releases it. A line without an owner hides them from everyone."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Dict, List, Optional, Sequence
from zoneinfo import ZoneInfo

from sqlalchemy import and_, exists, false, not_, or_, select, true
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from app.models.auditoria import (
    ENTIDAD_POR_TIPO,
    ENTIDAD_WHATSAPP_CHAT,
    ENTIDAD_WHATSAPP_LINEA,
    Auditoria,
    TipoAccion,
    de_entidad,
)
from app.models.tb_customer import TBCustomer
from app.models.usuario import Usuario
from app.models.whatsapp import WhatsappAccesoCliente, WhatsappChat, WhatsappFamiliar, WhatsappPhone
from app.services.cliente_contacto import COMP_ID, ContactoError, cliente_existente, nombres_vendedores, texto
from app.services.permisos_service import users_with_permissions, verificar_permiso

A = WhatsappAccesoCliente
C = WhatsappChat
F = WhatsappFamiliar
P = WhatsappPhone


@dataclass(frozen=True)
class Lector:
    """The user reading the inbox: id, GBP vendedor (`usuarios.sm_id`) and whether he reads every line."""

    usuario_id: int
    sm_id: Optional[int]
    todas_lineas: bool = False


TODAS_LINEAS = "whatsapp.ver_todas_lineas"
VER, RESPONDER, PRESTAR, CONFIG = "whatsapp.ver", "whatsapp.responder", "whatsapp.prestar", "whatsapp.config"
SESION_PRUEBA = "test"  # the WAHA test session
_ZONA = ZoneInfo("America/Argentina/Buenos_Aires")


def lector_de(db: Session, usuario: Usuario) -> Lector:
    """The inbox reader for `usuario`: the one rule every screen that reads or points at a chat uses (ecc2)."""
    return Lector(usuario.id, usuario.sm_id, verificar_permiso(db, usuario, TODAS_LINEAS))


def _vigente(ahora: datetime, de=A):
    return and_(de.revocado_at.is_(None), de.desde <= ahora, or_(de.hasta.is_(None), de.hasta > ahora))


def _linea_abierta(lector: Lector):
    """Lines the user reads whole: the shared ones and his own."""
    propia = P.sm_id == lector.sm_id if lector.sm_id else false()
    return or_(P.sm_id.is_(None), propia)


def oculto_familiar(usuario_id: Optional[int]):
    """SQL condition on a query joining chats (`C`) and their phone (`P`): a familiar chat this user may not see, i.e.
    its number is a familiar of its line and the user is not BOTH the line's owner and the owner the mark is bound to.
    NULL-safe: a mark or a line without an owner hides the chat from everyone. None = no user: every familiar chat."""
    marca = [F.phone_id == C.phone_id, F.numero == C.peer_phone]
    if usuario_id is None:
        return exists().where(*marca)
    ajena = or_(
        F.duenio_usuario_id.is_(None),
        F.duenio_usuario_id != usuario_id,
        P.owner_usuario_id.is_(None),
        P.owner_usuario_id != usuario_id,
    )
    return exists().where(*marca, ajena)


def familiares_ocultos(db: Session, phone: WhatsappPhone, usuario_id: int) -> set[str]:
    """The familiar numbers of line `phone` this user may not see (`oculto_familiar`'s rule): all of them, but the marks
    bound to him on a line he owns."""
    marcas = db.query(F.numero, F.duenio_usuario_id).filter(F.phone_id == phone.id)
    return {numero for numero, duenio in marcas if not (duenio == usuario_id == phone.owner_usuario_id)}


# The audit actions about a chat: their row names the chat (and a send row the line and the number, in its message id).
_TIPOS_DE_CHAT = [tipo for tipo, entidad in ENTIDAD_POR_TIPO.items() if entidad == ENTIDAD_WHATSAPP_CHAT]


def auditoria_oculta(usuario_id: Optional[int]):
    """SQL condition on a query over `Auditoria`: a row about a familiar chat this user may not see (`oculto_familiar`).
    A row written before the entity columns, not backfilled yet, carries the chat id in `item_id`."""
    del_chat = or_(
        and_(Auditoria.entidad_tipo == ENTIDAD_WHATSAPP_CHAT, Auditoria.entidad_id == C.id),
        and_(Auditoria.tipo_accion.in_(_TIPOS_DE_CHAT), Auditoria.entidad_id.is_(None), Auditoria.item_id == C.id),
    )
    return exists().where(P.id == C.phone_id, del_chat, oculto_familiar(usuario_id))


def es_familiar(db: Session, phone_id: int, numero: Optional[str]) -> bool:
    """Whether `numero` is a familiar of line `phone_id`."""
    if numero is None:
        return False
    return db.scalar(select(F.id).where(F.phone_id == phone_id, F.numero == numero).limit(1)) is not None


def visible(lector: Lector, ahora: Optional[datetime] = None):
    """SQL condition on a query joining chats (`C`) and their phone (`P`): the chats this user may read. Familiar
    chats are left out for everyone but the line's owner, every-line readers included."""
    propio = not_(oculto_familiar(lector.usuario_id))
    if lector.todas_lineas:
        return propio
    ahora = ahora or datetime.now(timezone.utc)
    return and_(or_(_linea_abierta(lector), con_acceso(lector, ahora)), propio)


def con_acceso(lector: Lector, ahora: datetime):
    """SQL condition on `C`: the user covers this chat, with a live loan of its line or of its customer on its line."""
    return exists().where(
        A.usuario_id == lector.usuario_id,
        A.phone_id == C.phone_id,
        or_(A.cust_id.is_(None), A.cust_id == C.cust_id),
        _vigente(ahora),
    )


def _contesta(ahora: datetime):
    """The live loans that answer the chat `C`, as `envios.route` decides it: a person's loan of the customer goes
    before theirs of the whole line, and none answers a familiar of the line it answers by."""
    B = aliased(A)
    del_cliente = exists().where(
        B.usuario_id == A.usuario_id,
        B.phone_id == A.phone_id,
        B.cust_id == C.cust_id,
        B.puede_responder.is_(True),
        _vigente(ahora, B),
    )
    familiar = exists().where(F.phone_id == A.responder_phone_id, F.numero == C.peer_phone)
    return and_(
        A.puede_responder.is_(True),
        A.phone_id == C.phone_id,
        or_(and_(A.cust_id.is_(None), not_(del_cliente.correlate(A, C))), A.cust_id == C.cust_id),
        _vigente(ahora),
        not_(familiar.correlate(A, C)),
    )


@dataclass(frozen=True)
class FamiliarElsewhere:
    """A chat whose number is a familiar of other lines (`by`): no loan that answers by them covers it."""

    chat_id: int
    phone_id: int
    cust_id: Optional[int]
    by: frozenset[int]


def familiar_elsewhere(db: Session, loans: Sequence[A]) -> List[FamiliarElsewhere]:
    """The chats of the lent lines that are a familiar of a line some of these loans answer by. Nearly always none."""
    by = {a.responder_phone_id for a in loans if a.responder_phone_id is not None}
    if not by:
        return []
    found: Dict[tuple[int, int, Optional[int]], set[int]] = {}
    for *chat, line in db.execute(
        select(C.id, C.phone_id, C.cust_id, F.phone_id)
        .join(F, F.numero == C.peer_phone)
        .where(C.phone_id.in_({a.phone_id for a in loans}), F.phone_id.in_(by))
    ):
        found.setdefault(tuple(chat), set()).add(line)
    return [FamiliarElsewhere(*chat, frozenset(lines)) for chat, lines in found.items()]


def lo_cubre(lector: Lector, ahora: datetime):
    """SQL condition on `C`: the user answers this chat for a colleague now, so it counts for him."""
    return exists().where(A.usuario_id == lector.usuario_id, _contesta(ahora))


def cubierto_por_otro(db: Session, lector: Lector, ahora: datetime):
    """SQL condition on `C` and `P`: a chat of the user's own line that somebody else answers now (owner 30/12: "no
    debería computarse durante ese periodo"): it waits for whoever covers, not for him. Never NULL. No chat is left
    waiting for nobody: a familiar one (of this line, or of the one the answers leave by) is never covered, and a loan
    whose person was deactivated, lost a permission or has no good line to answer by takes nothing away from the
    seller."""
    if not lector.sm_id:
        return false()
    loans = db.scalars(
        select(A)
        .join(P, P.id == A.phone_id)
        .where(
            P.sm_id == lector.sm_id,
            A.usuario_id != lector.usuario_id,
            A.puede_responder.is_(True),
            _vigente(ahora),
        )
    ).all()
    if not loans:  # nearly always
        return false()
    return and_(exists().where(A.id.in_(answerable(db, loans)), _contesta(ahora)), not_(oculto_familiar(None)))


def answerable(db: Session, loans: Sequence[A]) -> set[int]:
    """Which of these live loans have somebody who can answer now: an active person who reads and answers WhatsApp, by
    a line in use."""
    if not loans:
        return set()
    con_permiso = users_with_permissions(db, [VER, RESPONDER])  # active users only
    pueden = con_permiso[VER] & con_permiso[RESPONDER]
    return {a.id for a in loans if a.usuario_id in pueden and _answers_by_a_good_line(db, a)}


def _answers_by_a_good_line(db: Session, loan: A) -> bool:
    if loan.responder_phone_id is None:
        return True
    other, sm_id = db.get(P, loan.responder_phone_id), db.get(Usuario, loan.usuario_id).sm_id
    return usable(other) and writes_on(other, sm_id)


def returned_at(
    db: Session, lector: Lector, chats: Sequence[tuple[int, int, Optional[int]]], ahora: datetime
) -> Dict[int, datetime]:
    """`{chat_id: when its last loan ended}` of these `(chat, line, customer)` on the user's own line: what is still
    unanswered counts for him from then."""
    if not lector.sm_id or not chats:
        return {}
    lent = db.scalars(
        select(A)
        .join(P, P.id == A.phone_id)
        .where(
            P.sm_id == lector.sm_id,
            A.phone_id.in_({phone_id for _, phone_id, _ in chats}),
            A.puede_responder.is_(True),
            A.usuario_id != lector.usuario_id,
            or_(A.revocado_at <= ahora, A.hasta <= ahora),
        )
    ).all()
    never = {c.chat_id: c.by for c in familiar_elsewhere(db, lent)}
    ended: Dict[int, datetime] = {}
    for a in lent:
        fin = min(_aware(t) for t in (a.revocado_at, a.hasta) if t is not None)
        if fin <= _aware(a.desde):
            continue  # taken away before it started
        for chat_id, phone_id, cust_id in chats:
            covered = a.responder_phone_id not in never.get(chat_id, ())
            if a.phone_id == phone_id and a.cust_id in (None, cust_id) and covered:
                ended[chat_id] = max(fin, ended.get(chat_id, fin))
    return ended


def sellers_of(db: Session, phone_id: int) -> List[int]:
    """The active users whose own line this is."""
    return list(
        db.scalars(
            select(Usuario.id).join(P, P.sm_id == Usuario.sm_id).where(P.id == phone_id, Usuario.activo.is_(True))
        )
    )


def linea_visible(lector: Lector, ahora: Optional[datetime] = None):
    """SQL condition on `P`: the lines to show as tabs (read whole, or with a live loan for this user)."""
    if lector.todas_lineas:
        return true()
    ahora = ahora or datetime.now(timezone.utc)
    concedido = exists().where(A.usuario_id == lector.usuario_id, A.phone_id == P.id, _vigente(ahora))
    return or_(_linea_abierta(lector), concedido)


def loans_of(
    db: Session, usuario_id: int, sm_id: Optional[int], phone_ids: Sequence[int], ahora: Optional[datetime] = None
) -> List[A]:
    """The user's live loans on these lines (never one that is his own by now), the one that decides first: a loan that answers before a read-only one,
    a customer's before a whole line's, then the newest."""
    if not phone_ids:
        return []
    suya = exists().where(P.id == A.phone_id, P.sm_id == sm_id) if sm_id else false()
    consulta = select(A).where(
        A.usuario_id == usuario_id,
        A.phone_id.in_(set(phone_ids)),
        _vigente(ahora or datetime.now(timezone.utc)),
        not_(suya),
    )
    return list(
        db.scalars(consulta.order_by(A.puede_responder.desc(), A.cust_id.is_(None), A.desde.desc(), A.id.desc()))
    )


def loan_for(loans: Sequence[A], phone_id: int, cust_id: Optional[int]) -> Optional[A]:
    """The loan of `loans` (`loans_of`) a chat of this line and customer is covered by."""
    return next((a for a in loans if a.phone_id == phone_id and a.cust_id in (None, cust_id)), None)


def borrowers(db: Session, phone_id: int) -> List[int]:
    """Who covers something of this line now."""
    return list(
        db.scalars(select(A.usuario_id).where(A.phone_id == phone_id, _vigente(datetime.now(timezone.utc))).distinct())
    )


@dataclass
class Acceso:
    """A loan, live or not started yet. `cust_id` None = the whole line. `responde_linea`: the line the answers leave
    by when it is not the lent one."""

    id: int
    usuario_id: int
    usuario: Optional[str]
    cust_id: Optional[int]
    cliente: Optional[str]
    phone_id: int
    linea: str
    vendedor: Optional[str]
    responde: bool
    responder_phone_id: Optional[int]
    responde_linea: Optional[str]
    responde_numero: Optional[str]
    motivo: Optional[str]
    otorgado_por: Optional[str]
    desde: datetime
    hasta: Optional[datetime]
    estado: str  # activo | por_empezar


def may_lend(db: Session, usuario: Usuario, phone: WhatsappPhone) -> bool:
    """Whether the user lends (and takes away) the chats of this line: its own seller, `whatsapp.prestar` or
    `whatsapp.config`. The shared line is never lent: everyone reads it already."""
    if phone.sm_id is None:
        return False
    return phone.sm_id == usuario.sm_id or _lends_any_line(db, usuario)


def _lends_any_line(db: Session, usuario: Usuario) -> bool:
    return verificar_permiso(db, usuario, PRESTAR) or verificar_permiso(db, usuario, CONFIG)


def usable(phone: WhatsappPhone) -> bool:
    """An active line, never the WAHA test session: the inbox's `_linea_util` for a line already read. Change both."""
    return bool(phone.active) and phone.session.lower() != SESION_PRUEBA


def writes_on(phone: WhatsappPhone, sm_id: Optional[int]) -> bool:
    """Whether a seller writes on this line without any loan: a shared one or his own."""
    return phone.sm_id is None or phone.sm_id == sm_id


def listar(
    db: Session,
    usuario: Usuario,
    *,
    cust_id: Optional[int] = None,
    acceso_id: Optional[int] = None,
    ahora: Optional[datetime] = None,
) -> List[Acceso]:
    """The loans this user may see, live and not started yet: all for who lends any line; else those on his own line
    and the ones he covers. `cust_id`: the ones that open that customer's chats, whole lines included."""
    ahora = ahora or datetime.now(timezone.utc)
    Otorgado, Salida = Usuario.__table__.alias("otorgado"), P.__table__.alias("salida")
    consulta = (
        select(A, P.label, P.sm_id, Usuario.nombre, Otorgado.c.nombre, Salida.c.label, Salida.c.numero)
        .join(P, P.id == A.phone_id)
        .join(Usuario, Usuario.id == A.usuario_id)
        .outerjoin(Otorgado, Otorgado.c.id == A.otorgado_por)
        .outerjoin(Salida, Salida.c.id == A.responder_phone_id)
        .where(A.revocado_at.is_(None), or_(A.hasta.is_(None), A.hasta > ahora))
        .order_by(A.desde.desc(), A.id.desc())
    )
    if not _lends_any_line(db, usuario):
        propia = P.sm_id == usuario.sm_id if usuario.sm_id else false()
        consulta = consulta.where(or_(propia, A.usuario_id == usuario.id))
    if cust_id is not None:
        suyo = exists().where(C.phone_id == A.phone_id, C.cust_id == cust_id, not_(oculto_familiar(None)))
        consulta = consulta.where(or_(A.cust_id == cust_id, and_(A.cust_id.is_(None), suyo)))
    if acceso_id is not None:
        consulta = consulta.where(A.id == acceso_id)
    filas = db.execute(consulta).all()
    clientes = _customer_names(db, [f[0].cust_id for f in filas])
    vendedores = nombres_vendedores(db, [f[2] for f in filas])
    return [
        Acceso(
            id=a.id,
            usuario_id=a.usuario_id,
            usuario=nombre,
            cust_id=a.cust_id,
            cliente=clientes.get(a.cust_id),
            phone_id=a.phone_id,
            linea=linea,
            vendedor=vendedores.get(sm_id),
            responde=bool(a.puede_responder),
            responder_phone_id=a.responder_phone_id,
            responde_linea=salida,
            responde_numero=numero,
            motivo=a.motivo,
            otorgado_por=otorgante,
            desde=a.desde,
            hasta=a.hasta,
            estado="activo" if _aware(a.desde) <= ahora else "por_empezar",
        )
        for a, linea, sm_id, nombre, otorgante, salida, numero in filas
    ]


def _aware(cuando: datetime) -> datetime:
    return cuando if cuando.tzinfo else cuando.replace(tzinfo=timezone.utc)


def _customer_names(db: Session, cust_ids: Sequence[Optional[int]]) -> Dict[int, Optional[str]]:
    ids = {c for c in cust_ids if c is not None}
    if not ids:
        return {}
    filas = db.execute(
        select(TBCustomer.cust_id, TBCustomer.cust_name).where(
            TBCustomer.comp_id == COMP_ID, TBCustomer.cust_id.in_(ids)
        )
    )
    return {cust_id: texto(nombre) for cust_id, nombre in filas}


@dataclass
class LineaPrestable:
    phone_id: int
    linea: str
    vendedor: Optional[str] = None
    numero: Optional[str] = None


@dataclass
class PersonaPrestamo:
    """Someone to lend to. `responder_con`: the active lines he writes on without any loan."""

    usuario_id: int
    nombre: str
    puede_responder: bool
    responder_con: List[LineaPrestable]


def lending_options(db: Session, usuario: Usuario) -> tuple[List[LineaPrestable], List[PersonaPrestamo]]:
    """The lines this user may lend and, when there is any, who to: the other active users who read WhatsApp."""
    activas = [p for p in db.scalars(select(P).order_by(P.id)) if usable(p)]
    todas = _lends_any_line(db, usuario)
    prestables = [p for p in activas if p.sm_id is not None and (todas or p.sm_id == usuario.sm_id)]
    if not prestables:
        return [], []
    vendedores = nombres_vendedores(db, [p.sm_id for p in prestables])
    con_permiso = users_with_permissions(db, [VER, RESPONDER])
    personas = db.scalars(
        select(Usuario).where(Usuario.id.in_(con_permiso[VER]), Usuario.id != usuario.id).order_by(Usuario.nombre)
    ).all()
    return (
        [LineaPrestable(p.id, p.label, vendedores.get(p.sm_id), p.numero) for p in prestables],
        [
            PersonaPrestamo(
                usuario_id=u.id,
                nombre=u.nombre or u.username or f"Usuario {u.id}",
                puede_responder=u.id in con_permiso[RESPONDER],
                responder_con=[LineaPrestable(p.id, p.label, None, p.numero) for p in activas if writes_on(p, u.sm_id)],
            )
            for u in personas
        ],
    )


def _start_of(dia: date) -> datetime:
    return datetime.combine(dia, time.min, tzinfo=_ZONA).astimezone(timezone.utc)


def _period(desde: Optional[date], hasta: Optional[date], ahora: datetime) -> tuple[datetime, Optional[datetime]]:
    """The instants of a loan given in whole Buenos Aires days: from now when it starts today, up to the end of
    `hasta`."""
    hoy = ahora.astimezone(_ZONA).date()
    desde = desde or hoy
    if desde < hoy:
        raise ContactoError("La fecha de inicio no puede ser anterior a hoy")
    if hasta is not None and hasta < hoy:
        raise ContactoError("La fecha de fin ya pasó")
    if hasta is not None and hasta < desde:
        raise ContactoError("La fecha de fin no puede ser anterior a la de inicio")
    fin = _start_of(hasta + timedelta(days=1)) - timedelta(seconds=1) if hasta is not None else None
    return ahora if desde == hoy else _start_of(desde), fin


def _entity(tipo: TipoAccion, acceso: A) -> dict:
    """The audit entity of a loan: its customer, or the line when it is lent whole."""
    if acceso.cust_id is not None:
        return de_entidad(tipo, acceso.cust_id)
    return {"item_id": None, "entidad_tipo": ENTIDAD_WHATSAPP_LINEA, "entidad_id": acceso.phone_id}


def otorgar(
    db: Session,
    usuario: Usuario,
    *,
    usuario_id: int,
    cust_id: Optional[int],
    phone_id: int,
    motivo: Optional[str],
    desde: Optional[date] = None,
    hasta: Optional[date] = None,
    responder_phone_id: Optional[int] = None,
    reemplazar: bool = False,
    ahora: Optional[datetime] = None,
) -> WhatsappAccesoCliente:
    """Lend `usuario_id` the chats of customer `cust_id` on line `phone_id`, or the whole line (None), to read and
    answer, from day `desde` (today) to the end of day `hasta` (None = until taken away). They answer from the lent
    line, or by `responder_phone_id`, a line they may already write on. Only who `may_lend`. Audited; commits.
    `reemplazar`: an old read-only loan of the same thing ends now and this one takes its place, in one go."""
    ahora = ahora or datetime.now(timezone.utc)
    phone = db.get(WhatsappPhone, phone_id)
    if phone is None:
        raise ContactoError("Línea no encontrada", status=404)
    if phone.sm_id is None:
        raise ContactoError("La línea compartida ya la leen todos: no hace falta dar acceso")
    if not may_lend(db, usuario, phone):
        raise ContactoError("Solo puede prestar esta línea su vendedor o quien tiene permiso para prestar", status=403)
    if not usable(phone):
        raise ContactoError("Esa línea no está activa")
    destino = db.get(Usuario, usuario_id)
    if destino is None or not destino.activo:
        raise ContactoError("Usuario no encontrado", status=404)
    if destino.sm_id is not None and destino.sm_id == phone.sm_id:
        raise ContactoError("Es la línea de esa persona: no hace falta prestársela")
    if destino.id == usuario.id and not verificar_permiso(db, usuario, CONFIG):
        # Lending gives nobody a way to write on someone else's line by himself.
        raise ContactoError("No te podés prestar chats a vos mismo", status=403)
    if not verificar_permiso(db, destino, VER):
        raise ContactoError("Ese usuario no tiene permiso para ver WhatsApp: el acceso no le serviría")
    if not verificar_permiso(db, destino, RESPONDER):
        raise ContactoError("Ese usuario no tiene permiso para responder por WhatsApp: no podría cubrir los chats")
    if cust_id is not None:
        cliente_existente(db, cust_id)
    otra = db.get(WhatsappPhone, responder_phone_id) if responder_phone_id is not None else None
    if responder_phone_id is not None and (otra is None or not usable(otra) or not writes_on(otra, destino.sm_id)):
        raise ContactoError("Esa persona no puede responder con la línea elegida: elegí otra")
    inicio, fin = _period(desde, hasta, ahora)
    # The open rows for the same thing: an expired one is closed now, so the new one is the only open row (unique
    # while not revoked); one that answers, live or still to start, is never replaced.
    mismo = A.cust_id.is_(None) if cust_id is None else A.cust_id == cust_id
    for previo in db.scalars(
        select(A).where(A.usuario_id == usuario_id, A.phone_id == phone_id, mismo, A.revocado_at.is_(None))
    ).all():
        if previo.hasta is None or _aware(previo.hasta) > ahora:
            if previo.puede_responder:
                raise ContactoError(_YA_PRESTADO, status=409)
            if not reemplazar:
                raise ContactoError(_YA_LEE, status=409)
            previo.revocado_por = usuario.id
            db.add(_revoked(usuario, previo))
        previo.revocado_at = ahora
    acceso = A(
        usuario_id=usuario_id,
        cust_id=cust_id,
        phone_id=phone_id,
        puede_responder=True,
        responder_phone_id=responder_phone_id,
        motivo=(motivo or "").strip()[:200] or None,
        otorgado_por=usuario.id,
        desde=inicio,
        hasta=fin,
    )
    try:
        # A savepoint: a race (the same loan twice at once) undoes only this insert.
        with db.begin_nested():
            db.add(acceso)
    except IntegrityError as error:
        raise ContactoError(_YA_PRESTADO, status=409) from error
    db.add(
        Auditoria(
            **_entity(TipoAccion.WHATSAPP_ACCESO_OTORGADO, acceso),
            usuario_id=usuario.id,
            tipo_accion=TipoAccion.WHATSAPP_ACCESO_OTORGADO,
            valores_anteriores=None,
            valores_nuevos={
                "acceso_id": acceso.id,
                "usuario_id": usuario_id,
                "phone_id": phone_id,
                "linea_entera": cust_id is None,
                "responder_phone_id": responder_phone_id,
                "desde": inicio.isoformat(),
                "hasta": fin.isoformat() if fin else None,
                "motivo": acceso.motivo,
            },
        )
    )
    db.commit()
    return acceso


_YA_LEE = "Esa persona ya tiene esos chats prestados, solo para leer: reemplazá ese préstamo por el nuevo"
_YA_PRESTADO = "Esa persona ya tiene ese préstamo, activo o por empezar: quitalo primero para cambiarlo"


def _revoked(usuario: Usuario, acceso: A) -> Auditoria:
    """The audit row of a loan taken away."""
    return Auditoria(
        **_entity(TipoAccion.WHATSAPP_ACCESO_REVOCADO, acceso),
        usuario_id=usuario.id,
        tipo_accion=TipoAccion.WHATSAPP_ACCESO_REVOCADO,
        valores_anteriores={"acceso_id": acceso.id, "usuario_id": acceso.usuario_id, "phone_id": acceso.phone_id},
        valores_nuevos=None,
    )


def revocar(db: Session, usuario: Usuario, acceso_id: int, *, ahora: Optional[datetime] = None) -> tuple[int, int]:
    """End a loan now. Only who `may_lend` its line. Audited; commits. Answers whose loan it was and of which line."""
    ahora = ahora or datetime.now(timezone.utc)
    acceso = db.get(A, acceso_id)
    if acceso is None:
        raise ContactoError("Acceso no encontrado", status=404)
    if not may_lend(db, usuario, db.get(WhatsappPhone, acceso.phone_id)):
        raise ContactoError(
            "Solo puede quitar este préstamo el vendedor de la línea o quien tiene permiso para prestar", status=403
        )
    if acceso.revocado_at is not None:
        raise ContactoError("El acceso ya estaba quitado", status=409)
    acceso.revocado_at = ahora
    acceso.revocado_por = usuario.id
    db.add(_revoked(usuario, acceso))
    usuario_id, phone_id = acceso.usuario_id, acceso.phone_id
    db.commit()
    return usuario_id, phone_id
