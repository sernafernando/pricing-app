"""auditoria: the entity an audit row is about, apart from the product

Revision ID: 20270105_auditoria_entidad
Revises: 20270104_ventas_fuera_todos_vendedores
Create Date: 2026-12-09

`auditoria.item_id` is the product. WhatsApp (internal numbers, chats, accesses), GBP customers (contacts, seller,
call recordings) and pricing users wrote their own ids there, so WhatsApp internal number 12 showed in product 12's
history (owner bug 09/12). Those actions now record their entity in `entidad_tipo` / `entidad_id` and leave `item_id`
NULL. DDL only: two nullable columns and their index. Moving the existing rows is
`python -m app.scripts.backfill_auditoria_entidad` (dry run unless `--apply --backup <new file>`; the backup holds the
rows it updates as they were and the ids of the rows it inserts, for an exact restore). The downgrade first puts
every entity id back in `item_id` (where it lived before, so nothing is lost after the backfill), then drops both
columns.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270105_auditoria_entidad"
down_revision: Union[str, None] = "20270104_ventas_fuera_todos_vendedores"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("auditoria", sa.Column("entidad_tipo", sa.String(30), nullable=True))
    op.add_column("auditoria", sa.Column("entidad_id", sa.BigInteger(), nullable=True))
    op.create_index("ix_auditoria_entidad", "auditoria", ["entidad_tipo", "entidad_id"])


def downgrade() -> None:
    op.execute("UPDATE auditoria SET item_id = entidad_id WHERE entidad_id IS NOT NULL AND item_id IS NULL")
    op.drop_index("ix_auditoria_entidad", table_name="auditoria")
    op.drop_column("auditoria", "entidad_id")
    op.drop_column("auditoria", "entidad_tipo")
