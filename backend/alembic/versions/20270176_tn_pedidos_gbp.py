"""tn_pedidos_gbp: Pricing creates each Tienda Nube order in GBP, behind a switch that starts OFF

Revision ID: 20270176_tn_pedidos_gbp
Revises: 20270175_ml_publicar_padron
Create Date: 2026-12-22

Owner 22/12: "ponele un switch al p3". New tables, nothing existing is rewritten:
- `tn_pedidos_gbp_config`: one row (id 1) with the switch, OFF, no per-order allowlist and no "send from" date.
  `tn_pedidos_gbp_config_historial`: who changed it, when, before and after.
- `tn_order_gbp_envio`: one row per TN order Pricing sent (or is sending) to GBP: the claim that keeps an order from
  being created twice. States: sending | created | uncertain | failed | gbp_exists.
- Permission `tienda_nube.enviar_pedidos_gbp` (turn the switch and edit its allowlist), granted to ADMIN only;
  SUPERADMIN has it implicitly.
- `gbp_ws_vendedores.canal`: the TN channel's WS user is one more row of the GBP WS panel (`canal = 'tiendanube'`,
  its `sm_id` is the channel's seller). The seller stays unique among seller rows (canal NULL) and each channel has
  one row, so the old `sm_id` unique constraint becomes two partial unique indexes.

The downgrade drops the new tables and the permission (with its grants), deletes the channel rows of the WS panel and
restores the unique seller.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20270176_tn_pedidos_gbp"
down_revision: Union[str, None] = "20270175_ml_publicar_padron"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CONFIG = "tn_pedidos_gbp_config"
HISTORIAL = "tn_pedidos_gbp_config_historial"
ENVIO = "tn_order_gbp_envio"
WS = "gbp_ws_vendedores"
STATES = ("sending", "created", "uncertain", "failed", "gbp_exists")
CANALES = ("tiendanube",)

PERMISO = {
    "codigo": "tienda_nube.enviar_pedidos_gbp",
    "nombre": "Enviar pedidos de Tienda Nube a GBP",
    "descripcion": "Prender o apagar el envío de pedidos de Tienda Nube a GBP y elegir qué pedidos se mandan",
    "categoria": "tienda_nube",
    "orden": 90,
    "es_critico": True,
}
ROLES = ("ADMIN",)

_INSERT_PERMISO = sa.text("""
    INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
    VALUES (:codigo, :nombre, :descripcion, :categoria, :orden, :es_critico, NOW())
    ON CONFLICT (codigo) DO NOTHING
""")
_INSERT_ROL_PERMISO = sa.text("""
    INSERT INTO roles_permisos_base (rol_id, permiso_id)
    SELECT r.id, p.id FROM roles r CROSS JOIN permisos p
    WHERE r.codigo = :rol AND p.codigo = :codigo
    ON CONFLICT DO NOTHING
""")
_DELETES = [
    "DELETE FROM roles_permisos_base WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM usuarios_permisos_override WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM permisos WHERE codigo = :codigo",
]


def _lista(valores: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in valores)


def upgrade() -> None:
    op.create_table(
        CONFIG,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("only_orders", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("send_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_by_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
    )
    op.execute(f"INSERT INTO {CONFIG} (id, enabled) VALUES (1, false)")
    op.create_table(
        HISTORIAL,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("cambiado_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("antes", postgresql.JSONB(), nullable=False),
        sa.Column("despues", postgresql.JSONB(), nullable=False),
    )
    op.create_table(
        ENVIO,
        sa.Column("tn_order_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("soh_id", sa.BigInteger(), nullable=True),
        sa.Column("ssos_id", sa.Integer(), nullable=True),
        sa.Column("annotation_done", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_v5", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("follow_up_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("follow_up_next_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(f"state IN ({_lista(STATES)})", name="ck_tn_order_gbp_envio_state"),
    )
    op.create_index("ix_tn_order_gbp_envio_state", ENVIO, ["state"])

    op.add_column(WS, sa.Column("canal", sa.String(32), nullable=True))
    op.create_check_constraint("ck_gbp_ws_vendedores_canal", WS, f"canal IS NULL OR canal IN ({_lista(CANALES)})")
    op.drop_constraint("gbp_ws_vendedores_sm_id_key", WS, type_="unique")
    op.create_index(
        "ux_gbp_ws_vendedores_sm_id_vendedor", WS, ["sm_id"], unique=True, postgresql_where=sa.text("canal IS NULL")
    )
    op.create_index(
        "ux_gbp_ws_vendedores_canal", WS, ["canal"], unique=True, postgresql_where=sa.text("canal IS NOT NULL")
    )

    conn = op.get_bind()
    conn.execute(_INSERT_PERMISO, PERMISO)
    for rol in ROLES:
        conn.execute(_INSERT_ROL_PERMISO, {"rol": rol, "codigo": PERMISO["codigo"]})

    # Owner 22/12: CUIT buyers are created from ARCA now. The shadow rebuilds a row only when its TN order changed
    # after it was built, so the CUIT orders it left in review are marked one second older to be built again.
    # `tn_order_gbp` is derived data the shadow rebuilds; nothing else changes. Not undone by the downgrade.
    conn.execute(
        sa.text(
            "UPDATE tn_order_gbp SET tn_updated_at_seen = tn_updated_at_seen - interval '1 second' "
            "WHERE review_reasons @> '[\"customer_cuit_unverified\"]'::jsonb"
        )
    )


def downgrade() -> None:
    conn = op.get_bind()
    for statement in _DELETES:
        conn.execute(sa.text(statement), {"codigo": PERMISO["codigo"]})

    op.execute(f"DELETE FROM {WS} WHERE canal IS NOT NULL")
    op.drop_index("ux_gbp_ws_vendedores_canal", table_name=WS)
    op.drop_index("ux_gbp_ws_vendedores_sm_id_vendedor", table_name=WS)
    op.create_unique_constraint("gbp_ws_vendedores_sm_id_key", WS, ["sm_id"])
    op.drop_constraint("ck_gbp_ws_vendedores_canal", WS, type_="check")
    op.drop_column(WS, "canal")

    op.drop_index("ix_tn_order_gbp_envio_state", table_name=ENVIO)
    op.drop_table(ENVIO)
    op.drop_table(HISTORIAL)
    op.drop_table(CONFIG)
