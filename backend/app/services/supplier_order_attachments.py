"""The files of an order made in Pricing (odoo-roadmap N). Same formats, size and permissions as today's Compras, in a
table of their own. What is different:

- The type is told by the content, never by what the browser says, so a file is never served as a web page.
- A corrected order shares its files with the one it corrects: the one on disk goes with the last row that names it.

They are kept in `{COMPRAS_UPLOADS_DIR}/supplier_order/{order_id}/{uuid}`; the row has that path without the root. The
caller commits, and then deletes from disk what these functions answer.
"""

from __future__ import annotations

import uuid
from pathlib import Path, PurePath

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.config import settings
from app.core.logging import get_logger
from app.models.supplier_order import SupplierOrder, SupplierOrderAttachment
from app.services.compras_adjuntos_service import _validate_magic_compras
from app.services.tacticals_adjuntos import formato_de, nombre_seguro

logger = get_logger("services.supplier_order_attachments")

FOLDER = "supplier_order"
# Both kinds of Office files begin the same, so these are told apart by the extension.
OFFICE = {
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".doc": "application/msword",
    ".xls": "application/vnd.ms-excel",
}


def _bad(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_400_BAD_REQUEST, detail)


def file_path(attachment: SupplierOrderAttachment) -> Path:
    return Path(settings.COMPRAS_UPLOADS_DIR) / attachment.path


def _read(file: UploadFile) -> tuple[str, bytes, str]:
    name = nombre_seguro(file.filename)
    limit = settings.COMPRAS_MAX_FILE_SIZE_MB
    max_bytes = limit * 1_000_000
    content = file.file.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise _bad(f"Archivo demasiado grande. Máximo permitido: {limit} MB.")
    if not _validate_magic_compras(content, name):
        raise _bad("Formato no permitido. Formatos aceptados: PDF, JPG, PNG, WebP, DOCX, XLSX, DOC, XLS.")
    known = formato_de(content)
    return name, content, known[0] if known else OFFICE.get(PurePath(name).suffix.lower(), "application/octet-stream")


def add(db: Session, order: SupplierOrder, file: UploadFile, kind: str | None, user_id: int) -> SupplierOrderAttachment:
    """Writes the file and its row. If the caller can't commit, it has to `remove_from_disk` it."""
    name, content, mime_type = _read(file)
    path = f"{FOLDER}/{order.id}/{uuid.uuid4().hex}"
    attachment = SupplierOrderAttachment(
        order_id=order.id,
        name=name,
        path=path,
        mime_type=mime_type,
        size=len(content),
        kind=kind,
        uploaded_by_id=user_id,
    )
    target = file_path(attachment)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    except OSError as exc:
        remove_from_disk(target)
        logger.exception("supplier_order_attachments: could not write a file of order %s", order.id)
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, "Error al guardar el archivo en el servidor."
        ) from exc
    db.add(attachment)
    return attachment


def of_order(db: Session, order_id: int) -> list[SupplierOrderAttachment]:
    """The newest first."""
    table = SupplierOrderAttachment
    query = select(table).where(table.order_id == order_id).options(joinedload(table.uploaded_by))
    return list(db.scalars(query.order_by(table.created_at.desc(), table.id.desc())))


def read(db: Session, attachment_id: int) -> SupplierOrderAttachment:
    # From the database: another person may have just deleted it.
    attachment = db.get(SupplierOrderAttachment, attachment_id, populate_existing=True)
    if attachment is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Adjunto no encontrado")
    return attachment


def copy(db: Session, old: SupplierOrder, new: SupplierOrder) -> None:
    """The files of a corrected order, for the one that takes its place. As today, the ones on disk are not copied."""
    same = ("name", "path", "mime_type", "size", "kind", "uploaded_by_id", "created_at")
    for one in reversed(of_order(db, old.id)):
        db.add(SupplierOrderAttachment(order_id=new.id, **{name: getattr(one, name) for name in same}))


def delete(db: Session, attachment: SupplierOrderAttachment) -> Path | None:
    """Deletes the row, and answers the file to delete from disk: none while another order has it."""
    path, table = file_path(attachment), SupplierOrderAttachment
    # Every row that names it, always in the same order: two orders deleting it at once would each see the other's row.
    sharing = db.scalars(select(table.id).where(table.path == attachment.path).order_by(table.id).with_for_update())
    shared = set(sharing) != {attachment.id}
    db.delete(attachment)
    db.flush()
    return None if shared else path


def remove_from_disk(path: Path) -> None:
    """One that is not there, or can't be deleted, is not a reason to fail: the row is what counts."""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        logger.warning("supplier_order_attachments: could not delete %s", path.name)
