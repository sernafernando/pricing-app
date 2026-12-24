"""The chat of a document (`models/document_message`): who may use it, and what people write on it.

- Who sees the document sees its chat and writes on it. `KINDS` says it for each kind of document: connecting another
  one is a line there, and a place for its component on the screen.
- It is internal: nothing here sends a mail or reaches a customer. A mention is a notice in Pricing's bell, only for who
  may see the document and has the bell.
- Only the author edits or deletes a message, and the mark stays. The history (`services/document_history`) never changes.
- Files: the folder and the formats of the Compras attachments, told by their content. Their 20 MB never get through: the
  proxy stops a request at 15 MB, so all the files of a message share `MAX_MB`, as a WhatsApp attachment.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Optional

from fastapi import UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.config import settings
from app.core.sse import sse_publish_any_process
from app.models.document_message import MESSAGE, DocumentMessage, DocumentMessageAttachment
from app.models.notificacion import SeveridadNotificacion
from app.models.usuario import Usuario
from app.schemas.document_messages import AttachmentOut, MessageOut, MessagesOut, PersonOut
from app.services import ventas_fuera_pedidos
from app.services.compras_adjuntos_service import _validate_magic_compras
from app.services.document_history import SALES_ORDER, publish
from app.services.notificacion_service import NotificacionService
from app.services.permisos_service import PermisosService, users_with_permissions
from app.services.tacticals_adjuntos import borrar_archivos, formato_de, nombre_seguro
from app.services.ventas_pedidos import PedidoNoEncontrado

logger = logging.getLogger(__name__)

PAGE = 50
MAX_BODY = 5000
MAX_FILES = 10
MAX_MB = 14
FOLDER = "document_messages"
BELL = "notificaciones.ver"
_OFFICE = (".docx", ".xlsx", ".doc", ".xls")
_EXCERPT = 120


class NotFound(LookupError):
    """There is no such document, message or file."""


class Forbidden(PermissionError):
    """This user may not see the document, or the message is somebody else's."""


class Invalid(ValueError):
    """It cannot be saved like this; the message is for the operator."""


@dataclass(frozen=True)
class DocumentKind:
    permission: str
    # Raises `NotFound` or `Forbidden`.
    require: Callable[[Session, Usuario, int], None]
    # "la venta N° {id}"
    name: str
    # Of its notices in the bell: `utils/notificacionFamilias.js` makes the link with it.
    notice: str


def _require_sales_order(db: Session, user: Usuario, document_id: int) -> None:
    try:
        ventas_fuera_pedidos.exigir_acceso(db, user, document_id)
    except PedidoNoEncontrado as error:
        raise NotFound("Esa venta no existe.") from error
    except ventas_fuera_pedidos.VendedorAjeno as error:
        raise Forbidden(str(error)) from error


KINDS: dict[str, DocumentKind] = {
    SALES_ORDER: DocumentKind(
        permission="ventas_fuera.enter_orders",
        require=_require_sales_order,
        name="la venta N° {id}",
        notice="chat.sales_order",
    ),
}


def require_access(db: Session, user: Usuario, document_kind: str, document_id: int) -> DocumentKind:
    kind = KINDS.get(document_kind)
    if kind is None:
        raise NotFound("Ese documento no existe.")
    if not PermisosService(db).tiene_permiso(user, kind.permission):
        raise Forbidden("No tenés permiso para ver este documento.")
    kind.require(db, user, document_id)
    return kind


def _may_be_mentioned(db: Session, user: Usuario, document_kind: str, document_id: int) -> bool:
    if not user.activo or not PermisosService(db).tiene_permiso(user, BELL):
        return False
    try:
        require_access(db, user, document_kind, document_id)
    except (NotFound, Forbidden):
        return False
    return True


def people(db: Session, user: Usuario, document_kind: str, document_id: int) -> list[PersonOut]:
    """Who can be mentioned: the others who see the document and have the bell, by name."""
    kind = require_access(db, user, document_kind, document_id)
    holders = users_with_permissions(db, [kind.permission, BELL])  # in one go: most of the staff is left out here
    ids = holders[kind.permission] & holders[BELL] - {user.id}
    users = db.scalars(select(Usuario).where(Usuario.id.in_(ids)).order_by(Usuario.nombre)).all()
    return [PersonOut(id=u.id, name=u.nombre) for u in users if _may_be_mentioned(db, u, document_kind, document_id)]


# --- Reading -----------------------------------------------------------------------------------------------------


