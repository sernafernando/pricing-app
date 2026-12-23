"""The parts of the PCs that have no `productos_erp` row (auditoria-pcs B): the assembled bases, `PCBASE01` and alike.

The ERP sync skips their category, so nothing that reads the catalog sees them; the PCs' bill of materials does. Their
stock and their cost are the ones gbs checked on 2026-12-23:

* stock: `stock_por_deposito`, depot 1, the ERP's available stock as `productos_erp.stock` is read, with the date it was
  read. Not `tb_item_storage`: it said 27 of a base that has 3 there;
* cost: the reader's own for a component without a catalog row (`lote.sql_componente_actual`): its costo SI, else GBP's
  list 1.

A part with no row in `stock_por_deposito`, or with GBP's "does not control stock" number, has an unknown stock (None),
never 0; a part without a cost has an unknown cost.

Meant for the Auditoría de stock, which does not read it yet: a PC's stock is what can be built with these parts, so the
bases may only get their rows once the PCs stop adding theirs, or the same stock would count twice.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.combos.pcs import CAT_PC
from app.services.costo_si import lote
from app.services.erp_stock import is_unlimited

DEPOSITO = 1  # the depot `productos_erp.stock` is read from (`erp_sync`)


@dataclass(frozen=True)
class PcBase:
    item_id: int
    codigo: Optional[str]
    descripcion: Optional[str]
    stock: Optional[int]
    stock_al: Optional[datetime]  # when that stock was read from the ERP
    costo: Optional[Decimal]
    moneda: Optional[str]


# An item's ERP row is its first company's, as `pcs_entre` reads a PC's category.
_SQL = text(f"""
    WITH items AS (
        SELECT DISTINCT ON (item_id) item_id, item_code, item_desc, cat_id FROM tb_item ORDER BY item_id, comp_id
    ), parts AS (
        SELECT DISTINCT cc.componente_item_id AS item_id
        FROM combo_componentes cc JOIN items pc ON pc.item_id = cc.combo_item_id AND pc.cat_id = :cat_pc
        WHERE cc.cantidad > 0
          AND NOT EXISTS (SELECT 1 FROM productos_erp p WHERE p.item_id = cc.componente_item_id)
    )
    SELECT parts.item_id, i.item_code, i.item_desc, s.stock, s.updated_at, c.costo, c.moneda
    FROM parts
    LEFT JOIN items i ON i.item_id = parts.item_id
    LEFT JOIN stock_por_deposito s ON s.item_id = parts.item_id AND s.stor_id = :deposito
    LEFT JOIN LATERAL ({lote.sql_componente_actual("parts.item_id")}) c ON true
    ORDER BY parts.item_id
""")


def pc_bases(db: Session) -> list[PcBase]:
    """Every part of a PC without a `productos_erp` row, once each however many PCs share it."""
    rows = db.execute(_SQL, {"cat_pc": CAT_PC, "deposito": DEPOSITO})
    return [
        PcBase(item, codigo, descripcion, None if is_unlimited(stock) else stock, al, costo, moneda)
        for item, codigo, descripcion, stock, al, costo, moneda in rows
    ]
