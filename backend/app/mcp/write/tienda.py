"""The two /tienda values the MCP Tienda price tools edit, read the way the screen's own saves compute them.

- Sugerido: the product's suggested markup (`markups_tienda_producto.markup_sugerido`, else its brand's) and the
  Sugerido price, built by the same response builder `PATCH /markups-tienda/productos/{id}/markup-sugerido` answers.
- Web Transferencia: the product's n (`porcentaje_markup_web`), its switches and price; the price for another n comes
  from `web_transferencia.precio_web_previsto`, the computation `PATCH /productos/{id}/web-transferencia` writes.

Everything here only reads (no lock, no write): the plan and its re-check right before apply. No new price math.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from app.mcp import store
from app.models.markup_tienda import MarkupTiendaProducto
from app.models.producto import ProductoERP, ProductoPricing

# The permission each screen save checks (and the plan checks first, read fresh).
PERMISO_SUGERIDO = "productos.gestionar_markups_tienda"
PERMISO_WEB = "productos.toggle_web_transferencia"
PERMISO_MARKUP_MASIVO = "productos.aplicar_markup_masivo"  # the bulk-markup save a first Clásica goes through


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
    # Whether the product has its own row: an undo takes away the row a save created.
    return _sugerido(db, producto, valor, origen) | {"fila_propia": fila is not None}


def sugerido_previsto(db: Session, item_id: int, valor: float) -> dict[str, Any] | None:
    """The Sugerido after the screen saves `valor` on the product (its own row, origin `producto`)."""
    producto = db.query(ProductoERP).filter(ProductoERP.item_id == item_id).first()
    return None if producto is None else _sugerido(db, producto, valor, "producto")


def web_snapshot(db: Session, item_id: int) -> dict[str, Any] | None:
    """The stored Web Transferencia (None = no product). A product without a pricing row yet reads as not
    participating, with the switches the screen's save gives a new row."""
    pricing = db.query(ProductoPricing).filter(ProductoPricing.item_id == item_id).first()
    if pricing is None:
        if db.query(ProductoERP.item_id).filter(ProductoERP.item_id == item_id).first() is None:
            return None
        pricing = ProductoPricing(item_id=item_id, preservar_porcentaje_web=False, web_transf_sigue_clasica=True)
    from app.services.web_transferencia import con_orden_bajo_piso

    return {
        "participa": bool(pricing.participa_web_transferencia),
        "porcentaje_markup": _money(pricing.porcentaje_markup_web),
        "preservar_porcentaje": bool(pricing.preservar_porcentaje_web),
        "sigue_clasica": bool(pricing.web_transf_sigue_clasica),
        "precio": _money(pricing.precio_web_transferencia),
        "markup": _money(pricing.markup_web_real),
        "bajo_piso": bool(con_orden_bajo_piso(db, [item_id])),
    }


def web_previsto(db: Session, item_id: int, porcentaje: float) -> dict[str, Any] | str:
    """{"precio", "markup", "piso"} an order of n = `porcentaje` writes, or why it cannot be computed. `piso`: the
    Setup Markups floor when the order goes under it (it is written at the number asked), else None."""
    from app.services.web_transferencia import leer_ajustes, markup_objetivo, precio_web_previsto

    calculo = precio_web_previsto(db, item_id, porcentaje, bajo_piso=True)
    if isinstance(calculo, str):
        return calculo
    piso = leer_ajustes(db).piso
    if piso is not None and markup_objetivo(calculo.markup_clasica, porcentaje, None) >= piso:
        piso = None  # over the floor: an ordinary save, whose rounding never goes under it
        calculo = precio_web_previsto(db, item_id, porcentaje, bajo_piso=False)
        if isinstance(calculo, str):
            return calculo
    return {"precio": _money(calculo.precio), "markup": _money(calculo.markup_real), "piso": piso}


# ---------------------------------------------------------------- first Clásica load (preview only)


def costo_ars(db: Session, item_id: int) -> float | None:
    """The product's costo SI in pesos as the Sugerido reads it; None when unknown or <= 0 (no first load then)."""
    from app.api.endpoints.markups_tienda import _costo_si_ars

    producto = db.query(ProductoERP).filter(ProductoERP.item_id == item_id).first()
    return None if producto is None else _money(_costo_si_ars(db, producto))


def sin_clasica(db: Session, item_id: int) -> bool:
    """An existing product with cost and no Clásica: its Sugerido (a markup over the Clásica) needs a first one."""
    pricing = db.query(ProductoPricing).filter(ProductoPricing.item_id == item_id).first()
    if pricing is not None and (pricing.precio_lista_ml is not None or pricing.markup_calculado is not None):
        return False
    return costo_ars(db, item_id) is not None


def dias_sin_stock(db: Session, item_id: int) -> int | None:
    """The days without stock at which the daily automatic deletion would take a Clásica loaded today, or None (its
    own rule, read now). Its paused rule is not told: a price saved after the pause persists (owner 23/12)."""
    from app.services.clasica_auto_delete import effective_rules, items_without_stock
    from app.services.ml_daily_metrics.board import BUSINESS_TZ

    rules = effective_rules(db, [item_id])
    if not items_without_stock(db, rules, datetime.now(BUSINESS_TZ).date()):
        return None
    return rules[item_id].stock_days


def sugerido_con_clasica(
    db: Session, item_id: int, markup_clasica: float, markup_sugerido: float | None = None
) -> dict[str, Any] | None:
    """The Sugerido /tienda will show once the product's Clásica markup is `markup_clasica`, with the listing's own
    formula: `markup_sugerido` when the order sets one, else the product's, else its brand's. None without a product."""
    from app.api.endpoints.markups_tienda import _resolver_sugerido_marca
    from app.api.endpoints.productos_shared import computar_precio_sugerido
    from app.services.pricing_calculator import obtener_constantes_pricing, porcentaje_tienda

    producto = db.query(ProductoERP).filter(ProductoERP.item_id == item_id).first()
    if producto is None:
        return None
    fila = db.query(MarkupTiendaProducto).filter(MarkupTiendaProducto.item_id == item_id).first()
    if markup_sugerido is not None:
        valor: float | None = markup_sugerido
    elif fila is not None and fila.activo and fila.markup_sugerido is not None:
        valor = fila.markup_sugerido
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
