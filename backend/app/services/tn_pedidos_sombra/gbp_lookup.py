"""GBP's own order of each TN order, read from Pricing's mirror of GBP's order tables (`tb_sale_order_header` and
`tb_sale_order_detail`). Read-only, and independent of GBP's `tb_tiendanube_orders` mirror (which was broken for a while).

GBP's TN module creates its orders as user 50021 and writes the annotation `Orden: <number>  (<tn order id>)` (two
spaces); the TN id is the number in parentheses. The annotation is parsed here, not in SQL, so the same code runs on
every database."""

from __future__ import annotations

import re
from collections.abc import Collection
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.models.sale_order_detail import SaleOrderDetail
from app.models.sale_order_header import SaleOrderHeader
from app.services.tn_pedidos_sombra import constants as c
from app.services.tn_pedidos_sombra.comparison import GbpLine, GbpOrder

# GBP stores its clock as Argentina local time, without a zone.
GBP_TZ = ZoneInfo("America/Argentina/Buenos_Aires")
_TN_ID = re.compile(r"\((\d+)\)")


def tn_id_of(annotation: str | None) -> int | None:
    """The TN order id in the parentheses of GBP's annotation, or None."""
    found = _TN_ID.findall(annotation or "")
    return int(found[-1]) if found else None


def _local(moment: datetime) -> datetime:
    return (moment if moment.tzinfo else moment.replace(tzinfo=GBP_TZ)).astimezone(GBP_TZ).replace(tzinfo=None)


def find_gbp_orders(db: Session, tn_order_ids: Collection[int], since: datetime) -> dict[int, GbpOrder]:
    """GBP's TN-module order of each given TN order id (the newest when GBP made more than one). `since` bounds the
    read: GBP orders created before it are not looked at."""
    wanted = set(tn_order_ids)
    if not wanted:
        return {}
    headers = (
        db.query(SaleOrderHeader)
        .filter(
            SaleOrderHeader.comp_id == c.COMP_ID,
            SaleOrderHeader.user_id == c.GBP_TN_USER_ID,
            SaleOrderHeader.soh_cd >= _local(since),
            SaleOrderHeader.soh_borrado_en_gbp_at.is_(None),
            SaleOrderHeader.soh_internalannotation.like("%(%)%"),
        )
        .order_by(SaleOrderHeader.soh_cd, SaleOrderHeader.soh_id)
        .all()
    )
    found: dict[int, list[SaleOrderHeader]] = {}
    for header in headers:
        tn_id = tn_id_of(header.soh_internalannotation)
        if tn_id in wanted:
            found.setdefault(tn_id, []).append(header)
    if not found:
        return {}
    chosen = {tn_id: matches[-1] for tn_id, matches in found.items()}
    lines_by_key: dict[tuple[int, int], list[GbpLine]] = {}
    for line in (
        db.query(SaleOrderDetail)
        .filter(
            SaleOrderDetail.comp_id == c.COMP_ID,
            SaleOrderDetail.soh_id.in_({header.soh_id for header in chosen.values()}),
            SaleOrderDetail.sod_superseded_at.is_(None),
        )
        .order_by(SaleOrderDetail.sod_id)
        .all()
    ):
        lines_by_key.setdefault((line.bra_id, line.soh_id), []).append(
            GbpLine(item_id=line.item_id, qty=line.sod_qty, price=line.sod_price)
        )
    return {
        tn_id: GbpOrder(
            soh_id=header.soh_id,
            bra_id=header.bra_id,
            cust_id=header.cust_id,
            sm_id=header.sm_id,
            st_id=header.st_id,
            ssos_id=header.ssos_id,
            total=header.soh_total,
            discount=header.soh_discount,
            created_at=header.soh_cd.replace(tzinfo=GBP_TZ) if header.soh_cd else None,
            lines=tuple(lines_by_key.get((header.bra_id, header.soh_id), ())),
            duplicates=len(found[tn_id]),
        )
        for tn_id, header in chosen.items()
    }
