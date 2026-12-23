"""AI price orders without limits (owner 23/12: "te dije que se puedan pedir por el mcp sin límites").

The 33 requests of 22-23/12 that the old caps refused (handoffs/mcp-ale-rechazos.md) must all pass, through the real
endpoints (isolated SQLite test DB, costo SI 'lista' stand-in):

- 22 decreases: 7 Sugerido (-12.70 % .. median -15.72 % .. -25.23 %) and 15 Web Transferencia (-11.34 % .. median
  -15.04 % .. -40.05 %). The report gives those six exact figures and how many products fall in each range; the values
  in between are filled in to match its ranges (2/4/1 and 7/3/4/1).
- 11 Sugeridos of products with cost and no Clásica: the same order loads the Clásica at the markup the person says
  and the Sugerido on top, on one confirmation.
- besides those 33, 4 Web Transferencia increases the order's own invented `max_cambio_pct` 10 refused.

Costs and markups are invented."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from app.mcp.write import criteria, guards
from app.mcp.write import tienda as tienda_reads
from app.models.comision_versionada import ComisionBase, ComisionVersion
from app.models.markup_tienda import MarkupTiendaProducto, TiendaConfig
from app.models.mcp_write import McpWriteAction, McpWritePlan
from app.models.permiso import Permiso, RolPermisoBase
from app.models.producto import HistorialPrecio, ProductoERP, ProductoPricing
from app.models.web_transferencia import WebTransferenciaCambio
from app.services import web_transferencia as wt
from tests.costo_si_lista import costo_si_lista  # noqa: F401 (the costo SI reader's SQLite stand-in)
from tests.mcp.conftest import WRITE_SCOPE, connect, rpc, write_call

pytestmark = pytest.mark.usefixtures("costo_si_lista")

SUGERIDO = "tienda_sugerido_cambiar"
WEB = "tienda_web_transferencia_cambiar"
COSTO = 1_000_000.0  # large, so the $10 web rounding stays far under 0.01 %

BAJAS_SUGERIDO = [-12.70, -14.20, -15.10, -15.72, -17.30, -19.40, -25.23]
BAJAS_WEB = [
    *(-11.34, -11.90, -12.60, -13.20, -13.80, -14.30, -14.80),
    *(-15.04, -16.50, -18.90),
    *(-21.00, -23.50, -26.00, -29.50),
    -40.05,
]
SUBAS_WEB = [10.40, 10.90, 11.30, 11.60]
SIN_CLASICA = [3805, 4730, 4829, 4830, 4849, 4852, 4964, 5037, 4965, 5042, 5043]

# What the assistant sent on 23/12, and an order with no limits at all.
ORDENES = [
    pytest.param({"max_items": 50, "max_cambio_pct": 100}, id="orden-23-12"),
    pytest.param(None, id="sin-limites"),
]


def _seed(db, item_id: int, *, costo: float = COSTO, clasica: bool = True, participa: bool = False) -> None:
    """A product with cost; `clasica`: its stored Clásica markup is 20 % (Sugerido 5 %: total 25 %)."""
    db.add(
        ProductoERP(
            item_id=item_id,
            codigo=f"S{item_id}",
            descripcion="Notebook",
            marca="MarcaS",
            subcategoria_id=1,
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
            markup_calculado=20.0 if clasica else None,
            participa_web_transferencia=participa,
            porcentaje_markup_web=12.0 if participa else None,
        )
    )
    if clasica:
        db.add(
            MarkupTiendaProducto(
                item_id=item_id,
                codigo=f"S{item_id}",
                marca="MarcaS",
                markup_porcentaje=15.0,
                markup_sugerido=5.0,
                activo=True,
            )
        )
    db.flush()
    if participa:
        wt.recalcular_precios_web(db, [item_id], wt.MOTIVO_N, forzar=True)
    db.commit()


@pytest.fixture()
def tienda(db, writer, rol_admin, grant_permiso, write_enabled):
    for codigo in (
        "productos.gestionar_markups_tienda",
        "productos.toggle_web_transferencia",
        "productos.aplicar_markup_masivo",
        "productos.editar_precio_clasica",
        "productos.ver",
    ):
        grant_permiso(rol_admin, codigo)
    version = ComisionVersion(nombre="t", fecha_desde=date(2020, 1, 1), activo=True)
    db.add(version)
    db.flush()
    db.add(ComisionBase(version_id=version.id, grupo_id=1, comision_base=15.0))
    db.commit()
    return db


@pytest.fixture()
def conn(mcp_client, writer, tienda):
    return connect(mcp_client, writer, scope=WRITE_SCOPE)


def plan(client, conn, tool: str, items: list[dict], limites: dict | None = None, **extra: Any) -> Any:
    args: dict[str, Any] = {"modo": "plan", "motivo": "pedido de Alejandro", "items": items, **extra}
    if limites is not None:
        args["limites"] = limites
    result, body = write_call(client, conn.headers, tool, args)
    assert result["isError"] is False, body
    return body


def apply(client, conn, tool: str, planned: dict) -> tuple[dict, Any]:
    args = {"modo": "aplicar", "plan_id": planned["plan_id"], "confirm_token": planned["confirm_token"]}
    return write_call(client, conn.headers, tool, args)


def _pricing(db, item_id: int) -> ProductoPricing:
    db.expire_all()
    return db.query(ProductoPricing).filter_by(item_id=item_id).one()


def _sugerido_para(cambio_pct: float) -> float:
    """The Sugerido that moves the seeded price (total 25 %) by `cambio_pct` %."""
    return round(125 * (1 + cambio_pct / 100) - 100 - 20, 2)


def _web_para(db, item_id: int, cambio_pct: float) -> float:
    """The n that moves the seeded web price (n = 12) by `cambio_pct` %, found with the app's own preview."""
    actual = float(_pricing(db, item_id).precio_web_transferencia)
    bajo, alto = -95.0, 60.0
    for _ in range(40):
        medio = (bajo + alto) / 2
        previsto = wt.precio_web_previsto(db, item_id, medio)
        precio = 0.0 if isinstance(previsto, str) else previsto.precio
        bajo, alto = (medio, alto) if precio < actual * (1 + cambio_pct / 100) else (bajo, medio)
    return round(alto, 2)


# ---------------------------------------------------------------- the real rejections


@pytest.mark.parametrize("limites", ORDENES)
def test_the_seven_rejected_sugerido_decreases_pass(mcp_client, conn, db, limites):
    items = []
    for n, cambio in enumerate(BAJAS_SUGERIDO):
        _seed(db, 9100 + n)
        items.append({"item_id": 9100 + n, "markup_sugerido": _sugerido_para(cambio)})
    planned = plan(mcp_client, conn, SUGERIDO, items, limites)
    assert [f["estado"] for f in planned["filas"]] == ["lista"] * 7, planned["filas"]
    # Big changes first, each with old price, new price, % and markup.
    assert [f["cambios_pct"][0] for f in planned["filas"]] == [pytest.approx(p, abs=0.01) for p in BAJAS_SUGERIDO[::-1]]
    for fila, grande in zip(planned["filas"], planned["cambios_grandes"], strict=True):
        assert fila["aviso"].startswith("baja_mas_10: ")
        assert grande == {
            "objetivo": fila["objetivo"],
            "objetivo_label": fila["objetivo_label"],
            "precio_anterior": fila["antes"]["precio"],
            "precio_nuevo": fila["despues"]["precio"],
            "cambio_pct": fila["cambios_pct"][0],
            "markup": fila["markup_previsto"],
            "aviso": fila["aviso"],
        }
    _, result = apply(mcp_client, conn, SUGERIDO, planned)
    assert result["resumen"] == {"ok": 7}
    audit = db.query(McpWriteAction).all()
    assert len(audit) == 7 and all(a.detalle.startswith("baja_mas_10") for a in audit)


