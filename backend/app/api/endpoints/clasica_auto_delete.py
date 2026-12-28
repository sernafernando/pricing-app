"""Automatic Clásica price deletion: global rule (admin menu), per-product values, deletion log and Restaurar.

Rule and actions: `app.services.clasica_auto_delete` (odd/tasks/clasica-auto-delete.md). Reading needs the Clásica
price permission; the global rule is saved by admins only, like the pricing constants.
"""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from app.api.deps import require_algun_permiso, require_role
from app.api.endpoints.productos_shared import aplicar_busqueda_productos
from app.core.database import get_db
from app.models.clasica_auto_delete import (
    ClasicaAutoDeleteOverride,
    ClasicaPriceDeletion,
)
from app.models.producto import ProductoERP, ProductoPricing
from app.models.usuario import RolUsuario, Usuario
from app.services.clasica_auto_delete import (
    RestoreConflict,
    get_settings,
    latest_deletion,
    resolve_rule,
    blocker_for,
    latest_deletion_ids,
    restore_triggers,
    restore_deletion,
)

router = APIRouter(prefix="/clasica-auto-delete")

PERMISO_CLASICA = ["productos.editar_precio_clasica"]
Action = Literal["delete", "average_markup", "safety_markup"]


class RuleValues(BaseModel):
    stock_days: int
    paused_days: int
    unchanged_days: int
    action: Action
    safety_markup: float


class SettingsResponse(RuleValues):
    updated_at: Optional[datetime] = None
    updated_by_name: Optional[str] = None


SAFETY_MARKUP_NEGATIVE = "El markup de seguridad no puede ser negativo."


def _non_negative_markup(value: Optional[float]) -> Optional[float]:
    """A safety markup under 0 would set the Clásica price under cost (ecc2 review): refused with a clear message."""
    if value is not None and value < 0:
        raise ValueError(SAFETY_MARKUP_NEGATIVE)
    return value


class SettingsUpdate(BaseModel):
    stock_days: int = Field(ge=1, le=365)
    paused_days: int = Field(ge=1, le=365)
    # Days without a price variation (0 = condition off); omitted keeps the saved value.
    unchanged_days: Optional[int] = Field(default=None, ge=0, le=365)
    action: Action
    safety_markup: float = Field(le=1000)

    @field_validator("safety_markup")
    @classmethod
    def _no_negative_safety(cls, value: Optional[float]) -> Optional[float]:
        return _non_negative_markup(value)


class OverrideValues(BaseModel):
    """Per-product values; null = use the global value."""

    stock_days: Optional[int] = Field(default=None, ge=1, le=365)
    paused_days: Optional[int] = Field(default=None, ge=1, le=365)
    unchanged_days: Optional[int] = Field(default=None, ge=0, le=365)
    action: Optional[Action] = None
    safety_markup: Optional[float] = Field(default=None, le=1000)

    @field_validator("safety_markup")
    @classmethod
    def _no_negative_safety(cls, value: Optional[float]) -> Optional[float]:
        return _non_negative_markup(value)


class DeletionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    item_id: int
    codigo: Optional[str] = None
    descripcion: Optional[str] = None
    deleted_at: datetime
    source: str
    action: str
    reasons: list[str]
    previous_price: Optional[float] = None
    previous_markup: Optional[float] = None
    kept_markup: Optional[float] = None
    kept_markup_source: Optional[str] = None
    average_sales_count: Optional[int] = None
    deleted_by_name: Optional[str] = None
    restored_at: Optional[datetime] = None
    restored_by_name: Optional[str] = None
    can_restore: bool
    # Why Restaurar is disabled (None when it can be restored)
    restore_blocked_reason: Optional[str] = None


class DeletionPage(BaseModel):
    items: list[DeletionResponse]
    total: int
    page: int
    page_size: int


class ProductRuleResponse(BaseModel):
    item_id: int
    override: OverrideValues
    effective: RuleValues
    last_deletion: Optional[DeletionResponse] = None


def _float(value: Optional[Decimal | float]) -> Optional[float]:
    return None if value is None else float(value)


