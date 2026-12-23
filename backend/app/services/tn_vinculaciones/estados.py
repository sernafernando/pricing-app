"""The state of one TN variant's link (tn-vinculaciones S2). Pure: no database, no GBP.

Precedence:
Before all: a doubt marked by hand (`marcado_a_mano`, "Marcar duda") stays until a correction, unless GBP dropped
   an imported row's link (then (b) applies).
a) A manual row (`origen='manual'`) keeps its item. `no_vincular` stays. GBP linking another item is a doubt
   (`gbp_distinto_de_manual`, both values kept). Otherwise it is a human decision: no EAN/SKU doubt checks.
b) No GBP link and no manual row: `sin_vincular` for an active TN variant, no row for an inactive one.
c) A GBP link is a doubt when the EAN candidates are several (`ean_ambiguo`), one other item (`ean_distinto`) or none
   (`sin_ean`), or when our SKU link points to another item (`sku_distinto`).
d) Else `falla_gbp` (`ultimos_en_cero`) when GBP's last price, promo and stock are all 0.
e) Else `ok`.

EAN key: `COALESCE(productos_propios.ean, productos_erp.codigo)` vs the TN SKU, both `normalizar_codigo`d. The `-OB`
suffix is kept: an open-box item is a different item from the new one.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from app.services.tn_vinculaciones.gbp import RelacionGbp


MARCADO_A_MANO = "marcado_a_mano"


@dataclass(frozen=True)
class Estado:
    estado: str
    motivo: str | None


@dataclass(frozen=True)
class VinculoActual:
    """The stored row's fields the state depends on."""

    origen: str
    item_id: int | None
    estado: str
    motivo_estado: str | None = None


def normalizar_codigo(valor: str | None) -> str | None:
    """Trimmed, upper case, without leading zeros; `-OB` kept. `None` when nothing is left."""
    if valor is None:
        return None
    return str(valor).strip().upper().lstrip("0") or None


def _en_cero(relacion: RelacionGbp) -> bool:
    valores = (relacion.last_price, relacion.last_promo, relacion.last_stock)
    return all(valor is not None and valor == 0 for valor in valores)


def _duda_ean_sku(gbp_item: int, item_sku: int | None, candidatos_ean: Sequence[int]) -> str | None:
    if len(candidatos_ean) > 1:
        return "ean_ambiguo"
    if len(candidatos_ean) == 1 and candidatos_ean[0] != gbp_item:
        return "ean_distinto"
    if not candidatos_ean:
        return "sin_ean"
    if item_sku is not None and item_sku != gbp_item:
        return "sku_distinto"
    return None


def calcular_estado(
    *,
    relacion: RelacionGbp | None,
    actual: VinculoActual | None,
    activa: bool,
    item_sku: int | None,
    candidatos_ean: Sequence[int],
) -> Estado | None:
    """The variant's state, or `None` when it needs no row (inactive, nobody links it).

    `activa`: the variant is active in our TN mirror. `item_sku`: our mirror's SKU link. `candidatos_ean`: the items
    whose EAN key equals the variant's SKU key.
    """
    manual = actual is not None and actual.origen == "manual"
    marcado = actual is not None and actual.estado == "duda" and actual.motivo_estado == MARCADO_A_MANO
    if marcado and (manual or relacion is not None):
        return Estado("duda", MARCADO_A_MANO)
    if manual:
        if actual.estado == "no_vincular":
            return Estado("no_vincular", None)
        if relacion is not None and relacion.item_id != actual.item_id:
            return Estado("duda", "gbp_distinto_de_manual")
    if relacion is None:
        if manual:
            return Estado("ok", None)
        return Estado("sin_vincular", None) if activa else None
    if not manual:
        motivo = _duda_ean_sku(relacion.item_id, item_sku, candidatos_ean)
        if motivo:
            return Estado("duda", motivo)
    if _en_cero(relacion):
        return Estado("falla_gbp", "ultimos_en_cero")
    return Estado("ok", None)
