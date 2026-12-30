"""«Canceladas en viaje»: the cancelled parcels the messenger has to bring back (`services/cancelled_in_transit`).

Seen with `seguimiento_envios.ver`. Written with that and what already marks a shipment as Retornado: what a reading
answers shows the same as the lists.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Optional, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.api.endpoints.etiquetas_shared import _check_any_permiso, _check_permiso
from app.core.database import get_db
from app.core.sse import sse_publish_bg
from app.models.cancelled_parcel_mark import UNIQUE_MARK
from app.models.usuario import Usuario
from app.schemas.cancelled_in_transit import (
    NO_NUL,
    AnswerOut,
    AssignIn,
    BoardOut,
    ChargeIn,
    DoneOut,
    LooseIn,
    LostIn,
    ReturnIn,
    ScanIn,
    UndoIn,
    View,
)
from app.services.cancelled_in_transit import board, marks, scan
from app.services.combos.componentes import CombosNoSincronizados

router = APIRouter(prefix="/cancelled-in-transit")

T = TypeVar("T")
ShippingId = Annotated[str, Path(min_length=1, max_length=50, pattern=NO_NUL)]


def _reader(db: Session = Depends(get_db), user: Usuario = Depends(get_current_user)) -> Usuario:
    _check_permiso(db, user, "seguimiento_envios.ver")
    return user


def _writer(db: Session = Depends(get_db), user: Usuario = Depends(_reader)) -> Usuario:
    _check_any_permiso(db, user, ["envios_flex.config", "seguimiento_envios.marcar_retornado"])
    return user


def _do(db: Session, what: Callable[[], T]) -> T:
    """What is refused is never committed: the request's session drops it when it closes."""
    try:
        done = what()
        db.commit()
    except marks.Refused as why:
        raise HTTPException(409, str(why)) from why
    except CombosNoSincronizados as why:
        raise HTTPException(503, "Todavía no se cargaron los combos. Probá en unos minutos.") from why
    except IntegrityError as why:
        if UNIQUE_MARK not in str(why.orig):
            raise
        raise HTTPException(409, "Otra persona lo marcó recién. Actualizá la lista.") from why
    if not isinstance(done, AnswerOut) or done.kind in ("back", "progress"):
        # The screens of Envíos show "Retornado" too.
        sse_publish_bg("etiquetas:changed", {"hint": "reload"})
    return done


@router.get("", response_model=BoardOut, summary="Una lista de Canceladas en viaje, con los totales de todas")
def read_board(
    view: View = "waiting",
    carrier_id: Optional[int] = Query(None, ge=0, description="0: sin mensajería cargada"),
    unsure: Optional[bool] = Query(None, description="Solo las que nada más tienen nuestro escaneo, o sin ellas"),
    invoiced: Optional[bool] = None,
    covered: Optional[bool] = None,
    to_settle: bool = False,
    late: bool = False,
    suggest_lost: bool = False,
    today: bool = False,
    search: str = Query("", max_length=100),
    db: Session = Depends(get_db),
    _user: Usuario = Depends(_reader),
) -> BoardOut:
    filters = board.Filters(
        carrier_id=carrier_id,
        unsure=unsure,
        invoiced=invoiced,
        covered=covered,
        to_settle=to_settle,
        late=late,
        suggest_lost=suggest_lost,
        today=today,
        search=search.strip(),
    )
    if view == "loose" and filters != board.Filters(search=filters.search):
        raise HTTPException(422, "Lo que está sin identificar no tiene envío: solo se puede buscar.")
    try:
        return board.read(db, view, filters)
    except CombosNoSincronizados as why:
        raise HTTPException(503, "Todavía no se cargaron los combos. Probá en unos minutos.") from why


@router.post("/scan", response_model=AnswerOut, summary="Pistolear lo que volvió: etiqueta, serie o EAN")
def scan_code(data: ScanIn, db: Session = Depends(get_db), user: Usuario = Depends(_writer)) -> AnswerOut:
    return _do(db, lambda: scan.scan(db, data.code, user, data.current, data.of_another_box))


@router.post("/lost", response_model=DoneOut, summary="Marcar como extraviados")
def mark_lost(data: LostIn, db: Session = Depends(get_db), user: Usuario = Depends(_writer)) -> DoneOut:
    return _do(db, lambda: DoneOut(changed=marks.lost(db, data.shipping_ids, data.note or None, user.id)))


@router.post("/charge", response_model=DoneOut, summary="Facturado a la mensajería, o cubierto: poner o quitar")
def mark_charge(data: ChargeIn, db: Session = Depends(get_db), user: Usuario = Depends(_writer)) -> DoneOut:
    return _do(db, lambda: DoneOut(changed=marks.charge(db, data.shipping_ids, data.kind, data.on, user.id)))


@router.post("/loose", response_model=DoneOut, summary="Anotar algo que volvió sin saber de qué envío")
def add_loose(data: LooseIn, db: Session = Depends(get_db), user: Usuario = Depends(_writer)) -> DoneOut:
    if not (data.code or data.note):
        raise HTTPException(422, "Escribí qué es, así después se encuentra.")
    return _do(db, lambda: DoneOut(changed=scan.note_loose(db, data.code, data.note or None, user)))


@router.post("/loose/{mark_id}/assign", response_model=DoneOut, summary="Elegir de qué envío era")
def assign_loose(
    mark_id: int, data: AssignIn, db: Session = Depends(get_db), user: Usuario = Depends(_writer)
) -> DoneOut:
    _do(db, lambda: marks.assign(db, mark_id, data.shipping_id, user.id))
    return DoneOut(changed=1)


@router.post("/loose/{mark_id}/undo", response_model=DoneOut, summary="Quitar de Sin identificar")
def undo_loose(mark_id: int, db: Session = Depends(get_db), user: Usuario = Depends(_writer)) -> DoneOut:
    _do(db, lambda: marks.not_loose(db, mark_id, user.id))
    return DoneOut(changed=1)


@router.post(
    "/{shipping_id}/return", response_model=AnswerOut, summary="Marcar que volvió ese envío, o decir cómo vino"
)
def mark_returned(
    shipping_id: ShippingId, data: ReturnIn, db: Session = Depends(get_db), user: Usuario = Depends(_writer)
) -> AnswerOut:
    return _do(db, lambda: scan.mark_returned(db, shipping_id, data, user))


@router.post("/{shipping_id}/undo", response_model=DoneOut, summary="Deshacer que volvió, o que se extravió")
def undo(
    shipping_id: ShippingId, data: UndoIn, db: Session = Depends(get_db), user: Usuario = Depends(_writer)
) -> DoneOut:
    take_off = marks.not_returned if data.kind == "returned" else marks.not_lost
    return _do(db, lambda: DoneOut(changed=int(take_off(db, shipping_id, user.id))))
