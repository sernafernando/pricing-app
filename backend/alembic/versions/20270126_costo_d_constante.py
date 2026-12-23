"""Costo D as a dated pricing constant (owner 11/12): `pricing_constants.costo_d_porcentaje`, in % like varios, one value
per version (fecha_desde / fecha_hasta). Every existing version gets 6.5 (the hardcoded x 1.065), so nothing changes
until the owner loads a new value in the admin panel.

Also, for the recomputation a changed % queues (`app.services.costo_d_recalculo`):
- `costo_d_dirty`: the products whose stored ventas fuera ML / Tienda Nube metrics must be re-costed with the Costo D
  of their date, from `desde` (the earliest wins); drained by `sell.drain`, like `costo_si_dirty`;
- `costo_d_grupos_dirty`: the offset groups with a % of cost offset whose consumption is rebuilt after those
  re-costs, by the same drain, with the post-deploy script's rebuild (`recalcular_consumo_grupos.recalcular_grupo`);
- `costo_manual` on both metrics tables: a cost typed by hand on the row (`ventas.editar_costo`), which no automatic
  re-cost overwrites. Backfilled from the manual cost audit rows (`auditoria`, `venta_costo_editado`, origin
  `metrica` / `tn_metrica`).
The downgrade drops all of it.

Revision ID: 20270126_costo_d_constante
Revises: 20270125_ventas_fuera_doc_identidad (merge after the ventas fuera doc identidad PR)
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270126_costo_d_constante"
down_revision: Union[str, None] = "20270125_ventas_fuera_doc_identidad"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# The metrics tables and the `auditoria` origin of a manual cost typed on their rows.
_MANUALES = (("ventas_fuera_ml_metricas", "metrica"), ("ventas_tienda_nube_metricas", "tn_metrica"))


def upgrade() -> None:
    op.add_column(
        "pricing_constants",
        sa.Column("costo_d_porcentaje", sa.Numeric(5, 2), nullable=False, server_default="6.5"),
    )
    op.create_table(
        "costo_d_dirty",
        sa.Column("item_id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("desde", sa.Date(), nullable=False),
        sa.Column("enqueued_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("last_error", sa.Text(), nullable=True),
    )
    op.create_table(
        "costo_d_grupos_dirty",
        sa.Column("grupo_id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("enqueued_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("last_error", sa.Text(), nullable=True),
    )
    for tabla, origen in _MANUALES:
        op.add_column(tabla, sa.Column("costo_manual", sa.Boolean(), nullable=False, server_default=sa.false()))
        # The enum is stored by name (`native_enum=False`); both spellings, to be safe.
        op.execute(
            f"""
            UPDATE {tabla} m SET costo_manual = true
            WHERE EXISTS (
                SELECT 1 FROM auditoria a
                WHERE a.tipo_accion IN ('VENTA_COSTO_EDITADO', 'venta_costo_editado')
                  AND lower(a.valores_nuevos -> 'venta' ->> 'origen') = '{origen}'
                  AND a.valores_nuevos -> 'venta' ->> 'it_transaction' ~ '^[0-9]+$'
                  AND (a.valores_nuevos -> 'venta' ->> 'it_transaction')::bigint = m.it_transaction
            )
            """
        )


def downgrade() -> None:
    for tabla, _origen in _MANUALES:
        op.drop_column(tabla, "costo_manual")
    op.drop_table("costo_d_grupos_dirty")
    op.drop_table("costo_d_dirty")
    op.drop_column("pricing_constants", "costo_d_porcentaje")
