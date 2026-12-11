"""ventas por fuera: a document's identity has no empresa; GBP seller id; manual fixes keyed by origin

Revision ID: 20270125_ventas_fuera_doc_identidad
Revises: 20270113_whatsapp_carpetas
Create Date: 2026-12-11

Incident 11/12 (handoffs/incidente-vfg-1112.md): the same invoices loaded under two empresa labels were counted twice.
The document identity is (tipo, letra, punto_venta, numero); the empresa label never splits a document.

- `ventas_fuera_operaciones`: the unique key becomes `(origen, tipo, letra, punto_venta, numero)`, so a PDF control
  operation and the GBP operation of the same document coexist (owner: "PDFs are a CONTROL source"), and no empresa
  label can store a document twice. Refused with a clear error when duplicates under the new key exist.
- `ventas_fuera_operaciones.sm_id`: the GBP seller of a GBP operation (NULL on PDF ones), indexed: Métricas and the
  list group sellers by it, whatever name each source prints.
- `ventas_fuera_linea_overrides.origen` ('pdf' | 'gbp', default 'pdf'): which operation of the document the fix
  belongs to, part of its unique key. The live load carries a PDF line's fix to its GBP line by re-keying it to 'gbp';
  the PDF control copy of the document never picks it up again.

Downgrade restores the old keys; it refuses while a document has both a PDF and a GBP operation under one empresa
(run `app/scripts/cargar_ventas_fuera_gbp.py --restaurar` first) or a fix exists under both origins.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270125_ventas_fuera_doc_identidad"
down_revision: Union[str, None] = "20270113_whatsapp_carpetas"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OPERACIONES = "ventas_fuera_operaciones"
OVERRIDES = "ventas_fuera_linea_overrides"
UQ_DOC = "uq_ventas_fuera_operaciones_doc"
UQ_LINEA = "uq_ventas_fuera_linea_overrides_linea"
IX_SM = "ix_ventas_fuera_operaciones_sm_id"


def _sin_duplicados(tabla: str, columnas: list[str], mensaje: str) -> None:
    lista = ", ".join(columnas)
    fila = (
        op.get_bind()
        .execute(
            sa.text(
                f"SELECT {lista}, count(*) AS n FROM {tabla} GROUP BY {lista} HAVING count(*) > 1 "
                f"ORDER BY {lista} LIMIT 1"
            )
        )
        .first()
    )
    if fila is not None:
        raise RuntimeError(f"{mensaje}: {dict(fila._mapping)}")


def upgrade() -> None:
    _sin_duplicados(
        OPERACIONES,
        ["origen", "tipo", "letra", "punto_venta", "numero"],
        "ventas_fuera_operaciones holds the same document twice under different empresa labels; "
        "remove the duplicate PDF upload before migrating",
    )
    op.drop_constraint(UQ_DOC, OPERACIONES, type_="unique")
    op.create_unique_constraint(UQ_DOC, OPERACIONES, ["origen", "tipo", "letra", "punto_venta", "numero"])
    op.add_column(OPERACIONES, sa.Column("sm_id", sa.Integer(), nullable=True))
    op.create_index(IX_SM, OPERACIONES, ["sm_id"])

    op.add_column(OVERRIDES, sa.Column("origen", sa.String(10), nullable=False, server_default="pdf"))
    op.drop_constraint(UQ_LINEA, OVERRIDES, type_="unique")
    op.create_unique_constraint(
        UQ_LINEA, OVERRIDES, ["origen", "empresa", "tipo", "letra", "punto_venta", "numero", "renglon"]
    )
    # The fixes already on GBP lines (a fix made on a GBP operation, or carried there by an applied backfill) belong to
    # the GBP operation.
    op.execute(
        sa.text(
            f"UPDATE {OVERRIDES} o SET origen = 'gbp' FROM {OPERACIONES} v "
            "WHERE v.origen = 'gbp' AND v.empresa = o.empresa AND v.tipo = o.tipo AND v.letra = o.letra "
            "AND v.punto_venta = o.punto_venta AND v.numero = o.numero"
        )
    )


def downgrade() -> None:
    _sin_duplicados(
        OPERACIONES,
        ["empresa", "tipo", "letra", "punto_venta", "numero"],
        "a document has a PDF and a GBP operation under one empresa; run cargar_ventas_fuera_gbp.py --restaurar first",
    )
    _sin_duplicados(
        OVERRIDES,
        ["empresa", "tipo", "letra", "punto_venta", "numero", "renglon"],
        "a manual fix exists for both the PDF and the GBP operation of a line; remove one before downgrading",
    )
    op.drop_constraint(UQ_LINEA, OVERRIDES, type_="unique")
    op.create_unique_constraint(UQ_LINEA, OVERRIDES, ["empresa", "tipo", "letra", "punto_venta", "numero", "renglon"])
    op.drop_column(OVERRIDES, "origen")

    op.drop_index(IX_SM, table_name=OPERACIONES)
    op.drop_column(OPERACIONES, "sm_id")
    op.drop_constraint(UQ_DOC, OPERACIONES, type_="unique")
    op.create_unique_constraint(UQ_DOC, OPERACIONES, ["empresa", "tipo", "letra", "punto_venta", "numero"])
