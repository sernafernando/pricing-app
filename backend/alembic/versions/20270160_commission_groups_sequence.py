"""grupos_comision: move the id sequence past the ids loaded explicitly

Revision ID: 20270160_commission_groups_sequence
Revises: 20270159_ml_shipments_notified_at
Create Date: 2026-12-18

The 13 commission groups were loaded with explicit ids (`app/scripts/cargar_comisiones_inicial.py`), so the id
sequence never moved and creating a group failed with a duplicate key (owner 18/12, "Error al crear grupo"). The next
id becomes max(id) + 1, never lower than the sequence already is (prod ran a setval by hand). No data changes; the
downgrade has nothing to undo.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "20270160_commission_groups_sequence"
down_revision: Union[str, None] = "20270159_ml_shipments_notified_at"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# `nextval` inside GREATEST keeps a sequence already ahead of max(id) where it is (it only costs one unused id).
ADVANCE_SEQUENCE = """
SELECT setval(
    pg_get_serial_sequence('grupos_comision', 'id'),
    GREATEST(
        (SELECT COALESCE(MAX(id), 0) FROM grupos_comision) + 1,
        nextval(pg_get_serial_sequence('grupos_comision', 'id'))
    ),
    false
)
"""


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute(ADVANCE_SEQUENCE)


def downgrade() -> None:
    pass
