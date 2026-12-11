"""The manual ZPL uploads of Envíos Flex and Checkeo Colecta keep working now that their QR loop is the shared
`registrar_zpl_flex` / `registrar_zpl_colecta` the Preparación print also uses."""

import io
from unittest.mock import patch

import pytest

from app.models.etiqueta_colecta import EtiquetaColecta
from app.models.etiqueta_envio import EtiquetaEnvio
from tests.routers._etiquetas_ml_pg import cliente, pg_session

pytestmark = pytest.mark.postgres

ZPL = "".join(
    f'^XA^FDLA,{{"id":"{i}","t":"lm","sender_id":1,"hash_code":"h{i}"}}^FS^XZ\n' for i in ("501", "502")
).encode()


@pytest.fixture()
def pgdb():
    with patch("app.api.endpoints.etiquetas_upload.enriquecer_etiquetas_sync"):
        with pg_session("etq_upload") as session:
            yield session


@pytest.fixture()
def client(pgdb):
    return cliente(pgdb, {"envios_flex.subir_etiquetas"})


def _archivo():
    return {"file": ("Etiqueta de envio.txt", io.BytesIO(ZPL), "text/plain")}


def test_upload_flex_registra_y_no_duplica(client, pgdb):
    r = client.post("/api/etiquetas-envio/upload", files=_archivo())
    assert r.status_code == 200, r.text
    assert (r.json()["total"], r.json()["nuevas"], r.json()["duplicadas"]) == (2, 2, 0)
    assert r.json()["upload_batch_id"] is not None
    again = client.post("/api/etiquetas-envio/upload", files=_archivo()).json()
    assert (again["nuevas"], again["duplicadas"], again["upload_batch_id"]) == (0, 2, None)
    assert {e.shipping_id for e in pgdb.query(EtiquetaEnvio)} == {"501", "502"}


def test_upload_flex_sin_qr_es_400(client):
    sin_qr = {"file": ("x.txt", io.BytesIO(b"^XA^XZ"), "text/plain")}
    assert client.post("/api/etiquetas-envio/upload", files=sin_qr).status_code == 400


def test_upload_colecta_registra_un_lote_y_no_duplica(client, pgdb):
    files = [("files", ("Etiqueta de envio.txt", io.BytesIO(ZPL), "text/plain"))]
    r = client.post("/api/etiquetas-colecta/upload", files=files)
    assert r.status_code == 200, r.text
    assert (r.json()["nuevas"], r.json()["duplicadas"]) == (2, 0)
    assert len({e.upload_batch_id for e in pgdb.query(EtiquetaColecta)}) == 1
    files = [("files", ("Etiqueta de envio.txt", io.BytesIO(ZPL), "text/plain"))]
    assert client.post("/api/etiquetas-colecta/upload", files=files).json()["duplicadas"] == 2
