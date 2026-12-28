"""WhatsApp lines and their familiar numbers (handoffs/whatsapp-familiar-plan.md F3; owner L10, L12): `whatsapp.config`
creates lines (always inactive), sets their owner and activates them; the owner or config pre-loads familiar numbers,
config sees them masked to the last 4 digits and only the owner removes one; the owner marks and unmarks a chat.
Every write is audited without a full number. Invented numbers and names."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from app.core.security import get_password_hash
from app.models.auditoria import Auditoria
from app.models.rol import Rol
from app.models.usuario import AuthProvider, RolUsuario, Usuario
from app.models.whatsapp import WhatsappChat, WhatsappFamiliar, WhatsappPhone
from tests.conftest import make_access_token

LINEAS = "/api/whatsapp/lineas"
FAMILIARES = "/api/whatsapp/lineas/{}/familiares"
MARCA = "/api/whatsapp/chats/{}/familiar"
UNO, DOS, TRES = "5491100000001", "5491100000002", "5491100000003"


def _usuario(db, grant_permiso, nombre, permisos):
    rol = Rol(codigo=nombre.upper(), nombre=nombre, es_sistema=False, orden=50, activo=True)
    db.add(rol)
    db.flush()
    for codigo in permisos:
        grant_permiso(rol, codigo)
    user = Usuario(
        username=nombre,
        email=f"{nombre}@example.com",
        nombre=nombre.capitalize(),
        password_hash=get_password_hash("x"),
        rol=RolUsuario.VENTAS,
        rol_id=rol.id,
        auth_provider=AuthProvider.LOCAL,
        activo=True,
    )
    db.add(user)
    db.flush()
    return user, {"Authorization": f"Bearer {make_access_token(user)}"}


@pytest.fixture()
def gente(db, active_user, auth_headers, rol_ventas, grant_permiso):
    """The owner (the logged test user, `whatsapp.ver`), a config user and a plain reader."""
    grant_permiso(rol_ventas, "whatsapp.ver")
    config, config_h = _usuario(db, grant_permiso, "config", ["whatsapp.ver", "whatsapp.config"])
    lector, lector_h = _usuario(db, grant_permiso, "lector", ["whatsapp.ver"])
    db.commit()
    return {"duenio": (active_user, auth_headers), "config": (config, config_h), "lector": (lector, lector_h)}


def _linea(db, owner=None, active=False, session="Vendedor_Prueba"):
    phone = WhatsappPhone(
        session=session, label="Vendedor", owner_usuario_id=owner, active=active, numero="5491100000860"
    )
    db.add(phone)
    db.commit()
    return phone


def _chat(db, phone, numero, **extra):
    chat = WhatsappChat(
        phone_id=phone.id, chat_key=numero, jid=f"{numero}@c.us", peer_phone=numero, is_group=False, **extra
    )
    db.add(chat)
    db.commit()
    return chat


def _sin_numeros_en_auditoria(db):
    for fila in db.query(Auditoria).all():
        texto = json.dumps([fila.valores_anteriores, fila.valores_nuevos, fila.comentario], default=str)
        assert "11000000" not in texto, texto


def test_a_new_line_is_always_created_inactive_and_audited(client, db, gente):
    duenio, _ = gente["duenio"]
    _, h = gente["config"]
    r = client.post(
        LINEAS, json={"session": "Vendedor_Prueba", "label": "Vendedor", "owner_usuario_id": duenio.id}, headers=h
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["activa"] is False and body["owner"] == {"usuario_id": duenio.id, "nombre": duenio.nombre}
    assert body["familiares"] == 0 and body["session"] == "Vendedor_Prueba"
    assert db.query(WhatsappPhone).one().active is False
    assert db.query(Auditoria).count() == 1


def test_a_duplicate_session_is_409(client, db, gente):
    _linea(db)
    _, h = gente["config"]
    r = client.post(LINEAS, json={"session": "Vendedor_Prueba", "label": "Otra", "owner_usuario_id": None}, headers=h)
    assert r.status_code == 409 and r.json()["codigo"] == "sesion_existente"


def test_activating_without_familiares_needs_a_confirmation(client, db, gente):
    duenio, _ = gente["duenio"]
    phone = _linea(db, owner=duenio.id)
    _, h = gente["config"]
    r = client.patch(f"{LINEAS}/{phone.id}", json={"activa": True}, headers=h)
    assert r.status_code == 409 and r.json()["codigo"] == "sin_familiares"
    db.expire_all()
    assert db.get(WhatsappPhone, phone.id).active is False
    r = client.patch(f"{LINEAS}/{phone.id}", json={"activa": True, "confirmar_sin_familiares": True}, headers=h)
    assert r.status_code == 200 and r.json()["activa"] is True
    db.expire_all()
    assert db.get(WhatsappPhone, phone.id).active is True


def test_line_endpoints_are_403_for_a_user_who_is_neither_config_nor_owner(client, db, gente):
    phone = _linea(db, owner=gente["duenio"][0].id)
    _, h = gente["lector"]
    assert client.get(LINEAS, headers=h).status_code == 403
    assert client.get(f"{LINEAS}/duenios-posibles", headers=h).status_code == 403
    assert client.post(LINEAS, json={"session": "X", "label": "X"}, headers=h).status_code == 403
    assert client.patch(f"{LINEAS}/{phone.id}", json={"label": "X"}, headers=h).status_code == 403
    assert client.get(FAMILIARES.format(phone.id), headers=h).status_code == 403
    assert client.post(FAMILIARES.format(phone.id), json={"numeros": [UNO]}, headers=h).status_code == 403


def test_config_preloads_an_inactive_line_and_sees_the_numbers_masked(client, db, gente):
    duenio, duenio_h = gente["duenio"]
    phone = _linea(db, owner=duenio.id)
    _, h = gente["config"]
    r = client.post(
        FAMILIARES.format(phone.id), json={"numeros": ["11 0000-0001", UNO, "123", "+54 9 11 0000-0002"]}, headers=h
    )
    assert r.status_code == 200 and r.json() == {
        "agregados": 2,
        "ya_estaban": 1,
        "invalidos": 1,
        "internos": 0,
        "vinculados": 0,
        "rechazados": [{"ultimos4": "123", "motivo": "invalido"}],
    }
    lista = client.get(FAMILIARES.format(phone.id), headers=h).json()
    assert lista["total"] == 2
    assert sorted((i["numero"], i["ultimos4"]) for i in lista["items"]) == [(None, "0001"), (None, "0002")]
    assert lista["items"][0]["cargado_por"] == {"nombre": "Config"}
    propia = client.get(FAMILIARES.format(phone.id), headers=duenio_h).json()
    assert sorted(i["numero"] for i in propia["items"]) == [UNO, DOS]
    assert client.get(LINEAS, headers=h).json()[0]["familiares"] == 2
    _sin_numeros_en_auditoria(db)


def test_the_owner_or_config_removes_a_familiar_number_audited_without_it(client, db, gente):
    """Owner decision 2026-12-11 (a): whatsapp.config also removes one, by its id; nobody else may."""
    duenio, duenio_h = gente["duenio"]
    config, config_h = gente["config"]
    _, lector_h = gente["lector"]
    phone = _linea(db, owner=duenio.id)
    uno, dos = (WhatsappFamiliar(phone_id=phone.id, numero=n, duenio_usuario_id=duenio.id) for n in (UNO, DOS))
    db.add_all([uno, dos])
    db.commit()
    assert client.delete(f"{FAMILIARES.format(phone.id)}/{uno.id}", headers=lector_h).status_code == 403
    assert client.delete(f"{FAMILIARES.format(phone.id)}/{uno.id}", headers=config_h).status_code == 204
    fila = db.query(Auditoria).order_by(Auditoria.id.desc()).first()
    assert fila.usuario_id == config.id and fila.valores_anteriores == {"numeros": 1, "heredado": False}
    assert client.delete(f"{FAMILIARES.format(phone.id)}/{dos.id}", headers=duenio_h).status_code == 204
    assert db.query(WhatsappFamiliar).count() == 0
    _sin_numeros_en_auditoria(db)


def test_the_owner_marks_and_unmarks_a_chat_idempotently(client, db, gente):
    duenio, h = gente["duenio"]
    phone = _linea(db, owner=duenio.id, active=True)
    chat = _chat(db, phone, TRES)
    for _ in range(2):
        r = client.post(MARCA.format(chat.id), headers=h)
        assert r.status_code == 200 and r.json() == {"familiar": True}
    assert db.query(WhatsappFamiliar).one().numero == TRES
    # Another user (here config) does not even find the chat now.
    _, config_h = gente["config"]
    assert client.delete(MARCA.format(chat.id), headers=config_h).status_code == 404
    r = client.delete(MARCA.format(chat.id), headers=h)
    assert r.status_code == 200 and r.json() == {"familiar": False}
    assert db.query(WhatsappFamiliar).count() == 0
    _sin_numeros_en_auditoria(db)


def test_a_non_owner_cannot_mark(client, db, gente):
    phone = _linea(db, owner=gente["duenio"][0].id, active=True)
    chat = _chat(db, phone, TRES)
    _, h = gente["config"]
    assert client.post(MARCA.format(chat.id), headers=h).status_code == 404


def test_marking_a_linked_chat_is_409(client, db, gente):
    duenio, h = gente["duenio"]
    phone = _linea(db, owner=duenio.id, active=True)
    chat = _chat(db, phone, TRES, link_status="vinculado", cust_id=100)
    r = client.post(MARCA.format(chat.id), headers=h)
    assert r.status_code == 409 and r.json()["codigo"] == "chat_vinculado"
    assert db.query(WhatsappFamiliar).count() == 0


def test_marking_on_a_line_without_owner_is_409(client, db, gente):
    phone = _linea(db, active=True)
    chat = _chat(db, phone, TRES)
    r = client.post(MARCA.format(chat.id), headers=gente["duenio"][1])
    assert r.status_code == 409 and r.json()["codigo"] == "linea_sin_duenio"


def test_possible_owners_are_the_active_users(client, db, gente, inactive_user):
    _, h = gente["config"]
    nombres = {u["nombre"] for u in client.get(f"{LINEAS}/duenios-posibles", headers=h).json()}
    assert {"Test User", "Config", "Lector"} <= nombres and inactive_user.nombre not in nombres


def test_marking_a_familiar_chat_as_internal_is_409_for_its_owner(client, db, gente, grant_permiso, rol_ventas):
    grant_permiso(rol_ventas, "whatsapp.config")
    duenio, h = gente["duenio"]
    phone = _linea(db, owner=duenio.id, active=True)
    chat = _chat(db, phone, TRES)
    db.add(WhatsappFamiliar(phone_id=phone.id, numero=TRES, duenio_usuario_id=duenio.id))
    db.commit()
    r = client.post(f"/api/whatsapp/chats/{chat.id}/interno", json={}, headers=h)
    assert r.status_code == 409
    # Anyone else does not even find the chat: the route checks who may see it first.
    _, config_h = gente["config"]
    assert client.post(f"/api/whatsapp/chats/{chat.id}/interno", json={}, headers=config_h).status_code == 404


# ---- marks bound to their owner (ecc2's finding: config could appoint himself owner and read the familiar chats)

CHATS = "/api/whatsapp/chats"


@pytest.fixture()
def heredable(db, gente):
    """An active line owned by the test user, with his own familiar chat (with a message) and a normal chat."""
    from app.models.whatsapp import WhatsappMessage

    duenio, _ = gente["duenio"]
    phone = _linea(db, owner=duenio.id, active=True)
    familiar = _chat(db, phone, UNO, contact_name="Mamá")
    normal = _chat(db, phone, DOS)
    db.add(
        WhatsappMessage(
            waha_id="false_f1", phone_id=phone.id, chat_id=familiar.id, ts=datetime.now(UTC), from_me=False, body="x"
        )
    )
    marca = WhatsappFamiliar(phone_id=phone.id, numero=UNO, created_by=duenio.id, duenio_usuario_id=duenio.id)
    db.add(marca)
    db.commit()
    return phone, familiar, normal, marca


def _no_lo_ve(client, headers, chat):
    assert client.get(f"{CHATS}/{chat.id}", headers=headers).status_code == 404
    assert client.get(f"{CHATS}/{chat.id}/mensajes", headers=headers).status_code == 404
    for params in ({}, {"q": "00000001"}, {"q": "Mamá"}):
        r = client.get(CHATS, params=params, headers=headers)
        assert r.status_code == 200 and chat.id not in [i["chat_id"] for i in r.json()["items"]], params
    return client.get(CHATS, headers=headers).json()["conteos"]["todos"]


def _asignar(client, headers, phone, owner):
    r = client.patch(f"{LINEAS}/{phone.id}", json={"owner_usuario_id": owner}, headers=headers)
    assert r.status_code == 200, r.text


def test_config_appointing_himself_owner_never_reads_the_familiar_chats(client, db, gente, heredable):
    phone, familiar, normal, _ = heredable
    config, h = gente["config"]
    _asignar(client, h, phone, config.id)
    assert _no_lo_ve(client, h, familiar) == 1  # the counters leave it out: only the normal chat
    assert client.get(f"{CHATS}/{normal.id}", headers=h).status_code == 200


def test_after_an_owner_change_nobody_sees_the_inherited_chat(client, db, gente, heredable):
    phone, familiar, _, _ = heredable
    _, config_h = gente["config"]
    _, b_h = gente["lector"]
    _asignar(client, config_h, phone, gente["lector"][0].id)
    for headers in (b_h, gente["duenio"][1], config_h):  # the new owner, the old owner, config
        _no_lo_ve(client, headers, familiar)


def test_a_new_owner_appointed_by_someone_else_adopts_and_sees_it(client, db, gente, heredable):
    phone, familiar, _, marca = heredable
    b, b_h = gente["lector"]
    _, config_h = gente["config"]
    _asignar(client, config_h, phone, b.id)
    r = client.post(f"{FAMILIARES.format(phone.id)}/{marca.id}/adoptar", headers=b_h)
    assert r.status_code == 200 and r.json() == {"familiar": True}
    assert client.get(f"{CHATS}/{familiar.id}", headers=b_h).json()["familiar"] is True
    _no_lo_ve(client, config_h, familiar)
    _sin_numeros_en_auditoria(db)


def test_a_new_owner_appointed_by_someone_else_releases_it_and_the_chat_is_normal(client, db, gente, heredable):
    phone, familiar, _, marca = heredable
    b, b_h = gente["lector"]
    _, config_h = gente["config"]
    _asignar(client, config_h, phone, b.id)
    assert client.delete(f"{FAMILIARES.format(phone.id)}/{marca.id}", headers=b_h).status_code == 204
    assert client.get(f"{CHATS}/{familiar.id}", headers=config_h).status_code == 200
    _sin_numeros_en_auditoria(db)


def test_a_self_appointed_owner_cannot_adopt_nor_release_inherited_marks(client, db, gente, heredable):
    phone, familiar, _, marca = heredable
    config, h = gente["config"]
    _asignar(client, h, phone, config.id)
    for r in (
        client.post(f"{FAMILIARES.format(phone.id)}/{marca.id}/adoptar", headers=h),
        client.delete(f"{FAMILIARES.format(phone.id)}/{marca.id}", headers=h),
    ):
        assert r.status_code == 409 and r.json()["codigo"] == "duenio_autoasignado"
    assert db.query(WhatsappFamiliar).count() == 1
    _no_lo_ve(client, h, familiar)


def test_a_preload_on_a_line_without_owner_stays_hidden_even_after_config_appoints_himself(client, db, gente):
    config, h = gente["config"]
    phone = _linea(db, active=True)
    chat = _chat(db, phone, UNO)
    r = client.post(FAMILIARES.format(phone.id), json={"numeros": [UNO]}, headers=h)
    assert r.status_code == 200 and r.json()["agregados"] == 1
    _no_lo_ve(client, h, chat)
    _asignar(client, h, phone, config.id)
    _no_lo_ve(client, h, chat)


def test_a_preload_never_stores_the_number_of_a_linked_chat(client, db, gente):
    duenio, _ = gente["duenio"]
    phone = _linea(db, owner=duenio.id)
    _chat(db, phone, UNO, link_status="vinculado", cust_id=100)
    _, h = gente["config"]
    r = client.post(FAMILIARES.format(phone.id), json={"numeros": [UNO, DOS]}, headers=h)
    assert r.json() == {
        "agregados": 1,
        "ya_estaban": 0,
        "invalidos": 0,
        "internos": 0,
        "vinculados": 1,
        "rechazados": [{"ultimos4": UNO[-4:], "motivo": "vinculado"}],
    }
    assert [f.numero for f in db.query(WhatsappFamiliar).all()] == [DOS]


def test_the_list_says_which_marks_are_inherited_and_shows_whole_only_the_owners_own(client, db, gente, heredable):
    phone, _, normal, _ = heredable
    b, b_h = gente["lector"]
    _, config_h = gente["config"]
    _asignar(client, config_h, phone, b.id)
    assert client.post(MARCA.format(normal.id), headers=b_h).status_code == 200  # B's own mark
    propia = {
        i["ultimos4"]: (i["heredado"], i["numero"])
        for i in client.get(FAMILIARES.format(phone.id), headers=b_h).json()["items"]
    }
    assert propia == {"0001": (True, None), "0002": (False, DOS)}
    config = {
        i["ultimos4"]: (i["heredado"], i["numero"])
        for i in client.get(FAMILIARES.format(phone.id), headers=config_h).json()["items"]
    }
    assert config == {"0001": (True, None), "0002": (False, None)}


def _ultima_auditoria(db):
    return db.query(Auditoria).order_by(Auditoria.id.desc()).first().valores_nuevos


def test_a_preload_audit_traces_the_chats_it_hid_without_a_number(client, db, gente):
    duenio, _ = gente["duenio"]
    phone = _linea(db, owner=duenio.id)
    chat = _chat(db, phone, UNO)
    _, h = gente["config"]
    assert client.post(FAMILIARES.format(phone.id), json={"numeros": [UNO, DOS]}, headers=h).json()["agregados"] == 2
    assert _ultima_auditoria(db) == {"numeros": 2, "chats": 1, "chat_ids": [chat.id]}
    _sin_numeros_en_auditoria(db)


def test_a_mark_audit_traces_its_chat(client, db, gente):
    duenio, h = gente["duenio"]
    phone = _linea(db, owner=duenio.id, active=True)
    chat = _chat(db, phone, TRES)
    assert client.post(MARCA.format(chat.id), headers=h).status_code == 200
    assert _ultima_auditoria(db) == {"numeros": 1, "chats": 1, "chat_ids": [chat.id]}


def test_a_preload_skips_internal_numbers_and_says_which(client, db, gente):
    from app.models.whatsapp import WhatsappNumeroInterno

    phone = _linea(db, owner=gente["duenio"][0].id)
    db.add(WhatsappNumeroInterno(phone=UNO, label="Depósito", active=True))
    db.commit()
    _, h = gente["config"]
    r = client.post(FAMILIARES.format(phone.id), json={"numeros": [UNO, DOS]}, headers=h)
    # Owner report 2026-12-11: two company numbers were skipped with only a count; each one now says why.
    assert r.json() == {
        "agregados": 1,
        "ya_estaban": 0,
        "invalidos": 0,
        "internos": 1,
        "vinculados": 0,
        "rechazados": [{"ultimos4": UNO[-4:], "motivo": "interno"}],
    }
    assert [f.numero for f in db.query(WhatsappFamiliar).all()] == [DOS]


def test_config_renames_a_line_trimmed_unique_and_audited(client, db, gente):
    """Owner request 2026-12-11: the line's display name is edited from Líneas; Estado and the Bandeja read it live."""
    _, h = gente["config"]
    phone = _linea(db)
    otra = _linea(db, session="Otra_Sesion")
    otra.label = "Ventas Agus"
    db.commit()

    # Another line already has that name, whatever the case and spaces: 409, nothing changes.
    r = client.patch(f"{LINEAS}/{phone.id}", json={"label": "  ventas agus "}, headers=h)
    assert r.status_code == 409 and r.json()["codigo"] == "nombre_existente"
    assert client.patch(f"{LINEAS}/{phone.id}", json={"label": "   "}, headers=h).status_code == 422
    assert client.patch(f"{LINEAS}/{phone.id}", json={"label": "x" * 101}, headers=h).status_code == 422
    db.refresh(phone)
    assert phone.label == "Vendedor"

    r = client.patch(f"{LINEAS}/{phone.id}", json={"label": "  Ventas Chicho  "}, headers=h)
    assert r.status_code == 200 and r.json()["label"] == "Ventas Chicho"
    fila = db.query(Auditoria).order_by(Auditoria.id.desc()).first()
    assert fila.valores_anteriores["label"] == "Vendedor" and fila.valores_nuevos["label"] == "Ventas Chicho"
    # Its own name again (another case) is not a clash.
    assert client.patch(f"{LINEAS}/{phone.id}", json={"label": "ventas chicho"}, headers=h).status_code == 200
    assert {li["label"] for li in client.get(LINEAS, headers=h).json()} >= {"ventas chicho", "Ventas Agus"}


