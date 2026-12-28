"""Seriar productos: each unit that arrived gets the maker's serial (odoo-roadmap I), with `deposito.load_serials`.

- GET    /serial-units/purchases               the purchases with units without serial
- GET    /serial-units/purchases/{pedido_id}   one of them, line by line
- POST   /serial-units/purchases/{pedido_id}   one scan: one serial on one line
- DELETE /serial-units/{unit_id}               a serial loaded by mistake

Nothing here writes in GBP. Off until `scripts/serials_switch` turns it on.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import require_permiso
from app.core.database import get_db
from app.core.exceptions import ErrorCode, api_error
from app.models.usuario import Usuario
from app.schemas.serial_units import PurchaseOut, PurchasesOut, RejectedOut, ScanIn, ScanOut
from app.services import serial_loading, serial_units
from app.services.combos.componentes import MENSAJE_COMBOS_NO_SINCRONIZADOS, CombosNoSincronizados
from app.services.serial_units import PurchaseLine, SerialsRefused

router = APIRouter(prefix="/serial-units", tags=["Seriar productos"])
_may = require_permiso(serial_loading.PERMISSION)


@contextmanager
def _answers(db: Session) -> Iterator[None]:
    try:
        yield
    except SerialsRefused as exc:
        db.rollback()
        raise api_error(409, ErrorCode.CONFLICT, str(exc)) from exc
    except serial_loading.SerialsOff as exc:
        db.rollback()
        raise api_error(404, ErrorCode.NOT_FOUND, str(exc)) from exc
    except CombosNoSincronizados as exc:
        db.rollback()
        raise api_error(503, ErrorCode.MISSING_CONFIGURATION, MENSAJE_COMBOS_NO_SINCRONIZADOS) from exc


@router.get("/purchases", response_model=PurchasesOut)
def list_purchases(
    q: str = Query("", max_length=100, description="Number of the purchase or supplier"),
    db: Session = Depends(get_db),
    _user: Usuario = Depends(_may),
) -> PurchasesOut:
    """The purchases that wait for serials; `enabled` false while it is turned off."""
    with _answers(db):
        return serial_loading.purchases(db, q.strip())


@router.get("/purchases/{pedido_id}", response_model=PurchaseOut)
def read_purchase(pedido_id: int, db: Session = Depends(get_db), _user: Usuario = Depends(_may)) -> PurchaseOut:
    """Its products that need a serial, with the serials each one has."""
    with _answers(db):
        return serial_loading.purchase(db, pedido_id)


@router.post("/purchases/{pedido_id}", response_model=ScanOut)
def scan(pedido_id: int, data: ScanIn, db: Session = Depends(get_db), user: Usuario = Depends(_may)) -> ScanOut:
    """One serial for one unit of the line: it is in stock from now on. A serial that can't go in comes back with its
    reason (`rejected`); 409 when the line takes no more."""
    with _answers(db):
        serial_loading.purchase(db, pedido_id)  # refuses a purchase that is not of this screen
        serial_loading.check_operator(db, data.operador_id)
        line = PurchaseLine(pedido_id=pedido_id, **data.line.model_dump())
        loaded = serial_units.load(db, line, [data.serial], user, data.operador_id)
        after = serial_loading.purchase(db, pedido_id)
        db.commit()
        rejected = loaded.rejected[0] if loaded.rejected else None
        in_gbp = next(iter(loaded.in_gbp.values()), None)
        return ScanOut(
            purchase=after,
            rejected=RejectedOut(serial=rejected.serial, code=rejected.code, reason=rejected.reason)
            if rejected
            else None,
            notice=f"GBP ya tiene esta serie, en {in_gbp}" if in_gbp else None,
        )


@router.delete("/{unit_id}", response_model=PurchaseOut)
def take_out(
    unit_id: int,
    operador_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    user: Usuario = Depends(_may),
) -> PurchaseOut:
    """One unit less in stock, back to "falta seriar". The serial stays in the history."""
    with _answers(db):
        serial_loading.check_operator(db, operador_id)
        pedido_id = serial_loading.take_out(db, unit_id, user, operador_id)
        after = serial_loading.purchase(
            db, pedido_id
        )  # before saving: it refuses a purchase that is not of this screen
        db.commit()
        return after
