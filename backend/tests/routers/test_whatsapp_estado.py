"""`GET /api/whatsapp/estado` (`whatsapp.config`): each line's health for the "Estado de WhatsApp" panel, so the owner
can confirm the WAHA webhook (#2563) after deploying it. Per line: active, its vendedor, WAHA's session status, the
last webhook event, how it is polled now (every 30 minutes while the webhook is alive, every 5 minutes otherwise, not
at all when off), the last poll and the last message stored. Read-only: the only WAHA call is the session status GET,
through the read-only client. Invented sessions and numbers."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import update

from app.core.config import settings
from app.models.tb_salesman import TBSalesman
from app.models.whatsapp import WhatsappChat, WhatsappFamiliar, WhatsappMessage, WhatsappPhone
from app.services.whatsapp import estado, webhook
from app.services.whatsapp.waha_client import WahaClient, WahaError

URL = "/api/whatsapp/estado"
NUMERO = "5491100000860"
ME = {"id": f"{NUMERO}@c.us"}  # the phone WAHA says is connected
AHORA = datetime(2026, 12, 9, 18, 0, tzinfo=UTC)
MIN = timedelta(minutes=1)


class _Waha:
    """WAHA's read-only client: the session status of each line. `falla`: a session WAHA answers with an error for
    (`red=False`, e.g. a 500) or that never answers at all (`red=True`: a network error, as when WAHA hangs)."""

    def __init__(self, estados: dict[str, str | None], falla: str | None = None, red: bool = False) -> None:
        self.estados, self.falla, self.red, self.pedidos, self.cerrado = estados, falla, red, [], False

    def session_status(self, session: str):
        self.pedidos.append(session)
        if session == self.falla:
            raise WahaError("session", kind="ConnectTimeout") if self.red else WahaError("session", status=500)
        return self.estados.get(session)

    def close(self) -> None:
        self.cerrado = True


@pytest.fixture()
def config(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "whatsapp.ver")
    grant_permiso(rol_ventas, "whatsapp.config")


@pytest.fixture()
def lineas(db, monkeypatch):
    monkeypatch.setattr(settings, "WAHA_URL", "http://waha.test")
    monkeypatch.setattr(settings, "WAHA_API_KEY", "clave-de-prueba")
    monkeypatch.setattr(estado, "_ahora", lambda: AHORA)
    db.add(TBSalesman(comp_id=1, sm_id=31, sm_name="VENDEDOR PRUEBA"))
    general = WhatsappPhone(
        session="Ventas_Prueba",
        label="General",
        webhook_last_at=AHORA - 10 * MIN,
        last_reconciled_at=AHORA - 20 * MIN,
    )
    vendedor = WhatsappPhone(
        session="Vendedor_Prueba",
        label="Vendedor",
        sm_id=31,
        webhook_last_at=AHORA - 120 * MIN,  # the webhook went quiet: back to the 5-minute poll
        last_reconciled_at=AHORA - 3 * MIN,
    )
    apagada = WhatsappPhone(session="Vieja_Prueba", label="Vieja", active=False)
    prueba = WhatsappPhone(session="test", label="Prueba WAHA")
    db.add_all([general, vendedor, apagada, prueba])
    db.flush()
    chat = WhatsappChat(phone_id=general.id, chat_key="5491100000001", jid="5491100000001@c.us", is_group=False)
    db.add(chat)
    db.flush()
    for i, hace in enumerate((40 * MIN, 7 * MIN)):
        db.add(
            WhatsappMessage(
                waha_id=f"false_5491100000001@c.us_E{i}",
                phone_id=general.id,
                chat_id=chat.id,
                ts=AHORA - hace,
                from_me=False,
            )
        )
    db.commit()
    waha = _Waha({"Ventas_Prueba": "WORKING", "Vieja_Prueba": "STOPPED"}, falla="Vendedor_Prueba")
    monkeypatch.setattr(estado, "_cliente", lambda: waha)
    return waha


def _por_sesion(respuesta) -> dict:
    return {linea["sesion"]: linea for linea in respuesta.json()["lineas"]}


def test_needs_whatsapp_config(client, auth_headers, lineas, rol_ventas, grant_permiso):
    grant_permiso(rol_ventas, "whatsapp.ver")
    assert client.get(URL, headers=auth_headers).status_code == 403
    assert lineas.pedidos == []


def test_each_line_says_whether_it_is_active_its_vendedor_and_how_it_is_polled(client, auth_headers, lineas, config):
    respuesta = client.get(URL, headers=auth_headers)

    assert respuesta.status_code == 200
    lineas_ = _por_sesion(respuesta)
    assert list(lineas_) == ["Ventas_Prueba", "Vendedor_Prueba", "Vieja_Prueba"]  # never the WAHA test session
    general, vendedor, vieja = lineas_.values()
    assert (general["linea"], general["activa"], general["vendedor"]) == ("General", True, None)
    assert (vendedor["activa"], vendedor["vendedor"]) == (True, "VENDEDOR PRUEBA")
    assert vieja["activa"] is False
    # Webhook alive in the last 30 min and polled within them: every 30 min. Webhook quiet: every 5. Off: never.
    assert [x["sondeo"] for x in (general, vendedor, vieja)] == ["webhook", "cada_5_min", "apagada"]


def test_a_familiar_chats_message_never_becomes_the_lines_last_message(client, auth_headers, db, lineas, config):
    """Familiar chats (whatsapp-familiar-plan) are seen only by the line's owner: the panel must not even reveal when
    one of them wrote. The line's newest message here is a familiar's (1 min ago); the panel keeps the other one's."""
    general = db.query(WhatsappPhone).filter_by(session="Ventas_Prueba").one()
    familiar = WhatsappChat(phone_id=general.id, chat_key="5491100000009", jid="5491100000009@c.us", is_group=False)
    familiar.peer_phone = "5491100000009"
    db.add(familiar)
    db.flush()
    db.add(
        WhatsappMessage(
            waha_id="false_5491100000009@c.us_F1",
            phone_id=general.id,
            chat_id=familiar.id,
            ts=AHORA - MIN,
            from_me=False,
        )
    )
    db.add(WhatsappFamiliar(phone_id=general.id, numero="5491100000009"))
    db.commit()

    lineas_ = _por_sesion(client.get(URL, headers=auth_headers))

    assert lineas_["Ventas_Prueba"]["ultimo_mensaje"] == "2026-12-09T17:53:00Z"  # not 17:59, the familiar's


