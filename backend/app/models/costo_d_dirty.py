"""`costo_d_dirty`: the products whose stored ventas fuera ML / Tienda Nube metrics must be re-costed because the dated
Costo D % changed (`pricing_constants.costo_d_porcentaje`), from `desde` on. Queued by
`app.services.costo_d_recalculo.encolar` (the earliest date wins), drained by `sell.drain` with
`app.services.costo_d_recalculo.drenar`; only the Costo D re-cost runs, never a costo SI recompute or its other
follow-ups. Migration `20270126_costo_d_constante`."""

from sqlalchemy import Column, Date, DateTime, Integer, Text, text
from sqlalchemy.sql import func

from app.core.database import Base


class CostoDDirty(Base):
    __tablename__ = "costo_d_dirty"

    item_id = Column(Integer, primary_key=True, autoincrement=False)
    desde = Column(Date, nullable=False)
    enqueued_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    attempts = Column(Integer, nullable=False, server_default=text("0"))
    last_error = Column(Text, nullable=True)
