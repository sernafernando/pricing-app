"""ventas.editar_costo: manual sale cost edits of ventas por fuera and Tienda Nube

Revision ID: 20261221_ventas_editar_costo_permiso
Revises: 20261211_clientes_contacto_vendedor
Create Date: 2026-12-03

Typing, replacing or removing a manual sale cost of a venta por fuera (Métricas por fuera and the PDF lines' fixes)
or of a Tienda Nube sale needs this permission: one neutral `ventas.` code for both channels. Every change is
audited in `auditoria` (owner rule L0212-gbp-14, handoffs/vpf-pdf-metricas-tarea.md). Granted to ADMIN (same
pattern as `20261114_ml_ads_contributions_permiso`) and, by owner decision, to the two users who edited these costs in
the last 90 days (dmendoza, nacho) as user-level overrides, not through their roles: a missing user is skipped and an
override an admin already set for them is kept. Seed only, no DDL: the audit reuses `auditoria` (VARCHAR
`tipo_accion`).

A new code on purpose: the legacy `ventas_fuera.editar_costos` (create_permisos_system) is enforced nowhere, and its
current production grants are unknown, so reusing it could hand the edit to roles or users nobody chose.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261221_ventas_editar_costo_permiso"
# Parent 20261211_clientes_contacto_vendedor is #2456's (not on main yet); merge order #2452 -> #2448 -> #2450 ->
# #2456 -> #2458.
down_revision: Union[str, None] = "20261211_clientes_contacto_vendedor"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERMISO = {
    "codigo": "ventas.editar_costo",
    "nombre": "Editar costo manual de ventas por fuera y Tienda Nube (auditado)",
    "descripcion": (
        "Cargar, cambiar o quitar el costo manual de una venta por fuera (Métricas por fuera y líneas de los PDF) "
        "o de Tienda Nube. "
        "Cada cambio queda en la auditoría con usuario, fecha, venta, costo anterior y nuevo."
    ),
    "categoria": "ventas_fuera",
    "orden": 28,
}

_INSERT_PERMISO = sa.text("""
    INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
    VALUES (:codigo, :nombre, :descripcion, :categoria, :orden, true, NOW())
    ON CONFLICT (codigo) DO NOTHING
""")

_INSERT_ROL_PERMISO = sa.text("""
    INSERT INTO roles_permisos_base (rol_id, permiso_id)
    SELECT r.id, p.id FROM roles r CROSS JOIN permisos p
    WHERE r.codigo = 'ADMIN' AND p.codigo = :codigo
    ON CONFLICT DO NOTHING
""")

# Owner decision on #2458: "Solo a dmendoza y nacho" (users, not their GERENTE / PRICING roles).
USUARIOS = ("dmendoza", "nacho")

_INSERT_USUARIO_PERMISO = sa.text("""
    INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido, motivo, created_at)
    SELECT u.id, p.id, true, :motivo, NOW() FROM usuarios u CROSS JOIN permisos p
    WHERE u.username = :username AND p.codigo = :codigo
    ON CONFLICT (usuario_id, permiso_id) DO NOTHING
""")
_MOTIVO = f"Migración {revision}: editaron costos manuales en los últimos 90 días (decisión del dueño)"

_DELETES = [
    "DELETE FROM roles_permisos_base WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM usuarios_permisos_override WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM permisos WHERE codigo = :codigo",
]


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(_INSERT_PERMISO, PERMISO)
    conn.execute(_INSERT_ROL_PERMISO, {"codigo": PERMISO["codigo"]})
    for username in USUARIOS:
        conn.execute(_INSERT_USUARIO_PERMISO, {"username": username, "codigo": PERMISO["codigo"], "motivo": _MOTIVO})


def downgrade() -> None:
    conn = op.get_bind()
    for statement in _DELETES:
        conn.execute(sa.text(statement), {"codigo": PERMISO["codigo"]})
