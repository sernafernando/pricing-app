"""CRM -> Llamadas (`GET /api/crm/llamadas`, owner 23/12): every Anura call, one row per real call, who talked, the
other side, the result, the totals of the filter, the Excel and the recording. Invented people and numbers."""

from __future__ import annotations

import io
from datetime import UTC, date, datetime, timedelta

import pytest
from openpyxl import load_workbook

from app.models.anura import AnuraControlDiario, AnuraCuenta, AnuraLlamada, AnuraSyncEstado
from app.models.auditoria import Auditoria, TipoAccion
from app.models.cliente_contacto import ClienteContacto
from app.models.rrhh_empleado import RRHHEmpleado, RRHHEmpleadoInterno
from app.models.tb_customer import TBCustomer
from app.services.anura import registro, reproduccion
from app.services.anura.client import Grabacion

URL = "/api/crm/llamadas"
VER, CLIENTES, ESCUCHAR = "clientes.ver_registro_llamadas", "clientes.ver", "clientes.escuchar_llamadas"
EDITAR = "clientes.editar_contacto"
PREAT, VENTAS, VENTAS1, DEPOSITO, RECEPCION = 1, 2, 3, 4, 5
DIA = {"desde": "2026-12-22", "hasta": "2026-12-22"}
HORA = datetime(2026, 12, 22, 15, 0, 0, tzinfo=UTC)  # 12:00 in Buenos Aires


@pytest.fixture()
def ver(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, VER)
    grant_permiso(rol_ventas, CLIENTES)


def _leg(ident, segundo, sentido, cuenta, dur, numero=None, *, accion=None, estado="ANSWER", grabada=False, **extra):
    return AnuraLlamada(
        anura_id=ident,
        fecha=HORA + timedelta(seconds=segundo),
        direccion=sentido,
        numero_externo=numero,
        estado=estado,
        ultima_accion=accion,
        duracion_seg=dur,
        segundos_facturados=extra.pop("facturados", dur if estado == "ANSWER" else 0),
        cuenta_id=cuenta,
        cuenta_nombre=extra.pop("nombre", None),
        grabada=grabada,
        **extra,
    )


@pytest.fixture()
def mundo(db):
    db.add_all(
        [
            AnuraCuenta(id=PREAT, nombre="Preatendedor", extension="900", tipo="Preatendedor"),
            AnuraCuenta(id=VENTAS, nombre="VENTAS", extension="800", tipo="Grupo"),
            AnuraCuenta(id=VENTAS1, nombre="Ventas1", extension="201", tipo="Usuario"),
            AnuraCuenta(id=DEPOSITO, nombre="DEPOSITO", extension="301", tipo="Usuario"),
            AnuraCuenta(id=RECEPCION, nombre="Recepcion", extension="400", tipo="Usuario"),
            TBCustomer(comp_id=1, cust_id=100, cust_name="CLIENTE UNO SA", cust_phone1="(011) 2345-6789 / 4444"),
            TBCustomer(comp_id=1, cust_id=200, cust_name="=CLIENTE DOS"),
            ClienteContacto(
                cust_id=200, tipo="telefono", valor="11 9876-5432", valor_normalizado="1198765432", fuente="manual"
            ),
        ]
    )
    persona = RRHHEmpleado(
        nombre="Vendedora", apellido="Demo", dni="1", legajo="1", fecha_ingreso=date(2026, 1, 1), estado="activo"
    )
    persona.internos = [RRHHEmpleadoInterno(anura_cuenta_id=VENTAS1)]
    db.add(persona)
    db.add_all(
        [
            # A customer's call through the Preatendedor and the group, answered by Ventas1: 3 records, 1 call.
            _leg(10, 0, "IN", PREAT, 15, "1123456789", accion="IVR", facturados=16),
            _leg(11, 15, "OUT", PREAT, 211, facturados=200, grabada=True),
            _leg(
                12,
                16,
                "IN",
                VENTAS,
                211,
                "1123456789",
                accion="MULTIDIAL",
                facturados=200,
                grabada=True,
                cuenta_atendio_id=VENTAS1,
            ),
            # Recepcion calls DEPOSITO: 2 records, 1 call.
            _leg(20, 600, "OUT", RECEPCION, 62, facturados=53, grabada=True),
            _leg(21, 600, "IN", DEPOSITO, 62, accion="MULTIDIAL", facturados=53, grabada=True),
            _leg(30, 1200, "OUT", VENTAS1, 40, "1198765432", facturados=30, grabada=True),
            _leg(40, 1800, "IN", PREAT, 17, "1155554444", accion="IVR", facturados=18),
            _leg(50, 2400, "IN", PREAT, 9, accion="VOICEMAIL"),
            _leg(60, 3000, "IN", DEPOSITO, 25, "1155554444", accion="MISSED_CALL", estado="CANCEL"),
            _leg(70, 3600, "OUT", RECEPCION, 12, estado="CONGESTION"),
        ]
    )
    db.flush()
    return persona


