"""The per-field baseline of a TN variant (tn-vinculaciones S6, `tn_sync_campos`).

When a link is set or changed, TN's current values become the baseline (`valor_tn`) and ours become "our base"
(`valor_nuestro_base`). Nothing is pushed here: TN's value stays the default, and only a later change on our side is
pushed (T3). Values are stored as the text of their Decimal, or NULL.

- `precio`: TN's price from our mirror; ours is `precio_tn_nuestro`.
- `precio_promocional`: TN's promotional price; no base of ours, Pricing has no promo source (L4).
- `stock`: only from a live TN read, when a row joins the pilot (`fijar_base_en_vivo`, T3). TN's NULL stock means
  "infinite"; ours is `productos_erp.stock` (`empuje.stock_pricing`), NULL meaning "unknown". A link change drops
  it: our base belonged to the old item.
- `valor_tn` also follows TN when its value changes without us (`empuje.registrar_externos`); our base never does.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.markup_tienda import TiendaConfig
from app.models.producto import ProductoPricing
from app.models.tienda_nube_producto import TiendaNubeProducto
from app.models.tn_vinculaciones import TnSyncCampo
from app.services.precio_tn import precio_tn

CLAVE_PORCENTAJE_TARJETA = "porcentaje_tarjeta_tn"
CENTAVOS = Decimal("0.01")


def texto(valor: Decimal | int | None) -> str | None:
    """A baseline/log value as stored: the text of the Decimal or int, or NULL."""
    return None if valor is None else str(valor)


def precio_tn_nuestro(db: Session, item_id: int) -> Decimal | None:
    """Our TN price for `item_id`: `precio_tn.precio_tn`, the one TN price formula (web transfer price x
    (1 + `porcentaje_tarjeta_tn`/100), rounded to a multiple of $10 like the web export).

    Only for an item in Web Transferencia with a web price, else `None`. A missing `porcentaje_tarjeta_tn` reads as 0,
    as `GET /markups-tienda/config/{clave}` answers.
    """
    pricing = (
        db.query(ProductoPricing.precio_web_transferencia, ProductoPricing.participa_web_transferencia)
        .filter(ProductoPricing.item_id == item_id)
        .first()
    )
    if pricing is None or pricing.precio_web_transferencia is None or pricing.participa_web_transferencia is not True:
        return None
    porcentaje = db.query(TiendaConfig.valor).filter(TiendaConfig.clave == CLAVE_PORCENTAJE_TARJETA).scalar()
    # Kept in cents like every price we store and send ("1100.00").
    return Decimal(precio_tn(pricing.precio_web_transferencia, porcentaje)).quantize(CENTAVOS)


def _precios_tn(db: Session, tn_variant_id: int) -> tuple[Decimal | None, Decimal | None]:
    """TN's price and promotional price for the variant in our mirror (an active row wins over a duplicate)."""
    fila = (
        db.query(TiendaNubeProducto.price, TiendaNubeProducto.promotional_price)
        .filter(TiendaNubeProducto.variant_id == tn_variant_id)
        .order_by(func.coalesce(TiendaNubeProducto.activo, False).desc(), TiendaNubeProducto.id.desc())
        .first()
    )
    return (fila.price, fila.promotional_price) if fila else (None, None)


def fijar_base(db: Session, tn_variant_id: int, item_id: int) -> None:
    """Reset the variant's price and promo baseline to TN's current values and our current price, and drop its stock
    baseline (our stock base was the previous item's; joining the pilot again sets it). The caller commits."""
    precio, promo = _precios_tn(db, tn_variant_id)
    _guardar(
        db,
        tn_variant_id,
        {
            "precio": (texto(precio), texto(precio_tn_nuestro(db, item_id))),
            "precio_promocional": (texto(promo), None),
        },
    )
    db.query(TnSyncCampo).filter(TnSyncCampo.tn_variant_id == tn_variant_id, TnSyncCampo.campo == "stock").delete(
        synchronize_session=False
    )


def fijar_base_en_vivo(
    db: Session,
    tn_variant_id: int,
    item_id: int,
    *,
    precio_tn: Decimal | None,
    promo_tn: Decimal | None,
    stock_tn: int | None,
    stock_nuestro: int | None,
) -> None:
    """Reset price, promo and stock to TN's live values (read just before) and ours now: a row joins the pilot.
    Nothing is pushed: only a later change on our side is (S6). The caller commits."""
    _guardar(
        db,
        tn_variant_id,
        {
            "precio": (texto(precio_tn), texto(precio_tn_nuestro(db, item_id))),
            "precio_promocional": (texto(promo_tn), None),
            "stock": (texto(stock_tn), texto(stock_nuestro)),
        },
    )


def _guardar(db: Session, tn_variant_id: int, valores: dict[str, tuple[str | None, str | None]]) -> None:
    """Upsert one baseline row per field: (TN's value, our base), stamped now, with no push recorded."""
    existentes = {
        fila.campo: fila
        for fila in db.query(TnSyncCampo).filter(
            TnSyncCampo.tn_variant_id == tn_variant_id, TnSyncCampo.campo.in_(sorted(valores))
        )
    }
    ahora = datetime.now(UTC)
    for campo, (valor_tn, nuestro) in valores.items():
        fila = existentes.get(campo)
        if fila is None:
            fila = TnSyncCampo(tn_variant_id=tn_variant_id, campo=campo)
            db.add(fila)
        fila.valor_tn, fila.valor_nuestro_base, fila.base_el = valor_tn, nuestro, ahora
        fila.empujado_el = fila.empujado_valor = None


def borrar_base(db: Session, tn_variant_id: int) -> None:
    """Drop every baseline field of the variant ("No vincular": it is never pushed)."""
    db.query(TnSyncCampo).filter(TnSyncCampo.tn_variant_id == tn_variant_id).delete(synchronize_session=False)
