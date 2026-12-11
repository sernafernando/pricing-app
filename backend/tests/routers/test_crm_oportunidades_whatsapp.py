"""CRM D4b from a WhatsApp chat (handoffs/crm-d4-plan.md §8, "Crear oportunidad" from the chat): the opportunity keeps
the chat it came from (`whatsapp_chat_id`), and only a chat the seller may read in the inbox (`visible()`: line
access, familiar chats hidden) can be that origin. Invented data; inbox fixtures from the B1 tests."""

# ruff: noqa: F811 -- the shared fixtures are imported and re-named by the tests that use them
from __future__ import annotations

from tests.routers.test_crm_oportunidades import LISTA, UNA, etapas, vendedor  # noqa: F401 -- shared fixtures
from tests.routers.test_whatsapp_bandeja import bandeja, solo_ver  # noqa: F401 -- shared fixtures


def _cuerpo(etapas: dict, **campos) -> dict:
    return {"empresa": "Carla Obras", "segmento": "CF", "monto_estimado": 1, "etapa_id": etapas["cotizado"], **campos}


def test_an_opportunity_keeps_the_chat_it_came_from(client, auth_headers, vendedor, etapas, bandeja, solo_ver):
    chat = bandeja["gbp"]
    r = client.post(LISTA, json=_cuerpo(etapas, whatsapp_chat_id=chat.id, cust_id=100), headers=auth_headers)
    assert r.status_code == 201, r.text
    assert r.json()["whatsapp_chat_id"] == chat.id
    detalle = client.get(UNA.format(r.json()["id"]), headers=auth_headers).json()
    assert (detalle["whatsapp_chat_id"], detalle["cust_id"]) == (chat.id, 100)
    # The origin is set once: an edit does not move it.
    client.put(UNA.format(r.json()["id"]), json={"whatsapp_chat_id": bandeja["suelto"].id}, headers=auth_headers)
    assert client.get(UNA.format(r.json()["id"]), headers=auth_headers).json()["whatsapp_chat_id"] == chat.id


def test_the_origin_chat_shows_only_to_who_may_read_it(
    client, db, auth_headers, admin_auth_headers, vendedor, etapas, bandeja, solo_ver, rol_admin, grant_permiso
):
    """ecc2 pre-review: the chat id is the inbox's, so it follows the inbox's read rule (`visible()`, which also hides
    familiar chats from anyone but the line owner): a manager seeing every opportunity without reading that chat
    gets no link."""
    for codigo in ("crm.oportunidades", "crm.ver_equipo"):
        grant_permiso(rol_admin, codigo)
    creada = client.post(LISTA, json=_cuerpo(etapas, whatsapp_chat_id=bandeja["gbp"].id), headers=auth_headers).json()
    jefe_lista = client.get(LISTA, headers=admin_auth_headers).json()["items"]
    assert [(o["id"], o["whatsapp_chat_id"]) for o in jefe_lista] == [(creada["id"], None)]
    assert client.get(UNA.format(creada["id"]), headers=admin_auth_headers).json()["whatsapp_chat_id"] is None
    # Once the manager reads the inbox, the link is there.
    grant_permiso(rol_admin, "whatsapp.ver")
    assert client.get(LISTA, headers=admin_auth_headers).json()["items"][0]["whatsapp_chat_id"] == bandeja["gbp"].id
    assert client.get(LISTA, headers=auth_headers).json()["items"][0]["whatsapp_chat_id"] == bandeja["gbp"].id


def test_a_chat_the_seller_cannot_read_is_422(client, auth_headers, vendedor, etapas, bandeja, solo_ver):
    # `de_beto` is on Beto's own line: plain whatsapp.ver does not read it.
    for chat_id in (bandeja["de_beto"].id, 999999):
        r = client.post(LISTA, json=_cuerpo(etapas, whatsapp_chat_id=chat_id), headers=auth_headers)
        assert r.status_code == 422, chat_id


def test_the_chat_is_checked_against_the_opportunitys_seller(
    client, admin_auth_headers, auth_headers, active_user, vendedor, etapas, bandeja, solo_ver, rol_admin, grant_permiso
):
    """piconf pre-review N1: a manager reading every line cannot hand a seller a chat that seller cannot open."""
    for codigo in ("crm.oportunidades", "crm.ver_equipo", "whatsapp.ver", "whatsapp.ver_todas_lineas"):
        grant_permiso(rol_admin, codigo)
    de_beto = bandeja["de_beto"].id
    para_otro = _cuerpo(etapas, whatsapp_chat_id=de_beto, usuario_id=active_user.id)
    assert client.post(LISTA, json=para_otro, headers=admin_auth_headers).status_code == 422
    propia = client.post(LISTA, json=_cuerpo(etapas, whatsapp_chat_id=de_beto), headers=admin_auth_headers)
    assert propia.status_code == 201, propia.text
    assert propia.json()["whatsapp_chat_id"] == de_beto


def test_without_whatsapp_access_no_chat_can_be_the_origin(client, auth_headers, vendedor, etapas, bandeja):
    r = client.post(LISTA, json=_cuerpo(etapas, whatsapp_chat_id=bandeja["gbp"].id), headers=auth_headers)
    assert r.status_code == 422
    # Without a chat, nothing changes.
    assert client.post(LISTA, json=_cuerpo(etapas), headers=auth_headers).json()["whatsapp_chat_id"] is None


def test_another_seller_without_ver_equipo_is_403_before_any_chat_check(
    client, auth_headers, admin_user, vendedor, etapas, bandeja, solo_ver, rol_admin, grant_permiso
):
    """GGA: answering 422 or 403 by whether the other seller reads the chat told a seller who reads which chats."""
    grant_permiso(rol_admin, "whatsapp.ver")
    for chat_id in (bandeja["gbp"].id, bandeja["de_beto"].id, None):
        cuerpo = _cuerpo(etapas, usuario_id=admin_user.id, **({"whatsapp_chat_id": chat_id} if chat_id else {}))
        r = client.post(LISTA, json=cuerpo, headers=auth_headers)
        assert r.status_code == 403, (chat_id, r.text)
