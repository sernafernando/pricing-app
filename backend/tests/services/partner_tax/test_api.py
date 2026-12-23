"""The "Padrón ARCA" tab's API: who can read, who can change, and that marking a difference changes no condition."""

from __future__ import annotations

import pytest
from sqlalchemy import delete
from sqlalchemy.orm.exc import StaleDataError

from app.models.partner_tax_status import PartnerTaxReview
from app.models.tb_customer import TBCustomer
from app.services.partner_tax import registry, review
from tests.services.partner_tax.conftest import CUIT, FC, NOW, RI, customer, supplier

URL = "/api/administracion/padron-arca"
CONFIG = {"enabled": True, "ttl_days": 15, "active_days": 60}


@pytest.fixture()
def can_read(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "administracion.ver_proveedores")


@pytest.fixture()
def can_see_customers(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "clientes.ver")


@pytest.fixture()
def can_manage(rol_ventas, grant_permiso, can_read) -> None:
    grant_permiso(rol_ventas, "administracion.gestionar_padron")


@pytest.fixture()
def differences(db, fiscal_classes) -> None:
    customer(db, 1)
    supplier(db, 9)
    registry.record_answer(db, CUIT, RI, source="nightly", now=NOW)
    review.compare(db, [CUIT], now=NOW)


def _id(db, partner_type: str) -> int:
    return db.query(PartnerTaxReview).filter_by(partner_type=partner_type).one().id


@pytest.mark.parametrize("path", ["", "/revisiones"])
def test_reading_needs_the_page_permission(client, auth_headers, path) -> None:
    assert client.get(URL + path, headers=auth_headers).status_code == 403


def test_changing_needs_its_own_permission(client, db, auth_headers, can_read, differences) -> None:
    assert client.put(f"{URL}/config", json=CONFIG, headers=auth_headers).status_code == 403
    path = f"{URL}/revisiones/{_id(db, 'supplier')}"
    assert client.put(path, json={"status": "reviewed"}, headers=auth_headers).status_code == 403
    assert registry.read_config(db).enabled is False


def test_starts_off_and_saves_who_changed_it(client, auth_headers, can_manage, active_user) -> None:
    before = client.get(URL, headers=auth_headers).json()
    assert before["config"] == {
        "enabled": False,
        "ttl_days": 30,
        "active_days": 90,
        "updated_at": None,
        "updated_by": None,
    }
    assert before["counts"] == {"active": 0, "up_to_date": 0, "failed": 0, "last_checked_at": None}

    saved = client.put(f"{URL}/config", json=CONFIG, headers=auth_headers)

    assert saved.status_code == 200, saved.text
    assert saved.json()["updated_by"] == active_user.nombre
    assert client.get(URL, headers=auth_headers).json()["config"] == saved.json()


@pytest.mark.parametrize("field", ["ttl_days", "active_days"])
@pytest.mark.parametrize("value", [0, 366])
def test_periods_go_from_1_to_365_days(client, auth_headers, can_manage, field, value) -> None:
    assert client.put(f"{URL}/config", json={**CONFIG, field: value}, headers=auth_headers).status_code == 422


def test_customers_are_hidden_without_their_permission(client, db, auth_headers, can_manage, differences) -> None:
    rows = client.get(f"{URL}/revisiones", headers=auth_headers).json()
    assert [r["partner_type"] for r in rows["items"]] == ["supplier"]
    assert client.get(URL, headers=auth_headers).json()["open_reviews"] == 1
    hidden = client.put(f"{URL}/revisiones/{_id(db, 'customer')}", json={"status": "reviewed"}, headers=auth_headers)
    assert hidden.status_code == 404


def test_lists_both_and_filters(client, auth_headers, can_read, can_see_customers, differences) -> None:
    rows = client.get(f"{URL}/revisiones", headers=auth_headers).json()
    assert rows["total"] == 2
    only = client.get(f"{URL}/revisiones?partner_type=customer", headers=auth_headers).json()
    [row] = only["items"]
    assert (row["name"], row["cuit"], row["stored_condition"], row["arca_condition"]) == (
        "Cliente 1",
        CUIT,
        "Responsable Monotributo",
        "Responsable Inscripto",
    )


def test_marking_reviewed_moves_the_row_and_changes_no_condition(
    client, db, auth_headers, can_manage, can_see_customers, differences, active_user
) -> None:
    path = f"{URL}/revisiones/{_id(db, 'customer')}"

    done = client.put(path, json={"status": "reviewed"}, headers=auth_headers).json()

    assert (done["status"], done["reviewed_by"]) == ("reviewed", active_user.nombre)
    assert client.get(f"{URL}/revisiones", headers=auth_headers).json()["total"] == 1
    assert client.get(f"{URL}/revisiones?status=reviewed", headers=auth_headers).json()["total"] == 1
    assert db.get(TBCustomer, (1, 1)).fc_id == FC["MONO"]

    again = client.put(path, json={"status": "open"}, headers=auth_headers).json()
    assert (again["status"], again["reviewed_at"], again["reviewed_by"]) == ("open", None, None)


def test_a_difference_the_job_just_removed_answers_404(
    client, db, auth_headers, can_manage, differences, monkeypatch
) -> None:
    path = f"{URL}/revisiones/{_id(db, 'supplier')}"

    flush = db.flush

    def gone(*args) -> None:
        if any(isinstance(row, PartnerTaxReview) for row in db.dirty):
            raise StaleDataError("0 rows matched")
        flush(*args)

    monkeypatch.setattr(db, "flush", gone)

    assert client.put(path, json={"status": "reviewed"}, headers=auth_headers).status_code == 404


def test_a_difference_removed_right_after_the_mark_does_not_fail(
    client, db, auth_headers, can_manage, differences, monkeypatch
) -> None:
    review_id = _id(db, "supplier")
    commit = db.commit

    def commit_then_gone() -> None:
        marked = any(isinstance(row, PartnerTaxReview) for row in db.identity_map.values())
        commit()
        if marked:
            db.execute(delete(PartnerTaxReview).where(PartnerTaxReview.id == review_id))

    monkeypatch.setattr(db, "commit", commit_then_gone)

    response = client.put(f"{URL}/revisiones/{review_id}", json={"status": "reviewed"}, headers=auth_headers)
    assert (response.status_code, response.json()["status"]) == (200, "reviewed")
