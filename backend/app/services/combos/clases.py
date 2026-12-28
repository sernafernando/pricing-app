"""What each combo is: a PC, the variant of a notebook, a pack of one product or a kit. Auditoría de stock, the ABM's
families and the catalogue share it. It lives outside the ML store so the sales worker can use it (design D1)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

from sqlalchemy import Select, select

from app.models.tb_item import TBItem
from app.services.combos.pcs import CAT_PC
from app.services.producto_specs.campos import SUBCATEGORIAS_EXCLUIDAS as NOTEBOOK_ACCESSORY_SUBCATEGORIES

CAT_NOTEBOOK = 46
PC, VARIANTE, PACK, KIT = "pc", "variante", "pack", "kit"


def erp_categories_select(ids: list[int]) -> Select:
    """`(item_id, cat_id, subcat_id)` of `ids` in the ERP item mirror, its first row by company (`comp_id`), as
    `producto_maestro` reads a product's category."""
    return (
        select(TBItem.item_id, TBItem.cat_id, TBItem.subcat_id)
        .where(TBItem.item_id.in_(ids))
        .distinct(TBItem.item_id)
        .order_by(TBItem.item_id, TBItem.comp_id)
    )


@dataclass(frozen=True)
class ComboKind:
    """What a combo is in the audit: `pc`, `variante` / `pack` of `base` (`cantidad` base units each), or `kit`."""

    kind: str
    base: Optional[int] = None
    cantidad: Decimal = Decimal(1)


def is_notebook(category: Optional[tuple[Optional[int], Optional[int]]]) -> bool:
    return category is not None and category[0] == CAT_NOTEBOOK and category[1] not in NOTEBOOK_ACCESSORY_SUBCATEGORIES


def classify_combos(
    components: dict[int, list[tuple[int, Decimal]]],
    categories: dict[int, tuple[Optional[int], Optional[int]]],
    costs: dict[int, Optional[float]],
) -> dict[int, ComboKind]:
    """Each combo of `components` (combo -> [(component, quantity)]), by the rules in the docstring of
    `ml_publications.view.stock_audit`."""
    kinds: dict[int, ComboKind] = {}
    for combo, parts in components.items():
        own = categories.get(combo)
        notebooks = [(item, qty) for item, qty in parts if is_notebook(categories.get(item))]
        if own is not None and own[0] == CAT_PC:
            kinds[combo] = ComboKind(PC)
        elif notebooks:
            item, qty = max(notebooks, key=lambda part: (costs.get(part[0]) or 0, -part[0]))
            kinds[combo] = ComboKind(VARIANTE, item, qty)
        elif len(parts) == 1:
            kinds[combo] = ComboKind(PACK, parts[0][0], parts[0][1])
        else:
            kinds[combo] = ComboKind(KIT)
    return kinds
