"""Cargador de clientes PR1: `odoo_clientes`, the customer record Pricing owns and its map to the GBP and Odoo ids
(handoffs/cargador-clientes-tarea.md S5, S7).

- `pricing_cust_id` (PK): the GBP cust_id for every customer GBP knows; Pricing mints its own ids from 10,000,000
  up (identity) for customers GBP does not have. The real max GBP id was 427,773 on 15/12.
- `gbp_cust_id` / `odoo_partner_id`: unique, nullable. A GBP id inside the own range is refused (CHECK), never
  stored next to a minted one.
- `documento`: required, digits only, indexed, NOT unique (GBP has customers that share a document).
- `odoo_estado` pendiente/creado + attempts, next try and last error: the pending-to-Odoo retry (S7). "creado"
  always has its `odoo_partner_id` (CHECK).

New table only; the downgrade drops it. Nothing is loaded here (the backfill is PR4, with a dry-run first).

Revision ID: 20270141_odoo_clientes
Revises: 20270140_compras_sobrantes_permiso
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270141_odoo_clientes"
down_revision: Union[str, None] = "20270140_compras_sobrantes_permiso"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLA = "odoo_clientes"
# First id Pricing mints itself. Keep in step with app.models.odoo_cliente.RANGO_PROPIO_DESDE (a test checks it).
RANGO_PROPIO_DESDE = 10_000_000
IX_DOCUMENTO = "ix_odoo_clientes_documento"
IX_PENDIENTES = "ix_odoo_clientes_odoo_pendientes"


def upgrade() -> None:
    op.create_table(
        TABLA,
        sa.Column("pricing_cust_id", sa.Integer(), sa.Identity(start=RANGO_PROPIO_DESDE), primary_key=True),
        sa.Column("gbp_cust_id", sa.Integer(), nullable=True),
        sa.Column("odoo_partner_id", sa.Integer(), nullable=True),
        sa.Column("nombre", sa.String(500), nullable=False),
        sa.Column("documento_tipo", sa.String(4), nullable=False),
        sa.Column("documento", sa.String(20), nullable=False),
        sa.Column("email", sa.String(255), nullable=True),
        sa.Column("telefono", sa.String(100), nullable=True),
        sa.Column("direccion", sa.String(500), nullable=True),
        sa.Column("localidad", sa.String(255), nullable=True),
        sa.Column("codigo_postal", sa.String(20), nullable=True),
        sa.Column("provincia", sa.String(100), nullable=True),
        sa.Column("condicion_fiscal", sa.String(30), nullable=True),
        sa.Column("odoo_estado", sa.String(10), nullable=False, server_default="pendiente"),
        sa.Column("odoo_intentos", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("odoo_proximo_intento_el", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("odoo_ultimo_error", sa.String(300), nullable=True),
        sa.Column("origen", sa.String(10), nullable=False),
        sa.Column(
            "creado_por_usuario_id",
            sa.Integer(),
            sa.ForeignKey("usuarios.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("creado_el", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("actualizado_el", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("gbp_cust_id", name="odoo_clientes_gbp_cust_id_key"),
        sa.UniqueConstraint("odoo_partner_id", name="odoo_clientes_odoo_partner_id_key"),
        sa.CheckConstraint(
            f"gbp_cust_id IS NULL OR (gbp_cust_id > 0 AND gbp_cust_id < {RANGO_PROPIO_DESDE})",
            name="ck_odoo_clientes_gbp_fuera_rango_propio",
        ),
        sa.CheckConstraint("documento ~ '^[0-9]+$'", name="ck_odoo_clientes_documento_digitos"),
        sa.CheckConstraint("documento_tipo IN ('DNI', 'CUIT', 'CUIL')", name="ck_odoo_clientes_documento_tipo"),
        sa.CheckConstraint("origen IN ('alta', 'backfill')", name="ck_odoo_clientes_origen"),
        sa.CheckConstraint(
            "(odoo_estado = 'pendiente' AND odoo_partner_id IS NULL) "
            "OR (odoo_estado = 'creado' AND odoo_partner_id IS NOT NULL)",
            name="ck_odoo_clientes_odoo_estado",
        ),
    )
    op.create_index(IX_DOCUMENTO, TABLA, ["documento"])
    op.create_index(
        IX_PENDIENTES,
        TABLA,
        ["odoo_proximo_intento_el"],
        postgresql_where=sa.text("odoo_estado = 'pendiente'"),
    )


def downgrade() -> None:
    op.drop_index(IX_PENDIENTES, table_name=TABLA)
    op.drop_index(IX_DOCUMENTO, table_name=TABLA)
    op.drop_table(TABLA)
