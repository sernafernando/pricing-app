"""`odoo.messages`: copies to Odoo what people write in a sale's chat, as internal notes of its invoice
(`services/odoo/messages`). The history that Pricing writes by itself is not copied.

- A message waits, spending no attempts, until its sale has an invoice issued in the ARCA environment Pricing uses. Then
  it gets its row of `document_message_copies`, on the newest one, and stays there. One deleted before that is never sent.
- It is copied again when it is edited or deleted: the row keeps which version Odoo has.
- Each message is taken for `CLAIM` by moving its next attempt forward, and committed before Odoo is called: no
  transaction is open meanwhile, two runs never take the same one, and a run that dies leaves it to a later one.
- A failure backs off as the other Odoo jobs, keeping only its type. The `MAX_INTENTOS`-th rings the bell, once
  for all the ones failing for the same reason, and it goes on. One message that fails does not stop the others, and one
  that was edited or deleted since waits `SETTLE` at most.
- With Odoo or the system operator not configured nothing is attempted.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, time, timedelta
from typing import Any, Optional

from sqlalchemy import and_, func, literal, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_background_db
from app.models.document_message import MESSAGE, DocumentMessage
from app.models.document_message_copy import DocumentMessageCopy
from app.models.notificacion import SeveridadNotificacion
from app.models.venta_pedido import EMITIDO, FACTURA, VentaDocumento
from app.services.document_files import path_of
from app.services.document_history import SALES_ORDER
from app.services.notificacion_service import crear_notificaciones_para_permisos
from app.services.odoo import messages
from app.services.odoo.credenciales import PERMISO_GESTIONAR
from app.workers.context import JobResult, WorkerContext
from app.workers.handlers.odoo_sync import LOTE, MAX_INTENTOS, _descripcion_error, backoff

logger = logging.getLogger(__name__)

HANDLER_NAME = "odoo.messages"
NOTICE = "odoo.message_error"
# Longer than a message can take: ten files of `messages.FILE_TIMEOUT`, and the calls around them.
CLAIM = timedelta(minutes=15)
# After a try that may have made the note, Odoo may still be saving it: looking for it sooner would make another one.
SETTLE = timedelta(minutes=2)

_VERSION = func.coalesce(DocumentMessage.deleted_at, DocumentMessage.edited_at, DocumentMessage.created_at)


def _enqueue() -> None:
    """Give their row to the messages whose sale has an invoice by now."""
    newest = (
        select(VentaDocumento.pedido_id, VentaDocumento.odoo_move_id)
        .where(
            VentaDocumento.clase == FACTURA,
            VentaDocumento.estado == EMITIDO,
            VentaDocumento.ambiente == settings.ODOO_ARCA_AMBIENTE,
            VentaDocumento.odoo_move_id.is_not(None),
        )
        .distinct(VentaDocumento.pedido_id)
        .order_by(VentaDocumento.pedido_id, VentaDocumento.id.desc())
        .subquery()
    )
    waiting = (
        select(DocumentMessage.id, newest.c.odoo_move_id, literal(datetime.now(UTC)))
        .join(newest, newest.c.pedido_id == DocumentMessage.document_id)
        .where(
            DocumentMessage.document_kind == SALES_ORDER,
            DocumentMessage.kind == MESSAGE,
            DocumentMessage.deleted_at.is_(None),
            ~select(DocumentMessageCopy).where(DocumentMessageCopy.message_id == DocumentMessage.id).exists(),
        )
    )
    with get_background_db() as db:
        db.execute(
            insert(DocumentMessageCopy)
            .from_select(["message_id", "odoo_move_id", "next_attempt_at"], waiting)
            .on_conflict_do_nothing()
        )


def _due() -> list[tuple[int, datetime]]:
    """Oldest message first, with the attempt each one is waiting for."""
    with get_background_db() as db:
        rows = db.execute(
            select(DocumentMessageCopy.message_id, DocumentMessageCopy.next_attempt_at)
            .join(DocumentMessage, DocumentMessage.id == DocumentMessageCopy.message_id)
            .where(
                DocumentMessageCopy.stopped.is_(False),
                or_(
                    DocumentMessageCopy.next_attempt_at <= datetime.now(UTC),
                    and_(
                        DocumentMessageCopy.failed_version != _VERSION,
                        DocumentMessageCopy.changed_attempt_at <= datetime.now(UTC),
                    ),
                ),
                DocumentMessageCopy.copied_version.is_distinct_from(_VERSION),
            )
            .order_by(DocumentMessageCopy.message_id)
            .limit(LOTE)
        )
        return [(message_id, attempt) for message_id, attempt in rows]


def _move(db: Session, message_id: int, attempt: datetime, **values: Any) -> bool:
    """Change the row only if it still waits for that attempt."""
    changed = db.execute(
        update(DocumentMessageCopy)
        .where(DocumentMessageCopy.message_id == message_id, DocumentMessageCopy.next_attempt_at == attempt)
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    return changed.rowcount == 1


def _take(message_id: int, attempt: datetime) -> Optional[datetime]:
    """Hide the message from the other runs; None when one of them has it."""
    claim = datetime.now(UTC) + CLAIM
    with get_background_db() as db:
        return claim if _move(db, message_id, attempt, next_attempt_at=claim, failed_version=None) else None


def _read(message_id: int) -> tuple[messages.Note, datetime]:
    """The message as it is now, and which version that is."""
    with get_background_db() as db:
        row, copy, version = db.execute(
            select(DocumentMessage, DocumentMessageCopy, _VERSION)
            .join(DocumentMessageCopy, DocumentMessageCopy.message_id == DocumentMessage.id)
            .where(DocumentMessage.id == message_id)
            .execution_options(populate_existing=True)
        ).one()
        files = []
        for attached in row.attachments:
            path = path_of(attached)
            on_disk = path if path is not None and path.is_file() else None
            files.append(messages.NoteFile(attached.id, attached.filename, attached.mime_type, on_disk))
        note = messages.Note(
            message_id=row.id,
            move_id=copy.odoo_move_id,
            note_id=copy.odoo_note_id,
            author=row.author.nombre if row.author else "Usuario eliminado",
            written_at=row.created_at,
            body=row.body,
            edited=row.edited_at is not None,
            deleted=row.deleted_at is not None,
            files=files,
        )
        return note, version


def _copy(note: messages.Note, version: datetime, claim: datetime) -> None:
    message_id = note.message_id
    try:
        note_id = messages.copy(note)
    except messages.Gone as gone:
        logger.info("%s: message %s stops, deleted in Odoo: %s", HANDLER_NAME, message_id, gone)
        with get_background_db() as db:
            _move(db, message_id, claim, stopped=True)
        raise
    with get_background_db() as db:
        _move(
            db,
            message_id,
            claim,
            odoo_note_id=note_id,
            copied_version=version,
            attempts=0,
            last_error=None,
            next_attempt_at=datetime.now(UTC),
        )


def _charge(message_id: int, claim: datetime, version: Optional[datetime], error: Exception) -> None:
    """Record a failure, never its text: it could have what the person wrote."""
    with get_background_db() as db:
        found = db.execute(
            select(DocumentMessageCopy.attempts, DocumentMessageCopy.odoo_note_id, DocumentMessage.document_id)
            .join(DocumentMessage, DocumentMessage.id == DocumentMessageCopy.message_id)
            .where(DocumentMessageCopy.message_id == message_id)
        ).one_or_none()
        if found is None:
            return
        attempts = found.attempts + 1
        now = datetime.now(UTC)
        retry = now + backoff(attempts)
        changed = now + SETTLE if found.odoo_note_id is None else now
        described = _descripcion_error(error)
        failure = {
            "attempts": attempts,
            "last_error": described,
            "failed_version": version,
            "changed_attempt_at": changed,
        }
        if not _move(db, message_id, claim, next_attempt_at=retry, **failure):
            return
        if attempts == MAX_INTENTOS and not _told(db, message_id, described):
            crear_notificaciones_para_permisos(
                db,
                permisos_requeridos=[PERMISO_GESTIONAR],
                tipo=NOTICE,
                mensaje=(
                    f"No se pudo copiar a Odoo un mensaje de la venta N° {found.document_id} tras {attempts} intentos "
                    f"({type(error).__name__}). Sigue en Pricing y se sigue reintentando. "
                    "Si fallan otros por lo mismo, no se avisa por cada uno."
                ),
                severidad=SeveridadNotificacion.WARNING,
            )


def _told(db: Session, message_id: int, error: str) -> bool:
    """Another one still fails for the same reason, after its notice."""
    others = select(DocumentMessageCopy.message_id).where(
        DocumentMessageCopy.message_id != message_id,
        DocumentMessageCopy.attempts >= MAX_INTENTOS,
        DocumentMessageCopy.last_error == error,
        DocumentMessageCopy.stopped.is_(False),
    )
    return db.scalar(others.limit(1)) is not None


class OdooMessagesHandler:
    """`JobHandler` that keeps the notes in Odoo as the messages are in Pricing."""

    name = HANDLER_NAME
    channels: tuple[str, ...] = ()
    interval: timedelta | None = timedelta(minutes=1)
    run_at_local: time | None = None
    # Sending files may take minutes: never in the pass that every other handler shares.
    own_thread = True
    deadline_seconds = 240

    def run(self, ctx: WorkerContext) -> JobResult:
        if not messages.configured():
            return JobResult(success=True, detail={"skipped": "not configured"})
        _enqueue()
        copied = failed = 0

        def stop() -> bool:
            return datetime.now(UTC) >= ctx.deadline or ctx.stop_requested()

        while not stop() and (batch := _due()):
            for message_id, attempt in batch:
                if stop():
                    break
                claim = _take(message_id, attempt)
                if claim is None:
                    continue
                version = None
                try:
                    note, version = _read(message_id)
                    _copy(note, version, claim)
                except messages.Gone:
                    continue
                except Exception as error:  # noqa: BLE001 - charged to its message, never stops the others
                    failed += 1
                    logger.warning("%s: message %s failed: %s", HANDLER_NAME, message_id, _descripcion_error(error))
                    _charge(message_id, claim, version, error)
                else:
                    copied += 1
        if copied or failed:
            logger.info("%s: copied=%s failed=%s", HANDLER_NAME, copied, failed)
        return JobResult(success=True, detail={"copied": copied, "failed": failed})


handler = OdooMessagesHandler()
