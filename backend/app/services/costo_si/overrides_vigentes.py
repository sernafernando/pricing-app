"""Which costo SI override is in force for a product on a day (owner L69-L74): the one shared reader.

The costo SI engine (sell in exclusions, `se_actualiza`) and the sell out allocator (sell out exclusions) both ask
"what override governs this product on this day?" through here, so the two never disagree on the window.

An override governs from its `fecha_desde` (a whole day) up to the day before the next override of the same product;
two on the same day: the later one (higher id) wins and the earlier one governs nothing. A removed one (`anulado_at`)
does not exist. The last one governs with no end.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Dict, FrozenSet, Iterable, List, Optional, Sequence

from sqlalchemy.orm import Session

from app.models.costo_si import CostoSiOverride

# The load modes of a sell in line, as stored (`sell_in_bonos_marca.alcance`, plus 'productos' from the tactical
# screen) and as the app labels them (TacticalLinea.jsx `ALCANCES`). A bono stores Productos as 'modelos'; a
# per-purchase sell in (`sell_in_compras`) is a Factura.
SELL_IN_ALCANCES = {"productos": "Productos", "marca": "Marca", "categoria": "Categoría", "factura": "Factura"}
ALCANCE_DE_BONO = {"modelos": "productos", "marca": "marca", "categoria": "categoria", "factura": "factura"}
ALCANCE_COMPRA = "factura"

# Sell out campaign kinds, as stored (`sell_out_campanas.tipo`) and as the app labels them (SellOutCampanaForm.jsx).
SELL_OUT_TIPOS = {"por_unidad": "Por unidad", "porcentaje": "Porcentaje", "monto_total": "Monto total"}


@dataclass(frozen=True)
class OverrideVigente:
    id: int
    item_id: int
    desde: date
    hasta: Optional[date]  # exclusive: the next override's day; None = no end
    costo: Decimal
    moneda: str
    se_actualiza: bool
    sell_in_alcances_excluidos: FrozenSet[str]
    sell_in_bonos_excluidos: FrozenSet[int]
    sell_in_compras_excluidas: FrozenSet[int]
    sell_out_tipos_excluidos: FrozenSet[str]
    sell_out_campanas_excluidas: FrozenSet[int]

    def rige(self, dia: date) -> bool:
        return self.desde <= dia and (self.hasta is None or dia < self.hasta)

    def excluye_bono(self, bono_id: int, alcance: str) -> bool:
        """A sell in line from `sell_in_bonos_marca` (its stored `alcance`) does not apply here."""
        return (
            bono_id in self.sell_in_bonos_excluidos or ALCANCE_DE_BONO.get(alcance) in self.sell_in_alcances_excluidos
        )

    def excluye_compra(self, compra_id: int) -> bool:
        """A per-purchase sell in (`sell_in_compras.id`) does not apply here."""
        return compra_id in self.sell_in_compras_excluidas or ALCANCE_COMPRA in self.sell_in_alcances_excluidos

    def excluye_campana(self, campana_id: int, tipo: str) -> bool:
        """A sell out campaign does not count for this product's sales here."""
        return campana_id in self.sell_out_campanas_excluidas or tipo in self.sell_out_tipos_excluidos


def _lista(valor) -> FrozenSet:
    # Postgres returns a list; the SQLite test DB (ARRAY remapped to JSON) may hold a list or, from a server default,
    # an empty object. Anything that is not a list is empty.
    return frozenset(valor) if isinstance(valor, (list, tuple)) else frozenset()


def ventanas(filas: Sequence[CostoSiOverride]) -> List[OverrideVigente]:
    """The governing windows of ONE product's active overrides, oldest first."""
    activas = sorted((f for f in filas if f.anulado_at is None), key=lambda f: (f.fecha_desde, f.id))
    # Same day: only the last one governs.
    por_dia: Dict[date, CostoSiOverride] = {}
    for f in activas:
        por_dia[f.fecha_desde] = f
    dias = sorted(por_dia)
    salida = []
    for i, dia in enumerate(dias):
        f = por_dia[dia]
        salida.append(
            OverrideVigente(
                id=f.id,
                item_id=f.item_id,
                desde=dia,
                hasta=dias[i + 1] if i + 1 < len(dias) else None,
                costo=Decimal(f.costo),
                moneda=f.moneda,
                se_actualiza=bool(f.se_actualiza),
                sell_in_alcances_excluidos=_lista(f.sell_in_alcances_excluidos),
                sell_in_bonos_excluidos=_lista(f.sell_in_bonos_excluidos),
                sell_in_compras_excluidas=_lista(f.sell_in_compras_excluidas),
                sell_out_tipos_excluidos=_lista(f.sell_out_tipos_excluidos),
                sell_out_campanas_excluidas=_lista(f.sell_out_campanas_excluidas),
            )
        )
    return salida


def de_items(db: Session, item_ids: Iterable[int]) -> Dict[int, List[OverrideVigente]]:
    """The governing windows per product, for the given products (only those with an active override appear)."""
    ids = sorted(set(item_ids))
    if not ids:
        return {}
    filas = (
        db.query(CostoSiOverride)
        .filter(CostoSiOverride.item_id.in_(ids), CostoSiOverride.anulado_at.is_(None))
        .order_by(CostoSiOverride.item_id, CostoSiOverride.fecha_desde, CostoSiOverride.id)
        .all()
    )
    por_item: Dict[int, List[CostoSiOverride]] = {}
    for f in filas:
        por_item.setdefault(f.item_id, []).append(f)
    return {item: ventanas(fs) for item, fs in por_item.items()}


def vigente(ventanas_item: Sequence[OverrideVigente], dia: date) -> Optional[OverrideVigente]:
    """The override governing `dia` among one product's windows, or None."""
    for v in ventanas_item:
        if v.rige(dia):
            return v
    return None