def _user_name(db: Session, user_id: Optional[int]) -> Optional[str]:
    if user_id is None:
        return None
    user = db.get(Usuario, user_id)
    return user.nombre if user is not None else None


def _deletion_responses(db: Session, deletions: list[ClasicaPriceDeletion]) -> list[DeletionResponse]:
    """The rows with their product, user names and whether they can be restored: a few batched reads per page."""
    if not deletions:
        return []
    item_ids = sorted({d.item_id for d in deletions})
    user_ids = sorted({u for d in deletions for u in (d.deleted_by, d.restored_by) if u is not None})
    productos = {
        p.item_id: p
        for p in db.query(ProductoERP.item_id, ProductoERP.codigo, ProductoERP.descripcion).filter(
            ProductoERP.item_id.in_(item_ids)
        )
    }
    nombres = dict(db.query(Usuario.id, Usuario.nombre).filter(Usuario.id.in_(user_ids)).all()) if user_ids else {}
    pricings = {p.item_id: p for p in db.query(ProductoPricing).filter(ProductoPricing.item_id.in_(item_ids))}
    latest = latest_deletion_ids(db, item_ids)
    pending = [d.item_id for d in deletions if d.restored_at is None]
    triggers = restore_triggers(db, pending, datetime.now(UTC))
    responses = []
    for deletion in deletions:
        producto = productos.get(deletion.item_id)
        blocker = blocker_for(
            deletion, latest.get(deletion.item_id), pricings.get(deletion.item_id), triggers.get(deletion.item_id)
        )
        responses.append(
            DeletionResponse(
                id=deletion.id,
                item_id=deletion.item_id,
                codigo=producto.codigo if producto else None,
                descripcion=producto.descripcion if producto else None,
                deleted_at=deletion.deleted_at,
                source=deletion.source,
                action=deletion.action,
                reasons=list(deletion.reasons or []),
                previous_price=_float(deletion.precio_lista_ml),
                previous_markup=_float(deletion.markup_calculado),
                kept_markup=_float(deletion.kept_markup),
                kept_markup_source=deletion.kept_markup_source,
                average_sales_count=deletion.average_sales_count,
                deleted_by_name=nombres.get(deletion.deleted_by),
                restored_at=deletion.restored_at,
                restored_by_name=nombres.get(deletion.restored_by),
                can_restore=blocker is None,
                restore_blocked_reason=blocker,
            )
        )
    return responses


def _deletion_response(db: Session, deletion: ClasicaPriceDeletion) -> DeletionResponse:
    return _deletion_responses(db, [deletion])[0]


def _settings_response(db: Session) -> SettingsResponse:
    settings = get_settings(db)
    return SettingsResponse(
        stock_days=settings.stock_days,
        paused_days=settings.paused_days,
        unchanged_days=settings.unchanged_days,
        action=settings.action,
        safety_markup=float(settings.safety_markup),
        updated_at=settings.updated_at,
        updated_by_name=_user_name(db, settings.updated_by),
    )


def _product_response(db: Session, item_id: int) -> ProductRuleResponse:
    override = db.get(ClasicaAutoDeleteOverride, item_id)
    rule = resolve_rule(get_settings(db), override)
    deletion = latest_deletion(db, item_id)
    return ProductRuleResponse(
        item_id=item_id,
        override=OverrideValues(
            stock_days=override.stock_days if override else None,
            paused_days=override.paused_days if override else None,
            unchanged_days=override.unchanged_days if override else None,
            action=override.action if override else None,
            safety_markup=_float(override.safety_markup) if override else None,
        ),
        effective=RuleValues(
            stock_days=rule.stock_days,
            paused_days=rule.paused_days,
            unchanged_days=rule.unchanged_days,
            action=rule.action,
            safety_markup=float(rule.safety_markup),
        ),
        last_deletion=_deletion_response(db, deletion) if deletion else None,
    )


@router.get(
    "/settings",
    response_model=SettingsResponse,
    dependencies=[Depends(require_algun_permiso(PERMISO_CLASICA))],
)
def read_settings(db: Session = Depends(get_db)) -> SettingsResponse:
    """The global rule: N days without stock OR N1 days with every publication paused OR N2 days without a price
    variation (0 = off), and the action."""
    response = _settings_response(db)
    db.commit()  # get_settings may have created the row with the defaults
    return response


