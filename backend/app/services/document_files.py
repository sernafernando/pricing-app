"""Where the files of a document's chat are. Apart from `services/document_messages`, which brings the whole sale with it,
because the worker needs only this."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from app.core.config import settings
from app.models.document_message import DocumentMessageAttachment

logger = logging.getLogger(__name__)

FOLDER = "document_messages"


def root() -> Path:
    return Path(settings.COMPRAS_UPLOADS_DIR).resolve()


def path_of(row: DocumentMessageAttachment) -> Optional[Path]:
    path = (root() / row.path).resolve()
    if not path.is_relative_to(root() / FOLDER):
        logger.warning("document_messages: attachment %s has a path out of its folder", row.id)
        return None
    return path
