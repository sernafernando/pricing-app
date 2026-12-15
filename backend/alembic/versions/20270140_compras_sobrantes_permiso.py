"""compras: pedido_compra_sobrantes + permiso administracion.actualizar_oc_controlada

Revision ID: 20270140_compras_sobrantes_permiso
Revises: 20270139_etiquetas_lotes_impresion
Create Date: 2026-12-15

Owner rule (Compras, 15/12), "Actualizar OC" revision 2:
- ``pedido_compra_sobrantes``: one row per OC line with the units received above what the OC now asks for (GBP
  lowered or deleted a line that already had receipts). Receipts stay linked; the deposit balance never goes negative.
- Permission ``administracion.actualizar_oc_controlada``: refreshing an OC of a controlled/processed pedido, and
  editing or deleting sobrantes. Seeded for ADMIN only (owner); SUPERADMIN passes every permission check anyway.

Downgrade REFUSES while any sobrante row exists: dropping the table would lose which received units are excess.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270140_compras_sobrantes_permiso"
down_revision: Union[str, None] = "20270139_etiquetas_lotes_impresion"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_PERMISO: dict = {
    "codigo": "administracion.actualizar_oc_controlada",
    "nombre": "Actualizar OC controlada y gestionar sobrantes",
    "descripcion": (
        "Permite usar Actualizar OC en pedidos ya controlados o procesados (solo suma unidades; si GBP baja una "
        "línea por debajo de lo recibido, el exceso queda como sobrante) y editar o borrar sobrantes."
    ),
    "categoria": "administracion_sector",
    "orden": 177,
    "es_critico": True,
}


def upgrade() -> None:
    op.create_table(
        "pedido_compra_sobrantes",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("oc_comp_id", sa.Integer(), nullable=False),
        sa.Column("oc_bra_id", sa.Integer(), nullable=False),
        sa.Column("oc_poh_id", sa.BigInteger(), nullable=False),
        sa.Column("pod_id", sa.BigInteger(), nullable=False),
        sa.Column("item_id", sa.Integer(), nullable=True),
        sa.Column("cantidad", sa.Numeric(18, 6), nullable=False),
        sa.Column("usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("cantidad > 0", name="ck_pcs_cantidad_positiva"),
        sa.UniqueConstraint("oc_comp_id", "oc_bra_id", "oc_poh_id", "pod_id", name="uq_pcs_linea"),
    )
    op.create_index("ix_pedido_compra_sobrantes_usuario_id", "pedido_compra_sobrantes", ["usuario_id"])

    conn = op.get_bind()
    conn.execute(
        sa.text(
            """
            INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico)
            VALUES (:codigo, :nombre, :descripcion, :categoria, :orden, :es_critico)
            ON CONFLICT (codigo) DO NOTHING
            """
        ),
        _PERMISO,
    )
    conn.execute(
        sa.text(
            """
            INSERT INTO roles_permisos_base (rol_id, permiso_id)
            SELECT r.id, p.id FROM roles r, permisos p
            WHERE p.codigo = :codigo AND r.codigo = 'ADMIN'
            ON CONFLICT DO NOTHING
            """
        ),
        {"codigo": _PERMISO["codigo"]},
    )


def downgrade() -> None:
    conn = op.get_bind()
    filas = conn.execute(sa.text("SELECT count(*) FROM pedido_compra_sobrantes")).scalar()
    if filas:
        raise RuntimeError(
            f"pedido_compra_sobrantes has {filas} row(s): downgrading would drop which received units are excess. "
            "Back the table up (pg_dump -t pedido_compra_sobrantes) and empty it deliberately before downgrading."
        )
    for tabla in ("roles_permisos_base", "usuarios_permisos_override"):
        conn.execute(
            sa.text(f"DELETE FROM {tabla} WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)"),
            {"codigo": _PERMISO["codigo"]},
        )
    conn.execute(sa.text("DELETE FROM permisos WHERE codigo = :codigo"), {"codigo": _PERMISO["codigo"]})
    op.drop_index("ix_pedido_compra_sobrantes_usuario_id", table_name="pedido_compra_sobrantes")
    op.drop_table("pedido_compra_sobrantes")
