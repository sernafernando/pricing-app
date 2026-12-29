"""The files of the orders made in Pricing. The paths and the answers are those of today's Compras after its prefix, so
the screen is the same one (`AdjuntosPanel`)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.deps import require_permiso
from app.core.database import get_db
from app.models.supplier_order import SupplierOrderAttachment
from app.models.usuario import Usuario
from app.schemas.supplier_order import AttachmentKind, AttachmentOut, OrderId
from app.services import supplier_order_attachments as attachments
from app.services import supplier_orders, trial_products

router = APIRouter(
    prefix="/administracion/compras-nuevas", dependencies=[Depends(require_permiso(trial_products.PERMISSION))]
)
_see = require_permiso("administracion.ver_ordenes_compra")
_manage = require_permiso("administracion.gestionar_ordenes_compra")


def _out(one: SupplierOrderAttachment) -> AttachmentOut:
    who = one.uploaded_by
    return AttachmentOut(
        id=one.id,
        nombre_archivo=one.name,
        mime_type=one.mime_type,
        tamano_bytes=one.size,
        tipo=one.kind,
        subido_por_nombre=(who.nombre or who.username) if who else None,
        created_at=one.created_at,
    )


@router.post("/pedidos/{order_id}/adjuntos", response_model=AttachmentOut, status_code=status.HTTP_201_CREATED)
def add_attachment(
    order_id: OrderId,
    file: UploadFile = File(...),
    tipo: AttachmentKind | None = Form(None),
    db: Session = Depends(get_db),
    user: Usuario = Depends(_manage),
) -> AttachmentOut:
    """Adds a file to an order, in any state."""
    one = attachments.add(db, supplier_orders.take(db, order_id), file, tipo, user.id)
    path = attachments.file_path(one)
    try:
        db.commit()
    except Exception:
        attachments.remove_from_disk(path)
        raise
    return _out(one)


@router.get("/pedidos/{order_id}/adjuntos", response_model=list[AttachmentOut])
def list_attachments(
    order_id: OrderId, db: Session = Depends(get_db), _user: Usuario = Depends(_see)
) -> list[AttachmentOut]:
    """The files of an order, the newest first."""
    supplier_orders.read(db, order_id)
    return [_out(one) for one in attachments.of_order(db, order_id)]


@router.get("/adjuntos/{attachment_id}/descargar")
def download_attachment(
    attachment_id: OrderId, inline: bool = False, db: Session = Depends(get_db), _user: Usuario = Depends(_see)
) -> FileResponse:
    """The file, to download it or, with `inline`, to look at it."""
    one = attachments.read(db, attachment_id)
    path = attachments.file_path(one)
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Archivo no encontrado en disco.")
    return FileResponse(
        path,
        media_type=one.mime_type,
        filename=one.name,
        content_disposition_type="inline" if inline else "attachment",
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.delete("/adjuntos/{attachment_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
def delete_attachment(
    attachment_id: OrderId, db: Session = Depends(get_db), _user: Usuario = Depends(_manage)
) -> Response:
    """Deletes the file for good."""
    supplier_orders.take(db, attachments.read(db, attachment_id).order_id)
    path = attachments.delete(db, attachments.read(db, attachment_id))
    db.commit()
    if path:
        attachments.remove_from_disk(path)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
