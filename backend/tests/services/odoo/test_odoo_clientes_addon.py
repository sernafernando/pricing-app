"""The addon `pricing_bridge_links`: how a batch of customers becomes Odoo contacts. Odoo is replaced by a dictionary;
every name and number is invented."""

from __future__ import annotations

import importlib.util
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

_PATH = Path(__file__).resolve().parents[4] / "odoo_addons" / "pricing_bridge_links" / "customers.py"
_spec = importlib.util.spec_from_file_location("pricing_bridge_links_customers", _PATH)
customers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(customers)
CREATED = customers.CREATED


class Refused(Exception):
    pass


class Forbidden(Refused):
    pass


class Odoo:
    """Its contacts, with a savepoint that puts them back when what was inside fails."""

    def __init__(self) -> None:
        self.contacts: dict[int, dict[str, Any]] = {}
        self.calls: list[str] = []
        self.next_id = 100
        self.forbidden = False
        self.accounts: set[int] = set()  # the contacts with an Odoo user
        self.as_system: dict[int, bool] = {}

    @contextmanager
    def savepoint(self) -> Iterator[None]:
        before = {i: dict(c) for i, c in self.contacts.items()}
        try:
            yield
        except Exception:
            self.contacts = before
            raise

    def _check(self, values: dict[str, Any]) -> None:
        if self.forbidden:
            raise Forbidden
        if values.get("vat") == "bad":
            raise Refused("the document 123 of Demo is wrong")

    def read(self, numbers: list[int]) -> dict[int, dict[str, Any]]:
        return {c["pricing_cust_id"]: c for c in self.contacts.values() if c["pricing_cust_id"] in numbers}

    def create(self, new: list[dict[str, Any]]) -> list[int]:
        self.calls.append(f"create {len(new)}")
        ids = []
        for values in new:
            self._check(values)
            self.next_id += 1
            self.contacts[self.next_id] = {
                "name": False,
                "vat": False,
                "active": True,
                CREATED: False,
                **values,
                "id": self.next_id,
            }
            ids.append(self.next_id)
        return ids

    def write(self, contact_id: int, values: dict[str, Any], has_user: bool) -> None:
        self.calls.append(f"write {contact_id} {sorted(values)}")
        self.as_system[contact_id] = has_user
        self._check(values)
        self.contacts[contact_id].update(values)

    def load(self, *batch: dict[str, Any]) -> list[dict[str, Any]]:
        self.calls = []
        return customers.load(
            list(batch),
            self.read,
            self.create,
            self.write,
            self.accounts.intersection,
            self.savepoint,
            (Refused,),
            stops=(Forbidden,),
        )


@pytest.fixture()
def odoo() -> Odoo:
    return Odoo()


def customer(number: int, **values: Any) -> dict[str, Any]:
    return {"pricing_cust_id": number, "name": f"Demo {number}", **values}


def test_a_batch_is_one_create_and_repeated_it_does_nothing(odoo) -> None:
    batch = [customer(1), customer(2, active=False, vat="")]
    assert odoo.load(*batch) == [
        {"pricing_cust_id": 1, "id": 101, "created": True, "changed": True, "loaded": True},
        {"pricing_cust_id": 2, "id": 102, "created": True, "changed": True, "loaded": True},
    ]
    assert odoo.calls == ["create 2"]
    odoo.contacts[102]["vat"] = False  # how Odoo gives back an empty text
    assert odoo.load(*batch) == [
        {"pricing_cust_id": 1, "id": 101, "created": False, "changed": False, "loaded": True},
        {"pricing_cust_id": 2, "id": 102, "created": False, "changed": False, "loaded": True},
    ]
    assert odoo.calls == []
    assert odoo.load() == []


def test_only_what_changed_is_written_and_in_the_order_of_the_batch(odoo) -> None:
    odoo.load(customer(1), customer(2))
    results = odoo.load(customer(3), customer(2, name="Other", active=False), customer(1))
    assert [(r["pricing_cust_id"], r["created"], r["changed"]) for r in results] == [
        (3, True, True),
        (2, False, True),
        (1, False, False),
    ]
    assert odoo.calls == ["create 1", "write 102 ['active', 'name']"]


