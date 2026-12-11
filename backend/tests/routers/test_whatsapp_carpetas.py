"""WhatsApp folders and flags, PR 1 (handoffs/whatsapp-carpetas-plan.md S1-S7): personal folders with one folder per
chat per user, personal and global flags (the global ones are created, edited and deleted only with
`whatsapp.etiquetas_globales`), always within the chats the user may read. Invented data."""

# ruff: noqa: F811 -- the inbox fixtures are imported and re-named by the tests that use them
from __future__ import annotations

import pytest

from app.models.whatsapp_carpetas import WhatsappCarpeta, WhatsappChatCarpeta, WhatsappChatEtiqueta, WhatsappEtiqueta
from app.services import whatsapp_carpetas as servicio
from tests.routers.test_whatsapp_bandeja import bandeja, solo_ver, ver  # noqa: F401 -- shared fixtures

CARPETAS = "/api/whatsapp/carpetas"
CARPETA = "/api/whatsapp/carpetas/{}"
ETIQUETAS = "/api/whatsapp/etiquetas"
ETIQUETA = "/api/whatsapp/etiquetas/{}"
MOVER = "/api/whatsapp/chats/{}/carpeta"
MARCA = "/api/whatsapp/chats/{}/etiquetas/{}"
ORGANIZACION = "/api/whatsapp/chats/{}/organizacion"
GLOBALES = "whatsapp.etiquetas_globales"


@pytest.fixture()
def admin_ver(rol_admin, grant_permiso) -> None:
    """The admin reads every line too: the other user of these tests."""
    grant_permiso(rol_admin, "whatsapp.ver")
    grant_permiso(rol_admin, "whatsapp.ver_todas_lineas")


@pytest.fixture()
def globales(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, GLOBALES)


