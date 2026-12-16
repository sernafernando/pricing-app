"""`clientes.editar`: editing a customer's main data (name, email, phones, address) in the Clientes card. The PATCH
asked only a login; it now asks this permission. It is granted to every role and every user override that grants
`clientes.ver` today, so nobody loses the edit they have (#2742); a user override that revokes `clientes.ver` also
revokes `clientes.editar`, so their role does not give it back. The downgrade removes it with every grant and revoke.

Revision ID: 20270153_clientes_editar_permiso
Revises: 20270147_gbp_ws_vendedores
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270153_clientes_editar_permiso"
down_revision: Union[str, None] = "20270147_gbp_ws_vendedores"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CODIGO = "clientes.editar"
BASE = "clientes.ver"

_INSERT_PERMISO = sa.text("""
    INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
    VALUES (
        :codigo,
        'Editar datos de clientes',
        'Editar nombre, email, teléfonos y dirección de un cliente desde su ficha en la vista Clientes.',
        'clientes',
        85,
        false,
        NOW()
    )
    ON CONFLICT (codigo) DO NOTHING
""")

# Every role that has clientes.ver today.
_GRANT_ROLES = sa.text("""
    INSERT INTO roles_permisos_base (rol_id, permiso_id)
    SELECT rp.rol_id, nuevo.id
    FROM roles_permisos_base rp
    JOIN permisos base ON base.id = rp.permiso_id AND base.codigo = :base
    CROSS JOIN permisos nuevo
    WHERE nuevo.codigo = :codigo
    ON CONFLICT DO NOTHING
""")

# Every user override that grants clientes.ver today.
_GRANT_OVERRIDES = sa.text("""
    INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido, motivo, created_at)
    SELECT o.usuario_id, nuevo.id, true, 'Como clientes.ver (20270153)', NOW()
    FROM usuarios_permisos_override o
    JOIN permisos base ON base.id = o.permiso_id AND base.codigo = :base
    CROSS JOIN permisos nuevo
    WHERE nuevo.codigo = :codigo AND o.concedido
    ON CONFLICT (usuario_id, permiso_id) DO NOTHING
""")

# Every user override that revokes clientes.ver today: their role would grant clientes.editar, so revoke it too.
_REVOKE_OVERRIDES = sa.text("""
    INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido, motivo, created_at)
    SELECT o.usuario_id, nuevo.id, false, 'Como clientes.ver revocado (20270153)', NOW()
    FROM usuarios_permisos_override o
    JOIN permisos base ON base.id = o.permiso_id AND base.codigo = :base
    CROSS JOIN permisos nuevo
    WHERE nuevo.codigo = :codigo AND NOT o.concedido
    ON CONFLICT (usuario_id, permiso_id) DO NOTHING
""")

_DELETE_ROLES = sa.text(
    "DELETE FROM roles_permisos_base WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)"
)
_DELETE_OVERRIDES = sa.text(
    "DELETE FROM usuarios_permisos_override WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)"
)
_DELETE_PERMISO = sa.text("DELETE FROM permisos WHERE codigo = :codigo")


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(_INSERT_PERMISO, {"codigo": CODIGO})
    conn.execute(_GRANT_ROLES, {"codigo": CODIGO, "base": BASE})
    conn.execute(_GRANT_OVERRIDES, {"codigo": CODIGO, "base": BASE})
    conn.execute(_REVOKE_OVERRIDES, {"codigo": CODIGO, "base": BASE})


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(_DELETE_ROLES, {"codigo": CODIGO})
    conn.execute(_DELETE_OVERRIDES, {"codigo": CODIGO})
    conn.execute(_DELETE_PERMISO, {"codigo": CODIGO})
