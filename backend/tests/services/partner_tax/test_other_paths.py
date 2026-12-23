"""The two paths that already asked ARCA (the TN corrector and the supplier button) store their answer in the registry,
and keep their own rules: the corrector still corrects, the supplier's stored condition still stands."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from unittest.mock import patch

import pytest

from app.models.cliente_condicion_iva import ClienteCondicionIva
from app.models.partner_tax_status import PartnerTaxReview, PartnerTaxStatus
from app.services import clientes_condicion_iva as corrector
from app.services.afip_service import AfipService
from app.services.partner_tax import registry, review
from app.services.proveedores_service import ProveedoresService
from tests.services.partner_tax.conftest import CUIT, NOW, RI, FakeAfip, customer, supplier, switch_on

pytestmark = pytest.mark.usefixtures("fiscal_classes")


def _use(db, afip, now=NOW) -> str:
    return asyncio.run(corrector.verificar_al_usar(db, 1, fuente=corrector.FUENTE_TN_PEDIDO, afip=afip, now=now))


def test_the_corrector_stores_its_answer_and_closes_the_difference(db) -> None:
    customer(db, 1)
    registry.record_answer(db, CUIT, RI, source="nightly", now=NOW - timedelta(days=1))
    review.compare(db, [CUIT], now=NOW)
    assert db.query(PartnerTaxReview).count() == 1

    assert _use(db, FakeAfip({CUIT: RI})) == corrector.CORREGIDA

    row = db.get(PartnerTaxStatus, CUIT)
    assert (row.source, registry.as_utc(row.checked_at)) == ("tn_order", NOW)
    assert db.query(PartnerTaxReview).count() == 0
    assert corrector.condicion_iva_efectiva(db, [1]) == {1: "IVA Responsable Inscripto"}


@pytest.mark.parametrize(("ttl_days", "outcome"), [(30, corrector.RECIENTE), (5, corrector.CORREGIDA)])
def test_the_corrector_uses_the_same_period(db, ttl_days, outcome) -> None:
    customer(db, 1)
    db.add(ClienteCondicionIva(cust_id=1, verificada_el=NOW - timedelta(days=10)))
    switch_on(db, ttl_days=ttl_days)

    assert _use(db, FakeAfip({CUIT: RI})) == outcome


def test_the_supplier_button_stores_its_answer_and_lists_the_difference(db) -> None:
    prov = supplier(db, 9)

    async def answer(self, cuit):
        return dict(RI), "ws_sr_constancia_inscripcion"

    with (
        patch.object(AfipService, "__init__", lambda self: None),
        patch.object(AfipService, "get_persona", answer),
    ):
        datos = asyncio.run(ProveedoresService(db).consultar_afip(prov.id))

    assert datos.condicion_iva == "Monotributista"
    assert db.get(PartnerTaxStatus, CUIT).source == "supplier"
    assert db.query(PartnerTaxReview).one().partner_id == prov.id
