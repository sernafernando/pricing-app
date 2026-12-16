"""tactical payments: "Verificado" (who and when) and the permission tacticals.verificar_pagos

Revision ID: 20270154_tactical_cobranza_verificada
Revises: 20270152_tn_vinculaciones_corregir_critico
Create Date: 2026-12-16

Owner 16/12 (siso-pago-verificado): "un check para cuando se agregue un pago Ale pueda poner que está ok y ese que
verificó se pinte la celda de un color". Two nullable columns on `tactical_cobranzas` (`verificado_por`,
`verificado_at`: both NULL while unchecked) and the permission that checks or unchecks it, seeded for ADMIN only
("Ale y los admin": Ale's user is an admin; anyone else gets it as a per-user grant).

Additive only: existing payments read unverified. The downgrade drops the columns and the permission with any grant.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270154_tactical_cobranza_verificada"
down_revision: Union[str, None] = "20270152_tn_vinculaciones_corregir_critico"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERMISO = {
    "codigo": "tacticals.verificar_pagos",
    "nombre": "Verificar pagos de tacticals",
    "descripcion": "Marcar como verificado (o desmarcar) el pago cargado de un tactical de sell in / sell out.",
    "categoria": "productos",  # the same category as tacticals.aprobar
    "orden": 86,
    "es_critico": False,
}

_INSERT_PERMISO = sa.text("""
    INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
    VALUES (:codigo, :nombre, :descripcion, :categoria, :orden, :es_critico, NOW())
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
    op.add_column(
        "tactical_cobranzas",
        sa.Column(
            "verificado_por",
            sa.Integer(),
            sa.ForeignKey("usuarios.id", ondelete="SET NULL", name="fk_tactical_cobranzas_verificado_por"),
            nullable=True,
        ),
    )
    op.add_column("tactical_cobranzas", sa.Column("verificado_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_tactical_cobranzas_verificado_por", "tactical_cobranzas", ["verificado_por"])
    conn = op.get_bind()
    conn.execute(_INSERT_PERMISO, PERMISO)
    conn.execute(_INSERT_ROL_PERMISO, {"codigo": PERMISO["codigo"]})


def downgrade() -> None:
    conn = op.get_bind()
    for statement in _DELETES:
        conn.execute(sa.text(statement), {"codigo": PERMISO["codigo"]})
    op.drop_index("ix_tactical_cobranzas_verificado_por", table_name="tactical_cobranzas")
    op.drop_column("tactical_cobranzas", "verificado_at")
    op.drop_column("tactical_cobranzas", "verificado_por")
