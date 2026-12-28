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

# `optval_statusId`; NULL counts as active, as in the `estado_mla` filter. The others: 5 ended, 10 unlinked
MIRROR_ACTIVE = 2
MIRROR_PAUSED = (3, 6)  # paused, paused by force


def _in_mirror(item_ids: Optional[list[int]]) -> Select:
    """The products the mirror has a publication of."""
    mirror = MercadoLibreItemPublicado
    found = select(mirror.item_id).where(mirror.mlp_id.isnot(None), mirror.item_id.isnot(None))
    return found if item_ids is None else found.where(mirror.item_id.in_(item_ids))


def _live_in_mirror(item_ids: Optional[list[int]]) -> Select:
    """The products the mirror has a publication of that is still there. ML's data (`ml_items`) says it. Of one it does
    not have, only the mirror can: active, or paused and not past its end date."""
    mirror, item = MercadoLibreItemPublicado, aliased(MlItem, name="mirror_item")
    there = and_(item.item_id.isnot(None), item.never_existed.isnot(True), not_(deleted(item)))
    status = mirror.optval_statusId
    not_ended = or_(mirror.mlp_endDate.is_(None), mirror.mlp_endDate > func.now())
    assumed = or_(status == MIRROR_ACTIVE, status.is_(None), and_(status.in_(MIRROR_PAUSED), not_ended))
    found = _in_mirror(item_ids).outerjoin(item, item.item_id == mirror.mlp_publicationID)
    return found.where(or_(there, and_(item.item_id.is_(None), assumed)))


def _deleted_in_mirror(item_ids: Optional[list[int]]) -> Select:
    """The products the mirror has a publication of that ML's data says was deleted."""
    item = aliased(MlItem, name="mirror_item")
    found = _in_mirror(item_ids).join(item, item.item_id == MercadoLibreItemPublicado.mlp_publicationID)
    return found.where(item.never_existed.isnot(True), deleted(item))


def _nothing_published(item_ids: Optional[list[int]] = None) -> ColumnElement:
    """Neither our links nor the mirror has a publication of the product that is not deleted."""
    return and_(
        ProductoERP.item_id.not_in(published_products(item_ids)),
        ProductoERP.item_id.not_in(_live_in_mirror(item_ids)),
    )


def without_mla(item_ids: Optional[list[int]] = None) -> ColumnElement:
    """Nothing of the product is published, and it has stock or the mirror never had a publication of it. `item_ids`:
    the only products asked about, when they are known."""
    # IS TRUE: an unknown stock is not stock, never NULL, or the product would be in neither list
    listed = or_(ProductoERP.item_id.not_in(_in_mirror(item_ids)), ProductoERP.stock > 0)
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
    known = or_(ever_linked(ProductoERP), ProductoERP.item_id.in_(_deleted_in_mirror(wanted)))
    return _product_ids(db, wanted, without_mla(wanted), known)


def stale_mirror_ids(db: Session, item_ids: Optional[Iterable[int]] = None, *, any_stock: bool = False) -> set[int]:
    """Of `item_ids` (every product when None), the ones whose mirror rows are of publications that are not there any
    more: they say nothing of the lists it is published in. Only with stock to publish, unless `any_stock`."""
    wanted = None if item_ids is None else list(item_ids)
    if wanted == []:
        return set()
    stock = true() if any_stock else ProductoERP.stock > 0
    in_mirror = ProductoERP.item_id.in_(_in_mirror(wanted))
    return _product_ids(db, wanted, _nothing_published(wanted), in_mirror, stock)
