"""The TN push outbox (`tn_push_pendiente`): which items' TN values must be evaluated again.

Every change that moves a value we send to Tienda Nube calls `encolar_tn` in its own transaction: the card percentage
(`porcentaje_tarjeta_tn`), the Web Transferencia switch or price, the shared price hook (`web_transferencia.recalcular_tras_cambio_de_precio`), the
stock sync. Each enqueued item gets a NEW token
and its retries reset, so the minute drain (`tienda_nube.vinculaciones_push`, `empuje.drenar`) evaluates it at once,
and a push already running for an older token does not remove the newer request. The nightly review
(`tienda_nube.vinculaciones_revision`) enqueues every linked item, for what no hook caught.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.models.tn_vinculaciones import TnPushPendiente, TnVinculoVariante

MOTIVO_PORCENTAJE = "porcentaje_tarjeta_tn"
MOTIVO_WEB_TRANSFERENCIA = "web_transferencia"
MOTIVO_STOCK = "stock"
MOTIVO_REVISION = "revision_nocturna"
MOTIVO_PRECIO = "precio"

# `tn_push_pendiente.estado`: due for the drain, or given up after `empuje.MAX_INTENTOS` failures in a row.
PUSH_PENDIENTE = "pendiente"
PUSH_ERROR = "error"

logger = logging.getLogger(__name__)

# Rows per INSERT statement: well under Postgres' 65535 bind parameters (5 per row).
_FILAS_POR_UPSERT = 5000


def encolar_tn(
    db: Session, item_ids: Iterable[int | None] | None, motivo: str, *, reabrir_errores: bool = False
) -> int:
    """Enqueue the items that have a TN link (a `tn_vinculos_variante` row with that `item_id`) for the push drain,
    each with a NEW token, `intentos` 0 and due now; items without a link are ignored. `item_ids` None means every
    linked item (the nightly review, a change of the card percentage). An empty list is a no-op without a query.
    A row in 'error' (`PUSH_ERROR`, capped retries) is left exactly as it is, so neither a hook nor the nightly review
    resets it silently; only `reabrir_errores` (a person's "Empujar ahora") makes it pending again.

    One read of the linked ids and one upsert (Postgres or SQLite). Runs in the caller's transaction: never commits.
    Returns the number of items enqueued."""
    query = db.query(TnVinculoVariante.item_id).filter(TnVinculoVariante.item_id.isnot(None))
    if item_ids is not None:
        ids = sorted({int(item_id) for item_id in item_ids if item_id is not None})
        if not ids:
            return 0
        query = query.filter(TnVinculoVariante.item_id.in_(ids))
    vinculados = sorted({int(item_id) for (item_id,) in query.distinct()})
    if not vinculados:
        return 0
    ahora = datetime.now(UTC)
    insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    for inicio in range(0, len(vinculados), _FILAS_POR_UPSERT):
        filas = [
            {
                "item_id": item_id,
                "token": str(uuid.uuid4()),
                "motivo": motivo,
                "encolado_at": ahora,
                "proximo_intento_at": ahora,
            }
            for item_id in vinculados[inicio : inicio + _FILAS_POR_UPSERT]
        ]
        stmt = insert(TnPushPendiente).values(filas)
        stmt = stmt.on_conflict_do_update(
            index_elements=[TnPushPendiente.item_id],
            set_={
                "token": stmt.excluded.token,
                "motivo": stmt.excluded.motivo,
                "encolado_at": stmt.excluded.encolado_at,
                "proximo_intento_at": stmt.excluded.proximo_intento_at,
                "intentos": 0,
                "ultimo_error": None,
                "estado": PUSH_PENDIENTE,
            },
            where=None if reabrir_errores else TnPushPendiente.estado != PUSH_ERROR,
        )
        db.execute(stmt)
    return len(vinculados)


def encolar_tn_sin_frenar(db: Session, item_ids: Iterable[int | None], motivo: str) -> None:
    """`encolar_tn` for a caller whose own change must never fail because of the outbox (a price write, the stock
    sync): in a savepoint of the caller's transaction, a failure is logged and rolled back alone; the nightly review
    catches the items."""
    ids = [i for i in item_ids if i is not None]
    if not ids:
        return
    try:
        with db.begin_nested():
            encolar_tn(db, ids, motivo)
    except Exception:  # noqa: BLE001 -- secondary work, logged with its traceback
        logger.exception(
            "TN push outbox: %d items not enqueued (%s); the nightly review catches them", len(ids), motivo
        )
