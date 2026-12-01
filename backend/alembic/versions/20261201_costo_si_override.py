"""Costo SI override: a costo SI typed by hand in Pricing, never in GBP (owner L69-L74)

Revision ID: 20261201_costo_si_override
Revises: 20261130_catalog_competition_c2_eligible
Create Date: 2026-11-30

The migration does three things:

1. Creates `costo_si_overrides` (model `app.models.costo_si.CostoSiOverride`). It starts empty, so no costo SI and
   no sell out allocation changes until someone loads an override.
2. Creates its trigger: an insert or update (a new override, or one removed) requeues the product's costo SI from
   its day and the sell out campaigns that reach the product. The SQL is a frozen copy of
   `app.services.costo_si.overrides_sql.UPGRADE_SQL` at this revision.
3. Seeds `costo_si.override`, the permission to load or remove an override, granted to ADMIN; SUPERADMIN has every
   permission. Reading them needs `productos.ver`, like the rest of the ABM de productos.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261201_costo_si_override"
down_revision: Union[str, None] = "20261130_catalog_competition_c2_eligible"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLA = "costo_si_overrides"

# Frozen copy of `app.services.costo_si.overrides_sql.UPGRADE_SQL` / `DOWNGRADE_SQL` at this revision.
UPGRADE_SQL = [
    """
CREATE OR REPLACE FUNCTION costo_si_trg_override() RETURNS TRIGGER AS $t$
DECLARE
    desde DATE := NEW.fecha_desde;
BEGIN
    IF TG_OP = 'UPDATE' AND OLD.fecha_desde < desde THEN
        desde := OLD.fecha_desde;
    END IF;
    PERFORM costo_si_encolar(NEW.item_id, desde);
    INSERT INTO sell_out_dirty (campana_id)
    SELECT DISTINCT a.campana_id
    FROM productos_erp AS p
    CROSS JOIN LATERAL sell_out_alcance(p.item_id, p.marca, p.categoria, p.subcategoria_id) AS a
    WHERE p.item_id = NEW.item_id AND a.fecha_hasta >= desde
    ORDER BY 1
    ON CONFLICT (campana_id) DO UPDATE SET enqueued_at = now(), attempts = 0, last_error = NULL;
    IF FOUND THEN
        PERFORM pg_notify('sell_out_dirty', '');
    END IF;
    RETURN NULL;
END
$t$ LANGUAGE plpgsql
""",
    "CREATE TRIGGER costo_si_override AFTER INSERT OR UPDATE ON costo_si_overrides FOR EACH ROW "
    "EXECUTE FUNCTION costo_si_trg_override()",
]

DOWNGRADE_SQL = [
    "DROP TRIGGER IF EXISTS costo_si_override ON costo_si_overrides",
    "DROP FUNCTION IF EXISTS costo_si_trg_override()",
]

# (codigo, nombre, descripcion, categoria, orden, es_critico)
PERMISOS = [
    (
        "costo_si.override",
        "Pisar el costo SI de un producto",
        "Cargar o quitar un costo SI a mano en el ABM de productos, desde una fecha, fijo o que se actualiza solo, y "
        "elegir qué sell in y sell out no aplican al producto. Nunca modifica GBP. Recalcula la historia del producto "
        "y vuelve a congelar el costo de sus ventas, con backup.",
        "productos",
        85,
        True,
    ),
]

ROL_PERMISOS = {"ADMIN": [p[0] for p in PERMISOS]}

_INSERT_PERMISO = sa.text("""
    INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
    VALUES (:codigo, :nombre, :descripcion, :categoria, :orden, :es_critico, NOW())
    ON CONFLICT (codigo) DO NOTHING
""")

_INSERT_ROL_PERMISO = sa.text("""
    INSERT INTO roles_permisos_base (rol_id, permiso_id)
    SELECT r.id, p.id
    FROM roles r
    CROSS JOIN permisos p
    WHERE r.codigo = :rol_codigo
      AND p.codigo = :permiso_codigo
    ON CONFLICT DO NOTHING
""")

_DELETE_ROLES_PERMISOS_BASE = sa.text("""
    DELETE FROM roles_permisos_base
    WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)
""")

_DELETE_USUARIOS_PERMISOS_OVERRIDE = sa.text("""
    DELETE FROM usuarios_permisos_override
    WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)
