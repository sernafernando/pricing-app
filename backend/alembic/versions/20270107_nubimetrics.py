"""Nubimetrics: answers cache, request budget + `nubimetrics.ver` / `nubimetrics.config` permissions

Revision ID: 20270107_nubimetrics
Revises: 20270106_menu_personal
Create Date: 2026-12-09

handoffs/nubimetrics-plan.md PR1 (owner L1-L4, 09/12): market data from Nubimetrics' MCP with the company's key.
`nubimetrics_cache` keeps each tool answer (tool + arguments) until its TTL ends, so the same search never costs the
quota twice (`vence_en` indexed for purging). `nubimetrics_cupo` counts the requests sent per Argentina day and hour
(taken with a conditional UPDATE, so concurrent requests cannot pass the budget) and the failed calls per day.
Permissions `nubimetrics.ver` and `nubimetrics.config` (the on/off switch, the budgets and the usage), granted to
ADMIN only; who else gets them is the owner's call. The switch and the budgets (100 a day, 15 an hour) are seeded in
`configuracion`, editable without a deploy.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20270107_nubimetrics"
down_revision: Union[str, None] = "20270106_menu_personal"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERMISO_CONFIG = {
    "codigo": "nubimetrics.config",
    "nombre": "Configurar Nubimetrics",
    "descripcion": (
        "Prender o apagar la integración con Nubimetrics sin deploy, fijar cuántos pedidos por día y por hora puede "
        "hacer y ver cuántos hizo cada día."
    ),
    "categoria": "nubimetrics",
    "orden": 96,
}

# The switch and the budgets, editable by an admin without a deploy (owner L4/L7, 09-12: 100 a day, 15 an hour so
# the calls spread through the day; Nubimetrics does not publish its limits and would cut the account).
CONFIGURACION = [
    ("nubimetrics_activo", "true", "Nubimetrics: se consulta (true) o está apagado (false)"),
    ("nubimetrics_llamadas_por_dia", "100", "Nubimetrics: pedidos por día como máximo"),
    ("nubimetrics_llamadas_por_hora", "15", "Nubimetrics: pedidos por hora como máximo"),
    ("nubimetrics_motivo_apagado", "", "Nubimetrics: por qué se apagó solo"),
    ("nubimetrics_limite_aprendido", "", "Nubimetrics: el límite que informó al rechazar (N/hour o N/minute)"),
]

_INSERT_CONFIGURACION = sa.text("""
    INSERT INTO configuracion (clave, valor, descripcion, tipo)
    VALUES (:clave, :valor, :descripcion, 'string')
    ON CONFLICT (clave) DO NOTHING
""")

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
        "nubimetrics_cupo",
        sa.Column("periodo", sa.Text(), primary_key=True),
        sa.Column("usadas", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("fallidas", sa.Integer(), nullable=False, server_default="0"),
    )
    conn = op.get_bind()
    for permiso in (PERMISO, PERMISO_CONFIG):
        conn.execute(_INSERT_PERMISO, permiso)
        conn.execute(_INSERT_ROL_PERMISO, {"codigo": permiso["codigo"]})
    for clave, valor, descripcion in CONFIGURACION:
        conn.execute(_INSERT_CONFIGURACION, {"clave": clave, "valor": valor, "descripcion": descripcion})


def downgrade() -> None:
    conn = op.get_bind()
    for permiso in (PERMISO, PERMISO_CONFIG):
        for sql in _DELETES:
            conn.execute(sa.text(sql), {"codigo": permiso["codigo"]})
    for clave, _valor, _descripcion in CONFIGURACION:
        conn.execute(sa.text("DELETE FROM configuracion WHERE clave = :clave"), {"clave": clave})
    op.drop_table("nubimetrics_cupo")
    op.drop_index("ix_nubimetrics_cache_vence_en", table_name="nubimetrics_cache")
    op.drop_table("nubimetrics_cache")