@pytest.mark.parametrize("limites", ORDENES)
def test_the_fifteen_rejected_web_decreases_pass(mcp_client, conn, db, limites):
    items = []
    for n, cambio in enumerate(BAJAS_WEB):
        _seed(db, 9200 + n, participa=True)
        items.append({"item_id": 9200 + n, "porcentaje_markup": _web_para(db, 9200 + n, cambio)})
    planned = plan(mcp_client, conn, WEB, items, limites)
    assert [f["estado"] for f in planned["filas"]] == ["lista"] * 15, planned["filas"]
    assert [f["cambios_pct"][0] for f in planned["filas"]] == [pytest.approx(p, abs=0.02) for p in BAJAS_WEB[::-1]]
    assert len(planned["cambios_grandes"]) == 15
    _, result = apply(mcp_client, conn, WEB, planned)
    assert result["resumen"] == {"ok": 15}
    for fila in planned["filas"]:
        precio = float(_pricing(db, int(fila["objetivo"])).precio_web_transferencia)
        assert precio == fila["despues"]["precio"]


def test_the_four_web_increases_pass_without_an_invented_limit(mcp_client, conn, db):
    items = []
    for n, cambio in enumerate(SUBAS_WEB):
        _seed(db, 9300 + n, participa=True)
        items.append({"item_id": 9300 + n, "porcentaje_markup": _web_para(db, 9300 + n, cambio)})
    planned = plan(mcp_client, conn, WEB, items)
    assert [f["estado"] for f in planned["filas"]] == ["lista"] * 4
    assert all(f["aviso"].startswith("sube_mas_10: ") for f in planned["filas"])
    _, result = apply(mcp_client, conn, WEB, planned)
    assert result["resumen"] == {"ok": 4}


APROBAR = "mcp.aprobar_primera_clasica"


@pytest.fixture()
def puede_aprobar(rol_admin, grant_permiso):
    grant_permiso(rol_admin, APROBAR)


@pytest.mark.parametrize("limites", ORDENES)
def test_the_eleven_sugeridos_without_clasica_load_both_on_one_confirmation(
    mcp_client, conn, db, puede_aprobar, limites
):
    for item_id in SIN_CLASICA:
        _seed(db, item_id, clasica=False)
    items = [{"item_id": i, "markup_sugerido": 7} for i in SIN_CLASICA]
    items[0]["markup_clasica"] = 40  # its own wins over the order's
    planned = plan(mcp_client, conn, SUGERIDO, items, limites, markup_clasica=30)
    assert planned["resumen"] == {"listas": 22, "bloqueadas": 0}, planned["filas"]
    assert "requiere_aprobacion" not in planned  # the confirmation in the chat is the approval
    for n, item_id in enumerate(SIN_CLASICA):
        clasica, sugerido = planned["filas"][2 * n : 2 * n + 2]
        assert (clasica["objetivo"], clasica["accion"]) == (str(item_id), "precio_primera_clasica")
        assert (sugerido["objetivo"], sugerido["accion"]) == (str(item_id), "tienda_sugerido")
        assert clasica["despues"]["costo"] == COSTO and clasica["despues"]["precio"] > 0
        assert clasica["despues"]["markup"] == pytest.approx(30 if n else 40, abs=0.1)  # of the rounded price
        assert clasica["despues"]["sugerido_precio"] == sugerido["despues"]["precio"]
        assert sugerido["markup_previsto"] == pytest.approx(clasica["despues"]["markup"] + 7, abs=0.01)
        assert "primera_carga" in clasica["aviso"] and "primera_carga" in sugerido["aviso"]
    _, result = apply(mcp_client, conn, SUGERIDO, planned)
    assert result["resumen"] == {"ok": 22}, result
    for n, item_id in enumerate(SIN_CLASICA):
        clasica, sugerido = planned["filas"][2 * n : 2 * n + 2]
        assert float(_pricing(db, item_id).precio_lista_ml) == clasica["despues"]["precio"]
        assert _estado(db, item_id)["sugerido"] == 7.0
        snapshot = tienda_reads.sugerido_snapshot(db, item_id)
        assert snapshot["precio"] == pytest.approx(sugerido["despues"]["precio"], rel=1e-4)
    assert db.query(McpWriteAction).count() == 22
    assert db.query(HistorialPrecio).count() == 11


def test_a_missing_clasica_markup_is_asked_for_naming_the_products(mcp_client, conn, db, puede_aprobar):
    _seed(db, 9100)
    _seed(db, 3805, clasica=False)
    items = [{"item_id": 9100, "markup_sugerido": 7}, {"item_id": 3805, "markup_sugerido": 7}]
    result, text = write_call(mcp_client, conn.headers, SUGERIDO, {"modo": "plan", "motivo": "x", "items": items})
    assert result["isError"] is True and text.startswith("falta_clasica")
    assert "S3805 - Notebook" in text and "S9100" not in text and "markup_clasica" in text


def test_a_clasica_that_was_not_loaded_leaves_its_sugerido_unwritten(mcp_client, conn, db, puede_aprobar):
    for item_id in (3805, 4730):
        _seed(db, item_id, clasica=False)
    items = [{"item_id": i, "markup_sugerido": 7} for i in (3805, 4730)]
    planned = plan(mcp_client, conn, SUGERIDO, items, markup_clasica=30)
    _pricing(db, 3805).precio_lista_ml = 1_234_567.0  # someone loads it from the screen meanwhile
    db.commit()
    _, result = apply(mcp_client, conn, SUGERIDO, planned)
    assert [r["resultado"] for r in result["resultados"]] == ["rechazada", "rechazada", "ok", "ok"]
    assert "ya tiene precio Clásica" in result["resultados"][0]["detalle"]
    assert "no se cargó la Clásica" in result["resultados"][1]["detalle"]
    assert float(_pricing(db, 3805).precio_lista_ml) == 1_234_567.0  # never overwritten
    assert _estado(db, 3805)["sugerido"] is None


def test_an_existing_clasica_is_not_touched(mcp_client, conn, db, puede_aprobar):
    _seed(db, 9100)
    _pricing(db, 9100).precio_lista_ml = 1_500_000.0
    db.commit()
    before = _estado(db, 9100)
    planned = plan(mcp_client, conn, SUGERIDO, [{"item_id": 9100, "markup_sugerido": 7, "markup_clasica": 30}])
    [fila] = planned["filas"]
    assert fila["accion"] == "tienda_sugerido" and "ya_tiene_clasica" in fila["aviso"]
    _, result = apply(mcp_client, conn, SUGERIDO, planned)
    assert result["resumen"] == {"ok": 1}
    after = _estado(db, 9100)
    assert after["clasica"] == 1_500_000 and after["markup_calculado"] == before["markup_calculado"]


def test_without_the_approver_permission_the_pair_waits_for_the_app(mcp_client, conn, db):
    _seed(db, 3805, clasica=False)
    planned = plan(mcp_client, conn, SUGERIDO, [{"item_id": 3805, "markup_sugerido": 7}], markup_clasica=30)
    assert planned["requiere_aprobacion"] is True and "Por aprobar" in planned["aviso"]
    result, text = apply(mcp_client, conn, SUGERIDO, planned)
    assert result["isError"] is True and text.startswith("sin_aprobar")
    assert _estado(db, 3805) == {**_estado(db, 3805), "clasica": None, "sugerido": None}


def test_the_approver_permission_taken_away_after_the_plan_is_refused(mcp_client, conn, db, rol_admin, puede_aprobar):
    _seed(db, 3805, clasica=False)
    planned = plan(mcp_client, conn, SUGERIDO, [{"item_id": 3805, "markup_sugerido": 7}], markup_clasica=30)
    permiso = db.query(Permiso).filter_by(codigo=APROBAR).one()
    db.query(RolPermisoBase).filter_by(rol_id=rol_admin.id, permiso_id=permiso.id).delete()
    db.commit()
    result, text = apply(mcp_client, conn, SUGERIDO, planned)
    assert result["isError"] is True and APROBAR in text
    assert _estado(db, 3805)["clasica"] is None


