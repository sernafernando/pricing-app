"""Verify #2722: through the MCP, the sales dashboards give a user exactly the figures and the rows the screen gives.

(a) With the screen permission but without the figure one, no cost / ganancia / markup comes back: ventas ML without
`ventas_ml.ver_rentabilidad`, Tienda Nube without `ventas_tn.ver_ganancia`, ventas por fuera (and its Rentabilidad
tab) without `ventas_fuera.ver_costo` / `ver_ganancia` / `ver_markup`.
(b) A seller-scoped user (a linked GBP seller, no `ventas_fuera.ver_todos_vendedores`) reads only their own rows.

The real endpoints, the real permission service and the MCP's own pre-check run on Postgres (their SQL is Postgres
only): this module points the suite's `engine` at a throwaway schema built from the ORM. Invented data only."""

from __future__ import annotations

import importlib
import json
import pkgutil
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterator

import pytest
from sqlalchemy import Engine

import app.models
from app.core.database import Base
from app.api.endpoints import ventas_tienda_nube
from app.mcp import lectura
from app.models.ml_venta_metrica import MLVentaMetrica
from app.models.venta_fuera_ml_metrica import VentaFueraMLMetrica
from app.models.venta_tienda_nube_metrica import VentaTiendaNubeMetrica
from app.services.ml_daily_metrics import visibilidad as vis
from tests.mcp.conftest import call_tool, connect, tool_text
from tests.services.sell._schema import PRICING_CONSTANTS, PUBLICADOS, throwaway_schema

pytestmark = pytest.mark.postgres

DIA = datetime(2026, 11, 3, 15, 0, tzinfo=timezone.utc)
RANGO = {"from_date": "2026-11-01", "to_date": "2026-11-30"}
# /dashboard-ml and the Rentabilidad tabs name the range so.
RANGO_DASHBOARD = {"fecha_desde": "2026-11-01", "fecha_hasta": "2026-11-30"}


def _rango(clave: str) -> dict:
    return RANGO_DASHBOARD if clave.startswith(("dashboard_ml", "rentabilidad")) else RANGO


# The exact figure keys each screen blanks (the endpoints' own lists): cost, ganancia and markup.
FUERA_FIGURAS = frozenset().union(*vis.CLAVES_DASHBOARD.values())
TN_FIGURAS = ventas_tienda_nube.COSTO_TN


def _con_pgvector() -> set[str]:
    """The tables of every mapped class whose module uses pgvector (app.models, app.tickets.models, ...): the test
    database has no such extension, and nothing here reads them. Found by module source, not by column type: other
    tests in the same run swap Postgres types for SQLite ones in the shared metadata. Imports every app.models module
    first, also the legacy ones app.models does not import (the overrides, tb_item_transaction_details): the
    dashboards' SQL joins them."""
    for modulo in pkgutil.iter_modules(app.models.__path__):
        importlib.import_module(f"app.models.{modulo.name}")
    tablas = set()
    for mapper in Base.registry.mappers:
        fuente = Path(sys.modules[mapper.class_.__module__].__file__).read_text(encoding="utf-8")
        if "pgvector" in fuente:
            tablas |= {t.name for t in mapper.tables}
    return tablas


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    """Overrides the suite's SQLite engine for this module: `db`, `client`, the users, roles, permissions and the MCP
    OAuth tables all live in this Postgres schema."""
    sin = _con_pgvector()
    assert {"ml_bot_answer_history", "tn_category_embedding", "tickets_triage_ejemplos"} <= sin
    tablas = [t for t in Base.metadata.sorted_tables if t.name not in sin]
    nombres = {t.name for t in tablas}
    stubs = [
        s
        for s, nombre in ((PRICING_CONSTANTS, "pricing_constants"), (PUBLICADOS, "tb_mercadolibre_items_publicados"))
        if nombre not in nombres
    ]
    with throwaway_schema("mcp_cifras", tablas, stubs) as eng:
        yield eng


def _fuera(db, it: int, sm_id: int, vendedor: str) -> None:
    db.add(
        VentaFueraMLMetrica(
            it_transaction=it,
            signo=1,
            codigo="C2964",
            descripcion="Router demo",
            sucursal="Central",
            cliente="Cliente Demo",
            monto_unitario=Decimal("750"),
            monto_con_iva=Decimal("1815"),
            fecha_venta=DIA,
            cantidad=Decimal("2"),
            monto_total=Decimal("1500"),
            costo_total=Decimal("1000"),
            ganancia=Decimal("500"),
            markup_porcentaje=Decimal("50"),
            sm_id=sm_id,
            vendedor=vendedor,
            item_id=2964,
            marca="MarcaDemo",
        )
    )


