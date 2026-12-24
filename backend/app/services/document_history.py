"""The automatic history in a document's chat (`models/document_message`): what changed, who did it and when.

The service that changes a document calls `record` in the same transaction, so the history has exactly what was saved.
Texts are for the operator, ready to show. Nobody edits or deletes them.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Optional, TypedDict

from sqlalchemy.orm import Session

from app.core.sse import sse_publish_any_process
from app.models.document_message import EVENT, DocumentMessage

SALES_ORDER = "sales_order"
CHANNEL = "document-messages:changed"


class Change(TypedDict):
    label: str
    before: Optional[str]
    after: Optional[str]


def record(
    db: Session,
    document_kind: str,
    document_id: int,
    body: str,
    *,
    user_id: Optional[int] = None,
    changes: Optional[list[Change]] = None,
) -> None:
    """Add a line to the history. Without `user_id`, Pricing did it by itself. The caller commits."""
    db.add(
        DocumentMessage(
            document_kind=document_kind,
            document_id=document_id,
            kind=EVENT,
            body=body,
            changes=changes or None,
            author_user_id=user_id,
        )
    )


def publish(document_kind: str, document_id: int) -> None:
    """After the commit: the screens with that document open ask for its chat again. It carries no content, and never
    raises."""
    sse_publish_any_process(CHANNEL, {"document_kind": document_kind, "document_id": document_id})


def money(value: Any, currency: str = "ARS") -> str:
    """`$ 1.234,50`, as the screens show it."""
    amount = f"{Decimal(str(value)):,.2f}".translate(str.maketrans(",.", ".,"))
    return f"{'US$' if currency == 'USD' else '$'} {amount}"


def units(value: Any) -> str:
    return f"{Decimal(str(value)).normalize():f}".replace(".", ",")