def test_an_order_limit_takes_the_two_prices_of_a_product_together(mcp_client, conn, db, puede_aprobar):
    for item_id in (3805, 4730):
        _seed(db, item_id, clasica=False)
    items = [{"item_id": i, "markup_sugerido": 7} for i in (3805, 4730)]
    planned = plan(mcp_client, conn, SUGERIDO, items, {"max_items": 1}, markup_clasica=30)
    assert [f["estado"] for f in planned["filas"]] == ["lista", "lista", "bloqueada", "bloqueada"]
    # The Clásica (30 %) is under the minimum and its Sugerido (37 %) is not: neither is written.
    planned = plan(mcp_client, conn, SUGERIDO, items[:1], {"min_markup_pct": 35}, markup_clasica=30)
    assert planned["plan_id"] is None
    assert planned["filas"][1]["detalle"].startswith("el otro precio de este producto quedó bloqueado: min_markup_pct")


@pytest.mark.parametrize("clasica", [True, False])
def test_the_sugerido_can_be_asked_as_final_markup_or_price(mcp_client, conn, db, puede_aprobar, clasica):
    _seed(db, 9100, clasica=clasica)
    base = {"item_id": 9100}
    extra = {} if clasica else {"markup_clasica": 20}
    planned = plan(mcp_client, conn, SUGERIDO, [{**base, "markup_total": 33}], **extra)
    fila = planned["filas"][-1]
    assert fila["markup_previsto"] == pytest.approx(33, abs=0.01)
    assert fila["pedido"].startswith("se pidió el markup final 33%")
    planned = plan(mcp_client, conn, SUGERIDO, [{**base, "precio_sugerido": 1_500_000}], **extra)
    fila = planned["filas"][-1]
    assert fila["despues"]["precio"] == pytest.approx(1_500_000, abs=100)  # the % keeps two decimals
    assert fila["pedido"].startswith("se pidió el precio final 1500000.00")
    planned = plan(mcp_client, conn, SUGERIDO, [{**base, "markup_sugerido": 7}], **extra)
    assert "se suma a la Clásica" in planned["filas"][-1]["pedido"]
    result, text = write_call(
        mcp_client,
        conn.headers,
        SUGERIDO,
        {"modo": "plan", "motivo": "x", "items": [{**base, "markup_sugerido": 7, "markup_total": 33}]},
    )
    assert result["isError"] is True and "uno solo" in text


def test_the_plan_tells_when_the_automatic_deletion_would_take_the_clasica(
    mcp_client, conn, db, puede_aprobar, monkeypatch
):
    from app.services import clasica_auto_delete

    monkeypatch.setattr(clasica_auto_delete, "items_without_stock", lambda db_, rules, today: set(rules))
    _seed(db, 3805, clasica=False)
    planned = plan(mcp_client, conn, SUGERIDO, [{"item_id": 3805, "markup_sugerido": 7}], markup_clasica=30)
    assert "borrado_automatico" in planned["filas"][0]["aviso"] and "sin stock" in planned["filas"][0]["aviso"]


# ---------------------------------------------------------------- no markup is refused


def test_a_loss_is_a_loud_warning_and_is_written_once_confirmed(mcp_client, conn, db):
    _seed(db, 9100, participa=True)
    planned = plan(mcp_client, conn, SUGERIDO, [{"item_id": 9100, "markup_sugerido": -60}])
    assert "a_perdida" in planned["filas"][0]["aviso"]
    _, result = apply(mcp_client, conn, SUGERIDO, planned)
    assert result["resumen"] == {"ok": 1} and _estado(db, 9100)["sugerido"] == -60
    planned = plan(mcp_client, conn, WEB, [{"item_id": 9100, "porcentaje_markup": -60}])
    assert "a_perdida" in planned["filas"][0]["aviso"]
    _, result = apply(mcp_client, conn, WEB, planned)
    assert result["resumen"] == {"ok": 1} and _estado(db, 9100)["n"] == -60


# The Setup Markups floor does not stop an explicit order (owner 23/12: "que el mcp lo pueda modificar, sí").


@pytest.fixture()
def con_piso(db, conn):
    """Floor 2 %; two products whose n = 1.5 is under it, saved like the screen does (so they sit at the floor)."""
    db.add_all([TiendaConfig(clave=wt.CLAVE_PISO_ACTIVO, valor=1), TiendaConfig(clave=wt.CLAVE_PISO, valor=2)])
    for item_id in (9100, 9101):
        _seed(db, item_id, participa=True)
        _pricing(db, item_id).porcentaje_markup_web = 1.5
        db.flush()
        wt.recalcular_precios_web(db, [item_id], wt.MOTIVO_N, forzar=True)
    db.commit()
    assert _markup_web(db, 9100) == _markup_web(db, 9101) == pytest.approx(2, abs=0.01)


def _markup_web(db, item_id: int) -> float:
    return _estado(db, item_id)["markup_web"]


def _bajo_piso(client, conn, porcentaje: float = 1) -> dict:
    planned = plan(client, conn, WEB, [{"item_id": 9100, "porcentaje_markup": porcentaje}])
    _, result = apply(client, conn, WEB, planned)
    assert result["resumen"] == {"ok": 1}, result
    return planned


def _guardar_en_pantalla(client, headers, n: float = 1) -> None:
    params = {"participa": "true", "porcentaje_markup": n}
    response = client.patch("/api/productos/9100/web-transferencia", params=params, headers=headers)
    assert response.status_code == 200, response.text


def _cambia_el_costo(db) -> None:
    db.query(ProductoERP).filter(ProductoERP.item_id.in_([9100, 9101])).update({"costo": COSTO * 1.2})
    db.commit()


def test_an_order_under_the_floor_is_warned_and_saved_at_the_number_asked(mcp_client, conn, db, con_piso):
    planned = _bajo_piso(mcp_client, conn)
    [fila] = planned["filas"]
    assert "bajo_piso" in fila["aviso"] and "debajo del piso de 2%" in fila["aviso"]
    assert planned["cambios_grandes"]
    assert _markup_web(db, 9100) == pytest.approx(1, abs=0.01)
    assert _estado(db, 9100)["web"] == fila["despues"]["precio"]


def test_an_order_over_the_floor_is_not_an_exception(mcp_client, conn, db, con_piso):
    planned = _bajo_piso(mcp_client, conn, 16)
    assert "bajo_piso" not in (planned["filas"][0].get("aviso") or "")
    assert wt.con_orden_bajo_piso(db, [9100]) == set()


@pytest.mark.parametrize("pasada", ["costo", "dolar", "clasica"])
def test_a_recompute_keeps_the_order_and_the_floor_of_the_others(mcp_client, conn, db, con_piso, pasada):
    _bajo_piso(mcp_client, conn)
    antes = _estado(db, 9100)["web"]
    _cambia_el_costo(db)
    if pasada == "costo":
        wt.recalcular_precios_web(db, [9100, 9101], wt.MOTIVO_COSTO_SI)
    elif pasada == "dolar":
        wt.invalidar_firma(db)
        wt.recalcular_si_cambio_global(db)
    else:
        wt.recalcular_tras_cambio_de_precio(db, [9100, 9101], wt.MOTIVO_CLASICA)
    db.commit()
    assert _estado(db, 9100)["web"] > antes * 1.15  # it was recomputed, not frozen
    assert _markup_web(db, 9100) == pytest.approx(1, abs=0.01)
    assert _markup_web(db, 9101) == pytest.approx(2, abs=0.01)


def test_a_save_on_the_screen_ends_the_exception(mcp_client, conn, db, con_piso, admin_auth_headers):
    _bajo_piso(mcp_client, conn)
    _guardar_en_pantalla(mcp_client, admin_auth_headers)
    assert _markup_web(db, 9100) == pytest.approx(2, abs=0.01)
    assert wt.con_orden_bajo_piso(db, [9100]) == set()


