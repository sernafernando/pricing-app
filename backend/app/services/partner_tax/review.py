"""The review list: customers and suppliers whose stored IVA condition differs from ARCA's (`partner_tax_review`).

It only compares and lists. The stored condition of a customer is the one order flows use
(`clientes_condicion_iva`, corrections included); a supplier's is
`proveedor_datos_fiscales.condicion_iva`. Both sides must be known to differ, as in
`AfipService.comparar_condicion_iva`. A stored Consumidor Final is listed too: nothing changes it, a person decides.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.models.odoo_cliente import OdooCliente
from app.models.partner_tax_status import CUSTOMER, OPEN, SUPPLIER, PartnerTaxReview, PartnerTaxStatus
from app.models.proveedor import Proveedor
from app.models.proveedor_datos_fiscales import ProveedorDatosFiscales
from app.models.tb_customer import TBCustomer
from app.services.afip_service import canonical_condicion_iva
from app.services.clientes_condicion_iva import COMP_ID, candidatos
from app.services.partner_tax.registry import normalize_cuit

# CUITs compared per batch of queries.
BATCH = 500


@dataclass(frozen=True)
class _Partner:
    partner_type: str
    partner_id: int
    cuit: str
    stored: str | None


def _chunks(values: list[str]) -> Iterator[list[str]]:
    for start in range(0, len(values), BATCH):
        yield values[start : start + BATCH]


def _spellings(cuits: list[str]) -> list[str]:
    """Each CUIT as digits and as XX-XXXXXXXX-X, the two usual ways it is stored; both can use the column's index."""
    return cuits + [f"{c[:2]}-{c[2:10]}-{c[10]}" for c in cuits]


def _partners(
    db: Session, spellings: Collection[str], customer_ids: Collection[int], supplier_ids: Collection[int]
) -> list[_Partner]:
    own_ids = db.scalars(select(OdooCliente.pricing_cust_id).where(OdooCliente.documento.in_(spellings))).all()
    active = db.scalars(
        select(TBCustomer.cust_id).where(
            TBCustomer.comp_id == COMP_ID,
            or_(TBCustomer.cust_taxnumber.in_(spellings), TBCustomer.cust_id.in_([*customer_ids, *own_ids])),
            or_(TBCustomer.cust_inactive.is_(None), TBCustomer.cust_inactive.is_(False)),
        )
    ).all()
    # Document and condition as the order flows read them: GBP's, else those of Pricing's own record.
    found = [
        _Partner(CUSTOMER, i, cuit, c.condicion_fiscal)
        for i, c in candidatos(db, active).items()
        if (cuit := normalize_cuit(c.documento))
    ]
    suppliers = db.execute(
        select(Proveedor.id, Proveedor.cuit, ProveedorDatosFiscales.condicion_iva)
        .join(ProveedorDatosFiscales, ProveedorDatosFiscales.proveedor_id == Proveedor.id)
        .where(or_(Proveedor.cuit.in_(spellings), Proveedor.id.in_(supplier_ids)), Proveedor.activo.is_(True))
    )
    for supplier_id, number, stored in suppliers:
        cuit = normalize_cuit(number)
        if cuit:
            found.append(_Partner(SUPPLIER, supplier_id, cuit, stored))
    return found


def _differs(stored: str | None, arca: str | None) -> bool:
    stored_canonical, arca_canonical = canonical_condicion_iva(stored), canonical_condicion_iva(arca)
    return bool(stored_canonical and arca_canonical and stored_canonical != arca_canonical)


def compare(
    db: Session,
    cuits: Iterable[str],
    *,
    now: datetime,
    written_as: Mapping[str, Collection[str]] | None = None,
    listed_only: bool = False,
) -> int:
    """Bring the review rows of these CUITs up to date with what is stored now, on both sides. ARCA is not asked.
    `written_as`: how each CUIT is written in the partners' records, for the ones with unusual separators; a partner
    already in the list is found by its id. `listed_only`: update or remove the rows there are, add none.
    Returns how many differ. Flushes, never commits."""
    written_as = written_as or {}
    total = 0
    for batch in _chunks(sorted(set(cuits))):
        spellings = {*_spellings(batch), *(number for cuit in batch for number in written_as.get(cuit, ()))}
        total += _compare_batch(db, batch, spellings, now, listed_only)
    return total


def _compare_batch(db: Session, cuits: list[str], spellings: Collection[str], now: datetime, listed_only: bool) -> int:
    arca = dict(
        db.execute(
            select(PartnerTaxStatus.cuit, PartnerTaxStatus.vat_condition).where(PartnerTaxStatus.cuit.in_(cuits))
        ).all()
    )
    listed = db.scalars(
        select(PartnerTaxReview).where(PartnerTaxReview.cuit.in_(cuits)),
        execution_options={"populate_existing": True},
    ).all()
    partners = _partners(
        db,
        spellings,
        [row.partner_id for row in listed if row.partner_type == CUSTOMER],
        [row.partner_id for row in listed if row.partner_type == SUPPLIER],
    )
    different = {(p.partner_type, p.partner_id): p for p in partners if _differs(p.stored, arca.get(p.cuit))}
    if listed_only:
        keys = {(row.partner_type, row.partner_id) for row in listed}
        different = {key: partner for key, partner in different.items() if key in keys}
    for row in listed:
        if (row.partner_type, row.partner_id) not in different:
            db.delete(row)
    db.flush()
    if different:
        _upsert(db, [_values(p, arca[p.cuit], now) for p in different.values()])
    return len(different)


def _values(partner: _Partner, arca: str, now: datetime) -> dict[str, object]:
    return {
        "partner_type": partner.partner_type,
        "partner_id": partner.partner_id,
        "cuit": partner.cuit,
        "stored_condition": partner.stored,
        "arca_condition": arca,
        "detected_at": now,
        "status": OPEN,
    }


def _upsert(db: Session, values: list[dict[str, object]]) -> None:
    """One row per partner. A row whose two conditions did not change is left alone, so a reviewed one stays reviewed;
    any change opens it again."""
    insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    statement = insert(PartnerTaxReview).values(values)
    new = statement.excluded
    db.execute(
        statement.on_conflict_do_update(
            index_elements=["partner_type", "partner_id"],
            set_={
                "cuit": new.cuit,
                "stored_condition": new.stored_condition,
                "arca_condition": new.arca_condition,
                "detected_at": new.detected_at,
                "status": OPEN,
                "reviewed_at": None,
                "reviewed_by_id": None,
            },
            where=or_(
                PartnerTaxReview.cuit != new.cuit,
                PartnerTaxReview.stored_condition != new.stored_condition,
                PartnerTaxReview.arca_condition != new.arca_condition,
            ),
        ),
        execution_options={"synchronize_session": False},
    )


def reviewed_cuits(db: Session) -> list[str]:
    """The CUITs that have a row in the list, to compare them again."""
    return list(db.scalars(select(PartnerTaxReview.cuit).distinct()))


def count_by_status(db: Session, partner_types: Iterable[str]) -> dict[str, int]:
    return dict(
        db.execute(
            select(PartnerTaxReview.status, func.count())
            .where(PartnerTaxReview.partner_type.in_(list(partner_types)))
            .group_by(PartnerTaxReview.status)
        ).all()
    )
