"""The addon `pricing_bridge_links`: what `res.partner` lets a person write, and which refusals a load survives. The
addon's own file runs over a minimal stand-in for Odoo; every contact is invented."""

from __future__ import annotations

import importlib
import sys
from collections.abc import Iterator
from contextlib import nullcontext
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

_ADDON = Path(__file__).resolve().parents[4] / "odoo_addons" / "pricing_bridge_links"
MERGED = ("name", "vat", "pricing_block", "pricing_load_created")


class UserError(Exception):
    pass


class AccessError(UserError):
    pass


class RedirectWarning(Exception):  # noqa: N818 - Odoo's name; it is not a UserError there either
    pass


class Model:
    """Contacts as one record or several, with the plain `write` of Odoo."""

    def __init__(self, *rows: dict[str, Any], loader: bool = False, su: bool = False, **context: Any) -> None:
        self.rows = rows
        self.ids = list(range(1, len(rows) + 1))
        user = SimpleNamespace(has_group=lambda _group: loader)
        self.env = SimpleNamespace(su=su, user=user, context=context, cr=SimpleNamespace(savepoint=None))
        self._fields = dict.fromkeys(MERGED)

    def __iter__(self) -> Iterator[SimpleNamespace]:
        return iter(SimpleNamespace(**row) for row in self.rows)

    def with_context(self, **_context: Any) -> "Model":
        return self

    def create(self, vals_list: list[dict[str, Any]]) -> list[dict[str, Any]]:
        given = {name: self.env.context[f"default_{name}"] for name in MERGED if f"default_{name}" in self.env.context}
        return [contact(**{**given, **vals}) for vals in vals_list]

    def write(self, vals: dict[str, Any]) -> bool:
        for row in self.rows:
            row.update(vals)
        return True