def test_the_bulk_calculation_ends_the_exception(
    mcp_client, conn, db, con_piso, admin_auth_headers, rol_admin, grant_permiso
):
    grant_permiso(rol_admin, "productos.calcular_web_masivo")
    _bajo_piso(mcp_client, conn)
    body = {"porcentaje_con_precio": 1, "porcentaje_sin_precio": 1, "item_ids": [9100]}
    response = mcp_client.post("/api/productos/calcular-web-masivo", json=body, headers=admin_auth_headers)
    assert response.status_code == 200, response.text
    assert _markup_web(db, 9100) == pytest.approx(2, abs=0.01)


def test_clearing_every_web_price_ends_the_exception(
    mcp_client, conn, db, con_piso, admin_auth_headers, rol_admin, grant_permiso
):
    grant_permiso(rol_admin, "admin.limpieza_masiva")
    _bajo_piso(mcp_client, conn)
    response = mcp_client.post("/api/productos/limpiar-web-transferencia", headers=admin_auth_headers)
    assert response.status_code == 200, response.text
    assert wt.con_orden_bajo_piso(db, [9100]) == set()


def test_undo_goes_back_to_the_floor_and_ends_the_exception(mcp_client, conn, db, con_piso):
    before = _estado(db, 9100)
    planned = _bajo_piso(mcp_client, conn)
    deshacer(mcp_client, conn, planned["plan_id"])
    assert _estado(db, 9100) == before
    assert wt.con_orden_bajo_piso(db, [9100]) == set()


@pytest.mark.parametrize(("campo", "motivo"), [("costo", "sin_costo"), ("iva", "sin_iva")])
def test_undo_of_a_web_price_that_cannot_be_recomputed_puts_the_old_one_back(
    mcp_client, conn, db, con_piso, campo, motivo
):
    """The price moved since (so it would be recomputed) and the product then lost its cost or VAT."""
    before = _estado(db, 9100)
    planned = _bajo_piso(mcp_client, conn)
    _cambia_el_costo(db)
    wt.recalcular_precios_web(db, [9100], wt.MOTIVO_COSTO_SI)
    db.query(ProductoERP).filter_by(item_id=9100).update({campo: None})
    db.commit()
    movido = _estado(db, 9100)["web"]
    undo = {"modo": "plan", "motivo": "x", "deshacer_plan_id": planned["plan_id"]}
    _, body = write_call(mcp_client, conn.headers, "accion_deshacer", undo)
    _, result = apply(mcp_client, conn, "accion_deshacer", body)
    [fila] = result["resultados"]
    assert fila["resultado"] == "ok", result
    assert "precio de antes" in fila["detalle"] and motivo in fila["detalle"]
    assert _estado(db, 9100) == before and before["web"] != movido
    ultimo = db.query(WebTransferenciaCambio).filter_by(item_id=9100).order_by(WebTransferenciaCambio.id.desc()).first()
    assert (float(ultimo.precio_anterior), float(ultimo.precio_nuevo)) == (movido, before["web"])


def test_undo_of_a_later_order_goes_back_to_the_exception(mcp_client, conn, db, con_piso):
    _bajo_piso(mcp_client, conn)
    before = _estado(db, 9100)
    planned = _bajo_piso(mcp_client, conn, 30)
    deshacer(mcp_client, conn, planned["plan_id"])
    assert _estado(db, 9100) == before
    _cambia_el_costo(db)
    wt.recalcular_precios_web(db, [9100], wt.MOTIVO_COSTO_SI)
    db.commit()
    assert _markup_web(db, 9100) == pytest.approx(1, abs=0.01)


def test_undo_does_not_overwrite_a_save_that_went_back_to_the_floor(mcp_client, conn, db, con_piso, admin_auth_headers):
    planned = _bajo_piso(mcp_client, conn)
    _guardar_en_pantalla(mcp_client, admin_auth_headers)
    undo = {"modo": "plan", "motivo": "x", "deshacer_plan_id": planned["plan_id"]}
    _, body = write_call(mcp_client, conn.headers, "accion_deshacer", undo)
    assert body["filas"][0]["estado"] == "bloqueada" and "cambió desde la acción" in body["filas"][0]["detalle"]


# ---------------------------------------------------------------- the price moved: a fresh plan, not a dead end


def test_a_moved_value_returns_a_fresh_plan_ready_to_confirm(mcp_client, conn, db):
    for item_id in (9100, 9101):
        _seed(db, item_id)
    items = [{"item_id": i, "markup_sugerido": 7} for i in (9100, 9101)]
    planned = plan(mcp_client, conn, SUGERIDO, items)
    db.query(MarkupTiendaProducto).filter_by(item_id=9100).update({"markup_sugerido": 6.0})
    db.commit()
    _, result = apply(mcp_client, conn, SUGERIDO, planned)
    assert result["resumen"] == {"rechazada": 1, "ok": 1}
    nuevo = result["plan_nuevo"]
    [fila] = nuevo["filas"]
    assert (fila["objetivo"], fila["antes"]["markup_sugerido"], fila["despues"]["markup_sugerido"]) == ("9100", 6, 7)
    assert nuevo["siguiente_paso"]
    stored = db.query(McpWritePlan).filter_by(plan_id=planned["plan_id"]).one()
    assert "plan_nuevo" not in stored.resultado  # its token is never stored
    _, result = apply(mcp_client, conn, SUGERIDO, nuevo)
    assert result["resumen"] == {"ok": 1} and "plan_nuevo" not in result
    assert _estado(db, 9100)["sugerido"] == 7


def test_a_fresh_plan_of_a_mixed_order_keeps_the_big_change_warning(mcp_client, conn, db, puede_aprobar):
    """A first Clásica in front must not take the warning away from the products that change a price."""
    _seed(db, 3805, clasica=False)
    _seed(db, 9100)
    items = [{"item_id": i, "markup_sugerido": 7} for i in (3805, 9100)]
    planned = plan(mcp_client, conn, SUGERIDO, items, markup_clasica=30)
    for item_id in (3805, 9100):
        db.query(ProductoERP).filter_by(item_id=item_id).update({"costo": COSTO * 1.01})
    db.query(MarkupTiendaProducto).filter_by(item_id=9100).update({"markup_sugerido": 60.0})
    db.commit()
    _, result = apply(mcp_client, conn, SUGERIDO, planned)
    filas = {(f["objetivo"], f["accion"]): f for f in result["plan_nuevo"]["filas"]}
    assert ("3805", "precio_primera_clasica") in filas, result
    assert guards.AVISO_BAJA in filas[("9100", "tienda_sugerido")]["aviso"]


def test_a_plan_that_cannot_be_planned_again_still_returns_what_was_written(mcp_client, conn, db, monkeypatch):
    from app.mcp.write import families

    for item_id in (9100, 9101):
        _seed(db, item_id)
    planned = plan(mcp_client, conn, SUGERIDO, [{"item_id": i, "markup_sugerido": 7} for i in (9100, 9101)])
    db.query(MarkupTiendaProducto).filter_by(item_id=9100).update({"markup_sugerido": 6.0})
    db.commit()

    async def broken(ctx, row):
        raise KeyError("pedido")  # a plan stored before this version

    monkeypatch.setattr(families, "replan", broken)
    _, result = apply(mcp_client, conn, SUGERIDO, planned)
    assert result["resumen"] == {"rechazada": 1, "ok": 1} and "plan_nuevo" not in result


def test_a_product_without_commission_is_refused_at_plan_time(mcp_client, conn, db):
    """The save would refuse it after the yes."""
    _seed(db, 9100)
    db.query(ComisionBase).delete()
    db.commit()
    planned = plan(mcp_client, conn, "precio_lista_cambiar", [{"item_id": 9100, "precio": 2_000_000}])
    assert planned["plan_id"] is None and planned["filas"][0]["detalle"].startswith("sin_comision"), planned


