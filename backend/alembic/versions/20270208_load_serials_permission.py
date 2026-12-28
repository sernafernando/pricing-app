"""deposito.load_serials and deposito.undo_control_with_serials: the permissions of the serials, and the operator PIN

Revision ID: 20270208_load_serials_permission
Revises: 20270207_serial_units
Create Date: 2026-12-28

Owner 28/12: a permission of its own to load serials, ADMIN at first; the depot gets it when he says. And a special one
to undo a purchase's control with all its serials at once, for SUPERADMIN (which has every permission) and ADMIN; its
button comes with the reception in Compras. The loading screen asks for the operator's
PIN, as Envíos Flex does (`operador_config_tab`), so it is known who scanned. It is turned off anyway until
`serials.since` holds a date. The downgrade also takes out the permissions from whoever got it by hand.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270208_load_serials_permission"
down_revision: Union[str, None] = "20270207_serial_units"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERMISSIONS = (
    (
        "deposito.load_serials",
        "Seriar productos",
        "Cargar la serie del fabricante de cada unidad que llegó, y sacar una cargada por error",
        202,
        False,
    ),
    (
        "deposito.undo_control_with_serials",
        "Deshacer el control con sus series",
        "Deshacer el control de una compra y sacar todas sus series juntas",
        203,
        True,
    ),
)
TAB = {"tab": "scan", "path": "/seriar-productos"}


def _run(sql: str, **values: object) -> None:
    op.get_bind().execute(sa.text(sql), values)


def upgrade() -> None:
    for code, name, description, order, critical in PERMISSIONS:
        _run(
            """
            INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
            VALUES (:code, :name, :description, 'deposito_sector', :order, :critical, NOW())
            ON CONFLICT (codigo) DO NOTHING
            """,
            code=code,
            name=name,
            description=description,
            order=order,
            critical=critical,
        )
        _run(
            """
            INSERT INTO roles_permisos_base (rol_id, permiso_id)
            SELECT r.id, p.id FROM roles r CROSS JOIN permisos p
            WHERE r.codigo = 'ADMIN' AND p.codigo = :code
            ON CONFLICT DO NOTHING
            """,
            code=code,
        )
    _run(
        """
        INSERT INTO operador_config_tab (tab_key, page_path, label, timeout_minutos, activo)
        VALUES (:tab, :path, 'Seriar productos', 15, true)
        ON CONFLICT (tab_key, page_path) DO NOTHING
        """,
        **TAB,
    )


def downgrade() -> None:
    _run("DELETE FROM operador_config_tab WHERE tab_key = :tab AND page_path = :path", **TAB)
    for code, *_ in PERMISSIONS:
        for table in ("usuarios_permisos_override", "roles_permisos_base"):
            _run(
                f"DELETE FROM {table} WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :code)",
                code=code,
            )
        _run("DELETE FROM permisos WHERE codigo = :code", code=code)
