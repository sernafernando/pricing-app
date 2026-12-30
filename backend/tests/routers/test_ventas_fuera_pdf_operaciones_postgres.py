"""vpf-operaciones T1: the PDF operations list, the "sin producto" summary and the manual fixes of a line.

S2: "Operations list for PDF por-fuera sales, like the Ventas ML operations screen: one row per comprobante/line with
date, company, salesperson, document, client, product, qty, price, cost (Costo D / Costo), markup, flags (Sin
producto, Nc, cheque surcharge), filters and totals; drill into a document's lines."
S3: "From the operations list the user can fix a line: assign the real product (and remember the mapping so the next
uploads of that code resolve automatically) and/or set the cost by hand" ... "Fixes must recompute metrics, offsets and
sell in/out for affected lines and survive re-uploads of the same PDF range."
S3d: manual fixes need ventas_fuera.subir_pdf; viewing ventas_fuera.ver_metricas_pdf; Total Gauss / markup
ventas_fuera.ver_ganancia (masked otherwise).
S4-L2 (owner, verbatim): "hay que hacerle que se persista la data si cargan de nuevo un pdf que sobreescriba la venta.
(cosa que no estaba pasando, se perdía la data que cargaban ahí)". Tests: "upload -> edit cost -> re-upload same range
-> cost kept; re-upload with changed line -> flagged; old screen behaviour of losing edits must not exist in the new
system."

Money rules = the board's (`ml_daily_metrics.fuera`): Costo D = precio_costo x 1.065, Total Gauss = precio - costo and
markup = Total Gauss / costo only on ARS lines with a cost. Manual cost (owner L4): precio_costo = costo_unitario x
cantidad, the cost saved (typed x (1 + the optional %)); Costo D x 1.065 applies on top. Real Postgres, T4's sell_dirty trigger on the lines installed; the
uploads read documents built in code. Every name, code and amount is INVENTED.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, select, text
from sqlalchemy.orm import sessionmaker

from app.api.deps import get_current_user
from app.core.database import get_async_db, get_db
from app.models.sell_dirty import SellDirty
from app.models.tb_salesman import TBSalesman
from app.routers import ventas_fuera_pdf
from app.services.sell import queue
from app.services.ventas_fuera_pdf import overrides
from app.services.ventas_fuera_pdf.parser import ReporteDetallado
from app.services.ventas_fuera_pdf.ventas import VENTAS_FUERA_OFFSETS_SQL, VentasPdf
from tests.services.sell._schema import throwaway_schema
from tests.services.ventas_fuera_pdf._mundo import (
    EMPRESA,
    STUBS,
    TABLAS,
    TRUNCATE,
    componente,
    costo_erp,
    doc,
    linea,
    lineas,
    producto,
    reporte,
)

pytestmark = pytest.mark.postgres

SUBIR, VER, GANANCIA = "ventas_fuera.subir_pdf", "ventas_fuera.ver_metricas_pdf", "ventas_fuera.ver_ganancia"
EDITAR = "ventas.editar_costo"  # a manual cost on top of subir_pdf (owner L0212-gbp-14: permission-gated, logged)
# metricas-vendedor-scope S3: cost and markup are permissions of their own (ver_ganancia is the $ only).
COSTO, MARKUP = "ventas_fuera.ver_costo", "ventas_fuera.ver_markup"
TODOS = {SUBIR, VER, GANANCIA, COSTO, MARKUP, EDITAR}
# metricas-vendedor-scope S2: every client here sees every salesperson unless it is a seller (`sm_id`, TestAlcance).
TODOS_VENDEDORES = "ventas_fuera.ver_todos_vendedores"
SIN_LINK = "Tu usuario no tiene un vendedor de GBP vinculado (Admin > Usuarios)"
_TODOS = object()
BASE = "/api/ventas-fuera-pdf"
RANGO = {"desde": "2026-10-01", "hasta": "2026-10-31"}
MONITOR, LIBRO, CABLE = "7790000000017", "7790000000024", "7790000099999"
UNO, DOS = "Vendedor Uno", "Vendedor Dos"


def _trigger(engine: Engine) -> None:
    with engine.begin() as conn:
        for sql in queue.UPGRADE_SQL:
            if "sell_dirty_enqueue_pdf_linea" in sql:
                conn.execute(text(sql))


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema(
        "vf_pdf_ops", [*TABLAS, SellDirty.__table__, TBSalesman.__table__], STUBS, after=_trigger
    ) as engine:
        yield engine


@pytest.fixture(autouse=True)
def _clean(engine: Engine) -> Iterator[None]:
    with engine.begin() as conn:
        producto(conn, 501, MONITOR, "Monitor Ejemplo 24")
        producto(conn, 502, LIBRO, "Libro Ejemplo")
        # vpf-costo-d-erp: the cost comes from the ERP cost list (pesos), set to the PDF's unit costs of `_mundo`.
        costo_erp(conn, 501, "800", datetime(2026, 9, 1), curr_id=1)
        costo_erp(conn, 502, "1500", datetime(2026, 9, 1), curr_id=1)
    yield
    with engine.begin() as conn:
        conn.execute(text(TRUNCATE + ", sell_dirty, tb_salesman"))


def _client(engine: Engine, permisos: set[str], sm_id=_TODOS) -> TestClient:
    """A user with `permisos`; it sees every salesperson unless `sm_id` makes it a seller (None: none linked)."""
    app = FastAPI()
    app.include_router(ventas_fuera_pdf.router, prefix="/api")
    factory = sessionmaker(bind=engine, autoflush=False)

    def db() -> Iterator:
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = db
    app.dependency_overrides[get_async_db] = db
    vendedor = None if sm_id is _TODOS else sm_id
    concedidos = set(permisos) | ({TODOS_VENDEDORES} if sm_id is _TODOS else set())
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=7, es_superadmin=False, sm_id=vendedor, _permisos_cache=concedidos
    )
    return TestClient(app)


def _mundo(monitor_cantidad: str = "2", monitor_precio: str = "2000", monitor_costo: str = "1600"):
    return reporte(
        doc(
            101,
            [
                linea(MONITOR, "MONITOR EJEMPLO 24", monitor_cantidad, monitor_precio, monitor_costo),
                linea(None, "Servicio Tecnico (Manual)", "1", "400", "0"),
            ],
            cliente="CLIENTE UNO",
        ),
        doc(
            102,
            [linea(MONITOR, "MONITOR EJEMPLO 24", "-1", "-1000", "-800")],
            tipo="Nc",
            vendedor=DOS,
            cliente="CLIENTE DOS",
            fecha=date(2026, 10, 6),
        ),
        doc(
            103,
            [linea(CABLE, "CABLE EJEMPLO", "1", "300", "150"), linea(None, "Flete Ejemplo", "1", "100", "0")],
            fecha=date(2026, 10, 7),
        ),
        doc(104, [linea(LIBRO, "LIBRO EJEMPLO", "1", "2000", "1500")], vendedor=DOS, fecha=date(2026, 10, 8)),
    )


def _subir(engine: Engine, monkeypatch: pytest.MonkeyPatch, rep=None) -> dict:
    rep = rep if rep is not None else _mundo()
    monkeypatch.setattr(ventas_fuera_pdf, "parse_detallada", lambda _: rep)
    response = _client(engine, {SUBIR}).post(
        f"{BASE}/cargas", files={"detallada": ("detallada.pdf", b"%PDF-invented", "application/pdf")}
    )
    assert response.status_code == 200, response.text
    return response.json()


def _listado(engine: Engine, permisos: set[str] = TODOS, **params) -> dict:
    response = _client(engine, permisos).get(f"{BASE}/operaciones/listado", params={**RANGO, **params})
    assert response.status_code == 200, response.text
    return response.json()


def _op(body: dict, numero: int) -> dict:
    return next(o for o in body["operaciones"] if o["numero"] == numero)


def _linea_id(engine: Engine, numero: int, renglon: int) -> int:
    return lineas(engine)[(numero, renglon)]["id"]


def _put(engine: Engine, linea_id: int, body: dict, permisos: set[str] = TODOS):
    return _client(engine, permisos).put(f"{BASE}/lineas/{linea_id}/override", json=body)


def _q(engine: Engine, sql: str) -> list:
    with engine.connect() as conn:
        return conn.execute(text(sql)).all()


class TestListado:
    def test_operations_with_lines_costo_d_markup_flags_and_totals(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _subir(engine, monkeypatch)

        body = _listado(engine)

        assert (body["total"], body["page"], body["page_size"]) == (4, 1, 50)
        assert [o["numero"] for o in body["operaciones"]] == [104, 103, 102, 101]
        op = _op(body, 101)
        assert (op["empresa"], op["vendedor"], op["cliente"], op["tipo"], op["fecha"]) == (
            EMPRESA,
            UNO,
            "CLIENTE UNO",
            "Fc",
            "2026-10-05",
        )
        # Costo D = 1600 x 1.065 = 1704; Total Gauss = 2000 - 1704 = 296; markup = 296 / 1704 = 17.37%. The manual
        # service line has no cost: in the sale, never in the cost nor the margin.
        assert (op["venta"], op["costo"], op["total_gauss"], op["markup"]) == (2400.0, 1704.0, 296.0, 17.37)
        assert (op["sin_producto_lineas"], op["revisar_lineas"], op["cheque"]) == (1, 0, False)
        monitor, servicio = op["lineas"]
        assert (monitor["renglon"], monitor["item_id"], monitor["item_origen"], monitor["producto"]) == (
            1,
            501,
            "codigo",
            "Monitor Ejemplo 24",
        )
        assert (monitor["costo"], monitor["total_gauss"], monitor["markup"], monitor["sin_producto"]) == (
            1704.0,
            296.0,
            17.37,
            False,
        )
        assert (monitor["precio_costo"], monitor["precio_costo_pdf"], monitor["override"]) == (1600.0, 1600.0, None)
        assert (servicio["sin_producto"], servicio["sin_producto_causa"], servicio["total_gauss"]) == (
            True,
            "sin_codigo_manual",
            None,
        )
        nc = _op(body, 102)
        assert (nc["tipo"], nc["venta"], nc["costo"], nc["total_gauss"]) == ("Nc", -1000.0, -852.0, -148.0)
        causas = {ln["articulo"]: ln["sin_producto_causa"] for ln in _op(body, 103)["lineas"]}
        assert causas == {"CABLE EJEMPLO": "codigo_no_encontrado", "Flete Ejemplo": "sin_codigo"}
        assert body["totales"] == {
            "documentos": 4,
            "lineas": 6,
            "unidades": 5.0,
            "venta": 3800.0,
            # vpf-costo-d-erp: CABLE (sin producto, PDF cost 150) has no ERP cost -> out of cost and margin.
            "costo": 2449.5,
            "total_gauss": 550.5,
            "markup": 22.47,
            "sin_producto_lineas": 3,
            "sin_producto_venta": 800.0,
            "revisar_lineas": 0,
            # sell-out-ventas-fuera: additive, nothing credited here (no campaign), so empty, never 0.
            "sell_out_ars": None,
            "sell_out_usd": None,
            "sell_out_estimado": None,
            "total_gauss_sell": None,
            "markup_sell": None,
            "sell_out_pendientes": 0,
        }
        assert body["facets"] == {"empresas": [EMPRESA], "vendedores": [DOS, UNO]}

    def test_an_invoice_mercado_libre_already_counts_is_listed_and_adds_nothing(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Owner 30/12: a Mercado Libre sale invoiced again counts once, and is still seen here."""
        _subir(engine, monkeypatch)
        sin_producto = _client(engine, TODOS).get(f"{BASE}/sin-producto/resumen", params=RANGO).json()
        assert sum(c["lineas"] for c in sin_producto) == 3
        link = '{"orders": ["2000000000000555"], "invoice": 1, "note": 2, "doubt": %s}'
        with engine.begin() as conn:
            mark = text(
                "UPDATE ventas_fuera_operaciones SET ml_reinvoice = CAST(:l AS jsonb), counted_in_ml = :c WHERE numero = :n"
            )
            conn.execute(mark, {"l": link % "null", "c": True, "n": 101})
            conn.execute(mark, {"l": link % '"late"', "c": False, "n": 104})

        body = _listado(engine)

        assert [o["numero"] for o in body["operaciones"]] == [104, 103, 102, 101]
        assert body["total"] == 4
        again = _op(body, 101)
        assert again["ml_reinvoice"] == {"orders": ["2000000000000555"], "counted_in_ml": True, "doubt": None}
        assert (again["venta"], again["total_gauss"]) == (2400.0, 296.0)
        assert _op(body, 103)["ml_reinvoice"] is None
        totals = body["totales"]
        assert (totals["documentos"], totals["lineas"], totals["unidades"]) == (3, 4, 2.0)
        assert (totals["venta"], totals["costo"]) == (1400.0, 745.5)
        assert totals["sin_producto_lineas"] == 2
        sin_producto = _client(engine, TODOS).get(f"{BASE}/sin-producto/resumen", params=RANGO).json()
        assert sum(c["lineas"] for c in sin_producto) == 2

        assert [o["numero"] for o in _listado(engine, ml_reinvoice_doubt=True)["operaciones"]] == [104]

    def test_costo_basis_is_precio_costo_without_the_6_5_percent(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _subir(engine, monkeypatch)

        op = _op(_listado(engine, costo="costo"), 101)

        assert (op["costo"], op["total_gauss"], op["markup"]) == (1600.0, 400.0, 25.0)

    @pytest.mark.parametrize(
        ("params", "numeros"),
        [
            ({"vendedores": [UNO]}, [103, 101]),
            ({"empresas": ["OTRA EMPRESA SA"]}, []),
            ({"q": "cable"}, [103]),
            ({"q": "cliente dos"}, [102]),
            ({"q": "104"}, [104]),
            ({"q": MONITOR}, [102, 101]),
            ({"tipo": "Nc"}, [102]),
            ({"sin_producto": "true"}, [103, 101]),
            ({"revisar": "true"}, []),
            ({"sort": "fecha_asc"}, [101, 102, 103, 104]),
            ({"sort": "importe_desc"}, [101, 104, 103, 102]),
        ],
    )
    def test_filters_and_sorts(self, engine: Engine, monkeypatch: pytest.MonkeyPatch, params, numeros) -> None:
        _subir(engine, monkeypatch)

        body = _listado(engine, **params)

        assert [o["numero"] for o in body["operaciones"]] == numeros
        assert body["total"] == len(numeros)

    def test_markup_asc_puts_the_lowest_markup_first(self, engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
        _subir(engine, monkeypatch)

        markups = [o["markup"] for o in _listado(engine, sort="markup_asc")["operaciones"]]

        # vpf-costo-d-erp: 103's only costed line is CABLE, sin producto -> no ERP cost -> no markup, listed last.
        con = [m for m in markups if m is not None]
        assert con == sorted(con) and con[-1] == 25.2 and markups[-1] is None

    def test_pages(self, engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
        _subir(engine, monkeypatch)

        body = _listado(engine, page=2, page_size=3)

        assert (body["total"], [o["numero"] for o in body["operaciones"]]) == (4, [101])
        assert body["totales"]["documentos"] == 4
        client = _client(engine, TODOS)
        assert client.get(f"{BASE}/operaciones/listado", params={**RANGO, "page_size": 201}).status_code == 422
        assert client.get(f"{BASE}/operaciones/listado", params={**RANGO, "page": 0}).status_code == 422
        assert client.get(f"{BASE}/operaciones/listado", params={"desde": "2026-10-01"}).status_code == 422

    def test_without_the_figure_permissions_cost_total_gauss_and_markup_are_null(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """S3: the cost was answered to anyone with ver_metricas_pdf; now it needs ventas_fuera.ver_costo."""
        _subir(engine, monkeypatch)

        body = _listado(engine, {VER})

        op = _op(body, 101)
        assert (op["total_gauss"], op["markup"], op["costo"]) == (None, None, None)
        for ln in op["lineas"]:
            assert (ln["total_gauss"], ln["markup"], ln["costo"]) == (None, None, None)
            assert (ln["precio_costo"], ln["precio_costo_pdf"]) == (None, None)
        assert (body["totales"]["total_gauss"], body["totales"]["markup"], body["totales"]["costo"]) == (None,) * 3

    @pytest.mark.parametrize(
        "permiso, visibles",
        [(COSTO, {"costo"}), (GANANCIA, {"total_gauss"}), (MARKUP, {"markup"})],
    )
    def test_each_figure_permission_shows_only_its_figure(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch, permiso: str, visibles: set
    ) -> None:
        _subir(engine, monkeypatch)

        op = _op(_listado(engine, {VER, permiso}), 101)

        for clave in ("costo", "total_gauss", "markup"):
            assert (op[clave] is not None) == (clave in visibles), clave
        assert (op["lineas"][0]["precio_costo"] is not None) == (permiso == COSTO)

    def test_a_manual_cost_is_hidden_without_ver_costo_in_the_list(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _subir(engine, monkeypatch)
        assert _put(engine, _linea_id(engine, 101, 1), {"costo_unitario": 900}).status_code == 200

        linea = next(ln for ln in _op(_listado(engine, {VER}), 101)["lineas"] if ln["renglon"] == 1)

        assert linea["override"]["estado"] == "aplicado" and linea["override"]["costo_unitario"] is None

    def test_a_cost_cannot_be_set_or_touched_without_seeing_it(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The cost modal starts from the cost: without ver_costo it would start at 0 and saving it unchanged would
        store a manual cost of 0. Setting, removing or confirming a manual cost needs ver_costo too."""
        _subir(engine, monkeypatch)
        linea_id = _linea_id(engine, 101, 1)
        sin_ver = {SUBIR, EDITAR, GANANCIA, MARKUP}

        nuevo = _put(engine, linea_id, {"costo_unitario": 900}, sin_ver)
        assert nuevo.status_code == 403 and COSTO in nuevo.text
        assert _put(engine, linea_id, {"costo_unitario": 900}).status_code == 200
        quitar = _client(engine, sin_ver).delete(f"{BASE}/lineas/{linea_id}/override")
        assert quitar.status_code == 403 and COSTO in quitar.text

    def test_a_product_fix_answers_the_line_without_the_figures_the_user_cannot_see(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _subir(engine, monkeypatch)

        respuesta = _put(engine, _linea_id(engine, 101, 2), {"item_id": 502}, {SUBIR, MARKUP})

        assert respuesta.status_code == 200, respuesta.text
        body = respuesta.json()
        assert (body["costo"], body["precio_costo"], body["precio_costo_pdf"], body["total_gauss"]) == (None,) * 4

    def test_sorting_by_markup_needs_ver_markup(self, engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
        _subir(engine, monkeypatch)
        params = {**RANGO, "sort": "markup_asc"}

        sin = _client(engine, {VER, COSTO, GANANCIA}).get(f"{BASE}/operaciones/listado", params=params)

        assert sin.status_code == 403 and MARKUP in sin.text
        assert _client(engine, {VER, MARKUP}).get(f"{BASE}/operaciones/listado", params=params).status_code == 200

    def test_operaciones_hides_the_cost_without_ver_costo(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _subir(engine, monkeypatch)

        sin = _client(engine, {VER}).get(f"{BASE}/operaciones", params=RANGO)
        con = _client(engine, {VER, COSTO}).get(f"{BASE}/operaciones", params=RANGO)

        assert sin.status_code == con.status_code == 200, sin.text
        lineas_sin = [ln for op in sin.json() for ln in op["lineas"]]
        lineas_con = [ln for op in con.json() for ln in op["lineas"]]
        assert lineas_sin and all(ln["precio_costo"] is None and ln["precio_costo_pp"] is None for ln in lineas_sin)
        assert any(ln["precio_costo"] for ln in lineas_con)

    def test_needs_ver_metricas_pdf(self, engine: Engine) -> None:
        for permisos in (set(), {SUBIR}, {GANANCIA}):
            response = _client(engine, permisos).get(f"{BASE}/operaciones/listado", params=RANGO)
            assert response.status_code == 403


PACK = "7790000000031X2"  # an invented combo: 2 MONITOR


class TestCabeceraCombo:
    """Owner (Corallo bug): a combo pack showed "una unidad vendida ... pero sin precio" in Métricas and nothing to
    cost in Operaciones. GBP's detailed report prints a combo as a line at price 0 above its priced components: a combo
    whose document brings its breakdown (owner L19, `combo_desglosado`) is no sale: no units, no cost, never an
    offsets / sell in / sell out sale. Owner: "pero si es nc no debería figurar en las métricas igualmente" -- the same
    for a credit note."""

    @staticmethod
    def _mundo(engine: Engine, tipo: str = "Fc") -> ReporteDetallado:
        with engine.begin() as conn:
            producto(conn, 503, PACK, "Pack X2 Monitor Ejemplo")
            componente(conn, 503, 501, "2")
        s = "-" if tipo == "Nc" else ""
        return reporte(
            doc(
                105,
                [
                    linea(None, f"{PACK} PACK X2 MONITOR EJEMPLO 24", f"{s}1", "0", "0"),
                    linea(MONITOR, "MONITOR EJEMPLO 24", f"{s}2", f"{s}2000", f"{s}1600"),
                ],
                tipo=tipo,
            )
        )

    @pytest.mark.parametrize("tipo, unidades", [("Fc", 2.0), ("Nc", -2.0)])
    def test_the_header_line_adds_no_units_and_stays_listed(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch, tipo: str, unidades: float
    ) -> None:
        _subir(engine, monkeypatch, self._mundo(engine, tipo))

        body = _listado(engine)

        op = _op(body, 105)
        assert [(ln["renglon"], ln["item_id"]) for ln in op["lineas"]] == [(1, 503), (2, 501)]
        assert body["totales"]["unidades"] == unidades
        signo = -1 if tipo == "Nc" else 1
        # Only the component: Costo D = 1600 x 1.065 = 1704.
        assert (op["venta"], op["costo"], op["total_gauss"]) == (signo * 2000.0, signo * 1704.0, signo * 296.0)
        # Still a line of its document (and of the line count), only out of the figures.
        assert body["totales"]["lineas"] == 2

    @pytest.mark.parametrize("tipo", ["Fc", "Nc"])
    def test_the_header_line_is_no_sale_for_offsets_or_sell(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch, tipo: str
    ) -> None:
        _subir(engine, monkeypatch, self._mundo(engine, tipo))

        with engine.connect() as conn:
            sell = conn.execute(select(VentasPdf.item_id, VentasPdf.cantidad)).all()
            offsets = conn.execute(text(f"SELECT item_id, cantidad FROM {VENTAS_FUERA_OFFSETS_SQL} v")).all()

        cantidad = Decimal("-2") if tipo == "Nc" else Decimal("2")
        assert [(i, Decimal(c)) for i, c in sell] == [(501, cantidad)]
        assert [(i, Decimal(c)) for i, c in offsets] == [(501, cantidad)]

    def test_a_combo_without_its_breakdown_still_counts(self, engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
        """Only a combo whose document brings its components is skipped: a combo sold on its own line is a sale."""
        with engine.begin() as conn:
            producto(conn, 503, PACK, "Pack X2 Monitor Ejemplo")
            componente(conn, 503, 501, "2")
        _subir(
            engine,
            monkeypatch,
            reporte(doc(106, [linea(None, f"{PACK} PACK X2 MONITOR EJEMPLO 24", "1", "3000", "0")])),
        )

        body = _listado(engine)

        assert body["totales"]["unidades"] == 1.0
        with engine.connect() as conn:
            assert conn.execute(select(VentasPdf.item_id)).scalars().all() == [503]

    def test_a_priced_combo_beside_its_component_is_a_sale(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """#2512 verify: a PRICED combo line is a sale even when a loose component sits in the same document; only the
        price-0 combo line is skipped, so no sale amount is dropped."""
        with engine.begin() as conn:
            producto(conn, 503, PACK, "Pack X2 Monitor Ejemplo")
            componente(conn, 503, 501, "2")
        rep = reporte(
            doc(
                107,
                [
                    linea(None, f"{PACK} PACK X2 MONITOR EJEMPLO 24", "1", "3000", "0"),
                    linea(MONITOR, "MONITOR EJEMPLO 24", "1", "1500", "1200"),
                ],
            )
        )
        _subir(engine, monkeypatch, rep)

        body = _listado(engine)

        assert body["totales"]["unidades"] == 2.0
        assert _op(body, 107)["venta"] == 4500.0
        with engine.connect() as conn:
            assert sorted(conn.execute(select(VentasPdf.item_id)).scalars().all(), reverse=True) == [503, 501]
            offsets = conn.execute(text(f"SELECT item_id FROM {VENTAS_FUERA_OFFSETS_SQL} v")).scalars().all()
        assert sorted(offsets, reverse=True) == [503, 501]

    def test_a_partial_breakdown_keeps_the_combo(self, engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
        """Owner L19: with only SOME of its components in the document the combo is costed whole, so its line stays a
        sale (units included), like its loose component."""
        with engine.begin() as conn:
            producto(conn, 504, "7790000000048K", "Kit Monitor y Libro")
            componente(conn, 504, 501, "1")
            componente(conn, 504, 502, "1")
        rep = reporte(
            doc(
                108,
                [
                    linea(None, "7790000000048K KIT MONITOR Y LIBRO", "1", "0", "0"),
                    linea(MONITOR, "MONITOR EJEMPLO 24", "1", "1000", "800"),
                ],
            )
        )
        _subir(engine, monkeypatch, rep)

        body = _listado(engine)

        assert body["totales"]["unidades"] == 2.0
        with engine.connect() as conn:
            assert sorted(conn.execute(select(VentasPdf.item_id)).scalars().all(), reverse=True) == [504, 501]

    def test_a_combo_line_to_review_is_still_counted_as_one(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """#2512 verify: the combo line is out of the figures, never out of the lines to review."""
        _subir(engine, monkeypatch, self._mundo(engine))
        with engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE ventas_fuera_operacion_lineas SET override_estado = 'revisar' "
                    "WHERE item_id = 503 AND precio = 0"
                )
            )

        body = _listado(engine)

        assert _op(body, 105)["revisar_lineas"] == 1
        assert body["totales"]["revisar_lineas"] == 1


class TestResumenSinProducto:
    def test_counts_by_cause(self, engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
        _subir(engine, monkeypatch)
        client = _client(engine, {VER})

        response = client.get(f"{BASE}/sin-producto/resumen")
        fuera_de_rango = client.get(f"{BASE}/sin-producto/resumen", params={"desde": "2026-11-01"})

        assert response.status_code == 200, response.text
        assert {r["causa"]: (r["lineas"], r["venta"]) for r in response.json()} == {
            "sin_codigo_manual": (1, 400.0),
            "sin_codigo": (1, 100.0),
            "codigo_no_encontrado": (1, 300.0),
        }
        assert fuera_de_rango.json() == []
        assert _client(engine, {SUBIR}).get(f"{BASE}/sin-producto/resumen").status_code == 403


class TestOverrideCosto:
    def test_manual_cost_sets_precio_costo_from_the_unit_cost_and_keeps_the_pdf_cost(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _subir(engine, monkeypatch)
        linea_id = _linea_id(engine, 101, 1)
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM sell_dirty"))

        response = _put(engine, linea_id, {"costo_unitario": 900})

        assert response.status_code == 200, response.text
        body = response.json()
        # L4: precio_costo = 900 x 2 = 1800 (the cost saved); Costo D = 1800 x 1.065 = 1917 on top, Total Gauss
        # 2000 - 1917 = 83, markup 83 / 1917 = 4.33%.
        assert (body["precio_costo"], body["precio_costo_pdf"], body["costo"]) == (1800.0, 1600.0, 1917.0)
        assert (body["total_gauss"], body["markup"]) == (83.0, 4.33)
        assert body["override"]["estado"] == "aplicado"
        assert (body["override"]["costo_unitario"], body["override"]["usuario"]) == (900.0, "Usuaria Ejemplo")
        fila = lineas(engine)[(101, 1)]
        assert (fila["precio_costo"], fila["precio_costo_pdf"], fila["override_estado"]) == (
            Decimal("1800.00"),
            Decimal("1600.00"),
            "aplicado",
        )
        # T4's trigger queues the line for offsets and sell in / sell out.
        assert _q(engine, "SELECT canal, venta_ref, item_id FROM sell_dirty") == [("fuera", linea_id, 501)]
        assert _op(_listado(engine), 101)["costo"] == 1917.0

    @pytest.mark.parametrize(
        ("guardado", "costo_d"),
        [(10000, 10650.0), (10720, 11416.8)],  # owner L4: 10000 with 0%, 10000 + 7.2% = 10720
    )
    def test_l4_the_saved_cost_is_precio_costo_and_costo_d_adds_the_6_5_percent_on_top(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch, guardado: int, costo_d: float
    ) -> None:
        _subir(engine, monkeypatch)
        linea_id = _linea_id(engine, 104, 1)  # one unit

        response = _put(engine, linea_id, {"costo_unitario": guardado})

        assert response.status_code == 200, response.text
        body = response.json()
        assert (body["override"]["costo_unitario"], body["precio_costo"], body["costo"]) == (
            float(guardado),
            float(guardado),
            costo_d,
        )
        assert lineas(engine)[(104, 1)]["precio_costo"] == Decimal(guardado)

    @pytest.mark.parametrize("costo", [0, -5])
    def test_a_cost_not_above_zero_is_422(self, engine: Engine, monkeypatch: pytest.MonkeyPatch, costo) -> None:
        _subir(engine, monkeypatch)

        response = _put(engine, _linea_id(engine, 101, 1), {"costo_unitario": costo})

        assert response.status_code == 422
        assert _q(engine, "SELECT COUNT(*) FROM ventas_fuera_linea_overrides") == [(0,)]

    def test_unknown_line_is_404(self, engine: Engine) -> None:
        assert _put(engine, 999999, {"costo_unitario": 10}).status_code == 404

    def test_fixes_need_subir_pdf(self, engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
        _subir(engine, monkeypatch)
        linea_id = _linea_id(engine, 101, 1)
        client = _client(engine, {VER, GANANCIA})

        assert client.put(f"{BASE}/lineas/{linea_id}/override", json={"costo_unitario": 1}).status_code == 403
        assert client.delete(f"{BASE}/lineas/{linea_id}/override").status_code == 403
        assert client.post(f"{BASE}/lineas/{linea_id}/override/confirmar").status_code == 403
        assert lineas(engine)[(101, 1)]["precio_costo"] == Decimal("1600.00")


class TestOverrideProducto:
    def test_assigning_a_product_and_remembering_it_resolves_siblings_and_the_next_upload(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cables = reporte(doc(201, [linea(CABLE, "CABLE EJEMPLO")]), doc(202, [linea(CABLE, "CABLE EJEMPLO")]))
        _subir(engine, monkeypatch, cables)
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM sell_dirty"))

        response = _put(engine, _linea_id(engine, 201, 1), {"item_id": 502, "recordar_mapeo": True})

        assert response.status_code == 200, response.text
        body = response.json()
        assert (body["item_id"], body["item_origen"], body["producto"], body["sin_producto"]) == (
            502,
            "manual",
            "Libro Ejemplo",
            False,
        )
        filas = lineas(engine)
        assert (filas[(202, 1)]["item_id"], filas[(202, 1)]["item_origen"]) == (502, "mapeo")
        assert _q(engine, "SELECT clave, item_id, usuario_id FROM ventas_fuera_codigo_mapeos") == [
            (f"c:{CABLE}", 502, 7)
        ]
        assert sorted(r[0] for r in _q(engine, "SELECT venta_ref FROM sell_dirty")) == sorted(
            [filas[(201, 1)]["id"], filas[(202, 1)]["id"]]
        )

        _subir(engine, monkeypatch, reporte(doc(203, [linea(CABLE, "CABLE EJEMPLO")])))

        assert (lineas(engine)[(203, 1)]["item_id"], lineas(engine)[(203, 1)]["item_origen"]) == (502, "mapeo")

    def test_without_recordar_mapeo_only_the_line_changes(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _subir(engine, monkeypatch, reporte(doc(201, [linea(CABLE, "C")]), doc(202, [linea(CABLE, "C")])))

        assert _put(engine, _linea_id(engine, 201, 1), {"item_id": 502}).status_code == 200

        assert lineas(engine)[(202, 1)]["item_id"] is None
        assert _q(engine, "SELECT COUNT(*) FROM ventas_fuera_codigo_mapeos") == [(0,)]

    def test_an_item_in_neither_productos_erp_nor_tb_item_is_422(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _subir(engine, monkeypatch)

        response = _put(engine, _linea_id(engine, 103, 1), {"item_id": 987654})

        assert response.status_code == 422
        assert lineas(engine)[(103, 1)]["item_id"] is None


# SELECTs on the line table while a product is remembered, whatever the number of sibling documents. One of them is
# the ventas.editar_costo check, which reads the line's fix (locked) before the save.
LECTURAS_DE_LINEAS_AL_RECORDAR = 7


def _contar_desgloses(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Spy on the fixes' combo breakdown query: one entry (documents asked) per call."""
    llamadas: list[int] = []
    original = overrides.combos_desglosados

    def espia(db, documentos, **kw):
        llamadas.append(len(documentos))
        return original(db, documentos, **kw)

    monkeypatch.setattr(overrides, "combos_desglosados", espia)
    return llamadas


class TestDesgloseSinN1:
    """The combo breakdown (owner L19) is checked once per batch of fixed lines, never once per line."""

    @pytest.mark.parametrize("hermanas", [1, 4])
    def test_remembering_a_product_checks_every_sibling_document_in_one_query(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch, hermanas: int
    ) -> None:
        numeros = [201 + i for i in range(hermanas + 1)]
        _subir(engine, monkeypatch, reporte(*(doc(n, [linea(CABLE, "C")]) for n in numeros)))
        llamadas = _contar_desgloses(monkeypatch)
        lecturas: list[str] = []

        def contar(conn, cursor, sql, params, context, executemany) -> None:
            if sql.lstrip().upper().startswith("SELECT") and "ventas_fuera_operacion_lineas" in sql:
                lecturas.append(sql)

        event.listen(engine, "before_cursor_execute", contar)
        try:
            assert _put(engine, _linea_id(engine, 201, 1), {"item_id": 502, "recordar_mapeo": True}).status_code == 200
        finally:
            event.remove(engine, "before_cursor_execute", contar)

        # the fixed line itself, then its siblings together; the line reads do not grow with the siblings
        assert llamadas == [1, hermanas]
        assert len(lecturas) == LECTURAS_DE_LINEAS_AL_RECORDAR, lecturas
        assert {lineas(engine)[(n, 1)]["item_id"] for n in numeros} == {502}

    def test_a_reupload_re_applies_its_fixes_with_one_breakdown_query(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cables = reporte(*(doc(n, [linea(CABLE, "C")]) for n in (201, 202, 203)))
        _subir(engine, monkeypatch, cables)
        for n in (201, 202, 203):
            assert _put(engine, _linea_id(engine, n, 1), {"item_id": 502}).status_code == 200
        llamadas = _contar_desgloses(monkeypatch)

        resultado = _subir(engine, monkeypatch, cables)

        assert (resultado["overrides_aplicados"], llamadas) == (3, [3])
        assert {lineas(engine)[(n, 1)]["item_id"] for n in (201, 202, 203)} == {502}


class TestQuitarYConfirmar:
    def test_delete_restores_the_erp_cost_and_the_automatic_product(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _subir(engine, monkeypatch)
        linea_id = _linea_id(engine, 101, 1)
        assert _put(engine, linea_id, {"costo_unitario": 900, "item_id": 502}).status_code == 200

        response = _client(engine, {SUBIR, EDITAR, COSTO}).delete(f"{BASE}/lineas/{linea_id}/override")

        assert response.status_code == 200, response.text
        fila = lineas(engine)[(101, 1)]
        assert (fila["precio_costo"], fila["item_id"], fila["item_origen"], fila["override_estado"]) == (
            Decimal("1600.00"),
            501,
            "codigo",
            None,
        )
        assert _q(engine, "SELECT COUNT(*) FROM ventas_fuera_linea_overrides") == [(0,)]
        assert _client(engine, {SUBIR}).delete(f"{BASE}/lineas/{linea_id}/override").status_code == 404


class TestPersistenciaL2:
    """Owner L2: "se perdía la data que cargaban ahí"."""

    def test_upload_edit_cost_reupload_same_range_cost_kept(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _subir(engine, monkeypatch)
        assert _put(engine, _linea_id(engine, 101, 1), {"costo_unitario": 900}).status_code == 200

        resultado = _subir(engine, monkeypatch)

        fila = lineas(engine)[(101, 1)]
        assert (fila["precio_costo"], fila["precio_costo_pdf"], fila["override_estado"]) == (
            Decimal("1800.00"),
            Decimal("1600.00"),
            "aplicado",
        )
        assert (resultado["overrides_aplicados"], resultado["overrides_revisar"]) == (1, 0)
        assert _op(_listado(engine), 101)["costo"] == 1917.0

    def test_reupload_with_changed_line_flagged(self, engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
        _subir(engine, monkeypatch)
        assert _put(engine, _linea_id(engine, 101, 1), {"costo_unitario": 900, "item_id": 502}).status_code == 200

        resultado = _subir(
            engine, monkeypatch, _mundo(monitor_cantidad="3", monitor_precio="3000", monitor_costo="2400")
        )

        fila = lineas(engine)[(101, 1)]
        # Not applied: the line keeps the PDF's values, the fix is kept and flagged for review.
        assert (fila["precio_costo"], fila["item_id"], fila["item_origen"], fila["override_estado"]) == (
            Decimal("2400.00"),
            501,
            "codigo",
            "revisar",
        )
        assert _q(engine, "SELECT estado, costo_unitario, item_id, cantidad FROM ventas_fuera_linea_overrides") == [
            ("revisar", Decimal("900.00"), 502, Decimal("2.00"))
        ]
        assert (resultado["overrides_aplicados"], resultado["overrides_revisar"]) == (0, 1)
        body = _listado(engine, revisar="true")
        assert [o["numero"] for o in body["operaciones"]] == [101]
        assert (body["totales"]["revisar_lineas"], _op(body, 101)["lineas"][0]["override"]["estado"]) == (1, "revisar")

    def test_old_screen_behaviour_of_losing_edits_must_not_exist_in_the_new_system(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _subir(engine, monkeypatch)
        assert _put(engine, _linea_id(engine, 101, 1), {"costo_unitario": 900}).status_code == 200

        _subir(engine, monkeypatch, _mundo(monitor_cantidad="3", monitor_precio="3000", monitor_costo="2400"))
        _subir(engine, monkeypatch, reporte())  # the range re-uploaded empty: every document voided
        _subir(engine, monkeypatch)  # the original line comes back

        assert _q(engine, "SELECT estado, costo_unitario FROM ventas_fuera_linea_overrides") == [
            ("aplicado", Decimal("900.00"))
        ]
        fila = lineas(engine)[(101, 1)]
        assert (fila["precio_costo"], fila["override_estado"]) == (Decimal("1800.00"), "aplicado")

    def test_confirmar_takes_the_current_line_and_applies_the_fix(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _subir(engine, monkeypatch)
        assert _put(engine, _linea_id(engine, 101, 1), {"costo_unitario": 900}).status_code == 200
        _subir(engine, monkeypatch, _mundo(monitor_cantidad="3", monitor_precio="3000", monitor_costo="2400"))
        linea_id = _linea_id(engine, 101, 1)

        response = _client(engine, {SUBIR, EDITAR, COSTO}).post(f"{BASE}/lineas/{linea_id}/override/confirmar")

        assert response.status_code == 200, response.text
        # 900 x 3 = 2700
        fila = lineas(engine)[(101, 1)]
        assert (fila["precio_costo"], fila["override_estado"]) == (Decimal("2700.00"), "aplicado")
        assert _q(engine, "SELECT estado, cantidad, precio FROM ventas_fuera_linea_overrides") == [
            ("aplicado", Decimal("3.00"), Decimal("3000.00"))
        ]
        assert _client(engine, {SUBIR}).post(f"{BASE}/lineas/999999/override/confirmar").status_code == 404


class TestSinProductoVivo:
    """Sin producto is read live from `ventas_fuera_operacion_lineas` (owner: "computes it live ... like the listing,
    so manual fixes and mappings are reflected immediately"), never from the deprecated counters of the upload."""

    def _carga(self, engine: Engine) -> dict:
        response = _client(engine, {VER}).get(f"{BASE}/cargas")
        assert response.status_code == 200, response.text
        return response.json()[0]  # newest first

    def test_correcting_a_line_drops_the_cargas_view_count_at_once(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _subir(engine, monkeypatch)
        assert (self._carga(engine)["sin_producto_lineas"], self._carga(engine)["sin_producto_monto"]) == (3, 800.0)

        assert _put(engine, _linea_id(engine, 103, 1), {"item_id": 502}).status_code == 200

        fila = self._carga(engine)
        assert (fila["sin_producto_lineas"], fila["sin_producto_monto"]) == (2, 500.0)
        assert _listado(engine)["totales"]["sin_producto_lineas"] == fila["sin_producto_lineas"]
        assert _q(engine, "SELECT sin_producto_lineas FROM ventas_fuera_pdf_cargas") == [(3,)]

    def test_a_remembered_mapping_drops_the_count_of_every_sibling(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _subir(engine, monkeypatch, reporte(doc(201, [linea(CABLE, "C", "1", "300")]), doc(202, [linea(CABLE, "C")])))
        assert self._carga(engine)["sin_producto_lineas"] == 2

        assert _put(engine, _linea_id(engine, 201, 1), {"item_id": 502, "recordar_mapeo": True}).status_code == 200

        assert (self._carga(engine)["sin_producto_lineas"], self._carga(engine)["sin_producto_monto"]) == (0, 0.0)

    def test_quitar_correccion_brings_the_count_back(self, engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
        _subir(engine, monkeypatch)
        linea_id = _linea_id(engine, 103, 1)
        assert _put(engine, linea_id, {"item_id": 502}).status_code == 200

        assert _client(engine, {SUBIR}).delete(f"{BASE}/lineas/{linea_id}/override").status_code == 200

        assert self._carga(engine)["sin_producto_lineas"] == 3

    def test_the_upload_result_counts_the_lines_a_kept_fix_resolves(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _subir(engine, monkeypatch)
        assert _put(engine, _linea_id(engine, 103, 1), {"item_id": 502}).status_code == 200

        resultado = _subir(engine, monkeypatch)

        assert (resultado["sin_producto"]["lineas"], resultado["sin_producto"]["monto"]) == (2, 500.0)
        assert sorted(a["articulo"] for a in resultado["sin_producto"]["articulos"]) == [
            "Flete Ejemplo",
            "Servicio Tecnico (Manual)",
        ]
        assert self._carga(engine)["sin_producto_lineas"] == 2


class TestCostoDConstante:
    """Owner 11/12: Costo D is a dated admin constant; each document takes the % valid at its own date."""

    @staticmethod
    def _periodos(engine: Engine) -> None:
        # 6.5% until the 7th, 10% from the 7th (the admin panel closes the open version on the new fecha_desde).
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO pricing_constants (fecha_desde, fecha_hasta, costo_d_porcentaje) VALUES "
                    "('2026-01-01', '2026-10-07', 6.5), ('2026-10-07', NULL, 10)"
                )
            )

    def test_two_periods_each_document_at_its_date(self, engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
        _subir(engine, monkeypatch)
        self._periodos(engine)

        body = _listado(engine)

        # 101 (10-05): 1600 x 1.065 = 1704; 103 is dated on the boundary (10-07): the new 10%; 104 (10-08):
        # 1500 x 1.10 = 1650.
        assert _op(body, 101)["costo"] == 1704.0
        assert _op(body, 103)["costo_d_factor"] == 1.1
        assert (_op(body, 104)["costo"], _op(body, 104)["total_gauss"]) == (1650.0, 350.0)
        assert (_op(body, 101)["costo_d_factor"], _op(body, 104)["costo_d_factor"]) == (1.065, 1.1)
        # The plain cost basis has no factor whatever the period.
        assert _op(_listado(engine, costo="costo"), 104)["costo"] == 1500.0

    def test_a_manual_cost_takes_the_factor_of_its_document_date(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _subir(engine, monkeypatch)
        self._periodos(engine)

        response = _put(engine, _linea_id(engine, 104, 1), {"costo_unitario": 900})

        assert response.status_code == 200, response.text
        # 900 saved as Precio Costo; Costo D at 10-08 = 900 x 1.10 = 990, Total Gauss 2000 - 990 = 1010.
        assert (response.json()["precio_costo"], response.json()["costo"]) == (900.0, 990.0)
        assert response.json()["total_gauss"] == 1010.0
        assert _op(_listado(engine), 104)["costo"] == 990.0


def test_routes_are_registered_in_the_app() -> None:
    from app.main import app

    paths = set(app.openapi()["paths"])

    assert {
        "/api/ventas-fuera-pdf/operaciones/listado",
        "/api/ventas-fuera-pdf/sin-producto/resumen",
        "/api/ventas-fuera-pdf/lineas/{linea_id}/override",
        "/api/ventas-fuera-pdf/lineas/{linea_id}/override/confirmar",
    } <= paths


class TestEditarCosto:
    """A manual cost on a PDF line needs `ventas.editar_costo` on top of subir_pdf, and setting, removing or
    re-applying it writes an `auditoria` row in the same transaction (owner L0212-gbp-14: "manual edit
    (permission-gated, logged) is the only way to change a stored cost"). A product fix keeps needing subir_pdf only."""

    SIN_EDITAR = {SUBIR, VER, GANANCIA}

    def _venta(self, engine: Engine, linea_id: int) -> dict:
        [(empresa, tipo, letra, punto_venta)] = _q(
            engine,
            "SELECT o.empresa, o.tipo, o.letra, o.punto_venta FROM ventas_fuera_operaciones o "
            f"JOIN ventas_fuera_operacion_lineas l ON l.operacion_id = o.id WHERE l.id = {linea_id}",
        )
        return {
            "origen": "linea_pdf",
            "linea_id": linea_id,
            "empresa": empresa,
            "tipo": tipo,
            "letra": letra,
            "punto_venta": punto_venta,
            "numero": 101,
            "renglon": 1,
        }

    def _auditoria(self, engine: Engine) -> list:
        return _q(
            engine,
            "SELECT usuario_id, item_id, tipo_accion, valores_anteriores, valores_nuevos, comentario "
            "FROM auditoria ORDER BY id",
        )

    def test_a_manual_cost_without_editar_costo_is_403_and_changes_nothing(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _subir(engine, monkeypatch)
        linea_id = _linea_id(engine, 101, 1)

        response = _put(engine, linea_id, {"costo_unitario": 900, "item_id": 502}, self.SIN_EDITAR)

        assert response.status_code == 403
        fila = lineas(engine)[(101, 1)]
        assert (fila["precio_costo"], fila["item_id"]) == (Decimal("1600.00"), 501)
        assert _q(engine, "SELECT COUNT(*) FROM ventas_fuera_linea_overrides") == [(0,)]
        assert self._auditoria(engine) == []

    def test_removing_or_confirming_a_manual_cost_without_editar_costo_is_403(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _subir(engine, monkeypatch)
        linea_id = _linea_id(engine, 101, 1)
        assert _put(engine, linea_id, {"costo_unitario": 900}).status_code == 200
        client = _client(engine, self.SIN_EDITAR)

        assert client.delete(f"{BASE}/lineas/{linea_id}/override").status_code == 403
        assert client.post(f"{BASE}/lineas/{linea_id}/override/confirmar").status_code == 403
        assert lineas(engine)[(101, 1)]["precio_costo"] == Decimal("1800.00")
        assert _q(engine, "SELECT costo_unitario FROM ventas_fuera_linea_overrides") == [(Decimal("900.000000"),)]
        assert len(self._auditoria(engine)) == 1  # only the PUT that had the permission

    def test_a_product_fix_on_a_line_holding_a_manual_cost_needs_editar_costo(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Saving the fix re-snapshots and re-applies its manual cost (same effect as confirmar): a 'revisar' fix
        would put its cost back on the changed line. So any PUT on a fix holding a manual cost needs the permission."""
        _subir(engine, monkeypatch)
        assert _put(engine, _linea_id(engine, 101, 1), {"costo_unitario": 900}).status_code == 200
        _subir(engine, monkeypatch, _mundo(monitor_cantidad="3", monitor_precio="3000", monitor_costo="2400"))
        linea_id = _linea_id(engine, 101, 1)
        antes = lineas(engine)[(101, 1)]
        overrides_antes = _q(engine, "SELECT estado, item_id, costo_unitario FROM ventas_fuera_linea_overrides")

        response = _put(engine, linea_id, {"item_id": 502}, self.SIN_EDITAR)

        assert response.status_code == 403
        despues = lineas(engine)[(101, 1)]
        assert (despues["precio_costo"], despues["item_id"], despues["override_estado"]) == (
            antes["precio_costo"],
            antes["item_id"],
            "revisar",
        )
        assert _q(engine, "SELECT estado, item_id, costo_unitario FROM ventas_fuera_linea_overrides") == overrides_antes
        assert len(self._auditoria(engine)) == 1  # only the cost typed with the permission

    def test_a_product_fix_keeps_needing_only_subir_pdf(self, engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
        _subir(engine, monkeypatch)
        linea_id = _linea_id(engine, 103, 1)
        client = _client(engine, self.SIN_EDITAR)

        assert client.put(f"{BASE}/lineas/{linea_id}/override", json={"item_id": 502}).status_code == 200
        assert client.post(f"{BASE}/lineas/{linea_id}/override/confirmar").status_code == 200
        assert client.delete(f"{BASE}/lineas/{linea_id}/override").status_code == 200
        assert self._auditoria(engine) == []

    def test_setting_and_removing_a_manual_cost_are_logged_with_the_document_line(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _subir(engine, monkeypatch)
        linea_id = _linea_id(engine, 101, 1)
        client = _client(engine, TODOS)

        puesto = client.put(
            f"{BASE}/lineas/{linea_id}/override", json={"costo_unitario": 900, "motivo": "Lista de costos nueva"}
        )
        quitado = client.delete(f"{BASE}/lineas/{linea_id}/override")

        assert (puesto.status_code, quitado.status_code) == (200, 200), (puesto.text, quitado.text)
        venta = self._venta(engine, linea_id)
        assert self._auditoria(engine) == [
            (
                7,
                501,
                "VENTA_COSTO_EDITADO",
                {"venta": venta, "costo_unitario": None, "precio_costo": "1600"},
                {"venta": venta, "costo_unitario": "900", "precio_costo": "1800"},
                "Lista de costos nueva",
            ),
            (
                7,
                501,
                "VENTA_COSTO_EDITADO",
                {"venta": venta, "costo_unitario": "900", "precio_costo": "1800"},
                {"venta": venta, "costo_unitario": None, "precio_costo": "1600"},
                None,
            ),
        ]

    @pytest.mark.parametrize("costo", [0, -5, "abc"])
    def test_a_rejected_cost_leaves_the_line_unchanged_and_logs_nothing(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch, costo
    ) -> None:
        _subir(engine, monkeypatch)
        linea_id = _linea_id(engine, 101, 1)

        assert _put(engine, linea_id, {"costo_unitario": costo}).status_code == 422

        assert lineas(engine)[(101, 1)]["precio_costo"] == Decimal("1600.00")
        assert _q(engine, "SELECT COUNT(*) FROM ventas_fuera_linea_overrides") == [(0,)]
        assert self._auditoria(engine) == []


class TestAlcance:
    """metricas-vendedor-scope S2 (verbatim): "Each seller sees ONLY their own metrics. [...] A user without the
    permission and without a linked seller sees nothing (empty state with an explanation), never everything." The
    operations list, /operaciones and the "sin producto" summary follow it; the upload history (an uploader's view)
    needs seeing every salesperson or uploading."""

    def _vendedores(self, engine: Engine) -> None:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO tb_salesman (comp_id, sm_id, sm_name) VALUES "
                    "(1, 1, 'Vendedor Uno Ejemplo'), (1, 2, 'Vendedor Dos Ejemplo')"
                )
            )

    def test_a_seller_sees_only_their_documents_options_and_summary(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _subir(engine, monkeypatch)
        self._vendedores(engine)
        c = _client(engine, {VER, GANANCIA, COSTO, MARKUP}, sm_id=1)

        listado = c.get(f"{BASE}/operaciones/listado", params=RANGO)
        otro = c.get(f"{BASE}/operaciones/listado", params={**RANGO, "vendedores": DOS})
        operaciones = c.get(f"{BASE}/operaciones", params=RANGO)
        resumen = c.get(f"{BASE}/sin-producto/resumen", params=RANGO)

        assert listado.status_code == 200, listado.text
        body = listado.json()
        # Incident 11/12 A4: shown by the GBP salesman's name; the seller scope still matches the stored name.
        assert {op["vendedor"] for op in body["operaciones"]} == {"Vendedor Uno Ejemplo"}
        assert body["facets"]["vendedores"] == ["Vendedor Uno Ejemplo"]
        assert otro.json()["operaciones"] == []
        assert {op["vendedor"] for op in operaciones.json()} == {UNO}
        assert resumen.status_code == 200, resumen.text
        assert DOS not in resumen.text

    @pytest.mark.parametrize("ruta", ["/operaciones/listado", "/operaciones", "/sin-producto/resumen"])
    def test_without_a_linked_seller_nothing_is_shown(self, engine: Engine, ruta: str) -> None:
        resp = _client(engine, {VER}, sm_id=None).get(f"{BASE}{ruta}", params=RANGO)
        assert resp.status_code == 403
        assert SIN_LINK in resp.text

    @pytest.mark.parametrize("ruta", ["/cargas", "/alcances"])
    def test_the_upload_history_needs_every_salesperson_or_uploading(self, engine: Engine, ruta: str) -> None:
        assert _client(engine, {VER}, sm_id=1).get(f"{BASE}{ruta}").status_code == 403
        assert _client(engine, {VER, SUBIR}, sm_id=1).get(f"{BASE}{ruta}").status_code == 200
        assert _client(engine, {VER}).get(f"{BASE}{ruta}").status_code == 200


class TestDocumentoUnico:
    """Incident 11/12 A1/A2 on the list. Owner, verbatim: "same invoice numbers, order by order, under 2 different
    empresas -> everything doubled. So the document identity (tipo + pto vta + número) is THE key; empresa label must
    never split a document." Once `--aplicar` switched metrics to GBP (its applied backup is the marker), the PDF upload
    (any empresa label) is a control and the GBP operation of the same invoice is listed once."""

    def test_the_same_invoice_from_the_pdf_and_from_gbp_is_listed_once(
        self, engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO ventas_fuera_gbp_respaldos (desde, hasta, datos, aplicado_at)"
                    " VALUES ('2026-10-01', '2026-10-31', '{}', now())"
                )
            )
        try:
            _subir(engine, monkeypatch, reporte(doc(501, [linea(MONITOR, "MONITOR EJEMPLO 24", "1", "2000", "1600")])))
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO ventas_fuera_operaciones (origen, ct_transaction, empresa, vendedor, cliente, tipo,"
                        " letra, punto_venta, numero, fecha, importe, saldo, total_lineas, recargo_financiero) VALUES"
                        " ('gbp', 1, 'OTRA RAZON SOCIAL SA', :v, 'CLIENTE EJEMPLO', 'Fc', 'A', 9, 501, '2026-10-05',"
                        " 2420, 0, 2000, 0)"
                    ),
                    {"v": UNO},
                )

            body = _listado(engine)

            assert body["total"] == 1
            assert [(o["numero"], o["empresa"]) for o in body["operaciones"]] == [(501, "OTRA RAZON SOCIAL SA")]
        finally:
            with engine.begin() as conn:
                conn.execute(text("DELETE FROM ventas_fuera_gbp_respaldos"))