def _pedir(client, headers, **params):
    r = client.get(URL, params={**DIA, **params}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.usefixtures("mundo", "ver")
class TestRegistro:
    def test_a_transferred_call_is_one_row_with_its_path_and_only_the_talk_of_who_took_it(self, client, auth_headers):
        fila = _pedir(client, auth_headers)["items"][-1]
        assert fila["direccion"] == "entrante" and fila["resultado"] == "atendida"
        assert (fila["quien"], fila["es_persona"], fila["vinculable"]) == ("Vendedora Demo", True, False)
        assert fila["recorrido"] == ["Preatendedor", "VENTAS", "Vendedora Demo"]
        assert fila["linea"] == "VENTAS (ext. 800)"
        assert fila["clientes"] == [{"cust_id": 100, "nombre": "CLIENTE UNO SA"}]
        assert fila["numero"] == "1123456789" and fila["otra_punta"] is None
        assert fila["hablado_seg"] == 200  # not 16 + 200 + 200
        assert fila["espera_seg"] == 16 + 11  # the menu and the ringing
        assert (fila["anura_id"], fila["grabada"], fila["suelta"]) == (12, True, False)
        assert fila["fecha"].startswith("2026-12-22T15:00:00")

    def test_an_internal_call_goes_from_interno_to_interno(self, client, auth_headers):
        [fila] = _pedir(client, auth_headers, direccion="interna")["items"]
        assert fila["linea"] == "Recepcion (ext. 400)"  # the line of who the row shows: the caller's
        assert (fila["quien"], fila["otra_punta"]) == ("Recepcion", "DEPOSITO")
        assert fila["recorrido"] == ["Recepcion", "DEPOSITO"]
        assert (fila["hablado_seg"], fila["espera_seg"], fila["numero"]) == (53, 9, None)
        assert fila["vinculable"] is True and fila["cuenta_id"] == RECEPCION

    def test_every_call_shows_its_result_and_a_menu_or_voicemail_never_counts_as_talk(self, client, auth_headers):
        body = _pedir(client, auth_headers)
        assert [(f["resultado"], f["hablado_seg"]) for f in body["items"]] == [
            ("perdida", 0),
            ("perdida", 0),
            ("buzon", 0),
            ("menu", 0),
            ("atendida", 30),
            ("atendida", 53),
            ("atendida", 200),
        ]
        assert body["totales"] == {
            "llamadas": 6,
            "atendidas": 3,
            "perdidas": 1,
            "buzon": 1,
            "menu": 1,
            "sueltas": 1,
            "hablado_seg": 283,
            "hablado_promedio_seg": 94,
        }

    def test_unjoined_legs_are_counted_apart_never_in_the_totals(self, client, auth_headers, db):
        db.add(_leg(71, 5000, "OUT", RECEPCION, 80))  # answered, 80 s, without its other half
        db.flush()
        body = _pedir(client, auth_headers)
        assert len(body["items"]) == 8
        assert {k: body["totales"][k] for k in ("llamadas", "atendidas", "perdidas", "sueltas", "hablado_seg")} == {
            "llamadas": 6,
            "atendidas": 3,
            "perdidas": 1,
            "sueltas": 2,
            "hablado_seg": 283,
        }

    def test_only_the_period_s_records_are_read_and_joined(self, client, auth_headers, db, monkeypatch):
        db.add_all([_leg(1000 + n, -86_400 * (n + 2), "OUT", VENTAS1, 5, "1155554444") for n in range(20)])
        db.flush()
        unidos: list[int] = []
        unir = registro.tramos.unir
        monkeypatch.setattr(registro.tramos, "unir", lambda legs: unir((unidos.append(t.anura_id), t)[1] for t in legs))
        _pedir(client, auth_headers)
        assert sorted(unidos) == [10, 11, 12, 20, 21, 30, 40, 50, 60, 70]

    def test_a_call_without_a_number_says_why_and_an_unjoined_leg_is_marked(self, client, auth_headers):
        filas = {f["anura_id"]: f for f in _pedir(client, auth_headers)["items"]}
        assert (filas[50]["otra_punta"], filas[50]["suelta"]) == ("Número privado", False)
        assert (filas[70]["otra_punta"], filas[70]["suelta"]) == ("Sin número informado", True)
        assert filas[70]["quien"] == "Recepcion"

    def test_who_is_never_empty(self, client, auth_headers, db):
        db.add(_leg(80, 4000, "IN", 99, 5, "1155554444", nombre="Linea vieja"))
        db.add(_leg(81, 4100, "IN", None, 5, "1155554444"))
        db.flush()
        filas = {f["anura_id"]: f for f in _pedir(client, auth_headers)["items"]}
        assert (filas[80]["quien"], filas[81]["quien"]) == ("Linea vieja", "Sin línea informada")
        assert filas[81]["vinculable"] is False

    @pytest.mark.parametrize(
        ("params", "ids"),
        [
            ({"direccion": "entrante"}, [60, 50, 40, 12]),
            ({"direccion": "saliente"}, [70, 30]),
            ({"resultado": "perdida"}, [70, 60]),
            ({"minimo_seg": 53}, [21, 12]),
            ({"grabada": "true"}, [30, 21, 12]),
            ({"q": "cliente uno"}, [12]),
            ({"q": "9876-5432"}, [30]),
            ({"q": "5555"}, [60, 40]),
            ({"q": "nadie con ese nombre"}, []),
            ({"quien": f"c{VENTAS}"}, [12]),
            ({"quien": f"c{DEPOSITO}"}, [60, 21]),
            ({"orden": "hablado"}, [12, 21, 30, 70, 60, 50, 40]),
            ({"orden": "fecha", "descendente": "false", "limit": 2}, [12, 21]),
            ({"limit": 2, "offset": 2}, [50, 40]),
        ],
    )
    def test_filters_sort_and_pages(self, client, auth_headers, params, ids):
        assert [f["anura_id"] for f in _pedir(client, auth_headers, **params)["items"]] == ids

    def test_the_totals_are_the_whole_filter_s_not_the_page_s(self, client, auth_headers):
        assert _pedir(client, auth_headers, limit=1)["totales"]["llamadas"] == 6

    def test_the_person_filter_brings_the_calls_on_any_of_their_internos(self, client, auth_headers, mundo):
        assert [f["anura_id"] for f in _pedir(client, auth_headers, quien=f"p{mundo.id}")["items"]] == [30, 12]

    def test_the_period_is_buenos_aires_days_and_a_call_across_midnight_is_whole(self, client, auth_headers, db):
        noche = (datetime(2026, 12, 21, 2, 59, 50, tzinfo=UTC) - HORA).total_seconds()  # 23:59:50 on the 20th
        db.add_all(
            [
                _leg(90, noche, "IN", PREAT, 15, "1123456789", accion="IVR"),
                _leg(91, noche + 15, "OUT", PREAT, 100),
                _leg(92, noche + 16, "IN", DEPOSITO, 100, "1123456789"),
            ]
        )
        db.flush()
        assert [
            f["anura_id"] for f in _pedir(client, auth_headers, desde="2026-12-20", hasta="2026-12-20")["items"]
        ] == [92]
        assert _pedir(client, auth_headers, desde="2026-12-21", hasta="2026-12-21")["items"] == []

    @pytest.mark.parametrize("params", [{"desde": "2026-12-23"}, {"quien": "x1"}, {"orden": "numero"}, {"limit": 500}])
    def test_a_wrong_filter_is_422(self, client, auth_headers, params):
        assert client.get(URL, params={**DIA, **params}, headers=auth_headers).status_code == 422

    def test_the_who_choices_are_the_people_and_the_lines_nobody_holds(self, client, auth_headers, mundo):
        r = client.get(f"{URL}/quienes", headers=auth_headers)
        assert r.json() == [
            {"valor": f"p{mundo.id}", "nombre": "Vendedora Demo", "tipo": "persona"},
            {"valor": f"c{DEPOSITO}", "nombre": "DEPOSITO (ext. 301)", "tipo": "linea"},
            {"valor": f"c{PREAT}", "nombre": "Preatendedor (ext. 900)", "tipo": "linea"},
            {"valor": f"c{RECEPCION}", "nombre": "Recepcion (ext. 400)", "tipo": "linea"},
            {"valor": f"c{VENTAS}", "nombre": "VENTAS (ext. 800)", "tipo": "linea"},
        ]

    def test_it_says_when_anura_was_read_and_the_days_that_do_not_match(self, client, auth_headers, db):
        hoy = registro.hoy()
        db.add(AnuraSyncEstado(id=1, backfill_vacios=0, reconciliado_hasta=HORA))
        for dias, anura, nuestras in ((1, 40, 38), (2, 30, 30), (3, None, 12), (60, 9, 1)):
            db.add(AnuraControlDiario(dia=hoy - timedelta(days=dias), anura=anura, nuestras=nuestras, listo=True))
        db.flush()
        datos = _pedir(client, auth_headers)["actualizacion"]
        assert datos["cada_minutos"] == 5 and datos["leido_hasta"].startswith("2026-12-22T15:00:00")
        assert datos["diferencias"] == [{"dia": (hoy - timedelta(days=1)).isoformat(), "anura": 40, "pricing": 38}]

    @pytest.mark.parametrize(("minutos", "detenida"), [(2, False), (14, False), (16, True), (600, True)])
    def test_it_says_when_the_reading_stopped(self, client, auth_headers, db, minutos, detenida):
        ultima = datetime.now(UTC) - timedelta(minutes=minutos)
        db.add(AnuraSyncEstado(id=1, backfill_vacios=0, reconciliado_hasta=ultima))
        db.flush()
        datos = _pedir(client, auth_headers)["actualizacion"]
        assert datos["detenida"] is detenida
        assert datetime.fromisoformat(datos["leido_hasta"].replace("Z", "+00:00")) == ultima

    def test_a_period_to_the_end_of_the_calendar_is_read_up_to_today(self, client, auth_headers):
        assert _pedir(client, auth_headers, hasta="9999-12-31")["totales"]["llamadas"] == 6
        assert _pedir(client, auth_headers, desde="9999-12-31", hasta="9999-12-31")["items"] == []

    def test_an_interno_named_like_a_formula_stays_text_in_the_excel(self, client, auth_headers, db):
        db.get(AnuraCuenta, DEPOSITO).nombre = "=DEPOSITO"
        db.flush()
        r = client.get(f"{URL}/exportar", params={**DIA, "direccion": "interna"}, headers=auth_headers)
        [_, fila] = load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True)
        assert fila[6] == "'=DEPOSITO"

    def test_before_the_first_read_nothing_is_said_to_be_stopped(self, client, auth_headers):
        datos = _pedir(client, auth_headers)["actualizacion"]
        assert (datos["leido_hasta"], datos["detenida"]) == (None, False)

    def test_the_excel_has_the_whole_filter_and_no_formula(self, client, auth_headers):
        r = client.get(f"{URL}/exportar", params=DIA, headers=auth_headers)
        assert r.status_code == 200, r.text
        filas = list(load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True))
        assert len(filas) == 8
        assert filas[0][:4] == ("Fecha y hora", "Dirección", "Quién", "Línea")
        assert filas[-1][0] == datetime(2026, 12, 22, 12, 0) and filas[-1][4] == "CLIENTE UNO SA"
        assert "Preatendedor → VENTAS → Vendedora Demo" in filas[-1]
        assert filas[-3][4] == "'=CLIENTE DOS"


