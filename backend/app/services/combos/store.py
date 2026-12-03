"""Read and write `combo_componentes` for the reconcile (combos-propios C1).

The caller owns the transaction: nothing here commits.

Concurrency: a reconcile is load -> plan -> apply, and a plan computed from
rows another writer changed in between would write stale data. Every function
here takes the transaction-scoped advisory lock `LOCK_KEY` first, so two
reconciles in different transactions run one after the other: the lock is held
from the load until the caller's commit or rollback. Postgres only.

`apply` returns the rows it actually changed, not the plan lengths: a pair
already inserted is skipped (ON CONFLICT DO NOTHING), an update that finds the
quantity already right or the pair gone counts 0, and so does a delete of a
pair already gone. A writer that bypasses the lock can therefore make the
counts smaller than the plan, never wrong, and never make the apply raise.

`apply` also queues every sale line of each combo the plan touches in `sell_dirty`
(`sell.queue.enqueue_combos`), in the same transaction: a combo's sale counts for its
components in sell in and sell out, so a new bill of materials re-counts it. It also
queues each such combo in `costo_si_dirty` (`costo_si.queue.encolar_combos`) from today (ART): a bill of materials has
no history, so its change never re-costs an earlier sale (owner L0212-gbp-18); the combo's costo SI is their sum, so
what follows it (ML sale re-freeze, stored markups, metrics: `costo_si.despues`) is redone from today on.
"""

from __future__ import annotations

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.combo_componente import ComboComponente
from app.services.combos.reconcile import Bom, Componentes, Plan
from app.services.sell import queue as sell_queue

_T = ComboComponente.__table__

# Key of the single-key advisory lock that serializes reconciles. A stable
# constant: if it changed between deploys, two versions running at once would no
# longer exclude each other. Next free key of the project's 84_217_xxx series
# (see `SYNC_PROVEEDORES_LOCK_KEY` in `proveedores_service`).
LOCK_KEY = 84_217_005

_INSERT = text(
    "INSERT INTO combo_componentes (combo_item_id, componente_item_id, cantidad) "
    "SELECT * FROM unnest(CAST(:c AS integer[]), CAST(:k AS integer[]), CAST(:q AS numeric[])) "
    "ON CONFLICT (combo_item_id, componente_item_id) DO NOTHING"
)
_UPDATE = text(
    "UPDATE combo_componentes AS t SET cantidad = v.q, updated_at = now() "
    "FROM unnest(CAST(:c AS integer[]), CAST(:k AS integer[]), CAST(:q AS numeric[])) AS v(c, k, q) "
    "WHERE t.combo_item_id = v.c AND t.componente_item_id = v.k AND t.cantidad <> v.q"
)
_DELETE = text(
    "DELETE FROM combo_componentes AS t "
    "USING unnest(CAST(:c AS integer[]), CAST(:k AS integer[])) AS v(c, k) "
    "WHERE t.combo_item_id = v.c AND t.componente_item_id = v.k"
)


def lock(db: Session) -> None:
    """Take the reconcile lock until the current transaction ends (re-entrant)."""
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": LOCK_KEY})


def load_current(db: Session) -> Bom:
    """Every stored row as `{combo: {component: quantity}}`. Takes the lock."""
    lock(db)
    bom: Bom = {}
    rows = db.execute(select(_T.c.combo_item_id, _T.c.componente_item_id, _T.c.cantidad))
    for combo, componente, cantidad in rows:
        bom.setdefault(combo, {})[componente] = cantidad
    return bom


def load_combo(db: Session, combo_item_id: int) -> Componentes:
    """The stored components of one combo. Takes the lock."""
    lock(db)
    rows = db.execute(select(_T.c.componente_item_id, _T.c.cantidad).where(_T.c.combo_item_id == combo_item_id))
    return {componente: cantidad for componente, cantidad in rows}


def apply(db: Session, plan: Plan) -> dict[str, int]:
    """Write the plan. Returns the rows actually inserted, updated and deleted."""
    lock(db)
    counts = {"inserted": 0, "updated": 0, "deleted": 0}
    if plan.inserts:
        c, k, q = zip(*plan.inserts)
        counts["inserted"] = db.execute(_INSERT, {"c": list(c), "k": list(k), "q": list(q)}).rowcount
    if plan.updates:
        c, k, q = zip(*plan.updates)
        counts["updated"] = db.execute(_UPDATE, {"c": list(c), "k": list(k), "q": list(q)}).rowcount
    if plan.deletes:
        c, k = zip(*plan.deletes)
        counts["deleted"] = db.execute(_DELETE, {"c": list(c), "k": list(k)}).rowcount
    # A combo whose components changed re-counts its sales in sell in and sell out (owner, 2026-11-05).
    sell_queue.enqueue_combos(db, {fila[0] for fila in (*plan.inserts, *plan.updates, *plan.deletes)})
    # ...and its costo SI (its components' sum) moved: queue what follows it, as a component's history change does.
    from app.services.costo_si import queue as costo_si_queue  # costo SI reads the combos package: import at call

    costo_si_queue.encolar_combos(db, [fila[:2] for fila in (*plan.inserts, *plan.updates, *plan.deletes)])
    return counts
