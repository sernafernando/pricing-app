"""WhatsApp live chat (owner 23/12: "se tiene que ... entrar el mensaje como un chat"): who is told about a change (the
same rule as reading the chat, never anyone else), what the event carries (ids only), and the reads that bring just
the changed messages and rows. Invented numbers and names."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.core.security import get_password_hash
from app.models.permiso import Permiso, UsuarioPermisoOverride
from app.models.rol import Rol
from app.models.usuario import AuthProvider, RolUsuario, Usuario
from app.models.usuario_rol_adicional import UsuarioRolAdicional
from app.models.whatsapp import (
    WhatsappAccesoCliente,
    WhatsappChat,
    WhatsappFamiliar,
    WhatsappMessage,
    WhatsappPhone,
)
from app.services import whatsapp_bandeja
from app.services.permisos_service import users_with_permissions, verificar_permiso
from app.services.whatsapp import live
from app.services.whatsapp_accesos import lector_de

AHORA = datetime.now(timezone.utc)
BETO = 31
CHATS = "/api/whatsapp/chats"


@pytest.fixture()
def nuevo_usuario(db):
    def crear(nombre: str, rol: Rol, sm_id=None, activo=True) -> Usuario:
        u = Usuario(
            username=nombre,
            email=f"{nombre}@example.com",
            nombre=nombre,
            password_hash=get_password_hash("x"),
            rol=RolUsuario.VENTAS,
            rol_id=rol.id,
            auth_provider=AuthProvider.LOCAL,
            activo=activo,
            sm_id=sm_id,
        )
        db.add(u)
        db.flush()
        return u

    return crear


def _rol(db, codigo: str) -> Rol:
    rol = db.query(Rol).filter(Rol.codigo == codigo).first()
    if rol is None:
        rol = Rol(codigo=codigo, nombre=codigo, es_sistema=False, orden=50, activo=True)
        db.add(rol)
        db.flush()
    return rol


@pytest.fixture()
def gente(db, nuevo_usuario, grant_permiso):
    """One user per way of reading (or not reading) a chat."""
    lector, gerente, afuera, extra = (_rol(db, c) for c in ("WA_LEE", "WA_TODAS", "WA_NADA", "WA_EXTRA"))
    grant_permiso(lector, "whatsapp.ver")
    grant_permiso(extra, "whatsapp.ver")
    grant_permiso(gerente, "whatsapp.ver")
    grant_permiso(gerente, "whatsapp.ver_todas_lineas")
    usuarios = {
        "comun": nuevo_usuario("comun", lector),
        "beto": nuevo_usuario("beto", lector, sm_id=BETO),
        "beto_bis": nuevo_usuario("beto_bis", lector, sm_id=BETO),
        "gerente": nuevo_usuario("gerente", gerente),
        "super": nuevo_usuario("super", _rol(db, "SUPERADMIN")),
        "prestado": nuevo_usuario("prestado", lector),
        "vencido": nuevo_usuario("vencido", lector),
        "sin_permiso": nuevo_usuario("sin_permiso", afuera, sm_id=BETO),
        "rol_extra": nuevo_usuario("rol_extra", afuera),
        "quitado": nuevo_usuario("quitado", lector),
        "agregado": nuevo_usuario("agregado", afuera),
        "inactivo": nuevo_usuario("inactivo", lector, activo=False),
    }
    ver = db.query(Permiso).filter(Permiso.codigo == "whatsapp.ver").one()
    db.add_all(
        [
            UsuarioRolAdicional(usuario_id=usuarios["rol_extra"].id, rol_id=extra.id),
            UsuarioPermisoOverride(usuario_id=usuarios["quitado"].id, permiso_id=ver.id, concedido=False),
            UsuarioPermisoOverride(usuario_id=usuarios["agregado"].id, permiso_id=ver.id, concedido=True),
        ]
    )
    db.flush()
    return usuarios


@pytest.fixture()
def escena(db, gente):
    general = WhatsappPhone(session="Ventas_Prueba", label="General", active=True)
    beto = WhatsappPhone(
        session="Beto_Prueba", label="Beto", sm_id=BETO, active=True, owner_usuario_id=gente["beto"].id
    )
    apagada = WhatsappPhone(session="Vieja", label="Vieja", active=False)
    prueba = WhatsappPhone(session="test", label="Prueba", active=True)
    db.add_all([general, beto, apagada, prueba])
    db.flush()

    def chat(phone, peer, **extra):
        extra.setdefault("is_group", False)
        c = WhatsappChat(
            phone_id=phone.id,
            chat_key=peer,
            jid=f"{peer}@c.us",
            peer_phone=peer,
            last_message_at=AHORA,
            last_inbound_at=AHORA,
            **extra,
        )
        db.add(c)
        db.flush()
        return c

    chats = {
        "general": chat(general, "5491100000001"),
        "de_beto": chat(beto, "5491100000002", link_status="vinculado", cust_id=100),
        "familiar": chat(beto, "5491100000003"),
        "heredado": chat(beto, "5491100000004"),
        "grupo": chat(general, "120363", is_group=True),
        "apagada": chat(apagada, "5491100000005"),
        "prueba": chat(prueba, "5491100000006"),
    }
    db.add_all(
        [
            WhatsappFamiliar(phone_id=beto.id, numero="5491100000003", duenio_usuario_id=gente["beto"].id),
            WhatsappFamiliar(phone_id=beto.id, numero="5491100000004", duenio_usuario_id=None),
            WhatsappAccesoCliente(
                usuario_id=gente["prestado"].id, cust_id=100, phone_id=beto.id, desde=AHORA - timedelta(days=1)
            ),
            WhatsappAccesoCliente(
                usuario_id=gente["vencido"].id,
                cust_id=100,
                phone_id=beto.id,
                desde=AHORA - timedelta(days=2),
                hasta=AHORA - timedelta(days=1),
            ),
        ]
    )
    db.flush()
    return chats


def _nombres(gente, ids):
    return {n for n, u in gente.items() if u.id in ids}


def test_the_bulk_permission_read_agrees_with_the_per_user_one(db, gente):
    codigos = ["whatsapp.ver", "whatsapp.ver_todas_lineas"]
    en_bloque = users_with_permissions(db, codigos)
    for codigo in codigos:
        uno_por_uno = {u.id for u in gente.values() if u.activo and verificar_permiso(db, u, codigo)}
        assert en_bloque[codigo] & {u.id for u in gente.values()} == uno_por_uno, codigo
    assert _nombres(gente, en_bloque["whatsapp.ver"]) == set(gente) - {"sin_permiso", "quitado", "inactivo"}


def test_only_who_may_read_a_chat_is_a_reader_of_it(db, gente, escena):
    lectores = whatsapp_bandeja.readers_by_user(db, [c.id for c in escena.values()])

    def de(clave):
        return _nombres(gente, {u for u, chats in lectores.items() if escena[clave].id in chats})

    assert de("general") == {
        "comun", "beto", "beto_bis", "gerente", "super", "prestado", "vencido", "rol_extra", "agregado",
    }  # fmt: skip
    assert de("de_beto") == {"beto", "beto_bis", "gerente", "super", "prestado"}
    assert de("familiar") == {"beto"}  # the line's owner only: not even who reads every line
    assert de("heredado") == set()
    assert de("grupo") == de("apagada") == de("prueba") == set()
    # the same answer as the inbox's own check, user by user
    for nombre, u in gente.items():
        if not u.activo or not verificar_permiso(db, u, "whatsapp.ver"):
            assert u.id not in lectores, nombre
            continue
        suyos = whatsapp_bandeja.legibles(db, [c.id for c in escena.values()], lector_de(db, u))
        assert lectores.get(u.id, set()) == suyos, nombre


@pytest.fixture()
def avisos(monkeypatch):
    enviados = []
    monkeypatch.setattr(
        live,
        "sse_publish_any_process",
        lambda canal, datos, *, usuario_id: enviados.append((canal, usuario_id, datos)),
    )
    return enviados


def test_each_reader_gets_one_event_with_ids_only_and_only_of_its_chats(db, gente, escena, avisos):
    cambios = live.Changes()
    cambios.add(escena["general"].id, 7, new=True)
    cambios.add(escena["general"].id, 8, new=False)
    cambios.add(escena["familiar"].id, 9, new=True)
    live.publish_changes(db, cambios)

    por_usuario = {usuario: datos for canal, usuario, datos in avisos if canal == "whatsapp:changed"}
    assert len(avisos) == len(por_usuario) == 9
    general = {"chat_id": escena["general"].id, "message_ids": [7, 8], "new": True}
    assert por_usuario[gente["comun"].id] == {"chats": [general]}
    assert por_usuario[gente["super"].id] == {"chats": [general]}  # nothing says a familiar chat moved
    assert por_usuario[gente["beto"].id] == {
        "chats": [general, {"chat_id": escena["familiar"].id, "message_ids": [9], "new": True}]
    }


def test_a_big_batch_asks_for_a_resync_instead_of_a_long_list(db, gente, escena, avisos):
    cambios = live.Changes()
    for i in range(live.MAX_MESSAGES + 1):
        cambios.add(escena["general"].id, i + 1, new=True)
    live.publish_changes(db, cambios)
    assert {str(datos) for _, _, datos in avisos} == {str({"resync": True})}


def test_nothing_changed_publishes_nothing_and_a_failure_never_reaches_the_caller(db, avisos, monkeypatch):
    live.publish_changes(db, live.Changes())
    assert avisos == []

    def falla(*_args):
        raise RuntimeError("boom")

    monkeypatch.setattr(live, "readers_by_user", falla)
    cambios = live.Changes()
    cambios.add(1, 1, new=True)
    live.publish_changes(db, cambios)
    assert avisos == []


def test_the_channel_is_delivered_per_user():
    from app.routers.sse import CANALES_POR_USUARIO, VALID_CHANNELS

    assert live.CHANNEL in VALID_CHANNELS and live.CHANNEL in CANALES_POR_USUARIO


# --- the reads -------------------------------------------------------------------------------------------------------


@pytest.fixture()
def ver(rol_ventas, grant_permiso):
    grant_permiso(rol_ventas, "whatsapp.ver")


@pytest.fixture()
def hilo(db, escena):
    """Six messages in the shared chat, the last stored one older than the others (it arrived late)."""
    chat = escena["general"]
    minutos = [50, 40, 30, 20, 10, 35]
    filas = [
        WhatsappMessage(
            waha_id=f"true_{chat.jid}_M{i}",
            phone_id=chat.phone_id,
            chat_id=chat.id,
            from_me=True,
            ts=AHORA - timedelta(minutes=m),
            body=f"m{i}",
            ack=2,
            has_media=False,
        )
        for i, m in enumerate(minutos)
    ]
    for f in filas:
        db.add(f)
        db.flush()
    return chat, filas


def _textos(r):
    assert r.status_code == 200, r.text
    return [m["texto"] for m in r.json()["items"]]


def test_reads_only_the_messages_asked_for(client, auth_headers, ver, hilo, db):
    chat, m = hilo
    otro = WhatsappMessage(
        waha_id="ajeno", phone_id=chat.phone_id, chat_id=chat.id + 1, from_me=False, ts=AHORA, has_media=False
    )
    db.add(otro)
    db.flush()
    url = f"{CHATS}/{chat.id}/mensajes"
    r = client.get(url, params={"message_ids": f"{m[4].id},{m[1].id},{otro.id}"}, headers=auth_headers)
    assert _textos(r) == ["m1", "m4"]
    assert r.json()["hay_mas"] is False


def test_catches_up_by_stored_order_so_a_late_older_message_is_not_missed(client, auth_headers, ver, hilo):
    chat, m = hilo
    url = f"{CHATS}/{chat.id}/mensajes"
    r = client.get(url, params={"after_id": m[3].id, "message_ids": str(m[0].id)}, headers=auth_headers)
    assert _textos(r) == ["m0", "m5", "m4"]
    primera = client.get(url, params={"after_id": m[0].id, "limit": 2}, headers=auth_headers)
    assert _textos(primera) == ["m1", "m2"] and primera.json()["hay_mas"] is True


def test_the_new_reads_keep_the_chats_visibility_and_refuse_bad_ids(client, auth_headers, ver, escena, hilo):
    params = {"message_ids": "1"}
    assert (
        client.get(f"{CHATS}/{escena['de_beto'].id}/mensajes", params=params, headers=auth_headers).status_code == 404
    )
    url = f"{CHATS}/{hilo[0].id}/mensajes"
    for malo in ("1;2", "a", "1,,2", ",".join(["1"] * 201)):
        assert client.get(url, params={"message_ids": malo}, headers=auth_headers).status_code == 422, malo
    r = client.get(url, params={"after_id": 1, "antes_de": hilo[1][0].id}, headers=auth_headers)
    assert r.status_code == 422


def test_the_list_brings_only_the_rows_asked_for_with_the_whole_counts(client, auth_headers, ver, escena, db):
    phone_id = escena["general"].phone_id
    db.add(
        WhatsappChat(
            phone_id=phone_id, chat_key="x", jid="x@c.us", peer_phone="5491100000009", is_group=False,
            last_message_at=AHORA,
        )
    )  # fmt: skip
    db.flush()
    completa = client.get(CHATS, headers=auth_headers).json()
    assert completa["total"] == 2
    ids = f"{escena['general'].id},{escena['de_beto'].id}"
    una = client.get(CHATS, params={"chat_ids": ids}, headers=auth_headers).json()
    assert [c["chat_id"] for c in una["items"]] == [escena["general"].id]  # never one it may not read
    assert (una["total"], una["conteos"]) == (completa["total"], completa["conteos"])
    # a chat the filter no longer matches comes back missing: the screen drops its row
    interno = client.get(CHATS, params={"chat_ids": ids, "filtro": "internos"}, headers=auth_headers).json()
    assert interno["items"] == []


def test_a_message_says_when_it_was_delivered_and_read(client, auth_headers, ver, hilo, db):
    chat, m = hilo
    m[0].delivered_at, m[0].read_at = AHORA - timedelta(minutes=9), AHORA - timedelta(minutes=5)
    db.flush()
    items = client.get(f"{CHATS}/{chat.id}/mensajes", headers=auth_headers).json()["items"]
    assert items[0]["delivered_at"] and items[0]["read_at"]
    assert items[1]["delivered_at"] is None and items[1]["read_at"] is None  # an old one: no invented time
