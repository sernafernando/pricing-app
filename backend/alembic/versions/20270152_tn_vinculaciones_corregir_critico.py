"""tn vinculaciones: `tn.vinculaciones.corregir` is a critical permission

Revision ID: 20270152_tn_vinculaciones_corregir_critico
Revises: 20270151_productos_oculto_categoria
Create Date: 2026-12-16

A correction changes which GBP item a Tienda Nube variant follows, and the pilot pushes price and stock from that
link, so the permission is critical like `admin.gestionar_tn_publicacion`, the TN write gate it mirrors.
Only the flag of that one permission changes; grants and overrides stay as they are.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270152_tn_vinculaciones_corregir_critico"
down_revision: Union[str, None] = "20270151_productos_oculto_categoria"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CODIGO = "tn.vinculaciones.corregir"
_SET = sa.text("UPDATE permisos SET es_critico = :critico WHERE codigo = :codigo")


def upgrade() -> None:
    op.get_bind().execute(_SET, {"critico": True, "codigo": CODIGO})


def downgrade() -> None:
    op.get_bind().execute(_SET, {"critico": False, "codigo": CODIGO})
