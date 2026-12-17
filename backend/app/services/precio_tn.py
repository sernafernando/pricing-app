"""The Tienda Nube price formula, in one place (owner, 16/12).

TN price = `precio_web_transferencia` x (1 + `porcentaje_tarjeta_tn`/100), rounded to a multiple of $10 exactly as the
web and clásica exports round ARS prices (`redondear_a_10`, which those exports call too).
"""

from collections.abc import Iterable
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models.markup_tienda import TiendaConfig
from app.models.producto import ProductoPricing

CLAVE_PORCENTAJE_TARJETA = "porcentaje_tarjeta_tn"
CENTAVOS = Decimal("0.01")


def redondear_a_10(precio: float | Decimal) -> int:
    """The nearest multiple of 10, as the exports have always rounded ARS prices: Python `round`, so a tie goes to
    the even ten (1025 -> 1020, 1035 -> 1040)."""
    return int(round(precio / 10) * 10)


def precio_tn(precio_web_transferencia: float | Decimal, porcentaje_tarjeta_tn: float | None) -> int:
    """Our TN price from the web transfer price and the TN card percentage (`None` counts as 0), in float like the web
    export (`productos_export.exportar_web_transferencia`)."""
    porcentaje = float(porcentaje_tarjeta_tn or 0)
    return redondear_a_10(float(precio_web_transferencia) * (1 + porcentaje / 100))


def porcentaje_tarjeta_tn(db: Session) -> float:
    """The configured `porcentaje_tarjeta_tn`; a missing value reads as 0, as `GET /markups-tienda/config/{clave}`
    answers."""
    valor = db.query(TiendaConfig.valor).filter(TiendaConfig.clave == CLAVE_PORCENTAJE_TARJETA).scalar()
    return float(valor or 0)


def precios_tn_items(
    db: Session, item_ids: Iterable[int | None], porcentaje: float | None = None
) -> dict[int, Decimal | None]:
    """Our TN price per item, kept in cents ("1120.00"), in at most two queries (the pricing rows, then the configured
    percentage only when some item has a price): the ONE place both the Vinculaciones TN pilot (`empuje`, `baseline`)
    and the TN publisher (`GET /tienda-nube-reconcile/precio-tn`) get it from, so the two never diverge (owner, 16/12).

    Only for an item in Web Transferencia with a web price, else `None` (an unknown item too). `porcentaje=None`
    means the configured `porcentaje_tarjeta_tn`; the publisher passes the one the operator edited.
    """
    ids = sorted({item_id for item_id in item_ids if item_id is not None})
    precios: dict[int, Decimal | None] = dict.fromkeys(ids)
    if not ids:
        return precios
    filas = (
        db.query(ProductoPricing.item_id, ProductoPricing.precio_web_transferencia)
        .filter(
            ProductoPricing.item_id.in_(ids),
            ProductoPricing.participa_web_transferencia.is_(True),
            ProductoPricing.precio_web_transferencia.isnot(None),
        )
        .all()
    )
    if filas and porcentaje is None:
        porcentaje = porcentaje_tarjeta_tn(db)
    for item_id, precio_web in filas:
        precios[item_id] = Decimal(precio_tn(precio_web, porcentaje)).quantize(CENTAVOS)
    return precios


def precio_tn_item(db: Session, item_id: int, porcentaje: float | None = None) -> Decimal | None:
    """`precios_tn_items` for one item."""
    return precios_tn_items(db, [item_id], porcentaje)[item_id]
