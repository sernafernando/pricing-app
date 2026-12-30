"""The lists of «Canceladas en viaje».

- `waiting`: they have to come back, since `parcels.START`. From `LATE_DAYS` on they are late, and from `LOST_DAYS` on
  the screen suggests giving them up; nothing does it by itself.
- `old`: from before. Only to look at: in no count, never late, never lost.
- `back`, `lost`, `loose`: what people said. A lost one delivered in the end is in none: there is nothing to claim. If
  the messenger had been charged for it, it stays until somebody takes that mark off.
- `open`: every one that can still come back, to look for one by hand.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.cancelled_parcel_mark import (
    COVERED,
    INVOICED,
    LOOSE,
    LOST,
    ODOO,
    OTHER_SERIAL,
    RETURNED,
    UNIT,
    CancelledParcelMark,
)
from app.models.logistica import Logistica
from app.models.tb_item import TBItem
from app.models.usuario import Usuario
from app.schemas.cancelled_in_transit import (
    BackOut,
    BoardOut,
    CarrierOut,
    ClaimOut,
    CountsOut,
    LooseOut,
    MarkOut,
    ParcelOut,
    ProductOut,
    View,
)
from app.services.cancelled_in_transit import contents, marks, parcels
from app.services.cancelled_in_transit.contents import Contents
from app.services.cancelled_in_transit.parcels import START, ZONE, Parcel

LATE_DAYS = 7
LOST_DAYS = 30
MOST = 300
# The carrier filter's "none assigned".
NO_CARRIER = 0


@dataclass(frozen=True)
class Filters:
    """`loose` things have no parcel: of these, only the search says something about them."""

    carrier_id: Optional[int] = None
    # True: only those with nothing but our scan. False: without them.
    unsure: Optional[bool] = None
    invoiced: Optional[bool] = None
    covered: Optional[bool] = None
    to_settle: bool = False
    late: bool = False
    suggest_lost: bool = False
    today: bool = False
    search: str = ""


@dataclass
class _Entry:
    parcel: Parcel
    marks: Sequence[CancelledParcelMark]

    def mark(self, kind: str) -> Optional[CancelledParcelMark]:
        return next((mark for mark in self.marks if mark.kind == kind), None)

    @property
    def charged(self) -> bool:
        return bool(self.mark(INVOICED) or self.mark(COVERED))

    @property
    def back_at(self) -> Optional[datetime]:
        mark = self.mark(RETURNED)
        return self.parcel.returned_at or (parcels.aware(mark.created_at) if mark else None)


def read(db: Session, view: View, filters: Filters, now: Optional[datetime] = None) -> BoardOut:
    now = now or datetime.now(UTC)
    lists = _lists(db)
    waiting, lost, back = lists["waiting"], lists["lost"], lists["back"]
    loose = db.scalars(
        select(CancelledParcelMark)
        .where(CancelledParcelMark.kind == LOOSE, CancelledParcelMark.undone_at.is_(None))
        .order_by(CancelledParcelMark.id.desc())
    ).all()
    carriers = _carriers(db, (e.parcel for of in lists.values() for e in of))
    out = BoardOut(
        start=START,
        counts=CountsOut(
            waiting=len(waiting),
            late=sum(e.parcel.days(now) >= LATE_DAYS for e in waiting),
            suggest_lost=sum(e.parcel.days(now) >= LOST_DAYS for e in waiting),
            back_today=sum(_is_today(e, now) for e in back),
            back=len(back),
            to_settle=sum(e.charged for e in back),
            lost=len(lost),
            loose=len(loose),
        ),
        carriers=sorted(carriers.values(), key=lambda c: c.name.lower()),
    )
    if view == "loose":
        out.loose = [
            item for item in _loose(db, loose) if _has_words(filters.search, item.code_read, item.product, item.note)
        ]
        out.total = len(out.loose)
        return out
    entries = [*waiting, *(e for e in lost if not e.parcel.delivered), *lists["old"]] if view == "open" else lists[view]
    entries = [e for e in entries if _fits(e, filters, now)]
    if filters.search or view == "lost":
        found = contents.read(db, [e.parcel for e in entries])
        entries = [e for e in entries if _matches(e, found[e.parcel.shipping_id], filters.search)]
        if view == "lost":
            out.to_invoice = _claims([e for e in entries if not e.charged], found, carriers)
            owed = [e for e in entries if e.mark(INVOICED) and not (e.mark(COVERED) or e.parcel.delivered)]
            out.to_cover = _claims(owed, found, carriers)
    out.total = len(entries)
    out.parcels = _show(db, entries[:MOST], carriers, now)
    return out


def show(db: Session, found: Sequence[Parcel], now: Optional[datetime] = None) -> list[ParcelOut]:
    """Those parcels as the lists show them."""
    said = marks.live(db, [p.shipping_id for p in found])
    entries = [_Entry(p, said.get(p.shipping_id, [])) for p in found]
    return _show(db, entries, _carriers(db, found), now or datetime.now(UTC))


def _lists(db: Session) -> dict[str, list[_Entry]]:
    out, came = (parcels.find(db, returned=returned, delivered=True) for returned in (False, True))
    said = marks.live(db, [p.shipping_id for p in [*out, *came]])
    lists: dict[str, list[_Entry]] = {"waiting": [], "old": [], "lost": [], "back": []}
    for parcel in out:
        entry = _Entry(parcel, said.get(parcel.shipping_id, []))
        lists["lost" if entry.mark(LOST) else "old" if parcel.is_old else "waiting"].append(entry)
    lists["back"] = sorted(
        (_Entry(p, said.get(p.shipping_id, [])) for p in came), key=lambda e: e.back_at or START, reverse=True
    )
    # First those to settle: they were delivered, and the messenger was charged for them.
    lists["lost"].sort(key=lambda e: (e.parcel.delivered is not None, e.mark(LOST).id), reverse=True)
    lists["old"].reverse()
    return lists


# --- Filters -------------------------------------------------------------------------------------------------------


def _is_today(entry: _Entry, now: datetime) -> bool:
    return entry.back_at is not None and entry.back_at.astimezone(ZONE).date() == now.astimezone(ZONE).date()


def _fits(entry: _Entry, f: Filters, now: datetime) -> bool:
    parcel = entry.parcel
    return (
        (f.carrier_id is None or (parcel.carrier_id or NO_CARRIER) == f.carrier_id)
        and (f.unsure is None or (parcel.exit == "scan") == f.unsure)
        and (f.invoiced is None or bool(entry.mark(INVOICED)) == f.invoiced)
        and (f.covered is None or bool(entry.mark(COVERED)) == f.covered)
        and (not f.to_settle or entry.charged)
        and (not f.late or parcel.days(now) >= LATE_DAYS)
        and (not f.suggest_lost or parcel.days(now) >= LOST_DAYS)
        and (not f.today or _is_today(entry, now))
    )


def _matches(entry: _Entry, found: Contents, search: str) -> bool:
    """Every word, in the shipment, the sale, or the name, EAN or serials of its products."""
    what = [entry.parcel.shipping_id, entry.parcel.sale]
    for product in found.products:
        what += [product.name, product.ean, *product.serials]
    return _has_words(search, *what)


def _has_words(search: str, *what: Optional[str]) -> bool:
    text = " ".join(filter(None, what)).lower()
    return all(word in text for word in search.lower().split())


# --- What is shown -------------------------------------------------------------------------------------------------


def _carriers(db: Session, found: Iterable[Parcel]) -> dict[int, CarrierOut]:
    ids = {i for p in found for i in (p.carrier_id, p.now_with) if i is not None}
    rows = db.execute(select(Logistica.id, Logistica.nombre, Logistica.color).where(Logistica.id.in_(ids)))
    return {row.id: CarrierOut(id=row.id, name=row.nombre, color=row.color) for row in rows}


def _claims(
    entries: Sequence[_Entry], found: Mapping[str, Contents], carriers: Mapping[int, CarrierOut]
) -> list[ClaimOut]:
    claims: dict[Optional[int], ClaimOut] = {}
    for entry in entries:
        carrier_id = entry.parcel.carrier_id
        claim = claims.setdefault(carrier_id, ClaimOut(carrier=carriers.get(carrier_id), parcels=0, units=0))
        claim.parcels += 1
        claim.units += found[entry.parcel.shipping_id].units
    return sorted(claims.values(), key=lambda c: (-c.parcels, c.carrier.name if c.carrier else ""))


def _show(db: Session, entries: Sequence[_Entry], carriers: Mapping[int, CarrierOut], now: datetime) -> list[ParcelOut]:
    found = contents.read(db, [e.parcel for e in entries])
    people = _people(
        db,
        {i for e in entries for i in (e.parcel.returned_by_id, *(mark.user_id for mark in e.marks)) if i is not None},
    )

    def said(mark: Optional[CancelledParcelMark]) -> Optional[MarkOut]:
        if mark is None:
            return None
        by = "Odoo" if mark.source == ODOO else people.get(mark.user_id, "")
        return MarkOut(at=parcels.aware(mark.created_at), by=by, note=mark.note)

    out = []
    for entry in entries:
        parcel, inside = entry.parcel, found[entry.parcel.shipping_id]
        days = parcel.days(now)
        lost, units = said(entry.mark(LOST)), [mark for mark in entry.marks if mark.kind == UNIT]
        back = _back(entry, people, lost, any(mark.serial for mark in units))
        out.append(
            ParcelOut(
                shipping_id=parcel.shipping_id,
                sale=parcel.sale,
                products=[
                    ProductOut(
                        name=p.name, ean=p.ean, quantity=p.quantity, needs_serial=p.needs_serial, serials=p.serials
                    )
                    for p in inside.products
                ],
                units_read=len(units),
                units=inside.units,
                carrier=carriers.get(parcel.carrier_id),
                now_with=carriers.get(parcel.now_with),
                left_at=parcel.left_at,
                scanned_by=parcel.scanned_by,
                cancelled_at=parcel.cancelled_at,
                days=days,
                exit=parcel.exit,
                delivered=parcel.delivered,
                old=parcel.is_old,
                suggest_lost=not (parcel.is_old or back or lost) and days >= LOST_DAYS,
                back=back,
                lost=None if back else lost,
                invoiced=said(entry.mark(INVOICED)),
                covered=said(entry.mark(COVERED)),
            )
        )
    return out


def _back(entry: _Entry, people: Mapping[int, str], lost: Optional[MarkOut], serial_read: bool) -> Optional[BackOut]:
    mark = entry.mark(RETURNED)
    if mark is None and not entry.parcel.is_returned:
        return None
    by = entry.parcel.returned_by_id or (mark.user_id if mark else None)
    return BackOut(
        at=entry.back_at or START,
        by=people.get(by, ""),
        note=mark.note if mark else None,
        method=mark.method if mark else None,
        condition=mark.condition if mark else None,
        serial_read=serial_read,
        other_serial=mark.serial if mark and mark.condition == OTHER_SERIAL else None,
        chosen_among=mark.chosen_among if mark else None,
        was_lost=lost,
    )


def _people(db: Session, ids: set[int]) -> dict[int, str]:
    return dict(db.execute(select(Usuario.id, Usuario.nombre).where(Usuario.id.in_(ids))).tuples().all())


def _loose(db: Session, found: Sequence[CancelledParcelMark]) -> list[LooseOut]:
    people = _people(db, {mark.user_id for mark in found})
    items = {mark.item_id for mark in found if mark.item_id}
    names = dict(
        db.execute(select(TBItem.item_id, TBItem.item_desc).where(TBItem.comp_id == 1, TBItem.item_id.in_(items)))
        .tuples()
        .all()
    )
    return [
        LooseOut(
            id=mark.id,
            at=parcels.aware(mark.created_at),
            by=people.get(mark.user_id, ""),
            note=mark.note,
            code_read=mark.code_read,
            product=names.get(mark.item_id),
        )
        for mark in found
    ]
