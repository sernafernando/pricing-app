"""`tb_tiendanube_orders.tno_orderid` int4 -> BIGINT.

Revision ID: 20270165_tn_orders_mirror_bigint
Revises: 20270164_ml_coupon_campaigns_tienda
Create Date: 2026-12-21

Tienda Nube order ids crossed 2**31 - 1 on 2026-12-10. From then on `scripts/sync_tiendanube_orders.py` failed on
every run (NumericValueOutOfRange), so GBP's TN order mirror stopped at 2026-12-09 and new TN orders lost their link
to their GBP order. The table is small (about 1 200 rows), so the type change rewrites it under a short lock;
`lock_timeout` makes a busy table fail the deploy fast instead of queueing writers behind it. Its index is rebuilt
by Postgres with the column.

The downgrade refuses while a stored id does not fit int4: narrowing would fail half-way or lose the link.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270165_tn_orders_mirror_bigint"
down_revision: Union[str, None] = "20270164_ml_coupon_campaigns_tienda"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "tb_tiendanube_orders"
_COLUMN = "tno_orderid"
_INT4_MAX = 2_147_483_647


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.alter_column(_TABLE, _COLUMN, type_=sa.BigInteger(), existing_type=sa.Integer(), existing_nullable=True)


def downgrade() -> None:
    too_big = (
        op.get_bind()
        .execute(sa.text(f"SELECT count(*) FROM {_TABLE} WHERE {_COLUMN} > :max"), {"max": _INT4_MAX})
        .scalar_one()
    )
    if too_big:
        raise RuntimeError(
            f"{too_big} TN order id(s) in {_TABLE}.{_COLUMN} are above int4; refusing to narrow the column back"
        )
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.alter_column(_TABLE, _COLUMN, type_=sa.Integer(), existing_type=sa.BigInteger(), existing_nullable=True)
