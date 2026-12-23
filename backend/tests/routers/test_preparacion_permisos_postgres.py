"""Preparación / Envíos: each screen that calls a route keeps a real 200 with its permission (security, same class as
#2742; the denials and the caller map are in `test_preparacion_permisos.py`). On Postgres, as production, so a 500
behind the gate can never pass as "allowed". Seeded: one logística, one transporte, one CP and one order. The network
stays out: the ERP syncs, the gbp-parser calls and the text-to-speech are stubbed; sounds go to a temporary folder.
Invented data."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from io import BytesIO

import pytest
from openpyxl import Workbook

from app.api.endpoints import pedidos_export, pedidos_export_v2, sounds
from app.models.codigo_postal_cordon import CodigoPostalCordon
from app.models.logistica import Logistica
from app.models.produccion_banlist import ProduccionPrearmado
from app.models.producto import ProductoERP
from app.models.sale_order_header import SaleOrderHeader
from app.models.transporte import Transporte
from tests.routers._pg_app import engine  # noqa: F401 - the fixture, by name
from tests.routers.test_preparacion_permisos import ADMIN, ENDPOINTS, llamar

pytestmark = pytest.mark.postgres

SOH, ITEM, ITEM_MARCADO = 990201, 990301, 990302


class _ParserRespondio:
    """`httpx.AsyncClient` of the gbp-parser calls: an empty export, without the network."""

    def __init__(self, *a, **k) -> None:
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a) -> None:
        return None

    async def post(self, *a, **k):
        class _R:
            status_code = 200

            def raise_for_status(self) -> None:
                pass

            def json(self) -> list:
                return [{"IDPedido": SOH}]

        return _R()


@pytest.fixture(autouse=True)
def _sin_red(monkeypatch, tmp_path):
    async def _sync_preparacion(db) -> dict:
        return {"status": "success", "message": "ok", "count": 0}

    def _mp3(text, filename, *a, **k) -> bool:
        (tmp_path / f"{filename}.mp3").write_bytes(b"ID3")
        return True

    monkeypatch.setattr(pedidos_export.httpx, "AsyncClient", _ParserRespondio)
    monkeypatch.setattr(pedidos_export_v2.httpx, "AsyncClient", _ParserRespondio)
    monkeypatch.setattr("app.scripts.sync_pedidos_preparacion.sync_pedidos_preparacion", _sync_preparacion)

    async def _procesar(data, db, force_full) -> dict:
        claves = ("actualizados", "archivados", "excluidos", "ws_internalid_copiados", "tn_enriquecidos")
        return dict.fromkeys(claves, 0)

    monkeypatch.setattr(pedidos_export, "guardar_export_87_snapshot", lambda data, db: 0)
    monkeypatch.setattr(pedidos_export, "procesar_pedidos_export_80_async", _procesar)
    monkeypatch.setattr(sounds, "SOUNDS_DIR", tmp_path)
    monkeypatch.setattr(sounds, "_generate_mp3", _mp3)
    (tmp_path / "zz_test_caja_1.mp3").write_bytes(b"ID3")


@pytest.fixture()
def ids(db, active_user) -> dict:
    logistica = Logistica(nombre="Logistica Inventada")
    transporte = Transporte(nombre="Transporte Inventado")
    db.add_all([logistica, transporte, CodigoPostalCordon(codigo_postal="1000", cordon="CABA")])
    db.add(ProductoERP(item_id=ITEM, codigo="SKU-INVENTADO", descripcion="Producto Inventado"))
    db.add(ProduccionPrearmado(item_id=ITEM_MARCADO, cantidad=1, usuario_id=active_user.id))
    db.add(
        SaleOrderHeader(
            comp_id=1,
            bra_id=7,
            soh_id=SOH,
            soh_cd=datetime.now() - timedelta(days=1),
            ssos_id=20,
            soh_total=Decimal("100"),
            export_id=80,
            export_activo=True,
        )
    )
    db.commit()
    return {
        "item": ITEM,
        "item_marcado": ITEM_MARCADO,
        "cp": "1000",
        "logistica": logistica.id,
        "transporte": transporte.id,
        "soh": SOH,
    }


CASOS = [(m, u, b, p) for m, u, b, permisos in ENDPOINTS if permisos != ADMIN for p in permisos]
CASOS_ADMIN = [(m, u, b) for m, u, b, permisos in ENDPOINTS if permisos == ADMIN]


@pytest.mark.parametrize("metodo, url, body, permiso", CASOS)
def test_each_screen_that_calls_it_gets_a_real_answer(
    client, auth_headers, rol_ventas, grant_permiso, ids, metodo, url, body, permiso
):
    grant_permiso(rol_ventas, permiso)
    r = llamar(client, auth_headers, metodo, url, body, ids)
    assert r.status_code in (200, 201), (metodo, url, permiso, r.status_code, r.text[:300])  # 201: a creation


@pytest.mark.parametrize("metodo, url, body", CASOS_ADMIN)
def test_an_admin_still_manages_the_sounds(client, admin_auth_headers, ids, metodo, url, body):
    r = llamar(client, admin_auth_headers, metodo, url, body, ids)
    assert r.status_code == 200, (metodo, url, r.status_code, r.text[:300])


def test_the_cp_tab_still_imports_its_xlsx(client, auth_headers, rol_ventas, grant_permiso, ids):
    grant_permiso(rol_ventas, "envios_flex.ver_codigos_postales")
    wb = Workbook()
    ws = wb.active
    ws.append(["CP", "Cordon"])
    ws.append(["1001", "Cordón 1"])
    contenido = BytesIO()
    wb.save(contenido)
    r = client.post(
        "/api/codigos-postales/import-xlsx",
        files={"file": ("cps.xlsx", contenido.getvalue(), "application/octet-stream")},
        headers=auth_headers,
    )
    assert r.status_code == 200, r.text[:300]
