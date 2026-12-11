"""Birthdays as Odoo calendar events (L-cumple): the employee files are the source, the Pricing SYSTEM operator's own
Odoo key keeps one native yearly series per person (10 years, repaired daily), all day, public, tagged "Cumpleaños".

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
from app.services.odoo.rpc import OdooError, OdooNoConfigurado, OdooRpc

UID_SISTEMA = 77
KEY_SISTEMA = "odookey-SYS-00000000000000000000000000000000"
ETIQUETA = 5
HOY = date(2026, 12, 10)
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
        self.fallan: set[tuple[str, str]] = set()
        # Events of the system user with the tag and NO file link (a series whose linking failed).
        self.huerfanos: list[dict[str, Any]] = []
        self.huerfanos_tras_crear = False  # they only exist once a series was created in this run

    def __call__(self, request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        _db, uid, key, model, method, args, kwargs = payload["params"]["args"]
        self.llamadas.append((uid, key, model, method, args, kwargs))
        if (model, method) in self.fallan:
            error = {
                "message": "Odoo Server Error",
                "data": {"name": "odoo.exceptions.ValidationError", "message": "x"},
            }
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": payload["id"], "error": error})
        return httpx.Response(
            200, json={"jsonrpc": "2.0", "id": payload["id"], "result": self._resultado(model, method, args)}
        )

    def _resultado(self, model: str, method: str, args: list) -> Any:
        if (model, method) == ("calendar.event", "search_read") and ["pricing_legajo_id", "=", False] in args[0]:
            if self.huerfanos_tras_crear and not self.de("calendar.event", "create"):
                return []
            return self.huerfanos
        return self.resultados[(model, method)]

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


def test_each_person_gets_one_yearly_birthday_from_this_year_without_age_or_birth_year() -> None:
    assert cumpleanos.deseados([(10, "Ana", "Demo", date(1990, 3, 15))], HOY) == {
        10: cumpleanos.Cumple(10, "Cumpleaños: Ana Demo", date(2026, 3, 15)),
    }


def test_a_29_february_birthday_recurs_on_28_february_every_year() -> None:
    # A yearly rule on 29 February only hits leap years; the series is anchored on 28 February instead.
    assert cumpleanos.deseados([(11, "Beto", "Bisiesto", date(2000, 2, 29))], date(2028, 6, 1))[11].fecha == date(
        2028, 2, 28
    )


def _serie(id_: int, legajo: int, nombre: str, md: str, anios: range, recurrencia: Any = 31) -> list[dict]:
    return [
        {
            "id": id_ + n,
            "name": nombre,
            "start_date": f"{anio}-{md}",
            "pricing_legajo_id": legajo,
            "recurrence_id": [recurrencia, "Every year"] if recurrencia else False,
        }
        for n, anio in enumerate(anios)
    ]


def test_the_plan_keeps_a_good_series_and_recreates_whatever_does_not_match() -> None:
    deseados = cumpleanos.deseados(
        [
            (10, "Ana", "Demo", date(1990, 3, 15)),  # good series: kept
            (11, "Beto", "Nuevo", date(1990, 4, 1)),  # renamed: recreated
            (12, "Caro", "Sin", date(1990, 5, 1)),  # no series yet: created
            (14, "Dani", "Doble", date(1990, 6, 1)),  # two series: recreated
            (15, "Eli", "Corta", date(1990, 7, 1)),  # series ends this year: recreated
            (16, "Fede", "Suelto", date(1990, 8, 1)),  # not a recurrence: recreated
            (17, "Gabi", "Movida", date(1990, 9, 2)),  # birth date changed: recreated
        ],
        HOY,
    )
    existentes = (
        _serie(100, 10, "Cumpleaños: Ana Demo", "03-15", range(2026, 2036))
        + _serie(200, 11, "Cumpleaños: Beto Viejo", "04-01", range(2026, 2036))
        + _serie(300, 13, "Cumpleaños: Dado De Baja", "05-05", range(2026, 2036))
        + _serie(400, 14, "Cumpleaños: Dani Doble", "06-01", range(2026, 2036))
        + _serie(500, 14, "Cumpleaños: Dani Doble", "06-01", range(2026, 2028), recurrencia=32)
        + _serie(600, 15, "Cumpleaños: Eli Corta", "07-01", range(2026, 2027))
        + _serie(700, 16, "Cumpleaños: Fede Suelto", "08-01", range(2026, 2028), recurrencia=None)
        + _serie(800, 17, "Cumpleaños: Gabi Movida", "09-01", range(2026, 2036))
    )

    plan = cumpleanos.planificar(deseados, existentes, HOY)

    assert plan.crear == [deseados[legajo] for legajo in (11, 12, 14, 15, 16, 17)]
    assert plan.borrar == sorted(f["id"] for f in existentes if f["pricing_legajo_id"] in (11, 13, 14, 15, 16, 17))


# --- sync against the fake Odoo ----------------------------------------------------------------------------------


def test_the_sync_creates_a_native_yearly_series_with_the_system_key(db, odoo: FakeOdoo) -> None:
    ana = _empleado(db, "Ana", "Demo", date(1990, 3, 15))
    _empleado(db, "Sin", "Fecha", None)
    _empleado(db, "Dado", "Baja", date(1980, 1, 2), estado="baja")
    _empleado(db, "In", "Activo", date(1981, 1, 3), activo=False)
    odoo.resultados[("calendar.event", "create")] = 900
    odoo.resultados[("calendar.event", "read")] = [{"id": 900, "recurrence_id": [31, "Every year"]}]
    odoo.resultados[("calendar.event", "search")] = list(range(900, 910))

    assert cumpleanos.reconciliar(db, HOY) == {"creados": 1, "borrados": 0}

    assert {(uid, key) for uid, key, *_ in odoo.llamadas} == {(UID_SISTEMA, KEY_SISTEMA)}
    # By name: a plain internal user cannot read ir.model.data, so the xml id is out of reach (CT110 probe).
    tipo = odoo.de("calendar.event.type", "search_read")[0]
    assert tipo[4] == [[["name", "=", "Cumpleaños"]]]
    assert tipo[5]["order"] == "id asc"  # the addon's record is the oldest one with that name
    # Ownership: the system user's own events that carry the tag AND a file link.
    leidos = odoo.de("calendar.event", "search_read")[0]
    assert leidos[4] == [
        [
            ["user_id", "=", UID_SISTEMA],
            ["categ_ids", "in", [ETIQUETA]],
            ["pricing_legajo_id", "!=", False],
            ["start", ">=", "2026-01-01 00:00:00"],
        ]
    ]
    assert leidos[5]["fields"] == ["name", "start_date", "pricing_legajo_id", "recurrence_id"]
    # Orphans: the system user's tagged events WITHOUT a file link; only the operator writes those.
    huerfanos = odoo.de("calendar.event", "search_read")[1]
    assert huerfanos[4] == [
        [["user_id", "=", UID_SISTEMA], ["categ_ids", "in", [ETIQUETA]], ["pricing_legajo_id", "=", False]]
    ]
    (_uid, _key, _m, _met, args, kwargs) = odoo.de("calendar.event", "create")[0]
    assert kwargs == {"context": {"no_mail_to_attendees": True}}
    assert args == [
        {
            "name": "Cumpleaños: Ana Demo",
            "allday": True,
            "start_date": "2026-03-15",
            "stop_date": "2026-03-15",
            "privacy": "public",
            "show_as": "free",
            "partner_ids": [[6, 0, []]],
            "categ_ids": [[6, 0, [ETIQUETA]]],
            "pricing_legajo_id": ana.id,
            "recurrency": True,
            "rrule_type": "yearly",
            "interval": 1,
            "end_type": "count",
            "count": 10,
        }
    ]
    # Odoo does not copy the link (copy=False) to the occurrences it generates: every occurrence gets it.
    assert odoo.de("calendar.event", "read")[0][4] == [[900]]
    assert odoo.de("calendar.event", "search")[0][4] == [[["recurrence_id", "=", 31]]]
    assert [c[4] for c in odoo.de("calendar.event", "write")] == [
        [list(range(900, 910)), {"pricing_legajo_id": ana.id}]
    ]
    assert not odoo.de("calendar.event", "unlink")


def test_a_date_change_recreates_the_series_and_a_leave_drops_it(db, odoo: FakeOdoo) -> None:
    ana = _empleado(db, "Ana", "Demo", date(1990, 3, 16))
    odoo.resultados[("calendar.event", "search_read")] = _serie(
        1, ana.id, "Cumpleaños: Ana Demo", "03-15", range(2026, 2036)
    ) + _serie(50, ana.id + 1000, "Cumpleaños: Ido Demo", "04-01", range(2026, 2036))
    odoo.resultados[("calendar.event", "create")] = 900
    odoo.resultados[("calendar.event", "read")] = [{"id": 900, "recurrence_id": [32, "Every year"]}]
    odoo.resultados[("calendar.event", "search")] = [900, 901]

    assert cumpleanos.reconciliar(db, HOY) == {"creados": 1, "borrados": 20}

    assert odoo.de("calendar.event", "unlink")[0][4] == [list(range(1, 11)) + list(range(50, 60))]
    assert odoo.de("calendar.event", "create")[0][4][0]["start_date"] == "2026-03-16"


def test_a_series_that_cannot_be_linked_is_deleted_so_no_orphans_stay(db, odoo: FakeOdoo) -> None:
    # Only the first occurrence carries the link until the final write: unlinked occurrences are invisible to the
    # sync (tag AND link), so a failure after the create deletes the series instead of leaving them public forever.
    _empleado(db, "Ana", "Demo", date(1990, 3, 15))
    odoo.resultados[("calendar.event", "create")] = 900
    odoo.resultados[("calendar.event", "read")] = [{"id": 900, "recurrence_id": [31, "Every year"]}]
    odoo.resultados[("calendar.event", "search")] = list(range(900, 910))
    odoo.fallan.add(("calendar.event", "write"))

    with pytest.raises(OdooError):
        cumpleanos.reconciliar(db, HOY)

    assert [c[4] for c in odoo.de("calendar.event", "unlink")] == [[list(range(900, 910))]]


def test_a_series_whose_first_read_fails_is_deleted_whole(db, odoo: FakeOdoo) -> None:
    # The recurrence is unknown: the first event goes by id and its unlinked occurrences as orphans.
    _empleado(db, "Ana", "Demo", date(1990, 3, 15))
    odoo.resultados[("calendar.event", "create")] = 900
    odoo.fallan.add(("calendar.event", "read"))
    odoo.huerfanos = [{"id": i} for i in range(901, 910)]
    odoo.huerfanos_tras_crear = True

    with pytest.raises(OdooError):
        cumpleanos.reconciliar(db, HOY)

    assert [c[4] for c in odoo.de("calendar.event", "unlink")] == [[list(range(900, 910))]]


def test_orphans_left_by_an_earlier_run_are_removed(db, odoo: FakeOdoo) -> None:
    odoo.huerfanos = [{"id": i} for i in range(901, 910)]

    assert cumpleanos.reconciliar(db, HOY) == {"creados": 0, "borrados": 9}
    assert odoo.de("calendar.event", "unlink")[0][4] == [list(range(901, 910))]


def test_the_sync_only_reads_and_deletes_the_system_users_tagged_events(db, odoo: FakeOdoo) -> None:
    """Invariant (config.ODOO_SISTEMA_UID): the system operator organizes only birthdays, and the sync touches nothing
    of it that lacks the "Cumpleaños" tag."""
    odoo.huerfanos = [{"id": 901}]
    cumpleanos.reconciliar(db, HOY)

    lecturas = odoo.de("calendar.event", "search_read")
    assert lecturas
    for _uid, _key, _m, _met, args, _kw in lecturas:
        assert ["user_id", "=", UID_SISTEMA] in args[0]
        assert ["categ_ids", "in", [ETIQUETA]] in args[0]


def test_a_good_series_is_left_alone(db, odoo: FakeOdoo) -> None:
    ana = _empleado(db, "Ana", "Demo", date(1990, 3, 15))
    odoo.resultados[("calendar.event", "search_read")] = _serie(
        1, ana.id, "Cumpleaños: Ana Demo", "03-15", range(2026, 2036)
    )

    assert cumpleanos.reconciliar(db, HOY) == {"creados": 0, "borrados": 0}
    assert [c[3] for c in odoo.llamadas] == ["search_read", "search_read", "search_read"]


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
