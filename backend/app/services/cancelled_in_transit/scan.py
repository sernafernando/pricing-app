"""What a code read in the depot means, with the parcel in hand (owner, 30/12: label, serial or EAN, any one is enough).

Label first, then serial, then EAN. A label and a serial name one parcel, so they record at once. An EAN names a product:
it always asks which parcel, even when only one fits. Whatever is read there is a way to finish, and what came is
written down with how it was checked.

`current` is the parcel just recorded: a serial or an EAN read next checks what was inside it.
The callers commit.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.cancelled_parcel_mark import (
    EAN,
    LABEL,
    LOST,
    RETURNED,
    SERIAL,
    TYPED,
    UNIT,
    CancelledParcelMark,
)
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.ml_orders_ops import MlOrdersOps, MlShipmentOps
from app.models.producto import ProductoERP
from app.models.serial_unit import SerialUnit
from app.models.tb_item_serials import TbItemSerial
from app.models.usuario import Usuario
from app.schemas.cancelled_in_transit import AnswerOut, ParcelOut, ReturnIn
from app.services.cancelled_in_transit import board, contents, marks, parcels
from app.services.cancelled_in_transit.contents import Contents, Product
from app.services.cancelled_in_transit.marks import Refused
from app.services.cancelled_in_transit.parcels import ZONE, Parcel

_GBP_COMPANY = 1
# A piece of the number, typed from a torn label.
_PIECE = re.compile(r"\d{4,17}")
_STATES = {
    "pending": "Pendiente",
    "handling": "En preparación",
    "ready_to_ship": "Listo para enviar",
    "shipped": "En camino",
    "delivered": "Entregado",
    "not_delivered": "No entregado",
    "cancelled": "Cancelado",
}


def scan(
    db: Session, code: str, user: Usuario, current: Optional[str] = None, of_another_box: Optional[int] = None
) -> AnswerOut:
    if of_another_box is not None:
        marks.not_unit(db, of_another_box, code, user.id)
    shipping_id, method = _label_of(code)
    if shipping_id is not None:
        answer = _scan_label(db, shipping_id, code, method, user)
        if answer is not None:
            return answer
    if method == LABEL:
        return _unknown(shipping_id or code)
    waiting = parcels.find(db, returned=False)
    inside = contents.read(db, waiting)

    with_serial = [p for p in waiting if inside[p.shipping_id].with_serial(code)]
    if current is not None and (answer := _check(db, current, code, user, is_of_another=bool(with_serial))):
        return answer
    if pieces := _with_piece(waiting, code):
        title = f"Un envío termina en {code}: ¿es éste?" if len(pieces) == 1 else f"Hay {len(pieces)} con {code}"
        return _choose(db, pieces, TYPED, title, "Fijate la mensajería y el producto.")
    if with_serial:
        if len(with_serial) == 1:
            [parcel] = with_serial
            return _unit(db, parcel, inside[parcel.shipping_id], code, SERIAL, user)
        return _choose(db, with_serial, SERIAL, "Esa serie figura en más de un envío: ¿cuál es?", code)
    if with_ean := [p for p in waiting if inside[p.shipping_id].with_ean(code)]:
        name = inside[with_ean[0].shipping_id].with_ean(code).name
        if len(with_ean) == 1:
            title = "Hay un solo envío cancelado con ese producto: ¿es éste?"
            text = f"{name}. El EAN dice qué producto es, no de qué envío vino."
        else:
            title = f"Ese producto está en {len(with_ean)} envíos cancelados: ¿cuál es?"
            text = f"{name}. Elegí la venta. Si la caja tiene serie, pistoleala y no hace falta elegir."
        return _choose(db, with_ean, EAN, title, text)
    if answer := _back_already(db, code):
        return answer
    return _another_unit(db, code, waiting, inside) or _unknown(code)


def mark_returned(db: Session, shipping_id: str, data: ReturnIn, user: Usuario) -> AnswerOut:
    """The person says which parcel it is: chosen, looked for by hand, with another serial, or without all its units."""
    marks.take(db, [shipping_id])
    [parcel] = parcels.find(db, {shipping_id}) or [None]
    if parcel is None:
        return _mark_label(db, shipping_id, data, user)
    inside = contents.read(db, [parcel])[shipping_id]
    if data.condition is None and data.method in (SERIAL, EAN) and data.code_read:
        said = {"chosen_among": data.chosen_among, "note": data.note}
        return _unit(db, parcel, inside, data.code_read, data.method, user, **said)
    return _record(db, parcel, inside, user, **data.model_dump())


def note_loose(db: Session, code: Optional[str], note: Optional[str], user: Usuario) -> int:
    """It came back and nobody knows from which parcel: written down so it is not lost."""
    items = _items_of_serial(db, code) if code else set()
    serial = code if items else None
    if code and not items:
        items = set(db.scalars(select(ProductoERP.item_id).where(func.upper(ProductoERP.codigo) == code.upper())))
    marks.loose(db, user.id, code_read=code, serial=serial, item_id=min(items) if len(items) == 1 else None, note=note)
    return 1


# --- The label -----------------------------------------------------------------------------------------------------


def _label_of(code: str) -> tuple[Optional[str], str]:
    """The QR of the label, or its number: typed, or from the bar code."""
    try:
        data = json.loads(code)
    except ValueError:
        data = None
    if isinstance(data, dict):
        number = data.get("id") or data.get("shipping_id")
        return (str(number) if number else None), LABEL
    if code.upper().startswith("MAN_"):
        return code.upper(), TYPED
    return (code, TYPED) if code.isascii() and code.isdigit() and len(code) >= 8 else (None, TYPED)


def _scan_label(db: Session, shipping_id: str, code: str, method: str, user: Usuario) -> Optional[AnswerOut]:
    """None: it is not a shipment, so the number may be an EAN."""
    marks.take(db, [shipping_id])
    [parcel] = parcels.find(db, {shipping_id}) or [None]
    if parcel is None:
        return _not_cancelled(db, shipping_id)
    inside = contents.read(db, [parcel])[shipping_id]
    return _record(db, parcel, inside, user, method=method, code_read=code)


def _not_cancelled(db: Session, shipping_id: str) -> Optional[AnswerOut]:
    label = db.scalar(select(EtiquetaEnvio).where(EtiquetaEnvio.shipping_id == shipping_id))
    in_ml = db.get(MlShipmentOps, int(shipping_id)) if parcels.is_number(shipping_id) else None
    if label is None and in_ml is None:
        return None
    can_mark = label is not None and not label.retornado
    if label is not None and label.retornado:
        return AnswerOut(
            kind="already",
            tone="warning",
            title="Ese envío ya figura como Retornado",
            text=f"{shipping_id}. No se anotó de nuevo.",
        )
    state = in_ml.status if in_ml is not None else label.manual_status
    where = "en Mercado Libre figura" if in_ml is not None else "figura"
    text = f"{shipping_id}: {where} {_STATES.get(state, state or 'sin estado')}."
    if in_ml is None:
        title = "La venta de ese envío no está anulada"
    else:
        orders = select(MlOrdersOps.status).where(MlOrdersOps.shipping_id == in_ml.shipment_id)
        cancelled = {status == "cancelled" for status in db.scalars(orders)} == {True}
        title = "Ese envío no está cancelado"
        if cancelled and state == "delivered":
            title, text = "Ese envío se entregó", f"{text} Si el cliente lo devolvió, va por RMA."
        elif cancelled:
            title, text = "Ese envío no figura como que haya salido", f"{text} Está cancelado, pero nadie lo pistoleó."
    return AnswerOut(
        kind="not_cancelled", tone="warning", title=title, text=text, can_mark=can_mark, shipping_id=shipping_id
    )


def _mark_label(db: Session, shipping_id: str, data: ReturnIn, user: Usuario) -> AnswerOut:
    """The same as the button "Retornado" of Seguimiento Envíos."""
    if db.scalar(select(EtiquetaEnvio.id).where(EtiquetaEnvio.shipping_id == shipping_id)) is None:
        raise Refused("Ese envío no está en Envíos Flex: anotalo en «Sin identificar».")
    how = data.model_dump(include={"method", "code_read", "condition", "note"})
    if marks.returned(db, shipping_id, user.id, **how) is None:
        text = f"{shipping_id}. No se anotó de nuevo."
        return AnswerOut(kind="already", tone="warning", title="Ese envío ya figura como Retornado", text=text)
    return AnswerOut(
        kind="back", tone="success", title=f"Retornado: {shipping_id}", text="Queda marcado también en Envíos."
    )


# --- Recording -----------------------------------------------------------------------------------------------------


def _record(db: Session, parcel: Parcel, inside: Contents, user: Usuario, **how: Any) -> AnswerOut:
    before = marks.live(db, [parcel.shipping_id]).get(parcel.shipping_id, [])
    if marks.returned(db, parcel.shipping_id, user.id, **(how | _said(before, how))) is None:
        if not how.get("condition"):
            return _already(db, parcel)
        # It was read first, and how it came is told now.
        marks.restate(db, parcel.shipping_id, how["condition"], how.get("note"), how.get("serial"), user.id)
    [shown] = board.show(db, parcels.find(db, {parcel.shipping_id}))
    number, names = parcel.shipping_id, _names(inside)
    was_lost = next((mark for mark in before if mark.kind == LOST), None)
    if how.get("condition"):
        title, text, tone = f"Volvió con diferencia: {number}", f"{names}. Queda en rojo en Volvieron.", "warning"
    elif was_lost is not None:
        title, text, tone = (
            "Apareció: estaba como extraviado",
            f"Envío {number}, {names}. Salió de Extraviados.",
            "success",
        )
    elif parcel.is_old:
        title, tone = f"Volvió el envío {number}, uno de los viejos", "success"
        text = f"{names}. Es de antes de que empezara esta lista. Quedó anotado igual."
    else:
        title, text, tone = f"Volvió el envío {number}", f"{names}. Ya quedó anotado.", "success"
    if shown.back and inside.needs_serial and how.get("method") in (LABEL, TYPED):
        text = f"{text} Si querés confirmar que es la misma unidad, pistoleá la serie."
    return AnswerOut(kind="back", tone=tone, title=title, text=text, settle=_settle(shown), parcel=shown)


def _said(before: Sequence[CancelledParcelMark], how: dict[str, Any]) -> dict[str, Any]:
    """What was told with each unit goes with the whole parcel: that is what the list shows."""
    units = [mark for mark in before if mark.kind == UNIT]
    notes = dict.fromkeys(note for note in (*(mark.note for mark in units), how.get("note")) if note)
    among = how.get("chosen_among") or next((mark.chosen_among for mark in units if mark.chosen_among), None)
    return {"note": ". ".join(notes) or None, "chosen_among": among}


def _unit(
    db: Session,
    parcel: Parcel,
    inside: Contents,
    code: str,
    method: str,
    user: Usuario,
    chosen_among: Optional[int] = None,
    note: Optional[str] = None,
) -> AnswerOut:
    """One of its units. The parcel is back when all of them were read, or when somebody says no more came."""
    marks.take(db, [parcel.shipping_id])
    now = marks.live(db, [parcel.shipping_id]).get(parcel.shipping_id, [])
    if any(mark.kind == RETURNED for mark in now) or parcel.is_returned:
        return _already(db, parcel)
    product = inside.with_serial(code) if method == SERIAL else inside.with_ean(code)
    if product is None:
        raise Refused("Ese código ya no es de ese envío. Pistolealo de nuevo.")
    read = [mark for mark in now if mark.kind == UNIT]
    if (refused := _read_twice(db, parcel, inside, product, code, method, read)) is not None:
        return refused
    marks.unit(
        db,
        parcel.shipping_id,
        user.id,
        method=method,
        code_read=code,
        item_id=product.sold_as,
        serial=code if method == SERIAL else None,
        chosen_among=chosen_among,
        note=note,
    )
    done = len(read) + 1
    if done >= inside.units:
        how = {"method": method, "code_read": code, "item_id": product.sold_as}
        return _record(db, parcel, inside, user, **how)
    [shown] = board.show(db, [parcel])
    return AnswerOut(
        kind="progress",
        tone="warning",
        title=f"Van {done} de {inside.units}: {product.name}",
        text=f"Envío {parcel.shipping_id}. Sigue en la lista hasta que esté completo.",
        settle=_settle(shown),
        parcel=shown,
    )


def _read_twice(
    db: Session, parcel: Parcel, inside: Contents, product: Product, code: str, method: str, read: Sequence
) -> Optional[AnswerOut]:
    of_it = [mark for mark in read if mark.item_id == product.sold_as]
    same = method == SERIAL and any((mark.serial or "").upper() == code.upper() for mark in read)
    if not same and len(of_it) < inside.sold(product.sold_as):
        return None
    [shown] = board.show(db, [parcel])
    text = f"Envío {parcel.shipping_id}. Van {len(read)} de {shown.units}. No se sumó nada."
    title = "Esa serie ya la leíste" if same else f"De {product.name} ya están todas"
    return AnswerOut(kind="progress", tone="warning", title=title, text=text, parcel=shown)


def _check(db: Session, shipping_id: str, code: str, user: Usuario, *, is_of_another: bool) -> Optional[AnswerOut]:
    """A serial or an EAN after its label: what was inside. None: it says nothing about that parcel.

    `is_of_another`: it is the serial of one that has to come back, so the person went on to the next box."""
    marks.take(db, [shipping_id])
    [parcel] = parcels.find(db, {shipping_id}, returned=True) or [None]
    if parcel is None:
        return None
    inside = contents.read(db, [parcel])[shipping_id]
    by_serial, by_ean = inside.with_serial(code), inside.with_ean(code)
    product = by_serial or by_ean
    if product is None:
        if is_of_another:
            return None
        if again := _back_already(db, code):
            return again
        items = _items_of_serial(db, code)
        if (sold := inside.with_item(items)) is None:
            return None
        return _other_serial(db, [parcel], sold, code)
    method = SERIAL if by_serial else EAN
    read = [m for m in marks.live(db, [shipping_id]).get(shipping_id, []) if m.kind == UNIT]
    # The next box may have the same product: nothing in an EAN says it.
    other_box: dict[str, Any] = {"maybe_another_box": method == EAN}
    ask = f"Se tomó como del envío {shipping_id}. Si es otra caja, tocá «Es otra caja»."
    if (refused := _read_twice(db, parcel, inside, product, code, method, read)) is not None:
        # That parcel is back already: what can be done is the same as after its label.
        text = f"{refused.text} {ask}" if method == EAN else refused.text
        return refused.model_copy(update={"kind": "back", "text": text, **other_box})
    serial = code if by_serial else None
    unit = marks.unit(db, shipping_id, user.id, method=method, code_read=code, item_id=product.sold_as, serial=serial)
    [shown] = board.show(db, [parcel])
    title = "Serie correcta" if by_serial else "Es el producto correcto"
    text = f"{product.name}, envío {shipping_id}."
    if by_ean and not by_serial and product.needs_serial:
        text = f"{text} El EAN no dice si es la misma unidad: para eso, la serie."
    elif len(read) + 1 < inside.units:
        text = f"{text} Van {len(read) + 1} de {inside.units}."
    if method == EAN:
        text, other_box["unit_id"] = f"{text} {ask}", unit.id
    return AnswerOut(
        kind="back", tone="success", title=title, text=text, settle=_settle(shown), parcel=shown, **other_box
    )


# --- What is not what was expected ---------------------------------------------------------------------------------


def _with_piece(waiting: Sequence[Parcel], code: str) -> list[Parcel]:
    return [p for p in waiting if p.shipping_id.endswith(code)] if _PIECE.fullmatch(code) else []


def _items_of_serial(db: Session, code: str) -> set[int]:
    in_gbp = select(TbItemSerial.item_id).where(
        TbItemSerial.comp_id == _GBP_COMPANY, TbItemSerial.is_serial.in_({code, code.upper()})
    )
    ours = select(SerialUnit.item_id).where(func.upper(SerialUnit.serial) == code.upper())
    return {i for i in (*db.scalars(in_gbp), *db.scalars(ours)) if i}


def _another_unit(
    db: Session, code: str, waiting: Sequence[Parcel], inside: dict[str, Contents]
) -> Optional[AnswerOut]:
    """A serial we know, of a product that has to come back, but not the unit that left; or a product of none."""
    items = _items_of_serial(db, code)
    if items:
        same = [p for p in waiting if inside[p.shipping_id].with_item(items)]
        if same:
            return _other_serial(db, same, inside[same[0].shipping_id].with_item(items), code)
    known = select(ProductoERP.descripcion).where(
        ProductoERP.item_id.in_(items) if items else func.upper(ProductoERP.codigo) == code.upper()
    )
    name = db.scalar(known.limit(1))
    if name is None:
        return None
    text = f"{name}. No lo pierdas: anotalo y queda en «Sin identificar» hasta saber de dónde vino."
    return AnswerOut(kind="unknown", tone="warning", title="Ese producto no está en ningún envío cancelado", text=text)


def _other_serial(db: Session, found: Sequence[Parcel], product: Product, code: str) -> AnswerOut:
    shown = board.show(db, found)
    text = f"Leíste {code}, de {product.name}, y no es la serie que salió."
    if len(shown) == 1 and product.serials:
        text = f"{product.name}. En el envío {shown[0].shipping_id} salió {', '.join(product.serials)} y leíste {code}."
    return AnswerOut(
        kind="other_serial",
        tone="error",
        title="Es otra unidad: la serie no es la que salió",
        text=text,
        parcel=shown[0] if len(shown) == 1 else None,
        choices=shown,
        method=SERIAL,
    )


def _choose(db: Session, found: Sequence[Parcel], method: str, title: str, text: str) -> AnswerOut:
    return AnswerOut(
        kind="choose", tone="warning", title=title, text=text, choices=board.show(db, found), method=method
    )


def _back_already(db: Session, code: str) -> Optional[AnswerOut]:
    """The serial of one that came back: somebody reads it again."""
    came = parcels.find(db, returned=True)
    inside = contents.read(db, came)
    parcel = next((p for p in reversed(came) if inside[p.shipping_id].with_serial(code)), None)
    return _already(db, parcel) if parcel else None


def _already(db: Session, parcel: Parcel) -> AnswerOut:
    [shown] = board.show(db, parcels.find(db, {parcel.shipping_id}))
    text = f"Envío {parcel.shipping_id}. No se anotó de nuevo."
    if shown.back is not None:
        text = f"Lo marcó {shown.back.by or 'alguien'} el {_day(shown.back.at)}. No se anotó de nuevo."
    return AnswerOut(
        kind="already",
        tone="warning",
        title="Ese envío ya había vuelto",
        text=text,
        settle=_settle(shown),
        parcel=shown,
    )


def _unknown(code: str) -> AnswerOut:
    return AnswerOut(
        kind="unknown",
        tone="warning",
        title="No encontramos ese código",
        text=f"{code[:60]}. Buscá el envío a mano, o anotalo en «Sin identificar» para no perderlo.",
    )


def _settle(parcel: ParcelOut) -> Optional[str]:
    said = [
        f"{what} ({_day(mark.at)}, {mark.by})"
        for what, mark in (("facturado a la mensajería", parcel.invoiced), ("cubierto por ellos", parcel.covered))
        if mark is not None
    ]
    return f"Ya estaba {' y '.join(said)}: hay que arreglarlo con ellos." if said else None


def _names(inside: Contents) -> str:
    sold = [p for p in inside.products if not p.is_part]
    return ", ".join(p.name if p.quantity == 1 else f"{p.name} × {p.quantity}" for p in sold) or "Sin producto"


def _day(at: datetime) -> str:
    return at.astimezone(ZONE).strftime("%d/%m a las %H:%M")
