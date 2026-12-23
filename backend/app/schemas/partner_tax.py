"""Contracts of the "Padrón ARCA" API (`app/routers/administracion_padron_arca.py`)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.models.partner_tax_status import MAX_DAYS

PartnerType = Literal["customer", "supplier"]
ReviewStatus = Literal["open", "reviewed"]


class PartnerTaxConfigIn(BaseModel):
    enabled: bool
    ttl_days: int = Field(ge=1, le=MAX_DAYS)
    active_days: int = Field(ge=1, le=MAX_DAYS)


class PartnerTaxConfigOut(BaseModel):
    enabled: bool
    ttl_days: int
    active_days: int
    updated_at: Optional[datetime] = None
    updated_by: Optional[str] = None


class PartnerTaxCounts(BaseModel):
    """CUITs marked active on the last night the job ran."""

    active: int
    up_to_date: int
    failed: int
    last_checked_at: Optional[datetime] = None


class PartnerTaxStateOut(BaseModel):
    config: PartnerTaxConfigOut
    can_manage: bool
    can_see_customers: bool
    counts: PartnerTaxCounts
    open_reviews: int


class PartnerTaxReviewOut(BaseModel):
    id: int
    partner_type: PartnerType
    partner_id: int
    name: Optional[str] = None
    cuit: str
    stored_condition: str
    arca_condition: str
    detected_at: datetime
    status: ReviewStatus
    reviewed_at: Optional[datetime] = None
    reviewed_by: Optional[str] = None


class PartnerTaxReviewList(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[PartnerTaxReviewOut]


class PartnerTaxReviewIn(BaseModel):
    status: ReviewStatus
