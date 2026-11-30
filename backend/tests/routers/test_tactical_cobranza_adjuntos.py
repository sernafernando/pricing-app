"""Router `/api/tacticals/{id}/cobranza/adjuntos` (L46, owner 2026-11-25: "en la parte de cobranza de sell in, hay que
agregar la opción de poder subir la NC ya sea en imagen o pdf ... Directamente en todos los modos un campo para subir
documentos y listo"): upload several images or PDFs, list, open and delete them, with the permission that edits the
collection (`<tipo>.gestionar`). Types are told by content; refused files store nothing."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.config import settings
from app.models.producto import ProductoERP
from app.models.tactical import TacticalCobranzaAdjunto
from tests.routers._pg_app import engine  # noqa: F401 - the fixture, by name
from tests.routers.test_tacticals import BASE, _body, _message
from tests.services._aprobacion import aprobar_siempre  # noqa: F401 - the fixture, by name

pytestmark = [pytest.mark.postgres, pytest.mark.usefixtures("aprobar_siempre")]

PDF = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 24
HTML = b"<!doctype html><script>alert(1)</script>"


@pytest.fixture()
def lector(db, rol_admin, admin_auth_headers, grant_permiso):
    """A sell out manager (the collection box works the same on both kinds)."""
    db.add(ProductoERP(item_id=4512, codigo="SW-8", descripcion="Switch", marca="TP-LINK", categoria="Switches"))
    db.flush()
    grant_permiso(rol_admin, "sell_out.ver")
    grant_permiso(rol_admin, "sell_out.gestionar")
    return admin_auth_headers


@pytest.fixture()
def tactical_id(client, lector) -> int:
    resp = client.post(BASE, json=_body(), headers=lector)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


@pytest.fixture(autouse=True)
def carpeta(tmp_path, monkeypatch) -> Path:
    monkeypatch.setattr(settings, "TACTICALS_UPLOADS_DIR", str(tmp_path / "tacticals"))
    return tmp_path / "tacticals"


def _url(tid: int, adjunto_id: int | None = None) -> str:
    base = f"{BASE}/{tid}/cobranza/adjuntos"
    return base if adjunto_id is None else f"{base}/{adjunto_id}"


def _subir(client, tid, headers, *archivos):
    return client.post(_url(tid), files=[("archivos", a) for a in archivos], headers=headers)


def _archivos(carpeta: Path) -> list[Path]:
    return sorted(p for p in carpeta.rglob("*") if p.is_file()) if carpeta.exists() else []


def test_upload_list_open_and_delete(client, tactical_id, lector, carpeta, db) -> None:
    resp = _subir(
        client,
        tactical_id,
        lector,
        ("NC 0001-123.pdf", PDF, "application/pdf"),
        ("foto.png", PNG, "image/png"),
        ("scan.jpg", JPEG, "image/jpeg"),
        ("captura.webp", WEBP, "image/webp"),
    )

    assert resp.status_code == 201, resp.text
    subidos = resp.json()
    assert [(a["nombre_archivo"], a["mime_type"], a["tamano_bytes"]) for a in subidos] == [
        ("NC 0001-123.pdf", "application/pdf", len(PDF)),
        ("foto.png", "image/png", len(PNG)),
        ("scan.jpg", "image/jpeg", len(JPEG)),
        ("captura.webp", "image/webp", len(WEBP)),
    ]
    assert all(a["tactical_id"] == tactical_id and a["subido_por_id"] is not None for a in subidos)
    # On disk under the tactical's folder with a server-made name: the uploaded name never reaches the path.
    en_disco = _archivos(carpeta)
    assert [p.parent.name for p in en_disco] == [str(tactical_id)] * 4
    assert sorted(p.suffix for p in en_disco) == [".jpg", ".pdf", ".png", ".webp"]
    assert not any("NC" in p.name for p in en_disco)

    listado = client.get(_url(tactical_id), headers=lector)
    assert listado.status_code == 200
    assert [a["id"] for a in listado.json()] == [a["id"] for a in subidos]

    pdf = client.get(_url(tactical_id, subidos[0]["id"]), headers=lector)
    assert pdf.status_code == 200
    assert pdf.content == PDF
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.headers["x-content-type-options"] == "nosniff"
    assert pdf.headers["content-disposition"].startswith("inline;")
    descarga = client.get(_url(tactical_id, subidos[1]["id"]), params={"descargar": "true"}, headers=lector)
    assert descarga.headers["content-disposition"] == 'attachment; filename="foto.png"'

    borrado = client.delete(_url(tactical_id, subidos[0]["id"]), headers=lector)
    assert (borrado.status_code, borrado.content) == (204, b"")
    assert [a["id"] for a in client.get(_url(tactical_id), headers=lector).json()] == [a["id"] for a in subidos[1:]]
    assert len(_archivos(carpeta)) == 3
    assert client.get(_url(tactical_id, subidos[0]["id"]), headers=lector).status_code == 404
    assert client.delete(_url(tactical_id, subidos[0]["id"]), headers=lector).status_code == 404


def test_one_file_per_request_two_8_mb_files_each_upload(client, tactical_id, lector, carpeta) -> None:
    """The screen sends one file per request (nginx caps a whole request at 15 MB): two 8 MB PDFs in two requests are
    both stored, and the list has them in upload order."""
    ocho_mb = PDF + b"0" * (8 * 1024 * 1024 - len(PDF))

    primero = _subir(client, tactical_id, lector, ("nc-1.pdf", ocho_mb, "application/pdf"))
    segundo = _subir(client, tactical_id, lector, ("nc-2.pdf", ocho_mb, "application/pdf"))

    assert (primero.status_code, segundo.status_code) == (201, 201), (primero.text, segundo.text)
    assert [len(primero.json()), len(segundo.json())] == [1, 1]
    listado = client.get(_url(tactical_id), headers=lector).json()
    assert [(a["nombre_archivo"], a["tamano_bytes"]) for a in listado] == [
        ("nc-1.pdf", 8 * 1024 * 1024),
        ("nc-2.pdf", 8 * 1024 * 1024),
    ]
    assert len(_archivos(carpeta)) == 2


def test_documents_go_with_every_medium_and_stay_after_undoing_the_collection(client, tactical_id, lector) -> None:
    """Before the collection is saved, with any medium, and after Deshacer cobro: the documents are the tactical's."""
    assert _subir(client, tactical_id, lector, ("nc.pdf", PDF, "application/pdf")).status_code == 201
    for medio in ("nota_credito", "fondo_distribuidor", "otro", None):
        cobro = {"fecha_cobro": "2026-11-25", "medio": medio}
        assert client.put(f"{BASE}/{tactical_id}/cobranza", json=cobro, headers=lector).status_code == 200
    assert client.delete(f"{BASE}/{tactical_id}/cobranza", headers=lector).status_code == 200

    assert len(client.get(_url(tactical_id), headers=lector).json()) == 1


