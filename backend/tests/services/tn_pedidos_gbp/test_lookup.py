"""The live lookup in GBP (tn-pedidos-gbp S4): GBP's orders carrying a TN marker in the annotation (GBP's TN module) or
in observation 1 (Pricing's, written at creation), of any user. A failed read raises: nothing is sent then."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest

from app.services.gbp.lectura import LecturaGbpInvalida
from app.services.tn_pedidos_gbp.lookup import EnGbp, pedidos_en_gbp

DESDE = datetime(2026, 12, 21, 2, 0, tzinfo=UTC)  # 20/12 23:00 in Argentina
HASTA = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)


def test_finds_the_tn_marker_in_the_annotation_or_observation_1_for_the_dates_asked() -> None:
    llamadas = []

    async def fetch(script, params):
        llamadas.append((script, params))
        return [
            {
                "soh_id": 7001,
                "ssos_id": 20,
                "soh_internalAnnotation": "Orden: 1001  (2153740153)",
                "soh_observation1": None,
            },
            {
                "soh_id": "7002",
                "ssos_id": "10",
                "soh_internalAnnotation": None,
                "soh_observation1": "Orden: 1002  (2153740154)",
            },
            {
                "soh_id": 7003,
                "ssos_id": 20,
                "soh_internalAnnotation": "Pedido (12345) sin marca",
                "soh_observation1": "",
            },
            {"soh_id": 7004, "soh_internalAnnotation": "Orden: 1003  (2153740155)"},
        ]

    encontrados = asyncio.run(pedidos_en_gbp(DESDE, HASTA, fetch=fetch))

    assert encontrados == {
        2153740153: EnGbp(soh_id=7001, ssos_id=20, anotado=True),
        2153740154: EnGbp(soh_id=7002, ssos_id=10, anotado=False),
        2153740155: EnGbp(soh_id=7004, ssos_id=None, anotado=True),
    }
    assert llamadas == [("scriptSaleOrderHeader", {"fromDate": "2026-12-19", "toDate": "2026-12-22"})]


def test_a_failed_read_raises() -> None:
    async def fetch(script, params):
        raise RuntimeError("down")

    with pytest.raises(RuntimeError):
        asyncio.run(pedidos_en_gbp(DESDE, HASTA, fetch=fetch))


def test_an_empty_answer_is_no_orders() -> None:
    async def fetch(script, params):
        return []

    assert asyncio.run(pedidos_en_gbp(DESDE, HASTA, fetch=fetch)) == {}


@pytest.mark.parametrize(
    "fila",
    [
        {"error": "No se encontró el tag result"},  # gbp-parser on a SOAP fault / expired token, with HTTP 200
        {"raw": "<soap:Fault>...</soap:Fault>"},  # gbp-parser when the script answer cannot be parsed
        "texto suelto",
        {"soh_id": "x", "soh_internalAnnotation": "Orden: 1 (1)"},
        {"soh_internalAnnotation": "Orden: 1001  (2153740153)"},
    ],
)
def test_an_answer_that_is_not_gbps_orders_raises_never_reads_as_no_orders(fila) -> None:
    async def fetch(script, params):
        return [{"soh_id": 7001, "soh_internalAnnotation": "Orden: 1001  (2153740153)"}, fila]

    with pytest.raises(LecturaGbpInvalida):
        asyncio.run(pedidos_en_gbp(DESDE, HASTA, fetch=fetch))


def test_two_gbp_orders_for_one_tn_order_keep_the_highest_and_warn(caplog) -> None:
    async def fetch(script, params):
        return [
            {"soh_id": 7001, "soh_internalAnnotation": "Orden: 1001  (2153740153)"},
            {"soh_id": 7009, "soh_observation1": "Orden: 1001  (2153740153)"},
        ]

    assert asyncio.run(pedidos_en_gbp(DESDE, HASTA, fetch=fetch))[2153740153].soh_id == 7009
    assert "2153740153" in caplog.text and "7001" in caplog.text
