"""`GET /api/auditoria` shows an edited WhatsApp message to every audit reader, but its text (before and after) only to
who can read that line in the inbox (owner 28/12: "Solo el que tiene acceso al whatsapp"). The MCP reads the same
endpoint (tests/mcp/test_mcp_whatsapp.py). Invented data."""

from __future__ import annotations


import pytest

from app.models.auditoria import Auditoria, TipoAccion, de_entidad
from app.models.whatsapp import WhatsappChat, WhatsappPhone

URL = "/api/auditoria"
YO, OTRA = 31, 30
TEXTOS = ("El precio es 100", "El precio es 120")


@pytest.fixture()
def chats(db, admin_user) -> dict[str, WhatsappChat]:
    """One edited message on the shared line, on my own line and on a colleague's."""
    creados = {}
    for i, (nombre, sm_id) in enumerate([("general", None), ("mia", YO), ("ajena", OTRA)]):
        phone = WhatsappPhone(session=f"Prueba_{nombre}", label=nombre, sm_id=sm_id, active=True)
        db.add(phone)
        db.flush()
        peer = f"549110000020{i}"
        chat = WhatsappChat(phone_id=phone.id, chat_key=peer, jid=f"{peer}@c.us", peer_phone=peer, is_group=False)
        db.add(chat)
        db.flush()
        db.add(
            Auditoria(
                **de_entidad(TipoAccion.WHATSAPP_MENSAJE_EDITADO, chat.id),
                usuario_id=admin_user.id,
                tipo_accion=TipoAccion.WHATSAPP_MENSAJE_EDITADO,
                valores_anteriores={"texto": TEXTOS[0]},
                valores_nuevos={"mensaje_id": i, "linea": nombre, "texto": TEXTOS[1]},
            )
        )
        creados[nombre] = chat
    db.commit()
    return creados


@pytest.fixture()
def con_texto(client, auth_headers, rol_ventas, grant_permiso, active_user, db, chats):
    """The lines whose text the reader gets; the three rows (who, when, which line) always come."""
    grant_permiso(rol_ventas, "productos.ver_auditoria")
    active_user.sm_id = YO
    db.commit()

    def leer() -> set[str]:
        r = client.get(URL, headers=auth_headers)
        assert r.status_code == 200, r.text
        filas = {f["valores_nuevos"]["linea"]: f for f in r.json()["registros"]}
        assert set(filas) == set(chats) and r.json()["total"] == 3
        visibles = set()
        for linea, f in filas.items():
            assert f["usuario_nombre"] and f["fecha"] and f["tipo_accion"] == "whatsapp_mensaje_editado"
            if "texto" in f["valores_nuevos"]:
                assert (f["valores_anteriores"], f["valores_nuevos"]["texto"]) == ({"texto": TEXTOS[0]}, TEXTOS[1])
                visibles.add(linea)
            else:
                assert not any(t in str(f) for t in TEXTOS)
                assert f["valores_anteriores"] == {"texto_oculto": True} and f["valores_nuevos"]["texto_oculto"] is True
        return visibles

    return leer


def test_without_whatsapp_no_text_shows(con_texto):
    assert con_texto() == set()


def test_reading_every_line_without_whatsapp_shows_no_text(con_texto, rol_ventas, grant_permiso):
    grant_permiso(rol_ventas, "whatsapp.ver_todas_lineas")
    assert con_texto() == set()


def test_the_text_shows_on_the_shared_line_and_on_my_own(con_texto, rol_ventas, grant_permiso):
    grant_permiso(rol_ventas, "whatsapp.ver")
    assert con_texto() == {"general", "mia"}


def test_who_reads_every_line_sees_every_text(con_texto, rol_ventas, grant_permiso):
    grant_permiso(rol_ventas, "whatsapp.ver")
    grant_permiso(rol_ventas, "whatsapp.ver_todas_lineas")
    assert con_texto() == {"general", "mia", "ajena"}


def test_a_row_whose_chat_is_gone_keeps_its_text_hidden(con_texto, rol_ventas, grant_permiso, db):
    grant_permiso(rol_ventas, "whatsapp.ver")
    db.query(Auditoria).update({"entidad_id": 999999})
    db.commit()
    assert con_texto() == set()
