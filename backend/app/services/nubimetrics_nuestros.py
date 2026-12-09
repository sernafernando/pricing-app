"""Which market models are ours (handoffs/nubimetrics-plan.md, use (a), "que todo tenga que ver con todo").

A Nubimetrics model is one of our products when one of its gtins is our EAN (digits only, leading zeros do not
matter: EAN-13 vs UPC) or its model is our manufacturer code (letters and digits only, case does not matter). Our EAN
and model are the ones the product's ficha shows (`app.services.producto_maestro`): our override in
`productos_propios` first, then the ERP (`productos_erp.codigo`, GBP's `item_vendorCode`). Never by title.

Our side is read live on every answer and never stored with Nubimetrics' cached one, so a product added or relinked
shows at once and no Nubimetrics request is spent on it.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from sqlalchemy import String, bindparam, text
from sqlalchemy.orm import Session

_NUESTROS_SQL = text(r"""
    SELECT item_id, codigo, descripcion, ean, modelo FROM (
        SELECT p.item_id, p.codigo, COALESCE(pp.nombre, p.descripcion) AS descripcion,
               ltrim(regexp_replace(COALESCE(pp.ean, p.codigo, ''), '\D', '', 'g'), '0') AS ean,
               upper(regexp_replace(COALESCE(pp.codigo_fabricante, t.raw ->> 'item_vendorCode', ''),
                                    '[^0-9A-Za-z]', '', 'g')) AS modelo
        FROM productos_erp p
        LEFT JOIN productos_propios pp ON pp.item_id = p.item_id
        LEFT JOIN LATERAL (SELECT ti.raw FROM tb_item ti WHERE ti.item_id = p.item_id ORDER BY ti.comp_id LIMIT 1) t
               ON true
    ) nuestros
    WHERE ean IN :eans OR modelo IN :modelos
    ORDER BY item_id
""").bindparams(
    # Typed, so an empty list (no gtins, or no model) still compares text with text.
    bindparam("eans", expanding=True, type_=String),
    bindparam("modelos", expanding=True, type_=String),
)


def _ean(valor: Any) -> str:
    return re.sub(r"\D", "", str(valor or "")).lstrip("0")


def _modelo(valor: Any) -> str:
    return re.sub(r"[^0-9A-Z]", "", str(valor or "").upper())


def marcar(db: Session, modelos: list[dict[str, Any]]) -> None:
    """Add `nuestro` ({item_id, codigo, descripcion} or None) to each market model, in place. An EAN match wins over a
    model match; among several of ours, the lowest item_id."""
    eans = {_ean(g) for m in modelos for g in m.get("gtins") or []} - {""}
    nombres = {_modelo(m.get("modelo")) for m in modelos} - {""}
    por_ean: dict[str, dict[str, Any]] = {}
    por_modelo: dict[str, dict[str, Any]] = {}
    if eans or nombres:
        filas = db.execute(_NUESTROS_SQL, {"eans": sorted(eans), "modelos": sorted(nombres)}).mappings()
        for fila in filas:
            producto = {"item_id": fila["item_id"], "codigo": fila["codigo"], "descripcion": fila["descripcion"]}
            if fila["ean"] in eans:
                por_ean.setdefault(fila["ean"], producto)
            if fila["modelo"] in nombres:
                por_modelo.setdefault(fila["modelo"], producto)
    for modelo in modelos:
        modelo["nuestro"] = _nuestro(modelo, por_ean, por_modelo)


def _nuestro(
    modelo: dict[str, Any], por_ean: dict[str, dict[str, Any]], por_modelo: dict[str, dict[str, Any]]
) -> Optional[dict[str, Any]]:
    por_gtin = [por_ean[e] for e in (_ean(g) for g in modelo.get("gtins") or []) if e in por_ean]
    if por_gtin:
        return min(por_gtin, key=lambda p: p["item_id"])
    return por_modelo.get(_modelo(modelo.get("modelo")))