class TestBuscarClientes:
    """The picker of "Vincular a un cliente": what linking needs, never Mail's permission."""

    RUTA = f"{URL}/clientes"

    def test_it_finds_customers_without_any_mail_permission(
        self, client, auth_headers, mundo, rol_ventas, grant_permiso
    ):
        for permiso in (VER, CLIENTES, EDITAR):
            grant_permiso(rol_ventas, permiso)
        r = client.get(self.RUTA, params={"q": "cliente uno"}, headers=auth_headers)
        assert (r.status_code, r.json()) == (200, [{"cust_id": 100, "nombre": "CLIENTE UNO SA"}])

    @pytest.mark.parametrize("falta", ["ver", "clientes", "editar"])
    def test_it_needs_the_three_permissions(self, client, auth_headers, mundo, rol_ventas, grant_permiso, falta):
        for nombre, permiso in {"ver": VER, "clientes": CLIENTES, "editar": EDITAR}.items():
            if nombre != falta:
                grant_permiso(rol_ventas, permiso)
        assert client.get(self.RUTA, params={"q": "cliente"}, headers=auth_headers).status_code == 403


def test_the_sync_cadence_shown_is_the_worker_s() -> None:
    from app.workers.handlers.anura_llamadas import AnuraLlamadasHandler

    assert AnuraLlamadasHandler.interval == timedelta(minutes=registro.CADA_MINUTOS)


