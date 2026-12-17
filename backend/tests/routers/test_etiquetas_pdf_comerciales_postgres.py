# ruff: noqa: F811 - the fixtures imported from the neighbour test module are taken as parameters
"""Envíos Flex → "Generar PDF" (handoffs/etiquetas-pdf-solo-elite-tarea.md, owner correction 17/12): the user picks the
mensajería and the address type, and gets ONE ML PDF with the Flex labels of the screen's dates that match both.
Nothing is generated at print or at ZIP upload anymore."""

import io
import uuid
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from pypdf import PdfReader, PdfWriter

from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.etiqueta_pdf import EtiquetaPdf
from app.models.logistica import Logistica
from app.models.ml_orders_ops import MlShipmentOps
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

GENERAR = "/api/etiquetas-envio/pdf"
FETCH_PDF = "app.services.ml_webhook_service.fetch_shipment_labels_pdf"
FETCH_ZPL = "app.services.ml_webhook_service.fetch_shipment_labels_zpl"
VER = {"envios_flex.ver"}
HOY = date(2026, 12, 17)


def _pdf(paginas: int) -> bytes:
    writer = PdfWriter()
    for _ in range(paginas):
        writer.add_blank_page(width=288, height=432)
    salida = io.BytesIO()
    writer.write(salida)
    return salida.getvalue()


class _MLPdf:
    """ML's /shipment_labels?response_type=pdf stand-in: one page per shipment, or the error ML gives for the call."""

    def __init__(self, rechaza=()):
        self.llamadas = []
        self.rechaza = set(rechaza)

    def __call__(self, ids):
        self.llamadas.append(list(ids))
        if self.rechaza & set(ids):
            return {"ok": False, "error": "No se puede imprimir", "code": "NOT_PRINTABLE_STATUS"}
        return {"ok": True, "pdf": _pdf(len(ids))}


@pytest.fixture()
def pdfdb(pgdb, tmp_path):
    with patch.object(pdf_comerciales.settings, "ETIQUETAS_PDF_DIR", str(tmp_path)):
        yield pgdb


def _flex(db, shipment_id, logistica_id, domicilio="business", fecha=HOY, logistic="self_service"):
    _envio(db, shipment_id, logistic, [("X", 1)])
    db.flush()
    db.get(MlShipmentOps, shipment_id).receiver_address = {"delivery_preference": domicilio}
    db.add(EtiquetaEnvio(shipping_id=str(shipment_id), fecha_envio=fecha, logistica_id=logistica_id))


@pytest.fixture()
def envios(pdfdb):
    pdfdb.add_all([Logistica(id=1, nombre="Elite"), Logistica(id=2, nombre="Otra mensajería")])
    pdfdb.flush()
    _flex(pdfdb, 401, 1)  # elite, comercial: in
    _flex(pdfdb, 402, 1)  # elite, comercial: in
    _flex(pdfdb, 403, 1, domicilio="residential")  # elite, particular
    _flex(pdfdb, 404, 2)  # other mensajería, comercial
    _flex(pdfdb, 405, 1, fecha=HOY - timedelta(days=3))  # elite, comercial, outside the dates
    _flex(pdfdb, 406, 1, logistic="cross_docking")  # elite, comercial, not Flex
    pdfdb.commit()


def _generar(c, ml, logistica_id=1, domicilio="comercial", desde=HOY, hasta=HOY):
    body = {"logistica_id": logistica_id, "domicilio": domicilio, "fecha_desde": str(desde), "fecha_hasta": str(hasta)}
    with patch(FETCH_PDF, ml):
        return c.post(GENERAR, json=body)


def _paginas(c, pdf_id) -> int:
    resp = c.get(f"{GENERAR}/{pdf_id}/archivo")
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "application/pdf"
    return len(PdfReader(io.BytesIO(resp.content)).pages)


def test_genera_solo_los_flex_de_esa_mensajeria_y_ese_domicilio(hacer_cliente, envios):
    c, ml = hacer_cliente(VER), _MLPdf()
    resp = _generar(c, ml)
    assert resp.status_code == 200, resp.text
    datos = resp.json()
    assert (datos["generados"], datos["ya_tenian"], datos["fallidos"]) == (2, 0, 0)
    assert ml.llamadas == [["401", "402"]]
    assert _paginas(c, datos["pdf_id"]) == 2


def test_una_comercial_de_otra_mensajeria_no_entra(hacer_cliente, envios):
    c, ml = hacer_cliente(VER), _MLPdf()
    datos = _generar(c, ml, logistica_id=2).json()
    assert datos["generados"] == 1
    assert ml.llamadas == [["404"]]


def test_el_domicilio_elegido_decide(hacer_cliente, envios):
    c, ml = hacer_cliente(VER), _MLPdf()
    datos = _generar(c, ml, domicilio="particular").json()
    assert datos["generados"] == 1
    assert ml.llamadas == [["403"]]


def test_las_que_ya_estan_en_un_pdf_se_saltean(hacer_cliente, envios):
    c = hacer_cliente(VER)
    primero = _generar(c, _MLPdf()).json()["pdf_id"]
    ml = _MLPdf()
    datos = _generar(c, ml).json()
    assert (datos["generados"], datos["ya_tenian"], datos["fallidos"], datos["pdf_id"]) == (0, 2, 0, None)
    assert ml.llamadas == []
    # The earlier PDF is offered again: closing the menu without downloading never loses it.
    assert [(a["id"], a["cantidad"]) for a in datos["anteriores"]] == [(primero, 2)]
    assert _paginas(c, primero) == 2


