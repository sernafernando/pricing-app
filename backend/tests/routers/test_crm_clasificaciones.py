"""CRM D4a 2b (handoffs/crm-d4-plan.md §9, owner Rediseño L3): the seller's day is built from their Anura calls; the
seller only classifies each answered call (contacto efectivo, prospecto nuevo, cotización, seguimiento, incidente) and
the day's counters are counted from those classes, never typed. Corrections for a rolling 7 days. Invented data; today
is pinned to Wednesday 2026-12-09."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from app.models.anura import AnuraLlamada
from app.models.crm_clasificacion import CrmClasificacion

from app.services import crm_actividad as servicio
from tests.routers.test_crm_actividad import _ART, CARGAR, DIA, HOY, LISTA, VER_EQUIPO, _legajo, _usuario

ITEMS = "/api/crm/actividad/{}/items"


@pytest.fixture(autouse=True)
def hoy_fijo(monkeypatch) -> None:
    monkeypatch.setattr(servicio, "hoy", lambda: HOY)


@pytest.fixture()
def cargar(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, CARGAR)


@pytest.fixture()
def equipo(rol_admin, grant_permiso) -> None:
    grant_permiso(rol_admin, VER_EQUIPO)


CLASIFICAR = "/api/crm/actividad/{}/items/{}/{}"
_ids = iter(range(20_000, 21_000))


def _llamada(
    db, cuenta: int | None, local: datetime, atendida: bool = True, numero: str = "1144445555"
) -> AnuraLlamada:
    llamada = AnuraLlamada(
        anura_id=next(_ids),
        fecha=local.replace(tzinfo=_ART).astimezone(UTC),
        direccion="saliente",
        numero_externo=numero,
        estado="ANSWERED" if atendida else "NO ANSWER",
        segundos_facturados=40 if atendida else 0,
        cuenta_id=cuenta,
    )
    db.add(llamada)
    db.flush()
    return llamada


def _clasificar(client, headers, fecha: str, llamada: AnuraLlamada, tipo: str | None, **extra):
    return client.put(CLASIFICAR.format(fecha, "llamada", llamada.id), json={"tipo": tipo, **extra}, headers=headers)


class TestItems:
    def test_the_day_lists_the_calls_of_the_own_extension_with_their_class(
        self, client, db, auth_headers, active_user, cargar
    ):
        _legajo(db, active_user, 4343)
        primera = _llamada(db, 4343, datetime(2026, 12, 8, 9, 0))
        perdida = _llamada(db, 4343, datetime(2026, 12, 8, 23, 30), atendida=False)  # 02:30 UTC on the 9th
        _llamada(db, 4343, datetime(2026, 12, 7, 18, 0))  # another day
        _llamada(db, 5555, datetime(2026, 12, 8, 10, 0))  # another extension
        assert _clasificar(client, auth_headers, "2026-12-08", primera, "cotizacion", cust_id=77).status_code == 200
        r = client.get(ITEMS.format("2026-12-08"), headers=auth_headers)
        assert r.status_code == 200, r.text
        cuerpo = r.json()
        assert (cuerpo["fecha"], cuerpo["editable"]) == ("2026-12-08", True)
        assert [(i["origen"], i["id"], i["clasificable"], i["tipo"], i["cust_id"]) for i in cuerpo["items"]] == [
            ("llamada", primera.id, True, "cotizacion", 77),
            ("llamada", perdida.id, False, None, None),
        ]
        assert (cuerpo["items"][0]["contacto"], cuerpo["items"][0]["direccion"]) == ("1144445555", "saliente")

    def test_a_seller_without_extension_has_no_items_and_days_past_the_window_are_read_only(
        self, client, auth_headers, cargar
    ):
        r = client.get(ITEMS.format("2026-12-01"), headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json() == {"fecha": "2026-12-01", "editable": False, "items": []}

    def test_without_the_permission_is_403(self, client, auth_headers):
        assert client.get(ITEMS.format("2026-12-08"), headers=auth_headers).status_code == 403


class TestClasificar:
    def test_classify_change_and_unclassify_an_answered_call(self, client, db, auth_headers, active_user, cargar):
        _legajo(db, active_user, 4343)
        llamada = _llamada(db, 4343, datetime(2026, 12, 8, 9, 0))
        r = _clasificar(client, auth_headers, "2026-12-08", llamada, "seguimiento")
        assert r.status_code == 200, r.text
        assert (r.json()["id"], r.json()["tipo"]) == (llamada.id, "seguimiento")
        (fila,) = db.query(CrmClasificacion).all()
        assert (fila.usuario_id, fila.fecha, fila.origen, fila.anura_llamada_id, fila.tipo, fila.clasificado_por) == (
            active_user.id,
            date(2026, 12, 8),
            "llamada",
            llamada.id,
            "seguimiento",
            active_user.id,
        )
        assert _clasificar(client, auth_headers, "2026-12-08", llamada, "incidente").json()["tipo"] == "incidente"
        assert db.query(CrmClasificacion).one().tipo == "incidente"
        r = _clasificar(client, auth_headers, "2026-12-08", llamada, None)
        assert (r.status_code, r.json()["tipo"]) == (200, None)
        assert db.query(CrmClasificacion).count() == 0

    def test_another_extensions_call_or_another_days_call_is_404(self, client, db, auth_headers, active_user, cargar):
        _legajo(db, active_user, 4343)
        ajena = _llamada(db, 5555, datetime(2026, 12, 8, 9, 0))
        de_ayer = _llamada(db, 4343, datetime(2026, 12, 7, 9, 0))
        assert _clasificar(client, auth_headers, "2026-12-08", ajena, "cotizacion").status_code == 404
        assert _clasificar(client, auth_headers, "2026-12-08", de_ayer, "cotizacion").status_code == 404
        assert db.query(CrmClasificacion).count() == 0

    @pytest.mark.parametrize(
        ("local", "atendida", "tipo"),
        [
            (datetime(2026, 12, 8, 9, 0), False, "cotizacion"),  # unanswered: nothing to classify
            (datetime(2026, 12, 1, 9, 0), True, "cotizacion"),  # 8 days back: past the rolling window
            (datetime(2026, 12, 8, 9, 0), True, "venta"),  # not one of the five classes
        ],
    )
    def test_unanswered_out_of_window_or_unknown_class_is_422(
        self, client, db, auth_headers, active_user, cargar, local, atendida, tipo
    ):
        _legajo(db, active_user, 4343)
        llamada = _llamada(db, 4343, local, atendida=atendida)
        r = _clasificar(client, auth_headers, local.date().isoformat(), llamada, tipo)
        assert r.status_code == 422, r.text
        assert db.query(CrmClasificacion).count() == 0

    def test_the_oldest_day_of_the_window_still_takes_a_class(self, client, db, auth_headers, active_user, cargar):
        _legajo(db, active_user, 4343)
        llamada = _llamada(db, 4343, datetime(2026, 12, 2, 9, 0))
        assert _clasificar(client, auth_headers, "2026-12-02", llamada, "cotizacion").status_code == 200


class TestContadores:
    def test_each_day_counts_its_classes_and_what_is_left_unclassified(
        self, client, db, auth_headers, active_user, cargar
    ):
        _legajo(db, active_user, 4343)
        a = _llamada(db, 4343, datetime(2026, 12, 8, 9, 0))
        b = _llamada(db, 4343, datetime(2026, 12, 8, 10, 0))
        _llamada(db, 4343, datetime(2026, 12, 8, 11, 0))  # answered, left unclassified
        _llamada(db, 4343, datetime(2026, 12, 8, 12, 0), atendida=False)  # never asks for a class
        _clasificar(client, auth_headers, "2026-12-08", a, "cotizacion")
        _clasificar(client, auth_headers, "2026-12-08", b, "cotizacion")
        r = client.get(LISTA, params={"desde": "2026-12-08", "hasta": "2026-12-09"}, headers=auth_headers)
        assert r.status_code == 200, r.text
        (vendedor,) = r.json()["vendedores"]
        martes, miercoles = vendedor["dias"]
        assert (martes["llamadas"], martes["cotizaciones"], martes["seguimientos"], martes["sin_clasificar"]) == (
            4,
            2,
            0,
            1,
        )
        assert (miercoles["llamadas"], miercoles["cotizaciones"], miercoles["sin_clasificar"]) == (0, 0, 0)
        dia = client.get(DIA.format("2026-12-08"), headers=auth_headers).json()
        assert (dia["contactos_efectivos"], dia["cotizaciones"], dia["sin_clasificar"]) == (0, 2, 1)

    def test_class_queries_do_not_grow_with_sellers(
        self, client, db, admin_auth_headers, rol_ventas, equipo, query_counter
    ):
        def leer() -> int:
            with query_counter() as counter:
                client.get(LISTA, params={"desde": "2026-12-01", "hasta": "2026-12-09"}, headers=admin_auth_headers)
            return counter.matching("crm_clasificaciones")

        uno = _usuario(db, rol_ventas, "Vendedora Uno", sm_id=5)
        _legajo(db, uno, 4343)
        antes = leer()
        for i in range(4):
            otro = _usuario(db, rol_ventas, f"Vendedor {i}", sm_id=20 + i)
            _legajo(db, otro, 5000 + i)
            _llamada(db, 5000 + i, datetime(2026, 12, 3, 10, 0))
        assert leer() == antes
