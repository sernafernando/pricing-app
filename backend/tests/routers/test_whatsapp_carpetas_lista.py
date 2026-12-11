"""WhatsApp folders and flags, PR 2 (handoffs/whatsapp-carpetas-plan.md C2-C5): the inbox list filtered by one of my
folders (or the inbox: chats in none of them) and by a flag, each chat with my folder and the flags I see, and the
chats per folder for the rail. Everything stays within `visible()`, so familiar chats (#2568) never count. Invented
data; the shared inbox fixtures come from the B1 tests."""

# ruff: noqa: F811 -- the inbox fixtures are imported and re-named by the tests that use them
from __future__ import annotations

import pytest

from app.models.whatsapp import WhatsappFamiliar
from tests.routers.test_whatsapp_bandeja import bandeja, solo_ver, ver  # noqa: F401 -- shared fixtures

CHATS = "/api/whatsapp/chats"
CARPETAS = "/api/whatsapp/carpetas"
ETIQUETAS = "/api/whatsapp/etiquetas"
MOVER = "/api/whatsapp/chats/{}/carpeta"
MARCA = "/api/whatsapp/chats/{}/etiquetas/{}"


@pytest.fixture()
def admin_ver(rol_admin, grant_permiso) -> None:
    grant_permiso(rol_admin, "whatsapp.ver")
    grant_permiso(rol_admin, "whatsapp.ver_todas_lineas")


@pytest.fixture()
def globales(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "whatsapp.etiquetas_globales")


@pytest.fixture()
def ordenado(client, auth_headers, bandeja, ver, globales) -> dict:
    """My folders "Obras" (gbp and suelto, both waiting an answer) and "Vacía"; a global flag "Urgente" on gbp and
    pricing, and my personal "Llamar" on pricing."""

    def crear(url, **cuerpo):
        r = client.post(url, json=cuerpo, headers=auth_headers)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    obras, vacia = crear(CARPETAS, nombre="Obras"), crear(CARPETAS, nombre="Vacía")
    urgente = crear(ETIQUETAS, nombre="Urgente", color="rojo", **{"global": True})
    llamar = crear(ETIQUETAS, nombre="Llamar", color="verde")
    for chat in ("gbp", "suelto"):
        r = client.put(MOVER.format(bandeja[chat].id), json={"carpeta_id": obras}, headers=auth_headers)
        assert r.status_code == 200, r.text
    for chat, etiqueta in (("gbp", urgente), ("pricing", urgente), ("pricing", llamar)):
        assert client.put(MARCA.format(bandeja[chat].id, etiqueta), headers=auth_headers).status_code == 200
    return {"obras": obras, "vacia": vacia, "urgente": urgente, "llamar": llamar}