def test_los_pdf_automaticos_viejos_no_cuentan(hacer_cliente, envios, pdfdb):
    # A row of the removed per-print / per-ZIP PDF holding 401: history, it does not make 401 "already in a PDF".
    pdfdb.add(
        EtiquetaPdf(
            upload_batch_id=uuid.uuid4(), shipment_ids=["401"], estado="listo", path_archivo="x.pdf", faltantes=[]
        )
    )
    pdfdb.commit()
    ml = _MLPdf()
    datos = _generar(hacer_cliente(VER), ml).json()
    assert (datos["generados"], datos["ya_tenian"], datos["anteriores"]) == (2, 0, [])
    assert ml.llamadas == [["401", "402"]]


def test_la_que_ml_rechaza_cuenta_como_fallida(hacer_cliente, envios):
    c = hacer_cliente(VER)
    datos = _generar(c, _MLPdf(rechaza={"402"})).json()
    assert (datos["generados"], datos["ya_tenian"], datos["fallidos"]) == (1, 0, 1)
    assert _paginas(c, datos["pdf_id"]) == 1
    # The rejected one is not "already in a PDF": the next click asks ML for it again.
    ml = _MLPdf()
    assert _generar(c, ml).json()["generados"] == 1
    assert ml.llamadas == [["402"]]


def test_sin_envios_que_coincidan_no_genera_nada(hacer_cliente, envios):
    c, ml = hacer_cliente(VER), _MLPdf()
    datos = _generar(c, ml, desde=HOY + timedelta(days=1), hasta=HOY + timedelta(days=1)).json()
    assert (datos["generados"], datos["ya_tenian"], datos["fallidos"], datos["pdf_id"]) == (0, 0, 0, None)
    assert ml.llamadas == []


def test_una_mensajeria_que_no_existe_es_404(hacer_cliente, envios):
    assert _generar(hacer_cliente(VER), _MLPdf(), logistica_id=99).status_code == 404


def test_sin_el_permiso_de_envios_flex_no_genera_ni_descarga(hacer_cliente, envios):
    c = hacer_cliente(VER)
    pdf_id = _generar(c, _MLPdf()).json()["pdf_id"]
    sin = hacer_cliente(set())
    assert _generar(sin, _MLPdf()).status_code == 403
    assert sin.get(f"{GENERAR}/{pdf_id}/archivo").status_code == 403


def _comerciales_sin_asignar(db):
    for sid in (501, 502):
        _envio(db, sid, "self_service", [("X", 1)])
        db.flush()
        db.get(MlShipmentOps, sid).receiver_address = {"delivery_preference": "business"}
    db.commit()


def test_imprimir_ya_no_genera_pdf(hacer_cliente, pdfdb, config):
    _comerciales_sin_asignar(pdfdb)
    with patch(FETCH_ZPL, _fetch_ok):
        resp = hacer_cliente().post(f"{URL}/imprimir", json=pedido(["501", "502"]))
    assert resp.status_code == 200, resp.text
    assert resp.json()["impresos"] == ["501", "502"]
    assert pdfdb.query(EtiquetaPdf).count() == 0


def test_subir_un_zip_ya_no_genera_pdf(hacer_cliente, pdfdb, config):
    _comerciales_sin_asignar(pdfdb)
    zpl = "".join(_zpl(i) for i in ("501", "502")).encode()
    archivo = {"file": ("Etiqueta MercadoEnvios-1.txt", io.BytesIO(zpl), "text/plain")}
    with patch("app.api.endpoints.etiquetas_upload.enriquecer_etiquetas_sync"):
        resp = hacer_cliente().post("/api/etiquetas-envio/upload", files=archivo)
    assert resp.status_code == 200, resp.text
    assert pdfdb.query(EtiquetaPdf).count() == 0


def test_si_otro_clic_las_guardo_mientras_ml_respondia_no_hace_un_segundo_pdf(hacer_cliente, envios, pdfdb):
    c = hacer_cliente(VER)

    def ml_y_otro_clic(ids):
        # While ML answers this click, another one stores the same labels.
        with patch(FETCH_PDF, _MLPdf()):
            assert (
                hacer_cliente(VER)
                .post(
                    GENERAR,
                    json={
                        "logistica_id": 1,
                        "domicilio": "comercial",
                        "fecha_desde": str(HOY),
                        "fecha_hasta": str(HOY),
                    },
                )
                .json()["generados"]
                == 2
            )
        return {"ok": True, "pdf": _pdf(len(ids))}

    datos = _generar(c, ml_y_otro_clic).json()
    assert (datos["generados"], datos["ya_tenian"], datos["pdf_id"]) == (0, 2, None)
    pdfdb.expire_all()
    assert pdfdb.query(EtiquetaPdf).count() == 1


def test_si_falla_el_commit_no_queda_el_archivo(hacer_cliente, envios, pdfdb, tmp_path):
    with patch.object(pdfdb, "commit", side_effect=RuntimeError("db caída")):
        with pytest.raises(RuntimeError):
            pdf_comerciales.generar(
                pdfdb,
                _MLPdf(),
                logistica_id=1,
                domicilio="comercial",
                desde=HOY,
                hasta=HOY,
                usuario_id=7,
                ahora=datetime.now(timezone.utc),
            )
    assert [p for p in tmp_path.rglob("*.pdf")] == []
