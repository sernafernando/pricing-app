# ruff: noqa: F811 - the fixtures imported from the neighbour test module are taken as parameters
"""The stored ML PDF of the Flex comercial labels (handoffs/etiquetas-flex-comercial-pdf-tarea.md): one PDF per print
batch (an Etiquetas ML print or a ZIP uploaded to Envíos Flex), business addresses only, fetched by the worker with
retries, downloadable from the Historial de impresiones."""

import io
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from pypdf import PdfReader, PdfWriter
from sqlalchemy.orm import Session

from app.models.etiqueta_pdf import EtiquetaPdf
from app.models.ml_orders_ops import MlShipmentOps
from app.models.preparacion_impresion import PreparacionImpresion
from app.services.preparacion_etiquetas import pdf_comerciales
from tests.routers.test_preparacion_etiquetas_ml_router_postgres import (  # noqa: F401 - fixtures
    TODOS,
    URL,
    _envio,
    _fetch_ok,
    _zpl,
    config,
    hacer_cliente,
    pedido,
    pgdb,
)

pytestmark = pytest.mark.postgres

IMPRIMIR = f"{URL}/imprimir"
HISTORIAL = f"{URL}/impresiones"
PDFS = f"{URL}/pdfs"
FETCH_ZPL = "app.services.ml_webhook_service.fetch_shipment_labels_zpl"


def _pdf(paginas: int) -> bytes:
    writer = PdfWriter()
    for _ in range(paginas):
        writer.add_blank_page(width=288, height=432)
    salida = io.BytesIO()
    writer.write(salida)
    return salida.getvalue()


class _MLPdf:
    """ML's /shipment_labels?response_type=pdf stand-in: one page per shipment, or the error ML gives for the call."""

    def __init__(self, rechaza=(), falla=False):
        self.llamadas = []
        self.rechaza = set(rechaza)
        self.falla = falla

    def __call__(self, ids):
        self.llamadas.append(list(ids))
        if self.falla:
            return {"ok": False, "error": "Error del servidor de ML", "code": "ML_SERVER_ERROR"}
        if self.rechaza & set(ids):
            return {"ok": False, "error": "No se puede imprimir", "code": "NOT_PRINTABLE_STATUS"}
        return {"ok": True, "pdf": _pdf(len(ids))}


@pytest.fixture()
def pdfdb(pgdb, tmp_path):
    # `etiquetas_pdf` comes with the print tables (`_crear_tablas_impresion`); the files go to a scratch folder.
    with patch.object(pdf_comerciales.settings, "ETIQUETAS_PDF_DIR", str(tmp_path)):
        yield pgdb


def _comercial(pgdb, shipment_id, logistic="self_service", domicilio="business"):
    _envio(pgdb, shipment_id, logistic, [("X", 1)])
    pgdb.flush()
    pgdb.get(MlShipmentOps, shipment_id).receiver_address = {"delivery_preference": domicilio}


@pytest.fixture()
def flex(pdfdb, config):
    _comercial(pdfdb, 301)
    _comercial(pdfdb, 302, domicilio="residential")
    _comercial(pdfdb, 303)
    _comercial(pdfdb, 304, domicilio=None)
    _comercial(pdfdb, 305, logistic="cross_docking")  # colecta, business: not Flex
    pdfdb.commit()


