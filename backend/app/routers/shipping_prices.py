"""Config Operaciones → Precios Envío: what we charge for a shipment, by zone and size (`services/shipping_prices`).

- `GET /config-operaciones/precios-envio`: the prices in force, the next ones, and what each zone costs us today.
- `PUT`: new prices from a date. The ones before stay as history, and what was already charged does not change.
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permiso
from app.core.database import get_db
from app.models.usuario import Usuario
from app.schemas.shipping_prices import PricesIn, PricesOut
from app.services import shipping_prices

router = APIRouter(
    prefix="/config-operaciones/precios-envio",
    tags=["config-operaciones"],
    dependencies=[Depends(require_permiso("envios_flex.config"))],
)


@router.get("", response_model=PricesOut)
def list_prices(db: Session = Depends(get_db)) -> PricesOut:
    return shipping_prices.table(db)


@router.put("", response_model=PricesOut)
def save_prices(data: PricesIn, db: Session = Depends(get_db), user: Usuario = Depends(get_current_user)) -> PricesOut:
    try:
        shipping_prices.save(db, data.prices, user.id)
    except shipping_prices.PastDate as error:
        raise HTTPException(422, str(error)) from error
    db.commit()
    return shipping_prices.table(db)
