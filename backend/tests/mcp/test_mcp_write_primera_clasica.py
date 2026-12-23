"""First load of the ML Clásica price from MCP (handoffs/mcp-tienda-ale-limites-tarea.md, GO (2)): a product with
cost and NO Clásica gets one, priced by the normal formula from cost (the bulk-markup calculator), through the same
plan -> confirm_token -> apply flow. Whoever holds `mcp.aprobar_primera_clasica` confirms it in the chat like any order
(owner 23/12); asked by anyone else, the plan is only applied after a holder approves it in Acciones IA. Never
overwrites an existing Clásica.

Invented data: products 9501..9503, ARS cost 100000, VAT 21%, Sugerido 5% on the product's Tienda row; the bulk
calculator and the markup read are the FakeApp stand-ins (price 150000 at 30% markup)."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.mcp import store
from app.models.markup_tienda import MarkupTiendaProducto
from app.models.mcp_write import McpWriteAction, McpWritePlan
from app.models.producto import ProductoERP, ProductoPricing
from app.models.usuario import AuthProvider, RolUsuario, Usuario
from app.core.security import get_password_hash
from tests.conftest import TEST_PASSWORD
from tests.costo_si_lista import costo_si_lista  # noqa: F401 (the costo SI reader's SQLite stand-in)
from tests.mcp.conftest import WRITE_SCOPE, app_login, connect, write_call

pytestmark = pytest.mark.usefixtures("costo_si_lista")

TOOL = "clasica_primera_carga"
PERMISO = "mcp.aprobar_primera_clasica"
LIMITES = {"max_items": 10, "min_markup_pct": 10}
ITEM, CON_CLASICA, SIN_COSTO = 9501, 9502, 9503
PRECIO = 150_000.0


def _seed(db, item_id: int, costo: float = 100_000.0, clasica: float | None = None) -> None:
    db.add(
        ProductoERP(
            item_id=item_id,
            codigo=f"P{item_id}",
            descripcion="Notebook",
            marca="MarcaP",
            costo=costo,
            moneda_costo="ARS",
            iva=21.0,
            envio=0.0,
            activo=True,
        )
    )
    db.flush()
    db.add(ProductoPricing(item_id=item_id, precio_lista_ml=clasica, markup_calculado=None))
    db.add(
        MarkupTiendaProducto(
            item_id=item_id,
            codigo=f"P{item_id}",
            marca="MarcaP",
            markup_porcentaje=15.0,
            markup_sugerido=5.0,
            activo=True,
            notas=None,
        )
    )
    db.commit()


@pytest.fixture()
def productos(db, fake_app):
    _seed(db, ITEM)
    _seed(db, CON_CLASICA, clasica=120_000.0)
    _seed(db, SIN_COSTO, costo=0.0)
    fake_app.precio_markup.update({ITEM: PRECIO, CON_CLASICA: PRECIO, SIN_COSTO: PRECIO})
    return fake_app


@pytest.fixture()
def conn(mcp_client, writer, rol_admin, grant_permiso, write_enabled, band_ok, productos):
    grant_permiso(rol_admin, "productos.aplicar_markup_masivo")
    return connect(mcp_client, writer, scope=WRITE_SCOPE)


@pytest.fixture()
def owner(db) -> Usuario:
    user = Usuario(
        username="owner",
        email="owner@example.com",
        nombre="Owner",
        password_hash=get_password_hash(TEST_PASSWORD),
        rol=RolUsuario.SUPERADMIN,
        rol_id=None,
        auth_provider=AuthProvider.LOCAL,
        activo=True,
    )
    db.add(user)
    db.commit()
    return user


def plan(client, conn, items: list[dict], limites: dict | None = None) -> dict:
    args = {"modo": "plan", "motivo": "primera carga pedida por Alejandro", "limites": limites or LIMITES}
    result, body = write_call(client, conn.headers, TOOL, {**args, "items": items})
    assert result["isError"] is False, body
    return body


def apply(client, conn, planned: dict) -> tuple[dict, dict | str]:
    args = {"modo": "aplicar", "plan_id": planned["plan_id"], "confirm_token": planned["confirm_token"]}
    return write_call(client, conn.headers, TOOL, args)


def aprobar(client, user, plan_id: str):
    return client.post(f"/api/admin/mcp/planes/{plan_id}/aprobar", headers=app_login(client, user))


def test_plan_shows_proposed_clasica_and_resulting_sugerido_and_needs_approval(mcp_client, conn, db, productos):
    planned = plan(mcp_client, conn, [{"item_id": ITEM, "markup": 30}])
    [fila] = planned["filas"]
    assert fila["estado"] == "lista" and fila["accion"] == "precio_primera_clasica"
    assert fila["antes"] == {"lista": "web", "precio": None, **{f"cuota_{c}": None for c in (3, 6, 9, 12)}}
    despues = fila["despues"]
    assert despues["precio"] == PRECIO and despues["markup"] == 30.0  # the FakeApp markup read at that price
    assert despues["costo"] == 100_000.0
    # Sugerido = cost x (1 + Costo D%) x (1 + Clásica 30 + Sugerido 5) x IVA: present and over the Clásica markup.
    assert despues["sugerido_markup_total"] == 35.0 and despues["sugerido_precio"] > 0
    assert fila["markup_previsto"] == 30.0
    assert "primera_carga" in fila["aviso"]
    assert planned["requiere_aprobacion"] is True and planned["aprobado"] is False
    assert "mcp.aprobar_primera_clasica" in planned["aviso"]
    stored = db.query(McpWritePlan).one()
    assert stored.requiere_aprobacion is True and stored.aprobado_at is None
    # Waits for the owner: a day, not the usual 15 minutes.
    assert store.aware(stored.expires_at) - store.aware(stored.created_at) == timedelta(hours=24)
    assert productos.writes == []


def test_existing_clasica_is_never_overwritten_and_no_cost_is_blocked(mcp_client, conn, productos):
    planned = plan(
        mcp_client,
        conn,
        [{"item_id": ITEM, "markup": 30}, {"item_id": CON_CLASICA, "markup": 30}, {"item_id": SIN_COSTO, "markup": 30}],
    )
    lista, con_clasica, sin_costo = planned["filas"]
    assert lista["estado"] == "lista"
    assert con_clasica["estado"] == "bloqueada" and con_clasica["detalle"].startswith("ya_tiene_clasica")
    assert sin_costo["estado"] == "bloqueada" and sin_costo["detalle"].startswith("sin_costo")


def test_min_markup_of_the_order_still_applies(mcp_client, conn, productos):
    planned = plan(mcp_client, conn, [{"item_id": ITEM, "markup": 30}], {"max_items": 10, "min_markup_pct": 40})
    assert planned["filas"][0]["estado"] == "bloqueada" and planned["filas"][0]["detalle"].startswith("min_markup_pct")


def test_apply_without_owner_approval_writes_nothing(mcp_client, conn, db, productos):
    planned = plan(mcp_client, conn, [{"item_id": ITEM, "markup": 30}])
    result, text = apply(mcp_client, conn, planned)
    assert result["isError"] is True and "sin_aprobar" in text
    assert productos.writes == [] and db.query(McpWriteAction).count() == 0
    db.expire_all()
    assert db.query(McpWritePlan).one().used_at is None  # still appliable once approved


def test_an_admin_without_the_permission_cannot_approve(mcp_client, conn, writer, db, productos):
    planned = plan(mcp_client, conn, [{"item_id": ITEM, "markup": 30}])
    response = aprobar(mcp_client, writer, planned["plan_id"])
    assert response.status_code == 403 and PERMISO in response.json()["error"]["message"]
    assert (
        mcp_client.get("/api/admin/mcp/acciones?estado=por_aprobar", headers=app_login(mcp_client, writer)).status_code
        == 403
    )
    db.expire_all()
    assert db.query(McpWritePlan).one().aprobado_at is None


def test_a_proposer_holding_the_permission_confirms_it_like_any_order(
    mcp_client, conn, rol_admin, grant_permiso, db, productos
):
    """Owner 23/12: "eso lo tiene que poder hacer el propio mcp al hacer el pedido": one confirmation, in the chat."""
    grant_permiso(rol_admin, PERMISO)
    planned = plan(mcp_client, conn, [{"item_id": ITEM, "markup": 30}])
    assert "requiere_aprobacion" not in planned
    _, result = apply(mcp_client, conn, planned)
    assert result["resultados"][0]["resultado"] == "ok"
    assert float(productos.pricing(ITEM).precio_lista_ml) == PRECIO


def test_a_plan_asked_without_the_permission_can_be_approved_by_the_proposer_who_got_it_later(
    mcp_client, conn, writer, rol_admin, grant_permiso, db, productos
):
    planned = plan(mcp_client, conn, [{"item_id": ITEM, "markup": 30}])
    grant_permiso(rol_admin, PERMISO)
    result, text = apply(mcp_client, conn, planned)
    assert result["isError"] is True and "sin_aprobar" in text  # that plan still waits for the click in the app
    response = aprobar(mcp_client, writer, planned["plan_id"])
    assert response.status_code == 200, response.text
    assert response.json()["aprobado_por_id"] == writer.id
    _, result = apply(mcp_client, conn, planned)
    assert result["resultados"][0]["resultado"] == "ok"


def test_no_mcp_tool_can_approve(mcp_client, conn):
    from tests.mcp.conftest import rpc

    tools = rpc(mcp_client, conn.headers, "tools/list").json()["result"]["tools"]
    assert not [t["name"] for t in tools if "aprob" in t["name"]]
    for tool in tools:  # no write tool takes an approval argument either
        assert not [k for k in tool["inputSchema"].get("properties", {}) if "aprob" in k], tool["name"]


def test_owner_approves_then_apply_writes_the_first_clasica_with_audit(mcp_client, conn, owner, db, productos):
    planned = plan(mcp_client, conn, [{"item_id": ITEM, "markup": 30}, {"item_id": CON_CLASICA, "markup": 30}])

    pendientes = mcp_client.get("/api/admin/mcp/acciones?estado=por_aprobar", headers=app_login(mcp_client, owner))
    assert pendientes.status_code == 200, pendientes.text
    [pendiente] = pendientes.json()["items"]
    assert pendiente["plan_id"] == planned["plan_id"] and pendiente["motivo"].startswith("primera carga")
    assert pendiente["usuario_nombre"] and pendiente["tool"] == TOOL
    assert [f["estado"] for f in pendiente["filas"]] == ["lista", "bloqueada"]
    assert pendiente["filas"][0]["despues"]["precio"] == PRECIO
    assert "datos" not in pendiente["filas"][0]

    response = aprobar(mcp_client, owner, planned["plan_id"])
    assert response.status_code == 200, response.text
    assert response.json()["aprobado_por_id"] == owner.id

    _, result = apply(mcp_client, conn, planned)
    assert [r["resultado"] for r in result["resultados"]] == ["ok", "bloqueada"]
    [write] = productos.writes
    assert write["path"] == "/api/precios/aplicar-markup-masivo"
    assert write["body"] == {
        "markup_objetivo": 30.0,
        "pricelist_id": 4,
        "recalcular_cuotas": True,
        "item_ids": [ITEM],
        "solo_sin_clasica": True,
    }
    assert float(productos.pricing(ITEM).precio_lista_ml) == PRECIO
    assert float(productos.pricing(CON_CLASICA).precio_lista_ml) == 120_000.0
    action = db.query(McpWriteAction).one()
    assert (action.accion, action.objetivo, action.resultado) == ("precio_primera_clasica", str(ITEM), "ok")
    assert action.antes["precio"] is None and action.despues["precio"] == PRECIO
    assert "primera_carga" in action.detalle and f"aprobada por usuario #{owner.id}" in action.detalle
    # Approved and applied plans leave the pending list.
    pendientes = mcp_client.get("/api/admin/mcp/acciones?estado=por_aprobar", headers=app_login(mcp_client, owner))
    assert pendientes.json()["items"] == []


def test_a_clasica_loaded_after_the_plan_is_not_overwritten(mcp_client, conn, owner, db, productos):
    planned = plan(mcp_client, conn, [{"item_id": ITEM, "markup": 30}])
    assert aprobar(mcp_client, owner, planned["plan_id"]).status_code == 200
    pricing = db.query(ProductoPricing).filter_by(item_id=ITEM).one()
    pricing.precio_lista_ml = 130_000.0  # someone loaded it from the screen meanwhile
    db.commit()
    _, result = apply(mcp_client, conn, planned)
    assert result["resultados"][0]["resultado"] == "rechazada"
    assert "ya tiene precio Clásica" in result["resultados"][0]["detalle"]
    assert productos.writes == []
    assert float(productos.pricing(ITEM).precio_lista_ml) == 130_000.0


def test_only_approval_plans_can_be_approved(mcp_client, conn, owner, db, productos):
    productos.product(9601, 1000.0)
    productos.precio_markup[9601] = 1050.0
    result, other = write_call(
        mcp_client,
        conn.headers,
        "precios_markup_masivo",
        {
            "modo": "plan",
            "motivo": "x",
            "limites": {"max_items": 10, "max_cambio_pct": 10, "min_markup_pct": 10},
            "item_ids": [9601],
            "markup_objetivo": 25,
        },
    )
    assert result["isError"] is False, other
    assert aprobar(mcp_client, owner, other["plan_id"]).status_code == 409
    assert aprobar(mcp_client, owner, "p_missing").status_code == 404


def test_expired_plan_cannot_be_approved(mcp_client, conn, owner, db, productos):
    planned = plan(mcp_client, conn, [{"item_id": ITEM, "markup": 30}])
    stored = db.query(McpWritePlan).one()
    stored.expires_at = store.now() - timedelta(minutes=1)
    db.commit()
    assert aprobar(mcp_client, owner, planned["plan_id"]).status_code == 409


def test_tool_help_tells_the_ai_about_the_approval(mcp_client, conn):
    from tests.mcp.conftest import rpc

    tools = rpc(mcp_client, conn.headers, "tools/list").json()["result"]["tools"]
    [tool] = [t for t in tools if t["name"] == TOOL]
    assert "sin precio Clásica" in tool["description"] and "aprob" in tool["description"]
    assert "nunca pisa" in tool["description"]
