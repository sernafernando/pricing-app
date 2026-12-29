"""sell_in_bonos_marca: a per-unit invoice bonus may have no amount of its own

Revision ID: 20270220_sell_in_invoice_item_amounts
Revises: 20270213_serials_from_gbp
Create Date: 2026-12-29

Owner, 2026-12-29: a per-unit invoice line asks for no amount ("Resto de la factura"); each product, or group of
products, carries its own, and a product left empty gets no discount. Such a bonus stores `monto_unit` NULL.

Only `ck_sell_in_bonos_marca_monto_segun_tipo` changes: NULL is allowed on `alcance = 'factura'` with
`tipo = 'por_unidad'`, nowhere else. No row is touched: every stored bonus keeps its amount.

DOWNGRADE refuses (nothing changed) while a bonus has no amount: the version before cannot store it, and any amount put
in its place would pay the products left empty.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "20270220_sell_in_invoice_item_amounts"
down_revision: Union[str, None] = "20270213_serials_from_gbp"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "sell_in_bonos_marca"
_CHECK = "ck_sell_in_bonos_marca_monto_segun_tipo"
_OTHER_KINDS = (
    "OR (tipo = 'porcentaje' AND porcentaje IS NOT NULL AND porcentaje > 0 AND porcentaje <= 100 "
    "AND monto_unit IS NULL) OR (tipo = 'monto_total' AND monto_unit IS NULL AND porcentaje IS NULL)"
)
AFTER = (
    "(tipo = 'por_unidad' AND porcentaje IS NULL "
    "AND ((monto_unit IS NOT NULL AND monto_unit > 0) OR (monto_unit IS NULL AND alcance = 'factura'))) " + _OTHER_KINDS
)
BEFORE = "(tipo = 'por_unidad' AND monto_unit IS NOT NULL AND monto_unit > 0 AND porcentaje IS NULL) " + _OTHER_KINDS

_GUARD = f"""
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM {_TABLE} WHERE tipo = 'por_unidad' AND monto_unit IS NULL) THEN
    RAISE EXCEPTION 'There are per-unit invoice bonuses with no amount of their own: the version before cannot store them';
  END IF;
END $$
"""


def _replace_check(condition: str) -> None:
    op.execute(f"ALTER TABLE {_TABLE} DROP CONSTRAINT IF EXISTS {_CHECK}")
    op.execute(f"ALTER TABLE {_TABLE} ADD CONSTRAINT {_CHECK} CHECK ({condition})")


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    _replace_check(AFTER)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"LOCK TABLE {_TABLE} IN ACCESS EXCLUSIVE MODE")
    op.execute(_GUARD)
    _replace_check(BEFORE)
