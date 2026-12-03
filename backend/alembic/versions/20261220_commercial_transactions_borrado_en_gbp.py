"""tb_commercial_transactions.borrado_en_gbp_at: flag sale documents GBP stopped returning instead of deleting them

Revision ID: 20261220_commercial_transactions_borrado_en_gbp
Revises: 20261202_metricas_fuera_no_cuadra (PR #2445; merge order #2445 -> this)
Create Date: 2026-12-02

Live-GBP study §7.2 (orphan headers): when a document is redone in GBP the first copy is later deleted there, but the
mirror kept it and the ventas por fuera métricas counted it next to the real one. The guid sync
(`app/scripts/sync_commercial_transactions_guid.py`) now sets `borrado_en_gbp_at` on a sale document of a day it
covers that GBP no longer returns, and clears it when GBP returns it again. Owner (§7.8): rows are never deleted, GBP
also purges old data for space. Nullable, no default: existing rows are not flagged and the table is not rewritten.

Readers hide the metric rows of a flagged document with `NOT EXISTS (... borrado_en_gbp_at IS NOT NULL)`: the partial
index `ix_tct_borrado_en_gbp` holds only the flagged documents, so that lookup never scans the table.

LOCKS: ADD COLUMN without a default is catalog-only but needs an ACCESS EXCLUSIVE lock on a table the syncs write every
few minutes, so it runs with `lock_timeout = '5s'` (restored afterwards: `env.py` runs every pending revision in one
transaction). The index is built CONCURRENTLY (writes never blocked), which cannot run inside a transaction:
`autocommit_block()` commits what ran before it. The column is added with IF NOT EXISTS so a failed index build is
fixed by rerunning the upgrade; an INVALID index left by a failed build is dropped first. Alembic must connect directly,
not through PgBouncer in transaction mode (same as every CONCURRENTLY migration of this repo).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261220_commercial_transactions_borrado_en_gbp"
down_revision: Union[str, None] = "20261202_metricas_fuera_no_cuadra"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "tb_commercial_transactions"
COLUMN = "borrado_en_gbp_at"
INDEX = "ix_tct_borrado_en_gbp"
LOCK_TIMEOUT = "5s"


def _set_lock_timeout() -> None:
    op.execute("SELECT set_config('ct_borrado.lock_timeout_previo', current_setting('lock_timeout'), true)")
    op.execute(f"SELECT set_config('lock_timeout', '{LOCK_TIMEOUT}', true)")


def _restore_lock_timeout() -> None:
    op.execute("SELECT set_config('lock_timeout', current_setting('ct_borrado.lock_timeout_previo'), true)")


def upgrade() -> None:
    _set_lock_timeout()
    op.execute(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS {COLUMN} TIMESTAMP WITHOUT TIME ZONE")
    _restore_lock_timeout()
    with op.get_context().autocommit_block():
        op.execute(f"SET lock_timeout = '{LOCK_TIMEOUT}'")
        try:
            invalid = (
                op.get_bind()
                .execute(
                    sa.text(
                        "SELECT NOT i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                        "JOIN pg_namespace n ON n.oid = c.relnamespace "
                        "WHERE c.relname = :name AND n.nspname = current_schema()"
                    ),
                    {"name": INDEX},
                )
                .scalar()
            )
            if invalid:
                op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX}")
            op.execute(
                f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX} ON {TABLE} (ct_transaction) WHERE {COLUMN} IS NOT NULL"
            )
        finally:
            op.execute("RESET lock_timeout")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(f"SET lock_timeout = '{LOCK_TIMEOUT}'")
        try:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX}")
        finally:
            op.execute("RESET lock_timeout")
    _set_lock_timeout()
    op.drop_column(TABLE, COLUMN)
    _restore_lock_timeout()
