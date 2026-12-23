"""CRM D4a daily activity (handoffs/crm-d4-plan.md §7): each seller loads their own day (`crm.cargar_actividad`),
`crm.ver_equipo` sees every seller's days. Weekdays without a load are `sin_cargar`; weekends only when loaded; the
future is never pending. Invented data; today is pinned to Wednesday 2026-12-09."""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from app.core.security import get_password_hash
from app.models.anura import AnuraLlamada
from app.models.crm_actividad import CrmActividadDiaria
from app.models.rrhh_empleado import RRHHEmpleado, RRHHEmpleadoInterno
from app.models.usuario import AuthProvider, RolUsuario, Usuario
from app.services import crm_actividad as servicio
from app.services import crm_whatsapp_conversaciones as whatsapp
from app.services.crm_whatsapp_conversaciones import Conversacion
from tests.conftest import TEST_PASSWORD

CARGAR = "crm.cargar_actividad"
VER_EQUIPO = "crm.ver_equipo"
LISTA = "/api/crm/actividad"
DIA = "/api/crm/actividad/{}"
HOY = date(2026, 12, 9)  # Wednesday

CUERPO = {
    "segmento": "CORPO",
    "reuniones": 1,
    "emails": 3,
    "observaciones": "Cliente pidió cotización de notebooks",
}


# Derived from calls and classes (plan §9): every day carries them, 0 here where no call or class exists.
DERIVADOS = {
    "contactos_efectivos": 0,
    "prospectos_nuevos": 0,
    "cotizaciones": 0,
    "seguimientos": 0,
    "incidentes": 0,
    "conversaciones": 0,
    "sin_clasificar": 0,
    "requerian_respuesta": 0,
    "respondidas": 0,
    "respondidas_mail": 0,
    "cerradas_sin_respuesta": 0,
    "sin_responder": 0,
    "mediana_respuesta_whatsapp_min": None,
    "mediana_respuesta_mail_min": None,
    "nuevos_clientes": 0,
    "conversiones": 0,
}


@pytest.fixture(autouse=True)
def hoy_fijo(monkeypatch) -> None:
    monkeypatch.setattr(servicio, "hoy", lambda: HOY)


def conversaciones_falsas(monkeypatch) -> list[Conversacion]:
    """WhatsApp conversations as `crm_whatsapp_conversaciones` would read them: its query is Postgres-only (its own
    Postgres tests cover it), so these SQLite tests list them by hand. Append to the returned list."""
    lista: list[Conversacion] = []

    def leer(db, usuario_ids, desde, hasta) -> list[Conversacion]:
        ids = set(usuario_ids)
        return [c for c in lista if c.usuario_id in ids and desde <= c.fecha <= hasta]

    monkeypatch.setattr(whatsapp, "conversaciones", leer)
    return lista


@pytest.fixture(autouse=True)
def chats(monkeypatch) -> list[Conversacion]:
    return conversaciones_falsas(monkeypatch)


@pytest.fixture()
def cargar(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, CARGAR)


@pytest.fixture()
def equipo(rol_admin, grant_permiso) -> None:
    grant_permiso(rol_admin, VER_EQUIPO)


def _usuario(db, rol, nombre: str, sm_id: int | None, activo: bool = True) -> Usuario:
    user = Usuario(
        username=nombre.lower().replace(" ", "_"),
        email=f"{nombre.lower().replace(' ', '_')}@example.com",
        nombre=nombre,
        password_hash=get_password_hash(TEST_PASSWORD),
        rol=RolUsuario.VENTAS,
        rol_id=rol.id,
        auth_provider=AuthProvider.LOCAL,
        activo=activo,
        sm_id=sm_id,
    )
    db.add(user)
    db.flush()
    return user


def _cargado(db, usuario: Usuario, fecha: date, **campos: int) -> None:
    db.add(CrmActividadDiaria(usuario_id=usuario.id, fecha=fecha, segmento="CF", actualizado_por=usuario.id, **campos))
    db.flush()