@pytest.mark.parametrize("sesion_linea", ["Ventas_Prueba", "Vendedor_Prueba"], ids=["webhook_alive", "quiet_line"])
def test_a_webhook_event_of_a_familiar_chat_changes_nothing_the_panel_shows(
    client, auth_headers, db, lineas, config, sesion_linea
):
    """Familiar activity must never be inferable by anyone but the line's owner: a familiar-only webhook event (here the
    ack of a message to a familiar) does not stamp its line, so the panel answers exactly as before, on a line whose
    webhook is alive and on a quiet one (where a stamp would flip `webhook_reciente` and `sondeo`)."""
    general = db.query(WhatsappPhone).filter_by(session=sesion_linea).one()
    # stored as 1: SQLite keeps the server default as the text 'true', which the webhook's `IS 1` misses
    db.execute(update(WhatsappPhone).where(WhatsappPhone.id == general.id).values(active=True, numero=NUMERO))
    familiar = WhatsappChat(phone_id=general.id, chat_key="5491100000009", jid="5491100000009@c.us", is_group=False)
    familiar.peer_phone = "5491100000009"
    db.add(familiar)
    db.flush()
    waha_id = "true_5491100000009@c.us_F2"
    db.add(
        WhatsappMessage(waha_id=waha_id, phone_id=general.id, chat_id=familiar.id, ts=AHORA - 50 * MIN, from_me=True)
    )
    db.add(WhatsappFamiliar(phone_id=general.id, numero="5491100000009"))
    db.commit()
    antes = client.get(URL, headers=auth_headers).json()

    @contextmanager
    def sesion():
        yield db

    evento = {"event": "message.ack", "session": sesion_linea, "me": ME, "payload": {"id": waha_id, "ack": 3}}
    assert webhook.procesar_evento(sesion, lambda: None, evento, AHORA - MIN) == "ack"
    db.expire_all()

    assert client.get(URL, headers=auth_headers).json() == antes
    assert db.query(WhatsappMessage.ack).filter_by(waha_id=waha_id).scalar() == 3  # the ack itself is stored


def test_any_other_chats_webhook_event_still_marks_the_webhook_alive(client, auth_headers, db, lineas, config):
    """#2563 unchanged for every other chat: an ack of a customer's message on the quiet line stamps it."""
    linea = db.query(WhatsappPhone).filter_by(session="Vendedor_Prueba").one()
    db.execute(update(WhatsappPhone).where(WhatsappPhone.id == linea.id).values(active=True, numero=NUMERO))
    chat = WhatsappChat(phone_id=linea.id, chat_key="5491100000002", jid="5491100000002@c.us", is_group=False)
    chat.peer_phone = "5491100000002"
    db.add(chat)
    db.flush()
    waha_id = "true_5491100000002@c.us_C1"
    db.add(WhatsappMessage(waha_id=waha_id, phone_id=linea.id, chat_id=chat.id, ts=AHORA - 50 * MIN, from_me=True))
    db.commit()

    @contextmanager
    def sesion():
        yield db

    evento = {"event": "message.ack", "session": "Vendedor_Prueba", "me": ME, "payload": {"id": waha_id, "ack": 3}}
    assert webhook.procesar_evento(sesion, lambda: None, evento, AHORA - MIN) == "ack"
    db.expire_all()

    assert _por_sesion(client.get(URL, headers=auth_headers))["Vendedor_Prueba"]["webhook_reciente"] is True


