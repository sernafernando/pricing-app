"""S2, S3, S5: kill switch (DB default OFF, env wins), motivo, the order's own optional limits, the warnings on big
price changes and the C1 band (no caps, owner 23/12), and the write rate limit. Rows over a limit of the order are
`bloqueada` with the reason and never applied; refused orders store no plan and write nothing."""

from __future__ import annotations

import pytest

from app.core.config import settings
from app.mcp import loopback
from app.mcp.write import criteria
from app.models.mcp_write import McpWriteAction, McpWritePlan
from app.services.ml_publications import settings_store
from tests.mcp.conftest import WRITE_SCOPE, connect, write_call
from tests.mcp.write_fakes import promo

LIMITES = {"max_items": 10, "max_cambio_pct": 10, "min_markup_pct": 10}


@pytest.fixture()
def conn(mcp_client, writer):
    return connect(mcp_client, writer, scope=WRITE_SCOPE)


def _plan_price(client, conn, items, limites=LIMITES, **extra):
    args = {"modo": "plan", "items": items, "motivo": "ajuste de precios", "limites": limites, **extra}
    return write_call(client, conn.headers, "precio_lista_cambiar", args)


# ---------------------------------------------------------------- kill switch


def test_writes_are_off_by_default(mcp_client, conn, db, fake_app, band_ok):
    fake_app.product(101, 1000.0)
    result, text = _plan_price(mcp_client, conn, [{"item_id": 101, "precio": 1050}])
    assert result["isError"] is True
    assert text.startswith("deshabilitada")
    assert db.query(McpWritePlan).count() == 0


def test_db_switch_turns_writes_on(mcp_client, conn, db, fake_app, band_ok, write_enabled):
    fake_app.product(101, 1000.0)
    _, plan = _plan_price(mcp_client, conn, [{"item_id": 101, "precio": 1050}])
    assert plan["plan_id"]
    assert db.query(McpWritePlan).count() == 1


@pytest.mark.parametrize("env", ["MCP_WRITE_KILL_SWITCH", "ML_PUB_KILL_SWITCH"])
def test_env_kill_switch_wins_over_the_db(mcp_client, conn, db, fake_app, band_ok, write_enabled, monkeypatch, env):
    fake_app.product(101, 1000.0)
    monkeypatch.setattr(settings, env, True)
    result, text = _plan_price(mcp_client, conn, [{"item_id": 101, "precio": 1050}])
    assert result["isError"] is True
    assert "kill switch" in text
    assert db.query(McpWritePlan).count() == 0


def test_switch_off_between_plan_and_apply_writes_nothing(mcp_client, conn, db, fake_app, band_ok, write_enabled):
    fake_app.product(101, 1000.0)
    _, plan = _plan_price(mcp_client, conn, [{"item_id": 101, "precio": 1050}])
    settings_store.set_setting("mcp_write.enabled", False, "test", session=db)
    db.commit()
    result, text = write_call(
        mcp_client,
        conn.headers,
        "precio_lista_cambiar",
        {"modo": "aplicar", "plan_id": plan["plan_id"], "confirm_token": plan["confirm_token"]},
    )
    assert result["isError"] is True and text.startswith("deshabilitada")
    assert fake_app.writes == []
    assert db.query(McpWriteAction).count() == 0


# ---------------------------------------------------------------- motivo and limits


def test_a_price_order_needs_no_limits(mcp_client, conn, db, fake_app, band_ok, write_enabled):
    fake_app.product(101, 1000.0)
    for limites in (None, {}, {"max_items": 3}):
        _, plan = _plan_price(mcp_client, conn, [{"item_id": 101, "precio": 1050}], limites=limites)
        assert plan["filas"][0]["estado"] == "lista" and plan["plan_id"]
        assert "cambios_grandes" not in plan  # +5 %: nothing to look at
    assert fake_app.writes == []


def test_a_promo_order_needs_no_limits(mcp_client, conn, fake_app, band_ok, write_enabled):
    fake_app.promos["MLA1"] = [promo("P1", "SMART", "candidate", 900.0)]
    _, plan = write_call(
        mcp_client,
        conn.headers,
        "promo_aplicar",
        {"modo": "plan", "items": [{"mla": "MLA1", "promotion_id": "P1", "promotion_type": "SMART"}], "motivo": "x"},
    )
    assert plan["filas"][0]["estado"] == "lista", plan


def test_motivo_is_required(mcp_client, conn, fake_app, write_enabled):
    fake_app.product(101, 1000.0)
    result, text = _plan_price(mcp_client, conn, [{"item_id": 101, "precio": 1050}], motivo="  ")
    assert result["isError"] is True and text.startswith("falta_motivo")