def _dias(vendedor: dict) -> list[tuple[str, str]]:
    return [(d["fecha"], d["estado"]) for d in vendedor["dias"]]


class TestPermisos:
    def test_without_either_permission_every_endpoint_is_403(self, client, auth_headers):
        assert (
            client.get(LISTA, params={"desde": "2026-12-07", "hasta": "2026-12-09"}, headers=auth_headers).status_code
            == 403
        )
        assert client.get(DIA.format("2026-12-07"), headers=auth_headers).status_code == 403
        assert client.put(DIA.format("2026-12-07"), json=CUERPO, headers=auth_headers).status_code == 403

    def test_ver_equipo_alone_reads_the_list_but_not_loads_a_day(self, client, admin_auth_headers, equipo):
        assert (
            client.get(
                LISTA, params={"desde": "2026-12-07", "hasta": "2026-12-09"}, headers=admin_auth_headers
            ).status_code
            == 200
        )
        assert client.put(DIA.format("2026-12-07"), json=CUERPO, headers=admin_auth_headers).status_code == 403


class TestCargar:
    def test_put_creates_then_updates_the_same_row_with_audit(self, client, db, auth_headers, active_user, cargar):
        creado = client.put(DIA.format("2026-12-07"), json=CUERPO, headers=auth_headers)
        assert creado.status_code == 200, creado.text
        assert creado.json() == {**CUERPO, **DERIVADOS, "fecha": "2026-12-07", "estado": "cargado"}
        cambio = client.put(
            DIA.format("2026-12-07"), json={**CUERPO, "emails": 7, "observaciones": None}, headers=auth_headers
        )
        assert (cambio.json()["emails"], cambio.json()["observaciones"]) == (7, None)
        (fila,) = db.query(CrmActividadDiaria).all()
        assert (fila.usuario_id, fila.fecha, fila.emails, fila.actualizado_por) == (
            active_user.id,
            date(2026, 12, 7),
            7,
            active_user.id,
        )
        assert fila.creado_at is not None and fila.actualizado_at is not None

    def test_the_same_body_twice_answers_the_same_day(self, client, db, auth_headers, cargar):
        primero = client.put(DIA.format("2026-12-08"), json=CUERPO, headers=auth_headers)
        segundo = client.put(DIA.format("2026-12-08"), json=CUERPO, headers=auth_headers)
        assert primero.json() == segundo.json()
        assert db.query(CrmActividadDiaria).count() == 1

    def test_a_put_that_loses_the_race_for_its_day_updates_the_winner_instead_of_a_500(
        self, client, db, auth_headers, active_user, cargar, monkeypatch
    ):
        # A double click: the other request inserted the day between this one's lookup and its commit.
        _cargado(db, active_user, date(2026, 12, 4), emails=1)
        buscar = servicio._fila
        llamadas = []

        def tarde(*args):
            llamadas.append(args)
            return None if len(llamadas) == 1 else buscar(*args)

        monkeypatch.setattr(servicio, "_fila", tarde)
        r = client.put(DIA.format("2026-12-04"), json={**CUERPO, "emails": 9}, headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json()["emails"] == 9
        (fila,) = db.query(CrmActividadDiaria).all()
        assert fila.emails == 9

    def test_counters_left_out_are_zero(self, client, auth_headers, cargar):
        r = client.put(DIA.format("2026-12-08"), json={"segmento": "CF"}, headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json()["reuniones"] == 0 and r.json()["emails"] == 0

    @pytest.mark.parametrize("campo", ["cotizaciones", "contactos_efectivos", "nuevos_clientes", "llamadas"])
    def test_a_typed_derived_counter_is_422_and_nothing_is_stored(self, client, db, auth_headers, cargar, campo):
        # Rediseño L3 (plan §9): contacts, prospects, quotes, follow-ups, incidents, new customers and calls are
        # derived, never typed; a typed one must not look accepted.
        r = client.put(DIA.format("2026-12-08"), json={**CUERPO, campo: 5}, headers=auth_headers)
        assert r.status_code == 422, r.text
        assert db.query(CrmActividadDiaria).count() == 0

    def test_the_day_answers_the_typed_fields_and_the_derived_ones(self, client, auth_headers, cargar):
        # 2b: the derived counters join the typed fields; `llamadas` only for a seller with an extension.
        campos = {"fecha", "estado", "segmento", "reuniones", "emails", "observaciones", *DERIVADOS}
        r = client.put(DIA.format("2026-12-08"), json=CUERPO, headers=auth_headers)
        assert set(r.json()) == campos
        assert set(client.get(DIA.format("2026-12-08"), headers=auth_headers).json()) == campos

    def test_today_loads_a_future_date_is_422(self, client, db, auth_headers, cargar):
        assert client.put(DIA.format("2026-12-09"), json=CUERPO, headers=auth_headers).status_code == 200
        r = client.put(DIA.format("2026-12-10"), json=CUERPO, headers=auth_headers)
        assert r.status_code == 422
        assert db.query(CrmActividadDiaria).count() == 1

    def test_corrections_go_back_a_rolling_seven_days_at_most(self, client, db, auth_headers, cargar):
        # Owner 10/12: corrections are allowed for a rolling 7 days (today is 2026-12-09).
        assert client.put(DIA.format("2026-12-02"), json=CUERPO, headers=auth_headers).status_code == 200  # 7 back
        r = client.put(DIA.format("2026-12-01"), json=CUERPO, headers=auth_headers)  # 8 back
        assert r.status_code == 422
        assert r.json()["error"]["message"] == "Solo se puede corregir la actividad de los últimos 7 días"
        assert db.query(CrmActividadDiaria).count() == 1

    @pytest.mark.parametrize(
        "cambio",
        [
            {"reuniones": -1},
            {"emails": -3},
            {"segmento": "PYME"},
            {"segmento": None},
            # ecc2 pre-review: past INTEGER a 500 from Postgres; a realistic cap answers 422 first.
            {"reuniones": 10_001},
            {"emails": 9_999_999_999},
            {"observaciones": "x" * 2001},
        ],
    )
    def test_a_negative_counter_or_unknown_segment_is_422(self, client, db, auth_headers, cargar, cambio):
        r = client.put(DIA.format("2026-12-07"), json={**CUERPO, **cambio}, headers=auth_headers)
        assert r.status_code == 422
        assert db.query(CrmActividadDiaria).count() == 0


class TestDia:
    def test_own_day_loaded_or_sin_cargar(self, client, db, auth_headers, active_user, admin_user, cargar):
        _cargado(db, admin_user, date(2026, 12, 7), emails=9)
        assert client.get(DIA.format("2026-12-07"), headers=auth_headers).json() == {
            "fecha": "2026-12-07",
            "estado": "sin_cargar",
            **DERIVADOS,
        }
        _cargado(db, active_user, date(2026, 12, 7), emails=2)
        propio = client.get(DIA.format("2026-12-07"), headers=auth_headers).json()
        assert (propio["estado"], propio["emails"], propio["segmento"]) == ("cargado", 2, "CF")


class TestListado:
    def test_without_ver_equipo_only_your_own_and_another_user_is_403(
        self, client, db, auth_headers, active_user, rol_ventas, cargar
    ):
        otra = _usuario(db, rol_ventas, "Vendedora Uno", sm_id=5)
        _cargado(db, otra, date(2026, 12, 7))
        _cargado(db, active_user, date(2026, 12, 8), reuniones=2)
        r = client.get(LISTA, params={"desde": "2026-12-07", "hasta": "2026-12-09"}, headers=auth_headers)
        assert r.status_code == 200, r.text
        (vendedor,) = r.json()["vendedores"]
        assert (vendedor["usuario_id"], vendedor["nombre"], vendedor["sm_id"]) == (active_user.id, "Test User", None)
        assert _dias(vendedor) == [
            ("2026-12-07", "sin_cargar"),
            ("2026-12-08", "cargado"),
            ("2026-12-09", "sin_cargar"),
        ]
        assert vendedor["dias"][1]["reuniones"] == 2
        ajeno = {"desde": "2026-12-07", "hasta": "2026-12-09", "usuario_id": otra.id}
        assert client.get(LISTA, params=ajeno, headers=auth_headers).status_code == 403
        propio = {"desde": "2026-12-07", "hasta": "2026-12-09", "usuario_id": active_user.id}
        assert client.get(LISTA, params=propio, headers=auth_headers).status_code == 200

    def test_ver_equipo_sees_every_seller_and_anyone_who_loaded(
        self, client, db, admin_auth_headers, admin_user, rol_ventas, equipo
    ):
        uno = _usuario(db, rol_ventas, "Vendedora Uno", sm_id=5)
        dos = _usuario(db, rol_ventas, "Vendedor Dos", sm_id=6)
        _usuario(db, rol_ventas, "Vendedor Baja", sm_id=7, activo=False)
        _usuario(db, rol_ventas, "Sin Vendedor", sm_id=None)
        _cargado(db, uno, date(2026, 12, 8), emails=4)
        _cargado(db, admin_user, date(2026, 12, 7))
        r = client.get(LISTA, params={"desde": "2026-12-07", "hasta": "2026-12-09"}, headers=admin_auth_headers)
        assert r.status_code == 200, r.text
        vendedores = {v["usuario_id"]: v for v in r.json()["vendedores"]}
        assert set(vendedores) == {uno.id, dos.id, admin_user.id}
        assert _dias(vendedores[uno.id]) == [
            ("2026-12-07", "sin_cargar"),
            ("2026-12-08", "cargado"),
            ("2026-12-09", "sin_cargar"),
        ]
        assert all(estado == "sin_cargar" for _, estado in _dias(vendedores[dos.id]))
        assert vendedores[dos.id]["sm_id"] == 6
        uno_solo = {"desde": "2026-12-07", "hasta": "2026-12-09", "usuario_id": uno.id}
        assert [
            v["usuario_id"] for v in client.get(LISTA, params=uno_solo, headers=admin_auth_headers).json()["vendedores"]
        ] == [uno.id]

    def test_weekend_days_appear_only_when_loaded(self, client, db, auth_headers, active_user, cargar):
        _cargado(db, active_user, date(2026, 12, 5), emails=1)  # Saturday
        r = client.get(LISTA, params={"desde": "2026-12-04", "hasta": "2026-12-07"}, headers=auth_headers)
        (vendedor,) = r.json()["vendedores"]
        assert _dias(vendedor) == [
            ("2026-12-04", "sin_cargar"),
            ("2026-12-05", "cargado"),
            ("2026-12-07", "sin_cargar"),
        ]

    def test_weekdays_after_today_are_omitted(self, client, auth_headers, cargar):
        r = client.get(LISTA, params={"desde": "2026-12-07", "hasta": "2026-12-11"}, headers=auth_headers)
        (vendedor,) = r.json()["vendedores"]
        assert [f for f, _ in _dias(vendedor)] == ["2026-12-07", "2026-12-08", "2026-12-09"]

    @pytest.mark.parametrize(("desde", "hasta"), [("2026-08-01", "2026-12-01"), ("2026-12-09", "2026-12-07")])
    def test_more_than_93_days_or_an_inverted_range_is_422(self, client, auth_headers, cargar, desde, hasta):
        assert client.get(LISTA, params={"desde": desde, "hasta": hasta}, headers=auth_headers).status_code == 422

    def test_93_days_is_accepted(self, client, auth_headers, cargar):
        assert (
            client.get(LISTA, params={"desde": "2026-09-08", "hasta": "2026-12-09"}, headers=auth_headers).status_code
            == 200
        )

    def test_queries_do_not_grow_with_sellers(self, client, db, admin_auth_headers, rol_ventas, equipo, query_counter):
        def leer() -> int:
            with query_counter() as counter:
                client.get(LISTA, params={"desde": "2026-12-01", "hasta": "2026-12-09"}, headers=admin_auth_headers)
            return counter.matching("crm_actividad_diaria")

        uno = _usuario(db, rol_ventas, "Vendedora Uno", sm_id=5)
        _cargado(db, uno, date(2026, 12, 2))
        antes = leer()
        for i in range(4):
            otro = _usuario(db, rol_ventas, f"Vendedor {i}", sm_id=20 + i)
            _cargado(db, otro, date(2026, 12, 3))
        assert leer() == antes


# D4a 2b: `llamadas` is never typed; it is the day's Anura calls of the seller's internos (legajo → its internos).
_ART = ZoneInfo("America/Argentina/Buenos_Aires")
_llamada_ids = iter(range(9000, 10000))


def _legajo(db, usuario: Usuario, cuenta: int | list[int] | None) -> None:
    """The user's legajo holding the interno `cuenta` (several when a list; none when None)."""
    e = RRHHEmpleado(
        nombre="N",
        apellido=usuario.username,
        dni=f"d{usuario.id}",
        legajo=f"L{usuario.id}",
        fecha_ingreso=date(2024, 1, 1),
        usuario_id=usuario.id,
    )
    db.add(e)
    db.flush()
    for c in [] if cuenta is None else [cuenta] if isinstance(cuenta, int) else cuenta:
        db.add(RRHHEmpleadoInterno(empleado_id=e.id, anura_cuenta_id=c))
    db.flush()


def _llamada(db, cuenta: int | None, local: datetime, direccion: str = "saliente") -> None:
    db.add(
        AnuraLlamada(
            anura_id=next(_llamada_ids),
            fecha=local.replace(tzinfo=_ART).astimezone(UTC),
            direccion=direccion,
            numero_externo="1144445555",
            cuenta_id=cuenta,
        )
    )
    db.flush()


class TestLlamadas:
    def test_each_day_counts_the_calls_of_the_sellers_extension_by_business_day(
        self, client, db, admin_auth_headers, rol_ventas, equipo
    ):
        uno = _usuario(db, rol_ventas, "Vendedora Uno", sm_id=5)
        _legajo(db, uno, 4343)
        _cargado(db, uno, date(2026, 12, 8), emails=1)
        _llamada(db, 4343, datetime(2026, 12, 7, 9, 0))
        _llamada(db, 4343, datetime(2026, 12, 7, 23, 30), "entrante")  # 02:30 UTC on the 8th: still the 7th here
        _llamada(db, 4343, datetime(2026, 12, 8, 0, 10))
        _llamada(db, 4343, datetime(2026, 12, 6, 11, 0))  # Sunday, not loaded: not listed
        _llamada(db, 5555, datetime(2026, 12, 7, 10, 0))  # another extension
        _llamada(db, None, datetime(2026, 12, 7, 10, 0))  # no extension at all
        r = client.get(LISTA, params={"desde": "2026-12-06", "hasta": "2026-12-09"}, headers=admin_auth_headers)
        assert r.status_code == 200, r.text
        (vendedor,) = [v for v in r.json()["vendedores"] if v["usuario_id"] == uno.id]
        assert [(d["fecha"], d["estado"], d["llamadas"]) for d in vendedor["dias"]] == [
            ("2026-12-07", "sin_cargar", 2),
            ("2026-12-08", "cargado", 1),
            ("2026-12-09", "sin_cargar", 0),
        ]

    def test_a_seller_without_legajo_or_extension_has_no_llamadas(
        self, client, db, admin_auth_headers, rol_ventas, equipo
    ):
        sin_legajo = _usuario(db, rol_ventas, "Sin Legajo", sm_id=5)
        sin_interno = _usuario(db, rol_ventas, "Sin Interno", sm_id=6)
        _legajo(db, sin_interno, None)
        _llamada(db, None, datetime(2026, 12, 7, 9, 0))
        r = client.get(LISTA, params={"desde": "2026-12-07", "hasta": "2026-12-07"}, headers=admin_auth_headers)
        for v in r.json()["vendedores"]:
            if v["usuario_id"] in (sin_legajo.id, sin_interno.id):
                assert "llamadas" not in v["dias"][0], v["nombre"]

    def test_a_seller_with_several_internos_counts_the_calls_of_all_of_them(
        self, client, db, auth_headers, admin_auth_headers, active_user, cargar, equipo
    ):
        """Owner 14/12: a person may hold several internos (e.g. Recepción and Ventas2); a call on any of them,
        also one answered by them (`cuenta_atendio_id`), counts for that person."""
        _legajo(db, active_user, [4343, 4400])
        _llamada(db, 4343, datetime(2026, 12, 8, 9, 0))
        _llamada(db, 4400, datetime(2026, 12, 8, 10, 0), "entrante")
        db.add(
            AnuraLlamada(
                anura_id=next(_llamada_ids),
                fecha=datetime(2026, 12, 8, 11, 0, tzinfo=_ART).astimezone(UTC),
                direccion="IN",
                numero_externo="1144445555",
                cuenta_id=9100,  # routed through a group, answered by the second interno
                cuenta_atendio_id=4400,
            )
        )
        _llamada(db, 5555, datetime(2026, 12, 8, 12, 0))  # someone else's
        db.flush()
        assert client.get(DIA.format("2026-12-08"), headers=auth_headers).json()["llamadas"] == 3
        r = client.get(
            LISTA,
            params={"desde": "2026-12-08", "hasta": "2026-12-08", "usuario_id": active_user.id},
            headers=admin_auth_headers,
        )
        assert r.status_code == 200, r.text
        assert r.json()["vendedores"][0]["dias"][0]["llamadas"] == 3

    def test_the_own_day_carries_its_calls_and_a_typed_value_is_refused(
        self, client, db, auth_headers, active_user, cargar
    ):
        _legajo(db, active_user, 4343)
        _llamada(db, 4343, datetime(2026, 12, 8, 15, 0))
        dia = client.get(DIA.format("2026-12-08"), headers=auth_headers).json()
        assert (dia["fecha"], dia["estado"], dia["llamadas"]) == ("2026-12-08", "sin_cargar", 1)
        assert (
            client.put(DIA.format("2026-12-08"), json={**CUERPO, "llamadas": 99}, headers=auth_headers).status_code
            == 422
        )
        r = client.put(DIA.format("2026-12-08"), json=CUERPO, headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json()["llamadas"] == 1

    def test_call_queries_do_not_grow_with_sellers(
        self, client, db, admin_auth_headers, rol_ventas, equipo, query_counter
    ):
        def leer() -> tuple[int, int]:
            with query_counter() as counter:
                client.get(LISTA, params={"desde": "2026-12-01", "hasta": "2026-12-09"}, headers=admin_auth_headers)
            return counter.matching("anura_llamadas"), counter.matching("rrhh_empleado_internos")

        uno = _usuario(db, rol_ventas, "Vendedora Uno", sm_id=5)
        _legajo(db, uno, 4343)
        antes = leer()
        for i in range(4):
            otro = _usuario(db, rol_ventas, f"Vendedor {i}", sm_id=20 + i)
            _legajo(db, otro, [5000 + i, 6000 + i])  # several internos each: still one query
            _llamada(db, 5000 + i, datetime(2026, 12, 3, 10, 0))
            _llamada(db, 6000 + i, datetime(2026, 12, 3, 11, 0))
        # The calls and their classes, read once for the sellers and the group; the internos for the sellers, for the
        # calls' names and for the group.
        assert leer() == antes == (2, 3)
