"""Nubimetrics: answers cache, calls log + `nubimetrics.ver` permission

Revision ID: 20270107_nubimetrics
Revises: 20270106_menu_personal
Create Date: 2026-12-09

handoffs/nubimetrics-plan.md PR1 (owner L1-L3, 09/12): market data from Nubimetrics' MCP with the company's key.
`nubimetrics_cache` keeps each tool answer (tool + arguments) until its TTL ends, so the same search never costs the
quota twice (`vence_en` indexed for purging); `nubimetrics_llamadas` records every call sent, failed ones too,
and the daily budget counts them (`en` indexed). New permission
`nubimetrics.ver` (category `nubimetrics`), granted to ADMIN only; who else gets it is the owner's call.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20270107_nubimetrics"
down_revision: Union[str, None] = "20270106_menu_personal"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERMISO = {
    "codigo": "nubimetrics.ver",
    "nombre": "Ver datos de mercado (Nubimetrics)",
    "descripcion": (
        "Ver cuánto vende el mercado de MercadoLibre cada producto, incluso los que no vendemos: unidades por "
        "publicación y por modelo, precios y vendedores, según Nubimetrics (cifras aproximadas)."
    ),
    "categoria": "nubimetrics",
    "orden": 95,
}

_INSERT_PERMISO = sa.text("""
    INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
    VALUES (:codigo, :nombre, :descripcion, :categoria, :orden, false, NOW())
    ON CONFLICT (codigo) DO NOTHING
""")

_INSERT_ROL_PERMISO = sa.text("""
    INSERT INTO roles_permisos_base (rol_id, permiso_id)
    SELECT r.id, p.id FROM roles r CROSS JOIN permisos p
    WHERE r.codigo = 'ADMIN' AND p.codigo = :codigo
    ON CONFLICT DO NOTHING
""")

_DELETES = [
    "DELETE FROM roles_permisos_base WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM usuarios_permisos_override WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM permisos WHERE codigo = :codigo",
]


def upgrade() -> None:
    op.create_table(
        "nubimetrics_cache",
        sa.Column("clave", sa.Text(), primary_key=True),
        sa.Column("tool", sa.Text(), nullable=False),
        sa.Column("argumentos", postgresql.JSONB(), nullable=False),
        sa.Column("respuesta", postgresql.JSONB(), nullable=False),
        sa.Column("obtenido_en", sa.DateTime(timezone=True), nullable=False),
        sa.Column("vence_en", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_nubimetrics_cache_vence_en", "nubimetrics_cache", ["vence_en"])
    op.create_table(
        "nubimetrics_llamadas",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("tool", sa.Text(), nullable=False),
        sa.Column("en", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_nubimetrics_llamadas_en", "nubimetrics_llamadas", ["en"])
    conn = op.get_bind()
    conn.execute(_INSERT_PERMISO, PERMISO)
    conn.execute(_INSERT_ROL_PERMISO, {"codigo": PERMISO["codigo"]})


def downgrade() -> None:
    conn = op.get_bind()
    for sql in _DELETES:
        conn.execute(sa.text(sql), {"codigo": PERMISO["codigo"]})
    op.drop_index("ix_nubimetrics_llamadas_en", table_name="nubimetrics_llamadas")
    op.drop_table("nubimetrics_llamadas")
    op.drop_index("ix_nubimetrics_cache_vence_en", table_name="nubimetrics_cache")
    op.drop_table("nubimetrics_cache")