def test_an_order_limit_that_is_not_a_number_is_refused(mcp_client, conn, fake_app, write_enabled):
    fake_app.product(101, 1000.0)
    for bad in ({"max_cambio_pct": -1}, {"max_items": 0}, {"min_markup_pct": "diez"}):
        result, text = _plan_price(mcp_client, conn, [{"item_id": 101, "precio": 1050}], limites=bad)
        assert result["isError"] is True and text.startswith("argumentos_invalidos"), bad


def test_zero_price_is_refused_by_the_schema(mcp_client, conn, fake_app, write_enabled):
    fake_app.product(101, 1000.0)
    result, text = _plan_price(mcp_client, conn, [{"item_id": 101, "precio": 0}])
    assert result["isError"] is True and "argumentos_invalidos" in text


# ---------------------------------------------------------------- per row


def test_the_max_cambio_the_person_asked_for_blocks_both_ways(mcp_client, conn, db, fake_app, band_ok, write_enabled):
    fake_app.product(101, 1000.0)
    fake_app.product(102, 1000.0)
    _, plan = _plan_price(mcp_client, conn, [{"item_id": 101, "precio": 1120}, {"item_id": 102, "precio": 880}])
    assert plan["plan_id"] is None and plan["confirm_token"] is None
    assert [f["estado"] for f in plan["filas"]] == ["bloqueada", "bloqueada"]
    assert plan["filas"][0]["detalle"].startswith(
        "max_cambio_pct: cambio de +12.00% supera 10% (es un límite de esta orden"
    )
    assert plan["filas"][1]["detalle"].startswith(
        "max_cambio_pct: cambio de -12.00% supera 10% (es un límite de esta orden"
    )
    assert plan["filas"][0]["cambios_pct"] == [12.0]
    assert db.query(McpWritePlan).count() == 0


def _apply_price(client, conn, plan):
    args = {"modo": "aplicar", "plan_id": plan["plan_id"], "confirm_token": plan["confirm_token"]}
    return write_call(client, conn.headers, "precio_lista_cambiar", args)


def test_big_changes_are_listed_first_and_apply_after_confirm(
    mcp_client, conn, db, fake_app, band_ok, write_enabled, writer
):
    """Owner 23/12: no caps. Any increase or decrease passes plan + confirm_token; over 10% it is marked and listed
    first, the biggest on top, with old price, new price, % and markup."""
    for item_id in (101, 102, 103, 104):
        fake_app.product(item_id, 1000.0)
    precios = {101: 1050, 102: 1150, 103: 600, 104: 2500}
    items = [{"item_id": i, "precio": p} for i, p in precios.items()]
    _, plan = _plan_price(mcp_client, conn, items, limites=None)
    assert [(f["objetivo"], f["estado"], f["cambios_pct"]) for f in plan["filas"]] == [
        ("104", "lista", [150.0]),
        ("103", "lista", [-40.0]),
        ("102", "lista", [15.0]),
        ("101", "lista", [5.0]),
    ]
    assert [f.get("aviso") for f in plan["filas"]] == [
        "sube_mas_10: sube más del 10% (+150.00%)",
        "baja_mas_10: baja más del 10% (-40.00%)",
        "sube_mas_10: sube más del 10% (+15.00%)",
        None,
    ]
    assert plan["cambios_grandes"][1] == {
        "objetivo": "103",
        "objetivo_label": "COD103 - Producto 103",
        "precio_anterior": 1000.0,
        "precio_nuevo": 600.0,
        "cambio_pct": -40.0,
        "markup": 30.0,
        "aviso": "baja_mas_10: baja más del 10% (-40.00%)",
    }
    assert len(plan["cambios_grandes"]) == 3 and plan["aviso"].startswith("3 fila(s) para mirar")
    assert plan["plan_id"] and plan["confirm_token"]
    assert fake_app.writes == []  # nothing written before the confirm

    _, result = _apply_price(mcp_client, conn, plan)
    assert [r["resultado"] for r in result["resultados"]] == ["ok"] * 4
    audit = {a.objetivo: a for a in db.query(McpWriteAction).all()}
    row = audit["103"]
    assert row.detalle == "baja_mas_10: baja más del 10% (-40.00%)"
    assert row.usuario_id == writer.id and row.connection_id is not None  # who, through which MCP connection
    assert row.antes["precio"] == 1000.0 and row.despues["precio"] == 600.0
    assert audit["101"].detalle is None