def _lista(client, headers, **params) -> dict:
    r = client.get(CHATS, params=params, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _ids(cuerpo: dict, bandeja: dict) -> set[str]:
    nombre = {c.id: k for k, c in bandeja.items()}
    return {nombre[c["chat_id"]] for c in cuerpo["items"]}


def test_without_folder_or_flag_the_list_is_unchanged(client, auth_headers, bandeja, ordenado):
    assert _ids(_lista(client, auth_headers), bandeja) == {
        "gbp",
        "pricing",
        "de_beto",
        "suelto",
        "interno",
        "descartado",
    }


def test_a_folder_or_the_inbox_narrows_the_list_and_its_counts(client, auth_headers, bandeja, ordenado):
    obras = _lista(client, auth_headers, carpeta=ordenado["obras"])
    assert _ids(obras, bandeja) == {"gbp", "suelto"}
    assert (obras["total"], obras["conteos"]["todos"], obras["conteos"]["sin_responder"]) == (2, 2, 2)
    entrada = _lista(client, auth_headers, carpeta="bandeja")
    assert _ids(entrada, bandeja) == {"pricing", "de_beto", "interno", "descartado"}
    assert entrada["conteos"]["todos"] == 4
    # Combined with the existing filters.
    assert _ids(_lista(client, auth_headers, carpeta="bandeja", filtro="internos"), bandeja) == {"interno"}


def test_a_flag_filters_across_folders_and_combines_with_one(client, auth_headers, bandeja, ordenado):
    assert _ids(_lista(client, auth_headers, etiqueta=ordenado["urgente"]), bandeja) == {"gbp", "pricing"}
    assert _ids(_lista(client, auth_headers, etiqueta=ordenado["llamar"]), bandeja) == {"pricing"}
    combinado = _lista(client, auth_headers, etiqueta=ordenado["urgente"], carpeta=ordenado["obras"])
    assert _ids(combinado, bandeja) == {"gbp"}
    assert combinado["conteos"]["todos"] == 1


def test_someone_elses_folder_or_personal_flag_is_404_and_a_bad_folder_is_422(
    client, auth_headers, admin_auth_headers, bandeja, ordenado, admin_ver
):
    assert client.get(CHATS, params={"carpeta": ordenado["obras"]}, headers=admin_auth_headers).status_code == 404
    assert client.get(CHATS, params={"etiqueta": ordenado["llamar"]}, headers=admin_auth_headers).status_code == 404
    assert client.get(CHATS, params={"carpeta": "otra"}, headers=auth_headers).status_code == 422
    # A global flag filters for everyone.
    assert client.get(CHATS, params={"etiqueta": ordenado["urgente"]}, headers=admin_auth_headers).status_code == 200


def test_each_chat_carries_my_folder_and_the_flags_i_see(
    client, auth_headers, admin_auth_headers, bandeja, ordenado, admin_ver
):
    mia = {c["chat_id"]: c for c in _lista(client, auth_headers)["items"]}
    assert mia[bandeja["gbp"].id]["carpeta_id"] == ordenado["obras"]
    assert mia[bandeja["de_beto"].id]["carpeta_id"] is None
    assert mia[bandeja["de_beto"].id]["etiquetas"] == []
    # Globals first, then by name.
    assert mia[bandeja["pricing"].id]["etiquetas"] == [
        {"id": ordenado["urgente"], "nombre": "Urgente", "color": "rojo", "global": True},
        {"id": ordenado["llamar"], "nombre": "Llamar", "color": "verde", "global": False},
    ]
    # Another user: no folder of mine, no personal flag of mine, the global one.
    suya = {c["chat_id"]: c for c in _lista(client, admin_auth_headers)["items"]}
    assert suya[bandeja["gbp"].id]["carpeta_id"] is None
    assert [e["nombre"] for e in suya[bandeja["pricing"].id]["etiquetas"]] == ["Urgente"]


def test_the_rail_counts_every_folder_with_the_other_filters_but_not_the_folder(
    client, auth_headers, bandeja, ordenado
):
    def rail(cuerpo):
        return [(c["carpeta_id"], c["total"], c["sin_responder"]) for c in cuerpo["carpetas"]]

    # The inbox first (null), then my folders in my order, empty ones included.
    assert rail(_lista(client, auth_headers)) == [(None, 4, 0), (ordenado["obras"], 2, 2), (ordenado["vacia"], 0, 0)]
    # The selected folder does not change the rail; a flag does.
    assert rail(_lista(client, auth_headers, carpeta=ordenado["obras"])) == rail(_lista(client, auth_headers))
    assert rail(_lista(client, auth_headers, etiqueta=ordenado["urgente"])) == [
        (None, 1, 0),
        (ordenado["obras"], 1, 1),
        (ordenado["vacia"], 0, 0),
    ]


def test_a_familiar_chat_never_shows_nor_counts_in_any_folder(client, db, auth_headers, bandeja, ordenado):
    # `suelto` (in "Obras") becomes a familiar of the shared line, which has no owner: hidden from everyone (#2568).
    db.add(WhatsappFamiliar(phone_id=bandeja["suelto"].phone_id, numero=bandeja["suelto"].peer_phone))
    db.flush()
    obras = _lista(client, auth_headers, carpeta=ordenado["obras"])
    assert _ids(obras, bandeja) == {"gbp"}
    assert obras["conteos"]["todos"] == 1
    rail = {c["carpeta_id"]: (c["total"], c["sin_responder"]) for c in _lista(client, auth_headers)["carpetas"]}
    assert rail[ordenado["obras"]] == (1, 1)


def test_folder_and_flag_lookups_do_not_grow_with_the_page(client, db, auth_headers, bandeja, ordenado, query_counter):
    def leer(limit: int) -> int:
        with query_counter() as counter:
            client.get(CHATS, params={"limit": limit}, headers=auth_headers)
        return counter.matching("whatsapp_chat_etiquetas") + counter.matching("whatsapp_chat_carpeta")

    assert leer(1) == leer(6)
