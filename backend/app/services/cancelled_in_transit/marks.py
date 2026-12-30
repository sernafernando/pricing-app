"""Writing what people say about a parcel, and taking it off. The callers commit.

"It came back" is one fact with two doors: this screen and the button "Retornado" of Seguimiento Envíos. Whichever is
used, the label and the mark are written together, and either takes it off.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable
from datetime import UTC, datetime
from typing import Optional

from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from app.models.cancelled_parcel_mark import (
    COVERED,
    INVOICED,
    LOOSE,
    LOST,
    RETURNED,
    SHIPMENTS,
    UNIT,
    CancelledParcelMark,
)
from app.models.etiqueta_envio import EtiquetaEnvio
from app.services.cancelled_in_transit import parcels

# OFFSET 0: the order first, and then each turn in that order.
_TURNS = text(
    "SELECT pg_advisory_xact_lock(hashtextextended('cancelled_parcel:' || one.id, 0)) "
    "FROM (SELECT id FROM unnest(CAST(:ids AS text[])) AS id ORDER BY id OFFSET 0) AS one"
)


class Refused(Exception):
    """It cannot be done, and why: to be shown."""


def take(db: Session, shipping_ids: Iterable[str]) -> None:
    """One at a time over each parcel, in order so that two screens never wait for each other."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(_TURNS, {"ids": sorted(set(shipping_ids))})


def live(db: Session, shipping_ids: Collection[str]) -> dict[str, list[CancelledParcelMark]]:
    """The marks in force of each one, in order."""
    rows = db.scalars(
        select(CancelledParcelMark)
        .where(CancelledParcelMark.shipping_id.in_(shipping_ids), CancelledParcelMark.undone_at.is_(None))
        .order_by(CancelledParcelMark.id)
        .execution_options(populate_existing=True)
    )
    out: dict[str, list[CancelledParcelMark]] = defaultdict(list)
    for mark in rows:
        out[mark.shipping_id].append(mark)
    return out


def _has(marks: dict[str, list[CancelledParcelMark]], shipping_id: str, kind: str) -> bool:
    return any(mark.kind == kind for mark in marks.get(shipping_id, []))


def _undo(db: Session, user_id: int, *which) -> int:
    done = db.execute(
        update(CancelledParcelMark)
        .where(CancelledParcelMark.undone_at.is_(None), *which)
        .values(undone_at=datetime.now(UTC), undone_by_id=user_id)
        .execution_options(synchronize_session="fetch")
    )
    return done.rowcount


# --- It came back --------------------------------------------------------------------------------------------------


def returned(db: Session, shipping_id: str, user_id: int, **how) -> Optional[CancelledParcelMark]:
    """None: it was already back, and nothing changes. The caller took it."""
    label = _label(db, shipping_id)
    if (label is not None and label.retornado) or _has(live(db, [shipping_id]), shipping_id, RETURNED):
        return None
    if label is not None:
        label.retornado = True
        label.retornado_at = datetime.now(UTC)
        label.retornado_usuario_id = user_id
    return _add(db, shipping_id, RETURNED, user_id, **how)


def not_returned(db: Session, shipping_id: str, user_id: int) -> bool:
    """It goes back to where it was: to come back, or lost. The units read are read again."""
    take(db, [shipping_id])
    label = _label(db, shipping_id)
    was = label is not None and bool(label.retornado)
    if was:
        label.retornado = None
        label.retornado_at = None
        label.retornado_usuario_id = None
    return _forget_return(db, [shipping_id], user_id) > 0 or was


def _forget_return(db: Session, shipping_ids: Collection[str], user_id: int) -> int:
    mine = CancelledParcelMark.shipping_id.in_(shipping_ids)
    found_from = db.scalars(
        select(CancelledParcelMark.from_id).where(
            mine, CancelledParcelMark.undone_at.is_(None), CancelledParcelMark.from_id.is_not(None)
        )
    ).all()
    undone = _undo(db, user_id, mine, CancelledParcelMark.kind.in_([RETURNED, UNIT]))
    if found_from:
        # What somebody had put in this parcel is again of nobody knows which one.
        db.execute(
            update(CancelledParcelMark)
            .where(CancelledParcelMark.id.in_(found_from))
            .values(undone_at=None, undone_by_id=None)
            .execution_options(synchronize_session="fetch")
        )
    return undone


def from_shipments(db: Session, shipping_ids: Collection[str], is_returned: bool, user_id: int) -> None:
    """The button "Retornado" of Seguimiento Envíos wrote these labels: the marks follow. It took them before that."""
    if not is_returned:
        _forget_return(db, shipping_ids, user_id)
        return
    marks = live(db, shipping_ids)
    known = db.scalars(select(EtiquetaEnvio.shipping_id).where(EtiquetaEnvio.shipping_id.in_(shipping_ids)))
    for shipping_id in known.all():
        if not _has(marks, shipping_id, RETURNED):
            _add(db, shipping_id, RETURNED, user_id, method=SHIPMENTS)


def unit(db: Session, shipping_id: str, user_id: int, **what) -> CancelledParcelMark:
    return _add(db, shipping_id, UNIT, user_id, **what)


def not_unit(db: Session, mark_id: int, code: str, user_id: int) -> None:
    """What was read was of another box. Only that reading: the parcel stays back, with its other units."""
    of_it = (CancelledParcelMark.id == mark_id, CancelledParcelMark.kind == UNIT, CancelledParcelMark.code_read == code)
    if shipping_id := db.scalar(select(CancelledParcelMark.shipping_id).where(*of_it)):
        take(db, [shipping_id])
        _undo(db, user_id, *of_it)