@pytest.mark.parametrize(
    ("archivo", "mensaje"),
    [
        (("nc.pdf", HTML, "application/pdf"), "«nc.pdf» no es una imagen (JPG, PNG, WebP) ni un PDF"),
        (("nc.html", HTML, "text/html"), "«nc.html» no es una imagen (JPG, PNG, WebP) ni un PDF"),
        (("nc.svg", b'<svg xmlns="http://www.w3.org/2000/svg"/>', "image/svg+xml"), "no es una imagen"),
        (("planilla.xlsx", b"PK\x03\x04" + b"\x00" * 30, "application/vnd.ms-excel"), "no es una imagen"),
        (("vacio.pdf", b"", "application/pdf"), "«vacio.pdf» está vacío"),
    ],
)
def test_a_refused_file_is_a_422_and_nothing_of_that_upload_is_stored(
    client, tactical_id, lector, carpeta, db, archivo, mensaje
) -> None:
    resp = _subir(client, tactical_id, lector, ("bueno.pdf", PDF, "application/pdf"), archivo)

    assert resp.status_code == 422, resp.text
    assert mensaje in _message(resp)
    assert client.get(_url(tactical_id), headers=lector).json() == []
    assert _archivos(carpeta) == []


def test_a_file_over_the_size_limit_is_a_422(client, tactical_id, lector, carpeta, monkeypatch) -> None:
    monkeypatch.setattr(settings, "TACTICALS_MAX_FILE_SIZE_MB", 1)
    grande = PDF + b"0" * (1024 * 1024)

    resp = _subir(client, tactical_id, lector, ("grande.pdf", grande, "application/pdf"))

    assert resp.status_code == 422
    assert _message(resp) == "«grande.pdf» pesa más de 1 MB"
    assert _archivos(carpeta) == []