def _crear(client, headers, url, **cuerpo) -> dict:
    r = client.post(url, json=cuerpo, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


class TestPermisos:
    def test_everything_needs_whatsapp_ver(self, client, auth_headers, bandeja):
        chat = bandeja["gbp"].id
        assert client.get(CARPETAS, headers=auth_headers).status_code == 403
        assert client.post(CARPETAS, json={"nombre": "A"}, headers=auth_headers).status_code == 403
        assert client.get(ETIQUETAS, headers=auth_headers).status_code == 403
        assert client.put(MOVER.format(chat), json={"carpeta_id": None}, headers=auth_headers).status_code == 403
        assert client.get(ORGANIZACION.format(chat), headers=auth_headers).status_code == 403


class TestCarpetas:
    def test_folders_are_personal(self, client, db, auth_headers, admin_auth_headers, bandeja, ver, admin_ver):
        mia = _crear(client, auth_headers, CARPETAS, nombre="Obras")
        assert mia["nombre"] == "Obras"
        _crear(client, admin_auth_headers, CARPETAS, nombre="Obras")  # the same name is fine for someone else
        assert [c["nombre"] for c in client.get(CARPETAS, headers=auth_headers).json()] == ["Obras"]
        # Another user's folder does not exist for me.
        assert (
            client.put(CARPETA.format(mia["id"]), json={"nombre": "X"}, headers=admin_auth_headers).status_code == 404
        )
        assert client.delete(CARPETA.format(mia["id"]), headers=admin_auth_headers).status_code == 404

    def test_create_rename_reorder_and_a_duplicate_name_is_409(self, client, auth_headers, bandeja, solo_ver):
        a = _crear(client, auth_headers, CARPETAS, nombre="Obras")
        b = _crear(client, auth_headers, CARPETAS, nombre="Cotizaciones")
        assert client.post(CARPETAS, json={"nombre": " obras "}, headers=auth_headers).status_code == 409
        assert client.put(CARPETA.format(b["id"]), json={"nombre": "OBRAS"}, headers=auth_headers).status_code == 409
        r = client.put(CARPETA.format(b["id"]), json={"nombre": "Presupuestos", "orden": 0}, headers=auth_headers)
        assert r.status_code == 200, r.text
        client.put(CARPETA.format(a["id"]), json={"orden": 1}, headers=auth_headers)
        assert [c["nombre"] for c in client.get(CARPETAS, headers=auth_headers).json()] == ["Presupuestos", "Obras"]

    @pytest.mark.parametrize("nombre", ["", "   ", "x" * 41])
    def test_an_empty_or_long_name_is_422(self, client, auth_headers, bandeja, solo_ver, nombre):
        assert client.post(CARPETAS, json={"nombre": nombre}, headers=auth_headers).status_code == 422

    def test_an_order_beyond_the_cap_is_422_not_an_overflow(self, client, auth_headers, bandeja, solo_ver):
        carpeta = _crear(client, auth_headers, CARPETAS, nombre="Obras")
        for orden in (-1, 2**31):
            r = client.put(CARPETA.format(carpeta["id"]), json={"orden": orden}, headers=auth_headers)
            assert r.status_code == 422, (orden, r.text)

    def test_at_most_the_cap_of_folders_per_user(self, client, db, auth_headers, bandeja, solo_ver, active_user):
        db.add_all(
            WhatsappCarpeta(usuario_id=active_user.id, nombre=f"C{i}", orden=i) for i in range(servicio.MAX_CARPETAS)
        )
        db.flush()
        r = client.post(CARPETAS, json={"nombre": "Una más"}, headers=auth_headers)
        assert r.status_code == 422, r.text
        assert db.query(WhatsappCarpeta).count() == servicio.MAX_CARPETAS

    def test_a_move_racing_the_folders_deletion_is_404_not_a_500(
        self, client, db, auth_headers, bandeja, ver, monkeypatch
    ):
        # The folder passes the check, then another tab deletes it before this move commits (its FK fails).
        chat = bandeja["gbp"].id
        obras = _crear(client, auth_headers, CARPETAS, nombre="Obras")
        verificar = servicio._carpeta
        vistas = []

        def borrada_despues(db_, usuario, carpeta_id):
            vistas.append(carpeta_id)
            if len(vistas) == 1:
                carpeta = verificar(db_, usuario, carpeta_id)
                db_.delete(carpeta)
                db_.commit()  # the other tab's deletion is already committed
                return carpeta
            return verificar(db_, usuario, carpeta_id)

        monkeypatch.setattr(servicio, "_carpeta", borrada_despues)
        r = client.put(MOVER.format(chat), json={"carpeta_id": obras["id"]}, headers=auth_headers)
        assert r.status_code == 404, r.text
        assert db.query(WhatsappChatCarpeta).count() == 0

    def test_a_chat_sits_in_one_folder_per_user_and_back_to_the_inbox(
        self, client, db, auth_headers, admin_auth_headers, bandeja, ver, admin_ver, active_user
    ):
        chat = bandeja["gbp"].id
        obras = _crear(client, auth_headers, CARPETAS, nombre="Obras")
        otra = _crear(client, auth_headers, CARPETAS, nombre="Otra")
        ajena = _crear(client, admin_auth_headers, CARPETAS, nombre="Admin")
        assert client.put(MOVER.format(chat), json={"carpeta_id": obras["id"]}, headers=auth_headers).status_code == 200
        r = client.put(MOVER.format(chat), json={"carpeta_id": otra["id"]}, headers=auth_headers)
        assert r.status_code == 200, r.text
        client.put(MOVER.format(chat), json={"carpeta_id": ajena["id"]}, headers=admin_auth_headers)
        assert client.get(ORGANIZACION.format(chat), headers=auth_headers).json()["carpeta_id"] == otra["id"]
        assert client.get(ORGANIZACION.format(chat), headers=admin_auth_headers).json()["carpeta_id"] == ajena["id"]
        assert db.query(WhatsappChatCarpeta).filter_by(usuario_id=active_user.id).count() == 1
        # Someone else's folder is not mine to use.
        assert client.put(MOVER.format(chat), json={"carpeta_id": ajena["id"]}, headers=auth_headers).status_code == 404
        assert client.put(MOVER.format(chat), json={"carpeta_id": None}, headers=auth_headers).status_code == 200
        assert client.get(ORGANIZACION.format(chat), headers=auth_headers).json()["carpeta_id"] is None

    def test_deleting_a_folder_sends_its_chats_back_to_the_inbox(self, client, db, auth_headers, bandeja, ver):
        chat = bandeja["gbp"].id
        obras = _crear(client, auth_headers, CARPETAS, nombre="Obras")
        client.put(MOVER.format(chat), json={"carpeta_id": obras["id"]}, headers=auth_headers)
        assert client.delete(CARPETA.format(obras["id"]), headers=auth_headers).status_code == 204
        assert client.get(ORGANIZACION.format(chat), headers=auth_headers).json()["carpeta_id"] is None
        assert db.query(WhatsappChatCarpeta).count() == 0


class TestEtiquetas:
    def test_personal_flags_for_anyone_with_whatsapp_access(
        self, client, auth_headers, admin_auth_headers, bandeja, solo_ver, admin_ver
    ):
        mia = _crear(client, auth_headers, ETIQUETAS, nombre="Llamar", color="verde")
        assert (mia["nombre"], mia["color"], mia["global"]) == ("Llamar", "verde", False)
        assert [e["nombre"] for e in client.get(ETIQUETAS, headers=admin_auth_headers).json()] == []
        assert (
            client.put(ETIQUETA.format(mia["id"]), json={"color": "rojo"}, headers=admin_auth_headers).status_code
            == 404
        )
        r = client.put(ETIQUETA.format(mia["id"]), json={"nombre": "Llamar hoy", "color": "rojo"}, headers=auth_headers)
        assert (r.json()["nombre"], r.json()["color"]) == ("Llamar hoy", "rojo")
        assert client.delete(ETIQUETA.format(mia["id"]), headers=auth_headers).status_code == 204

    def test_without_the_permission_creating_editing_or_deleting_a_global_flag_is_403(
        self, client, db, auth_headers, bandeja, solo_ver
    ):
        assert (
            client.post(ETIQUETAS, json={"nombre": "Urgente", "color": "rojo", "global": True}, headers=auth_headers)
        ).status_code == 403
        sembrada = WhatsappEtiqueta(nombre="Seguimiento", color="azul", usuario_id=None)
        db.add(sembrada)
        db.flush()
        assert client.put(ETIQUETA.format(sembrada.id), json={"color": "rojo"}, headers=auth_headers).status_code == 403
        assert client.delete(ETIQUETA.format(sembrada.id), headers=auth_headers).status_code == 403
        assert db.query(WhatsappEtiqueta).filter_by(color="azul").count() == 1

    def test_with_the_permission_a_global_flag_is_seen_by_everyone(
        self, client, auth_headers, admin_auth_headers, bandeja, solo_ver, globales, admin_ver
    ):
        g = _crear(client, auth_headers, ETIQUETAS, nombre="Urgente", color="rojo", **{"global": True})
        assert g["global"] is True
        vistas = client.get(ETIQUETAS, headers=admin_auth_headers).json()
        assert [(e["nombre"], e["global"]) for e in vistas] == [("Urgente", True)]
        r = client.put(ETIQUETA.format(g["id"]), json={"nombre": "Muy urgente"}, headers=auth_headers)
        assert r.status_code == 200, r.text
        assert (
            client.post(
                ETIQUETAS, json={"nombre": "muy URGENTE", "color": "azul", "global": True}, headers=auth_headers
            ).status_code
            == 409
        )

    def test_a_personal_flag_cannot_take_a_global_flags_name(self, client, auth_headers, bandeja, solo_ver, globales):
        # gbs pre-review: two identical chips on one chat. A global may still take a name someone uses privately:
        # refusing it would tell the admin about other users' personal flags.
        _crear(client, auth_headers, ETIQUETAS, nombre="Urgente", color="rojo", **{"global": True})
        r = client.post(ETIQUETAS, json={"nombre": " urgente ", "color": "azul"}, headers=auth_headers)
        assert r.status_code == 409
        propia = _crear(client, auth_headers, ETIQUETAS, nombre="Llamar", color="verde")
        r = client.put(ETIQUETA.format(propia["id"]), json={"nombre": "URGENTE"}, headers=auth_headers)
        assert r.status_code == 409
        assert (
            client.put(ETIQUETA.format(propia["id"]), json={"color": "azul"}, headers=auth_headers).status_code == 200
        )

    def test_at_most_the_cap_of_personal_flags_per_user(
        self, client, db, auth_headers, bandeja, solo_ver, globales, active_user
    ):
        db.add_all(
            WhatsappEtiqueta(usuario_id=active_user.id, nombre=f"E{i}", color="gris")
            for i in range(servicio.MAX_ETIQUETAS)
        )
        db.flush()
        assert client.post(ETIQUETAS, json={"nombre": "Otra", "color": "rojo"}, headers=auth_headers).status_code == 422
        # The cap is on personal flags: a global one still goes in.
        g = client.post(ETIQUETAS, json={"nombre": "Otra", "color": "rojo", "global": True}, headers=auth_headers)
        assert g.status_code == 201, g.text

    def test_an_unknown_color_is_422(self, client, auth_headers, bandeja, solo_ver):
        assert client.post(ETIQUETAS, json={"nombre": "X", "color": "fucsia"}, headers=auth_headers).status_code == 422

    def test_flags_on_a_chat_personal_only_mine_global_for_all(
        self, client, db, auth_headers, admin_auth_headers, bandeja, ver, globales, admin_ver
    ):
        chat = bandeja["gbp"].id
        mia = _crear(client, auth_headers, ETIQUETAS, nombre="Llamar", color="verde")
        g = _crear(client, auth_headers, ETIQUETAS, nombre="Urgente", color="rojo", **{"global": True})
        ajena = _crear(client, admin_auth_headers, ETIQUETAS, nombre="Del admin", color="gris")
        for e in (mia, g):
            assert client.put(MARCA.format(chat, e["id"]), headers=auth_headers).status_code == 200
        assert client.put(MARCA.format(chat, g["id"]), headers=auth_headers).status_code == 200  # idempotent
        assert client.put(MARCA.format(chat, ajena["id"]), headers=auth_headers).status_code == 404
        mias = client.get(ORGANIZACION.format(chat), headers=auth_headers).json()["etiquetas"]
        assert sorted(e["nombre"] for e in mias) == ["Llamar", "Urgente"]
        del_admin = client.get(ORGANIZACION.format(chat), headers=admin_auth_headers).json()["etiquetas"]
        assert [e["nombre"] for e in del_admin] == ["Urgente"]
        # Whoever reads the chat may take a global flag off it.
        assert client.delete(MARCA.format(chat, g["id"]), headers=admin_auth_headers).status_code == 204
        assert db.query(WhatsappChatEtiqueta).count() == 1
        assert client.delete(ETIQUETA.format(mia["id"]), headers=auth_headers).status_code == 204
        assert db.query(WhatsappChatEtiqueta).count() == 0


class TestAcceso:
    def test_a_chat_the_user_cannot_read_is_404(self, client, auth_headers, bandeja, solo_ver):
        # Beto's line, read by a user without that line nor every-line access.
        ajeno = bandeja["de_beto"].id
        carpeta = _crear(client, auth_headers, CARPETAS, nombre="Obras")
        etiqueta = _crear(client, auth_headers, ETIQUETAS, nombre="Llamar", color="verde")
        assert (
            client.put(MOVER.format(ajeno), json={"carpeta_id": carpeta["id"]}, headers=auth_headers).status_code == 404
        )
        assert client.put(MARCA.format(ajeno, etiqueta["id"]), headers=auth_headers).status_code == 404
        assert client.get(ORGANIZACION.format(ajeno), headers=auth_headers).status_code == 404
        assert client.get(ORGANIZACION.format(999999), headers=auth_headers).status_code == 404
