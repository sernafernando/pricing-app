"""What the ERP's stock numbers mean.

`STOCK_SENTINEL`: GBP stores 99999999 as the available stock of an item that does not control stock (virtual or
unlimited). It is not a quantity: no real stock comes near it, and one such product was worth USD 35.8 thousand million
in the Auditoría de stock (2026-12-23). Nothing that counts or values stock may add it.
"""

from __future__ import annotations

from typing import Optional

STOCK_SENTINEL: int = 99999999


def is_unlimited(stock: Optional[int]) -> bool:
    """`stock` is GBP's "does not control stock" value (or beyond it), not units."""
    return stock is not None and stock >= STOCK_SENTINEL
