"""The internal chat of a document, with its history (`services/document_messages`). `document_kind`: `sales_order`.

- `GET /document-messages/{document_kind}/{document_id}?before_id=`: messages and history, newest first.
- `GET /document-messages/{document_kind}/{document_id}/people`: who can be mentioned.
- `POST /document-messages/{document_kind}/{document_id}` (multipart `body`, `mentions`, `files`): write on it.
- `PATCH` and `DELETE /document-messages/{message_id}`: an own message; the mark that it changed stays.
- `GET /document-messages/attachments/{attachment_id}`: a file.

Who may see the document may use its chat: 403 otherwise, 404 when it does not exist, 422 with what is wrong.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, File, Form, Path, Query, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.database import get_db
from app.core.exceptions import ErrorCode, api_error
from app.models.usuario import Usuario
from app.schemas.document_messages import MessageEditIn, MessageOut, MessagesOut, PersonOut
from app.services import document_messages as service

router = APIRouter(prefix="/document-messages", tags=["Chat interno de un documento"])

Id = Annotated[int, Path(gt=0, lt=2**31)]
Kind = Annotated[str, Path(max_length=30)]


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except service.Invalid as error:
        raise api_error(422, ErrorCode.VALIDATION_ERROR, str(error)) from error
    except service.Forbidden as error:
        raise api_error(403, ErrorCode.INSUFFICIENT_PERMISSIONS, str(error)) from error
    except service.NotFound as error:
        raise api_error(404, ErrorCode.NOT_FOUND, str(error)) from error


# Before the ones with two free parts, or `attachments` would be read as a kind of document.
@router.get(
    "/attachments/{attachment_id}",
    response_class=FileResponse,
    responses={status.HTTP_200_OK: {"content": {"application/pdf": {}, "image/*": {}, "application/octet-stream": {}}}},
)
def download(
    attachment_id: Id, db: Session = Depends(get_db), user: Usuario = Depends(get_current_user)
) -> FileResponse:
    """A file of a message, with the type its content has; an Office file is only downloaded."""
    with _errors():
        row, path = service.attachment(db, user, attachment_id)
    return FileResponse(
        path,
        media_type=row.mime_type,
        filename=row.filename,
        content_disposition_type="attachment" if row.mime_type == "application/octet-stream" else "inline",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"},
    )


@router.get("/{document_kind}/{document_id}", response_model=MessagesOut)
def read(
    document_kind: Kind,
    document_id: Id,
    before_id: Optional[int] = Query(None, gt=0, lt=2**31, description="Older than this message"),
    db: Session = Depends(get_db),
    user: Usuario = Depends(get_current_user),
) -> MessagesOut:
    """Messages and history of the document, newest first."""
    with _errors():
        return service.read(db, user, document_kind, document_id, before_id)


@router.get("/{document_kind}/{document_id}/people", response_model=list[PersonOut])
def people(
    document_kind: Kind, document_id: Id, db: Session = Depends(get_db), user: Usuario = Depends(get_current_user)
) -> list[PersonOut]:
    """Who can be mentioned: they may see the document and have the bell."""
    with _errors():
        return service.people(db, user, document_kind, document_id)


@router.post("/{document_kind}/{document_id}", response_model=MessageOut, status_code=status.HTTP_201_CREATED)
def post(
    document_kind: Kind,
    document_id: Id,
    body: str = Form(""),
    mentions: list[int] = Form([], max_length=50),
    files: list[UploadFile] = File([], description="PDF, images, Word or Excel"),
    db: Session = Depends(get_db),
    user: Usuario = Depends(get_current_user),
) -> MessageOut:
    """Write a message, with who it mentions and its files. Nothing is sent to the customer."""
    with _errors():
        return service.post(db, user, document_kind, document_id, body, mentions, files)


@router.patch("/{message_id}", response_model=MessageOut)
def edit(
    message_id: Id, data: MessageEditIn, db: Session = Depends(get_db), user: Usuario = Depends(get_current_user)
) -> MessageOut:
    """Change the text of an own message."""
    with _errors():
        return service.edit(db, user, message_id, data.body, data.mentions)


@router.delete("/{message_id}", response_model=MessageOut)
def delete(message_id: Id, db: Session = Depends(get_db), user: Usuario = Depends(get_current_user)) -> MessageOut:
    """Delete an own message: its text and files go, the mark stays."""
    with _errors():
        return service.delete(db, user, message_id)
