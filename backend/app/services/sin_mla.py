"""Productos' "Sin MLA" / "Con MLA" over `ProductoERP`: the list, its cards, Tienda, their exports and the mass writes.

The ERP mirror (`tb_mercadolibre_items_publicados`) keeps the row of a deleted publication, so a product read there never
came back to "Sin MLA" (owner, 2026-12-28). Our own links (`ml_item_product_links`) say what is still published, as in
Publicaciones ML (`filters.to_publish`). That screen leaves out every product without stock whose publications were
deleted; here the ones the mirror never had were listed already, and stay."""

from __future__ import annotations

from datetime import datetime
from typing import Iterable, Optional

from sqlalchemy import and_, func, or_, select, true
from sqlalchemy.orm import Query, Session
from sqlalchemy.sql.elements import ColumnElement

from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado
from app.models.producto import ProductoERP
from app.services.ml_publications.view.filters import ever_linked, published_products, sin_mla_banlisted


def without_mla(item_ids: Optional[list[int]] = None) -> ColumnElement:
    """Nothing of the product is published by our links, and either the mirror has no publication of it, or it has stock
    and all of its own were deleted. `item_ids`: the only products asked about, when they are known."""
    mirror = select(MercadoLibreItemPublicado.item_id).where(
        MercadoLibreItemPublicado.mlp_id.isnot(None), MercadoLibreItemPublicado.item_id.isnot(None)
    )
    if item_ids is not None:
        mirror = mirror.where(MercadoLibreItemPublicado.item_id.in_(item_ids))
    lost = and_(ProductoERP.stock > 0, ever_linked(ProductoERP))
    # IS TRUE: an unknown stock is not stock, never NULL, or the product would be in neither list
    return and_(
        ProductoERP.item_id.not_in(published_products(item_ids)), or_(ProductoERP.item_id.not_in(mirror), lost)
    ).is_(true())


def listed_without_mla() -> ColumnElement:
    """Of "Sin MLA": without MLA and not in its ban list."""
    return without_mla() & ~sin_mla_banlisted(ProductoERP)


def filter_by_mla(query: Query, con_mla: Optional[bool]) -> Query:
    """The `con_mla` filter. A product without MLA in the ban list is in neither list."""
    if con_mla is None:
        return query
    return query.filter(~without_mla() if con_mla else listed_without_mla())


def sin_mla_counts(query: Query, new_since: datetime) -> dict[str, int]:
    """The "Sin MLA" card over `query`: each figure counts what its click lists (`filter_by_mla`)."""
    total, with_stock, no_stock, new = (
        query.filter(listed_without_mla())
        .with_entities(
            func.count(),
            func.count().filter(ProductoERP.stock > 0),
            func.count().filter(ProductoERP.stock == 0),
            func.count().filter(ProductoERP.fecha_sync >= new_since),
        )
        .one()
    )
    return {
        "sin_mla_no_banlist": total,
        "sin_mla_con_stock": with_stock,
        "sin_mla_sin_stock": no_stock,
        "sin_mla_nuevos": new,
    }


def all_deleted_ids(db: Session, item_ids: Optional[Iterable[int]] = None) -> set[int]:
    """Of `item_ids` (every product when None), the ones without MLA that had publications, all deleted: the mark
    "Publicaciones borradas"."""
    wanted = None if item_ids is None else list(item_ids)
    if wanted == []:
        return set()
    query = db.query(ProductoERP.item_id).filter(without_mla(wanted), ever_linked(ProductoERP))
    if wanted is not None:
        query = query.filter(ProductoERP.item_id.in_(wanted))
    return {item_id for (item_id,) in query}
