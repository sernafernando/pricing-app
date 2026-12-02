"""The Tienda Nube filter of the product list (`GET /productos`, `GET /productos/tienda`), shared by every endpoint
that must select the same products: the stats cards, `calcular-web-masivo` and the exports.

It reads `tienda_nube_productos` (the synced store), never `productos_pricing.descuento_tiendanube`, which nothing
fills. A product is "in Tienda Nube" when it has an `activo` row; "with discount" when one of those rows has a
`promotional_price` above 0.
"""

from typing import Optional

from sqlalchemy import and_, exists, or_
from sqlalchemy.sql.elements import ColumnElement

from app.models.producto import ProductoERP
from app.models.tienda_nube_producto import TiendaNubeProducto


def _en_tienda_nube(*condiciones) -> ColumnElement:
    return exists().where(
        and_(TiendaNubeProducto.item_id == ProductoERP.item_id, TiendaNubeProducto.activo == True, *condiciones)  # noqa: E712
    )


def filtro_tienda_nube(
    con_descuento: Optional[bool], sin_descuento: Optional[bool], no_publicado: Optional[bool]
) -> Optional[ColumnElement]:
    """The criterion on `ProductoERP` for the three Tienda Nube flags, or None when none is set.

    The first flag set wins (con_descuento, then sin_descuento, then no_publicado), as the list always read them.
    EXISTS, not a join: a product with several matching variants is still one row, so counts stay exact.
    - con_descuento: an active Tienda Nube row with `promotional_price > 0`.
    - sin_descuento: an active Tienda Nube row without `promotional_price` (NULL or 0).
    - no_publicado: stock above 0 and no active Tienda Nube row.
    """
    if con_descuento:
        return _en_tienda_nube(
            TiendaNubeProducto.promotional_price.isnot(None), TiendaNubeProducto.promotional_price > 0
        )
    if sin_descuento:
        return _en_tienda_nube(
            or_(TiendaNubeProducto.promotional_price.is_(None), TiendaNubeProducto.promotional_price == 0)
        )
    if no_publicado:
        return and_(ProductoERP.stock > 0, ~_en_tienda_nube())
    return None


def aplicar_filtro_tienda_nube(
    query, con_descuento: Optional[bool], sin_descuento: Optional[bool], no_publicado: Optional[bool]
):
    """`query` narrowed by `filtro_tienda_nube`; unchanged when no flag is set."""
    criterio = filtro_tienda_nube(con_descuento, sin_descuento, no_publicado)
    return query if criterio is None else query.filter(criterio)