def _imprimir(c, body):
    with patch(FETCH_ZPL, _fetch_ok):
        resp = c.post(IMPRIMIR, json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _pdfs(db):
    db.expire_all()
    return db.query(EtiquetaPdf).order_by(EtiquetaPdf.created_at, EtiquetaPdf.id).all()


@contextmanager
def _sesiones(db: Session):
    yield db


def _procesar(db, ml, ahora=None):
    return pdf_comerciales.procesar(lambda: _sesiones(db), ml, ahora or datetime.now(timezone.utc))


# ── S1: only the comercial Flex shipments of a print batch, one PDF per batch ───


def test_la_impresion_encola_un_pdf_solo_con_las_comerciales(hacer_cliente, flex, pdfdb):
    body = _imprimir(hacer_cliente(), pedido(["301", "302", "303", "304"]))
    assert body["impresos"] == ["301", "302", "303", "304"]
    [pdf] = _pdfs(pdfdb)
    assert (pdf.impresion_id, pdf.shipment_ids, pdf.estado) == (
        uuid.UUID(body["impresion_id"]),
        ["301", "303"],
        "pendiente",
    )
    assert pdf.usuario_id == 7 and pdf.upload_batch_id is None


def test_una_impresion_sin_comerciales_no_encola_nada(hacer_cliente, flex, pdfdb):
    _imprimir(hacer_cliente(), pedido(["302", "304"]))
    assert _pdfs(pdfdb) == []


def test_la_colecta_comercial_no_es_flex(hacer_cliente, flex, pdfdb):
    _imprimir(hacer_cliente(), pedido(["305"], tipo="colecta"))
    assert _pdfs(pdfdb) == []


def test_si_encolar_falla_la_impresion_igual_sale(hacer_cliente, flex, pdfdb):
    with patch.object(pdf_comerciales, "comerciales", side_effect=RuntimeError("boom")):
        body = _imprimir(hacer_cliente(), pedido(["301"]))
    assert body["impresos"] == ["301"] and body["zpl"]
    assert _pdfs(pdfdb) == []
    assert pdfdb.query(PreparacionImpresion).count() == 1


def test_la_reimpresion_reusa_el_pdf_guardado(hacer_cliente, flex, pdfdb):
    c = hacer_cliente()
    _imprimir(c, pedido(["301", "303"]))
    _imprimir(c, pedido(["301"], reimpresion=True))
    original, reimpresion = _pdfs(pdfdb)
    assert (reimpresion.reusa_id, reimpresion.estado, reimpresion.shipment_ids) == (original.id, "reusa", ["301"])
    ml = _MLPdf()
    _procesar(pdfdb, ml)
    assert ml.llamadas == [["301", "303"]]  # fetched once, for the original only


def test_la_subida_de_un_zip_encola_un_pdf_con_sus_comerciales(hacer_cliente, flex, pdfdb):
    zpl = "".join(_zpl(i) for i in ("301", "302", "303")).encode()
    archivo = {"file": ("Etiqueta MercadoEnvios-1.txt", io.BytesIO(zpl), "text/plain")}
    with patch("app.api.endpoints.etiquetas_upload.enriquecer_etiquetas_sync"):
        resp = hacer_cliente().post("/api/etiquetas-envio/upload", files=archivo)
    assert resp.status_code == 200, resp.text
    [pdf] = _pdfs(pdfdb)
    assert (pdf.upload_batch_id, pdf.impresion_id) == (uuid.UUID(resp.json()["upload_batch_id"]), None)
    assert (pdf.shipment_ids, pdf.usuario_id, pdf.nombre_archivo) == (["301", "303"], 7, "Etiqueta MercadoEnvios-1.txt")


def test_un_zip_ya_impreso_desde_etiquetas_ml_reusa_ese_pdf(hacer_cliente, flex, pdfdb):
    c = hacer_cliente()
    _imprimir(c, pedido(["301", "303"]))
    zpl = "".join(_zpl(i) for i in ("301", "303")).encode()
    with patch("app.api.endpoints.etiquetas_upload.enriquecer_etiquetas_sync"):
        c.post("/api/etiquetas-envio/upload", files={"file": ("e.txt", io.BytesIO(zpl), "text/plain")})
    original, subida = _pdfs(pdfdb)
    assert subida.reusa_id == original.id


# ── S3: the worker fetches 50 per ML call, merges, retries with backoff ──────


def test_el_worker_pide_de_a_50_y_guarda_un_solo_pdf(pdfdb):
    ids = [str(9000 + i) for i in range(120)]
    pdf = pdf_comerciales.nuevo(pdfdb, ids, usuario_id=7)
    pdfdb.commit()
    ml = _MLPdf()
    assert _procesar(pdfdb, ml) == 1
    assert [len(llamada) for llamada in ml.llamadas] == [50, 50, 20]
    [listo] = _pdfs(pdfdb)
    assert (listo.id, listo.estado, listo.faltantes, listo.error) == (pdf.id, "listo", [], None)
    assert len(PdfReader(pdf_comerciales.ruta_de(listo)).pages) == 120


def test_un_envio_que_ml_rechaza_reintenta_y_al_final_queda_como_faltante(pdfdb):
    pdf_comerciales.nuevo(pdfdb, ["1", "2", "3"], usuario_id=7)
    pdfdb.commit()
    ml = _MLPdf(rechaza={"2"})
    ahora = datetime.now(timezone.utc)
    _procesar(pdfdb, ml, ahora)
    # The whole call fails, then one by one: 1 and 3 render, 2 does not.
    assert ml.llamadas == [["1", "2", "3"], ["1"], ["2"], ["3"]]
    [pdf] = _pdfs(pdfdb)
    assert (pdf.estado, pdf.intentos) == ("pendiente", 1)
    for intento in range(2, pdf_comerciales.MAX_INTENTOS + 1):
        ahora += timedelta(hours=2)
        _procesar(pdfdb, ml, ahora)
    [pdf] = _pdfs(pdfdb)
    assert (pdf.estado, pdf.faltantes) == ("listo", ["2"])
    assert len(PdfReader(pdf_comerciales.ruta_de(pdf)).pages) == 2


def test_si_ml_falla_queda_pendiente_con_backoff_y_despues_fallo(pdfdb):
    pdf_comerciales.nuevo(pdfdb, ["1"], usuario_id=7)
    pdfdb.commit()
    ml = _MLPdf(falla=True)
    ahora = datetime.now(timezone.utc)
    _procesar(pdfdb, ml, ahora)
    [pdf] = _pdfs(pdfdb)
    assert (pdf.estado, pdf.intentos, pdf.error) == ("pendiente", 1, "Error del servidor de ML")
    assert pdf.proximo_intento_at >= ahora + timedelta(seconds=pdf_comerciales.ESPERA_BASE_SEGUNDOS)
    # Not due yet: nothing is fetched.
    _procesar(pdfdb, ml, ahora + timedelta(seconds=5))
    assert len(ml.llamadas) == 1
    for _ in range(2, pdf_comerciales.MAX_INTENTOS + 1):
        ahora += timedelta(hours=2)
        _procesar(pdfdb, ml, ahora)
    [pdf] = _pdfs(pdfdb)
    assert (pdf.estado, pdf.intentos, pdf.path_archivo) == ("fallo", pdf_comerciales.MAX_INTENTOS, None)


def test_una_excepcion_de_red_tambien_reintenta(pdfdb):
    pdf_comerciales.nuevo(pdfdb, ["1"], usuario_id=7)
    pdfdb.commit()

    def explota(ids):
        raise ConnectionError("sin red")

    _procesar(pdfdb, explota)
    [pdf] = _pdfs(pdfdb)
    assert (pdf.estado, pdf.intentos) == ("pendiente", 1)
    assert "sin red" in pdf.error


# ── S2: in the historial, download with the historial's permission ──────────


def test_el_historial_muestra_el_estado_del_pdf_y_se_descarga(hacer_cliente, flex, pdfdb):
    c = hacer_cliente()
    body = _imprimir(c, pedido(["301", "303"]))
    _imprimir(c, pedido(["302"]))
    fila = {i["id"]: i for i in c.get(HISTORIAL).json()}
    pdf = fila[body["impresion_id"]]["pdf"]
    assert (pdf["estado"], pdf["cantidad"]) == ("pendiente", 2)
    assert [i["pdf"] for i in fila.values() if i["id"] != body["impresion_id"]] == [None]
    assert c.get(f"{PDFS}/{pdf['id']}/archivo").status_code == 409  # not fetched yet

    _procesar(pdfdb, _MLPdf())
    pdf = {i["id"]: i for i in c.get(HISTORIAL).json()}[body["impresion_id"]]["pdf"]
    assert pdf["estado"] == "listo"
    archivo = c.get(f"{PDFS}/{pdf['id']}/archivo")
    assert archivo.status_code == 200
    assert archivo.headers["content-type"] == "application/pdf"
    assert len(PdfReader(io.BytesIO(archivo.content)).pages) == 2


def test_la_reimpresion_descarga_el_pdf_original(hacer_cliente, flex, pdfdb):
    c = hacer_cliente()
    _imprimir(c, pedido(["301", "303"]))
    re = _imprimir(c, pedido(["303"], reimpresion=True))
    _procesar(pdfdb, _MLPdf())
    pdf = {i["id"]: i for i in c.get(HISTORIAL).json()}[re["impresion_id"]]["pdf"]
    assert (pdf["estado"], pdf["cantidad"]) == ("listo", 1)
    assert len(PdfReader(io.BytesIO(c.get(f"{PDFS}/{pdf['id']}/archivo").content)).pages) == 2


def test_un_pdf_que_fallo_se_ve_en_el_historial(hacer_cliente, flex, pdfdb):
    c = hacer_cliente()
    body = _imprimir(c, pedido(["301"]))
    ahora = datetime.now(timezone.utc)
    for _ in range(pdf_comerciales.MAX_INTENTOS):
        _procesar(pdfdb, _MLPdf(falla=True), ahora)
        ahora += timedelta(hours=2)
    pdf = {i["id"]: i for i in c.get(HISTORIAL).json()}[body["impresion_id"]]["pdf"]
    assert (pdf["estado"], pdf["error"]) == ("fallo", "Error del servidor de ML")


def test_las_subidas_de_zip_se_listan_aparte(hacer_cliente, flex, pdfdb):
    c = hacer_cliente()
    zpl = "".join(_zpl(i) for i in ("301", "302")).encode()
    with patch("app.api.endpoints.etiquetas_upload.enriquecer_etiquetas_sync"):
        c.post(
            "/api/etiquetas-envio/upload",
            files={"file": ("Etiqueta MercadoEnvios-2.zip.txt", io.BytesIO(zpl), "text/plain")},
        )
    _imprimir(c, pedido(["303"]))
    [subida] = c.get(PDFS).json()
    assert (subida["nombre_archivo"], subida["cantidad"], subida["estado"]) == (
        "Etiqueta MercadoEnvios-2.zip.txt",
        1,
        "pendiente",
    )
    assert subida["usuario"]["id"] == 7


def test_sin_el_permiso_del_historial_no_se_ve_ni_se_descarga(hacer_cliente, flex, pdfdb):
    _imprimir(hacer_cliente(), pedido(["301"]))
    _procesar(pdfdb, _MLPdf())
    [pdf] = _pdfs(pdfdb)
    sin = hacer_cliente(TODOS - {"preparacion.etiquetas_ml"})
    assert sin.get(f"{PDFS}/{pdf.id}/archivo").status_code == 403
    assert sin.get(PDFS).status_code == 403
    assert hacer_cliente().get(f"{PDFS}/{uuid.uuid4()}/archivo").status_code == 404


def test_con_ml_caido_no_pide_envio_por_envio(pdfdb):
    pdf_comerciales.nuevo(pdfdb, ["1", "2", "3"], usuario_id=7)
    pdfdb.commit()
    ml = _MLPdf(falla=True)
    _procesar(pdfdb, ml)
    # A server error is not a refused shipment: the call is not retried one by one, the backoff waits for ML.
    assert ml.llamadas == [["1", "2", "3"]]
    [pdf] = _pdfs(pdfdb)
    assert (pdf.estado, pdf.intentos) == ("pendiente", 1)


def test_un_pdf_corrupto_de_ml_reintenta_y_termina_en_fallo(pdfdb):
    pdf_comerciales.nuevo(pdfdb, ["1"], usuario_id=7)
    pdf_comerciales.nuevo(pdfdb, ["2"], usuario_id=7)
    pdfdb.commit()

    def corrupto(ids):
        return {"ok": True, "pdf": b"%PDF-1.6 truncado"}

    ahora = datetime.now(timezone.utc)
    # The pass goes on to the next row: one broken PDF never stops it.
    assert _procesar(pdfdb, corrupto, ahora) == 2
    for pdf in _pdfs(pdfdb):
        assert (pdf.estado, pdf.intentos, pdf.path_archivo) == ("pendiente", 1, None)
        assert pdf.error
    for _ in range(2, pdf_comerciales.MAX_INTENTOS + 1):
        ahora += timedelta(hours=2)
        _procesar(pdfdb, corrupto, ahora)
    assert [p.estado for p in _pdfs(pdfdb)] == ["fallo", "fallo"]


def test_la_pasada_corta_cuando_vence_el_deadline(pdfdb):
    pdf_comerciales.nuevo(pdfdb, ["1"], usuario_id=7)
    pdf_comerciales.nuevo(pdfdb, ["2"], usuario_id=7)
    pdfdb.commit()
    ahora = datetime.now(timezone.utc)
    ml = _MLPdf()
    vencido = ahora - timedelta(seconds=1)
    assert pdf_comerciales.procesar(lambda: _sesiones(pdfdb), ml, ahora, deadline=vencido) == 0
    assert ml.llamadas == [] and [p.estado for p in _pdfs(pdfdb)] == ["pendiente", "pendiente"]
    assert pdf_comerciales.procesar(lambda: _sesiones(pdfdb), ml, ahora, deadline=ahora + timedelta(minutes=1)) == 2


def test_no_reusa_un_pdf_al_que_le_falta_esa_etiqueta(pdfdb):
    original = pdf_comerciales.nuevo(pdfdb, ["1", "2"], usuario_id=7)
    original.estado, original.faltantes = "listo", ["2"]
    pdfdb.flush()
    _comercial(pdfdb, 1)
    _comercial(pdfdb, 2)
    pdfdb.commit()
    sin_la_2 = pdf_comerciales.encolar(pdfdb, ["2"], usuario_id=7)
    con_la_1 = pdf_comerciales.encolar(pdfdb, ["1"], usuario_id=7)
    assert (sin_la_2.estado, sin_la_2.reusa_id) == ("pendiente", None)
    assert (con_la_1.estado, con_la_1.reusa_id) == ("reusa", original.id)


def test_si_cerrar_falla_la_pasada_sigue_y_al_final_la_fila_queda_en_fallo(pdfdb):
    pdf_comerciales.nuevo(pdfdb, ["1"], usuario_id=7)
    pdf_comerciales.nuevo(pdfdb, ["2"], usuario_id=7)
    pdfdb.commit()
    ahora = datetime.now(timezone.utc)
    with patch.object(pdf_comerciales, "_cerrar", side_effect=RuntimeError("db caída")):
        assert _procesar(pdfdb, _MLPdf(), ahora) == 2
        for _ in range(2, pdf_comerciales.MAX_INTENTOS + 1):
            ahora += pdf_comerciales.LEASE + timedelta(minutes=1)
            pdfdb.rollback()
            _procesar(pdfdb, _MLPdf(), ahora)
    # The claim after the last attempt closes it: a row that never closes still ends visible as failed.
    pdfdb.rollback()
    _procesar(pdfdb, _MLPdf(), ahora + pdf_comerciales.LEASE + timedelta(minutes=1))
    assert [(p.estado, p.intentos) for p in _pdfs(pdfdb)] == [("fallo", pdf_comerciales.MAX_INTENTOS)] * 2


def test_si_el_original_falla_la_reimpresion_pide_el_suyo(hacer_cliente, flex, pdfdb):
    c = hacer_cliente()
    _imprimir(c, pedido(["301", "303"]))
    _imprimir(c, pedido(["301"], reimpresion=True))
    ahora = datetime.now(timezone.utc)
    for _ in range(pdf_comerciales.MAX_INTENTOS):
        _procesar(pdfdb, _MLPdf(falla=True), ahora)
        ahora += timedelta(hours=2)
    original, reimpresion = _pdfs(pdfdb)
    assert original.estado == "fallo"
    # Freed and due at once: the same pass already tried it, with ML still down.
    assert (reimpresion.estado, reimpresion.reusa_id, reimpresion.intentos) == ("pendiente", None, 1)
    ml = _MLPdf()
    _procesar(pdfdb, ml, ahora)
    assert ml.llamadas == [["301"]]
    assert _pdfs(pdfdb)[1].estado == "listo"