# ---------------------------------------------------------------- undo: everything, exactly, in one go


def _estado(db, item_id: int) -> dict[str, Any]:
    """Every stored value a price order can move, and whether the product has a Tienda row of its own."""
    pricing = _pricing(db, item_id)
    fila = db.query(MarkupTiendaProducto).filter_by(item_id=item_id).first()

    def num(value: Any) -> float | None:
        return None if value is None else float(value)

    return {
        "clasica": num(pricing.precio_lista_ml),
        "cuotas": [num(getattr(pricing, f"precio_{c}_cuotas")) for c in (3, 6, 9, 12)],
        "markup_calculado": num(pricing.markup_calculado),
        "participa": pricing.participa_web_transferencia,
        "n": num(pricing.porcentaje_markup_web),
        "preservar": pricing.preservar_porcentaje_web,
        "sigue": pricing.web_transf_sigue_clasica,
        "web": num(pricing.precio_web_transferencia),
        "markup_web": num(pricing.markup_web_real),
        "fila": fila is not None,
        "sugerido": fila.markup_sugerido if fila else None,
        "gremio": fila.markup_porcentaje if fila else None,
    }


def deshacer(client, conn, plan_id: str) -> dict:
    args = {"modo": "plan", "motivo": "me equivoqué", "deshacer_plan_id": plan_id}
    result, planned = write_call(client, conn.headers, "accion_deshacer", args)
    assert result["isError"] is False, planned
    assert planned["resumen"]["bloqueadas"] == 0, planned["filas"]
    _, result = apply(client, conn, "accion_deshacer", planned)
    assert set(result["resumen"]) == {"ok"}, result
    return planned


@pytest.mark.parametrize("sigue", [True, False])
def test_undo_of_the_pair_leaves_no_clasica_and_no_sugerido(mcp_client, conn, db, puede_aprobar, sigue):
    ids = (3805, 4730)
    for item_id in ids:
        _seed(db, item_id, clasica=False, participa=True)
        pricing = _pricing(db, item_id)
        pricing.precio_6_cuotas, pricing.web_transf_sigue_clasica = 777.0, sigue
        db.commit()
    before = {i: _estado(db, i) for i in ids}
    assert before[3805]["web"] and not before[3805]["fila"]
    items = [{"item_id": i, "markup_sugerido": 7} for i in ids]
    planned = plan(mcp_client, conn, SUGERIDO, items, markup_clasica=30)
    _, result = apply(mcp_client, conn, SUGERIDO, planned)
    assert result["resumen"] == {"ok": 4}
    applied = {i: _estado(db, i) for i in ids}
    assert applied[3805]["clasica"] and applied[3805]["cuotas"][1] != 777.0
    assert (applied[3805]["web"] != before[3805]["web"]) is sigue

    undone = deshacer(mcp_client, conn, planned["plan_id"])
    # Each Sugerido goes back before its Clásica.
    assert [f["accion"] for f in undone["filas"]] == ["tienda_sugerido", "precio_primera_clasica"] * 2
    assert {i: _estado(db, i) for i in ids} == before

    again = deshacer(mcp_client, conn, undone["plan_id"])  # and an undo can be undone
    assert len(again["filas"]) == 4
    redone = {i: _estado(db, i) for i in ids}
    assert [redone[i]["clasica"] for i in ids] == [applied[i]["clasica"] for i in ids]
    assert [redone[i]["cuotas"] for i in ids] == [applied[i]["cuotas"] for i in ids]
    assert [redone[i]["sugerido"] for i in ids] == [7, 7]


CARGAS = {
    "clasica_primera_carga": {"items": [{"item_id": 3805, "markup": 30}]},
    "precio_lista_cambiar": {"items": [{"item_id": 3805, "precio": 2_000_000}]},
}


def _primera_clasica(client, conn, db, tool: str = "clasica_primera_carga") -> dict:
    _seed(db, 3805, clasica=False)
    planned = plan(client, conn, tool, **CARGAS[tool])
    assert planned["filas"][0]["despues"]["costo"] == COSTO  # shown to whoever approves it
    _, result = apply(client, conn, tool, planned)
    assert result["resumen"] == {"ok": 1}, result
    return planned


@pytest.mark.parametrize("tool", list(CARGAS))
def test_undo_of_a_first_clasica_does_not_erase_a_cuota_edited_since(mcp_client, conn, db, puede_aprobar, tool):
    planned = _primera_clasica(mcp_client, conn, db, tool)
    _pricing(db, 3805).precio_6_cuotas = 888.0
    db.commit()
    args = {"modo": "plan", "motivo": "x", "deshacer_plan_id": planned["plan_id"]}
    _, body = write_call(mcp_client, conn.headers, "accion_deshacer", args)
    assert body["plan_id"] is None and "cuotas" in body["filas"][0]["detalle"], body
    assert float(_pricing(db, 3805).precio_6_cuotas) == 888.0


def test_undo_of_a_first_clasica_stored_without_cuotas_takes_the_ones_it_set(mcp_client, conn, db, puede_aprobar):
    """Actions written before the snapshot had cuotas: the ones the load calculated go away with its Clásica."""
    planned = _primera_clasica(mcp_client, conn, db)
    action = db.query(McpWriteAction).filter_by(plan_id=planned["plan_id"]).one()
    action.antes = {"lista": "web", "precio": None}
    db.commit()
    deshacer(mcp_client, conn, planned["plan_id"])
    assert _estado(db, 3805)["clasica"] is None and _estado(db, 3805)["cuotas"] == [None] * 4


def test_a_clasica_refused_for_another_reason_does_not_offer_the_same_plan_again(
    mcp_client, conn, db, rol_admin, puede_aprobar
):
    _seed(db, 3805, clasica=False)
    planned = plan(mcp_client, conn, SUGERIDO, [{"item_id": 3805, "markup_sugerido": 7}], markup_clasica=30)
    permiso = db.query(Permiso).filter_by(codigo="productos.aplicar_markup_masivo").one()
    db.query(RolPermisoBase).filter_by(rol_id=rol_admin.id, permiso_id=permiso.id).delete()
    db.commit()
    _, result = apply(mcp_client, conn, SUGERIDO, planned)
    assert [r["resultado"] for r in result["resultados"]] == ["denegada", "rechazada"], result
    assert "plan_nuevo" not in result


def test_undo_of_a_sugerido_puts_back_the_products_own_or_its_brands(mcp_client, conn, db):
    _seed(db, 9100)
    _seed(db, 9101)
    db.query(MarkupTiendaProducto).filter_by(item_id=9101).update({"markup_sugerido": None, "notas": "a mano"})
    db.commit()
    before = {i: _estado(db, i) for i in (9100, 9101)}
    planned = plan(mcp_client, conn, SUGERIDO, [{"item_id": i, "markup_sugerido": 9} for i in (9100, 9101)])
    _, result = apply(mcp_client, conn, SUGERIDO, planned)
    assert result["resumen"] == {"ok": 2}
    deshacer(mcp_client, conn, planned["plan_id"])
    assert {i: _estado(db, i) for i in (9100, 9101)} == before
    assert before[9101]["fila"] and before[9101]["sugerido"] is None  # the row that was there stays


def test_undo_of_web_transferencia_restores_price_and_switches(mcp_client, conn, db):
    _seed(db, 9200, participa=True)
    _seed(db, 9201)
    before = {i: _estado(db, i) for i in (9200, 9201)}
    items = [{"item_id": 9200, "porcentaje_markup": -20}, {"item_id": 9201, "porcentaje_markup": 14, "activar": True}]
    planned = plan(mcp_client, conn, WEB, items)
    _, result = apply(mcp_client, conn, WEB, planned)
    assert result["resumen"] == {"ok": 2}
    deshacer(mcp_client, conn, planned["plan_id"])
    assert {i: _estado(db, i) for i in (9200, 9201)} == before


