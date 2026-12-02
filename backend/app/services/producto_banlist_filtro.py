"""The banlist exclusion of the product list (`GET /productos`, `GET /productos/tienda`), shared by every endpoint
that must select the same products: the stats cards, `calcular-web-masivo` and the exports. A bulk run must not
rewrite or export products the list hides.

A product is banned when an `activo` `productos_banlist` row names its `item_id`. Banlist rows by EAN cannot match
here: `productos_erp` has no EAN column (the list's former `ProductoERP.ean` branch raised AttributeError as soon as
such a row existed).
"""

from sqlalchemy import exists
from sqlalchemy.sql.elements import ColumnElement

from app.models.producto import ProductoERP
from app.models.producto_banlist import ProductoBanlist


def no_baneado() -> ColumnElement:
    """The criterion on `ProductoERP`: no active banlist row names this product. NOT EXISTS, so no row multiplies."""
    return ~exists().where(ProductoBanlist.item_id == ProductoERP.item_id, ProductoBanlist.activo == True)  # noqa: E712


def excluir_baneados(query):
    """`query` without the banned products."""
    return query.filter(no_baneado())
