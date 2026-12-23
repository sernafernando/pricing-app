"""Control Depósito: the old backlog is marked, not lost (owner 23/12: "poneles un tilde como que son viejos para no
perderlos"). Real endpoints; invented data."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.models.operador import Operador
from app.models.rma_caso import RmaCaso
from app.models.rma_caso_historial import RmaCasoHistorial
from app.models.rma_caso_item import RmaCasoItem
from app.models.rma_control_deposito_item import ControlDepoItem
from app.services.control_deposito_service import ControlDepositoService

URL = "/api/rma-control-deposito"
TODAY = datetime.now(UTC)
RANGE = {"fecha_desde": (TODAY - timedelta(days=1)).date().isoformat()}


@pytest.fixture()
def entry(db, active_user):
    """A checklist entry made by the real service, as RMA makes it."""

    def make(serial: str | None, *, old: bool = False, estado: str = "pendiente", ean: str = "779", days_ago: int = 0):
        n = db.query(RmaCaso).count() + 1
        caso = RmaCaso(numero_caso=f"RMA-2026-{n:04d}")
        db.add(caso)
        db.flush()
        item = RmaCasoItem(caso_id=caso.id, serial_number=serial, ean=ean, producto_desc=f"Producto {serial}")
        db.add(item)
        db.flush()
        row = ControlDepositoService(db).crear_entrada(item, caso, user_id=active_user.id)
        row.estado, row.marcado_viejo, row.created_at = estado, old, TODAY - timedelta(days=days_ago)
        db.commit()
        return row

    return make


@pytest.fixture()
def api(client, auth_headers, rol_ventas, grant_permiso):
    grant_permiso(rol_ventas, "rma.control_deposito")

    class Api:
        def listar(self, **params):
            r = client.get(f"{URL}/", params=params, headers=auth_headers)
            assert r.status_code == 200, r.text
            return [(i["serial_number"], i["viejo"]) for i in r.json()["items"]]

        def stats(self, **params):
            r = client.get(f"{URL}/stats", params=params, headers=auth_headers)
            assert r.status_code == 200, r.text
            return r.json()

        def scan(self, codigo, **body):
            return client.post(f"{URL}/scan", json={"codigo": codigo, **body}, headers=auth_headers)

        def marcar(self, ids, viejo):
            return client.put(f"{URL}/viejos", json={"ids": ids, "viejo": viejo}, headers=auth_headers)

    return Api()


def test_a_new_entry_is_current(entry, api) -> None:
    entry("NUEVO")

    assert api.listar() == [("NUEVO", False)]


def test_by_default_the_list_and_the_counters_show_only_the_current_ones(entry, api) -> None:
    entry("ACTUAL")
    entry("VIEJO", old=True, days_ago=60)

    assert api.listar() == [("ACTUAL", False)]
    assert api.stats() == {"pendiente": 1, "rma": 0, "deposito": 0, "no_baja": 0, "total": 1, "viejos": 1}


def test_ver_viejos_adds_all_of_them_whatever_the_dates(entry, api) -> None:
    entry("ACTUAL")
    entry("FUERA DE FECHA", days_ago=60)
    entry("VIEJO", old=True, days_ago=60)

    assert api.listar(**RANGE, ver_viejos=True) == [("ACTUAL", False), ("VIEJO", True)]
    stats = api.stats(**RANGE, ver_viejos=True)
    assert (stats["pendiente"], stats["total"], stats["viejos"]) == (2, 2, 1)


def test_the_count_of_old_ones_does_not_depend_on_the_dates(entry, api) -> None:
    entry("VIEJO", old=True, days_ago=60)

    assert api.stats(**RANGE)["viejos"] == 1


def test_state_and_search_also_filter_the_old_ones(entry, api) -> None:
    entry("VIEJO-A", old=True)
    entry("VIEJO-B", old=True)

    assert api.listar(ver_viejos=True, search="VIEJO-B") == [("VIEJO-B", True)]
    assert api.listar(ver_viejos=True, estado="rma") == []


def test_an_old_one_is_scanned_as_usual_and_stops_being_old(entry, api, db) -> None:
    row = entry("VIEJO", old=True)
    operador = Operador(pin="1234", nombre="Operador Inventado", activo=True)
    db.add(operador)
    db.commit()

    first = api.scan("VIEJO")
    assert (first.status_code, first.json()["action"], first.json()["item"]["viejo"]) == (200, "rma_scan", False)
    assert api.listar() == [("VIEJO", False)]
    assert api.stats()["viejos"] == 0
    assert api.scan("VIEJO").json()["requires_operador"] is True
    assert api.scan("VIEJO", operador_id=operador.id).json()["action"] == "deposito_scan"
    db.refresh(row)
    assert row.estado == "deposito"


def test_a_serie_that_is_both_old_and_current_scans_the_current_one(entry, api, db) -> None:
    old, current = entry("REPETIDA", old=True), entry("REPETIDA")

    assert api.scan("REPETIDA").json()["item"]["id"] == current.id
    assert api.scan("REPETIDA").json()["item"]["id"] == current.id  # its second scan, not the old one's first
    db.refresh(old)
    assert (old.estado, old.viejo) == ("pendiente", True)


def _send_again(client, auth_headers, row):
    return client.put(
        f"/api/rma-seguimiento/{row.caso_id}/items/{row.rma_caso_item_id}",
        json={"enviado_fisicamente_deposito": True},
        headers=auth_headers,
    )


def test_an_old_one_that_rma_sends_again_is_current_from_today(
    entry, api, client, auth_headers, rol_ventas, grant_permiso, db, active_user
) -> None:
    grant_permiso(rol_ventas, "rma.gestionar")
    row = entry("REENVIADO", old=True)
    row.created_at = datetime(2026, 4, 24, 1, 30, tzinfo=UTC)  # 23/04 at 22:30 in Argentina
    db.commit()

    assert _send_again(client, auth_headers, row).status_code == 200

    assert api.listar(**RANGE) == [("REENVIADO", False)]
    assert api.stats()["viejos"] == 0
    [log] = db.query(RmaCasoHistorial).filter_by(campo="control_deposito_viejo").all()
    assert (log.valor_anterior, log.valor_nuevo, log.usuario_id) == ("sí, enviado el 23/04/2026", "no", active_user.id)


def test_a_current_one_sent_again_keeps_its_date(
    entry, api, client, auth_headers, rol_ventas, grant_permiso, db
) -> None:
    grant_permiso(rol_ventas, "rma.gestionar")
    row = entry("ACTUAL", days_ago=60)
    before = row.created_at

    assert _send_again(client, auth_headers, row).status_code == 200

    db.refresh(row)
    assert row.created_at == before
    assert db.query(RmaCasoHistorial).filter_by(campo="control_deposito_viejo").count() == 0


def test_an_ean_of_one_current_and_old_ones_scans_the_current_one(entry, api) -> None:
    entry("V1", old=True)
    current = entry("ACTUAL")
    entry("V2", old=True)

    assert api.scan("779").json()["item"]["id"] == current.id
    assert api.scan("779").json()["requires_operador"] is True  # its second scan


def _offered(r) -> list[int]:
    assert (r.status_code, r.json()["elegir"]) == (409, True)
    return [i["id"] for i in r.json()["items"]]


def test_an_ean_of_several_current_ones_offers_only_them(entry, api) -> None:
    entry("V1", old=True)
    a, b = entry("A"), entry(None)

    assert _offered(api.scan("779")) == [a.id, b.id]


@pytest.mark.parametrize("old", [False, True])
def test_a_unit_in_rma_scanned_again_by_its_ean_never_moves_a_pending_one(entry, api, db, old) -> None:
    a, b = entry("A", old=old), entry(None, old=old)
    api.scan("779", item_id=a.id)

    r = api.scan("779")

    assert _offered(r) == [a.id, b.id]
    assert [i["estado"] for i in r.json()["items"]] == ["rma", "pendiente"]
    db.refresh(b)
    assert (b.estado, b.pistoleado_rma_por, b.pistoleado_rma_fecha) == ("pendiente", None, None)

    assert api.scan("779", item_id=a.id).json()["requires_operador"] is True
    assert api.scan("779", item_id=b.id).json()["item"]["estado"] == "rma"


def test_the_result_names_the_unit_that_moved(entry, api, db) -> None:
    a, b = entry("A"), entry(None, ean="555")
    db.add(Operador(id=1, pin="4321", nombre="Operador", activo=True))
    db.commit()

    assert api.scan("A").json()["message"] == f"A · {a.numero_caso} → RMA"
    assert api.scan("A", operador_id=1).json()["message"] == f"A · {a.numero_caso} → Depósito"
    assert api.scan("555").json()["message"] == f"Sin serie · {b.numero_caso} → RMA"


def test_with_none_pending_the_ones_in_rma_are_offered_and_the_pin_is_for_the_chosen_one(entry, api, db) -> None:
    a, b = entry(None, estado="rma"), entry(None, estado="rma")
    operador = Operador(pin="4321", nombre="Operador", activo=True)
    db.add(operador)
    db.commit()

    assert _offered(api.scan("779")) == [a.id, b.id]
    asked = api.scan("779", item_id=b.id).json()
    assert (asked["requires_operador"], asked["item"]["id"]) == (True, b.id)
    done = api.scan("779", item_id=b.id, operador_id=operador.id).json()
    assert (done["item"]["id"], done["item"]["estado"]) == (b.id, "deposito")
    assert api.scan("779").json()["item"]["id"] == a.id


def test_an_ean_of_old_ones_only_offers_them_and_the_chosen_one_is_scanned(entry, api, db) -> None:
    first, second = entry("V1", old=True), entry(None, old=True)

    r = api.scan("779")
    assert (r.status_code, r.json()["elegir"]) == (409, True)
    assert [i["id"] for i in r.json()["items"]] == [first.id, second.id]
    assert set(r.json()["items"][0]) >= {"serial_number", "numero_caso", "producto_desc", "created_at"}

    r = api.scan("779", item_id=second.id)
    assert (r.status_code, r.json()["item"]["id"], r.json()["item"]["estado"]) == (200, second.id, "rma")
    db.refresh(first)
    assert first.viejo is True


def test_a_single_old_one_is_scanned_by_its_ean(entry, api) -> None:
    row = entry("V1", old=True)

    assert api.scan("779").json()["item"]["id"] == row.id


def test_only_an_active_item_of_that_code_can_be_chosen(entry, api) -> None:
    finished, other = entry("A", estado="deposito"), entry("B", ean="555")

    for row in (finished, other):
        r = api.scan("779", item_id=row.id)
        assert (r.status_code, "Volvé a escanear" in r.json()["error"]["message"]) == (409, True)


def test_no_baja_also_takes_it_out_of_the_old_ones(entry, api, client, auth_headers, rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "rma.control_deposito_no_baja")
    row = entry("VIEJO", old=True)

    r = client.post(f"{URL}/{row.id}/no-baja", json={"motivo": "Outlet"}, headers=auth_headers)

    assert (r.status_code, r.json()["item"]["viejo"]) == (200, False)
    assert api.stats()["viejos"] == 0


def test_several_are_marked_and_unmarked_with_a_record_of_who(entry, api, db, active_user) -> None:
    a, b = entry("A"), entry("B")

    r = api.marcar([a.id, b.id], True)

    assert (r.status_code, r.json()) == (200, {"cambiados": 2, "omitidos": 0})
    assert api.listar() == []
    log = db.query(RmaCasoHistorial).order_by(RmaCasoHistorial.id).all()
    assert [(h.caso_item_id, h.campo, h.valor_anterior, h.valor_nuevo, h.usuario_id) for h in log] == [
        (a.rma_caso_item_id, "control_deposito_viejo", "no", "sí", active_user.id),
        (b.rma_caso_item_id, "control_deposito_viejo", "no", "sí", active_user.id),
    ]
    assert {row.estado for row in db.query(ControlDepoItem)} == {"pendiente"}

    assert api.marcar([a.id], False).json() == {"cambiados": 1, "omitidos": 0}
    assert api.listar() == [("A", False)]


def test_what_cannot_change_is_left_alone_and_reported(entry, api, db) -> None:
    scanned, already, pending = entry("ESCANEADO", estado="rma"), entry("YA", old=True), entry("P")

    r = api.marcar([scanned.id, already.id, pending.id, pending.id, 999999], True)

    assert r.json() == {"cambiados": 1, "omitidos": 3}
    assert db.query(RmaCasoHistorial).count() == 1
    db.refresh(scanned)
    assert (scanned.marcado_viejo, scanned.viejo) == (False, False)


def test_marking_needs_the_permission_of_the_screen(client, auth_headers, entry) -> None:
    row = entry("A")

    r = client.put(f"{URL}/viejos", json={"ids": [row.id], "viejo": True}, headers=auth_headers)

    assert r.status_code == 403


@pytest.mark.parametrize("ids", [[], list(range(1, 202))])
def test_marking_takes_from_1_to_200(api, ids) -> None:
    assert api.marcar(ids, True).status_code == 422


# ── Every combination of units behind one scanned code ──────────────
# C current, V from the old backlog; P pending, R in RMA, D finished in Depósito. The answer to a scan of the code:
# a unit ("CP": it moves on, a pending one to RMA and one in RMA by asking the PIN), "first" (the oldest entry of the
# two), "list ..." (the units offered, nothing moves) or "done" (400, already finished).
_BY_EAN = {
    "CP": "CP", "CR": "CR", "VP": "VP", "VR": "VR", "CD": "done", "VD": "done",
    "CP CP": "list CP CP", "CP CR": "list CP CR", "CP VP": "CP", "CP VR": "list CP VR", "CP CD": "CP", "CP VD": "CP",
    "CR CR": "list CR CR", "CR VP": "CR", "CR VR": "list CR VR", "CR CD": "CR", "CR VD": "CR",
    "VP VP": "list VP VP", "VP VR": "list VP VR", "VP CD": "VP", "VP VD": "VP",
    "VR VR": "list VR VR", "VR CD": "VR", "VR VD": "VR",
    "CD CD": "done", "CD VD": "done", "VD VD": "done",
    "CP VP VP": "CP", "CR VP VP": "CR", "CP VP VR": "list CP VR", "CR VP VR": "list CR VR",
    "CP CR VP": "list CP CR", "VP VP VR": "list VP VP VR", "CP VR CD": "list CP VR",
}  # fmt: skip
_BY_SERIE = {
    "CP": "CP", "CR": "CR", "VP": "VP", "VR": "VR", "CD": "done", "VD": "done",
    "CP CP": "first", "CP CR": "first", "CP VP": "CP", "CP VR": "first", "CP CD": "CP", "CP VD": "CP",
    "CR CR": "first", "CR VP": "CR", "CR VR": "first", "CR CD": "CR", "CR VD": "CR",
    "VP VP": "first", "VP VR": "VR", "VP CD": "VP", "VP VD": "VP",
    "VR VR": "first", "VR CD": "VR", "VR VD": "VR",
    "CD CD": "done", "CD VD": "done", "VD VD": "done",
}  # fmt: skip
_ESTADOS = {"P": "pendiente", "R": "rma", "D": "deposito"}


def _cases():
    """Each row in both orders of arrival: which unit is older must only matter where the table says "first"."""
    for by, table in (("ean", _BY_EAN), ("serie", _BY_SERIE)):
        for units, answer in table.items():
            for order in dict.fromkeys((tuple(units.split()), tuple(reversed(units.split())))):
                yield pytest.param(by, order, answer, id=f"{by}: {' '.join(order)} -> {answer}")


@pytest.mark.parametrize(("by", "units", "answer"), _cases())
def test_what_a_scan_does_with_every_combination_of_units(entry, api, db, by, units, answer) -> None:
    rows = [entry(None if by == "ean" else "REPETIDA", old=u[0] == "V", estado=_ESTADOS[u[1]]) for u in units]

    r = api.scan("779" if by == "ean" else "REPETIDA")

    moved = None
    if answer == "done":
        assert r.status_code == 400
    elif answer.startswith("list"):
        offered = [row.id for row, u in zip(rows, units) if u in answer.split()[1:]]
        assert _offered(r) == offered
    else:
        i = 0 if answer == "first" else units.index(answer)
        assert (r.status_code, r.json()["item"]["id"]) == (200, rows[i].id)
        assert r.json()["requires_operador"] is (units[i][1] == "R")
        moved = i if units[i][1] == "P" else None
    for i, (row, u) in enumerate(zip(rows, units)):
        db.refresh(row)
        assert row.estado == ("rma" if i == moved else _ESTADOS[u[1]])
