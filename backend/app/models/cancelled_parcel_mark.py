"""What people said about a cancelled parcel that had to come back (`services/cancelled_in_transit`).

One row per mark, never deleted: taking a mark off writes `undone_at` and who. The kinds are independent, so none
erases another: a lost parcel that turns up is both `lost` and `returned`, and it keeps that the messenger had been
invoiced.

- `returned`: it is back in the depot. With a label in Envíos, `etiquetas_envio.retornado` says the same and both are
  written together; without one, this row is the only place.
- `unit`: one of its units was read. A parcel of several is back when all of them are.
- `lost`: a person gave it up. Never set by itself.
- `invoiced`, `covered`: the messenger was charged for it, and paid. A person today, Odoo later (`source`).
- `loose`: something came back and nobody knows from which parcel. The only kind without `shipping_id`; when somebody
  finds out, it is undone and the parcel's own `returned` points to it (`from_id`).
"""

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.core.database import Base

RETURNED = "returned"
UNIT = "unit"
LOST = "lost"
INVOICED = "invoiced"
COVERED = "covered"
LOOSE = "loose"
KINDS = (RETURNED, UNIT, LOST, INVOICED, COVERED, LOOSE)
# Those a parcel has once at most.
SINGLE = (RETURNED, LOST, INVOICED, COVERED)

LABEL = "label"
TYPED = "typed"
SERIAL = "serial"
EAN = "ean"
BY_HAND = "by_hand"
# The button "Retornado" of Seguimiento Envíos.
SHIPMENTS = "shipments"
METHODS = (LABEL, TYPED, SERIAL, EAN, BY_HAND, SHIPMENTS)

EMPTY = "empty"
BROKEN = "broken"
INCOMPLETE = "incomplete"
WRONG_PRODUCT = "wrong_product"
OTHER_SERIAL = "other_serial"
CONDITIONS = (EMPTY, BROKEN, INCOMPLETE, WRONG_PRODUCT, OTHER_SERIAL)

PERSON = "person"
ODOO = "odoo"
SOURCES = (PERSON, ODOO)


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


UNIQUE_MARK = "uq_cancelled_parcel_marks_single"
_ONE_OF_EACH = text(f"undone_at IS NULL AND {_in('kind', SINGLE)}")


class CancelledParcelMark(Base):
    __tablename__ = "cancelled_parcel_marks"

    id = Column(Integer, primary_key=True)
    # As in `etiquetas_envio`. No foreign key: a parcel can be out without a label in Envíos.
    shipping_id = Column(String(50), nullable=True)
    kind = Column(String(10), nullable=False)
    source = Column(String(10), nullable=False, default=PERSON, server_default=PERSON)

    # How it was checked, and what was read.
    method = Column(String(10), nullable=True)
    code_read = Column(String(200), nullable=True)
    # GBP's `item_id`, whose table is a mirror: no foreign key.
    item_id = Column(Integer, nullable=True)
    serial = Column(String(100), nullable=True)
    # Among how many parcels the person chose, when the code did not say which.
    chosen_among = Column(Integer, nullable=True)
    condition = Column(String(15), nullable=True)
    note = Column(Text, nullable=True)
    from_id = Column(Integer, ForeignKey("cancelled_parcel_marks.id", ondelete="RESTRICT"), nullable=True)

    # NULL: Odoo did it.
    user_id = Column(Integer, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    undone_at = Column(DateTime(timezone=True), nullable=True)
    undone_by_id = Column(Integer, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=True)

    user = relationship("Usuario", foreign_keys=[user_id])

    __table_args__ = (
        CheckConstraint(_in("kind", KINDS), name="ck_cancelled_parcel_marks_kind"),
        CheckConstraint(_in("source", SOURCES), name="ck_cancelled_parcel_marks_source"),
        CheckConstraint(f"method IS NULL OR {_in('method', METHODS)}", name="ck_cancelled_parcel_marks_method"),
        CheckConstraint(
            f"condition IS NULL OR {_in('condition', CONDITIONS)}", name="ck_cancelled_parcel_marks_condition"
        ),
        CheckConstraint(f"(kind = '{LOOSE}') = (shipping_id IS NULL)", name="ck_cancelled_parcel_marks_shipping_id"),
        CheckConstraint(f"source <> '{PERSON}' OR user_id IS NOT NULL", name="ck_cancelled_parcel_marks_user"),
        Index(
            UNIQUE_MARK,
            "shipping_id",
            "kind",
            unique=True,
            postgresql_where=_ONE_OF_EACH,
            sqlite_where=_ONE_OF_EACH,
        ),
        Index("ix_cancelled_parcel_marks_shipping_id", "shipping_id"),
        Index("ix_cancelled_parcel_marks_from_id", "from_id"),
    )
