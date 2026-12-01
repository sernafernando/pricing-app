"""costo_si_dirty.bom_desde: a combo queued because its bill of materials changed

Revision ID: 20261201_costo_si_dirty_bom_desde
Revises: 20261201_costo_si_override
Create Date: 2026-12-01

A combo's costo SI is its components' sum, read with the current bill of materials on every date, and its recompute
stores nothing (S11). So when `combos.sync` changes a combo's rows nothing used to follow: its ML sale costs, stored
markups and metrics stayed at the old sum (prod 2026-12-01, #2406: 21 ML lines of 7 notebook variants). From this
revision `combos.store.apply` queues the combo with `bom_desde` (the first date any of its components has a costo SI
step), and `costo_si.queue.drenar` dispatches its follow-ups (`costo_si.despues`) from that date.

Nullable, no default, no data change: every queued row keeps meaning what it meant (NULL = not a BOM change).
`lock_timeout` 5s, idempotent. The downgrade drops the column: a combo still queued then drains like before, with no
follow-ups.
"""

from typing import List, Sequence, Union

from alembic import op

revision: str = "20261201_costo_si_dirty_bom_desde"
down_revision: Union[str, None] = "20261201_costo_si_override"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LOCK_TIMEOUT = "5s"

UPGRADE = ["ALTER TABLE costo_si_dirty ADD COLUMN IF NOT EXISTS bom_desde DATE"]
DOWNGRADE = ["ALTER TABLE costo_si_dirty DROP COLUMN IF EXISTS bom_desde"]


def _run(statements: List[str]) -> None:
    # Plain SQL (works in offline `--sql` mode); restores the caller's lock_timeout, as `20261125_sell_in_bono_usd_anulado`.
    op.execute(
        "SELECT set_config('costo_si_dirty_bom_desde.lock_timeout_previo', current_setting('lock_timeout'), true)"
    )
    op.execute(f"SELECT set_config('lock_timeout', '{LOCK_TIMEOUT}', true)")
    for statement in statements:
        op.execute(statement)
    op.execute(
        "SELECT set_config('lock_timeout', current_setting('costo_si_dirty_bom_desde.lock_timeout_previo'), true)"
    )


def upgrade() -> None:
    _run(UPGRADE)


def downgrade() -> None:
    _run(DOWNGRADE)
