"""A message of a sale's chat as an internal note of its invoice in Odoo. `workers/handlers/odoo_messages` says which and
when; here is what Odoo is told. Nothing comes back from Odoo to Pricing.

- Nobody gets a mail: it is an internal note, with no recipients, and nobody becomes a follower.
- Never twice: the note has a Message-Id of its own, and is looked for before it is made. A lost answer may have made it.
- The files go after the note and hang from it. Inside the note Odoo would read them as invoices to import, and a
  customer's PDF would become the invoice's main file. Each has its own key, so only the missing ones are sent again.
- Writing `body` on a note does not escape it as posting does: the text is escaped here, both times.
"""

from __future__ import annotations

import base64
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from typing import Any, Optional
from zoneinfo import ZoneInfo

from app.core.constants import BUSINESS_TIMEZONE
from app.services.odoo.clientes import SIN_MAILS
from app.services.odoo.cumpleanos import identidad_sistema
from app.services.odoo.rpc import OdooNoConfigurado, OdooNoExiste, cliente

INVOICE = "account.move"
NOTE = "mail.message"
FILE = "ir.attachment"
# Seconds: a file of 14 MB is 19 MB when sent.
FILE_TIMEOUT = 60.0


class Gone(RuntimeError):
    """The note, or the invoice it would go on, was deleted in Odoo."""


@dataclass(frozen=True)
class NoteFile:
    id: int
    name: str
    mime_type: str
    # None: it is not on the disk.
    path: Optional[Path]


@dataclass(frozen=True)
class Note:
    message_id: int
    move_id: int
    # As Pricing knows it; None when it may not be there.
    note_id: Optional[int]
    author: str
    written_at: datetime
    body: str
    edited: bool
    deleted: bool
    files: Sequence[NoteFile]


def configured() -> bool:
    try:
        identidad_sistema()
        cliente()
    except OdooNoConfigurado:
        return False
    return True


def copy(note: Note) -> Optional[int]:
    """Leave Odoo with the message as it is now, whatever a former try did. The note's id, or None when the message was
    deleted before there was one. `Gone` when it must not be made again."""
    domain = [["message_id", "=", _message_id(note)], ["model", "=", INVOICE]]
    # All of them: if an answer of Odoo ever took so long that the note was made twice, both follow the message.
    found = sorted(int(note_id) for note_id in _call(NOTE, "search", domain))
    if found:
        _call(NOTE, "write", found, {"body": _html(note)})
    elif note.note_id is not None:
        raise Gone(f"note {note.note_id}")
    elif note.deleted:
        return None
    else:
        found = [_post(note)]
    for note_id in found:
        _files(note, note_id)
    return found[0]


def _post(note: Note) -> int:
    try:
        return int(
            _call(
                INVOICE,
                "message_post",
                [note.move_id],
                body=_html(note),
                body_is_html=True,
                message_type="notification",
                subtype_xmlid="mail.mt_note",
                message_id=_message_id(note),
                date=note.written_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S"),
                context=SIN_MAILS,
            )
        )
    except OdooNoExiste as error:
        raise Gone(f"invoice {note.move_id}") from error


def _files(note: Note, note_id: int) -> None:
    domain = [["res_model", "=", NOTE], ["res_id", "=", note_id]]
    rows = _call(FILE, "search_read", domain, fields=["description"])
    if note.deleted:
        if rows:
            _call(FILE, "unlink", [row["id"] for row in rows])
        return
    sent = {row["description"]: int(row["id"]) for row in rows}
    ids = []
    for file in note.files:
        key = f"pricing-file-{file.id}"
        if key not in sent and file.path is not None:
            values = {
                "name": file.name,
                "mimetype": file.mime_type,
                "res_model": NOTE,
                "res_id": note_id,
                "description": key,
                "datas": base64.b64encode(file.path.read_bytes()).decode("ascii"),
            }
            sent[key] = int(_call(FILE, "create", [values], timeout=FILE_TIMEOUT)[0])
        if key in sent:
            ids.append(sent[key])
    if ids:  # what the note shows; the ones already there stay as they are
        _call(NOTE, "write", [note_id], {"attachment_ids": [[4, file_id, 0] for file_id in ids]})


def _call(model: str, method: str, *args: Any, timeout: Optional[float] = None, **kwargs: Any) -> Any:
    return cliente().execute_kw(identidad_sistema(), model, method, args, kwargs, timeout=timeout)


def _message_id(note: Note) -> str:
    return f"<pricing-document-message-{note.message_id}@pricing>"


def _html(note: Note) -> str:
    when = note.written_at.astimezone(ZoneInfo(BUSINESS_TIMEZONE)).strftime("%d/%m/%Y %H:%M")
    mark = " (editado)" if note.edited and not note.deleted else ""
    parts = [f"<b>{escape(note.author)}</b>, {when}, desde Pricing{mark}"]
    if note.deleted:
        parts.append("Mensaje eliminado en Pricing")
    else:
        if note.body:
            parts.append(escape(note.body).replace("\n", "<br/>"))
        parts += [
            f"Archivo que no se encontró en Pricing: {escape(file.name)}" for file in note.files if file.path is None
        ]
    return "".join(f"<p>{part}</p>" for part in parts)
