"""Which costo SI override is in force for a product on a day (owner L69-L74): the one shared reader.

The costo SI engine (sell in exclusions, `se_actualiza`) and the sell out allocator (sell out exclusions) both ask
"what override governs this product on this day?" through here, so the two never disagree on the window.

An override governs from its `fecha_desde` (a whole day) up to the day before the next override of the same product;
two on the same day: the later one (higher id) wins and the earlier one governs nothing. A removed one (`anulado_at`)
does not exist. The last one governs with no end. In the costo SI walk an override typed on its own day resets the
average from the instant it was typed (`momento`, like a GBP manual change), so the later of the two has the last
word that day; a back-dated one (typed on a later day) resets it from 00:00 of its day.
"""

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Dict, FrozenSet, Iterable, List, Optional, Sequence

from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.models.costo_si import CostoSiOverride

# The load modes of a sell in line, as stored (`sell_in_bonos_marca.alcance`, plus 'productos' from the tactical
# screen) and as the app labels them (TacticalLinea.jsx `ALCANCES`). A bono stores Productos as 'modelos'. A sell in
# loaded directly in Compras (`sell_in_compras`, `origen = 'manual'`) is a Factura; the purchase an invoice-based line
# generates (`origen = 'bono_marca'`) answers to its line's own Alcance and id, like the line itself.
SELL_IN_ALCANCES = {"productos": "Productos", "marca": "Marca", "categoria": "Categoría", "factura": "Factura"}
ALCANCE_DE_BONO = {"modelos": "productos", "marca": "marca", "categoria": "categoria", "factura": "factura"}
ALCANCE_COMPRA = "factura"

# Local time, as GBP's mirror stores its timestamps (`fuentes.ZONA`; not imported: `fuentes` imports this module).
ZONA = ZoneInfo("America/Argentina/Buenos_Aires")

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
    # When it was typed, local and naive like GBP's timestamps, if typed on `desde` itself; None: back-dated.
    momento: Optional[datetime] = None

    def rige(self, dia: date) -> bool:
        return self.desde <= dia and (self.hasta is None or dia < self.hasta)

    def excluye_bono(self, bono_id: int, alcance: str) -> bool:
        """A sell in line from `sell_in_bonos_marca` (its stored `alcance`) does not apply here."""
        return (
            bono_id in self.sell_in_bonos_excluidos or ALCANCE_DE_BONO.get(alcance) in self.sell_in_alcances_excluidos
        )

    def excluye_compra(self, compra_id: int, bono_id: Optional[int] = None, alcance: Optional[str] = None) -> bool:
        """A Compras sell in (`sell_in_compras.id`) does not apply here. One an invoice-based line generated
        (`bono_id`, the line's stored `alcance`) is that line: excluded by its Alcance or its id (`excluye_bono`), not
        by Factura."""
        if compra_id in self.sell_in_compras_excluidas:
            return True
        if bono_id is not None:
            return self.excluye_bono(bono_id, alcance or "")
        return ALCANCE_COMPRA in self.sell_in_alcances_excluidos

    def no_aplica_bono(self, bono_id: int, alcance: str) -> bool:
        """A sell in line does not apply to this product while this override governs: fijo drops every one, else the
        ones it excludes (`excluye_bono`). The one rule the costo SI walk and the invoice-based cap share."""
        return not self.se_actualiza or self.excluye_bono(bono_id, alcance)

    def excluye_campana(self, campana_id: int, tipo: str) -> bool:
        """A sell out campaign does not count for this product's sales here."""
        return campana_id in self.sell_out_campanas_excluidas or tipo in self.sell_out_tipos_excluidos


def _lista(valor) -> FrozenSet:
    # Postgres returns a list; the SQLite test DB (ARRAY remapped to JSON) may hold a list or, from a server default,
    # an empty object. Anything that is not a list is empty.
    return frozenset(valor) if isinstance(valor, (list, tuple)) else frozenset()


def _momento(f: CostoSiOverride) -> Optional[datetime]:
    """The local instant it was typed when that was on its own `fecha_desde`, else None (back-dated)."""
    creado = f.created_at
    if creado is None:
        return None
    if creado.tzinfo is None:  # a backend that drops the zone stores UTC (`now()`)
        creado = creado.replace(tzinfo=timezone.utc)
    local = creado.astimezone(ZONA).replace(tzinfo=None)
    return local if local.date() == f.fecha_desde else None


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
                momento=_momento(f),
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


def vigente_en(
    ventanas_item: Sequence[OverrideVigente], dia: date, instante: Optional[datetime]
) -> Optional[OverrideVigente]:
    """The override governing a sell in applied on `dia` at `instante` (local, naive; None: no instant known). One
    typed on `dia` itself (`momento`) governs from that instant, like its reset in the costo SI walk (`engine._antes`:
    the reset goes before a purchase whose goods entered at or after it, or with no goods entry): before it, the
    previous window still does (or none). A back-dated one governs the whole day."""
    v = vigente(ventanas_item, dia)
    if v is None or v.momento is None or v.desde != dia or instante is None or v.momento <= instante:
        return v
    k = next(i for i, x in enumerate(ventanas_item) if x is v)
    return ventanas_item[k - 1] if k > 0 else None
