"""Cargador de clientes PR1: `odoo_clientes`, the customer record Pricing owns and its map to the GBP and Odoo ids
(handoffs/cargador-clientes-tarea.md S5, S7).

- `pricing_cust_id` (PK, no default): one continuous numbering (owner 15/12). While GBP exists, GBP mints the
  number and it is stored as given. `odoo_clientes_pricing_cust_id_seq` is created here but left unused: the
  cutover, the day GBP is retired, restarts it after the highest known number and turns it on
  (`app.models.odoo_cliente.activar_numeracion_propia`).
- `gbp_cust_id` / `odoo_partner_id`: unique, nullable, positive (CHECKs).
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
# Pricing's own numbering, unused until the cutover. Same name as app.models.odoo_cliente.SECUENCIA_PROPIA (tested).
SECUENCIA_PROPIA = "odoo_clientes_pricing_cust_id_seq"
IX_DOCUMENTO = "ix_odoo_clientes_documento"
IX_PENDIENTES = "ix_odoo_clientes_odoo_pendientes"


def upgrade() -> None:
    op.create_table(
        TABLA,
        sa.Column("pricing_cust_id", sa.Integer(), primary_key=True, autoincrement=False),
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
        sa.CheckConstraint("pricing_cust_id > 0", name="ck_odoo_clientes_pricing_cust_id_positivo"),
        sa.CheckConstraint("gbp_cust_id IS NULL OR gbp_cust_id > 0", name="ck_odoo_clientes_gbp_cust_id_positivo"),
        sa.CheckConstraint(
            "odoo_partner_id IS NULL OR odoo_partner_id > 0", name="ck_odoo_clientes_odoo_partner_id_positivo"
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
    # Created, never a column default: nothing mints a number until the cutover.
    op.execute(f"CREATE SEQUENCE {SECUENCIA_PROPIA} AS integer START WITH 1 OWNED BY {TABLA}.pricing_cust_id")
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
    op.execute(f"DROP SEQUENCE IF EXISTS {SECUENCIA_PROPIA}")
    op.drop_table(TABLA)