def test_undo_of_web_transferencia_after_the_cost_moved_recomputes_the_old_percentage(mcp_client, conn, db):
    _seed(db, 9200, participa=True)
    planned = plan(mcp_client, conn, WEB, [{"item_id": 9200, "porcentaje_markup": -20}])
    apply(mcp_client, conn, WEB, planned)
    db.query(ProductoERP).filter_by(item_id=9200).update({"costo": COSTO * 2})
    db.commit()
    wt.recalcular_precios_web(db, [9200], wt.MOTIVO_COSTO_SI, forzar=True)
    db.commit()
    deshacer(mcp_client, conn, planned["plan_id"])
    estado = _estado(db, 9200)
    assert estado["n"] == 12.0
    assert estado["web"] == wt.precio_web_previsto(db, 9200, 12.0).precio


def test_undo_of_a_value_edited_since_is_still_refused(mcp_client, conn, db):
    _seed(db, 9100)
    planned = plan(mcp_client, conn, SUGERIDO, [{"item_id": 9100, "markup_sugerido": 9}])
    apply(mcp_client, conn, SUGERIDO, planned)
    db.query(MarkupTiendaProducto).filter_by(item_id=9100).update({"markup_sugerido": 11.0})
    db.commit()
    args = {"modo": "plan", "motivo": "x", "deshacer_plan_id": planned["plan_id"]}
    _, body = write_call(mcp_client, conn.headers, "accion_deshacer", args)
    assert body["plan_id"] is None and "cambió desde la acción" in body["filas"][0]["detalle"]


@pytest.mark.parametrize(
    ("tool", "args", "campo"),
    [
        ("precio_lista_cambiar", {"items": [{"item_id": 3805, "precio": 2_000_000}]}, "precio_lista_ml"),
        (
            "precio_lista_cambiar",
            {"items": [{"item_id": 3805, "precio": 2_000_000}], "lista_tipo": "pvp"},
            "precio_pvp",
        ),
        (
            "precio_cuotas_cambiar",
            {"items": [{"item_id": 3805, "tipo_cuota": "6", "precio": 2_000_000}]},
            "precio_6_cuotas",
        ),
        ("precios_markup_masivo", {"item_ids": [3805], "markup_objetivo": 30}, "precio_lista_ml"),
        ("clasica_primera_carga", {"items": [{"item_id": 3805, "markup": 30}]}, "precio_lista_ml"),
    ],
)
def test_first_loads_of_every_list_pass_and_can_be_undone(mcp_client, conn, db, puede_aprobar, tool, args, campo):
    _seed(db, 3805, clasica=False)
    before = _estado(db, 3805)
    result, planned = write_call(mcp_client, conn.headers, tool, {"modo": "plan", "motivo": "x", **args})
    assert result["isError"] is False and planned["filas"][0]["estado"] == "lista", planned
    assert "primera_carga" in planned["filas"][0]["aviso"] and "requiere_aprobacion" not in planned
    _, result = apply(mcp_client, conn, tool, planned)
    assert result["resumen"] == {"ok": 1}, result
    assert float(getattr(_pricing(db, 3805), campo)) == planned["filas"][0]["despues"]["precio"]
    deshacer(mcp_client, conn, planned["plan_id"])
    assert getattr(_pricing(db, 3805), campo) is None
    assert _estado(db, 3805) == before


# ---------------------------------------------------------------- Web Transferencia first loads


def test_web_first_load_of_a_participating_product_without_price(mcp_client, conn, db):
    _seed(db, 9501, participa=True)
    pricing = _pricing(db, 9501)
    pricing.precio_web_transferencia = pricing.markup_web_real = None
    db.commit()
    planned = plan(mcp_client, conn, WEB, [{"item_id": 9501, "porcentaje_markup": 14}], {"max_cambio_pct": 5})
    [fila] = planned["filas"]
    assert fila["estado"] == "lista" and fila["cambios_pct"] is None
    assert fila["aviso"].startswith("primera_carga")
    _, result = apply(mcp_client, conn, WEB, planned)
    assert result["resumen"] == {"ok": 1}
    assert float(_pricing(db, 9501).precio_web_transferencia) == fila["despues"]["precio"]


@pytest.mark.parametrize("con_fila", [True, False])
def test_web_participation_is_turned_on_only_when_the_order_asks(mcp_client, conn, db, con_fila):
    _seed(db, 9502)
    if con_fila:
        _pricing(db, 9502).preservar_porcentaje_web = True
    else:
        db.query(ProductoPricing).filter_by(item_id=9502).delete()
    db.commit()
    item = {"item_id": 9502, "porcentaje_markup": 14}
    blocked = plan(mcp_client, conn, WEB, [item])
    assert blocked["filas"][0]["detalle"].startswith("no_participa") and "activar" in blocked["filas"][0]["detalle"]

    planned = plan(mcp_client, conn, WEB, [{**item, "activar": True}])
    [fila] = planned["filas"]
    assert fila["estado"] == "lista", fila
    assert (fila["antes"]["participa"], fila["despues"]["participa"]) == (False, True)
    assert "activa_web_transferencia" in fila["aviso"] and "primera_carga" in fila["aviso"]
    _, result = apply(mcp_client, conn, WEB, planned)
    assert result["resumen"] == {"ok": 1}, result
    pricing = _pricing(db, 9502)
    assert pricing.participa_web_transferencia is True and pricing.preservar_porcentaje_web is con_fila
    assert pricing.web_transf_sigue_clasica is True
    assert float(pricing.precio_web_transferencia) == fila["despues"]["precio"]
    assert db.query(WebTransferenciaCambio).filter_by(item_id=9502).count() == 1


# ---------------------------------------------------------------- what is not a limit on the price stays


@pytest.mark.parametrize(("tool", "extra"), [(SUGERIDO, {"markup_sugerido": 7}), (WEB, {"porcentaje_markup": 7})])
def test_a_product_without_cost_cannot_be_calculated(mcp_client, conn, db, tool, extra):
    _seed(db, 9601, costo=0, clasica=False)
    _pricing(db, 9601).participa_web_transferencia = True
    db.commit()
    planned = plan(mcp_client, conn, tool, [{"item_id": 9601, **extra}])
    assert planned["plan_id"] is None
    assert planned["filas"][0]["detalle"].startswith("sin_costo") and "costo" in planned["filas"][0]["detalle"]


def test_a_sugerido_that_gives_no_price_is_blocked(mcp_client, conn, db):
    _seed(db, 9602)
    planned = plan(mcp_client, conn, SUGERIDO, [{"item_id": 9602, "markup_sugerido": -100}])
    assert planned["filas"][0]["detalle"] is None  # total -80 %: a price, however low
    db.query(ProductoPricing).filter_by(item_id=9602).update({"markup_calculado": -10.0})
    db.commit()
    planned = plan(mcp_client, conn, SUGERIDO, [{"item_id": 9602, "markup_sugerido": -100}])  # total -110 %
    assert planned["plan_id"] is None and planned["filas"][0]["detalle"].startswith("precio_invalido")


def test_the_c1_band_is_a_warning_on_prices(mcp_client, conn, db, monkeypatch):
    _seed(db, 9603)
    monkeypatch.setattr(criteria, "band_for", lambda db_, target: (30.0, 40.0))
    planned = plan(mcp_client, conn, SUGERIDO, [{"item_id": 9603, "markup_sugerido": 8}])
    [fila] = planned["filas"]
    assert fila["estado"] == "lista"
    assert fila["aviso"] == "fuera_de_banda: markup previsto 28.00% fuera de la banda C1 30%..40%"
    assert [g["objetivo"] for g in planned["cambios_grandes"]] == ["9603"]


# ---------------------------------------------------------------- what the assistant reads


