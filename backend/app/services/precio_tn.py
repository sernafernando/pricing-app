"""The Tienda Nube price formula, in one place (owner, 16/12).

TN price = `precio_web_transferencia` x (1 + `porcentaje_tarjeta_tn`/100), rounded to a multiple of $10 exactly as the
web and clásica exports round ARS prices (`redondear_a_10`, which those exports call too).
"""

from decimal import Decimal


def redondear_a_10(precio: float | Decimal) -> int:
    """The nearest multiple of 10, as the exports have always rounded ARS prices: Python `round`, so a tie goes to
    the even ten (1025 -> 1020, 1035 -> 1040)."""
    return int(round(precio / 10) * 10)


def precio_tn(precio_web_transferencia: float | Decimal, porcentaje_tarjeta_tn: float | None) -> int:
    """Our TN price from the web transfer price and the TN card percentage (`None` counts as 0), in float like the web
    export (`productos_export.exportar_web_transferencia`)."""
    porcentaje = float(porcentaje_tarjeta_tn or 0)
    return redondear_a_10(float(precio_web_transferencia) * (1 + porcentaje / 100))