def read(
    db: Session, user: Usuario, document_kind: str, document_id: int, before_id: Optional[int] = None
) -> MessagesOut:
    """Messages and history together, newest first, `PAGE` at a time."""
    require_access(db, user, document_kind, document_id)
    query = (
        select(DocumentMessage)
        .where(DocumentMessage.document_kind == document_kind, DocumentMessage.document_id == document_id)
        .options(joinedload(DocumentMessage.author), selectinload(DocumentMessage.attachments))
        .order_by(DocumentMessage.id.desc())
        .limit(PAGE + 1)
    )
    if before_id is not None:
        query = query.where(DocumentMessage.id < before_id)
    rows = db.scalars(query).all()
    return MessagesOut(messages=[_out(row, user) for row in rows[:PAGE]], has_more=len(rows) > PAGE)


def _out(row: DocumentMessage, user: Usuario) -> MessageOut:
    return MessageOut(
        id=row.id,
        kind=row.kind,
        author=PersonOut(id=row.author.id, name=row.author.nombre) if row.author else None,
        mine=row.kind == MESSAGE and row.author_user_id == user.id,
        body=row.body,
        changes=row.changes or [],
        mentions=row.mentions or [],
        attachments=[
            AttachmentOut(id=a.id, filename=a.filename, mime_type=a.mime_type, size_bytes=a.size_bytes)
            for a in row.attachments
        ],
        created_at=row.created_at,
        edited_at=row.edited_at,
        deleted=row.deleted_at is not None,
    )


def attachment(db: Session, user: Usuario, attachment_id: int) -> tuple[DocumentMessageAttachment, Path]:
    """A file and where it is, for who sees its document."""
    found = db.execute(
        select(DocumentMessageAttachment, DocumentMessage)
        .join(DocumentMessage, DocumentMessage.id == DocumentMessageAttachment.message_id)
        .where(DocumentMessageAttachment.id == attachment_id)
    ).one_or_none()
    if found is None:
        raise NotFound("Ese archivo no existe.")
    row, message = found
    require_access(db, user, message.document_kind, message.document_id)
    path = _path(row)
    if path is None or not path.is_file():
        raise NotFound("El archivo ya no está en el servidor.")
    return row, path


# --- Writing -----------------------------------------------------------------------------------------------------


def post(
    db: Session,
    user: Usuario,
    document_kind: str,
    document_id: int,
    body: str,
    mention_ids: Sequence[int] = (),
    files: Sequence[UploadFile] = (),
) -> MessageOut:
    """Write on the document. All or nothing: a refused file saves nothing."""
    kind = require_access(db, user, document_kind, document_id)
    text = _text(body)
    if not text and not files:
        raise Invalid("Escribí un mensaje o adjuntá un archivo.")
    if len(files) > MAX_FILES:
        raise Invalid(f"Se adjuntan hasta {MAX_FILES} archivos por mensaje.")
    mentions = _mentions(db, document_kind, document_id, text, mention_ids)

    row = DocumentMessage(
        document_kind=document_kind,
        document_id=document_id,
        kind=MESSAGE,
        body=text,
        mentions=mentions or None,
        author_user_id=user.id,
    )
    db.add(row)
    written: list[Path] = []
    try:
        db.flush()
        room = MAX_MB * 1024 * 1024
        for file in files:  # one in memory at a time
            attached = _store(row.id, *_check(file, room), written)
            room -= attached.size_bytes
            row.attachments.append(attached)
        notified = _notify(db, user, kind, document_id, text, [m["id"] for m in mentions])
        db.commit()
    except Exception:
        db.rollback()
        borrar_archivos(written)
        raise
    _tell(document_kind, document_id, notified)
    return _out(row, user)


def edit(db: Session, user: Usuario, message_id: int, body: str, mention_ids: Sequence[int] = ()) -> MessageOut:
    """Change the text of an own message; only who was not mentioned before gets a notice."""
    row = _own(db, user, message_id)
    kind = KINDS[row.document_kind]
    text = _text(body)
    if not text and not row.attachments:
        raise Invalid("Escribí un mensaje, o eliminalo.")
    mentions = _mentions(db, row.document_kind, row.document_id, text, mention_ids)
    if text == row.body and (mentions or None) == row.mentions:
        db.rollback()
        return _out(row, user)
    before = {m["id"] for m in row.mentions or []}
    row.body = text
    row.mentions = mentions or None
    row.edited_at = datetime.now(UTC)
    notified = _notify(db, user, kind, row.document_id, text, [m["id"] for m in mentions if m["id"] not in before])
    db.commit()
    _tell(row.document_kind, row.document_id, notified)
    return _out(row, user)


