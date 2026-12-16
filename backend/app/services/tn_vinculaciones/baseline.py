"""The per-field baseline of a TN variant (tn-vinculaciones S6, `tn_sync_campos`).

When a link is set or changed, TN's current values become the baseline (`valor_tn`) and ours become "our base"
(`valor_nuestro_base`). Nothing is pushed here: TN's value stays the default, and only a later change on our side is
pushed (T3). Values are stored as the text of their Decimal, or NULL.

- `precio`: TN's price from our mirror; ours is `precio_tn_nuestro`.
- `precio_promocional`: TN's promotional price; no base of ours, Pricing has no promo source (L4).
- Stock is T3's: its baseline needs a live TN read.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.markup_tienda import TiendaConfig
from app.models.producto import ProductoPricing
from app.models.tienda_nube_producto import TiendaNubeProducto
from app.models.tn_vinculaciones import TnSyncCampo

CLAVE_PORCENTAJE_TARJETA = "porcentaje_tarjeta_tn"
CENTAVOS = Decimal("0.01")


def _texto(valor: Decimal | None) -> str | None:
    return None if valor is None else str(valor)


def precio_tn_nuestro(db: Session, item_id: int) -> Decimal | None:
    """Our TN price for `item_id`: the web transfer price x (1 + `porcentaje_tarjeta_tn`/100), half up to cents.

    The same derivation as the TN publisher (`usePublishPricing.js`): only for an item in Web Transferencia with a web
    price, else `None`. A missing `porcentaje_tarjeta_tn` reads as 0, as `GET /markups-tienda/config/{clave}` answers.
    """
    pricing = (
        db.query(ProductoPricing.precio_web_transferencia, ProductoPricing.participa_web_transferencia)
        .filter(ProductoPricing.item_id == item_id)
        .first()
    )
    if pricing is None or pricing.precio_web_transferencia is None or pricing.participa_web_transferencia is not True:
        return None
    porcentaje = db.query(TiendaConfig.valor).filter(TiendaConfig.clave == CLAVE_PORCENTAJE_TARJETA).scalar() or 0
    base = Decimal(str(pricing.precio_web_transferencia))
    return (base * (1 + Decimal(str(porcentaje)) / 100)).quantize(CENTAVOS, rounding=ROUND_HALF_UP)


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
    """Reset the variant's price and promo baseline to TN's current values and our current price. The caller commits."""
    precio, promo = _precios_tn(db, tn_variant_id)
    valores = {
        "precio": (_texto(precio), _texto(precio_tn_nuestro(db, item_id))),
        "precio_promocional": (_texto(promo), None),
    }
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
