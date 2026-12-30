"""The list of who should have each Odoo group and who has it there, both ways. Invented data."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from app.core.config import settings
from app.scripts import odoo_groups_check
from app.services.odoo import sync
from app.services.odoo.credenciales import PERMISO_USAR
from tests.services.odoo.test_odoo_p2_sync import FakeBridge, crear_sistema, instalar_puente, nuevo_usuario

NEW_CUSTOMERS = "pricing_bridge_links.group_new_customers"
INVOICES = "pricing_bridge_invoice.group_invoices"
MANAGER = "purchase.group_purchase_manager"


@pytest.fixture
def bridge(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeBridge]:
    yield from instalar_puente(monkeypatch)


@pytest.fixture
def people(db, rol_ventas, rol_admin, grant_permiso, bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch) -> dict:
    crear_sistema(db)
    for code in (PERMISO_USAR, "clientes.crear"):
        grant_permiso(rol_ventas, code)
    grant_permiso(rol_admin, "clientes.crear")
    found = {name: nuevo_usuario(db, rol_ventas, name) for name in ("ana", "beto", "carla")}
    found["dario"] = nuevo_usuario(db, rol_admin, "dario")  # has the permission, not the one that gives an account
    monkeypatch.setattr(settings, "ODOO_SALES_OWN_KEYS_ON", True)
    for name in ("ana", "beto", "carla"):
        sync.sincronizar_usuario(db, found[name].id)
    return found


def _of(lines: list[str], group: str) -> list[str]:
    start = next(i for i, line in enumerate(lines) if line.startswith(group)) + 1
    end = next(i for i in range(start, len(lines)) if not lines[i].startswith("  "))
    return [line.strip() for line in lines[start:end]]


def test_both_ways_person_by_person(db, people, bridge: FakeBridge) -> None:
    bridge.gemelos[people["beto"].id]["groups"] = ["project.group_project_user"]
    bridge.gemelos[people["carla"].id]["by_hand"] = [INVOICES, MANAGER]
    queue, before = sync.OdooSyncPendiente, len(bridge.llamadas)

    lines, ok = odoo_groups_check.report(db)

    assert not ok and lines[-1] == "DIFFERENT: 2 people"
    assert _of(lines, NEW_CUSTOMERS) == [
        "has it and should: ana, carla",
        "should and does NOT have it: beto",
        "has it and should NOT: -",
        "has the permission but no Odoo account: dario",
    ]
    assert _of(lines, INVOICES)[2] == "has it and should NOT: carla"
    assert _of(lines, MANAGER) == ["has it: carla"]
    # It only reads.
    assert db.query(queue).count() == 0
    assert {call[3] for call in bridge.llamadas[before:]} == {"search_read", "get_external_id"}


def test_all_equal_also_with_a_group_that_brings_another(db, rol_ventas, grant_permiso, people, bridge) -> None:
    lines, ok = odoo_groups_check.report(db)
    assert ok and lines[-1] == "ALL EQUAL"

    grant_permiso(rol_ventas, sync.PERMISO_PROYECTOS)
    db.query(sync.OdooSyncPendiente).delete()
    for name in ("ana", "beto", "carla"):
        sync.sincronizar_usuario(db, people[name].id)
    assert odoo_groups_check.report(db)[1]


def test_a_group_that_odoo_does_not_have_yet_is_told(db, people, bridge: FakeBridge) -> None:
    for name in ("ana", "beto", "carla"):
        bridge.gemelos[people[name].id]["groups"] = ["project.group_project_user"]
    bridge.not_installed = {NEW_CUSTOMERS}

    lines, ok = odoo_groups_check.report(db)

    assert not ok and f"{NEW_CUSTOMERS}  (NOT IN ODOO)" in lines
    assert _of(lines, NEW_CUSTOMERS)[1] == "should and does NOT have it: ana, beto, carla"


def test_who_has_no_account_and_who_should_not_have_one_are_told_too(db, people, bridge: FakeBridge) -> None:
    """A sync that never worked, one whose account was archived, one who left and one deleted in Pricing."""
    del bridge.gemelos[people["ana"].id]
    bridge.gemelos[people["beto"].id]["active"] = False
    people["carla"].activo = False
    bridge.gemelos[4242] = dict(bridge.gemelos[people["carla"].id], odoo_user_id=999)
    db.flush()

    lines, ok = odoo_groups_check.report(db)

    assert not ok and lines[-1] == "DIFFERENT: 4 people"
    expected = [
        "has it and should: -",
        "should and does NOT have it: ana, beto",
        "has it and should NOT: #4242, carla",
    ]
    assert _of(lines, "Odoo account") == expected
    assert _of(lines, NEW_CUSTOMERS)[:3] == expected