def test_config_removes_an_inherited_mark_audited_without_the_number(client, db, gente):
    _, config_h = gente["config"]
    phone = _linea(db, owner=gente["duenio"][0].id)
    fila = WhatsappFamiliar(phone_id=phone.id, numero=UNO, duenio_usuario_id=None)
    db.add(fila)
    db.commit()
    assert client.delete(f"{FAMILIARES.format(phone.id)}/{fila.id}", headers=config_h).status_code == 204
    assert db.query(WhatsappFamiliar).count() == 0
    ultima = db.query(Auditoria).order_by(Auditoria.id.desc()).first()
    assert ultima.valores_anteriores == {"numeros": 1, "heredado": True}
    _sin_numeros_en_auditoria(db)


def test_config_cannot_remove_a_familiar_through_another_line(client, db, gente):
    _, config_h = gente["config"]
    una = _linea(db, owner=gente["duenio"][0].id)
    otra = _linea(db, session="Otra_Sesion")
    fila = WhatsappFamiliar(phone_id=una.id, numero=UNO, duenio_usuario_id=gente["duenio"][0].id)
    db.add(fila)
    db.commit()
    assert client.delete(f"{FAMILIARES.format(otra.id)}/{fila.id}", headers=config_h).status_code == 404
    assert db.query(WhatsappFamiliar).filter(WhatsappFamiliar.id == fila.id).count() == 1


def test_a_user_without_whatsapp_permissions_cannot_remove_a_familiar(client, db, gente, grant_permiso):
    nadie, nadie_h = _usuario(db, grant_permiso, "nadie", [])
    db.commit()
    phone = _linea(db, owner=gente["duenio"][0].id)
    fila = WhatsappFamiliar(phone_id=phone.id, numero=UNO, duenio_usuario_id=gente["duenio"][0].id)
    db.add(fila)
    db.commit()
    assert client.delete(f"{FAMILIARES.format(phone.id)}/{fila.id}", headers=nadie_h).status_code == 403
    assert db.query(WhatsappFamiliar).count() == 1