def restate(
    db: Session, shipping_id: str, condition: str, note: Optional[str], serial: Optional[str], user_id: int
) -> None:
    """How it came is told after it was read: the mark is written again with it, and the first one stays undone."""
    now = next((m for m in live(db, [shipping_id]).get(shipping_id, []) if m.kind == RETURNED), None)
    if now is None:
        # Marked as Retornado before these marks existed.
        _add(db, shipping_id, RETURNED, user_id, method=SHIPMENTS, condition=condition, note=note, serial=serial)
        return
    how = {name: getattr(now, name) for name in ("method", "code_read", "item_id", "chosen_among", "from_id")}
    _undo(db, user_id, CancelledParcelMark.id == now.id)
    how |= {"condition": condition, "note": note or now.note, "serial": serial or now.serial}
    _add(db, shipping_id, RETURNED, user_id, **how)


# --- Lost, invoiced and covered ------------------------------------------------------------------------------------


def lost(db: Session, shipping_ids: Collection[str], note: Optional[str], user_id: int) -> int:
    take(db, shipping_ids)
    waiting = {p.shipping_id: p for p in parcels.find(db, set(shipping_ids), returned=False)}
    if gone := set(shipping_ids) - set(waiting):
        raise Refused(f"{', '.join(sorted(gone))}: ya no está entre los que tienen que volver. Actualizá la lista.")
    if old := [i for i, parcel in waiting.items() if parcel.is_old]:
        raise Refused(
            f"{', '.join(old)}: es de antes del {parcels.START:%d/%m}, puede haber vuelto sin que nadie lo marque."
        )
    return _once(db, shipping_ids, LOST, user_id, note=note)


def charge(db: Session, shipping_ids: Collection[str], kind: str, on: bool, user_id: int) -> int:
    """Invoiced to the messenger, or paid by them. Either without the other: they may pay without an invoice.

    It is put on lost ones only, and taken off any: one that turned up is settled by taking it off."""
    assert kind in (INVOICED, COVERED)
    take(db, shipping_ids)
    if not on:
        mine = CancelledParcelMark.shipping_id.in_(shipping_ids)
        return _undo(db, user_id, mine, CancelledParcelMark.kind == kind)
    marks = live(db, shipping_ids)
    waiting = {p.shipping_id: p for p in parcels.find(db, set(shipping_ids), returned=False, delivered=True)}
    if done := sorted(i for i, parcel in waiting.items() if parcel.delivered):
        raise Refused(
            f"{', '.join(done)}: figura como entregado, no hay más que reclamar. Solo se puede quitar la marca."
        )
    if wrong := [i for i in shipping_ids if i not in waiting or not _has(marks, i, LOST)]:
        raise Refused(f"{', '.join(sorted(wrong))}: ya no está entre los extraviados. Actualizá la lista.")
    return _once(db, shipping_ids, kind, user_id)


def not_lost(db: Session, shipping_id: str, user_id: int) -> bool:
    take(db, [shipping_id])
    charged = live(db, [shipping_id])
    if _has(charged, shipping_id, INVOICED) or _has(charged, shipping_id, COVERED):
        raise Refused("Está marcado como facturado o cubierto. Primero quitale esa marca.")
    return _undo(db, user_id, CancelledParcelMark.shipping_id == shipping_id, CancelledParcelMark.kind == LOST) > 0


def _once(db: Session, shipping_ids: Collection[str], kind: str, user_id: int, **more) -> int:
    marks = live(db, shipping_ids)
    new = [i for i in dict.fromkeys(shipping_ids) if not _has(marks, i, kind)]
    for shipping_id in new:
        _add(db, shipping_id, kind, user_id, **more)
    return len(new)


# --- From nobody knows which parcel --------------------------------------------------------------------------------


def loose(db: Session, user_id: int, **what) -> CancelledParcelMark:
    return _add(db, None, LOOSE, user_id, **what)


def assign(db: Session, mark_id: int, shipping_id: str, user_id: int) -> None:
    """Somebody found out which parcel it was."""
    take(db, [shipping_id])
    mark = _loose(db, mark_id)
    if not parcels.find(db, {shipping_id}, returned=False):
        raise Refused("Ese envío ya no está entre los que tienen que volver. Actualizá la lista.")
    how = {name: getattr(mark, name) for name in ("code_read", "item_id", "serial", "note")}
    if returned(db, shipping_id, user_id, method="by_hand", from_id=mark.id, **how) is None:
        raise Refused("Ese envío ya figura como que volvió.")
    _undo(db, user_id, CancelledParcelMark.id == mark.id)


def not_loose(db: Session, mark_id: int, user_id: int) -> None:
    _undo(db, user_id, CancelledParcelMark.id == _loose(db, mark_id).id)


def _loose(db: Session, mark_id: int) -> CancelledParcelMark:
    mark = db.scalar(
        select(CancelledParcelMark)
        .where(
            CancelledParcelMark.id == mark_id,
            CancelledParcelMark.kind == LOOSE,
            CancelledParcelMark.undone_at.is_(None),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if mark is None:
        raise Refused("Eso ya no está en Sin identificar. Actualizá la lista.")
    return mark


# -------------------------------------------------------------------------------------------------------------------


def _label(db: Session, shipping_id: str) -> Optional[EtiquetaEnvio]:
    return db.scalar(
        select(EtiquetaEnvio)
        .where(EtiquetaEnvio.shipping_id == shipping_id)
        .with_for_update(of=EtiquetaEnvio)
        .execution_options(populate_existing=True)
    )


def _add(db: Session, shipping_id: Optional[str], kind: str, user_id: int, **more) -> CancelledParcelMark:
    mark = CancelledParcelMark(shipping_id=shipping_id, kind=kind, user_id=user_id, **more)
    db.add(mark)
    db.flush()
    return mark
