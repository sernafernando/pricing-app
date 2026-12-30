"""The files of an order made in Pricing (odoo-roadmap N): same rules and limits as today's Compras. Invented data."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import event

from app.core.config import settings
from app.models.compra_adjunto import CompraAdjunto
from tests.routers._pg_app import engine  # noqa: F401 - the fixture, by name
from tests.routers.test_supplier_orders_postgres import (  # noqa: F401 - the fixtures, by name
    MOUSE,
    URL,
    approved,
    call,
    company,
    draft,
    line,
)

pytestmark = pytest.mark.postgres
FILES = URL.removesuffix("/pedidos") + "/adjuntos"
PDF = b"%PDF-1.4 invented"
ZIP = b"PK\x03\x04 invented"


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch) -> Path:
    monkeypatch.setattr(settings, "COMPRAS_UPLOADS_DIR", str(tmp_path / "compras"))
    return tmp_path / "compras"


def on_disk(folder: Path) -> list[Path]:
    return [f for f in folder.rglob("*") if f.is_file()]


@pytest.fixture()
def upload(client, auth_headers):
    def _upload(order_id: int, name: str = "Factura ñ.pdf", content: bytes = PDF, status: int = 201, **form):
        # The browser's type is a lie on purpose: it is never believed.
        files = {"file": (name, content, "text/html")}
        r = client.post(f"{URL}/{order_id}/adjuntos", headers=auth_headers, files=files, data=form)
        assert r.status_code == status, r.text
        return r.json() if status != 500 else {}

    return _upload


@pytest.fixture()
def download(client, auth_headers):
    return lambda file_id, more="": client.get(f"{FILES}/{file_id}/descargar{more}", headers=auth_headers)


def test_a_file_goes_up_is_listed_and_comes_down(draft, call, upload, download, active_user, folder):  # noqa: F811
    order = draft()["id"]
    first = upload(order)
    second = upload(order, "../../otra.pdf", tipo="otro")
    assert (first["nombre_archivo"], first["mime_type"], first["tamano_bytes"], first["tipo"]) == (
        "Factura ñ.pdf",
        "application/pdf",
        len(PDF),
        None,
    )
    assert (second["nombre_archivo"], second["tipo"], second["subido_por_nombre"]) == (
        "otra.pdf",
        "otro",
        active_user.nombre,
    )
    assert "path" not in str(first)  # where it is kept is nobody's business
    assert call("GET", f"/{order}/adjuntos") == [second, first]
    assert {f.parent for f in on_disk(folder)} == {folder / "supplier_order" / str(order)}
    r = download(first["id"])
    assert (r.content, r.headers["content-type"]) == (PDF, "application/pdf")
    assert r.headers["content-disposition"].startswith("attachment")
    assert download(first["id"], "?inline=true").headers["content-disposition"].startswith("inline")


@pytest.mark.parametrize(
    "name, content, mime",
    [
        ("foto.jpg", b"\xff\xd8\xff\xe0 invented", "image/jpeg"),
        ("foto.png", b"\x89PNG\r\n\x1a\n", "image/png"),
        ("foto.webp", b"RIFF0000WEBP", "image/webp"),
        ("a.docx", ZIP, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        ("a.XLSX", ZIP, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ("a.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "application/msword"),
        ("a.xls", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "application/vnd.ms-excel"),
        ("a.html", ZIP, "application/octet-stream"),
    ],
)
def test_the_formats_are_todays_and_told_by_the_content(draft, upload, name, content, mime):  # noqa: F811
    assert upload(draft()["id"], name, content)["mime_type"] == mime


def test_what_is_refused_leaves_nothing(draft, call, upload, monkeypatch, folder):  # noqa: F811
    order = draft()["id"]
    assert "Formato no permitido" in str(upload(order, "a.pdf", b"<html>nothing</html>", 400))
    upload(order, "a.pdf", b"", 400)
    upload(order, tipo="cualquiera", status=422)
    upload(order + 1, status=404)
    monkeypatch.setattr(settings, "COMPRAS_MAX_FILE_SIZE_MB", 1)
    big = PDF.ljust(1_000_000, b"x")
    assert "1 MB" in str(upload(order, content=big + b"x", status=400))
    assert (call("GET", f"/{order}/adjuntos"), on_disk(folder)) == ([], [])
    upload(order, content=big)  # exactly the limit fits
    call("GET", f"/{order + 1}/adjuntos", 404)


def test_compras_nuevas_uses_the_same_15_mb_limit(draft, call, upload, folder):  # noqa: F811
    order = draft()["id"]
    at_limit = PDF.ljust(15_000_000, b"x")
    assert "Máximo permitido: 15 MB." in str(upload(order, content=at_limit + b"x", status=400))
    assert (call("GET", f"/{order}/adjuntos"), on_disk(folder)) == ([], [])
    assert upload(order, content=at_limit)["tamano_bytes"] == len(at_limit)


def test_a_file_that_could_not_be_saved_is_not_left_on_disk(draft, upload, db, monkeypatch, folder):  # noqa: F811
    order = draft()["id"]
    monkeypatch.setattr(db, "commit", lambda: (_ for _ in ()).throw(RuntimeError("down")))
    upload(order, status=500)
    assert on_disk(folder) == []


def test_deleting_takes_the_file_too(draft, call, upload, download, client, auth_headers, folder):  # noqa: F811
    order = draft()["id"]
    file_id = upload(order)["id"]
    assert client.delete(f"{FILES}/{file_id}", headers=auth_headers).status_code == 204
    assert (call("GET", f"/{order}/adjuntos"), on_disk(folder)) == ([], [])
    assert download(file_id).status_code == 404
    assert client.delete(f"{FILES}/{file_id}", headers=auth_headers).status_code == 404


def test_a_file_lost_from_disk_is_said_and_can_be_deleted(
    draft,  # noqa: F811
    upload,
    download,
    client,
    auth_headers,
    folder,
):
    file_id = upload(draft()["id"])["id"]
    on_disk(folder)[0].unlink()
    assert download(file_id).status_code == 404
    assert client.delete(f"{FILES}/{file_id}", headers=auth_headers).status_code == 204


def test_a_correction_keeps_the_files_and_each_order_deletes_its_own(
    approved,  # noqa: F811
    call,  # noqa: F811
    upload,
    download,
    client,
    auth_headers,
    folder,
):
    old = approved()["id"]
    first, second = upload(old, "1.pdf", tipo="factura"), upload(old, "2.pdf")
    new = call("POST", f"/{old}/corregir", 201, reason="Me equivoqué", lines=[line(MOUSE)])["id"]
    copies = call("GET", f"/{new}/adjuntos")
    of_file = ("nombre_archivo", "mime_type", "tamano_bytes", "tipo", "subido_por_nombre", "created_at")
    assert [[c[k] for k in of_file] for c in copies] == [[c[k] for k in of_file] for c in (second, first)]
    assert not {c["id"] for c in copies} & {first["id"], second["id"]}
    assert len(on_disk(folder)) == 2  # the same files, not copied
    client.delete(f"{FILES}/{copies[1]['id']}", headers=auth_headers)
    assert download(first["id"]).content == PDF  # the other order still has it
    client.delete(f"{FILES}/{first['id']}", headers=auth_headers)
    assert len(on_disk(folder)) == 1


def test_two_orders_deleting_the_same_file_wait_for_each_other(
    approved,  # noqa: F811
    call,  # noqa: F811
    upload,
    client,
    auth_headers,
    engine,  # noqa: F811
):
    """Otherwise each one sees the other's row, and nobody deletes the file."""
    old = approved()["id"]
    file_id = upload(old)["id"]
    call("POST", f"/{old}/corregir", 201, reason="Me equivoqué")
    asked: list[str] = []

    def note(_conn, _cursor, statement, *_rest):
        asked.append(" ".join(statement.split()))

    event.listen(engine, "before_cursor_execute", note)
    try:
        client.delete(f"{FILES}/{file_id}", headers=auth_headers)
    finally:
        event.remove(engine, "before_cursor_execute", note)
    turn = next(i for i, q in enumerate(asked) if "supplier_order_attachments.path =" in q and q.endswith("FOR UPDATE"))
    assert "ORDER BY supplier_order_attachments.id" in asked[turn]
    assert turn < next(i for i, q in enumerate(asked) if q.startswith("DELETE FROM supplier_order_attachments"))


def test_todays_files_are_apart(draft, upload, db):  # noqa: F811
    upload(draft()["id"])
    assert db.query(CompraAdjunto).count() == 0
