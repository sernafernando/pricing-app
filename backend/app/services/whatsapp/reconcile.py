"""Reconcile one phone: GET its messages since the newest one seen and store each once (idempotent on `waha_id`).

The safety net under the live webhook (PR2), and the first backfill. The cursor (`reconciled_until`) only moves
after a complete pass, and the next pass re-asks `OVERLAP` before it, so a message WAHA stored late is not lost.
An interrupted pass resumes at its saved offset; a page read twice is harmless (the upsert).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Callable, ContextManager, Optional, Protocol

from sqlalchemy import func, literal_column
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.whatsapp import WhatsappChat, WhatsappEnvio, WhatsappMessage, WhatsappPhone
from app.services.whatsapp.messages import MappedMessage, map_message, unresolved_lids

OVERLAP = timedelta(minutes=10)
PAGE_SIZE = 1000
# A Pricing send WAHA never answered (`whatsapp_envios`, `incierto`) is its chat's own message with the same text sent
# up to this long after it. A `pendiente` younger than `ENVIO_EN_CURSO` is a send still running: never touched here.
VENTANA_ENVIO = timedelta(minutes=10)
ENVIO_EN_CURSO = timedelta(minutes=2)

SessionFactory = Callable[[], ContextManager[Session]]


class WahaReader(Protocol):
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


def store_messages(db: Session, phone_id: int, mapped: list[MappedMessage]) -> int:
    """Upsert the chats and messages; returns how many messages are new. A repeated message only raises `ack`."""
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
            "ack": m.ack,
            "has_media": m.has_media,
            "media_mimetype": m.media_mimetype,
            "media_size": m.media_size,
        }
        for m in unique.values()
    ]
    stmt = insert(WhatsappMessage).values(rows)
    stored, new = WhatsappMessage.ack, stmt.excluded.ack
    stmt = stmt.on_conflict_do_update(
        index_elements=["waha_id"],
        set_={"ack": func.greatest(stored, new)},
        # only when the ack rose: a re-read (overlap, resumed page) rewrites nothing, so it leaves no dead tuple
        where=new.is_not(None) & (stored.is_(None) | (new > stored)),
    ).returning(literal_column("xmax = 0"))
    nuevos = sum(1 for (inserted,) in db.execute(stmt) if inserted)
    _vincular_envios(db, chat_ids, [m for m in unique.values() if m.from_me])
    return nuevos


def _vincular_envios(db: Session, chat_ids: dict[str, int], propios: list[MappedMessage]) -> None:
    """Link each of our own messages to the Pricing send it came from (`whatsapp_envios.mensaje_id`): by its id when
    the send knows it, else, for a send WAHA never answered, by chat and exact text within `VENTANA_ENVIO`; that send
    is then `enviado`. A message already linked, or one typed on the phone, links nothing.

    A fixed number of queries per page, whatever its size (a backfill page holds up to `PAGE_SIZE` messages): the
    candidate sends are few (unlinked ones), so they are read once and matched here."""
    if not propios:
        return
    e = WhatsappEnvio
    ids = dict(
        db.query(WhatsappMessage.waha_id, WhatsappMessage.id).filter(
            WhatsappMessage.waha_id.in_([m.waha_id for m in propios])
        )
    )
    ligados = {i for (i,) in db.query(e.mensaje_id).filter(e.mensaje_id.in_(list(ids.values())))}
    sueltos = [m for m in propios if m.waha_id in ids and ids[m.waha_id] not in ligados]
    if not sueltos:
        return
    # a send another process holds (`skip_locked`) is left to it: that process links it, or the next poll does
    por_id = {
        envio.waha_id: envio
        for envio in db.query(e)
        .filter(e.waha_id.in_([m.waha_id for m in sueltos]), e.mensaje_id.is_(None))
        .with_for_update(skip_locked=True)
    }
    por_texto = [m for m in sueltos if m.waha_id not in por_id and m.body]
    candidatos: list[WhatsappEnvio] = []
    if por_texto:
        # measured from now, so the next poll links a `pendiente` the webhook had to leave
        en_curso = (e.estado == "pendiente") & (e.created_at > func.now() - ENVIO_EN_CURSO)
        candidatos = (
            db.query(e)
            .filter(
                e.chat_id.in_({chat_ids[m.chat_key] for m in por_texto}),
                e.waha_id.is_(None),
                e.mensaje_id.is_(None),
                e.estado.in_(("pendiente", "incierto")),
                ~en_curso,
            )
            .order_by(e.created_at, e.id)
            .with_for_update(skip_locked=True)
            .all()
        )

    def del_texto(m: MappedMessage) -> Optional[WhatsappEnvio]:
        for envio in candidatos:  # oldest first: two equal texts go to the sends in their order
            if (
                envio.mensaje_id is None
                and envio.chat_id == chat_ids[m.chat_key]
                and envio.texto == m.body
                and m.ts - VENTANA_ENVIO <= envio.created_at <= m.ts + timedelta(minutes=1)
            ):
                return envio
        return None

    for m in sorted(sueltos, key=lambda m: m.ts):
        envio = por_id.get(m.waha_id) or (del_texto(m) if m.body else None)
        if envio is None:
            continue
        envio.waha_id = envio.waha_id or m.waha_id
        envio.mensaje_id = ids[m.waha_id]
        if envio.estado in ("pendiente", "incierto"):
            envio.estado = "enviado"
        envio.updated_at = func.now()
    db.flush()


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
    pass then refreshes the chats' contact names (`named`: how many changed)."""
    with session_factory() as db:
        phone = db.get(WhatsappPhone, phone_id)
        session, cursor = phone.session, phone.reconciled_until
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
        pages += 1
        if lids is None and unresolved_lids(page, {}):  # any `@lid` chat: read the map once per pass
            lids = client.lids(session)
        mapped = [m for m in (map_message(raw, lids or {}) for raw in page) if m is not None]
        newest = _latest(newest, max((m.ts for m in mapped), default=None))
        offset += len(page)
        with session_factory() as db:
            inserted += store_messages(db, phone_id, mapped)
            phone = db.get(WhatsappPhone, phone_id)
            phone.pass_offset, phone.pass_newest = offset, newest
            db.commit()
        if len(page) < page_size:
            break
    # after the pass, so the chats it just created get their name too; a run already out of time leaves it to the next
    names = None if should_stop() else client.contacts(session)
    with session_factory() as db:
        named = 0 if names is None else refresh_contact_names(db, phone_id, names)
        phone = db.get(WhatsappPhone, phone_id)
        phone.reconciled_until = _latest(phone.reconciled_until, newest)
        phone.pass_offset = phone.pass_newest = None
        phone.last_reconciled_at = now
        db.commit()
    return {"inserted": inserted, "pages": pages, "complete": True, "named": named}
