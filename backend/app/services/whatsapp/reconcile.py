"""Reconcile one phone: GET its messages since the newest one seen and store each once (idempotent on `waha_id`).

The safety net under the live webhook (PR2), and the first backfill. The cursor (`reconciled_until`) only moves
after a complete pass, and the next pass re-asks `OVERLAP` before it, so a message WAHA stored late is not lost.
An interrupted pass resumes at its saved offset; a page read twice is harmless (the upsert).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Callable, ContextManager, Optional, Protocol

from sqlalchemy import and_, case, func, literal_column, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, aliased

from app.models.whatsapp import WhatsappChat, WhatsappEnvio, WhatsappMessage, WhatsappPhone
from app.services.whatsapp import auto_done
from app.services.whatsapp.live import Changes, publish_changes
from app.services.whatsapp.messages import MappedMessage, map_message, unresolved_lids
from app.services.whatsapp.numero import rechazo
from app.services.whatsapp.waha_client import SesionWaha, WahaError

OVERLAP = timedelta(minutes=10)
PAGE_SIZE = 1000
# A Pricing send WAHA never answered (`whatsapp_envios`, `incierto`) is its chat's own message with the same text sent
# up to this long after it, when that match is unique. A `pendiente` younger than `ENVIO_EN_CURSO` is a send still
# running: never touched here.
VENTANA_ENVIO = timedelta(minutes=2)
ENVIO_EN_CURSO = timedelta(minutes=2)

SessionFactory = Callable[[], ContextManager[Session]]


class WahaReader(Protocol):
    def session_info(self, session: str) -> SesionWaha: ...

    def messages_page(self, session: str, *, since: Optional[int], limit: int, offset: int) -> list[dict]: ...

    def lids(self, session: str) -> dict[str, str]: ...

    def contacts(self, session: str) -> dict[str, str]: ...


def _latest(a: Optional[datetime], b: Optional[datetime]) -> Optional[datetime]:
    return max((x for x in (a, b) if x is not None), default=None)


def _upsert_chats(db: Session, phone_id: int, mapped: list[MappedMessage]) -> dict[str, int]:
    chats: dict[str, dict[str, Any]] = {}
    for m in mapped:
        row = chats.setdefault(
            m.chat_key,
            {
                "phone_id": phone_id,
                "chat_key": m.chat_key,
                "jid": m.chat_jid,
                "peer_phone": m.peer_phone,
                "is_group": m.is_group,
                "last_message_at": None,
                "last_inbound_at": None,
                "last_outbound_at": None,
            },
        )
        row["last_message_at"] = _latest(row["last_message_at"], m.ts)
        side = "last_outbound_at" if m.from_me else "last_inbound_at"
        row[side] = _latest(row[side], m.ts)
    stmt = insert(WhatsappChat).values(list(chats.values()))
    t, new = WhatsappChat, stmt.excluded
    stmt = stmt.on_conflict_do_update(
        constraint="uq_whatsapp_chats_phone_key",
        set_={
            "peer_phone": func.coalesce(t.peer_phone, new.peer_phone),
            "last_message_at": func.greatest(t.last_message_at, new.last_message_at),
            "last_inbound_at": func.greatest(t.last_inbound_at, new.last_inbound_at),
            "last_outbound_at": func.greatest(t.last_outbound_at, new.last_outbound_at),
        },
    ).returning(t.chat_key, t.id)
    return dict(db.execute(stmt).all())


def store_messages(db: Session, phone_id: int, mapped: list[MappedMessage], changes: Optional[Changes] = None) -> int:
    """Upsert the chats and messages; returns how many messages are new. A repeated message only raises `ack` (and
    completes a contact card stored without its contact).
    `changes` collects the messages stored or raised here, for the caller to publish after its commit."""
    unique = {}
    for m in mapped:
        seen = unique.get(m.waha_id)
        if seen is None or (m.ack or 0) > (seen.ack or 0):
            unique[m.waha_id] = m
    if not unique:
        return 0
    chat_ids = _upsert_chats(db, phone_id, list(unique.values()))
    rows = [
        {
            "waha_id": m.waha_id,
            "phone_id": phone_id,
            "chat_id": chat_ids[m.chat_key],
            "from_me": m.from_me,
            "sender_jid": m.sender_jid,
            "ts": m.ts,
            "kind": m.kind,
            "body": m.body,
            "reply_to_waha_id": m.reply_to_waha_id,
            "reply_to_body": m.reply_to_body,
            "ack": m.ack,
            "has_media": m.has_media,
            "media_mimetype": m.media_mimetype,
            "media_size": m.media_size,
            "contactos": m.contactos,
            # When it is stored, not when this transaction began: the chat's row is already locked by the upsert above,
            # so a closing mark (`marcar_cierre` and `auto_done` take the same lock) is either before this or sees the
            # message.
            "created_at": func.clock_timestamp(),
        }
        for m in unique.values()
    ]
    stmt = insert(WhatsappMessage).values(rows)
    stored, new = WhatsappMessage.ack, stmt.excluded.ack
    tarjeta, leida = WhatsappMessage.contactos, stmt.excluded.contactos
    stmt = stmt.on_conflict_do_update(
        index_elements=["waha_id"],
        set_={"ack": func.greatest(stored, new), "contactos": func.coalesce(tarjeta, leida)},
        # only when the ack rose or a card stored without its contact brings it: a re-read (overlap, resumed page)
        # rewrites nothing, so it leaves no dead tuple
        where=(new.is_not(None) & (stored.is_(None) | (new > stored))) | (tarjeta.is_(None) & leida.is_not(None)),
    ).returning(literal_column("xmax = 0"), WhatsappMessage.id, WhatsappMessage.chat_id)
    changes = changes if changes is not None else Changes()
    nuevos = 0
    for inserted, message_id, chat_id in db.execute(stmt).all():
        nuevos += bool(inserted)
        changes.add(chat_id, message_id, new=bool(inserted))
    _vincular_envios(db, chat_ids, [m for m in unique.values() if m.from_me], changes)
    return nuevos


def _vincular_envios(db: Session, chat_ids: dict[str, int], propios: list[MappedMessage], changes: Changes) -> None:
    """Link each of our own messages to the Pricing send it came from (`whatsapp_envios.mensaje_id`), then `enviado`.

    By its id when the send knows it. A send WAHA never answered (no id) is linked by text only when the match is
    unique both ways: exactly one unlinked send of that chat with that exact text within `VENTANA_ENVIO` of the
    message (a send still running counts, and is never the one linked), and exactly one unlinked own message of that chat with that text within the same window of the send.
    Two equal texts close together link nothing (the send stays as it was): a wrong link is worse than none.

    A fixed number of queries per page, whatever its size (a backfill page holds up to `PAGE_SIZE` messages)."""
    if not propios:
        return
    e, w = WhatsappEnvio, WhatsappMessage
    ids = dict(db.query(w.waha_id, w.id).filter(w.waha_id.in_([m.waha_id for m in propios])))
    ligados = {i for (i,) in db.query(e.mensaje_id).filter(e.mensaje_id.in_(list(ids.values())))}
    sueltos = [m for m in propios if m.waha_id in ids and ids[m.waha_id] not in ligados]
    if not sueltos:
        return
    # a send another process holds (`skip_locked`) is left to it: that process links it, or the next poll does
    elegidos: dict[str, WhatsappEnvio] = {
        envio.waha_id: envio
        for envio in db.query(e)
        .filter(e.waha_id.in_([m.waha_id for m in sueltos]), e.mensaje_id.is_(None))
        .with_for_update(skip_locked=True)
    }
    por_texto = [m for m in sueltos if m.waha_id not in elegidos and m.body]
    if por_texto:
        por_envio = _unicos_por_texto(db, chat_ids, por_texto)
        if por_envio:
            for envio in (
                db.query(e)
                .filter(e.id.in_(list(por_envio)), e.waha_id.is_(None), e.mensaje_id.is_(None))
                .with_for_update(skip_locked=True)
            ):
                elegidos[por_envio[envio.id]] = envio
    for m in sueltos:
        envio = elegidos.get(m.waha_id)
        if envio is None:
            continue
        envio.waha_id = envio.waha_id or m.waha_id
        envio.mensaje_id = ids[m.waha_id]
        changes.add(chat_ids[m.chat_key], ids[m.waha_id], new=False)  # it now says who sent it
        if envio.estado in ("pendiente", "incierto"):
            envio.estado = "enviado"
        if envio.via_phone_id is not None:  # the lent chat it was written from is answered too
            db.execute(
                update(WhatsappChat)
                .where(WhatsappChat.id == envio.chat_id)
                .values(last_outbound_at=func.greatest(WhatsappChat.last_outbound_at, m.ts))
                .execution_options(synchronize_session=False)
            )
        envio.updated_at = func.now()
    db.flush()


def _en_ventana(enviado_at: datetime, mensaje_ts: datetime) -> bool:
    # the message follows its send within `VENTANA_ENVIO`; a minute of slack for clocks
    return mensaje_ts - VENTANA_ENVIO <= enviado_at <= mensaje_ts + timedelta(minutes=1)


def _unicos_por_texto(db: Session, chat_ids: dict[str, int], mensajes: list[MappedMessage]) -> dict[int, str]:
    """send id -> message waha_id, for the text matches that are unique both ways (see `_vincular_envios`). Read
    without locks, so a send another process holds still counts as a rival."""
    e, w = WhatsappEnvio, WhatsappMessage
    chats = {chat_ids[m.chat_key] for m in mensajes}
    textos = {m.body for m in mensajes}
    desde = min(m.ts for m in mensajes) - VENTANA_ENVIO - VENTANA_ENVIO
    hasta = max(m.ts for m in mensajes) + VENTANA_ENVIO + VENTANA_ENVIO
    # A `pendiente` touched in the last `ENVIO_EN_CURSO` is a send still running (a resend after an `incierto` one,
    # usually): never linked here, its own answer links it, but it is a rival, so the older equal send is not linked
    # to its message. Measured from now, so the next poll links a `pendiente` the webhook had to leave.
    tocado = func.coalesce(e.updated_at, e.created_at)
    en_curso = (e.estado == "pendiente") & (tocado > func.now() - ENVIO_EN_CURSO)
    # The chat a send was written to: its own, or the same number's on the line it left by (a lent chat answered by
    # another line), where its message comes in.
    lent, written = aliased(WhatsappChat), aliased(WhatsappChat)
    en_chat = case((e.via_phone_id.is_(None), e.chat_id), else_=written.id)
    envios = (
        db.query(e.id, en_chat.label("chat_id"), e.texto, e.created_at, en_curso.label("en_curso"))
        .join(lent, lent.id == e.chat_id)
        .outerjoin(written, and_(written.phone_id == e.via_phone_id, written.peer_phone == lent.peer_phone))
        .filter(
            or_(and_(e.via_phone_id.is_(None), e.chat_id.in_(chats)), written.id.in_(chats)),
            e.texto.in_(textos),
            e.waha_id.is_(None),
            e.mensaje_id.is_(None),
            e.estado.in_(("pendiente", "incierto")),
            e.created_at.between(desde, hasta),
        )
        .all()
    )
    if not envios:
        return {}
    ligados = select(e.mensaje_id).where(e.mensaje_id.is_not(None))
    rivales = (
        db.query(w.waha_id, w.chat_id, w.body, w.ts)
        .filter(
            w.chat_id.in_(chats),
            w.from_me.is_(True),
            w.body.in_(textos),
            w.ts.between(desde, hasta),
            w.id.not_in(ligados),
        )
        .all()
    )
    resultado: dict[int, str] = {}
    for m in mensajes:
        chat = chat_ids[m.chat_key]
        suyos = [x for x in envios if x.chat_id == chat and x.texto == m.body and _en_ventana(x.created_at, m.ts)]
        if len(suyos) != 1 or suyos[0].en_curso:
            continue
        envio = suyos[0]
        otros = [
            r.waha_id for r in rivales if r.chat_id == chat and r.body == m.body and _en_ventana(envio.created_at, r.ts)
        ]
        if otros == [m.waha_id]:
            resultado[envio.id] = m.waha_id
    return resultado


def refresh_contact_names(db: Session, phone_id: int, names: dict[str, str]) -> int:
    """Store each 1:1 chat's WhatsApp contact name (`names`: contact id -> name), found by the chat's own id, else by its
    phone. A chat whose contact has no name keeps the one it has. Returns how many chats changed."""
    changed = 0
    chats = db.query(WhatsappChat).filter(WhatsappChat.phone_id == phone_id, WhatsappChat.is_group.is_(False))
    for chat in chats:
        name = names.get(chat.jid) or (names.get(f"{chat.peer_phone}@c.us") if chat.peer_phone else None)
        if name and name != chat.contact_name:
            chat.contact_name = name
            changed += 1
    return changed


def _exigir_su_celular(session_factory: SessionFactory, client: WahaReader, phone_id: int, session: str) -> None:
    """WahaError when the line's own phone is not the one connected now: nothing read from it is stored."""
    sesion = client.session_info(session)
    if sesion.estado != "WORKING":
        raise WahaError("session", kind=sesion.estado or "NoStatus")
    with session_factory() as db:
        motivo = rechazo(db.get(WhatsappPhone, phone_id), sesion.numero)
    if motivo is not None:
        raise WahaError("session", kind=motivo)