""")

_DELETE_PERMISO = sa.text("DELETE FROM permisos WHERE codigo = :codigo")


def upgrade() -> None:
    op.create_table(
        TABLA,
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("item_id", sa.Integer(), nullable=False),
        sa.Column("fecha_desde", sa.Date(), nullable=False),
        sa.Column("costo", sa.Numeric(18, 5), nullable=False),
        sa.Column("moneda", sa.String(3), nullable=False),
        sa.Column("se_actualiza", sa.Boolean(), nullable=False),
        sa.Column(
            "sell_in_alcances_excluidos",
            postgresql.ARRAY(sa.String(16)),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column(
            "sell_in_bonos_excluidos", postgresql.ARRAY(sa.BigInteger()), nullable=False, server_default=sa.text("'{}'")
        ),
        sa.Column(
            "sell_in_compras_excluidas",
            postgresql.ARRAY(sa.BigInteger()),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column(
            "sell_out_tipos_excluidos", postgresql.ARRAY(sa.String(16)), nullable=False, server_default=sa.text("'{}'")
        ),
        sa.Column(
            "sell_out_campanas_excluidas",
            postgresql.ARRAY(sa.BigInteger()),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column("motivo", sa.Text(), nullable=False),
        sa.Column("costo_si_anterior", sa.Numeric(18, 5), nullable=True),
        sa.Column("usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("anulado_por", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("anulado_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("anulado_motivo", sa.Text(), nullable=True),
        sa.CheckConstraint("costo > 0", name="ck_costo_si_overrides_costo_positivo"),
        sa.CheckConstraint("moneda IN ('ARS', 'USD')", name="ck_costo_si_overrides_moneda"),
        sa.CheckConstraint(
            "(anulado_at IS NULL) = (anulado_motivo IS NULL)", name="ck_costo_si_overrides_anulado_con_motivo"
        ),
    )
    op.create_index("ix_costo_si_overrides_item_fecha", TABLA, ["item_id", "fecha_desde", "id"])
    op.create_index("ix_costo_si_overrides_usuario_id", TABLA, ["usuario_id"])
    op.create_index("ix_costo_si_overrides_anulado_por", TABLA, ["anulado_por"])
    conn = op.get_bind()
    for statement in UPGRADE_SQL:
        conn.execute(sa.text(statement))
    for codigo, nombre, descripcion, categoria, orden, es_critico in PERMISOS:
        conn.execute(
            _INSERT_PERMISO,
            {
                "codigo": codigo,
                "nombre": nombre,
                "descripcion": descripcion,
                "categoria": categoria,
                "orden": orden,
                "es_critico": es_critico,
            },
        )
    for rol, codigos in ROL_PERMISOS.items():
        for codigo in codigos:
            conn.execute(_INSERT_ROL_PERMISO, {"rol_codigo": rol, "permiso_codigo": codigo})


def downgrade() -> None:
    conn = op.get_bind()
    # Products that had an override: requeue their whole history and the sell out that reaches them, so they go back
    # to what GBP and the sell ins give once the table is gone.
    conn.execute(sa.text(f"SELECT costo_si_encolar(item_id, NULL) FROM (SELECT DISTINCT item_id FROM {TABLA}) x"))
    conn.execute(
        sa.text(f"""
        INSERT INTO sell_out_dirty (campana_id)
        SELECT DISTINCT a.campana_id
        FROM (SELECT DISTINCT item_id FROM {TABLA}) o
        JOIN productos_erp AS p ON p.item_id = o.item_id
        CROSS JOIN LATERAL sell_out_alcance(p.item_id, p.marca, p.categoria, p.subcategoria_id) AS a
        ORDER BY 1
        ON CONFLICT (campana_id) DO UPDATE SET enqueued_at = now(), attempts = 0, last_error = NULL
    """)
    )
    for codigo, *_ in PERMISOS:
        conn.execute(_DELETE_ROLES_PERMISOS_BASE, {"codigo": codigo})
        conn.execute(_DELETE_USUARIOS_PERMISOS_OVERRIDE, {"codigo": codigo})
        conn.execute(_DELETE_PERMISO, {"codigo": codigo})
    for statement in DOWNGRADE_SQL:
        conn.execute(sa.text(statement))
    op.drop_table(TABLA)
