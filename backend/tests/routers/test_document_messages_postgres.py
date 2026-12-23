"""The chat of a venta por fuera (owner 23/12: "podemos agregarle el chat que tiene odoo en cada pedido?"): messages
and history in one list, mentions, files, only one's own changed, and only who sees the sale. Invented data."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.config import settings
from app.models.document_message import DocumentMessage
from app.models.notificacion import Notificacion
from app.models.rol import Rol
from app.models.usuario import AuthProvider, RolUsuario, Usuario
from app.services import document_history, document_messages, ventas_pedidos
from app.services.permisos_service import PermisosService
from tests.routers._pg_app import engine  # noqa: F401 - Postgres instead of the conftest's SQLite
from tests.routers.test_whatsapp_adjuntos import _tope_nginx_api_mb
from tests.routers.test_ventas_fuera_pedidos_postgres import (  # noqa: F401 - fixtures, by name
    ANA,
    BETO,
    CABLE,
    MOUSE,
    PERMISO,
    URL,
    _con_total,
    _guardar,
    _linea,
    _mensaje,
    _pedido,
    client,
    db,
    usuario,
)

pytestmark = pytest.mark.postgres

CHAT = "/api/document-messages"
BELL = "notificaciones.ver"
PDF = ("remito.pdf", b"%PDF-1.4 demo", "application/pdf")


@pytest.fixture(autouse=True)
def _folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "COMPRAS_UPLOADS_DIR", str(tmp_path))


@pytest.fixture(autouse=True)
def published(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict]]:
    sent: list[tuple[str, dict]] = []
    for module in (document_history, document_messages):
        monkeypatch.setattr(module, "sse_publish_any_process", lambda channel, data, **_: sent.append((channel, data)))
    return sent


@pytest.fixture()
def otro(db, usuario, monkeypatch) -> Usuario:  # noqa: F811
    """Another person, with the permissions of `_permisos`, kept over every read of the user."""
    rol = Rol(codigo="VENTAS", nombre="Ventas", es_sistema=False, orden=9, activo=True)
    db.add(rol)
    db.flush()
    user = Usuario(
        username="carla",
        email="carla@example.com",
        nombre="Carla Demo",
        password_hash="x",
        rol=RolUsuario.VENTAS,
        rol_id=rol.id,
        auth_provider=AuthProvider.LOCAL,
        activo=True,
    )
    db.add(user)
    db.flush()
    permisos = {usuario.id: {PERMISO, BELL}, user.id: {PERMISO, BELL}}
    user.permisos_demo = usuario.permisos_demo = permisos
    monkeypatch.setattr(PermisosService, "tiene_permiso", lambda _, u, codigo: codigo in permisos.get(u.id, set()))
    monkeypatch.setattr(
        document_messages,
        "users_with_permissions",
        lambda _, codigos: {c: {user_id for user_id, suyos in permisos.items() if c in suyos} for c in codigos},
    )
    return user


def _como(client, user: Usuario) -> None:  # noqa: F811
    from app.api.deps import get_current_user

    client.app.dependency_overrides[get_current_user] = lambda: user


def _chat(client, pedido_id: int, **params) -> list[dict]:  # noqa: F811
    r = client.get(f"{CHAT}/sales_order/{pedido_id}", params=params)
    assert r.status_code == 200, r.text
    return r.json()["messages"]


def _escribir(client, pedido_id: int, body: str = "Hola", mentions=(), files=()) -> dict:  # noqa: F811
    r = client.post(
        f"{CHAT}/sales_order/{pedido_id}",
        data={"body": body, "mentions": [str(m) for m in mentions]},
        files=[("files", f) for f in files] or None,
    )
    assert r.status_code == 201, r.text
    return r.json()


# --- the history ---------------------------------------------------------------------------------------------------


def test_what_a_correction_changed_is_told_before_and_after(client, published) -> None:  # noqa: F811
    pedido = _guardar(client)
    _escribir(client, pedido["id"], "Pide que salga mañana")
    cuerpo = _con_total(client, _pedido(sm_id=BETO, lineas=[_linea("1100.50", cantidad=5)]))
    r = client.put(f"{URL}/{pedido['id']}", json=cuerpo | {"actualizado_el": pedido["actualizado_el"]})
    assert r.status_code == 200, r.text
    corregida, mensaje, creada = _chat(client, pedido["id"])
    assert (creada["kind"], creada["body"], creada["author"]["name"]) == ("event", "Creó la venta", "Operador Demo")
    assert (mensaje["kind"], mensaje["body"], mensaje["mine"]) == ("message", "Pide que salga mañana", True)
    assert (corregida["body"], corregida["mine"]) == ("Corrigió la venta", False)
    assert [(c["label"], c["before"], c["after"]) for c in corregida["changes"]] == [
        ("Vendedor", "Ana Demo", "Beto Demo"),
        ("Cantidad de Cable demo", "3", "5"),
        ("Precio sin IVA de Cable demo", "$ 100,50", "$ 1.100,50"),
        ("Producto quitado", "Mouse demo: 1 × $ 1.000,00", None),
    ]
    assert ("document-messages:changed", {"document_kind": "sales_order", "document_id": pedido["id"]}) in published


def test_saving_the_same_again_adds_nothing(client) -> None:  # noqa: F811
    pedido = _guardar(client)
    cuerpo = _pedido() | {"actualizado_el": pedido["actualizado_el"]}
    assert client.put(f"{URL}/{pedido['id']}", json=cuerpo).status_code == 200
    assert [m["body"] for m in _chat(client, pedido["id"])] == ["Creó la venta"]


def test_a_product_twice_and_one_added(client) -> None:  # noqa: F811
    linea = _linea("10")
    pedido = _guardar(client, lineas=[linea, linea])
    lineas = [linea, linea | {"cantidad": 2}, _linea("7.5", item_id=MOUSE, cantidad=4)]
    cuerpo = _con_total(client, _pedido(lineas=lineas)) | {"actualizado_el": pedido["actualizado_el"]}
    assert client.put(f"{URL}/{pedido['id']}", json=cuerpo).status_code == 200
    assert [(c["label"], c["before"], c["after"]) for c in _chat(client, pedido["id"])[0]["changes"]] == [
        ("Cantidad de Cable demo", "1", "2"),
        ("Producto agregado", None, "Mouse demo: 4 × $ 7,50"),
    ]


def test_confirming_and_opening_it_again_are_told(client, db, usuario) -> None:  # noqa: F811
    pedido = _guardar(client)
    ventas_pedidos.confirmar(db, pedido["id"], usuario.id)
    ventas_pedidos.abrir_para_editar(db, pedido["id"], usuario.id)
    ventas_pedidos.anular(db, pedido["id"])
    db.flush()
    assert [(m["body"], m["author"] and m["author"]["name"]) for m in _chat(client, pedido["id"])[:3]] == [
        ("Anuló la venta", None),
        ("Volvió la venta a borrador para corregirla", "Operador Demo"),
        ("Confirmó la venta", "Operador Demo"),
    ]


# --- messages ------------------------------------------------------------------------------------------------------


def test_only_ones_own_message_is_edited_or_deleted_and_the_mark_stays(client, db, usuario, otro) -> None:  # noqa: F811
    pedido = _guardar(client)["id"]
    mensaje = _escribir(client, pedido, "Con errror", files=[PDF])
    r = client.patch(f"{CHAT}/{mensaje['id']}", json={"body": "Con error"})
    assert (r.json()["body"], r.json()["edited_at"] is not None) == ("Con error", True)

    evento = _chat(client, pedido)[-1]
    for metodo, cuerpo in (("patch", {"json": {"body": "x"}}), ("delete", {})):
        assert getattr(client, metodo)(f"{CHAT}/{evento['id']}", **cuerpo).status_code == 403
    _como(client, otro)
    for metodo, cuerpo in (("patch", {"json": {"body": "x"}}), ("delete", {})):
        assert getattr(client, metodo)(f"{CHAT}/{mensaje['id']}", **cuerpo).status_code == 403
    assert _chat(client, pedido)[0]["mine"] is False

    _como(client, usuario)
    guardado = list(Path(settings.COMPRAS_UPLOADS_DIR).rglob("*.pdf"))
    assert len(guardado) == 1
    assert client.delete(f"{CHAT}/{mensaje['id']}").status_code == 200
    borrado = _chat(client, pedido)[0]
    assert (borrado["deleted"], borrado["body"], borrado["attachments"]) == (True, "", [])
    assert borrado["author"]["name"] == "Operador Demo"
    assert not guardado[0].exists()
    assert client.patch(f"{CHAT}/{mensaje['id']}", json={"body": "x"}).status_code == 404


def test_older_ones_come_by_pages(client, db, usuario, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setattr(document_messages, "PAGE", 2)
    pedido = _guardar(client)["id"]
    for n in range(3):
        _escribir(client, pedido, f"m{n}")
    primera = client.get(f"{CHAT}/sales_order/{pedido}").json()
    assert ([m["body"] for m in primera["messages"]], primera["has_more"]) == (["m2", "m1"], True)
    segunda = client.get(f"{CHAT}/sales_order/{pedido}", params={"before_id": primera["messages"][-1]["id"]}).json()
    assert ([m["body"] for m in segunda["messages"]], segunda["has_more"]) == (["m0", "Creó la venta"], False)


def test_an_empty_message_is_refused(client) -> None:  # noqa: F811
    pedido = _guardar(client)["id"]
    r = client.post(f"{CHAT}/sales_order/{pedido}", data={"body": "   "})
    assert (r.status_code, "Escribí un mensaje" in _mensaje(r)) == (422, True)


def test_a_line_break_counts_as_one_character(client) -> None:  # noqa: F811
    pedido = _guardar(client)["id"]
    assert _escribir(client, pedido, "uno\r\ndos")["body"] == "uno\ndos"
    lleno = "a\r\n" * (document_messages.MAX_BODY // 2 - 1) + "ab"
    assert len(_escribir(client, pedido, lleno)["body"]) == document_messages.MAX_BODY


# --- mentions ------------------------------------------------------------------------------------------------------


def test_a_mention_rings_once_and_says_which_sale(client, db, usuario, otro, published) -> None:  # noqa: F811
    pedido = _guardar(client)["id"]
    assert client.get(f"{CHAT}/sales_order/{pedido}/people").json() == [{"id": otro.id, "name": "Carla Demo"}]
    mensaje = _escribir(client, pedido, "@Carla Demo ¿lo ves?", [otro.id, otro.id])
    assert mensaje["mentions"] == [{"id": otro.id, "name": "Carla Demo"}]
    avisos = db.query(Notificacion).all()
    assert [(a.user_id, a.tipo, a.item_id, a.mensaje) for a in avisos] == [
        (
            otro.id,
            "chat.sales_order",
            pedido,
            f"Operador Demo te mencionó en la venta N° {pedido}: @Carla Demo ¿lo ves?",
        )
    ]
    assert "notificaciones:updated" in [channel for channel, _ in published]

    client.patch(f"{CHAT}/{mensaje['id']}", json={"body": "@Carla Demo ¿lo viste?", "mentions": [otro.id]})
    assert db.query(Notificacion).count() == 1  # she was told already
    _escribir(client, pedido, "sin nombrarla", [otro.id])  # the name was taken out of the text
    assert db.query(Notificacion).count() == 1


def test_saving_the_same_text_only_counts_when_it_mentions_someone_new(client, db, otro) -> None:  # noqa: F811
    pedido = _guardar(client)["id"]
    permisos, otro.permisos_demo[otro.id] = otro.permisos_demo[otro.id], set()
    mensaje = _escribir(client, pedido, "@Carla Demo mirá")
    igual = client.patch(f"{CHAT}/{mensaje['id']}", json={"body": "@Carla Demo mirá", "mentions": []}).json()
    assert (igual["edited_at"], db.query(Notificacion).count()) == (None, 0)

    otro.permisos_demo[otro.id] = permisos  # now she may see it
    nombrada = {"body": "@Carla Demo mirá", "mentions": [otro.id]}
    guardado = client.patch(f"{CHAT}/{mensaje['id']}", json=nombrada).json()
    assert ([m["id"] for m in guardado["mentions"]], guardado["edited_at"] is not None) == ([otro.id], True)
    assert client.patch(f"{CHAT}/{mensaje['id']}", json=nombrada).json()["edited_at"] == guardado["edited_at"]
    assert db.query(Notificacion).count() == 1


@pytest.mark.parametrize("falta", ["permiso", "campana", "vendedor", "activo"])
def test_who_cannot_see_the_sale_or_has_no_bell_is_not_mentioned(client, db, otro, falta) -> None:  # noqa: F811
    pedido = _guardar(client)["id"]
    if falta == "permiso":
        otro.permisos_demo[otro.id] = {BELL}
    elif falta == "campana":
        otro.permisos_demo[otro.id] = {PERMISO}
    elif falta == "vendedor":
        otro.sm_id = BETO
    else:
        otro.activo = False
    db.flush()
    assert client.get(f"{CHAT}/sales_order/{pedido}/people").json() == []
    r = client.post(f"{CHAT}/sales_order/{pedido}", data={"body": "@Carla Demo", "mentions": [str(otro.id)]})
    assert (r.status_code, db.query(Notificacion).count()) == (422, 0)


# --- files ---------------------------------------------------------------------------------------------------------


def test_a_file_is_saved_and_given_back_as_what_it_is(client) -> None:  # noqa: F811
    pedido = _guardar(client)["id"]
    html = ("foto.html", b"\x89PNG\r\n\x1a\n demo", "text/html")
    excel = ("lista.xlsx", b"PK\x03\x04 demo demo", "application/zip")
    adjuntos = _escribir(client, pedido, "", files=[PDF, html, excel])["attachments"]
    assert [(a["filename"], a["mime_type"]) for a in adjuntos] == [
        ("remito.pdf", "application/pdf"),
        ("foto.html", "image/png"),
        ("lista.xlsx", "application/octet-stream"),
    ]
    respuestas = [client.get(f"{CHAT}/attachments/{a['id']}") for a in adjuntos]
    assert [r.content for r in respuestas] == [PDF[1], html[1], excel[1]]
    assert [r.headers["content-disposition"].split(";")[0] for r in respuestas] == ["inline", "inline", "attachment"]
    assert {r.headers["x-content-type-options"] for r in respuestas} == {"nosniff"}


@pytest.mark.parametrize(
    ("archivo", "dice"),
    [
        (("virus.exe", b"MZ demo demo", "application/pdf"), "no es un PDF"),
        (("datos.zip", b"PK\x03\x04 demo demo", "application/zip"), "no es un PDF"),
        (("vacio.pdf", b"", "application/pdf"), "está vacío"),
        (("grande.pdf", b"%PDF-".ljust(1024 * 1024), "application/pdf"), "pesan hasta 1 MB en total"),  # with the other
    ],
)
def test_a_refused_file_saves_nothing(client, db, monkeypatch, archivo, dice) -> None:  # noqa: F811
    monkeypatch.setattr(document_messages, "MAX_MB", 1)
    pedido = _guardar(client)["id"]
    r = client.post(f"{CHAT}/sales_order/{pedido}", data={"body": "va"}, files=[("files", PDF), ("files", archivo)])
    assert (r.status_code, dice in _mensaje(r)) == (422, True)
    assert db.query(DocumentMessage).filter(DocumentMessage.kind == "message").count() == 0
    assert list(Path(settings.COMPRAS_UPLOADS_DIR).rglob("*.pdf")) == []


def test_a_full_message_stays_under_the_proxys_body_cap() -> None:
    """nginx answers its own 413 above it, with no reason to read."""
    assert document_messages.MAX_MB < _tope_nginx_api_mb()


# --- who -----------------------------------------------------------------------------------------------------------


def test_only_who_sees_the_sale_uses_its_chat(client, db, otro) -> None:  # noqa: F811
    pedido = _guardar(client, sm_id=ANA)["id"]
    mensaje = _escribir(client, pedido, "interno", files=[PDF])
    _como(client, otro)

    def estados() -> set[int]:
        return {
            client.get(f"{URL}/{pedido}").status_code if otro.permisos_demo[otro.id] & {PERMISO} else 403,
            client.get(f"{CHAT}/sales_order/{pedido}").status_code,
            client.get(f"{CHAT}/sales_order/{pedido}/people").status_code,
            client.post(f"{CHAT}/sales_order/{pedido}", data={"body": "x"}).status_code,
            client.get(f"{CHAT}/attachments/{mensaje['attachments'][0]['id']}").status_code,
        }

    otro.sm_id = BETO  # their own sales only
    db.flush()
    assert estados() == {403}
    otro.sm_id = None
    otro.permisos_demo[otro.id] = {BELL}
    db.flush()
    assert estados() == {403}


def test_what_does_not_exist_is_a_404(client) -> None:  # noqa: F811
    for ruta in ("sales_order/999999", "invoice/1", "attachments/999999"):
        assert client.get(f"{CHAT}/{ruta}").status_code == 404
    assert client.get(f"{URL}/999999").status_code == 404
