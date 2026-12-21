"""Seller coupon campaigns: their store, and the finished October/November 2026 campaigns.

Revision ID: 20270164_ml_coupon_campaigns_tienda
Revises: 20270163_permisos_propios_modulos
Create Date: 2026-12-21

- `ml_coupon_campaigns.tienda` (nullable): the store the campaign runs in (`ml_tiendas_oficiales.nombre`). ML's campaign
  API has no store field, so it is recorded here: the four live December 2026 campaigns are TP-Link's.
- Seeds the finished October and November 2026 campaigns exactly as the owner copied them from ML's seller-coupon
  screen (21/12/2026). ML's API lists only live campaigns and cannot return a finished one without its id, so they get
  a negative `campaign_id` and a `SEED-…` `ml_id` (never one of ML's), `status = finished`, no budget figures and no
  `body`. ML's screen shows a campaign's first day one day early (API 03/12 vs screen 02/12; the first coupon sales are
  on 10/10, 04/11 and 03/12), so each start is the screen's day + 1 at 00:00 Buenos Aires; each end is 23:59:59.
- The seed needs the seller (the one of the campaigns the worker already synced) and both stores in
  `ml_tiendas_oficiales` (TP-Link by its `tplink` clave, Gauss by its store id); without them (a test or dev database)
  it seeds nothing. Existing rows are never changed
  except the four December `tienda` values.
The downgrade deletes the seeded rows and drops the column.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270164_ml_coupon_campaigns_tienda"
down_revision: Union[str, None] = "20270163_permisos_propios_modulos"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TP = "tp"
GAUSS = "gauss"
GAUSS_STORE_ID = 57997
DECEMBER_TP = (1996291, 1996251, 1996242, 1996224)

OCT_START, OCT_END = "2026-10-10T03:00:00+00:00", "2026-11-01T02:59:59+00:00"
NOV_START, NOV_END = "2026-11-04T03:00:00+00:00", "2026-12-01T02:59:59+00:00"

# (campaign_id, store, name, %, min purchase, cap, start, finish) as ML's screen shows them.
SEED = (
    (-202611001, TP, "TO TP-LINK FOL", 15, 1, 30000, NOV_START, NOV_END),
    (-202611002, TP, "TO TP-LINK FOLL", 12, 45000, 24000, NOV_START, NOV_END),
    (-202611003, TP, "Carritos abandonados", 12, 164889, 24000, NOV_START, NOV_END),
    (-202611004, TP, "Recompra", 10, 20000, 30000, NOV_START, NOV_END),
    (-202610001, TP, "TO TP-LINK NEW", 15, 1, 50000, OCT_START, OCT_END),
    (-202610002, TP, "Carritos abandonados", 12, 200000, 50000, OCT_START, OCT_END),
    (-202610003, GAUSS, "Recompra", 5, 10000, 6000, OCT_START, OCT_END),
    (-202610004, GAUSS, "Carritos abandonados", 5, 20000, 8000, "2026-10-22T03:00:00+00:00", OCT_END),
    (-202610005, GAUSS, "CARRITO", 5, 20000, 20000, OCT_START, OCT_END),
    (-202610006, GAUSS, "Carritos abandonados", 5, 20000, 8000, "2026-10-21T03:00:00+00:00", OCT_END),
)


def upgrade() -> None:
    op.add_column("ml_coupon_campaigns", sa.Column("tienda", sa.String(length=100), nullable=True))
    conn = op.get_bind()
    tp = conn.execute(
        sa.text("SELECT nombre FROM ml_tiendas_oficiales WHERE clave = 'tplink' ORDER BY orden, store_id LIMIT 1")
    ).scalar()
    gauss = conn.execute(
        sa.text("SELECT nombre FROM ml_tiendas_oficiales WHERE store_id = :id"), {"id": GAUSS_STORE_ID}
    ).scalar()
    if tp:
        conn.execute(
            sa.text("UPDATE ml_coupon_campaigns SET tienda = :t WHERE campaign_id IN :ids").bindparams(
                sa.bindparam("ids", expanding=True)
            ),
            {"t": tp, "ids": list(DECEMBER_TP)},
        )
    seller = conn.execute(sa.text("SELECT seller_id FROM ml_coupon_campaigns ORDER BY campaign_id LIMIT 1")).scalar()
    if not (tp and gauss and seller):
        return
    names = {TP: tp, GAUSS: gauss}
    for number, store, name, pct, minimum, cap, start, finish in SEED:
        conn.execute(
            sa.text(
                "INSERT INTO ml_coupon_campaigns (campaign_id, ml_id, seller_id, name, status, sub_type, percentage,"
                " max_discount, min_purchase_amount, start_date, finish_date, tienda, synced_at)"
                " VALUES (:id, :ml_id, :seller, :name, 'finished', 'FIXED_PERCENTAGE', :pct, :cap, :min,"
                " CAST(:start AS timestamptz), CAST(:finish AS timestamptz), :tienda, now())"
                " ON CONFLICT (campaign_id) DO NOTHING"
            ),
            {
                "id": number,
                "ml_id": f"SEED-{abs(number)}",
                "seller": int(seller),
                "name": name,
                "pct": pct,
                "cap": cap,
                "min": minimum,
                "start": start,
                "finish": finish,
                "tienda": names[store],
            },
        )


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM ml_coupon_campaigns WHERE ml_id LIKE 'SEED-%'"))
    op.drop_column("ml_coupon_campaigns", "tienda")