def delete(db: Session, user: Usuario, message_id: int) -> MessageOut:
    """Take out the text and the files of an own message: that there was one stays."""
    row = _own(db, user, message_id)
    paths = [path for a in row.attachments if (path := _path(a)) is not None]
    row.attachments.clear()
    row.body = ""
    row.mentions = None
    row.deleted_at = datetime.now(UTC)
    db.commit()
    borrar_archivos(paths)
    _tell(row.document_kind, row.document_id, False)
    return _out(row, user)


def _own(db: Session, user: Usuario, message_id: int) -> DocumentMessage:
    row = db.scalars(select(DocumentMessage).where(DocumentMessage.id == message_id).with_for_update()).one_or_none()
    if row is None:
        raise NotFound("Ese mensaje no existe.")
    require_access(db, user, row.document_kind, row.document_id)
    if row.kind != MESSAGE:
        raise Forbidden("El historial no se puede cambiar.")
    if row.author_user_id != user.id:
        raise Forbidden("Solo podés cambiar tus propios mensajes.")
    if row.deleted_at is not None:
        raise NotFound("Ese mensaje ya se eliminó.")
    return row


def _text(body: str) -> str:
    text = body.replace("\x00", "").replace("\r\n", "\n").strip()  # a form sends CRLF
    if len(text) > MAX_BODY:
        raise Invalid(f"El mensaje puede tener hasta {MAX_BODY} caracteres.")
    return text


def _mentions(
    db: Session, document_kind: str, document_id: int, text: str, user_ids: Sequence[int]
) -> list[dict[str, object]]:
    """The chosen people whose `@name` is still in the text."""
    ids = set(user_ids)
    if not ids:
        return []
    users = db.scalars(select(Usuario).where(Usuario.id.in_(ids)).order_by(Usuario.id)).all()
    mentions: list[dict[str, object]] = []
    for user in users:
        if f"@{user.nombre}" not in text:
            continue
        if not _may_be_mentioned(db, user, document_kind, document_id):
            raise Invalid(f"{user.nombre} no puede ver este documento o no tiene avisos: no se lo puede mencionar.")
        mentions.append({"id": user.id, "name": user.nombre})
    return mentions


def _notify(
    db: Session, author: Usuario, kind: DocumentKind, document_id: int, text: str, user_ids: Sequence[int]
) -> bool:
    excerpt = " ".join(text.split())
    if len(excerpt) > _EXCERPT:
        excerpt = f"{excerpt[: _EXCERPT - 1]}…"
    notices = NotificacionService(db)
    created = [
        notices.crear_notificacion(
            user_id=user_id,
            tipo=kind.notice,
            mensaje=f"{author.nombre} te mencionó en {kind.name.format(id=document_id)}: {excerpt}",
            severidad=SeveridadNotificacion.INFO,
            commit=False,
            item_id=document_id,
        )
        for user_id in user_ids
        if user_id != author.id
    ]
    return any(created)


def _tell(document_kind: str, document_id: int, notified: bool) -> None:
    publish(document_kind, document_id)
    if notified:
        sse_publish_any_process("notificaciones:updated", {"hint": "reload"})


# --- Files -------------------------------------------------------------------------------------------------------


def _root() -> Path:
    return Path(settings.COMPRAS_UPLOADS_DIR).resolve()


def _path(row: DocumentMessageAttachment) -> Optional[Path]:
    path = (_root() / row.path).resolve()
    if not path.is_relative_to(_root() / FOLDER):
        logger.warning("document_messages: attachment %s has a path out of its folder", row.id)
        return None
    return path


def _check(file: UploadFile, room: int) -> tuple[str, str, str, bytes]:
    """Its name, extension on disk, type and content, or `Invalid`."""
    name = nombre_seguro(file.filename)
    content = file.file.read(room + 1)
    if not content:
        raise Invalid(f"«{name}» está vacío.")
    if len(content) > room:
        raise Invalid(f"Los archivos de un mensaje pesan hasta {MAX_MB} MB en total.")
    if (known := formato_de(content)) is not None:
        return name, known[1], known[0], content
    extension = Path(name).suffix.lower()
    if extension in _OFFICE and _validate_magic_compras(content, name):
        return name, extension, "application/octet-stream", content
    raise Invalid(f"«{name}» no es un PDF, una imagen (JPG, PNG, WebP) ni un archivo de Word o Excel.")


def _store(
    message_id: int, name: str, extension: str, mime_type: str, content: bytes, written: list[Path]
) -> DocumentMessageAttachment:
    relative = f"{FOLDER}/{message_id}/{uuid.uuid4().hex}{extension}"
    path = _root() / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    written.append(path)
    with open(path, "xb") as target:
        target.write(content)
    return DocumentMessageAttachment(filename=name, path=relative, mime_type=mime_type, size_bytes=len(content))
