"""serial_units.gbp_is_id and sale_units.returned: units GBP has, and units a customer gave back

Revision ID: 20270213_serials_from_gbp
Revises: 20270212_sale_units
Create Date: 2026-12-28

`gbp_is_id`: nobody loaded that unit in Pricing. It was scanned in a sale and GBP said, live, that it was free. It is
GBP's stock, so it never counts in Pricing's (`serial_units.stock`).
`returned`: the unit went out in that sale and came back (`sale_units.give_back`). It can be sold again, and its purchase
still can't take its serial out.

Nothing uses them until the serials are turned on (`serials.since`). The downgrade refuses while there is any: the version
before would count GBP's units as its own, and would let a returned serial be taken out.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270213_serials_from_gbp"
down_revision: Union[str, None] = "20270212_sale_units"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("serial_units", sa.Column("gbp_is_id", sa.BigInteger(), nullable=True))
    op.add_column("sale_units", sa.Column("returned", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_check_constraint("ck_sale_units_returned", "sale_units", "NOT returned OR removed_at IS NOT NULL")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE serial_units, sale_units IN ACCESS EXCLUSIVE MODE")
    used = """SELECT EXISTS (SELECT 1 FROM serial_units WHERE gbp_is_id IS NOT NULL)
                  OR EXISTS (SELECT 1 FROM sale_units WHERE returned)"""
    if op.get_bind().execute(sa.text(used)).scalar():
        raise RuntimeError("There are units of GBP or returned ones: the version before can't tell them apart")
    op.drop_constraint("ck_sale_units_returned", "sale_units", type_="check")
    op.drop_column("sale_units", "returned")
    op.drop_column("serial_units", "gbp_is_id")
