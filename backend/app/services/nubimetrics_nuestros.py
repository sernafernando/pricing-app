"""Which market models are ours (handoffs/nubimetrics-plan.md, use (a), "que todo tenga que ver con todo").

A Nubimetrics model is one of our products when one of its gtins is our EAN (8 to 14 digits; leading zeros do not
matter: EAN-13 vs UPC; a code with letters or dashes is never an EAN) or its model is our manufacturer code (letters
and digits only, case does not matter, at least `MODELO_MINIMO` of them so "AX" never names a product). Our EAN
and model are the ones the product's ficha shows (`app.services.producto_maestro`): our override in
`productos_propios` first, then the ERP (`productos_erp.codigo`, GBP's `item_vendorCode`). Never by title.

Our side is read live on every answer and never stored with Nubimetrics' cached one, so a product added or relinked
shows at once and no Nubimetrics request is spent on it. If our side cannot be read, every model says `nuestro` =
None and the market answer (already paid for) still goes out.

Cost: both sides compare normalized values (trimmed digits without leading zeros; letters and digits of the model),
so each is one scan of `productos_erp` with its override (and GBP's vendor code for the model), run only when the
answer has EANs or models. No index can serve a normalized comparison; it is one read per market answer.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Optional

from sqlalchemy import String, bindparam, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

MODELO_MINIMO = 4

# Our EAN as the ficha shows it, trimmed, only when it is 8 to 14 digits, compared without leading zeros: the same
# normalization as the market's gtins (`_ean`), so no stored form (spaces, zeros, any length) is missed.
_POR_EAN = text(r"""
    SELECT item_id, codigo, descripcion, ean FROM (
        SELECT p.item_id, p.codigo, COALESCE(pp.nombre, p.descripcion) AS descripcion,
               btrim(COALESCE(pp.ean, p.codigo)) AS valor,
               ltrim(btrim(COALESCE(pp.ean, p.codigo)), '0') AS ean
        FROM productos_erp p
        LEFT JOIN productos_propios pp ON pp.item_id = p.item_id
    ) nuestros
    WHERE valor ~ '^[0-9]{8,14}$' AND ean IN :eans
    ORDER BY item_id
""").bindparams(bindparam("eans", expanding=True, type_=String))

_POR_MODELO = text(r"""
    SELECT item_id, codigo, descripcion, modelo FROM (
        SELECT p.item_id, p.codigo, COALESCE(pp.nombre, p.descripcion) AS descripcion,
               upper(regexp_replace(COALESCE(pp.codigo_fabricante, t.vendor_code, ''),
                                    '[^0-9A-Za-z]', '', 'g')) AS modelo
        FROM productos_erp p
        LEFT JOIN productos_propios pp ON pp.item_id = p.item_id
        -- GBP's vendor code of each item, from its lowest company: one pass over tb_item joined by hash. A per-row
        -- LATERAL (ORDER BY comp_id LIMIT 1) walked the (comp_id, item_id) key once per product: 28 s at 60k rows.
        LEFT JOIN (
            SELECT DISTINCT ON (ti.item_id) ti.item_id, ti.raw ->> 'item_vendorCode' AS vendor_code
            FROM tb_item ti
            ORDER BY ti.item_id, ti.comp_id
        ) t ON t.item_id = p.item_id
    ) nuestros
    WHERE modelo IN :modelos
    ORDER BY item_id
""").bindparams(bindparam("modelos", expanding=True, type_=String))


def _ean(valor: Any) -> str:
    """A gtin as an EAN without leading zeros, or "" when it is not 8 to 14 digits."""
    v = str(valor or "").strip()
    return v.lstrip("0") if re.fullmatch(r"\d{8,14}", v) else ""


def _modelo(valor: Any) -> str:
    """A model's letters and digits, upper case, or "" when fewer than `MODELO_MINIMO`."""
    v = re.sub(r"[^0-9A-Z]", "", str(valor or "").upper())
    return v if len(v) >= MODELO_MINIMO else ""


def _producto(fila: Any) -> dict[str, Any]:
    return {"item_id": fila["item_id"], "codigo": fila["codigo"], "descripcion": fila["descripcion"]}


def _leer(db: Session, eans: set[str], nombres: set[str]) -> tuple[dict[str, Any], dict[str, Any]]:
    por_ean: dict[str, dict[str, Any]] = {}
    por_modelo: dict[str, dict[str, Any]] = {}
    if eans:
        for fila in db.execute(_POR_EAN, {"eans": sorted(eans)}).mappings():
            if fila["ean"] in eans:
                por_ean.setdefault(fila["ean"], _producto(fila))
    if nombres:
        for fila in db.execute(_POR_MODELO, {"modelos": sorted(nombres)}).mappings():
            por_modelo.setdefault(fila["modelo"], _producto(fila))
    return por_ean, por_modelo


def marcar(db: Session, modelos: list[dict[str, Any]]) -> None:
    """Add `nuestro` ({item_id, codigo, descripcion} or None) to each market model, in place. An EAN match wins over a
    model match; among several of ours, the lowest item_id. A failure reading ours leaves every one None (logged)."""
    eans = {_ean(g) for m in modelos for g in m.get("gtins") or []} - {""}
    nombres = {_modelo(m.get("modelo")) for m in modelos} - {""}
    por_ean: dict[str, dict[str, Any]] = {}
    por_modelo: dict[str, dict[str, Any]] = {}
    if eans or nombres:
        try:
            # A savepoint: a failed read never leaves the caller's transaction aborted.
            with db.begin_nested():
                por_ean, por_modelo = _leer(db, eans, nombres)
        except SQLAlchemyError:
            logger.exception("Nubimetrics: could not read which market models are ours; nuestro = None")
            por_ean, por_modelo = {}, {}
    for modelo in modelos:
        modelo["nuestro"] = _nuestro(modelo, por_ean, por_modelo)


def _nuestro(
    modelo: dict[str, Any], por_ean: dict[str, dict[str, Any]], por_modelo: dict[str, dict[str, Any]]
) -> Optional[dict[str, Any]]:
    por_gtin = [por_ean[e] for e in (_ean(g) for g in modelo.get("gtins") or []) if e in por_ean]
    if por_gtin:
        return min(por_gtin, key=lambda p: p["item_id"])
    nombre = _modelo(modelo.get("modelo"))
    return por_modelo.get(nombre) if nombre else None
