"""Shapes of a chat's customer history (`app.services.whatsapp_customer_history`)."""

from datetime import date
from typing import List, Optional

from pydantic import BaseModel, ConfigDict

from app.services.whatsapp_customer_history import Source, Tone


class HistorySourcesOut(BaseModel):
    """`generic`: a customer number many people share (consumidor final), which has no history of its own."""

    generic: bool
    sources: List[Source]


class HistoryTagOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    text: str
    tone: Tone


class HistoryRowOut(BaseModel):
    """`doubt`: why it may not be this customer's; it goes apart. `void`: cancelled, its amount is no sale."""

    model_config = ConfigDict(from_attributes=True)

    key: str
    day: Optional[date] = None
    title: str
    amount: Optional[float] = None
    detail: List[str]
    tags: List[HistoryTagOut]
    doubt: Optional[str] = None
    void: bool


class HistoryPageOut(BaseModel):
    """A page of one source. `count` and the figures are of all its rows, `total` with IVA."""

    model_config = ConfigDict(from_attributes=True)

    rows: List[HistoryRowOut]
    count: int
    total: float
    purchases: int
    last_purchase: Optional[date] = None
    doubtful: int