def test_a_refused_customer_does_not_stop_the_others_nor_tells_its_data(odoo) -> None:
    odoo.load(customer(1), customer(2))
    results = odoo.load(customer(1, name="New"), customer(2, vat="bad"), customer(3), customer(4, vat="bad"))
    assert [r.get("error") for r in results] == [None, "Refused", None, "Refused"]
    assert [r["pricing_cust_id"] for r in results] == [1, 2, 3, 4]
    assert odoo.read([1])[1]["name"] == "New" and odoo.read([2])[2]["vat"] is False
    assert set(odoo.read([3, 4])) == {3}


@pytest.mark.parametrize("email", ["new@example.com", ""])
def test_the_email_of_a_contact_with_an_odoo_user_is_never_written_and_it_is_told(odoo, email) -> None:
    """With that email anybody resets the account's password."""
    odoo.load(customer(1, email="own@example.com"), customer(2, email="own@example.com"))
    odoo.accounts = {101}
    batch = [customer(1, name="New", email=email), customer(2, email=email)]
    first, second = odoo.load(*batch)
    assert first == {
        "pricing_cust_id": 1, "id": 101, "created": False, "changed": True, "loaded": True, "kept": ["email"]
    }  # fmt: skip
    assert "kept" not in second and second["changed"]
    assert odoo.calls == ["write 101 ['name']", "write 102 ['email']"]
    again = odoo.load(*batch)
    assert (again[0]["changed"], again[0]["kept"], odoo.calls) == (False, ["email"], [])  # told until it is solved
    assert "kept" not in odoo.load(customer(1, email="own@example.com"))[0]


def test_the_contact_of_a_user_is_written_as_the_system_also_without_its_email(odoo) -> None:
    odoo.load(customer(1), customer(2))
    odoo.accounts = {101}
    odoo.load(customer(1, name="New"), customer(2, name="New"))
    assert odoo.as_system == {101: True, 102: False}


def test_nor_when_each_customer_goes_alone(odoo) -> None:
    odoo.load(customer(1, email="own@example.com"), customer(2))
    odoo.accounts = {101}
    results = odoo.load(customer(1, email="new@example.com"), customer(2, vat="bad"))
    assert (results[0]["kept"], results[1]["error"]) == (["email"], "Refused")
    assert odoo.read([1])[1]["email"] == "own@example.com"


def test_without_permission_the_whole_call_fails(odoo) -> None:
    odoo.forbidden = True
    with pytest.raises(Forbidden):
        odoo.load(customer(1), customer(2))
    assert odoo.calls == ["create 2"] and not odoo.contacts


def test_who_made_the_contact_is_known_even_if_the_first_answer_was_lost(odoo) -> None:
    odoo.create([customer(1)])  # not by a load
    odoo.load(customer(2))
    assert [(r["created"], r["loaded"]) for r in odoo.load(customer(1), customer(2))] == [(False, False), (False, True)]


def test_the_rule_of_the_database_is_told() -> None:
    error = Refused("Key (pricing_cust_id)=(1)")
    error.diag = SimpleNamespace(constraint_name="res_partner_pricing_cust_id_uniq")
    assert customers.reason(error) == "Refused: res_partner_pricing_cust_id_uniq"


@pytest.mark.parametrize(
    ("batch", "text"),
    [
        ("x", "list"),
        ([1], "list"),
        ([customer(n) for n in range(1, 202)], "at most 200"),
        ([{"name": "Demo"}], "number"),
        ([customer(0)], "number"),
        ([customer(True)], "number"),
        ([customer(1), customer(1)], "twice"),
        ([customer(1, user_id=1)], "unknown fields: user_id"),
    ],
)
def test_a_wrong_call_is_refused_whole(batch, text) -> None:
    with pytest.raises(customers.BadBatch, match=text):
        customers.check(batch, ["name", "vat"])


def test_a_good_call() -> None:
    customers.check([customer(n) for n in range(1, 201)], ["name"])
    customers.check([], ["name"])
