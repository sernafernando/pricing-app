"""The customer's seller in Pricing (cargador-clientes, owner 17/12): `clientes.asignar_vendedor` now assigns the
seller of ANY customer, over GBP's (owner: "Que los usuarios que ya existe se puede sobreescribir el vendedor, por lo
menos con un permiso especial"), e.g. customers of sellers who left. Only its name and description change: the table
(`cliente_vendedor`) and who holds the permission stay as they are. Data only; GBP is never written.

Revision ID: 20270158_clientes_vendedor_pricing
Revises: 20270157_mail_dominios
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270158_clientes_vendedor_pricing"
down_revision: Union[str, None] = "20270157_mail_dominios"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CODIGO = "clientes.asignar_vendedor"
NUEVO = (
    "Asignar o cambiar el vendedor de clientes",
    "Asignar en Pricing el vendedor de cualquier cliente, por encima del de GBP (por ejemplo, los clientes de "
    "vendedores que ya no están). El vendedor del cliente también puede pasárselo a otro sin este permiso. Nunca "
    "modifica GBP. Cada cambio queda auditado.",
)
ANTERIOR = (
    "Asignar vendedor a clientes",
    "Asignar en Pricing el vendedor de un cliente cuyo vendedor en GBP es genérico (Vendedor ML, Vendedor Web, "
    "VENDEDOR TN) o está vacío. Nunca modifica GBP. Cada cambio queda auditado.",
)

_ACTUALIZAR = sa.text("UPDATE permisos SET nombre = :nombre, descripcion = :descripcion WHERE codigo = :codigo")


def upgrade() -> None:
    op.get_bind().execute(_ACTUALIZAR, {"codigo": CODIGO, "nombre": NUEVO[0], "descripcion": NUEVO[1]})


def downgrade() -> None:
    op.get_bind().execute(_ACTUALIZAR, {"codigo": CODIGO, "nombre": ANTERIOR[0], "descripcion": ANTERIOR[1]})