def _tn(db, it: int) -> None:
    db.add(
        VentaTiendaNubeMetrica(
            it_transaction=it,
            signo=1,
            codigo="C2964",
            descripcion="Router demo",
            sucursal="Central",
            cliente="Cliente Demo",
            monto_unitario=Decimal("750"),
            monto_con_iva=Decimal("1815"),
            fecha_venta=DIA,
            cantidad=Decimal("1"),
            monto_total=Decimal("900"),
            costo_total=Decimal("600"),
            ganancia=Decimal("300"),
            markup_porcentaje=Decimal("50"),
            item_id=2964,
            marca="MarcaDemo",
        )
    )


def _ml(db, operacion: int) -> None:
    db.add(
        MLVentaMetrica(
            id_operacion=operacion,
            fecha_venta=DIA,
            cantidad=1,
            monto_total=Decimal("1200"),
            costo_total_sin_iva=Decimal("700"),
            ganancia=Decimal("300"),
            markup_porcentaje=Decimal("40"),
            item_id=2964,
            marca="MarcaDemo",
        )
    )


@pytest.fixture()
def ventas(db) -> None:
    _fuera(db, 9001, 1, "Vendedor Uno")
    _fuera(db, 9002, 2, "Vendedor Dos")
    _tn(db, 9101)
    _ml(db, 9201)
    db.flush()