def reconcile_phone(
    session_factory: SessionFactory,
    client: WahaReader,
    phone_id: int,
    *,
    now: datetime,
    should_stop: Callable[[], bool] = lambda: False,
    page_size: int = PAGE_SIZE,
) -> dict[str, Any]:
    """One pass over the messages since the cursor. A pass cut by `should_stop` saves its offset and newest message
    with each page, and the next run resumes it (same `since`, since the cursor only moves at the end). A complete
    pass then refreshes the chats' contact names (`named`: how many changed). Raises `WahaError` without reading any
    message when the phone connected to the session is not the line's (`whatsapp.numero`)."""
    with session_factory() as db:
        session = db.get(WhatsappPhone, phone_id).session
    _exigir_su_celular(session_factory, client, phone_id, session)
    with session_factory() as db:
        phone = db.get(WhatsappPhone, phone_id)
        cursor = phone.reconciled_until
        offset, newest = phone.pass_offset or 0, phone.pass_newest
    since = int((cursor - OVERLAP).timestamp()) if cursor else None
    lids: Optional[dict[str, str]] = None
    inserted = pages = 0
    while True:
        if should_stop():
            return {"inserted": inserted, "pages": pages, "complete": False}
        page = client.messages_page(session, since=since, limit=page_size, offset=offset)
        if not page:
            break
        # Again, now that the page was read: a phone linked meanwhile may be the one it came from.
        _exigir_su_celular(session_factory, client, phone_id, session)
        pages += 1
        if lids is None and unresolved_lids(page, {}):  # any `@lid` chat: read the map once per pass
            lids = client.lids(session)
        mapped = [m for m in (map_message(raw, lids or {}) for raw in page) if m is not None]
        newest = _latest(newest, max((m.ts for m in mapped), default=None))
        offset += len(page)
        with session_factory() as db:
            changes = Changes()
            inserted += store_messages(db, phone_id, mapped, changes)
            phone = db.get(WhatsappPhone, phone_id)
            phone.pass_offset, phone.pass_newest = offset, newest
            db.commit()
            auto_done.review(db, changes, now=now)
            publish_changes(db, changes)  # what the webhook missed (every deploy drops some of its events)
        if len(page) < page_size:
            break
    # after the pass, so the chats it just created get their name too; a run already out of time leaves it to the next
    names = None if should_stop() else client.contacts(session)
    if names is not None:
        _exigir_su_celular(session_factory, client, phone_id, session)
    with session_factory() as db:
        named = 0 if names is None else refresh_contact_names(db, phone_id, names)
        phone = db.get(WhatsappPhone, phone_id)
        phone.reconciled_until = _latest(phone.reconciled_until, newest)
        phone.pass_offset = phone.pass_newest = None
        phone.last_reconciled_at = now
        db.commit()
    return {"inserted": inserted, "pages": pages, "complete": True, "named": named}