def test_it_shows_whether_the_webhook_is_alive_and_the_last_poll_and_message_of_each_line(
    client, auth_headers, lineas, config
):
    respuesta = client.get(URL, headers=auth_headers)
    general, vendedor, vieja = _por_sesion(respuesta).values()

    # the webhook: only whether an event came in the last 30 minutes, never its time
    assert [x["webhook_reciente"] for x in (general, vendedor, vieja)] == [True, False, False]
    assert all("webhook_ultimo" not in x for x in (general, vendedor, vieja))
    assert "17:50" not in respuesta.text  # General's last webhook event
    assert general["ultimo_sondeo"] == "2026-12-09T17:40:00Z"
    assert general["ultimo_mensaje"] == "2026-12-09T17:53:00Z"  # the newest of its two messages
    assert vendedor["ultimo_mensaje"] is None
    assert (vieja["ultimo_sondeo"], vieja["ultimo_mensaje"]) == (None, None)


def test_it_asks_waha_only_each_sessions_status_and_says_when_waha_does_not_answer(
    client, auth_headers, lineas, config
):
    general, vendedor, vieja = _por_sesion(client.get(URL, headers=auth_headers)).values()

    assert general["waha"] == {"estado": "WORKING", "error": None}
    assert vendedor["waha"] == {"estado": None, "error": "WAHA no respondió"}
    assert vieja["waha"] == {"estado": "STOPPED", "error": None}
    assert lineas.pedidos == ["Ventas_Prueba", "Vendedor_Prueba", "Vieja_Prueba"] and lineas.cerrado


def test_without_waha_configured_it_still_answers_and_asks_nothing(client, auth_headers, lineas, config, monkeypatch):
    monkeypatch.setattr(settings, "WAHA_URL", None)

    lineas_ = _por_sesion(client.get(URL, headers=auth_headers))

    assert {x["waha"]["error"] for x in lineas_.values()} == {"WAHA no está configurado en este servidor"}
    assert lineas.pedidos == []


def test_the_panel_uses_the_read_only_client_which_only_gets_the_session():
    pedidos = []

    def responder(request: httpx.Request) -> httpx.Response:
        pedidos.append((request.method, request.url.path))
        return httpx.Response(200, json={"name": "Ventas_Prueba", "status": "WORKING"})

    cliente = WahaClient("http://waha.test", "clave-de-prueba", transport=httpx.MockTransport(responder))

    assert cliente.session_status("Ventas_Prueba") == "WORKING"
    assert pedidos == [("GET", "/api/sessions/Ventas_Prueba")]
    assert not hasattr(cliente, "send_text")


def test_a_waha_that_does_not_answer_is_asked_once_not_once_per_line(client, auth_headers, lineas, config):
    """A hung WAHA (a network error, each one after its timeout) must not hold the panel for N x the timeout: after
    the first one the other lines are not asked."""
    lineas.falla, lineas.red = "Ventas_Prueba", True

    lineas_ = _por_sesion(client.get(URL, headers=auth_headers))

    assert lineas.pedidos == ["Ventas_Prueba"] and lineas.cerrado
    assert {x["waha"]["error"] for x in lineas_.values()} == {"WAHA no respondió"}
    assert [x["sondeo"] for x in lineas_.values()] == ["webhook", "cada_5_min", "apagada"]  # the rest still shows


def test_reading_the_panel_changes_nothing_in_the_lines(client, auth_headers, db, lineas, config):
    columnas = ("active", "webhook_last_at", "last_reconciled_at", "reconciled_until", "status")
    antes = [tuple(getattr(p, c) for c in columnas) for p in db.query(WhatsappPhone).order_by(WhatsappPhone.id)]

    assert client.get(URL, headers=auth_headers).status_code == 200

    db.expire_all()
    assert [tuple(getattr(p, c) for c in columnas) for p in db.query(WhatsappPhone).order_by(WhatsappPhone.id)] == antes


@pytest.mark.parametrize("raro", [{"nombre": "WORKING"}, 1, ["WORKING"]])
def test_a_status_that_is_not_text_is_read_as_unknown(raro):
    def responder(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"name": "Ventas_Prueba", "status": raro})

    cliente = WahaClient("http://waha.test", "clave-de-prueba", transport=httpx.MockTransport(responder))

    assert cliente.session_status("Ventas_Prueba") is None
