"""The banlist exclusion of the product list (`GET /productos`, `GET /productos/tienda`), shared by every endpoint
that must select the same products: the stats cards, `calcular-web-masivo` and the exports. A bulk run must not
rewrite or export products the list hides.

A product is also out when it is not for sale (`en_venta`): inactive (`activo` false), or hidden because its GBP
category moved to one the ERP sync excludes (`oculto_por_categoria`, PRODUCCIÓN, #2738). NULL counts as for sale
(rows inserted without the ORM default). Only the sale paths use it: stock, cost history and the other `activo`
filters keep counting PRODUCCIÓN products.

A product is banned when an `activo` `productos_banlist` row names its `item_id`. Banlist rows by EAN cannot match
here: `productos_erp` has no EAN column (the list's former `ProductoERP.ean` branch raised AttributeError as soon as
such a row existed).
"""

from sqlalchemy import and_, exists
from sqlalchemy.sql.elements import ColumnElement

from app.models.producto import ProductoERP
from app.models.producto_banlist import ProductoBanlist


def en_venta() -> ColumnElement:
    """The criterion on `ProductoERP`: for sale, i.e. `activo` and not `oculto_por_categoria`."""
    return and_(ProductoERP.activo.isnot(False), ProductoERP.oculto_por_categoria.isnot(True))


def sin_banlist() -> ColumnElement:
    """The criterion on `ProductoERP`: no active banlist row names it, for sale or not. NOT EXISTS, so no row
    multiplies. The purchase pickers (sell-in bonus, sell-out) use it alone: they pick PRODUCCIÓN products too."""
    return ~exists().where(ProductoBanlist.item_id == ProductoERP.item_id, ProductoBanlist.activo == True)  # noqa: E712


def no_baneado() -> ColumnElement:
    """The criterion on `ProductoERP`: for sale (`en_venta`), and no active banlist row names it."""
    return and_(en_venta(), sin_banlist())


def excluir_baneados(query):
    """`query` without the banned products."""
    return query.filter(no_baneado())