def test_the_tools_and_instructions_announce_no_limits(mcp_client, conn):
    listed = {t["name"]: t for t in rpc(mcp_client, conn.headers, "tools/list").json()["result"]["tools"]}
    precios = [
        "precio_lista_cambiar",
        "precios_markup_masivo",
        "precio_cuotas_cambiar",
        "precio_mayorista_cambiar",
        SUGERIDO,
        WEB,
        "clasica_primera_carga",
    ]
    for name in precios:
        text = listed[name]["description"]
        assert "sin tope" in text.lower(), name
        assert "máximo -10" not in text and "+100%" not in text, name
        limites = listed[name]["inputSchema"]["properties"]["limites"]["description"]
        assert "opcional" in limites.lower() and "faltan_limites" not in limites
    assert "activar" in listed[WEB]["inputSchema"]["properties"]["items"]["items"]["properties"]
    init = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}
    instructions = rpc(mcp_client, conn.headers, "initialize", init).json()["result"]["instructions"]
    assert "never drops more" not in instructions and "+100%" not in instructions
    assert "no fixed limits" in instructions and "never invent" in instructions


# ---------------------------------------------------------------- an EXISTING list: cuotas and what moves with it


def _con_precio(db, item_id: int = 9100, participa: bool = False) -> None:
    """A product whose Clásica and PVP, with their cuotas, were loaded on the screens."""
    _seed(db, item_id, participa=participa)
    pricing = _pricing(db, item_id)
    for campo in ("precio_lista_ml", "precio_pvp"):
        setattr(pricing, campo, 2_000_000.0)
    for cuota in (3, 6, 9, 12):
        setattr(pricing, f"precio_{cuota}_cuotas", 2_100_000.0 + cuota)
        setattr(pricing, f"precio_pvp_{cuota}_cuotas", 2_200_000.0 + cuota)
    db.flush()
    wt.recalcular_tras_cambio_de_precio(db, [item_id], wt.MOTIVO_CLASICA)
    db.commit()


def _precios(db, item_id: int = 9100) -> dict[str, float | None]:
    pricing = _pricing(db, item_id)
    campos = [f"precio_{p}{c}_cuotas" for p in ("", "pvp_") for c in (3, 6, 9, 12)]
    campos += ["precio_lista_ml", "precio_pvp", "precio_web_transferencia"]
    return {c: None if getattr(pricing, c) is None else float(getattr(pricing, c)) for c in campos}


CAMBIOS = [
    ("precio_lista_cambiar", {"items": [{"item_id": 9100, "precio": 1_900_000}]}, "precio_6_cuotas"),
    (
        "precio_lista_cambiar",
        {"items": [{"item_id": 9100, "precio": 1_900_000}], "lista_tipo": "pvp"},
        "precio_pvp_6_cuotas",
    ),
    ("precios_markup_masivo", {"item_ids": [9100], "markup_objetivo": 25}, "precio_6_cuotas"),
]


def _cambiar(client, conn, tool: str, args: dict) -> dict:
    result, planned = write_call(client, conn.headers, tool, {"modo": "plan", "motivo": "x", **args})
    assert result["isError"] is False and planned["filas"][0]["estado"] == "lista", planned
    _, applied = apply(client, conn, tool, planned)
    assert applied["resumen"] == {"ok": 1}, applied
    return planned


@pytest.mark.parametrize(("tool", "args", "campo"), CAMBIOS)
def test_undo_of_an_existing_list_does_not_erase_a_cuota_edited_since(mcp_client, conn, db, tool, args, campo):
    _con_precio(db)
    planned = _cambiar(mcp_client, conn, tool, args)
    setattr(_pricing(db, 9100), campo, 888.0)
    db.commit()
    editado = _precios(db)
    undo = {"modo": "plan", "motivo": "x", "deshacer_plan_id": planned["plan_id"]}
    _, body = write_call(mcp_client, conn.headers, "accion_deshacer", undo)
    [fila] = body["filas"]
    assert body["plan_id"] is None and fila["estado"] == "bloqueada", body
    assert "cuotas cambiaron desde la acción" in fila["detalle"] and "6 cuotas: ahora 888" in fila["detalle"]
    assert _precios(db) == editado and editado[campo] == 888.0


@pytest.mark.parametrize(("tool", "args", "campo"), CAMBIOS)
def test_a_cuota_edited_between_the_undo_plan_and_its_yes_stays(mcp_client, conn, db, tool, args, campo):
    _con_precio(db)
    planned = _cambiar(mcp_client, conn, tool, args)
    undo = {"modo": "plan", "motivo": "x", "deshacer_plan_id": planned["plan_id"]}
    _, body = write_call(mcp_client, conn.headers, "accion_deshacer", undo)
    setattr(_pricing(db, 9100), campo, 888.0)
    db.commit()
    editado = _precios(db)
    _, result = apply(mcp_client, conn, "accion_deshacer", body)
    assert result["resumen"] == {"rechazada": 1} and "cuotas cambiaron" in result["resultados"][0]["detalle"]
    assert _precios(db) == editado


@pytest.mark.parametrize(("tool", "args", "campo"), CAMBIOS)
def test_undo_of_an_existing_list_nobody_touched_restores_every_price(mcp_client, conn, db, tool, args, campo):
    _con_precio(db, participa=True)
    before = _precios(db)
    planned = _cambiar(mcp_client, conn, tool, args)
    assert _precios(db)[campo] != before[campo]
    deshacer(mcp_client, conn, planned["plan_id"])
    assert _precios(db) == before


def _texto(valor: float) -> str:
    return f"{valor:.2f}".removesuffix(".00")


@pytest.mark.parametrize("sigue", [True, False])
@pytest.mark.parametrize(("tool", "args", "campo"), CAMBIOS)
def test_the_plan_tells_the_cuotas_and_web_price_that_move_with_the_list(
    mcp_client, conn, db, tool, args, campo, sigue
):
    """The prediction is what the real endpoint then writes, to the cent."""
    _con_precio(db, participa=True)
    _pricing(db, 9100).web_transf_sigue_clasica = sigue
    db.commit()
    before = _precios(db)
    planned = _cambiar(mcp_client, conn, tool, args)
    after = _precios(db)
    texto = planned["filas"][0]["tambien_cambia"]
    prefijo = campo.removesuffix("6_cuotas")
    for cuota in (3, 6, 9, 12):
        columna = f"{prefijo}{cuota}_cuotas"
        assert f"{cuota}: {_texto(before[columna])} → {_texto(after[columna])}" in texto, texto
    web = "precio_web_transferencia"
    assert ("Web Transferencia" in texto) is (sigue and "pvp" not in campo)
    if "Web Transferencia" in texto:
        assert f"Web Transferencia: {_texto(before[web])} → {_texto(after[web])}" in texto
    else:
        assert after[web] == before[web]


def test_a_first_clasica_tells_its_cuotas_too(mcp_client, conn, db, puede_aprobar):
    planned = _primera_clasica(mcp_client, conn, db)
    cuotas = _estado(db, 3805)["cuotas"]
    assert f"3: sin precio → {_texto(cuotas[0])}" in planned["filas"][0]["tambien_cambia"]


# ---------------------------------------------------------------- undo of a Clásica whose Web Transferencia follows


def _deshacer_sin(client, conn, db, plan_id: str, item_id: int, campo: str | None) -> dict:
    """Undo the plan after the product lost `campo` (its cost or VAT); the undone row."""
    if campo is not None:
        db.query(ProductoERP).filter_by(item_id=item_id).update({campo: None})
        db.commit()
    undo = {"modo": "plan", "motivo": "x", "deshacer_plan_id": plan_id}
    _, body = write_call(client, conn.headers, "accion_deshacer", undo)
    _, result = apply(client, conn, "accion_deshacer", body)
    [fila] = result["resultados"]
    assert fila["resultado"] == "ok", result
    return fila


