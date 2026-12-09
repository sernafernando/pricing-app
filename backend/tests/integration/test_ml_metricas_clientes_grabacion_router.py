"""`GET /ml-metricas/board/clientes/llamadas/{anura_id}/grabacion` (anura stage 2, S7-S9): play a recorded call from
the customer panel. Needs the Clientes view gates AND the new `clientes.escuchar_llamadas`; the call must be one of
that customer's (linked by its phones) and recorded; same PM scope as the calls list. The audio is streamed through
Pricing (never stored); every play is audited; the recording URL never reaches the answer or a log."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

import pytest

from app.models.anura import AnuraLlamada
from app.models.auditoria import Auditoria, TipoAccion
from app.models.tb_customer import TBCustomer
from app.routers import ml_metricas
from app.services.anura.client import AnuraError, Grabacion
from tests.integration.test_ml_metricas_board_router import _grant

URL = "/api/ml-metricas/board/clientes/llamadas/{}/grabacion"
FUERA = "ventas_fuera.ver_metricas_pdf"
# Every salesperson's customers (metricas-vendedor-scope S2); the seller scope has its own tests.
TODOS = "ventas_fuera.ver_todos_vendedores"
ESCUCHAR = "clientes.escuchar_llamadas"
AUDIO_URL = "https://rec.anura.test/media/call-1.mp3?X-Amz-Signature=sig-secret-123"
PARAMS = {"canal": "fuera", "cliente": "c:100"}


@pytest.fixture()
def llamadas(db):
    db.add(TBCustomer(comp_id=1, cust_id=100, cust_phone1="11 2345-6789"))
    db.add(TBCustomer(comp_id=1, cust_id=200, cust_phone1="11 9999-8888"))
    for anura_id, numero, grabada in ((1, "1123456789", True), (2, "1123456789", False), (3, "1199998888", True)):
        db.add(
            AnuraLlamada(
                anura_id=anura_id,
                fecha=datetime(2026, 12, 2, 13, anura_id, tzinfo=UTC),
                direccion="IN",
                numero_externo=numero,
                estado="ANSWERED",
                duracion_seg=60,
                segundos_facturados=50,
                grabada=grabada,
            )
        )
    db.flush()


class FakeAnura:
    def __init__(self, grabacion=None, error: Exception | None = None) -> None:
        self.pedidas: list[int] = []
        self.cerrado = False
        self._grabacion = grabacion
        self._error = error

    def grabacion(self, callid: int):
        self.pedidas.append(callid)
        if self._error:
            raise self._error
        return self._grabacion

    def close(self) -> None:
        self.cerrado = True


class FakeAudio:
    mime = "audio/mpeg"

    def __init__(self) -> None:
        self.cerrado = False

    def chunks(self):
        yield b"ID3-"
        yield b"audio"
        self.cerrado = True

    def close(self) -> None:
        self.cerrado = True


@pytest.fixture()
def anura(monkeypatch):
    fake = FakeAnura(Grabacion(url=AUDIO_URL, mime="audio/mpeg"))
    abiertas: list[str] = []
    monkeypatch.setattr(ml_metricas.anura_acceso, "configurado", lambda: True)
    monkeypatch.setattr(ml_metricas.anura_acceso, "cliente_web", lambda: fake)

    def abrir(grabacion):
        abiertas.append(grabacion.url)
        return FakeAudio()

    monkeypatch.setattr(ml_metricas, "abrir_audio", abrir)
    fake.abiertas = abiertas
    return fake


def _escuchas(db) -> list[Auditoria]:
    return db.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.LLAMADA_ESCUCHADA).all()


@pytest.mark.usefixtures("llamadas")
def test_a_recorded_call_of_the_customer_is_streamed_and_audited(
    client, admin_auth_headers, admin_user, db, rol_admin, anura, caplog
):
    caplog.set_level(logging.DEBUG)
    usuario_id = admin_user.id  # the endpoint closes the (shared test) session before streaming
    _grant(db, rol_admin, FUERA, TODOS, ESCUCHAR)

    resp = client.get(URL.format(1), params=PARAMS, headers=admin_auth_headers)

    assert resp.status_code == 200, resp.text
    assert resp.content == b"ID3-audio"
    assert resp.headers["content-type"] == "audio/mpeg"
    assert resp.headers["cache-control"] == "no-store"
    assert anura.pedidas == [1] and anura.cerrado
    assert anura.abiertas == [AUDIO_URL]
    [fila] = _escuchas(db)
    assert (fila.usuario_id, fila.item_id, fila.entidad_tipo, fila.entidad_id) == (usuario_id, None, "cliente", 100)
    assert fila.valores_nuevos == {"anura_id": 1, "cliente": "c:100"}
    assert fila.fecha is not None
    for texto in (resp.text, str(dict(resp.headers)), caplog.text):
        assert "sig-secret-123" not in texto and "rec.anura.test" not in texto


@pytest.mark.usefixtures("llamadas")
def test_without_the_new_permission_is_403_and_anura_is_never_asked(client, admin_auth_headers, db, rol_admin, anura):
    _grant(db, rol_admin, FUERA, TODOS)
    resp = client.get(URL.format(1), params=PARAMS, headers=admin_auth_headers)
    assert resp.status_code == 403
    assert ESCUCHAR in resp.text
    assert anura.pedidas == [] and _escuchas(db) == []


@pytest.mark.usefixtures("llamadas")
def test_the_new_permission_alone_does_not_open_the_clientes_view(client, admin_auth_headers, db, rol_admin, anura):
    _grant(db, rol_admin, ESCUCHAR)
    resp = client.get(URL.format(1), params=PARAMS, headers=admin_auth_headers)
    assert resp.status_code == 403
    assert anura.pedidas == []


@pytest.mark.usefixtures("llamadas")
@pytest.mark.parametrize("params", [{"cliente": "c:100"}, {"canal": "ml", "cliente": "c:100"}])
def test_the_ml_channel_never_plays(client, admin_auth_headers, db, rol_admin, anura, params):
    _grant(db, rol_admin, "ml_metricas.ver", ESCUCHAR)
    resp = client.get(URL.format(1), params=params, headers=admin_auth_headers)
    assert resp.status_code == 422
    assert anura.pedidas == []


@pytest.mark.usefixtures("llamadas")
def test_tplink_solo_never_plays(client, admin_auth_headers, db, rol_admin, anura):
    _grant(db, rol_admin, FUERA, TODOS, "ml_metricas.ver", "tplink.solo", ESCUCHAR)
    db.commit()
    resp = client.get(URL.format(1), params=PARAMS, headers=admin_auth_headers)
    assert resp.status_code == 403
    assert anura.pedidas == []


@pytest.mark.usefixtures("llamadas")
@pytest.mark.parametrize(
    ("anura_id", "cliente"),
    [
        (3, "c:100"),  # another customer's call
        (2, "c:100"),  # the customer's, but not recorded
        (99, "c:100"),  # no such call
        (1, "n:CONSUMIDOR"),  # a customer without a GBP code
    ],
)
def test_only_a_recorded_call_of_that_customer_plays(
    client, admin_auth_headers, db, rol_admin, anura, anura_id, cliente
):
    _grant(db, rol_admin, FUERA, TODOS, ESCUCHAR)
    resp = client.get(URL.format(anura_id), params={"canal": "fuera", "cliente": cliente}, headers=admin_auth_headers)
    assert resp.status_code == 404
    assert anura.pedidas == [] and _escuchas(db) == []


@pytest.mark.usefixtures("llamadas")
def test_a_pm_without_the_customer_in_scope_cannot_play(client, admin_auth_headers, db, rol_admin, anura, monkeypatch):
    _grant(db, rol_admin, FUERA, TODOS, ESCUCHAR)
    monkeypatch.setattr(ml_metricas, "_scope_pairs", lambda db, user: [("MARCAX", "CATX")])
    monkeypatch.setattr(ml_metricas.board.Board, "fuera_compras_cliente", lambda self, cliente: [])
    resp = client.get(URL.format(1), params=PARAMS, headers=admin_auth_headers)
    assert resp.status_code == 404
    assert anura.pedidas == []


@pytest.mark.usefixtures("llamadas")
def test_a_pm_with_the_customer_in_scope_plays(client, admin_auth_headers, db, rol_admin, anura, monkeypatch):
    _grant(db, rol_admin, FUERA, TODOS, ESCUCHAR)
    monkeypatch.setattr(ml_metricas, "_scope_pairs", lambda db, user: [("MARCAX", "CATX")])
    monkeypatch.setattr(ml_metricas.board.Board, "fuera_compras_cliente", lambda self, cliente: [object()])
    resp = client.get(URL.format(1), params=PARAMS, headers=admin_auth_headers)
    assert resp.status_code == 200
    assert len(_escuchas(db)) == 1


@pytest.mark.usefixtures("llamadas")
def test_anura_without_the_recording_is_404_and_not_audited(client, admin_auth_headers, db, rol_admin, anura):
    _grant(db, rol_admin, FUERA, TODOS, ESCUCHAR)
    anura._grabacion = None
    resp = client.get(URL.format(1), params=PARAMS, headers=admin_auth_headers)
    assert resp.status_code == 404
    assert anura.cerrado and _escuchas(db) == []


@pytest.mark.usefixtures("llamadas")
@pytest.mark.parametrize("donde", ["url", "audio"])
def test_an_anura_failure_is_502_without_the_url_and_not_audited(
    client, admin_auth_headers, db, rol_admin, anura, monkeypatch, donde
):
    _grant(db, rol_admin, FUERA, TODOS, ESCUCHAR)
    if donde == "url":
        anura._error = AnuraError("recording", status=500)
    else:

        def falla(grabacion):
            raise AnuraError("audio", status=403)

        monkeypatch.setattr(ml_metricas, "abrir_audio", falla)

    resp = client.get(URL.format(1), params=PARAMS, headers=admin_auth_headers)

    assert resp.status_code == 502
    assert "sig-secret-123" not in resp.text
    assert anura.cerrado and _escuchas(db) == []


@pytest.mark.usefixtures("llamadas")
def test_failing_to_build_the_anura_client_is_502_and_not_audited(
    client, admin_auth_headers, db, rol_admin, anura, monkeypatch
):
    _grant(db, rol_admin, FUERA, TODOS, ESCUCHAR)

    def sin_token():
        raise AnuraError("token", kind="OperationalError")

    monkeypatch.setattr(ml_metricas.anura_acceso, "cliente_web", sin_token)

    resp = client.get(URL.format(1), params=PARAMS, headers=admin_auth_headers)

    assert resp.status_code == 502
    assert _escuchas(db) == []


@pytest.mark.usefixtures("llamadas")
def test_without_anura_configured_is_503(client, admin_auth_headers, db, rol_admin, anura, monkeypatch):
    _grant(db, rol_admin, FUERA, TODOS, ESCUCHAR)
    monkeypatch.setattr(ml_metricas.anura_acceso, "configurado", lambda: False)
    resp = client.get(URL.format(1), params=PARAMS, headers=admin_auth_headers)
    assert resp.status_code == 503
    assert anura.pedidas == []


@pytest.mark.usefixtures("llamadas")
def test_the_calls_list_carries_each_call_id_for_the_play_button(client, admin_auth_headers, db, rol_admin):
    _grant(db, rol_admin, FUERA, TODOS)
    resp = client.get("/api/ml-metricas/board/clientes/llamadas", params=PARAMS, headers=admin_auth_headers)
    assert resp.status_code == 200
    assert [(c["anura_id"], c["grabada"]) for c in resp.json()["llamadas"]] == [(2, False), (1, True)]
