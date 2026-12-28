"""Productos' "Sin MLA" / "Con MLA" over `ProductoERP`: the list, its cards, Tienda, their exports and the mass writes.

The ERP mirror (`tb_mercadolibre_items_publicados`) keeps the row of a deleted publication, so a product read there never
came back to "Sin MLA" (owner, 2026-12-28). What is published is asked of ML's own data (`ml_items`), over our links and
the mirror's: the mirror has publications we have not linked, or linked to another product. Publicaciones ML reads only
our links (`filters.to_publish`) and leaves out every product without stock whose publications were deleted; here the
ones the mirror never had were listed already, and stay."""

from __future__ import annotations

from datetime import datetime
from typing import Iterable, Optional

from sqlalchemy import Select, and_, func, not_, or_, select, true
from sqlalchemy.orm import Query, Session, aliased
from sqlalchemy.sql.elements import ColumnElement

from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado
from app.models.ml_publications import MlItem
from app.models.producto import ProductoERP
from app.services.ml_publications.view.filters import deleted, ever_linked, published_products, sin_mla_banlisted

MIRROR_ACTIVE = 2  # `optval_statusId`; NULL counts as active, as in the `estado_mla` filter


def _mirror_products(item_ids: Optional[list[int]], *, live: bool = False, stored: bool = False) -> Select:
    """The products the mirror has a publication of; with `stored`, one ML's data (`ml_items`) has too; with `live`, one
    that is not deleted: ML's data says it and, of one it does not have, the mirror, while it has it active."""
    mirror, item = MercadoLibreItemPublicado, aliased(MlItem, name="mirror_item")
    found = select(mirror.item_id).where(mirror.mlp_id.isnot(None), mirror.item_id.isnot(None))
    if item_ids is not None:
        found = found.where(mirror.item_id.in_(item_ids))
    if stored:
        return found.join(item, item.item_id == mirror.mlp_publicationID)
    if live:
        there = and_(item.item_id.isnot(None), item.never_existed.isnot(True), not_(deleted(item)))
        active = or_(mirror.optval_statusId == MIRROR_ACTIVE, mirror.optval_statusId.is_(None))
        found = found.outerjoin(item, item.item_id == mirror.mlp_publicationID)
        return found.where(or_(there, and_(item.item_id.is_(None), active)))
    return found


def _nothing_published(item_ids: Optional[list[int]] = None) -> ColumnElement:
    """Neither our links nor the mirror has a publication of the product that is not deleted."""
    return and_(
        ProductoERP.item_id.not_in(published_products(item_ids)),
        ProductoERP.item_id.not_in(_mirror_products(item_ids, live=True)),
    )


def without_mla(item_ids: Optional[list[int]] = None) -> ColumnElement:
    """Nothing of the product is published, and it has stock or the mirror never had a publication of it. `item_ids`:
    the only products asked about, when they are known."""
    # IS TRUE: an unknown stock is not stock, never NULL, or the product would be in neither list
    listed = or_(ProductoERP.item_id.not_in(_mirror_products(item_ids)), ProductoERP.stock > 0)
    return and_(_nothing_published(item_ids), listed).is_(true())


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


def _product_ids(db: Session, item_ids: Optional[list[int]], *where: ColumnElement) -> set[int]:
    if item_ids is not None:
        where = (*where, ProductoERP.item_id.in_(item_ids))
    return {item_id for (item_id,) in db.query(ProductoERP.item_id).filter(*where)}


def all_deleted_ids(db: Session, item_ids: Optional[Iterable[int]] = None) -> set[int]:
    """Of `item_ids` (every product when None), the ones of "Sin MLA" (`without_mla`) that had publications we know were
    deleted: the mark "Publicaciones borradas". One whose only publication ML's data does not have gets no mark."""
    wanted = None if item_ids is None else list(item_ids)
    if wanted == []:
        return set()
    known = or_(ever_linked(ProductoERP), ProductoERP.item_id.in_(_mirror_products(wanted, stored=True)))
    return _product_ids(db, wanted, without_mla(wanted), known)


def stale_mirror_ids(db: Session, item_ids: Optional[Iterable[int]] = None, *, any_stock: bool = False) -> set[int]:
    """Of `item_ids` (every product when None), the ones whose mirror rows are of publications that are not there any
    more: they say nothing of the lists it is published in. Only with stock to publish, unless `any_stock`."""
    wanted = None if item_ids is None else list(item_ids)
    if wanted == []:
        return set()
    stock = true() if any_stock else ProductoERP.stock > 0
    in_mirror = ProductoERP.item_id.in_(_mirror_products(wanted))
    return _product_ids(db, wanted, _nothing_published(wanted), in_mirror, stock)
