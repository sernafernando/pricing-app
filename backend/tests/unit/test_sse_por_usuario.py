"""Per-user SSE channels (verify #2718, check 5): `mail:nuevo` reaches only the users who see the mailbox. A client
asking for it is registered on its own `mail:nuevo#u<id>`; a publish names the user; the fan-out matches exactly, so
a user the event was not published for gets nothing. Other channels stay broadcast. Invented data."""

from __future__ import annotations

import json

from app.core import sse
from app.core.sse import SSEConnectionManager, canal_de_usuario, sse_publish_any_process
from app.routers.sse import CANALES_POR_USUARIO, canales_del_cliente


def test_a_client_asking_for_mail_gets_only_its_own_channel():
    assert "mail:nuevo" in CANALES_POR_USUARIO
    assert canales_del_cliente(["mail:nuevo", "etiquetas:changed"], usuario_id=5) == [
        "mail:nuevo#u5",
        "etiquetas:changed",
    ]


def test_an_event_for_one_user_never_reaches_another():
    manager = SSEConnectionManager(redis=None)
    _, asignado = manager.register(canales_del_cliente(["mail:nuevo"], usuario_id=5))
    _, ajeno = manager.register(canales_del_cliente(["mail:nuevo"], usuario_id=6))
    manager._repartir(canal_de_usuario("mail:nuevo", 5), json.dumps({"channel": "mail:nuevo", "data": {}}))
    evento = asignado.get_nowait()
    assert "event: mail:nuevo\n" in evento and '"channel": "mail:nuevo"' in evento
    assert ajeno.empty()


def test_a_publish_for_a_user_goes_to_that_users_channel(monkeypatch):
    publicados = []

    class Redis:
        def publish(self, canal, payload):
            publicados.append((canal, json.loads(payload)))

    monkeypatch.setattr(sse, "_event_loop", None)
    sse._set_sync_client_for_tests(Redis())
    try:
        sse_publish_any_process("mail:nuevo", {"hint": "reload"}, usuario_id=5)
    finally:
        sse._set_sync_client_for_tests(None)
    ((canal, evento),) = publicados
    assert canal == "sse:mail:nuevo#u5"
    assert (evento["channel"], evento["data"]) == ("mail:nuevo", {"hint": "reload"})  # what the browser listens to
