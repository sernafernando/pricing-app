"""`fetch_shipment_labels_zpl` asks ML for several shipments in one call and keeps every .txt of the ZIP ML answers
with; `fetch_shipment_label_zpl` (one shipment, Envíos Flex) is the same call with one id."""

import asyncio
import io
import zipfile

from app.services import ml_webhook_service


class _Respuesta:
    def __init__(self, contenido: bytes):
        self.content = contenido
        self.headers = {"content-type": "application/zip"}
        self.status_code = 200
        self.text = ""


def _cliente(pedidos: list, contenido: bytes):
    class _Cliente:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, params):
            pedidos.append(params["resource"])
            return _Respuesta(contenido)

    return _Cliente


def _zip(*archivos: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for i, texto in enumerate(archivos):
            zf.writestr(f"Etiqueta {i}.txt", texto)
    return buf.getvalue()


def test_varios_envios_en_una_llamada_y_todos_los_txt(monkeypatch):
    pedidos: list = []
    monkeypatch.setattr(ml_webhook_service.httpx, "AsyncClient", _cliente(pedidos, _zip("^XA uno ^XZ", "^XA dos ^XZ")))
    res = asyncio.run(ml_webhook_service.fetch_shipment_labels_zpl(["11", "22"]))
    assert pedidos == ["/shipment_labels?shipment_ids=11,22&response_type=zpl2"]
    assert res["ok"] and "uno" in res["zpl"] and "dos" in res["zpl"]


def test_un_envio_sigue_igual(monkeypatch):
    pedidos: list = []
    monkeypatch.setattr(ml_webhook_service.httpx, "AsyncClient", _cliente(pedidos, _zip("^XA solo ^XZ")))
    res = asyncio.run(ml_webhook_service.fetch_shipment_label_zpl("33"))
    assert pedidos == ["/shipment_labels?shipment_ids=33&response_type=zpl2"]
    assert res == {"ok": True, "zpl": "^XA solo ^XZ"}
