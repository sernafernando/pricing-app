"""Seller coupon campaigns: ML's count of the finished October/November 2026 campaigns.

Revision ID: 20270177_ml_coupon_seed_used
Revises: 20270176_tn_pedidos_gbp
Create Date: 2026-12-22

`20270164_ml_coupon_campaigns_tienda` loaded these ten campaigns by hand with no ML figure, so a sale several of them
match always went to the oldest one. This stores the "Cantidad de ventas" of ML's seller-coupon screen, as the owner
copied it on 21/12/2026, in `used_coupons`: the figure that decides those sales (`ml_coupon_campaigns/attribution`).
ML's screen shows "-" for a campaign nobody used: stored as 0, as ML's API reports the December one the screen shows
the same way.

Only the seeded rows (their negative `campaign_id` and their `SEED-…` `ml_id`) and only where the figure is NULL; the
campaigns the worker syncs from ML are never touched. The downgrade clears only a row that still holds our value.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270177_ml_coupon_seed_used"
down_revision: Union[str, None] = "20270176_tn_pedidos_gbp"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# campaign_id -> "Cantidad de ventas" of ML's screen.
USED = {
    -202610001: 164,  # TP-Link, TO TP-LINK NEW 15 %
    -202610002: 0,  # TP-Link, Carritos abandonados 12 % ("-")
    -202610003: 17,  # Gauss, Recompra 5 %
    -202610004: 97,  # Gauss, Carritos abandonados 5 %, 21-31/10 on the screen
    -202610005: 756,  # Gauss, CARRITO 5 %
    -202610006: 4,  # Gauss, Carritos abandonados 5 %, 20-31/10 on the screen
    -202611001: 474,  # TP-Link, TO TP-LINK FOL 15 %
    -202611002: 41,  # TP-Link, TO TP-LINK FOLL 12 %
    -202611003: 0,  # TP-Link, Carritos abandonados 12 % ("-")
    -202611004: 1,  # TP-Link, Recompra 10 %
}


def _run(statement: str) -> None:
    conn = op.get_bind()
    for number, used in USED.items():
        conn.execute(sa.text(statement), {"id": number, "ml_id": f"SEED-{abs(number)}", "used": used})


def upgrade() -> None:
    _run(
        "UPDATE ml_coupon_campaigns SET used_coupons = :used"
        " WHERE campaign_id = :id AND ml_id = :ml_id AND used_coupons IS NULL"
    )


def downgrade() -> None:
    _run(
        "UPDATE ml_coupon_campaigns SET used_coupons = NULL"
        " WHERE campaign_id = :id AND ml_id = :ml_id AND used_coupons = :used"
    )
