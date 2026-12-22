"""The two /tienda values the MCP Tienda price tools edit, read the way the screen's own saves compute them.

- Sugerido: the product's suggested markup (`markups_tienda_producto.markup_sugerido`, else its brand's) and the
  Sugerido price, built by the same response builder `PATCH /markups-tienda/productos/{id}/markup-sugerido` answers.
- Web Transferencia: the product's n (`porcentaje_markup_web`), its switches and price; the price for another n comes
  from `web_transferencia.precio_web_previsto`, the computation `PATCH /productos/{id}/web-transferencia` writes.

Everything here only reads (no lock, no write): the plan and its re-check right before apply. No new price math.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.mcp import store
from app.models.markup_tienda import MarkupTiendaProducto
from app.models.producto import ProductoERP, ProductoPricing

# The permission each screen save checks (and the plan checks first, read fresh).
PERMISO_SUGERIDO = "productos.gestionar_markups_tienda"
PERMISO_WEB = "productos.toggle_web_transferencia"


def may_edit(db: Session, usuario_id: int, permiso: str) -> bool:
    usuario = store.load_user(db, usuario_id)
    return bool(usuario and usuario.activo and store.has_permission(db, usuario, permiso))


def _money(value: Any) -> float | None:
    return None if value is None else round(float(value), 2)


def _sugerido(db: Session, producto: ProductoERP, valor: float | None, origen: str | None) -> dict[str, Any]:
    from app.api.endpoints.markups_tienda import _build_markup_sugerido_response

    response = _build_markup_sugerido_response(db, producto, producto.item_id, valor, origen)
    return {
        "markup_sugerido": valor,
        "origen": origen,
        "markup_total": _money(response.markup_sugerido_total),
        "precio": _money(response.precio_sugerido_con_iva),
    }


def sugerido_snapshot(db: Session, item_id: int) -> dict[str, Any] | None:
    """The Sugerido as /tienda shows it: the product's active row first, else its brand's (None = no product). A
    product row that exists but is inactive is reported (`fila_inactiva`): the listing ignores it, so a save there
    would not show."""
    from app.api.endpoints.markups_tienda import _resolver_sugerido_marca

    producto = db.query(ProductoERP).filter(ProductoERP.item_id == item_id).first()
    if producto is None:
        return None
    fila = db.query(MarkupTiendaProducto).filter(MarkupTiendaProducto.item_id == item_id).first()
    if fila is not None and not fila.activo:
        return {"fila_inactiva": True}
    if fila is not None and fila.markup_sugerido is not None:
        valor, origen = fila.markup_sugerido, "producto"
    else:
        valor, origen = _resolver_sugerido_marca(db, producto.marca)
    return _sugerido(db, producto, valor, origen)


def sugerido_previsto(db: Session, item_id: int, valor: float) -> dict[str, Any] | None:
    """The Sugerido after the screen saves `valor` on the product (its own row, origin `producto`)."""
    producto = db.query(ProductoERP).filter(ProductoERP.item_id == item_id).first()
    return None if producto is None else _sugerido(db, producto, valor, "producto")


def web_snapshot(db: Session, item_id: int) -> dict[str, Any] | None:
    pricing = db.query(ProductoPricing).filter(ProductoPricing.item_id == item_id).first()
    if pricing is None:
        return None
    return {
        "participa": bool(pricing.participa_web_transferencia),
        "porcentaje_markup": _money(pricing.porcentaje_markup_web),
        "preservar_porcentaje": bool(pricing.preservar_porcentaje_web),
        "sigue_clasica": bool(pricing.web_transf_sigue_clasica),
        "precio": _money(pricing.precio_web_transferencia),
        "markup": _money(pricing.markup_web_real),
    }


def web_previsto(db: Session, item_id: int, porcentaje: float) -> dict[str, Any] | str:
    """{"precio", "markup"} the screen's save would write for n = `porcentaje`, or why it cannot be computed."""
    from app.services.web_transferencia import precio_web_previsto

    calculo = precio_web_previsto(db, item_id, porcentaje)
    if isinstance(calculo, str):
        return calculo
    return {"precio": _money(calculo.precio), "markup": _money(calculo.markup_real)}


# ---------------------------------------------------------------- first Clásica load (preview only)


def costo_ars(db: Session, item_id: int) -> float | None:
    """The product's costo SI in pesos as the Sugerido reads it; None when unknown or <= 0 (no first load then)."""
    from app.api.endpoints.markups_tienda import _costo_si_ars

    producto = db.query(ProductoERP).filter(ProductoERP.item_id == item_id).first()
    return None if producto is None else _money(_costo_si_ars(db, producto))


def sugerido_con_clasica(db: Session, item_id: int, markup_clasica: float) -> dict[str, Any] | None:
    """The Sugerido /tienda will show once the product's Clásica markup is `markup_clasica` (its own Sugerido value,
    else its brand's), with the listing's own formula. None without a product."""
    from app.api.endpoints.markups_tienda import _resolver_sugerido_marca
    from app.api.endpoints.productos_shared import computar_precio_sugerido
    from app.services.pricing_calculator import obtener_constantes_pricing, porcentaje_tienda

    producto = db.query(ProductoERP).filter(ProductoERP.item_id == item_id).first()
    if producto is None:
        return None
    fila = db.query(MarkupTiendaProducto).filter(MarkupTiendaProducto.item_id == item_id).first()
    if fila is not None and fila.activo and fila.markup_sugerido is not None:
        valor: float | None = fila.markup_sugerido
    else:
        valor, _ = _resolver_sugerido_marca(db, producto.marca)
    _, con_iva, total = computar_precio_sugerido(
        costo_ars=costo_ars(db, item_id),
        iva=producto.iva if producto.iva is not None else 21.0,
        markup_clasica=markup_clasica,
        markup_sugerido_valor=valor,
        varios_porcentaje=porcentaje_tienda(obtener_constantes_pricing(db)),
    )
    return {"markup_sugerido": valor, "markup_total": _money(total), "precio": _money(con_iva)}
