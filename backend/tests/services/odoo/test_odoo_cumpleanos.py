"""Birthdays as Odoo calendar events (L-cumple): the employee files are the source, the Pricing SYSTEM operator's own
Odoo key keeps one all-day public event per person and year (this year and the next) tagged "Cumpleaños".

Odoo is a fake JSON-RPC transport that records every call. Every name, date and key here is INVENTED.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterator, Optional

import httpx
import pytest

from app.core.config import settings
from app.models.rrhh_empleado import RRHHEmpleado
from app.services.odoo import cumpleanos, rpc
from app.services.odoo.rpc import OdooNoConfigurado, OdooRpc

UID_SISTEMA = 77
KEY_SISTEMA = "odookey-SYS-00000000000000000000000000000000"
ETIQUETA = 5
HOY = date(2026, 12, 10)
TAG = {"categ_ids": [ETIQUETA]}
BA = timezone(timedelta(hours=-3))


class FakeOdoo:
    """Answers `/jsonrpc` per (model, method) and records every call as (uid, key, model, method, args, kwargs)."""

    def __init__(self) -> None:
        self.llamadas: list[tuple[int, str, str, str, list, dict]] = []
        self.resultados: dict[tuple[str, str], Any] = {
            ("calendar.event.type", "search_read"): [{"id": ETIQUETA, "name": "Cumpleaños"}],
            ("calendar.event", "search_read"): [],
            ("calendar.event", "create"): [900],
            ("calendar.event", "write"): True,
            ("calendar.event", "unlink"): True,
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        _db, uid, key, model, method, args, kwargs = payload["params"]["args"]
        self.llamadas.append((uid, key, model, method, args, kwargs))
        return httpx.Response(
            200, json={"jsonrpc": "2.0", "id": payload["id"], "result": self.resultados[(model, method)]}
        )

    def de(self, model: str, method: str) -> list[tuple[int, str, str, str, list, dict]]:
        return [c for c in self.llamadas if c[2] == model and c[3] == method]


@pytest.fixture
def odoo(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeOdoo]:
    fake = FakeOdoo()
    monkeypatch.setattr(settings, "ODOO_SISTEMA_UID", UID_SISTEMA)
    monkeypatch.setattr(settings, "ODOO_SISTEMA_KEY", KEY_SISTEMA)
    cliente = OdooRpc("https://odoo.interno.test", "erp", transport=httpx.MockTransport(fake))
    monkeypatch.setattr(rpc, "_cliente", cliente)
    yield fake
    cliente.close()


_dni = iter(range(30000000, 30001000))


def _empleado(db, nombre: str, apellido: str, nacimiento: Optional[date], **extra: Any) -> RRHHEmpleado:
    numero = next(_dni)
    empleado = RRHHEmpleado(
        nombre=nombre,
        apellido=apellido,
        dni=str(numero),
        legajo=f"L{numero}",
        fecha_ingreso=date(2020, 1, 1),
        fecha_nacimiento=nacimiento,
        **extra,
    )
    db.add(empleado)
    db.flush()
    return empleado


# --- pure -------------------------------------------------------------------------------------------------------


def test_each_person_gets_this_years_and_next_years_birthday_without_age_or_birth_year() -> None:
    deseados = cumpleanos.deseados([(10, "Ana", "Demo", date(1990, 3, 15))], HOY)
    assert deseados == {
        (10, 2026): cumpleanos.Cumple(10, "Cumpleaños: Ana Demo", date(2026, 3, 15)),
        (10, 2027): cumpleanos.Cumple(10, "Cumpleaños: Ana Demo", date(2027, 3, 15)),
    }


def test_a_29_february_birthday_falls_on_28_february_in_a_common_year() -> None:
    deseados = cumpleanos.deseados([(11, "Beto", "Bisiesto", date(2000, 2, 29))], date(2027, 6, 1))
    assert deseados[(11, 2027)].fecha == date(2027, 2, 28)
    assert deseados[(11, 2028)].fecha == date(2028, 2, 29)


def test_the_plan_creates_missing_rewrites_changed_and_drops_the_rest() -> None:
    deseados = cumpleanos.deseados(
        [(10, "Ana", "Demo", date(1990, 3, 15)), (12, "Caro", "Nueva", date(1985, 7, 1))], HOY
    )
    existentes = [
        {"id": 1, "name": "Cumpleaños: Ana Demo", "start_date": "2026-03-15", "pricing_legajo_id": 10, **TAG},
        {"id": 2, "name": "Cumpleaños: Ana Vieja", "start_date": "2027-03-14", "pricing_legajo_id": 10, **TAG},
        {"id": 3, "name": "Cumpleaños: Ana Demo", "start_date": "2026-03-15", "pricing_legajo_id": 10, **TAG},
        {"id": 4, "name": "Cumpleaños: Dado De Baja", "start_date": "2026-05-05", "pricing_legajo_id": 13, **TAG},
        {"id": 5, "name": "Cumpleaños: Sin Legajo", "start_date": "2026-05-05", "pricing_legajo_id": False, **TAG},
        # Someone removed the tag in Odoo: same person and year as wanted, so it is re-tagged, not duplicated.
        {
            "id": 6,
            "name": "Cumpleaños: Caro Nueva",
            "start_date": "2026-07-01",
            "pricing_legajo_id": 12,
            "categ_ids": [],
        },
    ]
    plan = cumpleanos.planificar(deseados, existentes, ETIQUETA)
    assert plan.crear == [deseados[(12, 2027)]]
    assert plan.editar == [(2, deseados[(10, 2027)]), (6, deseados[(12, 2026)])]
    assert plan.borrar == [3, 4, 5]


# --- sync against the fake Odoo ----------------------------------------------------------------------------------


def test_the_sync_acts_only_with_the_system_key_and_keeps_odoo_native(db, odoo: FakeOdoo) -> None:
    ana = _empleado(db, "Ana", "Demo", date(1990, 3, 15))
    _empleado(db, "Sin", "Fecha", None)
    _empleado(db, "Dado", "Baja", date(1980, 1, 2), estado="baja")
    _empleado(db, "In", "Activo", date(1981, 1, 3), activo=False)
    odoo.resultados[("calendar.event", "create")] = [900, 901]

    resumen = cumpleanos.reconciliar(db, HOY)

    assert resumen == {"creados": 2, "editados": 0, "borrados": 0}
    assert {(uid, key) for uid, key, *_ in odoo.llamadas} == {(UID_SISTEMA, KEY_SISTEMA)}
    assert odoo.de("calendar.event.type", "search_read")[0][4] == [[["name", "=", "Cumpleaños"]]]
    leidos = odoo.de("calendar.event", "search_read")[0]
    assert leidos[4] == [
        [
            ["user_id", "=", UID_SISTEMA],
            ["start", ">=", "2026-01-01 00:00:00"],
            "|",
            ["categ_ids", "in", [ETIQUETA]],
            ["pricing_legajo_id", "!=", False],
        ]
    ]
    assert leidos[5]["fields"] == ["name", "start_date", "pricing_legajo_id", "categ_ids"]
    (_uid, _key, _m, _met, args, kwargs) = odoo.de("calendar.event", "create")[0]
    assert kwargs == {"context": {"no_mail_to_attendees": True}}
    assert args[0] == [
        {
            "name": "Cumpleaños: Ana Demo",
            "allday": True,
            "start_date": f"{anio}-03-15",
            "stop_date": f"{anio}-03-15",
            "privacy": "public",
            "show_as": "free",
            "partner_ids": [[6, 0, []]],
            "categ_ids": [[6, 0, [ETIQUETA]]],
            "pricing_legajo_id": ana.id,
        }
        for anio in (2026, 2027)
    ]
    assert not odoo.de("calendar.event", "write") and not odoo.de("calendar.event", "unlink")


def test_a_date_change_rewrites_and_a_leave_drops_its_events(db, odoo: FakeOdoo) -> None:
    ana = _empleado(db, "Ana", "Demo", date(1990, 3, 16))
    odoo.resultados[("calendar.event", "search_read")] = [
        {"id": 1, "name": "Cumpleaños: Ana Demo", "start_date": "2026-03-15", "pricing_legajo_id": ana.id, **TAG},
        {"id": 2, "name": "Cumpleaños: Ana Demo", "start_date": "2027-03-15", "pricing_legajo_id": ana.id, **TAG},
        {
            "id": 3,
            "name": "Cumpleaños: Ido Demo",
            "start_date": "2026-04-01",
            "pricing_legajo_id": ana.id + 1000,
            **TAG,
        },
    ]

    assert cumpleanos.reconciliar(db, HOY) == {"creados": 0, "editados": 2, "borrados": 1}
    escrituras = [(c[4][0], c[4][1]) for c in odoo.de("calendar.event", "write")]
    assert escrituras == [
        (
            [1],
            {
                "name": "Cumpleaños: Ana Demo",
                "start_date": "2026-03-16",
                "stop_date": "2026-03-16",
                "categ_ids": [[6, 0, [ETIQUETA]]],
            },
        ),
        (
            [2],
            {
                "name": "Cumpleaños: Ana Demo",
                "start_date": "2027-03-16",
                "stop_date": "2027-03-16",
                "categ_ids": [[6, 0, [ETIQUETA]]],
            },
        ),
    ]
    assert odoo.de("calendar.event", "unlink")[0][4] == [[3]]
    assert not odoo.de("calendar.event", "create")


def test_without_the_system_key_nothing_is_called(db, odoo: FakeOdoo, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ODOO_SISTEMA_KEY", None)
    with pytest.raises(cumpleanos.SistemaNoConfigurado):
        cumpleanos.reconciliar(db, HOY)
    assert odoo.llamadas == []


def test_without_the_tag_in_odoo_nothing_is_written(db, odoo: FakeOdoo) -> None:
    _empleado(db, "Ana", "Demo", date(1990, 3, 15))
    odoo.resultados[("calendar.event.type", "search_read")] = []
    with pytest.raises(OdooNoConfigurado, match="pricing_bridge_links"):
        cumpleanos.reconciliar(db, HOY)
    assert [c[2] for c in odoo.llamadas] == ["calendar.event.type"]


def test_the_system_key_never_shows_in_the_identity_repr(odoo: FakeOdoo) -> None:
    assert KEY_SISTEMA not in repr(cumpleanos.identidad_sistema())


def test_the_listing_reads_only_the_system_users_tagged_events_as_read_only_rows(odoo: FakeOdoo) -> None:
    odoo.resultados[("calendar.event", "search_read")] = [
        {
            "id": 900,
            "name": "Cumpleaños: Ana Demo",
            "start": "2026-12-10 08:00:00",
            "stop": "2026-12-10 18:00:00",
            "allday": True,
        },
    ]
    filas = cumpleanos.listar(datetime(2026, 12, 1, tzinfo=BA), datetime(2026, 12, 8, tzinfo=BA))
    (_uid, _key, _m, _met, args, kwargs) = odoo.de("calendar.event", "search_read")[0]
    assert args[0] == [
        ["user_id", "=", UID_SISTEMA],
        ["categ_ids", "in", [ETIQUETA]],
        ["start", "<", "2026-12-08 03:00:00"],
        ["stop", ">", "2026-12-01 03:00:00"],
    ]
    assert kwargs["fields"] == ["name", "start", "stop", "allday"]
    assert [
        f.model_dump(include={"id", "nombre", "todo_el_dia", "puede_editar", "puede_borrar", "organizador"})
        for f in filas
    ] == [
        {
            "id": 900,
            "nombre": "Cumpleaños: Ana Demo",
            "todo_el_dia": True,
            "puede_editar": False,
            "puede_borrar": False,
            "organizador": None,
        }
    ]