def test_order_limits_block_rows(mcp_client, conn, fake_app, band_ok, write_enabled):
    for item in (101, 102, 103, 104):
        fake_app.product(item, 1000.0)
    limites = {"max_items": 1, "max_cambio_pct": 5, "min_markup_pct": 10, "max_baja_pct": 2}
    items = [
        {"item_id": 101, "precio": 1080},  # over max_cambio_pct 5
        {"item_id": 102, "precio": 970},  # baja 3% over max_baja_pct 2
        {"item_id": 103, "precio": 1010},  # ok
        {"item_id": 104, "precio": 1020},  # ok but over max_items 1
    ]
    _, plan = _plan_price(mcp_client, conn, items, limites=limites)
    detalles = [f["detalle"] for f in plan["filas"]]
    assert detalles[0].startswith("max_cambio_pct")
    assert detalles[1].startswith("max_baja_pct")
    assert detalles[2] is None and plan["filas"][2]["estado"] == "lista"
    assert detalles[3].startswith("max_items")
    assert plan["resumen"] == {"listas": 1, "bloqueadas": 3}


def test_min_markup_blocks_a_row(mcp_client, conn, fake_app, band_ok, write_enabled):
    fake_app.product(101, 1000.0)
    fake_app.markup_by_price[1050.0] = 8.0
    _, plan = _plan_price(mcp_client, conn, [{"item_id": 101, "precio": 1050}])
    assert plan["filas"][0]["markup_previsto"] == 8.0
    assert plan["filas"][0]["detalle"].startswith("min_markup_pct")


def test_real_c1_band_from_criteria_warns_outside_only(mcp_client, conn, db, fake_app, write_enabled):
    from decimal import Decimal

    from app.models.ml_hay_mejores_criterios import MlHayMejoresCriterios
    from app.models.publicacion_ml import PublicacionML

    fake_app.product(101, 1000.0)
    fake_app.product(102, 1000.0)
    fake_app.markup_by_price[1050.0] = 30.0
    fake_app.markup_by_price[1040.0] = 22.0
    for item_id, mla in ((101, "MLA9101"), (102, "MLA9102")):
        db.add(PublicacionML(mla=mla, item_id=item_id, pricelist_id=4, activo=True))
        db.add(
            MlHayMejoresCriterios(item_id=mla, c1_activo=True, c1_markup_min=Decimal("20"), c1_markup_max=Decimal("25"))
        )
    db.commit()
    _, plan = _plan_price(mcp_client, conn, [{"item_id": 101, "precio": 1050}, {"item_id": 102, "precio": 1040}])
    assert [f["estado"] for f in plan["filas"]] == ["lista", "lista"]
    assert plan["filas"][0]["aviso"] == "fuera_de_banda: markup previsto 30.00% fuera de la banda C1 20%..25%"
    assert "aviso" not in plan["filas"][1]
    assert [c["objetivo"] for c in plan["cambios_grandes"]] == ["101"]


