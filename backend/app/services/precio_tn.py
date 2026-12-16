"""The Tienda Nube price formula, in one place (owner, 16/12).

TN price = `precio_web_transferencia` x (1 + `porcentaje_tarjeta_tn`/100), rounded to a multiple of $10 exactly as the
web and clásica exports round ARS prices (`redondear_a_10`, which those exports call too).
"""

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


def precio_tn_item(db: Session, item_id: int, porcentaje: float | None = None) -> Decimal | None:
    """Our TN price for `item_id`, kept in cents ("1120.00"): the ONE place both the Vinculaciones TN pilot
    (`baseline.precio_tn_nuestro`) and the TN publisher (`GET /tienda-nube-reconcile/precio-tn`) get it from, so the
    two never diverge (owner, 16/12).

    Only for an item in Web Transferencia with a web price, else `None`. `porcentaje=None` means the configured
    `porcentaje_tarjeta_tn`; the publisher passes the one the operator edited.
    """
    pricing = (
        db.query(ProductoPricing.precio_web_transferencia, ProductoPricing.participa_web_transferencia)
        .filter(ProductoPricing.item_id == item_id)
        .first()
    )
    if pricing is None or pricing.precio_web_transferencia is None or pricing.participa_web_transferencia is not True:
        return None
    if porcentaje is None:
        porcentaje = porcentaje_tarjeta_tn(db)
    return Decimal(precio_tn(pricing.precio_web_transferencia, porcentaje)).quantize(CENTAVOS)
