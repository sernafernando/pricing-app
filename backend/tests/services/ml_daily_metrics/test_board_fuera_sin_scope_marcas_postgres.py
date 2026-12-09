# ruff: noqa: F811 -- the imported pytest fixtures are test parameters
"""metricas-vendedor-scope (owner 09/12, verbatim): "los vendedores no debería necesitar el permiso de marca para ver
métricas por fuera". The brand scope (`pm_scope`: `ventas_ml.ver_todas_marcas` or the PM's brands) bounds the ML sales
only. The por fuera sales are bounded by their own permissions: whose sales (`ventas_fuera.ver_todos_vendedores` or the
user's own seller) and which figures (cost, ganancia, markup).

- canal=fuera: every por fuera sale the seller scope allows, whatever the brand scope (none included).
- canal=todo: the por fuera sales as in fuera, plus only the ML sales of the user's brands.
- canal=ml: unchanged, the user's brands only.

Every document, product and amount here is INVENTED."""

from __future__ import annotations

from datetime import date

import pytest

from app.routers import ml_metricas
from tests.services.ml_daily_metrics.test_board_canal_postgres import (  # noqa: F401 -- fixtures by name
    CABLE,
    LIBRO,
    MONITOR,
    Ln,
    _doc,
    _env,
    _get,
    _ml_sale,
    _monitor,
    _products,
    client,
    conn,
    db,
    fuera_engine,
)

pytestmark = pytest.mark.postgres

SIN_MARCAS: list = []
SOLO_MARCA_DOS = [("MARCADOS", "CAT")]
SOLO_MARCA_UNO = [("MARCAUNO", "CAT")]


def _scope(monkeypatch, pairs) -> None:
    monkeypatch.setattr(ml_metricas, "_scope_pairs", lambda _db, _user: pairs)


def _ventas(session) -> None:
    """MONITOR (MarcaUno): one ML sale (gross 200) and one por fuera sale (gross 1210, VAT 21%), plus one por fuera
    line of a code with no product ("sin producto")."""
    _products(session)
    _ml_sale(session, MONITOR, "MLA9001", date(2026, 9, 5), gross="200", tg="30", costo="100")
    _doc(session, date(2026, 9, 10), "1210", [_monitor("1000", "800")])
    _doc(session, date(2026, 9, 12), "121", [Ln("100", "50", codigo=CABLE, articulo="CABLE EJEMPLO")])


def _units_gross(body: dict) -> tuple:
    return body["kpis"]["units"]["value"], body["kpis"]["gross"]["value"]


class TestFueraSinScopeDeMarcas:
    @pytest.mark.parametrize("pairs", [SIN_MARCAS, SOLO_MARCA_DOS], ids=["no-brand", "other-brand"])
    def test_fuera_ignores_the_brand_scope(self, client, db, monkeypatch, pairs) -> None:
        _ventas(db)
        completo = _get(client, canal="fuera")
        _scope(monkeypatch, pairs)

        body = _get(client, canal="fuera")

        assert _units_gross(body) == _units_gross(completo) == (2, 1331.0)
        assert sorted(row["product_item_id"] for row in body["rows"]) == sorted(
            row["product_item_id"] for row in completo["rows"]
        )

    def test_todo_without_brands_is_the_fuera_sales_only(self, client, db, monkeypatch) -> None:
        _ventas(db)
        _scope(monkeypatch, SIN_MARCAS)

        body = _get(client, canal="todo")

        assert _units_gross(body) == (2, 1331.0)
        assert body["kpis"]["gross"]["series_por_canal"]["ml"] == [0.0] * len(body["kpis"]["gross"]["series"])

    def test_todo_keeps_the_ml_sales_of_the_users_brands(self, client, db, monkeypatch) -> None:
        _ventas(db)
        _scope(monkeypatch, SOLO_MARCA_UNO)

        assert _units_gross(_get(client, canal="todo")) == (3, 1531.0)

    def test_todo_drops_the_ml_sales_of_other_brands(self, client, db, monkeypatch) -> None:
        _ventas(db)
        _scope(monkeypatch, SOLO_MARCA_DOS)

        assert _units_gross(_get(client, canal="todo")) == (2, 1331.0)

    def test_ml_keeps_the_brand_scope(self, client, db, monkeypatch) -> None:
        _ventas(db)
        _scope(monkeypatch, SIN_MARCAS)

        body = _get(client, canal="ml")

        assert body["rows"] == []
        assert _units_gross(body) == (0, 0.0)

    def test_the_unused_product_is_not_a_row(self, client, db, monkeypatch) -> None:
        """LIBRO (MarcaDos) sold nothing: the brand scope never adds rows, it only stops removing por fuera ones."""
        _ventas(db)
        _scope(monkeypatch, SOLO_MARCA_DOS)

        body = _get(client, canal="fuera")

        assert LIBRO not in {row["product_item_id"] for row in body["rows"]}