@pytest.mark.usefixtures("mundo")
class TestPermisos:
    @pytest.mark.parametrize("ruta", ["", "/quienes", "/exportar", "/12/grabacion"])
    def test_without_the_log_permission_everything_is_403(self, client, auth_headers, rol_ventas, grant_permiso, ruta):
        for permiso in (CLIENTES, ESCUCHAR):
            grant_permiso(rol_ventas, permiso)
        r = client.get(URL + ruta, params=DIA, headers=auth_headers)
        assert r.status_code == 403 and VER in r.text

    def test_without_the_customers_permission_only_the_number_shows(
        self, client, auth_headers, rol_ventas, grant_permiso
    ):
        grant_permiso(rol_ventas, VER)
        body = _pedir(client, auth_headers)
        assert all(f["clientes"] == [] for f in body["items"])
        assert body["items"][-1]["numero"] == "1123456789"
        assert _pedir(client, auth_headers, q="cliente uno")["items"] == []  # nor can a name be probed by searching
        r = client.get(f"{URL}/exportar", params=DIA, headers=auth_headers)
        filas = list(load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True))
        assert all(not f[4] and not f[5] for f in filas[1:])


class _Anura:
    def __init__(self) -> None:
        self.pedidas: list[int] = []

    def grabacion(self, callid: int) -> Grabacion:
        self.pedidas.append(callid)
        return Grabacion(url="https://rec.anura.test/x?sig=secreto", mime="audio/mpeg")

    def close(self) -> None: ...


