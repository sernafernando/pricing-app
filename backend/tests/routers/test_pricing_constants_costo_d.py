"""Costo D % in the dated pricing constants (owner 11/12), through the admin endpoints: a new version stores it, closes
the open one, and without the field keeps the open version's value; an edit without it keeps its own."""

from __future__ import annotations

from datetime import date

from app.models.pricing_constants import PricingConstants

BASE = "/api/pricing-constants"
CUERPO = {
    "monto_tier1": 15000,
    "monto_tier2": 24000,
    "monto_tier3": 33000,
    "comision_tier1": 1095,
    "comision_tier2": 2190,
    "comision_tier3": 2628,
    "varios_porcentaje": 6.5,
    "grupo_comision_default": 1,
    "markup_adicional_cuotas": 4,
}


def test_a_new_version_stores_costo_d_and_closes_the_open_one(client, db, admin_auth_headers) -> None:
    db.add(PricingConstants(fecha_desde=date(2026, 1, 1), costo_d_porcentaje=6.5))
    db.commit()

    r = client.post(
        BASE, json={**CUERPO, "costo_d_porcentaje": 8, "fecha_desde": "2026-11-01"}, headers=admin_auth_headers
    )

    assert r.status_code == 200, r.text
    versiones = {v["fecha_desde"]: v for v in client.get(BASE, headers=admin_auth_headers).json()}
    assert (versiones["2026-11-01"]["costo_d_porcentaje"], versiones["2026-11-01"]["fecha_hasta"]) == (8.0, None)
    assert (versiones["2026-01-01"]["costo_d_porcentaje"], versiones["2026-01-01"]["fecha_hasta"]) == (
        6.5,
        "2026-11-01",
    )


def test_without_the_field_a_new_version_keeps_the_open_ones_and_an_edit_keeps_its_own(
    client, db, admin_auth_headers
) -> None:
    abierta = PricingConstants(fecha_desde=date(2026, 1, 1), costo_d_porcentaje=7.25)
    db.add(abierta)
    db.commit()

    assert (
        client.post(BASE, json={**CUERPO, "fecha_desde": "2026-12-01"}, headers=admin_auth_headers).status_code == 200
    )
    assert (
        client.put(
            f"{BASE}/{abierta.id}", json={**CUERPO, "fecha_desde": "2026-01-01"}, headers=admin_auth_headers
        ).status_code
        == 200
    )

    versiones = {v["fecha_desde"]: v["costo_d_porcentaje"] for v in client.get(BASE, headers=admin_auth_headers).json()}
    assert versiones == {"2026-12-01": 7.25, "2026-01-01": 7.25}


def test_costo_d_is_a_percentage_from_0_to_100(client, admin_auth_headers) -> None:
    r = client.post(
        BASE, json={**CUERPO, "costo_d_porcentaje": 106.5, "fecha_desde": "2026-11-01"}, headers=admin_auth_headers
    )
    assert r.status_code == 422
