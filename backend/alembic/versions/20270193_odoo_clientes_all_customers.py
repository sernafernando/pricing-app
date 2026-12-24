"""odoo_clientes: room for every customer, not only the ones created from Pricing

Revision ID: 20270193_odoo_clientes_all
Revises: 20270192_cliente_correcciones
Create Date: 2026-12-23

odoo-roadmap track C, all customers in Odoo (owner, 23/12: nobody is left out for its data).
- The document and its type become optional, both or none. One created from Pricing still needs them.
- `active`: disabled in GBP, archived in Odoo. `block_reason`: why it cannot be invoiced.
- `sent_hash`, `synced_at`: what Odoo last accepted, so only what changes is sent.
- `load_run`, `created_by_load`: which run of the load linked it and whether it made the Odoo contact, to undo it.
Nothing is loaded here. The downgrade refuses while there is a customer without a document: undo the load first.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270193_odoo_clientes_all"
down_revision: Union[str, None] = "20270192_cliente_correcciones"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "odoo_clientes"
COLUMNS = {
    "active": "BOOLEAN NOT NULL DEFAULT true",
    "block_reason": "VARCHAR(20)",
    "sent_hash": "VARCHAR(64)",
    "synced_at": "TIMESTAMPTZ",
    "load_run": "TIMESTAMPTZ",
    "created_by_load": "BOOLEAN NOT NULL DEFAULT false",
}
CHECKS = {
    "ck_odoo_clientes_documento_completo": "(documento IS NULL) = (documento_tipo IS NULL)",
    "ck_odoo_clientes_alta_con_documento": "origen <> 'alta' OR documento IS NOT NULL",
    "ck_odoo_clientes_block_reason": "block_reason IS NULL OR block_reason IN "
    "('no_name', 'no_document', 'bad_document', 'no_condition', 'needs_cuit')",
}
INDEXES = {
    "ix_odoo_clientes_block_reason": "block_reason IS NOT NULL",
    "ix_odoo_clientes_load_run": "load_run IS NOT NULL",
}


def upgrade() -> None:
    for column in ("documento", "documento_tipo"):
        op.execute(f"ALTER TABLE {TABLE} ALTER COLUMN {column} DROP NOT NULL")
    for name, kind in COLUMNS.items():
        op.execute(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS {name} {kind}")
    for name, condition in CHECKS.items():
        op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {name}")
        op.create_check_constraint(name, TABLE, condition)
    for name, condition in INDEXES.items():
        column = name.removeprefix(f"ix_{TABLE}_")
        op.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {TABLE} ({column}) WHERE {condition}")


def downgrade() -> None:
    without = op.get_bind().execute(sa.text(f"SELECT count(*) FROM {TABLE} WHERE documento IS NULL")).scalar()
    if without:
        raise RuntimeError(f"{without} customers have no document: undo the load of customers first")
    for name in INDEXES:
        op.execute(f"DROP INDEX IF EXISTS {name}")
    for name in CHECKS:
        op.drop_constraint(name, TABLE, type_="check")
    for name in COLUMNS:
        op.drop_column(TABLE, name)
    for column in ("documento", "documento_tipo"):
        op.execute(f"ALTER TABLE {TABLE} ALTER COLUMN {column} SET NOT NULL")