@pytest.fixture()
def module(monkeypatch: pytest.MonkeyPatch) -> Iterator[ModuleType]:
    odoo = ModuleType("odoo")
    odoo._ = lambda message, *args: message % args if args else message
    odoo.api = SimpleNamespace(model=lambda method: method, model_create_multi=lambda method: method)
    odoo.fields = SimpleNamespace(**dict.fromkeys(("Integer", "Char", "Boolean"), lambda *_a, **_k: None))
    odoo.models = SimpleNamespace(Model=Model)
    errors = ModuleType("odoo.exceptions")
    errors.AccessError, errors.RedirectWarning, errors.UserError = AccessError, RedirectWarning, UserError
    package, models = ModuleType("pbl_addon"), ModuleType("pbl_addon.models")
    package.__path__, models.__path__ = [str(_ADDON)], [str(_ADDON / "models")]
    for name, stand_in in (("odoo", odoo), ("odoo.exceptions", errors), ("pbl_addon", package)):
        monkeypatch.setitem(sys.modules, name, stand_in)
    monkeypatch.setitem(sys.modules, "pbl_addon.models", models)
    for name in ("pbl_addon.customers", "pbl_addon.models.res_partner"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    yield importlib.import_module("pbl_addon.models.res_partner")
    for name in ("pbl_addon.customers", "pbl_addon.models.res_partner"):
        sys.modules.pop(name, None)


def contact(**values: Any) -> dict[str, Any]:
    return {"name": "Demo", "vat": False, "pricing_block": False, "pricing_load_created": False, **values}


def merge(module: ModuleType, stays: dict[str, Any], goes: dict[str, Any]) -> None:
    """Odoo's `_update_values`: the values of the one that goes, and over them those of the one that stays."""
    module.ResPartner(stays).write({name: row[name] for row in (goes, stays) for name in MERGED if row[name]})


def test_merging_a_blocked_duplicate_does_not_block_the_good_one(module) -> None:
    good = contact(vat="30000000007")
    merge(module, good, contact(pricing_block="no_document", pricing_load_created=True, name="Duplicate"))
    assert good == contact(vat="30000000007")


def test_merging_a_good_duplicate_does_not_lift_the_block(module) -> None:
    blocked = contact(pricing_block="no_document", pricing_load_created=True)
    merge(module, blocked, contact(vat="30000000007"))
    assert blocked == contact(vat="30000000007", pricing_block="no_document", pricing_load_created=True)


def test_two_blocked_ones_keep_the_reason_of_the_one_that_stays(module) -> None:
    stays = contact(pricing_block="bad_document")
    merge(module, stays, contact(pricing_block="no_document"))
    assert stays["pricing_block"] == "bad_document"


@pytest.mark.parametrize("value", [False, "", "bad_document"])
def test_a_person_never_lifts_nor_changes_a_block(module, value) -> None:
    rows = contact(), contact(pricing_block="no_document")
    with pytest.raises(AccessError):
        module.ResPartner(*rows).write({"name": "New", "pricing_block": value})
    assert [row["name"] for row in rows] == ["Demo", "Demo"]


def test_a_contact_a_person_creates_is_neither_blocked_nor_made_by_a_load(module, caplog) -> None:
    caplog.set_level("INFO")
    values = {"name": "Demo", "pricing_block": "no_document", "pricing_load_created": True}
    assert module.ResPartner().create([values, {"name": "Other"}]) == [contact(), contact(name="Other")]
    assert "pricing_block" in caplog.text and "Demo" not in caplog.text
    assert module.ResPartner(loader=True).create([values]) == [contact(**values)]


def test_neither_do_the_default_values_a_person_calls_with(module, caplog) -> None:
    """Odoo fills what is missing with `default_<field>` of the context, which whoever calls its API chooses."""
    caplog.set_level("INFO")
    defaults = {"default_pricing_block": "no_document", "default_pricing_load_created": True, "default_vat": "1"}
    assert module.ResPartner(**defaults).create([{"name": "Demo"}]) == [contact(vat="1")]
    assert "pricing_block, pricing_load_created" in caplog.text
    loaded = module.ResPartner(loader=True, **defaults).create([{"name": "Demo"}])
    assert loaded == [contact(vat="1", pricing_block="no_document", pricing_load_created=True)]


def test_an_ordinary_contact_leaves_no_line_in_the_log(module, caplog) -> None:
    caplog.set_level("INFO")
    module.ResPartner().create([{"name": "Demo"}])
    module.ResPartner(contact()).write({"name": "New"})
    assert not caplog.text


def test_a_refused_change_does_not_say_the_rest_was_written(module, caplog) -> None:
    caplog.set_level("INFO")
    with pytest.raises(AccessError):
        module.ResPartner(contact(pricing_block="no_document")).write({"name": "New", "pricing_block": False})
    assert not caplog.text


def test_a_value_left_out_is_told_in_the_log(module, caplog) -> None:
    caplog.set_level("INFO")
    module.ResPartner(contact()).write({"pricing_block": "no_document"})
    assert "pricing_block" in caplog.text


def test_a_person_never_says_a_load_made_a_contact_nor_the_opposite(module) -> None:
    by_hand, loaded = contact(), contact(pricing_load_created=True)
    values = {"name": "New", "pricing_load_created": True}
    module.ResPartner(by_hand).write(values)
    module.ResPartner(loaded).write({"name": "New", "pricing_load_created": False})
    assert (by_hand["pricing_load_created"], loaded["pricing_load_created"]) == (False, True)
    assert by_hand["name"] == loaded["name"] == "New"
    assert values == {"name": "New", "pricing_load_created": True}  # the caller's own values are not touched


@pytest.mark.parametrize("who", [{"loader": True}, {"su": True}])
def test_pricing_changes_both(module, who) -> None:
    row = contact(pricing_block="no_document")
    module.ResPartner(row, **who).write({"pricing_block": False, "pricing_load_created": True})
    assert (row["pricing_block"], row["pricing_load_created"]) == (False, True)


def test_a_load_survives_every_refusal_of_odoo(module, monkeypatch) -> None:
    """Archiving a contact somebody signs in with raises `RedirectWarning`, which is not a `UserError`."""
    seen = []
    monkeypatch.setattr(module.customers, "load", lambda *args: seen.append(args) or [])
    module.ResPartner(loader=True).pricing_load_customers([{"pricing_cust_id": 1, "name": "Demo"}])
    refused = seen[0][5]
    assert issubclass(RedirectWarning, refused) and issubclass(UserError, refused)


def test_undoing_keeps_a_contact_odoo_refuses_to_archive(module, monkeypatch) -> None:
    class SignsIn(SimpleNamespace):
        def __setattr__(self, name: str, value: Any) -> None:
            raise RedirectWarning

    contacts = module.ResPartner(loader=True)
    contacts.env.flush_all = lambda: None
    contacts.env.cr.savepoint = nullcontext
    used, archived = SignsIn(id=101, pricing_cust_id=1), SimpleNamespace(id=102, pricing_cust_id=2, active=True)
    contacts.search = lambda _domain: [used, archived]
    monkeypatch.setattr(module.customers, "in_use", lambda _cr, ids: set(ids))
    assert contacts.pricing_unload_customers([[1, 101], [2, 102]]) == [
        {"pricing_cust_id": 1, "result": "kept"},
        {"pricing_cust_id": 2, "result": "archived"},
    ]
    assert archived.active is False