@pytest.mark.parametrize(("tool", "args"), [(c[0], c[1]) for c in CAMBIOS if "pvp" not in c[2]])
def test_undo_of_a_clasica_tells_that_the_web_price_was_not_recomputed(mcp_client, conn, db, tool, args):
    _con_precio(db, participa=True)
    before = _precios(db)
    planned = _cambiar(mcp_client, conn, tool, args)
    web = _precios(db)["precio_web_transferencia"]
    fila = _deshacer_sin(mcp_client, conn, db, planned["plan_id"], 9100, "costo")
    assert "Web Transferencia" in fila["detalle"] and "no se recalculó" in fila["detalle"]
    assert "no tiene costo" in fila["detalle"] and _texto(web) in fila["detalle"]
    assert _precios(db) == {**before, "precio_web_transferencia": web}
    accion = db.query(McpWriteAction).get(fila["nueva_accion_id"])
    assert accion.detalle == fila["detalle"]  # what Acciones IA shows


@pytest.mark.parametrize(("campo", "motivo"), [("costo", "no tiene costo"), ("iva", "no tiene IVA")])
def test_undo_of_a_first_clasica_tells_that_the_web_price_was_not_recomputed(
    mcp_client, conn, db, puede_aprobar, campo, motivo
):
    planned = _primera_clasica(mcp_client, conn, db)
    pricing = _pricing(db, 3805)
    pricing.participa_web_transferencia, pricing.porcentaje_markup_web = True, 12.0
    db.flush()
    wt.recalcular_precios_web(db, [3805], wt.MOTIVO_N, forzar=True)
    db.commit()
    fila = _deshacer_sin(mcp_client, conn, db, planned["plan_id"], 3805, campo)
    assert "no se recalculó" in fila["detalle"] and motivo in fila["detalle"]
    assert _estado(db, 3805)["clasica"] is None


@pytest.mark.parametrize("caso", ["con_costo", "no_sigue", "no_participa", "pvp"])
def test_undo_says_nothing_when_no_web_price_was_left_behind(mcp_client, conn, db, caso):
    _con_precio(db, participa=caso != "no_participa")
    if caso == "no_sigue":
        _pricing(db, 9100).web_transf_sigue_clasica = False
        db.commit()
    tool, args, _ = CAMBIOS[1] if caso == "pvp" else CAMBIOS[0]
    planned = _cambiar(mcp_client, conn, tool, args)
    fila = _deshacer_sin(mcp_client, conn, db, planned["plan_id"], 9100, None if caso == "con_costo" else "costo")
    assert not fila["detalle"]


def test_a_failed_check_of_the_web_price_does_not_turn_the_undo_into_an_error(mcp_client, conn, db, monkeypatch):
    from app.mcp.write import live

    def falla(*args: Any) -> None:
        raise RuntimeError("boom")

    _con_precio(db, participa=True)
    before = _precios(db)
    planned = _cambiar(mcp_client, conn, *CAMBIOS[0][:2])
    monkeypatch.setattr(live, "web_sin_recalcular", falla)
    fila = _deshacer_sin(mcp_client, conn, db, planned["plan_id"], 9100, None)
    assert "no se pudo comprobar" in fila["detalle"] and _precios(db) == before


def test_undo_tells_a_following_web_price_that_never_had_a_percentage(mcp_client, conn, db):
    _con_precio(db)
    pricing = _pricing(db, 9100)
    pricing.participa_web_transferencia, pricing.porcentaje_markup_web = True, None
    db.commit()
    planned = _cambiar(mcp_client, conn, *CAMBIOS[0][:2])
    fila = _deshacer_sin(mcp_client, conn, db, planned["plan_id"], 9100, None)
    assert "sigue sin precio" in fila["detalle"] and "no tiene % de Web Transferencia" in fila["detalle"]


# ---------------------------------------------------------------- a product without VAT: told when planning


SIN_IVA = [
    ("precio_lista_cambiar", {"items": [{"item_id": 9100, "precio": 1_900_000}]}),
    ("precio_lista_cambiar", {"items": [{"item_id": 9100, "precio": 1_900_000}], "lista_tipo": "pvp"}),
    ("precio_cuotas_cambiar", {"items": [{"item_id": 9100, "tipo_cuota": "6", "precio": 1_900_000}]}),
    ("precios_markup_masivo", {"item_ids": [9100], "markup_objetivo": 25}),
]


def _sin_iva(db) -> None:
    db.query(ProductoERP).filter_by(item_id=9100).update({"iva": None})
    db.commit()


@pytest.mark.parametrize(("tool", "args"), SIN_IVA)
def test_a_product_without_vat_is_refused_when_planning(mcp_client, conn, db, tool, args):
    _con_precio(db)
    _sin_iva(db)
    _, planned = write_call(mcp_client, conn.headers, tool, {"modo": "plan", "motivo": "x", **args})
    [fila] = planned["filas"]
    assert planned["plan_id"] is None and fila["estado"] == "bloqueada", planned
    assert fila["detalle"].startswith("sin_iva") and "Cargalo" in fila["detalle"]


def test_a_first_clasica_without_vat_is_refused_when_planning(mcp_client, conn, db, puede_aprobar):
    _seed(db, 9100, clasica=False)
    _sin_iva(db)
    items = [{"item_id": 9100, "markup": 30}]
    planned = plan(mcp_client, conn, "clasica_primera_carga", items)
    assert planned["filas"][0]["estado"] == "bloqueada" and planned["filas"][0]["detalle"].startswith("sin_iva")


def test_undo_of_a_clasica_that_lost_its_vat_is_blocked_with_the_reason_and_writes_nothing(mcp_client, conn, db):
    _con_precio(db, participa=True)
    planned = _cambiar(mcp_client, conn, *CAMBIOS[0][:2])
    _sin_iva(db)
    before = _precios(db)
    undo = {"modo": "plan", "motivo": "x", "deshacer_plan_id": planned["plan_id"]}
    _, body = write_call(mcp_client, conn.headers, "accion_deshacer", undo)
    assert body["filas"][0]["estado"] == "bloqueada" and body["filas"][0]["detalle"].startswith("sin_iva"), body
    assert _precios(db) == before


def test_a_product_that_loses_its_vat_after_the_plan_is_refused_with_the_reason(mcp_client, conn, db):
    _con_precio(db)
    planned = plan(mcp_client, conn, *CAMBIOS[0][:1], CAMBIOS[0][1]["items"])
    _sin_iva(db)
    before = _precios(db)
    _, result = apply(mcp_client, conn, "precio_lista_cambiar", planned)
    assert result["resumen"] == {"rechazada": 1} and "IVA" in result["resultados"][0]["detalle"], result
    assert _precios(db) == before


def test_undo_of_a_cuota_that_lost_its_vat_is_blocked_with_the_reason_and_writes_nothing(mcp_client, conn, db):
    _con_precio(db)
    items = [{"item_id": 9100, "tipo_cuota": "6", "precio": 1_900_000}]
    planned = _cambiar(mcp_client, conn, "precio_cuotas_cambiar", {"items": items})
    _sin_iva(db)
    before = _precios(db)
    undo = {"modo": "plan", "motivo": "x", "deshacer_plan_id": planned["plan_id"]}
    _, body = write_call(mcp_client, conn.headers, "accion_deshacer", undo)
    assert body["filas"][0]["estado"] == "bloqueada" and body["filas"][0]["detalle"].startswith("sin_iva"), body
    assert _precios(db) == before


@pytest.mark.parametrize(("tool", "args"), sorted(CARGAS.items()))
def test_undo_of_a_first_clasica_works_without_vat_because_it_only_clears(
    mcp_client, conn, db, puede_aprobar, tool, args
):
    _seed(db, 3805, clasica=False)
    planned = _cambiar(mcp_client, conn, tool, args)
    db.query(ProductoERP).filter_by(item_id=3805).update({"iva": None})
    db.commit()
    deshacer(mcp_client, conn, planned["plan_id"])
    db.expire_all()
    assert _pricing(db, 3805).precio_lista_ml is None
