"""A WhatsApp chat's day keeps its class and its closing mark as two rows.

Owner (2026-12-30): "Listo" / "Contactado por mail" must always be available, also on a chat already classified that
day in Mi día. `crm_clasificaciones` allowed one row per chat and day, so one of the two had to be refused. Now there is
at most one class and at most one mark, each with its own partial unique index. No stored row changes, and the rows that
kept the old rule keep the new ones. The downgrade deletes the mark where the day also has a class (one row fits; the
class counts in the seller's day, the mark is in the audit).

Rolling back: the code before this one reads a chat's day as one row and fails on a chat that has both, so going back
to it needs this downgrade too, run right after the old code is in place.

Revision ID: 20270226_chat_mark_and_class
Revises: 20270222_cancelled_parcel_marks
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270226_chat_mark_and_class"
down_revision: Union[str, None] = "20270222_cancelled_parcel_marks"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "crm_clasificaciones"
OLD = "uq_crm_clasificaciones_chat_fecha"
MARKS = "('no_correspondia', 'contactado_mail')"
INDEXES = {
    "uq_crm_clasificaciones_chat_fecha_clase": f"tipo NOT IN {MARKS}",
    "uq_crm_clasificaciones_chat_fecha_cierre": f"tipo IN {MARKS}",
}


def upgrade() -> None:
    for name, where in INDEXES.items():
        op.create_index(name, TABLE, ["whatsapp_chat_id", "fecha"], unique=True, postgresql_where=sa.text(where))
    op.drop_constraint(OLD, TABLE, type_="unique")


def downgrade() -> None:
    op.execute(
        f"DELETE FROM {TABLE} mark USING {TABLE} class WHERE mark.tipo IN {MARKS} AND class.tipo NOT IN {MARKS} "
        "AND class.whatsapp_chat_id = mark.whatsapp_chat_id AND class.fecha = mark.fecha"
    )
    op.create_unique_constraint(OLD, TABLE, ["whatsapp_chat_id", "fecha"])
    for name in INDEXES:
        op.drop_index(name, table_name=TABLE)
