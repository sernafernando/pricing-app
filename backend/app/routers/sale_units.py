"""Scanning the units of a sale (odoo-roadmap I, captures 7 to 11), for whoever loads it (`ventas_fuera.enter_orders`)
and for the depot (`deposito.load_serials`).

- GET    /sale-units                              the sales with something to scan
- GET    /sale-units/{sale_id}                    one of them, line by line, without prices
- POST   /sale-units/{sale_id}                    one reading: a serial, an EAN or a Prearmado
- POST   /sale-units/{sale_id}/count              several of a product without serial
- DELETE /sale-units/{sale_id}/units/{tick_id}    that serial goes back to the stock
- DELETE /sale-units/{sale_id}/products/{item_id} count that product again, from zero

A serial nobody loaded here is asked to GBP, read only. Off until `scripts/serials_switch` turns it on.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import require_algun_permiso
from app.core.database import get_db
from app.core.exceptions import ErrorCode, api_error
from app.models.usuario import Usuario
from app.schemas.sale_units import AnswerOut, CountIn, SaleUnitsOut, ScanIn, TickedOut, WaitingSalesOut
from app.schemas.ventas_fuera_pedidos import Id
from app.services import document_history, sale_units, serial_loading, ventas_fuera_pedidos
from app.services.combos.componentes import CombosNoSincronizados
from app.services.serial_units import SerialsRefused
from app.services.ventas_pedidos import PedidoNoEncontrado

PERMISSIONS = ["ventas_fuera.enter_orders", serial_loading.PERMISSION]

router = APIRouter(prefix="/sale-units", tags=["Ventas por fuera (pistoleo)"])
_may = require_algun_permiso(PERMISSIONS)


@contextmanager
def _answers(db: Session) -> Iterator[None]:
    try:
        yield
    except SerialsRefused as exc:
        db.rollback()
        raise api_error(409, ErrorCode.CONFLICT, str(exc)) from exc
    except (serial_loading.SerialsOff, PedidoNoEncontrado) as exc:
        db.rollback()
        text = str(exc) if isinstance(exc, serial_loading.SerialsOff) else "Esa venta no existe."
        raise api_error(404, ErrorCode.NOT_FOUND, text) from exc
    except ventas_fuera_pedidos.VendedorAjeno as exc:
        raise api_error(403, ErrorCode.INSUFFICIENT_PERMISSIONS, str(exc)) from exc
    except CombosNoSincronizados as exc:
        db.rollback()
        raise api_error(503, ErrorCode.MISSING_CONFIGURATION, sale_units.NO_PARTS) from exc


def _saved(db: Session, user: Usuario, sale_id: int, answer: AnswerOut | None = None) -> TickedOut:
    """Save it, and tell the screens with that sale open."""
    db.commit()
    document_history.publish(document_history.SALES_ORDER, sale_id)
    return TickedOut(sale=sale_units.read(db, ventas_fuera_pedidos.exigir_acceso(db, user, sale_id)), answer=answer)


@router.get("", response_model=WaitingSalesOut)
def list_sales(db: Session = Depends(get_db), user: Usuario = Depends(_may)) -> WaitingSalesOut:
    """The sales that wait for their units; `enabled` false while it is turned off."""
    with _answers(db):
        return sale_units.waiting(db, user)


@router.get("/{sale_id}", response_model=SaleUnitsOut)
def read_sale(sale_id: Id, db: Session = Depends(get_db), user: Usuario = Depends(_may)) -> SaleUnitsOut:
    """What has to be scanned in it, and what already was."""
    with _answers(db):
        return sale_units.read(db, ventas_fuera_pedidos.exigir_acceso(db, user, sale_id))


@router.post("/{sale_id}", response_model=TickedOut)
def scan(sale_id: Id, data: ScanIn, db: Session = Depends(get_db), user: Usuario = Depends(_may)) -> TickedOut:
    """One reading. A wrong one is an answer too, not an error: `answer` says what it was and what to do."""
    with _answers(db):
        ventas_fuera_pedidos.exigir_acceso(db, user, sale_id)
        return _saved(db, user, sale_id, sale_units.scan(db, sale_id, data.code, user, data.item_id))


@router.post("/{sale_id}/count", response_model=TickedOut)
def count(sale_id: Id, data: CountIn, db: Session = Depends(get_db), user: Usuario = Depends(_may)) -> TickedOut:
    """Several units of a product without serial; it is written down who counted them. 409: they are too many."""
    with _answers(db):
        ventas_fuera_pedidos.exigir_acceso(db, user, sale_id)
        answer = sale_units.count(db, sale_id, data.item_id, data.quantity, data.by_hand, user)
        return _saved(db, user, sale_id, answer)


@router.delete("/{sale_id}/units/{tick_id}", response_model=TickedOut)
def take_out(sale_id: Id, tick_id: Id, db: Session = Depends(get_db), user: Usuario = Depends(_may)) -> TickedOut:
    """That unit is not of this sale: it can go in another one."""
    with _answers(db):
        ventas_fuera_pedidos.exigir_acceso(db, user, sale_id)
        sale_units.take_out(db, sale_id, tick_id, user)
        return _saved(db, user, sale_id)


@router.delete("/{sale_id}/products/{item_id}", response_model=TickedOut)
def start_over(sale_id: Id, item_id: Id, db: Session = Depends(get_db), user: Usuario = Depends(_may)) -> TickedOut:
    """Nothing of that product without serial is counted any more."""
    with _answers(db):
        ventas_fuera_pedidos.exigir_acceso(db, user, sale_id)
        sale_units.start_over(db, sale_id, item_id, user)
        return _saved(db, user, sale_id)