@router.put("/settings", response_model=SettingsResponse)
def update_settings(
    body: SettingsUpdate,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(require_role([RolUsuario.ADMIN, RolUsuario.SUPERADMIN])),
) -> SettingsResponse:
    """Save the global rule (admins only, like the pricing constants)."""
    settings = get_settings(db)
    settings.stock_days = body.stock_days
    settings.paused_days = body.paused_days
    if body.unchanged_days is not None:
        settings.unchanged_days = body.unchanged_days
    settings.action = body.action
    settings.safety_markup = Decimal(str(body.safety_markup))
    settings.updated_by = current_user.id
    db.commit()
    db.refresh(settings)
    return _settings_response(db)


@router.get(
    "/products/{item_id}",
    response_model=ProductRuleResponse,
    dependencies=[Depends(require_algun_permiso(PERMISO_CLASICA))],
)
def read_product_rule(item_id: int, db: Session = Depends(get_db)) -> ProductRuleResponse:
    """The product's own values (null = global), the values that apply, and its last deletion."""
    if db.get(ProductoERP, item_id) is None:
        raise HTTPException(404, "Producto no encontrado")
    response = _product_response(db, item_id)
    db.commit()
    return response


@router.put(
    "/products/{item_id}",
    response_model=ProductRuleResponse,
)
def update_product_rule(
    item_id: int,
    body: OverrideValues,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(require_algun_permiso(PERMISO_CLASICA)),
) -> ProductRuleResponse:
    """Save the product's own values; all null removes them (the product follows the global rule)."""
    if db.get(ProductoERP, item_id) is None:
        raise HTTPException(404, "Producto no encontrado")
    override = db.get(ClasicaAutoDeleteOverride, item_id)
    values = body.model_dump()
    if all(v is None for v in values.values()):
        if override is not None:
            db.delete(override)
    else:
        if override is None:
            override = ClasicaAutoDeleteOverride(item_id=item_id)
            db.add(override)
        override.stock_days = body.stock_days
        override.paused_days = body.paused_days
        override.unchanged_days = body.unchanged_days
        override.action = body.action
        override.safety_markup = None if body.safety_markup is None else Decimal(str(body.safety_markup))
        override.updated_by = current_user.id
    db.commit()
    return _product_response(db, item_id)


@router.get(
    "/deletions",
    response_model=DeletionPage,
    dependencies=[Depends(require_algun_permiso(PERMISO_CLASICA))],
)
def list_deletions(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    only_active: bool = Query(True, description="Only deletions not restored yet"),
    search: Optional[str] = Query(
        None, max_length=200, description="Code/EAN, name or brand, with the product search's operators"
    ),
    db: Session = Depends(get_db),
) -> DeletionPage:
    """Deleted Clásica prices, newest first; `search` keeps those of the products it matches."""
    query = db.query(ClasicaPriceDeletion)
    if only_active:
        query = query.filter(ClasicaPriceDeletion.restored_at.is_(None))
    if search and search.strip():
        query = query.join(ProductoERP, ProductoERP.item_id == ClasicaPriceDeletion.item_id)
        query = aplicar_busqueda_productos(query, search.strip())
    total = query.count()
    rows = (
        query.order_by(ClasicaPriceDeletion.deleted_at.desc(), ClasicaPriceDeletion.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return DeletionPage(
        items=_deletion_responses(db, rows),
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post("/deletions/{deletion_id}/restore", response_model=DeletionResponse)
def restore(
    deletion_id: int,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(require_algun_permiso(PERMISO_CLASICA)),
) -> DeletionResponse:
    """Put the deleted prices back as they were (409 when a newer price or deletion exists)."""
    deletion = db.get(ClasicaPriceDeletion, deletion_id)
    if deletion is None:
        raise HTTPException(404, "Borrado no encontrado")
    try:
        restore_deletion(db, deletion, current_user.id)
    except RestoreConflict as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    db.commit()
    db.refresh(deletion)
    return _deletion_response(db, deletion)
