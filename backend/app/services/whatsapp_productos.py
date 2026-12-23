"""Our products a WhatsApp chat mentions (WhatsApp <-> producto, W1).

In the chat's latest messages (`ULTIMOS`, deleted ones left out) it finds:
- MercadoLibre listings, as an id (`MLA1100000001`) or inside a link (`.../MLA-1100000001-...`), linked to one of our
  products (`ml_item_product_links`, `match_status = 'linked'`; a suggestion is not ours);
- our EANs, as a run of 8 to 14 digits equal to a product's EAN once leading zeros are dropped, with the EAN its ficha
  shows: our own (`productos_propios.ean`) or else the ERP code.

Anything else in the text (phone numbers, amounts, order numbers) matches nothing and is never returned. Each product
comes with its price and stock, the listings named and how many messages named it, the newest mention first.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.ml_publications import MlItemProductLink
from app.models.producto import ProductoERP, ProductoPricing
from app.models.producto_propio import ProductoPropio
from app.models.whatsapp import WhatsappMessage

ULTIMOS = 200
_MLA = re.compile(r"\bMLA-?(\d{6,15})\b", re.IGNORECASE)
_DIGITOS = re.compile(r"(?<!\d)(\d{8,14})(?!\d)")
_LARGOS_EAN = (8, 12, 13, 14)


def _ean(valor: Any) -> str:
    return re.sub(r"\D", "", str(valor or "")).lstrip("0")


def _variantes(eans: set[str]) -> set[str]:
    """Each EAN as it may be stored: without leading zeros and padded to the EAN-8, UPC, EAN-13 and GTIN-14 lengths."""
    return {e.zfill(n) for e in eans for n in _LARGOS_EAN if len(e) <= n} | eans


def mencionados(db: Session, chat_id: int) -> list[dict[str, Any]]:
    """The chat's mentioned products, newest mention first (the caller checks the chat is the user's to read)."""
    mensajes = (
        db.query(WhatsappMessage.id, WhatsappMessage.ts, WhatsappMessage.body)
        .filter(
            WhatsappMessage.chat_id == chat_id,
            WhatsappMessage.body.isnot(None),
            WhatsappMessage.revoked_at.is_(None),
        )
        .order_by(WhatsappMessage.ts.desc(), WhatsappMessage.id.desc())
        .limit(ULTIMOS)
        .all()
    )
    textos = [
        (m.id, m.ts, {f"MLA{n}" for n in _MLA.findall(m.body)}, {_ean(d) for d in _DIGITOS.findall(m.body)} - {""})
        for m in mensajes
    ]
    mlas = {mla for _, _, ms, _ in textos for mla in ms}
    eans = {e for _, _, _, es in textos for e in es}

    por_mla: dict[str, int] = {}
    if mlas:
        filas = db.query(MlItemProductLink.item_id, MlItemProductLink.producto_item_id).filter(
            MlItemProductLink.item_id.in_(mlas),
            MlItemProductLink.match_status == "linked",
            MlItemProductLink.producto_item_id.isnot(None),
        )
        por_mla = {item_id: producto for item_id, producto in filas}

    por_ean: dict[str, int] = {}
    if eans:
        variantes = _variantes(eans)
        filas = (
            db.query(ProductoERP.item_id, ProductoERP.codigo, ProductoPropio.ean)
            .outerjoin(ProductoPropio, ProductoPropio.item_id == ProductoERP.item_id)
            .filter(or_(ProductoERP.codigo.in_(variantes), ProductoPropio.ean.in_(variantes)))
            .order_by(ProductoERP.item_id)
        )
        for item_id, codigo, propio in filas:
            # Our own EAN replaces the ERP code: a code under an override is no longer this product's EAN.
            efectivo = _ean(propio if propio else codigo)
            if efectivo in eans:
                por_ean.setdefault(efectivo, item_id)

    acumulado: dict[int, dict[str, Any]] = {}
    for _id, ts, ms, es in textos:
        productos: dict[int, set[str]] = {}
        for mla in ms:
            if mla in por_mla:
                productos.setdefault(por_mla[mla], set()).add(mla)
        for e in es:
            if e in por_ean:
                productos.setdefault(por_ean[e], set())
        for item_id, nombradas in productos.items():
            a = acumulado.setdefault(item_id, {"mlas": set(), "menciones": 0, "ultima_mencion": ts})
            a["mlas"] |= nombradas
            a["menciones"] += 1
            a["ultima_mencion"] = max(a["ultima_mencion"], ts)
    if not acumulado:
        return []

    datos = (
        db.query(
            ProductoERP.item_id,
            ProductoERP.codigo,
            ProductoERP.descripcion,
            ProductoERP.stock,
            ProductoPropio.nombre,
            ProductoPricing.precio_lista_ml,
        )
        .outerjoin(ProductoPropio, ProductoPropio.item_id == ProductoERP.item_id)
        .outerjoin(ProductoPricing, ProductoPricing.item_id == ProductoERP.item_id)
        .filter(ProductoERP.item_id.in_(acumulado))
    )
    salida = [
        {
            "item_id": d.item_id,
            "codigo": d.codigo,
            "descripcion": d.nombre or d.descripcion,
            "precio_lista_ml": d.precio_lista_ml,
            "stock": d.stock,
            "mlas": sorted(acumulado[d.item_id]["mlas"]),
            "menciones": acumulado[d.item_id]["menciones"],
            "ultima_mencion": acumulado[d.item_id]["ultima_mencion"],
        }
        for d in datos
    ]
    return sorted(salida, key=lambda p: (_orden(p["ultima_mencion"]), -p["item_id"]), reverse=True)


def _orden(ts: datetime) -> float:
    return ts.timestamp()
