"""The product audit filters (who changed a product, what kind, when) read only product rows.

`auditoria.item_id` held other entities' ids too (WhatsApp internal numbers and chats, GBP customers, pricing users):
in prod WhatsApp internal number 12 put its audit row on product 12's history. Rows written that way before the entity
columns (and not backfilled yet) still carry the id in `item_id`; filtering by their user must list no product.

Catalog: the one of `test_tienda_alcance_vista` (products 10-14 listed). Ana changed product 10's price; Beto only
added a WhatsApp internal number and a customer contact whose ids are 12 and 13.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from app.models.auditoria import Auditoria, TipoAccion
from app.models.usuario import AuthProvider, RolUsuario, Usuario
from tests.integration.test_productos_export_filter_gaps import (
    _call_clasica,
    _call_vista_actual,
    _call_web_transferencia,
    _codigos_in_workbook,
    _response_bytes,
)
from tests.integration.test_tienda_alcance_vista import CODIGO, catalogo  # noqa: F401 (fixture)
from tests.costo_si_lista import costo_si_lista  # noqa: F401 (the costo SI reader's SQLite stand-in)


@pytest.fixture(autouse=True)
def _pantallas_de_productos(rol_ventas, rol_admin, grant_permiso):
    """Audit, price calculators and stats ask for the permission of a screen that calls them (#2742 sweep):
    Productos, /ultimos-cambios, /test-stats-dinamicos. The test roles get them; cost visibility is unchanged."""
    for rol in (rol_ventas, rol_admin):
        for codigo in ("productos.ver", "productos.ver_tienda", "productos.ver_auditoria", "admin.sincronizar"):
            grant_permiso(rol, codigo)


pytestmark = pytest.mark.usefixtures("costo_si_lista")

FECHA = datetime(2026, 12, 4, 3, 54)


@pytest.fixture()
def auditorias(db, catalogo):  # noqa: F811
    ana = catalogo
    beto = Usuario(
        username="beto_wa",
        email="beto_wa@example.com",
        nombre="Beto",
        password_hash="x",
        rol=RolUsuario.VENTAS,
        auth_provider=AuthProvider.LOCAL,
        activo=True,
    )
    db.add(beto)
    db.flush()
    db.add_all(
        [
            Auditoria(item_id=10, usuario_id=ana.id, tipo_accion=TipoAccion.MODIFICAR_PRECIO_CLASICA, fecha=FECHA),
            # legacy rows: the other entity's id in `item_id`
            Auditoria(item_id=12, usuario_id=beto.id, tipo_accion=TipoAccion.WHATSAPP_INTERNO_AGREGADO, fecha=FECHA),
            Auditoria(item_id=13, usuario_id=beto.id, tipo_accion=TipoAccion.CLIENTE_CONTACTO_AGREGADO, fecha=FECHA),
        ]
    )
    db.commit()
    return str(ana.id), str(beto.id)


def _ids(response) -> set[int]:
    assert response.status_code == 200, response.text
    return {p["item_id"] for p in response.json()["productos"]}


def test_the_productos_list(client, auth_headers, auditorias):
    ana, beto = auditorias
    url = "/api/productos"
    assert _ids(client.get(url, params={"audit_usuarios": beto}, headers=auth_headers)) == set()
    assert _ids(client.get(url, params={"audit_usuarios": ana}, headers=auth_headers)) == {10}


def test_the_tienda_list(client, auth_headers, auditorias):
    ana, beto = auditorias
    url = "/api/productos/tienda"
    assert _ids(client.get(url, params={"audit_usuarios": beto}, headers=auth_headers)) == set()
    assert _ids(client.get(url, params={"audit_usuarios": ana}, headers=auth_headers)) == {10}


def test_the_stats(client, auth_headers, auditorias):
    ana, beto = auditorias
    url = "/api/stats-dinamicos"
    beto_stats = client.get(url, params={"audit_usuarios": beto}, headers=auth_headers)
    ana_stats = client.get(url, params={"audit_usuarios": ana}, headers=auth_headers)
    assert (beto_stats.json()["total_productos"], ana_stats.json()["total_productos"]) == (0, 1)


@pytest.mark.parametrize("caller", [_call_vista_actual, _call_clasica, _call_web_transferencia])
@pytest.mark.parametrize("vista", [None, "tienda"])
def test_the_exports(db, auditorias, caller, vista):
    ana, beto = auditorias

    def exportados(usuario: str) -> set[str]:
        response = caller(db, vista=vista, audit_usuarios=usuario)
        if getattr(response, "status_code", 200) == 404:  # some exports answer 404 when nothing matches
            return set()
        return _codigos_in_workbook(_response_bytes(response), 1)

    assert exportados(beto) == set()
    assert exportados(ana) == {CODIGO[10]}


def test_the_latest_changes(client, auth_headers, auditorias):
    body = client.get("/api/auditoria/ultimos-cambios", headers=auth_headers).json()
    assert [(r["item_id"], r["tipo_accion"]) for r in body] == [(10, "modificar_precio_clasica")]
