"""Live notices of the Mail inbox that carry which mail changed, so the open tabs do not reload their list."""

from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.core.sse import sse_publish_any_process
from app.models.mail_mensaje import MailMensaje
from app.services.mail import bandeja
from app.services.mail.sync import CANAL_SSE

logger = logging.getLogger(__name__)


def avisar_leido(db: Session, m: MailMensaje) -> None:
    """The mail was just read: everyone who sees its mailbox gets its id, so their unread circles and its row change
    without reloading the list. Best-effort: it never fails the read."""
    try:
        mensaje_id = m.id
        for usuario_id in sorted(bandeja.usuarios_del_buzon(db, m.buzon_id)):
            sse_publish_any_process(CANAL_SSE, {"hint": "leido", "ids": [mensaje_id]}, usuario_id=usuario_id)
    except Exception as e:  # noqa: BLE001 - the circles catch up on the next change
        db.rollback()
        logger.warning("mail: no se pudo avisar la lectura: %s", type(e).__name__)
