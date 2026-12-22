"""The live lookup in GBP (tn-pedidos-gbp S4): GBP's orders carrying a TN marker in the annotation (GBP's TN module) or
in observation 1 (Pricing's, written at creation), of any user. A failed read raises: nothing is sent then."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest

from app.services.tn_pedidos_gbp.lookup import pedidos_en_gbp

DESDE = datetime(2026, 12, 21, 2, 0, tzinfo=UTC)  # 20/12 23:00 in Argentina
HASTA = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)


def test_finds_the_tn_marker_in_the_annotation_or_observation_1_for_the_dates_asked() -> None:
    llamadas = []

    async def fetch(script, params):
        llamadas.append((script, params))
        return [
            {"soh_id": 7001, "soh_internalAnnotation": "Orden: 1001  (2153740153)", "soh_observation1": None},
            {"soh_id": 7002, "soh_internalAnnotation": None, "soh_observation1": "Orden: 1002  (2153740154)"},
            {"soh_id": 7003, "soh_internalAnnotation": "Pedido (12345) sin marca", "soh_observation1": ""},
            {"soh_id": "x", "soh_internalAnnotation": "Orden: 1 (1)"},
        ]

    encontrados = asyncio.run(pedidos_en_gbp(DESDE, HASTA, fetch=fetch))

    assert encontrados == {2153740153: 7001, 2153740154: 7002}
    assert llamadas == [("scriptSaleOrderHeader", {"fromDate": "2026-12-19", "toDate": "2026-12-22"})]


def test_a_failed_read_raises() -> None:
    async def fetch(script, params):
        raise RuntimeError("down")

    with pytest.raises(RuntimeError):
        asyncio.run(pedidos_en_gbp(DESDE, HASTA, fetch=fetch))
