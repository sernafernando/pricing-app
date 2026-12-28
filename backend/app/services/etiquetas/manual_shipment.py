"""A new manual shipment (`etiquetas_envio.es_manual`), whoever loads it: Preparación → Export or a venta por fuera."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.etiqueta_envio import EtiquetaEnvio

_ATTEMPTS = 5


def create(db: Session, **data: Any) -> EtiquetaEnvio:
    """Add it with a number of its own, `MAN_{timestamp}_{n}`. The caller commits.

    Two loaded in the same second count the same `n`: the second one waits for the first, fails, and takes the next.
    """
    prefix = f"MAN_{datetime.now(UTC):%Y%m%d%H%M%S}_"
    taken = db.scalar(
        select(func.count()).select_from(EtiquetaEnvio).where(EtiquetaEnvio.shipping_id.like(f"{prefix}%"))
    )
    for n in range(taken + 1, taken + 1 + _ATTEMPTS):
        shipment = EtiquetaEnvio(shipping_id=f"{prefix}{n}", es_manual=True, **data)
        try:
            with db.begin_nested():
                db.add(shipment)
                db.flush()
            return shipment
        except IntegrityError as error:
            # Only its number: anything else would fail again with the next one.
            if "shipping_id" not in str(getattr(getattr(error.orig, "diag", None), "constraint_name", "")):
                raise
    raise RuntimeError(f"no free shipping number after {prefix}{taken}")
