"""Indexes to find a customer by phone (WhatsApp linkers, "Crear cliente", the call log): without them every search
reads the 415,000 customers (205 to 653 ms and three processes in prod, 2026-12-30).

Revision ID: 20270228_customer_phone_index
Revises: 20270225_odoo_customer_edits

- The last 6 digits of each phone field, and a partial index of the few fields that may hold several phones. The
  expressions are those of `app/models/tb_customer.py`.
- CONCURRENTLY, because the GBP sync keeps writing `tb_customer`: hence `autocommit_block()` and a revision of its own.
- `lock_timeout` of 60 s: each build waits for every older transaction of the database, also those that never touch this
  table, and reads of 8 to 23 s are common in prod. The wait holds back nobody who reads or writes. Past it the
  migration fails instead of holding the deploy; a rerun builds what is missing. A failed build leaves an INVALID index
  that IF NOT EXISTS would accept: it is dropped first.
- ANALYZE, so the planner knows the new expressions from the first search.

Alembic must connect directly (DATABASE_URL_DIRECT), not through PgBouncer in transaction mode. No data changes;
downgrade drops exactly these indexes.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "20270228_customer_phone_index"
down_revision: Union[str, None] = "20270225_odoo_customer_edits"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SEVERAL = "~ '[/;,|]|[^0-9A-Za-z][yoYO][^0-9A-Za-z]'"
INDEXES = {
    "ix_tb_customer_phone1_last_6": "((right(regexp_replace(cust_phone1, '[^0-9]', '', 'g'), 6)))",
    "ix_tb_customer_cellphone_last_6": "((right(regexp_replace(cust_cellphone, '[^0-9]', '', 'g'), 6)))",
    "ix_tb_customer_several_phones": (
        f"(comp_id, cust_id) WHERE (cust_phone1 {_SEVERAL} OR cust_cellphone {_SEVERAL})"
    ),
}


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout = '60s'")
        try:
            for name, definition in INDEXES.items():
                invalid = (
                    op.get_bind()
                    .execute(
                        sa.text(
                            "SELECT NOT i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                            "JOIN pg_namespace n ON n.oid = c.relnamespace "
                            "WHERE c.relname = :name AND n.nspname = current_schema()"
                        ),
                        {"name": name},
                    )
                    .scalar()
                )
                if invalid:
                    op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
                op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON tb_customer {definition}")
            op.execute("ANALYZE tb_customer")
        finally:
            op.execute("RESET lock_timeout")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout = '60s'")
        try:
            for name in INDEXES:
                op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
        finally:
            op.execute("RESET lock_timeout")
