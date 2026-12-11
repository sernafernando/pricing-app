"""A Costo D version dated in the past, before existing versions (owner 11/12: "hace meses no es 1.065"): the version
that covered its date closes there, the new one runs until the next version and takes the other values of the
version in force on its date (not today's). With later versions, without `aplicar_a_posteriores` the API answers 409
with them; `true` puts the same % on all of them, `false` leaves them alone. Recalculation calls are recorded
(`costo_d_recalculo.encolar`, run on Postgres in tests/services/test_costo_d_recalculo_postgres.py)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.models.pricing_constants import PricingConstants
from app.services import costo_d_recalculo

BASE = "/api/pricing-constants"
HOY = {  # what the form sends: today's values
    "monto_tier1": 15000,
    "monto_tier2": 24000,
    "monto_tier3": 33000,
    "comision_tier1": 1095,
    "comision_tier2": 2190,
    "comision_tier3": 2628,
    "varios_porcentaje": 9.0,
    "grupo_comision_default": 1,
    "markup_adicional_cuotas": 4,
}


@pytest.fixture(autouse=True)
def encolados(monkeypatch) -> list:
    llamadas: list = []

    def encolar(db, desde, hasta):
        llamadas.append((desde, hasta))
        return costo_d_recalculo.Encolado(0, 0)

    monkeypatch.setattr(costo_d_recalculo, "encolar", encolar)
    return llamadas


@pytest.fixture
def historia(db) -> dict:
    """January (closed on September 2nd, varios 5) and September (open, varios 9), both at 6.5%."""
    enero = PricingConstants(
        fecha_desde=date(2026, 1, 1), fecha_hasta=date(2026, 9, 2), varios_porcentaje=5.0, costo_d_porcentaje=6.5
    )
    septiembre = PricingConstants(fecha_desde=date(2026, 9, 2), varios_porcentaje=9.0, costo_d_porcentaje=6.5)
    db.add_all([enero, septiembre])
    db.commit()
    return {"enero": enero.id, "septiembre": septiembre.id}


def _versiones(client, headers) -> dict:
    return {
        v["fecha_desde"]: (v["fecha_hasta"], v["costo_d_porcentaje"], v["varios_porcentaje"])
        for v in client.get(BASE, headers=headers).json()
    }


def _atrasada(client, headers, **params):
    return client.post(
        BASE, json={**HOY, "costo_d_porcentaje": 8, "fecha_desde": "2026-06-01"}, headers=headers, params=params
    )


def test_without_the_answer_a_backdated_version_lists_the_later_ones_and_changes_nothing(
    client, admin_auth_headers, historia, encolados
) -> None:
    r = _atrasada(client, admin_auth_headers)

    assert r.status_code == 409, r.text
    # a dict detail is the body itself (app/core/exceptions.py)
    assert [v["fecha_desde"] for v in r.json()["posteriores"]] == ["2026-09-02"]
    assert r.json()["posteriores"][0]["costo_d_porcentaje"] == 6.5
    assert _versiones(client, admin_auth_headers) == {
        "2026-01-01": ("2026-09-02", 6.5, 5.0),
        "2026-09-02": (None, 6.5, 9.0),
    }
    assert encolados == []


def test_only_until_the_next_version_closes_the_covering_one_and_copies_its_values(
    client, admin_auth_headers, historia, encolados
) -> None:
    r = _atrasada(client, admin_auth_headers, aplicar_a_posteriores="false")

    assert r.status_code == 200, r.text
    # January closes on the new date; the new one runs until September with January's varios (not today's 9)
    assert _versiones(client, admin_auth_headers) == {
        "2026-01-01": ("2026-06-01", 6.5, 5.0),
        "2026-06-01": ("2026-09-02", 8.0, 5.0),
        "2026-09-02": (None, 6.5, 9.0),
    }
    assert encolados == [(date(2026, 6, 1), date(2026, 9, 2))]


def test_applying_to_the_later_versions_sets_their_percentage_and_queues_up_to_the_open_end(
    client, admin_auth_headers, historia, encolados
) -> None:
    r = _atrasada(client, admin_auth_headers, aplicar_a_posteriores="true")

    assert r.status_code == 200, r.text
    assert r.json()["posteriores_actualizadas"] == [historia["septiembre"]]
    assert _versiones(client, admin_auth_headers) == {
        "2026-01-01": ("2026-06-01", 6.5, 5.0),
        "2026-06-01": ("2026-09-02", 8.0, 5.0),
        "2026-09-02": (None, 8.0, 9.0),
    }
    assert encolados == [(date(2026, 6, 1), None)]


def test_a_new_version_from_today_keeps_what_the_admin_typed(client, admin_auth_headers, historia) -> None:
    r = client.post(
        BASE, json={**HOY, "varios_porcentaje": 7.5, "fecha_desde": "2026-12-11"}, headers=admin_auth_headers
    )

    assert r.status_code == 200, r.text
    versiones = _versiones(client, admin_auth_headers)
    assert versiones["2026-12-11"] == (None, 6.5, 7.5)
    assert versiones["2026-09-02"] == ("2026-12-11", 6.5, 9.0)


def test_the_percentage_is_a_decimal_not_a_float(client, admin_auth_headers, historia, db) -> None:
    r = client.post(
        BASE, json={**HOY, "costo_d_porcentaje": "6.51", "fecha_desde": "2026-12-11"}, headers=admin_auth_headers
    )

    assert r.status_code == 200, r.text
    db.expire_all()
    assert db.get(PricingConstants, r.json()["id"]).costo_d_porcentaje == Decimal("6.51")
    assert (
        client.post(
            BASE, json={**HOY, "costo_d_porcentaje": "6.505", "fecha_desde": "2026-12-12"}, headers=admin_auth_headers
        ).status_code
        == 422
    )


def test_applying_to_the_later_versions_needs_a_percentage(client, admin_auth_headers, historia, encolados) -> None:
    sin = {**HOY, "fecha_desde": "2026-06-01"}

    r = client.post(BASE, json=sin, headers=admin_auth_headers, params={"aplicar_a_posteriores": "true"})

    assert r.status_code == 422, r.text
    assert len(_versiones(client, admin_auth_headers)) == 2
    assert encolados == []


# Verifier probes (verify-2627b): a backdate into a middle version (P1), and over several later versions answered
# true (P2) or false (P4).


@pytest.fixture
def tres(db) -> dict:
    """January (varios 5) until April, April (varios 6, 7%) until September, September (varios 9) open: 6.5% else."""
    versiones = [
        PricingConstants(
            fecha_desde=date(2026, 1, 1), fecha_hasta=date(2026, 4, 1), varios_porcentaje=5.0, costo_d_porcentaje=6.5
        ),
        PricingConstants(
            fecha_desde=date(2026, 4, 1), fecha_hasta=date(2026, 9, 2), varios_porcentaje=6.0, costo_d_porcentaje=7
        ),
        PricingConstants(fecha_desde=date(2026, 9, 2), varios_porcentaje=9.0, costo_d_porcentaje=6.5),
    ]
    db.add_all(versiones)
    db.commit()
    return {v.fecha_desde.isoformat(): v.id for v in versiones}


def test_p1_a_backdate_into_a_middle_version_splits_it_and_copies_its_values(
    client, admin_auth_headers, tres, encolados
) -> None:
    r = _atrasada(client, admin_auth_headers, aplicar_a_posteriores="false")

    assert r.status_code == 200, r.text
    assert _versiones(client, admin_auth_headers) == {
        "2026-01-01": ("2026-04-01", 6.5, 5.0),
        "2026-04-01": ("2026-06-01", 7.0, 6.0),
        "2026-06-01": ("2026-09-02", 8.0, 6.0),  # April's varios, not today's 9
        "2026-09-02": (None, 6.5, 9.0),
    }
    assert r.json()["fecha_hasta"] == "2026-09-02"
    assert encolados == [(date(2026, 6, 1), date(2026, 9, 2))]


def test_p2_answered_true_every_later_version_takes_the_percentage(client, admin_auth_headers, tres, encolados) -> None:
    r = client.post(
        BASE,
        json={**HOY, "costo_d_porcentaje": 8, "fecha_desde": "2026-03-01"},
        headers=admin_auth_headers,
        params={"aplicar_a_posteriores": "true"},
    )

    assert r.status_code == 200, r.text
    assert sorted(r.json()["posteriores_actualizadas"]) == sorted([tres["2026-04-01"], tres["2026-09-02"]])
    assert _versiones(client, admin_auth_headers) == {
        "2026-01-01": ("2026-03-01", 6.5, 5.0),
        "2026-03-01": ("2026-04-01", 8.0, 5.0),
        "2026-04-01": ("2026-09-02", 8.0, 6.0),
        "2026-09-02": (None, 8.0, 9.0),
    }
    assert encolados == [(date(2026, 3, 1), None)]


def test_p4_answered_false_the_later_versions_keep_their_own(client, admin_auth_headers, tres, encolados) -> None:
    r = client.post(
        BASE,
        json={**HOY, "costo_d_porcentaje": 8, "fecha_desde": "2026-03-01"},
        headers=admin_auth_headers,
        params={"aplicar_a_posteriores": "false"},
    )

    assert r.status_code == 200, r.text
    assert r.json()["posteriores_actualizadas"] == []
    assert _versiones(client, admin_auth_headers) == {
        "2026-01-01": ("2026-03-01", 6.5, 5.0),
        "2026-03-01": ("2026-04-01", 8.0, 5.0),
        "2026-04-01": ("2026-09-02", 7.0, 6.0),
        "2026-09-02": (None, 6.5, 9.0),
    }
    assert encolados == [(date(2026, 3, 1), date(2026, 4, 1))]