def _consultar(mcp_client, conn, clave: str, **argumentos) -> Any:
    result = call_tool(mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": clave, "argumentos": argumentos})
    assert result["isError"] is False, (clave, tool_text(result))
    return json.loads(tool_text(result))


def _es_cifra_ml(clave: str) -> bool:
    # Ventas ML has no blank list: its cost reads are refused whole. Any key naming a cost, ganancia or markup amount
    # counts; the currency of the cost and the "sin costo" counters are not amounts.
    k = clave.lower()
    # `costo_envios` is ML's shipping charge to the seller, shown on the dashboard to every viewer: not a product cost.
    return (
        any(c in k for c in ("costo", "ganancia", "markup"))
        and not k.startswith("moneda")
        and "sin_costo" not in k
        and "envio" not in k
    )


def _cifras_visibles(valor: Any, es_cifra, ruta: str = "") -> list[str]:
    """Every figure key (`es_cifra`) holding a value in the answer, at any depth."""
    encontradas = []
    if isinstance(valor, dict):
        for k, v in valor.items():
            if es_cifra(str(k)) and v is not None and not isinstance(v, (dict, list)):
                encontradas.append(f"{ruta}.{k}")
            encontradas += _cifras_visibles(v, es_cifra, f"{ruta}.{k}")
    elif isinstance(valor, list):
        for i, v in enumerate(valor):
            encontradas += _cifras_visibles(v, es_cifra, f"{ruta}[{i}]")
    return encontradas


def _fuera_cifra(clave: str) -> bool:
    return clave in FUERA_FIGURAS


def _tn_cifra(clave: str) -> bool:
    return clave in TN_FIGURAS


def _usuario(mcp_user, rol_admin, grant_permiso, db, *codigos: str, sm_id: int | None = 1):
    for codigo in codigos:
        grant_permiso(rol_admin, codigo)
    mcp_user.sm_id = sm_id
    db.flush()


# ---------------------------------------------------------------- (a) no figure without its permission


@pytest.mark.usefixtures("ventas")
def test_ventas_fuera_without_the_figure_permissions_returns_no_cost_ganancia_or_markup(
    db, mcp_client, mcp_user, rol_admin, grant_permiso
):
    _usuario(mcp_user, rol_admin, grant_permiso, db, "ventas_fuera.ver_dashboard", vis.PERMISO_TODOS_VENDEDORES)
    conn = connect(mcp_client, mcp_user)
    for clave in ("ventas_fuera_ml_operaciones", "ventas_fuera_ml", "ventas_fuera_ml_stats", "rentabilidad_fuera"):
        respuesta = _consultar(mcp_client, conn, clave, **_rango(clave))
        # The rows are there, only their figures are blank. The bare listing reads the raw ERP tables (empty here):
        # it is checked for figures, not for rows.
        assert respuesta or clave == "ventas_fuera_ml", clave
        assert _cifras_visibles(respuesta, _fuera_cifra) == [], clave


@pytest.mark.usefixtures("ventas")
def test_ventas_fuera_with_the_figure_permissions_returns_them(db, mcp_client, mcp_user, rol_admin, grant_permiso):
    # The other half: the same read with the permissions shows the figures, so the test above is not vacuous.
    _usuario(
        mcp_user,
        rol_admin,
        grant_permiso,
        db,
        "ventas_fuera.ver_dashboard",
        vis.PERMISO_TODOS_VENDEDORES,
        vis.PERMISO_COSTO,
        vis.PERMISO_GANANCIA,
        vis.PERMISO_MARKUP,
    )
    conn = connect(mcp_client, mcp_user)
    operaciones = _consultar(mcp_client, conn, "ventas_fuera_ml_operaciones", **RANGO)
    assert _cifras_visibles(operaciones, _fuera_cifra)


@pytest.mark.usefixtures("ventas")
def test_tienda_nube_without_ver_ganancia_returns_no_cost_ganancia_or_markup(
    db, mcp_client, mcp_user, rol_admin, grant_permiso
):
    _usuario(mcp_user, rol_admin, grant_permiso, db, "ventas_tn.ver_dashboard")
    conn = connect(mcp_client, mcp_user)
    for clave in (
        "ventas_tienda_nube_operaciones",
        "ventas_tienda_nube",
        "ventas_tienda_nube_stats",
        "rentabilidad_tienda_nube",
    ):
        respuesta = _consultar(mcp_client, conn, clave, **_rango(clave))
        assert respuesta or clave == "ventas_tienda_nube", clave  # the bare listing reads the raw ERP tables
        assert _cifras_visibles(respuesta, _tn_cifra) == [], clave
    grant_permiso(rol_admin, "ventas_tn.ver_ganancia")
    assert _cifras_visibles(_consultar(mcp_client, conn, "ventas_tienda_nube_operaciones", **RANGO), _tn_cifra)


@pytest.mark.usefixtures("ventas")
def test_ventas_ml_without_ver_rentabilidad_gets_no_profitability(db, mcp_client, mcp_user, rol_admin, grant_permiso):
    _usuario(mcp_user, rol_admin, grant_permiso, db, "ventas_ml.ver_dashboard")
    conn = connect(mcp_client, mcp_user)
    # The profitability reads are refused before the app is called ...
    for clave in ("ventas_ml", "ventas_ml_detalladas", "ventas_ml_operaciones_con_metricas", "dashboard_ml_por_marca"):
        argumentos = {"endpoint": clave, "argumentos": _rango(clave)}
        result = call_tool(mcp_client, conn.headers, lectura.CONSULTAR, argumentos)
        assert result["isError"] is True and "Sin permiso" in tool_text(result), clave
    # ... and the dashboard's own reads carry no cost, ganancia or markup.
    for clave in (
        "ventas_ml_stats",
        "ventas_ml_por_marca",
        "ventas_ml_top_productos",
        "dashboard_ml_metricas_generales",
    ):
        respuesta = _consultar(mcp_client, conn, clave, **_rango(clave))
        assert _cifras_visibles(respuesta, _es_cifra_ml) == [], (clave, respuesta)


# ---------------------------------------------------------------- (b) a seller reads only their own rows


@pytest.mark.usefixtures("ventas")
def test_a_seller_scoped_user_reads_only_their_own_ventas_fuera(db, mcp_client, mcp_user, rol_admin, grant_permiso):
    _usuario(mcp_user, rol_admin, grant_permiso, db, "ventas_fuera.ver_dashboard", sm_id=1)
    conn = connect(mcp_client, mcp_user)
    operaciones = _consultar(mcp_client, conn, "ventas_fuera_ml_operaciones", **RANGO)
    assert {op["vendedor"] for op in operaciones} == {"Vendedor Uno"}
    assert _consultar(mcp_client, conn, "ventas_fuera_ml_operaciones", vendedor="Vendedor Dos", **RANGO) == []
    assert _consultar(mcp_client, conn, "ventas_fuera_ml_operaciones_count", **RANGO)["total"] == 1
    assert set(_consultar(mcp_client, conn, "ventas_fuera_ml_stats", **RANGO)["por_vendedor"]) == {"Vendedor Uno"}


@pytest.mark.usefixtures("ventas")
def test_a_user_without_a_linked_seller_reads_no_ventas_fuera(db, mcp_client, mcp_user, rol_admin, grant_permiso):
    _usuario(mcp_user, rol_admin, grant_permiso, db, "ventas_fuera.ver_dashboard", sm_id=None)
    conn = connect(mcp_client, mcp_user)
    result = call_tool(
        mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": "ventas_fuera_ml_operaciones", "argumentos": RANGO}
    )
    # Refused with the screen's own reason, never with everyone's rows.
    assert result["isError"] is True
    assert vis.SIN_VENDEDOR in tool_text(result) and "Vendedor Uno" not in tool_text(result)
