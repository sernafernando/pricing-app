"""costo SI: the start step records where its cost came from

Revision ID: 20261130_costo_si_inicio_fuente
Revises: 20261130_catalog_competition_source
Create Date: 2026-11-30

L58: the start cost is the list row in force, the last pre-start purchase invoice, or the first list cost after the
start. `costo_si_pasos.inicio_fuente` ('lista' | 'factura' | 'lista_posterior') and `inicio_ref` (that row's iclh_id
or the invoice's ct_transaction) say which, on the start step only. Both are nullable: rows stored before this
migration, and every other step, keep NULL; the next recompute fills the start step in place, which does not count as
a change (no backup, no follow-up). The downgrade drops both columns.
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261130_costo_si_inicio_fuente"
down_revision: Union[str, None] = "20261130_catalog_competition_source"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("costo_si_pasos", sa.Column("inicio_fuente", sa.String(16), nullable=True))
    op.add_column("costo_si_pasos", sa.Column("inicio_ref", sa.BigInteger(), nullable=True))


def downgrade() -> None:
    op.drop_column("costo_si_pasos", "inicio_ref")
    op.drop_column("costo_si_pasos", "inicio_fuente")
