"""Is a GBP document already counted in another channel (MercadoLibre or Tienda Nube)? THE one answer the live loader
(`operaciones.planificar`) asks before a document becomes a por fuera sale (incident 11/12, owner: "Nothing may be
lost and no doc may count in two channels").

- Tienda Nube: the document's `ct_transaction` is in `ventas_tienda_nube_metricas`.
- MercadoLibre: any ML order id the document links to is in `ml_ventas_metricas.ml_order_id` (compared as text). A
  document links to its orders by (verified read-only on prod over the 58 historic ML-series documents):
  1. `tb_commercial_transactions.mlo_id` -> `tb_mercadolibre_orders_header.mlorder_id`;
  2. its lines' `tb_item_transactions.it_note2` holding `Orden#<order id>` (one per line, maybe);
  3. `tb_sale_order_header.soh_mlid` of its sale order (`ct_soh_bra_id`, `ct_soh_id`), when present.

The ML series (`DF_SERIES_ML`, df 129-132 "merc" / "Dep Full") are read by the loader like any por fuera series: a
document of them counted in ML is not por fuera; one that is not (or links to no order: "sin vínculo") is.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Iterable, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

# GBP's MercadoLibre invoice series (comp 1): "Fc A 00003 Grupo Gauss merc", "Fc B 00003 Grupo Gauss Merc", "Fc A 0003
# Dep Full mercad", "Fc B 00003 Dep Full Merca". Not in `agregar_metricas_fuera_ml.DF_PERMITIDOS` (other readers keep
# that list as is); the live loader reads them too and asks `canales` per document.
DF_SERIES_ML: tuple[int, ...] = (129, 130, 131, 132)

TN = "tn"
ML = "ml"
# How a document links to an ML order (the order of preference when several match).
VIA_ORDEN, VIA_NOTA, VIA_PEDIDO = "orden", "nota", "pedido"
VIAS = (VIA_ORDEN, VIA_NOTA, VIA_PEDIDO)
_ORDEN = re.compile(r"Orden#(\d+)")


@dataclass
class Canal:
    """What other channel knows of one GBP document."""

    # ML order id -> how the document links to it (`VIAS`)
    ordenes: dict[str, str] = field(default_factory=dict)
    # The link of the first order found in ML metrics (by `VIAS`), None when none is
    en_ml: Optional[str] = None
    en_tn: bool = False

    @property
    def contado_en(self) -> Optional[str]:
        """The channel that already counts the document (`TN`, `ML`), None when none does."""
        if self.en_tn:
            return TN
        return ML if self.en_ml is not None else None


def _filas(db: Session, sql: str, **params: object) -> list:
    return list(db.execute(text(sql), params))


def canales(db: Session, cts: Iterable[int]) -> dict[int, Canal]:
    """The other-channel facts of each GBP document of `cts` (comp 1): five queries, whatever their number."""
    cts = sorted(set(cts))
    salida: dict[int, Canal] = defaultdict(Canal)
    if not cts:
        return {}
    for ct, orden in _filas(
        db,
        "SELECT ct.ct_transaction, moh.mlorder_id FROM tb_commercial_transactions ct"
        " JOIN tb_mercadolibre_orders_header moh ON moh.mlo_id = ct.mlo_id"
        " WHERE ct.comp_id = 1 AND ct.ct_transaction = ANY(:cts) AND moh.mlorder_id IS NOT NULL",
        cts=cts,
    ):
        salida[ct].ordenes.setdefault(str(orden).strip(), VIA_ORDEN)
    for ct, nota in _filas(
        db,
        "SELECT ct_transaction, it_note2 FROM tb_item_transactions"
        " WHERE comp_id = 1 AND ct_transaction = ANY(:cts) AND it_note2 LIKE '%Orden#%'",
        cts=cts,
    ):
        for orden in _ORDEN.findall(nota or ""):
            salida[ct].ordenes.setdefault(orden, VIA_NOTA)
    for ct, mlid in _filas(
        db,
        "SELECT ct.ct_transaction, soh.soh_mlid FROM tb_commercial_transactions ct"
        " JOIN tb_sale_order_header soh ON soh.comp_id = ct.comp_id AND soh.bra_id = ct.ct_soh_bra_id"
        " AND soh.soh_id = ct.ct_soh_id"
        " WHERE ct.comp_id = 1 AND ct.ct_transaction = ANY(:cts) AND COALESCE(btrim(soh.soh_mlid), '') <> ''",
        cts=cts,
    ):
        salida[ct].ordenes.setdefault(str(mlid).strip(), VIA_PEDIDO)
    ordenes = sorted({o for canal in salida.values() for o in canal.ordenes})
    en_ml = (
        {
            str(o).strip()
            for (o,) in _filas(
                db, "SELECT DISTINCT ml_order_id FROM ml_ventas_metricas WHERE ml_order_id = ANY(:ids)", ids=ordenes
            )
        }
        if ordenes
        else set()
    )
    for canal in salida.values():
        vias = {via for orden, via in canal.ordenes.items() if orden in en_ml}
        canal.en_ml = next((via for via in VIAS if via in vias), None)
    for (ct,) in _filas(
        db, "SELECT DISTINCT ct_transaction FROM ventas_tienda_nube_metricas WHERE ct_transaction = ANY(:cts)", cts=cts
    ):
        salida[ct].en_tn = True
    return {ct: salida.get(ct, Canal()) for ct in cts}


def contado_en_otro_canal(db: Session, cts: Iterable[int]) -> dict[int, str]:
    """THE decision: the GBP documents of `cts` already counted in another channel, with that channel (`TN`, `ML`).
    Such a document is not a por fuera sale."""
    return {ct: canal.contado_en for ct, canal in canales(db, cts).items() if canal.contado_en is not None}
