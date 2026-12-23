"""Administración → Impuestos, tab "Padrón ARCA" (padron-propio-arca).

- GET /administracion/padron-arca                  switch, periods, progress and how many differences are open
- PUT /administracion/padron-arca/config           switch and periods
- GET /administracion/padron-arca/revisiones       partners whose stored IVA condition differs from ARCA's
- PUT /administracion/padron-arca/revisiones/{id}  mark one as reviewed, or open it again

Reading needs the page's permission (`administracion.ver_proveedores`); the customers' differences are listed and
counted only for who also has `clientes.ver` (the progress is one total of CUITs, customers included). Changing
anything needs `administracion.gestionar_padron`. Nothing here changes an IVA condition.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from app.api.deps import require_permiso
from app.core.database import get_db
from app.models.partner_tax_status import CUSTOMER, OPEN, REVIEWED, SUPPLIER, PartnerTaxReview, PartnerTaxStatus
from app.models.proveedor import Proveedor
from app.models.tb_customer import TBCustomer
from app.models.usuario import Usuario
from app.schemas.partner_tax import (
    PartnerTaxConfigIn,
    PartnerTaxConfigOut,
    PartnerTaxCounts,
    PartnerTaxReviewIn,
    PartnerTaxReviewList,
    PartnerTaxReviewOut,
    PartnerTaxStateOut,
    PartnerType,
    ReviewStatus,
)
from app.services.clientes_condicion_iva import COMP_ID
from app.services.partner_tax import registry, review
from app.services.permisos_service import PermisosService

router = APIRouter(prefix="/administracion/padron-arca", tags=["Administración - Padrón ARCA"])

GONE = "Esa diferencia ya no está en la lista."
PERMISO_VER = "administracion.ver_proveedores"
PERMISO_GESTIONAR = "administracion.gestionar_padron"
PERMISO_CLIENTES = "clientes.ver"


def _visible_types(db: Session, user: Usuario) -> list[str]:
    return [SUPPLIER, CUSTOMER] if PermisosService(db).tiene_permiso(user, PERMISO_CLIENTES) else [SUPPLIER]


def _user_names(db: Session, ids: set[Optional[int]]) -> dict[int, str]:
    known = [i for i in ids if i is not None]
    return dict(db.execute(select(Usuario.id, Usuario.nombre).where(Usuario.id.in_(known))).all()) if known else {}


def _config_out(db: Session, config: registry.Config) -> PartnerTaxConfigOut:
    return PartnerTaxConfigOut(
        enabled=config.enabled,
        ttl_days=config.ttl_days,
        active_days=config.active_days,
        updated_at=config.updated_at,
        updated_by=_user_names(db, {config.updated_by_id}).get(config.updated_by_id),
    )


def _counts(db: Session, config: registry.Config, now: datetime) -> PartnerTaxCounts:
    last_night = select(func.max(PartnerTaxStatus.active_on)).scalar_subquery()
    fresh = PartnerTaxStatus.checked_at > now - config.ttl
    active, up_to_date, failed = db.execute(
        select(
            func.count(),
            func.count().filter(fresh),
            func.count().filter(PartnerTaxStatus.last_error.is_not(None)),
        ).where(PartnerTaxStatus.active_on == last_night)
    ).one()
    return PartnerTaxCounts(
        active=active,
        up_to_date=up_to_date,
        failed=failed,
        last_checked_at=registry.as_utc(db.scalar(select(func.max(PartnerTaxStatus.checked_at)))),
    )


@router.get("", response_model=PartnerTaxStateOut)
def get_state(
    db: Session = Depends(get_db), user: Usuario = Depends(require_permiso(PERMISO_VER))
) -> PartnerTaxStateOut:
    """The switch, the periods and the progress of the last night."""
    config = registry.read_config(db)
    types = _visible_types(db, user)
    return PartnerTaxStateOut(
        config=_config_out(db, config),
        can_manage=PermisosService(db).tiene_permiso(user, PERMISO_GESTIONAR),
        can_see_customers=CUSTOMER in types,
        counts=_counts(db, config, datetime.now(UTC)),
        open_reviews=review.count_by_status(db, types).get(OPEN, 0),
    )


@router.put("/config", response_model=PartnerTaxConfigOut)
def put_config(
    data: PartnerTaxConfigIn,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso(PERMISO_GESTIONAR)),
) -> PartnerTaxConfigOut:
    """Turn the ARCA refresh on or off and set its periods. The job reads them on its next run."""
    saved = registry.save_config(db, user_id=user.id, now=datetime.now(UTC), **data.model_dump())
    return _config_out(db, saved)


def _items(db: Session, rows: list[PartnerTaxReview]) -> list[PartnerTaxReviewOut]:
    customers = [r.partner_id for r in rows if r.partner_type == CUSTOMER]
    suppliers = [r.partner_id for r in rows if r.partner_type == SUPPLIER]
    names: dict[tuple[str, int], Optional[str]] = {}
    if customers:
        found = select(TBCustomer.cust_id, TBCustomer.cust_name).where(
            TBCustomer.comp_id == COMP_ID, TBCustomer.cust_id.in_(customers)
        )
        names.update({(CUSTOMER, i): name for i, name in db.execute(found)})
    if suppliers:
        found = select(Proveedor.id, Proveedor.nombre).where(Proveedor.id.in_(suppliers))
        names.update({(SUPPLIER, i): name for i, name in db.execute(found)})
    users = _user_names(db, {r.reviewed_by_id for r in rows})
    return [
        PartnerTaxReviewOut(
            id=r.id,
            partner_type=r.partner_type,
            partner_id=r.partner_id,
            name=names.get((r.partner_type, r.partner_id)),
            cuit=r.cuit,
            stored_condition=r.stored_condition,
            arca_condition=r.arca_condition,
            detected_at=registry.as_utc(r.detected_at),
            status=r.status,
            reviewed_at=registry.as_utc(r.reviewed_at),
            reviewed_by=users.get(r.reviewed_by_id),
        )
        for r in rows
    ]


@router.get("/revisiones", response_model=PartnerTaxReviewList)
def list_reviews(
    status: ReviewStatus = Query("open"),
    partner_type: Optional[PartnerType] = Query(None, description="customer | supplier; both when omitted"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso(PERMISO_VER)),
) -> PartnerTaxReviewList:
    """Partners whose stored IVA condition differs from ARCA's, newest first."""
    types = [t for t in _visible_types(db, user) if partner_type in (None, t)]
    where = (PartnerTaxReview.status == status, PartnerTaxReview.partner_type.in_(types))
    total = db.scalar(select(func.count()).select_from(PartnerTaxReview).where(*where)) or 0
    rows = db.scalars(
        select(PartnerTaxReview)
        .where(*where)
        .order_by(PartnerTaxReview.detected_at.desc(), PartnerTaxReview.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return PartnerTaxReviewList(total=total, page=page, page_size=page_size, items=_items(db, list(rows)))


@router.put("/revisiones/{review_id}", response_model=PartnerTaxReviewOut)
def put_review(
    review_id: int,
    data: PartnerTaxReviewIn,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso(PERMISO_GESTIONAR)),
) -> PartnerTaxReviewOut:
    """Mark a difference as reviewed, or open it again. The IVA condition does not change."""
    row = db.get(PartnerTaxReview, review_id)
    if row is None or row.partner_type not in _visible_types(db, user):
        raise HTTPException(status_code=404, detail=GONE)
    done = data.status == REVIEWED
    row.status = data.status
    row.reviewed_at = datetime.now(UTC) if done else None
    row.reviewed_by_id = user.id if done else None
    try:
        db.flush()
        item = _items(db, [row])[0]
        db.commit()
    except StaleDataError:  # the job or the corrector removed the row meanwhile
        db.rollback()
        raise HTTPException(status_code=404, detail=GONE) from None
    return item
