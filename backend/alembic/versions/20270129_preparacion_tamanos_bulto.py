"""Preparación ML labels: parcel size cutoffs, auto-load switch and the tab permission.

Revision ID: 20270129_preparacion_tamanos_bulto
Revises: 20270127_ml_coupon_campaigns (provisional)
Create Date: 2026-12-11

PROVISIONAL PARENT: the final parent is 20270128_odoo_calendario_visto (the menu's calendar icon PR goes first).
When that PR merges, change down_revision to "20270128_odoo_calendario_visto" before merging this one.

- `preparacion_etiquetas_config` (one row) holds the chico / mediano cutoffs (volume cm3 and weight kg), the side
  above which a parcel is always grande, and the switch that loads printed labels into Envíos Flex / Colecta.
  Seeded with the owner's values: chico <= 4.000 cm3 and <= 1 kg, mediano <= 20.000 cm3 and <= 5 kg, any side
  > 60 cm is grande; the switch starts ON.
- `preparacion_etiquetas_config_historial` keeps who changed what and when.
- Permission `preparacion.etiquetas_ml` for the new tab, granted to exactly the roles and users that hold
  `envios_flex.ver` today (base role grants and per-user overrides, denials included), so nobody gains or loses
  access to ML labels with this migration.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20270129_preparacion_tamanos_bulto"
# Provisional until 20270128_odoo_calendario_visto merges (see the module docstring).
down_revision: Union[str, None] = "20270127_ml_coupon_campaigns"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERMISO = "preparacion.etiquetas_ml"
PERMISO_ORIGEN = "envios_flex.ver"


def upgrade() -> None:
    op.create_table(
        "preparacion_etiquetas_config",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("chico_max_volumen_cm3", sa.Numeric(12, 2), nullable=False),
        sa.Column("chico_max_peso_kg", sa.Numeric(10, 3), nullable=False),
        sa.Column("mediano_max_volumen_cm3", sa.Numeric(12, 2), nullable=False),
        sa.Column("mediano_max_peso_kg", sa.Numeric(10, 3), nullable=False),
        sa.Column("grande_lado_cm", sa.Numeric(10, 2), nullable=False),
        sa.Column("auto_cargar", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_by_id", sa.Integer(), sa.ForeignKey("usuarios.id"), nullable=True),
    )
    op.execute(
        """
        INSERT INTO preparacion_etiquetas_config
            (id, chico_max_volumen_cm3, chico_max_peso_kg, mediano_max_volumen_cm3, mediano_max_peso_kg,
             grande_lado_cm, auto_cargar)
        VALUES (1, 4000, 1, 20000, 5, 60, true)
        """
    )
    op.create_table(
        "preparacion_etiquetas_config_historial",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id"), nullable=True),
        sa.Column("cambiado_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("antes", postgresql.JSONB(), nullable=False),
        sa.Column("despues", postgresql.JSONB(), nullable=False),
    )

    conn = op.get_bind()
    conn.execute(
        sa.text(
            """
            INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
            VALUES (:codigo, 'Ver tab Etiquetas ML',
                    'Imprimir etiquetas de envío de MercadoLibre (Flex y Colecta) desde Preparación',
                    'envios_flex', 109, false, NOW())
            ON CONFLICT (codigo) DO NOTHING
            """
        ),
        {"codigo": PERMISO},
    )
    conn.execute(
        sa.text(
            """
            INSERT INTO roles_permisos_base (rol_id, permiso_id)
            SELECT rpb.rol_id, nuevo.id
            FROM roles_permisos_base rpb
            JOIN permisos origen ON origen.id = rpb.permiso_id AND origen.codigo = :origen
            CROSS JOIN permisos nuevo
            WHERE nuevo.codigo = :codigo
            ON CONFLICT DO NOTHING
            """
        ),
        {"codigo": PERMISO, "origen": PERMISO_ORIGEN},
    )
    conn.execute(
        sa.text(
            """
            INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido, otorgado_por_id, motivo)
            SELECT o.usuario_id, nuevo.id, o.concedido, o.otorgado_por_id,
                   'Copiado de envios_flex.ver al crear la pestaña Etiquetas ML'
            FROM usuarios_permisos_override o
            JOIN permisos origen ON origen.id = o.permiso_id AND origen.codigo = :origen
            CROSS JOIN permisos nuevo
            WHERE nuevo.codigo = :codigo
              AND NOT EXISTS (
                  SELECT 1 FROM usuarios_permisos_override x
                  WHERE x.usuario_id = o.usuario_id AND x.permiso_id = nuevo.id
              )
            """
        ),
        {"codigo": PERMISO, "origen": PERMISO_ORIGEN},
    )


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(sa.text("DELETE FROM permisos WHERE codigo = :codigo"), {"codigo": PERMISO})
    op.drop_table("preparacion_etiquetas_config_historial")
    op.drop_table("preparacion_etiquetas_config")
