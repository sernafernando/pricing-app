"""Seriar productos: each unit that arrived gets the maker's serial (odoo-roadmap I), with `deposito.load_serials`.

- GET    /serial-units/purchases               the purchases with units without serial
- GET    /serial-units/purchases/{pedido_id}   one of them ("N12" if made in Pricing), line by line
- POST   /serial-units/purchases/{pedido_id}   one scan: one serial on one line
- DELETE /serial-units/{unit_id}               a serial loaded by mistake
- GET    /serial-units/products                the products with units without serial
- POST   /serial-units/file                    a TXT or an Excel: how it would be, or loading it (`save`)
- GET    /serial-units/file-example            an Excel to fill in

Nothing here writes in GBP. Off until `scripts/serials_switch` turns it on.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from pydantic import TypeAdapter, ValidationError
from sqlalchemy.orm import Session

from app.api.deps import require_permiso
from app.core.database import get_db
from app.core.exceptions import ErrorCode, api_error
from app.models.usuario import Usuario
from app.schemas.serial_units import (
    Choice,
    FileOut,
    PurchaseId,
    PurchaseOut,
    PurchasesOut,
    RejectedOut,
    ScanIn,
    ScanOut,
    WaitingProduct,
)
from app.services import serial_files, serial_loading, serial_units
from app.services.combos.componentes import MENSAJE_COMBOS_NO_SINCRONIZADOS, CombosNoSincronizados
from app.services.serial_units import NewOrder, PurchaseLine, SerialsRefused, purchase_of

router = APIRouter(prefix="/serial-units", tags=["Seriar productos"])
_may = require_permiso(serial_loading.PERMISSION)
_CHOICES = TypeAdapter(dict[int, Choice])
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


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
    user: Usuario = Depends(_may),
) -> PurchasesOut:
    """The purchases that wait for serials; `enabled` false while it is turned off."""
    with _answers(db):
        return serial_loading.purchases(db, q.strip(), new=serial_loading.sees_new(db, user))


@router.get("/purchases/{pedido_id}", response_model=PurchaseOut)
def read_purchase(pedido_id: PurchaseId, db: Session = Depends(get_db), user: Usuario = Depends(_may)) -> PurchaseOut:
    """Its products that need a serial, with the serials each one has."""
    with _answers(db):
        return serial_loading.purchase(db, purchase_of(pedido_id), new=serial_loading.sees_new(db, user))


@router.post("/purchases/{pedido_id}", response_model=ScanOut)
def scan(pedido_id: PurchaseId, data: ScanIn, db: Session = Depends(get_db), user: Usuario = Depends(_may)) -> ScanOut:
    """One serial for one unit of the line: it is in stock from now on. A serial that can't go in comes back with its
    reason (`rejected`); 409 when the line takes no more."""
    with _answers(db):
        purchase, new = purchase_of(pedido_id), serial_loading.sees_new(db, user)
        serial_loading.purchase(db, purchase, new)  # refuses a purchase that is not of this screen
        serial_loading.check_operator(db, data.operador_id)
        of = {"supplier_order_id": purchase.id} if isinstance(purchase, NewOrder) else {"pedido_id": purchase}
        line = PurchaseLine(**{"pedido_id": None, **of, **data.line.model_dump()})
        loaded = serial_units.load(db, line, [data.serial], user, data.operador_id)
        if loaded.units:
            serial_files.settle(db, purchase, user)
        after = serial_loading.purchase(db, purchase, new)
        db.commit()
        rejected = loaded.rejected[0] if loaded.rejected else None
        in_gbp = next(iter(loaded.in_gbp.values()), None)
        return ScanOut(
            purchase=after,
            rejected=RejectedOut(serial=rejected.serial, code=rejected.code, reason=rejected.reason)
            if rejected
            else None,
            notice=in_gbp,
        )


@router.get("/products", response_model=list[WaitingProduct])
def list_products(
    q: str = Query("", max_length=100, description="Name or EAN"),
    db: Session = Depends(get_db),
    user: Usuario = Depends(_may),
) -> list[WaitingProduct]:
    """The products with units without serial, to choose the one of a file."""
    with _answers(db):
        return serial_loading.products(db, q.strip(), new=serial_loading.sees_new(db, user))


@router.post("/file", response_model=FileOut)
def load_file(
    file: UploadFile = File(..., description=".txt or .xlsx"),
    item_id: Optional[int] = Form(None, description="The product of the whole file; empty: a product per column"),
    pedido_id: Optional[PurchaseId] = Form(None, description="The purchase the screen was opened from"),
    choices: str = Form("{}", description='What was answered, by column from 0: {"4": {"item_id": 1, "pedido_id": 2}}'),
    operador_id: Optional[int] = Form(None),
    save: bool = Form(False, description="Without it, it only says how it would be"),
    db: Session = Depends(get_db),
    user: Usuario = Depends(_may),
) -> FileOut:
    """What goes in and what doesn't, with its reason, product by product."""
    try:
        answered = _CHOICES.validate_json(choices)
    except ValidationError as exc:
        raise api_error(422, ErrorCode.VALIDATION_ERROR, "No se entendió lo elegido") from exc
    content = file.file.read(serial_files.MAX_BYTES + 1)
    with _answers(db):
        serial_loading.check_operator(db, operador_id)
        return serial_files.load_file(
            db,
            file.filename or "",
            content,
            user,
            item_id=item_id,
            pedido_id=pedido_id,
            choices=answered,
            operador_id=operador_id,
            save=save,
        )


@router.get("/file-example")
def file_example(multiple: bool = False, _user: Usuario = Depends(_may)) -> Response:
    """Its cells are already text, so Excel changes no serial."""
    name = "ejemplo-series-varios-productos.xlsx" if multiple else "ejemplo-series.xlsx"
    return Response(
        serial_files.example(multiple),
        media_type=_XLSX,
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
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
        purchase = serial_loading.take_out(db, unit_id, user, operador_id)
        serial_files.settle(db, purchase, user)
        # Before saving: it refuses a purchase that is not of this screen, or that this person can't see.
        after = serial_loading.purchase(db, purchase, new=serial_loading.sees_new(db, user))
        db.commit()
        return after