def test_unreadable_band_is_a_warning_on_a_price(mcp_client, conn, fake_app, write_enabled, monkeypatch):
    def boom(*_args, **_kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(criteria, "get_criterios", boom)
    monkeypatch.setattr(criteria, "mlas_activas", lambda db, item_id: ["MLA9101"])
    fake_app.product(101, 1000.0)
    _, plan = _plan_price(mcp_client, conn, [{"item_id": 101, "precio": 1050}])
    assert plan["filas"][0]["estado"] == "lista"
    assert plan["filas"][0]["aviso"].startswith("banda_no_disponible")


@pytest.mark.parametrize(
    ("band", "aviso"), [((40.0, 50.0), "fuera_de_banda"), (criteria.UNAVAILABLE, "banda_no_disponible")]
)
def test_the_c1_band_is_a_warning_on_a_promo_too(mcp_client, conn, fake_app, write_enabled, monkeypatch, band, aviso):
    fake_app.promos["MLA1"] = [promo("P1", "SMART", "candidate", 900.0)]
    seen = []
    monkeypatch.setattr(criteria, "band_for", lambda db, target: seen.append(target) or band)
    _, plan = write_call(
        mcp_client,
        conn.headers,
        "promo_aplicar",
        {"modo": "plan", "items": [{"mla": "MLA1", "promotion_id": "P1", "promotion_type": "SMART"}], "motivo": "x"},
    )
    assert plan["plan_id"] and plan["filas"][0]["estado"] == "lista"
    assert plan["filas"][0]["aviso"].startswith(aviso)
    assert seen == [{"accion": "promo_aplicar", "objetivo": "MLA1"}]


def _plan_promo(client, conn, tool: str = "promo_aplicar", **extra) -> dict:
    item = {"mla": "MLA1", "promotion_id": "P1", "promotion_type": "SMART"}
    _, plan = write_call(client, conn.headers, tool, {"modo": "plan", "items": [item], "motivo": "x", **extra})
    return plan


@pytest.mark.parametrize(
    ("otras", "antes", "pct"),
    [([], 1000.0, -20.0), ([promo("P0", "SMART", "started", 950.0)], 950.0, -15.7895)],
)
def test_a_promo_tells_how_much_it_moves_the_price(
    mcp_client, conn, fake_app, band_ok, write_enabled, otras, antes, pct
):
    """Against the price of now: the applied promo's, else the price without promo."""
    fake_app.promos["MLA1"] = [promo("P1", "SMART", "candidate", 800.0), *otras]
    plan = _plan_promo(mcp_client, conn)
    [fila] = plan["filas"]
    assert fila["cambios_pct"] == [pct] and fila["antes"]["precio"] == antes
    assert "baja_mas_10" in fila["aviso"]
    assert plan["cambios_grandes"][0]["cambio_pct"] == pct


def test_a_small_promo_change_has_no_big_change_mark(mcp_client, conn, fake_app, band_ok, write_enabled):
    fake_app.promos["MLA1"] = [promo("P1", "SMART", "candidate", 950.0)]
    [fila] = _plan_promo(mcp_client, conn)["filas"]
    assert fila["cambios_pct"] == [-5.0] and not fila.get("aviso")


def test_removing_a_promo_tells_how_much_the_price_goes_up(mcp_client, conn, fake_app, band_ok, write_enabled):
    fake_app.promos["MLA1"] = [promo("P1", "SMART", "started", 800.0)]
    [fila] = _plan_promo(mcp_client, conn, "promo_quitar")["filas"]
    assert fila["cambios_pct"] == [25.0] and "sube_mas_10" in fila["aviso"]


def test_pause_needs_no_markup_nor_band(mcp_client, conn, fake_app, write_enabled):
    fake_app.estados["MLA1"] = "active"
    _, plan = write_call(
        mcp_client,
        conn.headers,
        "publicaciones_estado",
        {"modo": "plan", "status": "paused", "item_ids": ["MLA1"], "motivo": "sin stock", "limites": {"max_items": 1}},
    )
    assert plan["filas"][0]["estado"] == "lista"


def test_write_rate_limit(mcp_client, conn, db, fake_app, band_ok, write_enabled, monkeypatch):
    monkeypatch.setattr(settings, "MCP_WRITE_RATE_LIMIT", "1/minute")
    fake_app.product(101, 1000.0)
    fake_app.product(102, 1000.0)
    plans = [_plan_price(mcp_client, conn, [{"item_id": i, "precio": 1010}])[1] for i in (101, 102)]
    apply = {"modo": "aplicar"}
    _, first = write_call(
        mcp_client,
        conn.headers,
        "precio_lista_cambiar",
        apply | {"plan_id": plans[0]["plan_id"], "confirm_token": plans[0]["confirm_token"]},
    )
    assert first["resultados"][0]["resultado"] == "ok"
    result, text = write_call(
        mcp_client,
        conn.headers,
        "precio_lista_cambiar",
        apply | {"plan_id": plans[1]["plan_id"], "confirm_token": plans[1]["confirm_token"]},
    )
    assert result["isError"] is True and text.startswith("limitada")
    assert len(fake_app.writes_to("set-rapido")) == 1


# ---------------------------------------------------------------- loopback allowlist


@pytest.mark.parametrize(
    ("method", "path", "allowed"),
    [
        ("POST", "/api/promociones/item/MLA1", True),
        ("DELETE", "/api/promociones/item/MLA1", True),
        ("POST", "/api/ml-publications/items/MLA1/status", True),
        ("POST", "/api/precios/set-rapido", True),
        ("POST", "/api/precios/set", False),
        ("PATCH", "/api/pxq/MLA1/tiers/3", True),
        ("DELETE", "/api/pxq/MLA1/tiers/3", False),
        ("POST", "/api/pxq/MLA1/sync", True),
        ("POST", "/api/usuarios", False),
        ("GET", "/api/promociones/item/MLA1", False),
    ],
)
def test_loopback_write_allowlist(method, path, allowed):
    assert loopback.write_allowed(method, path) is allowed


def test_loopback_refuses_a_route_off_the_allowlist():
    import asyncio

    with pytest.raises(ValueError):
        asyncio.run(loopback.send_write("POST", "/api/usuarios", {}, {}, {}))