class _Audio:
    mime = "audio/mpeg"

    def chunks(self):
        yield b"ID3"

    def close(self) -> None: ...


@pytest.fixture()
def anura(monkeypatch):
    fake = _Anura()
    monkeypatch.setattr(reproduccion.acceso, "configurado", lambda: True)
    monkeypatch.setattr(reproduccion.acceso, "cliente_web", lambda: fake)
    monkeypatch.setattr(reproduccion, "abrir_audio", lambda g: _Audio())
    return fake


@pytest.mark.usefixtures("mundo", "ver")
class TestGrabacion:
    def test_the_log_alone_does_not_listen(self, client, auth_headers, anura):
        r = client.get(f"{URL}/12/grabacion", headers=auth_headers)
        assert r.status_code == 403 and ESCUCHAR in r.text
        assert anura.pedidas == []

    @pytest.mark.parametrize(
        ("anura_id", "entidad", "valores"),
        [
            (12, ("cliente", 100), {"anura_id": 12, "desde": "registro", "cust_ids": [100]}),
            # The leg without a number belongs to the same customer's call.
            (11, ("cliente", 100), {"anura_id": 11, "desde": "registro", "cust_ids": [100]}),
            (21, ("anura_llamada", 21), {"anura_id": 21, "desde": "registro"}),  # nobody's: the call itself
        ],
    )
    def test_a_play_streams_and_is_audited(
        self, client, db, auth_headers, active_user, rol_ventas, grant_permiso, anura, anura_id, entidad, valores
    ):
        usuario_id = active_user.id
        grant_permiso(rol_ventas, ESCUCHAR)
        r = client.get(f"{URL}/{anura_id}/grabacion", headers=auth_headers)
        assert r.status_code == 200 and r.content == b"ID3"
        assert r.headers["cache-control"] == "no-store" and "secreto" not in str(dict(r.headers))
        [fila] = db.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.LLAMADA_ESCUCHADA).all()
        assert (fila.usuario_id, fila.item_id) == (usuario_id, None)
        assert ((fila.entidad_tipo, fila.entidad_id), fila.valores_nuevos) == (entidad, valores)

    @pytest.mark.parametrize("anura_id", [40, 999])
    def test_a_call_without_recording_is_404(self, client, auth_headers, rol_ventas, grant_permiso, anura, anura_id):
        grant_permiso(rol_ventas, ESCUCHAR)
        assert client.get(f"{URL}/{anura_id}/grabacion", headers=auth_headers).status_code == 404
        assert anura.pedidas == []
