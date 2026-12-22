"""Tienda MCP writes (odd/tasks/mcp-tienda-write.md S1-S4): the Sugerido markup and the Web Transferencia % of a
product, through the same plan -> confirm_token -> apply flow as every write tool, the same guards (pricing.write +
mcp.escribir, the /tienda screen's own permission at plan AND apply, limits, ±10% on the derived price, C1 band) and
the screen's own save routes as the user (real endpoints, isolated SQLite test DB, costo SI 'lista' stand-in).

Invented data: product 9401, ARS cost 100000, VAT 21%, stored Clásica markup 20%, Sugerido 5% on its Tienda row,
Web Transferencia on with n = 12% (preservar on, follow-Clásica off, no Clásica price: the web price is n over cost)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from app.mcp import loopback
from app.models.markup_tienda import MarkupTiendaProducto
from app.models.mcp_write import McpWriteAction, McpWritePlan
from app.models.ml_hay_mejores_criterios import MlHayMejoresCriterios
from app.models.permiso import Permiso, RolPermisoBase
from app.models.producto import ProductoERP, ProductoPricing
from app.models.publicacion_ml import PublicacionML
from app.models.tn_vinculaciones import TnPushPendiente, TnVinculoVariante
from app.models.web_transferencia import WebTransferenciaCambio
from app.services import web_transferencia as wt
from tests.costo_si_lista import costo_si_lista  # noqa: F401 (the costo SI reader's SQLite stand-in)
from tests.mcp.conftest import WRITE_SCOPE, call_tool, connect, rpc, write_call

pytestmark = pytest.mark.usefixtures("costo_si_lista")

ITEM = 9401
SUGERIDO = "tienda_sugerido_cambiar"
WEB = "tienda_web_transferencia_cambiar"
PERM_SUGERIDO = "productos.gestionar_markups_tienda"
PERM_WEB = "productos.toggle_web_transferencia"
LIMITES = {"max_items": 10, "max_cambio_pct": 10, "min_markup_pct": 10}
COSTO = 100_000.0


def _seed_product(db, item_id: int, costo: float = COSTO, participa: bool = True) -> None:
    db.add(
        ProductoERP(
            item_id=item_id,
            codigo=f"T{item_id}",
            descripcion="Notebook",
            marca="MarcaT",
            costo=costo,
            moneda_costo="ARS",
            iva=21.0,
            envio=0.0,
            activo=True,
        )
    )
    db.flush()
    db.add(
        ProductoPricing(
            item_id=item_id,
            markup_calculado=20.0,
            participa_web_transferencia=participa,
            porcentaje_markup_web=12.0,
            preservar_porcentaje_web=True,
            web_transf_sigue_clasica=False,
        )
    )
    db.add(
        MarkupTiendaProducto(
            item_id=item_id,
            codigo=f"T{item_id}",
            marca="MarcaT",
            markup_porcentaje=15.0,
            markup_sugerido=5.0,
            activo=True,
            notas="nota",
        )
    )
    db.flush()
    if participa and costo > 0:
        wt.recalcular_precios_web(db, [item_id], wt.MOTIVO_N, forzar=True)  # the real writer sets the baseline
    db.commit()


@pytest.fixture()
def tienda(db, writer, rol_admin, grant_permiso, write_enabled):
    grant_permiso(rol_admin, PERM_SUGERIDO)
    grant_permiso(rol_admin, PERM_WEB)
    _seed_product(db, ITEM)
    return db


@pytest.fixture()
def conn(mcp_client, writer, tienda):
    return connect(mcp_client, writer, scope=WRITE_SCOPE)


def _revoke(db, rol, codigo: str) -> None:
    permiso = db.query(Permiso).filter(Permiso.codigo == codigo).one()
    db.query(RolPermisoBase).filter(RolPermisoBase.rol_id == rol.id, RolPermisoBase.permiso_id == permiso.id).delete()
    db.commit()


def stored(db, item_id: int = ITEM) -> dict:
    """Every stored value the two tools could move (the screen's rows), plus the web price history."""
    db.expire_all()
    fila = db.query(MarkupTiendaProducto).filter_by(item_id=item_id).one()
    pricing = db.query(ProductoPricing).filter_by(item_id=item_id).one()
    return {
        "markup_sugerido": fila.markup_sugerido,
        "markup_porcentaje": fila.markup_porcentaje,
        "activo": fila.activo,
        "notas": fila.notas,
        "participa": pricing.participa_web_transferencia,
        "porcentaje_markup_web": float(pricing.porcentaje_markup_web),
        "preservar": pricing.preservar_porcentaje_web,
        "sigue_clasica": pricing.web_transf_sigue_clasica,
        "precio_web": None if pricing.precio_web_transferencia is None else float(pricing.precio_web_transferencia),
        "cambios_web": db.query(WebTransferenciaCambio).filter_by(item_id=item_id).count(),
    }


def _items(tool: str, valor: float, item_id: int = ITEM) -> list[dict]:
    key = "markup_sugerido" if tool == SUGERIDO else "porcentaje_markup"
    return [{"item_id": item_id, key: valor}]


def plan(client, conn, tool: str, valor: float, item_id: int = ITEM) -> Any:
    args = {"modo": "plan", "motivo": "pedido de Alejandro", "limites": LIMITES, "items": _items(tool, valor, item_id)}
    result, body = write_call(client, conn.headers, tool, args)
    assert result["isError"] is False, body
    return body


def apply(client, conn, tool: str, planned: dict, token: str | None = None) -> tuple[dict, Any]:
    args = {"modo": "aplicar", "plan_id": planned["plan_id"], "confirm_token": token or planned["confirm_token"]}
    return call(client, conn, tool, args)


def call(client, conn, tool: str, args: dict) -> tuple[dict, Any]:
    """`write_call`, typed loosely: the body is parsed JSON on success and the error text otherwise."""
    result, body = write_call(client, conn.headers, tool, args)
    return result, body


# ---------------------------------------------------------------- Sugerido


def test_sugerido_plan_then_apply_through_the_screen_route(mcp_client, conn, db):
    before = stored(db)
    planned = plan(mcp_client, conn, SUGERIDO, 8)
    [fila] = planned["filas"]
    assert (fila["estado"], fila["accion"], fila["objetivo"]) == ("lista", "tienda_sugerido", str(ITEM))
    assert fila["antes"]["markup_sugerido"] == 5.0 and fila["antes"]["origen"] == "producto"
    assert fila["antes"]["precio"] == pytest.approx(COSTO * 1.065 * 1.25 * 1.21, abs=0.01)
    assert fila["despues"]["markup_sugerido"] == 8.0
    assert fila["despues"]["precio"] == pytest.approx(COSTO * 1.065 * 1.28 * 1.21, abs=0.01)
    assert fila["cambios_pct"] == [pytest.approx(2.4, abs=0.001)]
    assert fila["markup_previsto"] == pytest.approx(28.0)
    assert stored(db) == before  # planning writes only its plan record
    assert db.query(McpWritePlan).count() == 1 and db.query(McpWriteAction).count() == 0

    _, result = apply(mcp_client, conn, SUGERIDO, planned)
    assert result["resultados"][0]["resultado"] == "ok", result
    after = stored(db)
    assert after == {**before, "markup_sugerido": 8.0}  # gremio markup, activo, notas and Web untouched
    action = db.query(McpWriteAction).one()
    assert (action.accion, action.tool, action.resultado) == ("tienda_sugerido", SUGERIDO, "ok")
    assert action.despues["markup_sugerido"] == 8.0  # read back after the save
    assert action.despues["precio"] == pytest.approx(fila["despues"]["precio"], abs=0.01)


def test_sugerido_over_the_order_limit_is_blocked_and_nothing_is_stored(mcp_client, conn, db):
    before = stored(db)
    planned = plan(mcp_client, conn, SUGERIDO, 40)  # total 20 + 40 = 60: +28% on the Sugerido price
    assert planned["plan_id"] is None
    assert planned["filas"][0]["detalle"].startswith("max_cambio_pct")
    assert stored(db) == before and db.query(McpWritePlan).count() == 0


def test_sugerido_without_a_computable_price_is_blocked(mcp_client, conn, db):
    _seed_product(db, 9402, costo=0, participa=False)  # unknown cost: no Sugerido price to measure the change
    planned = plan(mcp_client, conn, SUGERIDO, 6, item_id=9402)
    assert planned["plan_id"] is None
    assert planned["filas"][0]["detalle"].startswith("sin_precio_actual")
    assert stored(db, 9402)["markup_sugerido"] == 5.0


def test_sugerido_outside_the_c1_band_is_blocked(mcp_client, conn, db, monkeypatch):
    from app.mcp.write import criteria

    monkeypatch.setattr(criteria, "band_for", lambda db_, target: (30.0, 40.0))
    planned = plan(mcp_client, conn, SUGERIDO, 8)
    assert planned["plan_id"] is None
    assert planned["filas"][0]["detalle"].startswith("fuera_de_banda")


def test_sugerido_moved_between_plan_and_apply_is_rejected(mcp_client, conn, db):
    planned = plan(mcp_client, conn, SUGERIDO, 8)
    fila = db.query(MarkupTiendaProducto).filter_by(item_id=ITEM).one()
    fila.markup_sugerido = 6.0  # someone saved another value on /tienda
    db.commit()
    before = stored(db)
    _, result = apply(mcp_client, conn, SUGERIDO, planned)
    assert (result["resultados"][0]["resultado"], result["resultados"][0]["detalle"]) == (
        "rechazada",
        "el Sugerido cambió desde el plan",
    )
    assert stored(db) == before


# ---------------------------------------------------------------- Web Transferencia


def test_web_plan_then_apply_keeps_the_flags(mcp_client, conn, db):
    before = stored(db)
    assert before["precio_web"] is not None
    planned = plan(mcp_client, conn, WEB, 14)
    [fila] = planned["filas"]
    assert (fila["estado"], fila["accion"], fila["objetivo"]) == ("lista", "tienda_web_transferencia", str(ITEM))
    assert fila["antes"]["porcentaje_markup"] == 12.0 and fila["antes"]["precio"] == before["precio_web"]
    assert fila["despues"]["porcentaje_markup"] == 14.0
    assert fila["despues"]["precio"] > before["precio_web"]
    assert fila["cambios_pct"][0] == pytest.approx(
        (fila["despues"]["precio"] / before["precio_web"] - 1) * 100, abs=1e-3
    )
    assert fila["markup_previsto"] == pytest.approx(14.0, abs=0.1)
    assert stored(db) == before and db.query(McpWriteAction).count() == 0

    _, result = apply(mcp_client, conn, WEB, planned)
    assert result["resultados"][0]["resultado"] == "ok", result
    after = stored(db)
    assert after == {
        **before,
        "porcentaje_markup_web": 14.0,
        "precio_web": fila["despues"]["precio"],  # the screen's save priced it exactly as planned
        "cambios_web": before["cambios_web"] + 1,
    }
    assert (after["participa"], after["preservar"], after["sigue_clasica"]) == (True, True, False)
    action = db.query(McpWriteAction).one()
    assert (action.accion, action.tool, action.resultado) == ("tienda_web_transferencia", WEB, "ok")
    assert action.despues["precio"] == after["precio_web"] and action.despues["porcentaje_markup"] == 14.0


@pytest.mark.parametrize(("markup", "direction"), [(26, 1), (0, -1)])
def test_web_price_change_over_the_limits_is_blocked(mcp_client, conn, db, markup: int, direction: int) -> None:
    before = stored(db)
    planned = plan(mcp_client, conn, WEB, markup)
    [row] = planned["filas"]
    price_change = (row["despues"]["precio"] / before["precio_web"] - 1) * 100
    assert price_change * direction > 10
    assert row["cambios_pct"] == [pytest.approx(price_change, abs=0.001)]
    assert row["estado"] == "bloqueada"
    if direction > 0:  # an increase over 10% is allowed by the server, here the order's max_cambio_pct 10 stops it
        assert row["detalle"] == f"max_cambio_pct: cambio de {price_change:+.2f}% supera 10%"
    else:
        assert row["detalle"] == f"tope_10: baja de {price_change:+.2f}% supera el tope fijo de -10% por cambio"
    assert planned["plan_id"] is None and planned["confirm_token"] is None
    assert stored(db) == before
    assert db.query(McpWritePlan).count() == db.query(McpWriteAction).count() == 0


def test_web_uses_the_active_publications_c1_product_band(mcp_client, conn, db) -> None:
    db.add(PublicacionML(mla="MLA9401", item_id=ITEM, pricelist_id=4, activo=True))
    db.add(
        MlHayMejoresCriterios(
            item_id="MLA9401", c1_activo=True, c1_markup_min=Decimal("15"), c1_markup_max=Decimal("20")
        )
    )
    db.commit()
    before = stored(db)

    blocked = plan(mcp_client, conn, WEB, 14)
    [row] = blocked["filas"]
    assert abs(row["cambios_pct"][0]) < 10  # the C1 band, not the price cap, blocks this edit
    assert row["markup_previsto"] == pytest.approx(14.0, abs=0.1)
    assert row["estado"] == "bloqueada"
    assert row["detalle"] == f"fuera_de_banda: markup previsto {row['markup_previsto']:.2f}% fuera de la banda 15%..20%"
    assert blocked["plan_id"] is None and blocked["confirm_token"] is None
    assert stored(db) == before
    assert db.query(McpWritePlan).count() == db.query(McpWriteAction).count() == 0

    allowed = plan(mcp_client, conn, WEB, 16)
    [row] = allowed["filas"]
    assert row["estado"] == "lista" and row["detalle"] is None
    assert 15 <= row["markup_previsto"] <= 20
    assert allowed["plan_id"] and allowed["confirm_token"]
    assert stored(db) == before
    assert db.query(McpWritePlan).count() == 1 and db.query(McpWriteAction).count() == 0


def test_web_plan_does_not_enqueue_tienda_nube_but_apply_does(mcp_client, conn, db) -> None:
    db.add(TnVinculoVariante(tn_variant_id=94001, tn_product_id=940, item_id=ITEM, origen="gbp", estado="ok"))
    db.commit()  # link after seeding the baseline price, so there is no earlier queue event
    before = stored(db)
    assert db.query(TnPushPendiente).count() == 0

    planned = plan(mcp_client, conn, WEB, 14)
    [row] = planned["filas"]
    assert row["estado"] == "lista" and row["despues"]["precio"] != before["precio_web"]
    assert stored(db) == before
    assert db.query(TnPushPendiente).count() == 0

    response, result = apply(mcp_client, conn, WEB, planned)
    assert response["isError"] is False and result["resultados"][0]["resultado"] == "ok"
    assert stored(db)["precio_web"] == row["despues"]["precio"]
    [pending] = db.query(TnPushPendiente).all()
    assert (pending.item_id, pending.motivo, pending.intentos) == (ITEM, "web_transferencia", 0)


def test_web_of_a_product_that_does_not_participate_is_blocked(mcp_client, conn, db):
    _seed_product(db, 9403, participa=False)
    before = stored(db, 9403)
    planned = plan(mcp_client, conn, WEB, 13, item_id=9403)
    assert planned["plan_id"] is None
    assert planned["filas"][0]["detalle"].startswith("no_participa")
    assert stored(db, 9403) == before


def test_web_moved_between_plan_and_apply_is_rejected(mcp_client, conn, db):
    planned = plan(mcp_client, conn, WEB, 14)
    pricing = db.query(ProductoPricing).filter_by(item_id=ITEM).one()
    pricing.porcentaje_markup_web = 13.0  # someone edited n on /tienda
    db.commit()
    before = stored(db)
    _, result = apply(mcp_client, conn, WEB, planned)
    assert (result["resultados"][0]["resultado"], result["resultados"][0]["detalle"]) == (
        "rechazada",
        "la Web Transferencia cambió desde el plan",
    )
    assert stored(db) == before


# ---------------------------------------------------------------- permissions and tokens (both tools)


@pytest.mark.parametrize(("tool", "permiso"), [(SUGERIDO, PERM_SUGERIDO), (WEB, PERM_WEB)])
def test_plan_without_the_screen_permission_is_denied(mcp_client, conn, db, rol_admin, tool, permiso):
    _revoke(db, rol_admin, permiso)
    before = stored(db)
    result, text = write_call(
        mcp_client,
        conn.headers,
        tool,
        {"modo": "plan", "motivo": "x", "limites": LIMITES, "items": _items(tool, 8)},
    )
    assert result["isError"] is True
    assert f"falta el permiso {permiso}" in text
    assert db.query(McpWritePlan).count() == 0
    assert stored(db) == before


@pytest.mark.parametrize(("tool", "permiso"), [(SUGERIDO, PERM_SUGERIDO), (WEB, PERM_WEB)])
def test_permission_revoked_after_planning_is_denied_at_apply(mcp_client, conn, db, rol_admin, tool, permiso):
    planned = plan(mcp_client, conn, tool, 8 if tool == SUGERIDO else 14)
    _revoke(db, rol_admin, permiso)
    before = stored(db)
    _, result = apply(mcp_client, conn, tool, planned)
    assert result["resultados"][0]["resultado"] == "denegada"
    assert stored(db) == before
    assert db.query(McpWriteAction).one().resultado == "denegada"


@pytest.mark.parametrize("tool", [SUGERIDO, WEB])
def test_without_mcp_escribir_the_plan_is_denied(mcp_client, conn, db, rol_admin, tool):
    _revoke(db, rol_admin, "mcp.escribir")
    result, text = write_call(
        mcp_client,
        conn.headers,
        tool,
        {"modo": "plan", "motivo": "x", "limites": LIMITES, "items": _items(tool, 8)},
    )
    assert result["isError"] is True and "falta el permiso mcp.escribir" in text
    assert db.query(McpWritePlan).count() == 0


@pytest.mark.parametrize("tool", [SUGERIDO, WEB])
def test_an_invalid_token_writes_nothing(mcp_client, conn, db, tool):
    planned = plan(mcp_client, conn, tool, 8 if tool == SUGERIDO else 14)
    before = stored(db)
    result, text = apply(mcp_client, conn, tool, planned, token="x" * 43)
    assert result["isError"] is True and "confirm_token inválido" in text
    assert stored(db) == before
    assert db.query(McpWriteAction).count() == 0
    db.expire_all()
    assert db.query(McpWritePlan).one().used_at is None


@pytest.mark.parametrize("tool", [SUGERIDO, WEB])
def test_a_used_token_writes_nothing_again(mcp_client, conn, db, tool):
    planned = plan(mcp_client, conn, tool, 8 if tool == SUGERIDO else 14)
    _, first = apply(mcp_client, conn, tool, planned)
    before = stored(db)
    result, again = apply(mcp_client, conn, tool, planned)
    assert result["isError"] is False and again["resultados"] == first["resultados"]
    assert stored(db) == before and db.query(McpWriteAction).count() == 1


# ---------------------------------------------------------------- undo is not offered, routes, catalog


def test_tienda_actions_are_not_undoable(mcp_client, conn, db):
    planned = plan(mcp_client, conn, SUGERIDO, 8)
    apply(mcp_client, conn, SUGERIDO, planned)
    _, recent = call(mcp_client, conn, "acciones_recientes", {})
    assert recent["items"][0]["deshacible"] is False
    before = stored(db)
    undo = {"modo": "plan", "motivo": "volver", "accion_ids": [recent["items"][0]["id"]]}
    _, body = call(mcp_client, conn, "accion_deshacer", undo)
    assert body["plan_id"] is None and body["filas"][0]["detalle"].startswith("no_deshacible")
    assert stored(db) == before


def test_the_write_allowlist_takes_exactly_the_two_screen_saves():
    assert loopback.write_allowed("PATCH", "/api/markups-tienda/productos/9401/markup-sugerido")
    assert loopback.write_allowed("PATCH", "/api/productos/9401/web-transferencia")
    assert not loopback.write_allowed("DELETE", "/api/markups-tienda/productos/9401/markup")
    assert not loopback.write_allowed("POST", "/api/markups-tienda/productos/9401/markup")
    assert not loopback.write_allowed("PATCH", "/api/markups-tienda/productos/x/markup-sugerido")
    assert not loopback.write_allowed("PATCH", "/api/productos/9401/web-transferencia/x")
    assert not loopback.write_allowed("PATCH", "/api/productos/9401/precio")
    assert not loopback.write_allowed("POST", "/api/productos/limpiar-web-transferencia")


def test_a_write_token_lists_the_tienda_tools(mcp_client, conn):
    listed = {t["name"]: t for t in rpc(mcp_client, conn.headers, "tools/list").json()["result"]["tools"]}
    for name, key in ((SUGERIDO, "markup_sugerido"), (WEB, "porcentaje_markup")):
        assert listed[name]["annotations"]["destructiveHint"] is True
        schema = listed[name]["inputSchema"]
        assert {"modo", "limites", "items"} <= set(schema["properties"])
        assert set(schema["properties"]["items"]["items"]["properties"]) == {"item_id", key}


def test_existing_list_price_tool_keeps_lista_tipo_web_pvp(mcp_client, conn):
    """Preserve: the list price tool still takes only web | pvp (Tienda edits are separate tools)."""
    result = call_tool(
        mcp_client,
        conn.headers,
        "precio_lista_cambiar",
        {
            "modo": "plan",
            "motivo": "x",
            "limites": LIMITES,
            "items": [{"item_id": ITEM, "precio": 1}],
            "lista_tipo": "tienda",
        },
    )
    assert result["isError"] is True
