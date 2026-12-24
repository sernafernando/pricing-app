"""The parts of the PCs that have no `productos_erp` row (auditoria-pcs B): the assembled bases, `PCBASE01` and alike.

The ERP sync skips their category, so nothing that reads the catalog sees them; the PCs' bill of materials does. Their
stock and their cost are the ones gbs checked on 2026-12-23:

* stock: `stock_por_deposito`, depot 1, the ERP's available stock as `productos_erp.stock` is read, with the date it was
  read. Not `tb_item_storage`: it said 27 of a base that has 3 there;
* cost: the reader's own for a component without a catalog row (`lote.sql_componente_actual`): its costo SI, else GBP's
  list 1.

A part with no row in `stock_por_deposito`, with GBP's "does not control stock" number, or whose stock was read longer
ago than `STOCK_MAX_AGE`, has an unknown stock (None), never 0 nor the old number; a part without a cost has an unknown
cost.

The Auditoría de stock gives them their rows (`stock_audit`): a PC's stock there is what can be built with its parts and
adds nothing, so the bases' stock counts once.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import DateTime, Integer, Numeric, String, column, select, text
from sqlalchemy.orm import Session

from app.services.combos.pcs import CAT_PC
from app.services.costo_si import lote
from app.services.erp_stock import is_unlimited

DEPOSITO = 1  # the depot `productos_erp.stock` is read from (`erp_sync`)
# `stock_por_deposito` is read once a day, by night (or with Consultas' button): older than a day and a half, a run is
# missing and the number is not today's.
STOCK_MAX_AGE = timedelta(hours=36)


@dataclass(frozen=True)
class PcBase:
    item_id: int
    codigo: Optional[str]
    descripcion: Optional[str]
    marca: Optional[str]
    stock: Optional[int]
    unlimited_stock: Optional[int]  # GBP's number where it does not control the stock, only to be told
    stale_stock_at: Optional[datetime]  # when its stock was read, only if that is too long ago to be shown
    costo: Optional[Decimal]
    moneda: Optional[str]


# An item's ERP row is its first company's, as `pcs_entre` reads a PC's category. The columns are named as the catalog's
# (`marca`, `categoria`, `subcategoria_id`), so the view's product filters read them alike.
PARTS = (
    text(f"""
    SELECT parts.item_id, i.item_code AS codigo, i.item_desc AS descripcion, b.brand_desc AS marca,
           c.cat_desc AS categoria, i.subcat_id AS subcategoria_id, s.stock, s.updated_at, cost.costo, cost.moneda
    FROM (
        SELECT DISTINCT cc.componente_item_id AS item_id
        FROM combo_componentes cc
        WHERE cc.cantidad > 0
          AND NOT EXISTS (SELECT 1 FROM productos_erp p WHERE p.item_id = cc.componente_item_id)
          AND (SELECT pc.cat_id FROM tb_item pc WHERE pc.item_id = cc.combo_item_id ORDER BY pc.comp_id LIMIT 1) = :cat_pc
    ) parts
    LEFT JOIN LATERAL (
        SELECT * FROM tb_item t WHERE t.item_id = parts.item_id ORDER BY t.comp_id LIMIT 1
    ) i ON true
    LEFT JOIN tb_brand b ON b.comp_id = i.comp_id AND b.brand_id = i.brand_id
    LEFT JOIN tb_category c ON c.comp_id = i.comp_id AND c.cat_id = i.cat_id
    LEFT JOIN stock_por_deposito s ON s.item_id = parts.item_id AND s.stor_id = :deposito
    LEFT JOIN LATERAL ({lote.sql_componente_actual("parts.item_id")}) cost ON true
""")
    .bindparams(cat_pc=CAT_PC, deposito=DEPOSITO)
    .columns(
        column("item_id", Integer),
        column("codigo", String),
        column("descripcion", String),
        column("marca", String),
        column("categoria", String),
        column("subcategoria_id", Integer),
        column("stock", Integer),
        column("updated_at", DateTime(timezone=True)),
        column("costo", Numeric),
        column("moneda", String),
    )
    .subquery("pc_parts")
)


def pc_bases(db: Session, *conditions: Any) -> list[PcBase]:
    """Every part of a PC without a `productos_erp` row, once each however many PCs share it; only the ones that pass
    `conditions` (over `PARTS.c`)."""
    c = PARTS.c
    columns = (c.item_id, c.codigo, c.descripcion, c.marca, c.stock, c.updated_at, c.costo, c.moneda)
    oldest = datetime.now(timezone.utc) - STOCK_MAX_AGE
    found = []
    for item, codigo, descripcion, marca, stock, read_at, costo, moneda in db.execute(
        select(*columns).where(*conditions).order_by(c.item_id)
    ):
        stale = read_at is not None and read_at < oldest
        unlimited = stock if is_unlimited(stock) else None
        known = None if stale or unlimited is not None else stock
        found.append(
            PcBase(item, codigo, descripcion, marca, known, unlimited, read_at if stale else None, costo, moneda)
        )
    return found
