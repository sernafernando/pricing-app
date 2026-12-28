"""Our own link of a publication to a product, for the tests of what reads it (`sin_mla`: "Con MLA" / "Sin MLA")."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.models.ml_publications import MlItem, MlItemProductLink


def link_publication(db: Session, mla: str, item_id: int, **item: Any) -> None:
    """`mla`, linked to the product `item_id`; `item`: further `ml_items` columns (`status`, `sub_status`, ...)."""
    db.add(MlItem(item_id=mla, **{"status": "active", **item}))
    db.add(
        MlItemProductLink(
            item_id=mla,
            variation_id=0,
            source="sku_auto",
            match_status="linked",
            producto_item_id=item_id,
            linked_at=datetime.now(UTC),
        )
    )
