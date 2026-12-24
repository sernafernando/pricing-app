"""The own tax registry: what ARCA says per CUIT, and the list of partners whose stored condition differs. Neither ever
changes a stored condition (task: "A stored IVA condition is never overwritten by this job")."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.models.cliente_condicion_iva import ClienteCondicionIva
from app.models.partner_tax_status import PartnerTaxReview, PartnerTaxStatus
from app.models.proveedor_datos_fiscales import ProveedorDatosFiscales
from app.models.tb_customer import TBCustomer
from app.services.clientes_condicion_iva import condicion_iva_efectiva
from app.services.partner_tax import registry, review
from tests.services.partner_tax.conftest import CUIT, CUIT_2, FC, MONO, NOW, RI, customer, own_record, supplier

pytestmark = pytest.mark.usefixtures("fiscal_classes")


def _reviews(db) -> list[PartnerTaxReview]:
    db.expire_all()
    return db.query(PartnerTaxReview).order_by(PartnerTaxReview.id).all()


def _known(db, persona=RI, cuit=CUIT) -> None:
    registry.record_answer(db, cuit, persona, source="nightly", now=NOW)


class TestRegistry:
    def test_off_with_the_default_periods_when_nothing_was_saved(self, db) -> None:
        config = registry.read_config(db)

        assert (config.enabled, config.ttl_days, config.active_days) == (False, 30, 90)

    @pytest.mark.parametrize(
        ("number", "expected"),
        [
            (CUIT, CUIT),
            ("20-99999999-9", CUIT),
            ("20999999998", None),  # wrong check digit
            ("00000000000", None),  # passes the check digit, but is a filler
            ("99999999", None),
            ("", None),
            (None, None),
        ],
    )
    def test_only_a_cuit_arca_can_be_asked_for(self, number, expected) -> None:
        assert registry.normalize_cuit(number) == expected

    def test_stores_what_arca_says_without_the_raw_answer(self, db) -> None:
        _known(db, MONO)

        row = db.get(PartnerTaxStatus, CUIT)
        assert (row.vat_condition, row.key_status, row.income_tax) == ("Monotributista", "ACTIVO", False)
        assert row.monotributo_category == "D LOCACIONES DE SERVICIO"
        assert row.source == "nightly"
        assert registry.as_utc(row.checked_at) == NOW

    @pytest.mark.parametrize("fail", ["error", "constancia"])
    def test_a_failure_keeps_the_known_data(self, db, fail) -> None:
        _known(db)
        later = NOW + timedelta(days=40)

        if fail == "error":
            registry.record_error(db, CUIT, now=later)
        else:
            registry.record_answer(db, CUIT, {"constanciaError": "timeout"}, source="nightly", now=later)

        row = db.get(PartnerTaxStatus, CUIT)
        assert row.vat_condition == "Responsable Inscripto"
        assert registry.as_utc(row.checked_at) == NOW
        assert (registry.as_utc(row.attempted_at), row.last_error) == (later, "error_arca")

    def test_an_unknown_person_is_an_answer(self, db) -> None:
        registry.record_unknown_person(db, CUIT, source="nightly", now=NOW)

        row = db.get(PartnerTaxStatus, CUIT)
        assert (row.vat_condition, row.vat_reason, row.last_error) == (None, "ARCA no conoce este CUIT", None)
        assert registry.as_utc(row.checked_at) == NOW


class TestReview:
    def test_lists_customers_and_suppliers_that_differ_and_changes_neither(self, db) -> None:
        customer(db, 1)
        prov = supplier(db, 9)
        _known(db)

        assert review.compare(db, [CUIT], now=NOW) == 2

        assert [(r.partner_type, r.partner_id, r.stored_condition, r.arca_condition) for r in _reviews(db)] == [
            ("customer", 1, "Responsable Monotributo", "Responsable Inscripto"),
            ("supplier", prov.id, "Monotributista", "Responsable Inscripto"),
        ]
        assert db.get(TBCustomer, (1, 1)).fc_id == FC["MONO"]
        assert db.query(ClienteCondicionIva).count() == 0
        assert condicion_iva_efectiva(db, [1]) == {1: "Responsable Monotributo"}
        assert db.query(ProveedorDatosFiscales).one().condicion_iva == "Monotributista"

    def test_same_condition_under_another_label_is_not_a_difference(self, db) -> None:
        customer(db, 1, "20-99999999-9", fc="RI")
        _known(db)

        assert review.compare(db, [CUIT], now=NOW) == 0

    def test_unknown_in_arca_or_nothing_stored_is_not_a_difference(self, db) -> None:
        customer(db, 1)
        supplier(db, 9, CUIT_2, condition=None)
        registry.record_unknown_person(db, CUIT, source="nightly", now=NOW)
        _known(db, RI, CUIT_2)

        assert review.compare(db, [CUIT, CUIT_2], now=NOW) == 0

    def test_a_stored_consumidor_final_is_listed(self, db) -> None:
        customer(db, 1, fc="CF")
        _known(db)

        assert review.compare(db, [CUIT], now=NOW) == 1

    def test_uses_the_corrected_condition_not_the_mirror(self, db) -> None:
        customer(db, 1)
        db.add(
            ClienteCondicionIva(
                cust_id=1,
                condicion_fiscal="IVA Responsable Inscripto",
                fc_id=FC["RI"],
                condicion_origen="Responsable Monotributo",
            )
        )
        _known(db)

        assert review.compare(db, [CUIT], now=NOW) == 0

    def test_compares_the_document_gbp_has_now_not_our_older_copy(self, db) -> None:
        customer(db, 1, CUIT)
        own_record(db, 1, CUIT_2)
        _known(db, RI, CUIT_2)
        assert review.compare(db, [CUIT_2], now=NOW) == 0  # that CUIT is not this customer's any more

        _known(db, RI, CUIT)
        assert review.compare(db, [CUIT], now=NOW) == 1
        assert _reviews(db)[0].cuit == CUIT

    def test_compares_the_document_of_pricings_own_record_when_gbp_has_none(self, db) -> None:
        customer(db, 1, None)
        own_record(db, 1, CUIT_2)
        _known(db, RI, CUIT_2)

        assert review.compare(db, [CUIT_2], now=NOW) == 1
        assert _reviews(db)[0].cuit == CUIT_2

    def test_an_inactive_customer_is_not_listed(self, db) -> None:
        customer(db, 1, cust_inactive=True)
        _known(db)

        assert review.compare(db, [CUIT], now=NOW) == 0

    def test_a_row_leaves_when_both_agree_again(self, db) -> None:
        customer(db, 1)
        _known(db)
        review.compare(db, [CUIT], now=NOW)
        db.get(TBCustomer, (1, 1)).fc_id = FC["RI"]
        db.flush()

        review.compare(db, [CUIT], now=NOW)

        assert _reviews(db) == []

    def test_a_reviewed_row_stays_reviewed_until_a_value_changes(self, db) -> None:
        customer(db, 1)
        _known(db)
        review.compare(db, [CUIT], now=NOW)
        _reviews(db)[0].status = "reviewed"
        db.flush()

        review.compare(db, [CUIT], now=NOW + timedelta(days=30))
        [row] = _reviews(db)
        assert (row.status, registry.as_utc(row.detected_at)) == ("reviewed", NOW)

        db.get(TBCustomer, (1, 1)).fc_id = FC["EXENTO"]
        db.flush()
        review.compare(db, [CUIT], now=NOW + timedelta(days=60))
        [row] = _reviews(db)
        assert (row.status, row.stored_condition) == ("open", "IVA Sujeto Exento")
        assert registry.as_utc(row.detected_at) == NOW + timedelta(days=60)
