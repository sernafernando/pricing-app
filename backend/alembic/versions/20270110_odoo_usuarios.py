"""odoo_credenciales + odoo_sync_pendientes + permissions odoo.calendario_tareas, usuarios.gestionar_odoo, odoo.ver_equipo (Odoo P1)

Revision ID: 20270110_odoo_usuarios
Revises: 20270115_whatsapp_familiares (lands right after #2555)
Create Date: 2026-12-09

Owner L4 (handoffs/odoo-calendario-tareas-tarea.md): every user acts in Odoo under his own API key. This creates:
- `odoo_credenciales`: each Pricing user's Odoo twin id and his key ENCRYPTED (`key_cifrada`, a Fernet token whose
  encryption keys live in the environment only, `app.core.secretos`). Nothing in it is plaintext.
- `odoo.calendario_tareas` (use the Odoo calendar and tasks from Pricing, L5.4 "todos los que tengan permiso") and
  `usuarios.gestionar_odoo` (an admin issues, rotates or revokes a user's Odoo key), plus `odoo.ver_equipo` (see other
  users' events, study §8.3). All three seeded for ADMIN only: an admin grants them to whoever should have them.
- `odoo_sync_pendientes`: the queue of users whose Odoo twin must be synced (created, re-keyed or disabled), with its
  attempts and backoff. Filled by the user/permission hooks and the nightly reconcile (P2); one migration for all of
  it, per study §8.6.

New table and seed only: no existing data changes. The downgrade drops the table (every stored key with it) and the
three permissions with any grant made later.

Merge order: after 20270115_whatsapp_familiares, which lands right after #2555 (20270109_unificacion_legajo).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270110_odoo_usuarios"
down_revision: Union[str, None] = "20270115_whatsapp_familiares"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERMISOS = [
    {
        "codigo": "odoo.calendario_tareas",
        "nombre": "Usar el calendario y las tareas de Odoo",
        "descripcion": (
            "Ver y usar desde Pricing el calendario y las tareas de Odoo, a nombre propio: cada usuario actúa en Odoo "
            "con su propia clave, que Pricing guarda cifrada y nunca muestra."
        ),
        "categoria": "odoo",
        "orden": 10,
        "es_critico": False,
    },
    {
        "codigo": "usuarios.gestionar_odoo",
        "nombre": "Gestionar las claves de Odoo de los usuarios",
        "descripcion": (
            "Emitir, regenerar o revocar la clave de Odoo de un usuario de Pricing. La clave nunca se muestra: solo "
            "si tiene, cuándo vence y si fue revocada."
        ),
        "categoria": "administracion",
        "orden": 61,
        "es_critico": True,
    },
    {
        "codigo": "odoo.ver_equipo",
        "nombre": "Ver el calendario de otros usuarios en Odoo",
        "descripcion": (
            "Ver en el calendario de Odoo los eventos de otros usuarios de Pricing. Odoo sigue ocultando los eventos "
            "privados de cada uno."
        ),
        "categoria": "odoo",
        "orden": 20,
        "es_critico": False,
    },
]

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
    op.create_table(
        "odoo_credenciales",
        sa.Column(
            "usuario_id",
            sa.Integer(),
            sa.ForeignKey("usuarios.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("odoo_user_id", sa.Integer(), nullable=False),
        sa.Column("odoo_partner_id", sa.Integer(), nullable=True),
        sa.Column("key_cifrada", sa.LargeBinary(), nullable=True),
        sa.Column("emitida_el", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("vence_el", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revocada_el", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version_cifrado", sa.SmallInteger(), nullable=False, server_default="1"),
        sa.UniqueConstraint("odoo_user_id", name="uq_odoo_credenciales_odoo_user_id"),
    )
    op.create_table(
        "odoo_sync_pendientes",
        sa.Column("usuario_id", sa.Integer(), primary_key=True),
        sa.Column("encolado_el", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("proximo_intento_el", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("intentos", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("ultimo_error", sa.String(300), nullable=True),
    )
    op.create_index("ix_odoo_sync_pendientes_proximo_intento_el", "odoo_sync_pendientes", ["proximo_intento_el"])
    conn = op.get_bind()
    for permiso in PERMISOS:
        conn.execute(_INSERT_PERMISO, permiso)
        conn.execute(_INSERT_ROL_PERMISO, {"codigo": permiso["codigo"]})


def downgrade() -> None:
    conn = op.get_bind()
    for permiso in PERMISOS:
        for statement in _DELETES:
            conn.execute(sa.text(statement), {"codigo": permiso["codigo"]})
    op.drop_table("odoo_sync_pendientes")
    op.drop_table("odoo_credenciales")