def test_more_than_ten_files_at_once_is_a_422(client, tactical_id, lector) -> None:
    resp = _subir(client, tactical_id, lector, *[(f"{i}.pdf", PDF, "application/pdf") for i in range(11)])

    assert resp.status_code == 422
    assert _message(resp) == "Se suben hasta 10 archivos a la vez"


def test_a_path_in_the_name_is_dropped(client, tactical_id, lector, carpeta) -> None:
    resp = _subir(client, tactical_id, lector, ("../../etc/passwd.pdf", PDF, "application/pdf"))

    assert resp.status_code == 201, resp.text
    assert resp.json()[0]["nombre_archivo"] == "passwd.pdf"
    assert [p.parent for p in _archivos(carpeta)] == [carpeta / str(tactical_id)]


def test_a_stored_path_outside_the_folder_is_never_served(client, tactical_id, lector, db, tmp_path) -> None:
    afuera = tmp_path / "secreto.pdf"
    afuera.write_bytes(PDF)
    adjunto = TacticalCobranzaAdjunto(
        tactical_id=tactical_id,
        nombre_archivo="x.pdf",
        path_archivo="../secreto.pdf",
        mime_type="application/pdf",
        tamano_bytes=len(PDF),
    )
    db.add(adjunto)
    db.commit()

    assert client.get(_url(tactical_id, adjunto.id), headers=lector).status_code == 404
    assert client.delete(_url(tactical_id, adjunto.id), headers=lector).status_code == 204
    assert afuera.exists()


def test_another_tacticals_document_is_a_404(client, tactical_id, lector) -> None:
    otro = client.post(BASE, json=_body(nombre="Otro tactical"), headers=lector)
    assert otro.status_code == 201, otro.text
    subido = _subir(client, tactical_id, lector, ("nc.pdf", PDF, "application/pdf")).json()[0]

    otro_id = otro.json()["id"]
    assert client.get(_url(otro_id, subido["id"]), headers=lector).status_code == 404
    assert client.delete(_url(otro_id, subido["id"]), headers=lector).status_code == 404
    assert len(client.get(_url(tactical_id), headers=lector).json()) == 1


def test_every_action_needs_the_edit_permission(client, tactical_id, lector, rol_admin, db) -> None:
    from app.models.permiso import Permiso, RolPermisoBase

    subido = _subir(client, tactical_id, lector, ("nc.pdf", PDF, "application/pdf")).json()[0]
    gestionar = db.query(Permiso).filter(Permiso.codigo == "sell_out.gestionar").one()
    db.query(RolPermisoBase).filter(RolPermisoBase.rol_id == rol_admin.id,
                                    RolPermisoBase.permiso_id == gestionar.id).delete()  # fmt: skip
    db.commit()

    assert _subir(client, tactical_id, lector, ("nc.pdf", PDF, "application/pdf")).status_code == 403
    assert client.get(_url(tactical_id), headers=lector).status_code == 403
    assert client.get(_url(tactical_id, subido["id"]), headers=lector).status_code == 403
    assert client.delete(_url(tactical_id, subido["id"]), headers=lector).status_code == 403
    assert _subir(client, 999, lector, ("nc.pdf", PDF, "application/pdf")).status_code == 404


def test_without_a_token_it_is_a_401(client, tactical_id) -> None:
    assert client.get(_url(tactical_id)).status_code == 401
