"""vpf-vendedores-multi PR2 (L4-L6, Daniela D1): Ventas por fuera's "Clientes" view (`GET /ml-metricas/board/clientes`),
read-only, on real Postgres, through the HTTP API.

One row per customer (`fuera.cliente_key`; consumidor final is no customer) of the fuera lines the board keeps (period
and every board filter): units net of returns, Venta sin and con IVA, purchases, returns, average ticket, change vs the
previous period, top brands and categories; its history (first and last purchase, days between purchases, days since the
last one and whether it is late for its rhythm) over every loaded document; its data from our GBP mirror (tb_customer,
tb_fiscal_class, tb_state). Cost, Total Gauss and markup through the board's own line cost (owner L8: Costo D SI by
default) only with the por fuera profit view.
Every document, customer, product and amount here is INVENTED."""

# ruff: noqa: F811 -- the fixtures imported below are pytest parameters of the tests
from __future__ import annotations

import re
from datetime import date
from types import SimpleNamespace

import pytest
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import text

from app.api.deps import get_current_user
from app.models.cliente_contacto import ClienteContacto, ClienteVendedor
from app.models.commercial_transaction import CommercialTransaction
from app.models.tb_customer import TBCustomer
from app.models.tb_fiscal_class import TBFiscalClass
from app.models.tb_salesman import TBSalesman
from app.models.tb_state import TBState
from app.routers import ml_metricas
from tests.services.ml_daily_metrics.test_board_canal_postgres import (  # noqa: F401 -- fixtures
    NO_FUERA,
    FIGURAS_FUERA,
    PERMISOS,
    URL,
    Ln,
    _client,
    _doc,
    _env,
    _get,
    _libro,
    _monitor,
    _products,
    client,
    conn,
    db,
    fuera_engine,
)

pytestmark = pytest.mark.postgres

CLIENTES = f"{URL}/clientes"
COMPRAS = f"{URL}/clientes/compras"
UNO, DOS = "Vendedor Uno", "Vendedor Dos"
# Incident 11/12 A4: shown by the GBP salesman's name (the stored PDF name is the start of it).
UNO_GBP = "Vendedor Uno Ejemplo"
SEPTIEMBRE = {"canal": "fuera", "date_from": "2026-09-01", "date_to": "2026-09-30"}  # previous period: Aug 2-31


@pytest.fixture(scope="module", autouse=True)
def mirror_tables(fuera_engine):
    """Our GBP mirror (customers and documents), when the board's minimal schema lacks it."""
    # Our own customer data on top of it (PR3) references the users table: a stand-in when the schema lacks it.
    usuarios = not sa_inspect(fuera_engine).has_table("usuarios")
    if usuarios:
        with fuera_engine.begin() as conn:
            conn.execute(text("CREATE TABLE usuarios (id INTEGER PRIMARY KEY)"))
    tables = [
        TBCustomer.__table__,
        TBFiscalClass.__table__,
        TBState.__table__,
        CommercialTransaction.__table__,
        TBSalesman.__table__,
        ClienteContacto.__table__,
        ClienteVendedor.__table__,
    ]
    created = [t for t in tables if not sa_inspect(fuera_engine).has_table(t.name)]
    for table in created:
        table.create(fuera_engine)
    yield
    for table in reversed(created):
        table.drop(fuera_engine, checkfirst=True)
    if usuarios:
        with fuera_engine.begin() as conn:
            conn.execute(text("DROP TABLE usuarios"))


def _mirror(db) -> None:
    """Customer 100 is in the mirror; customer 200 is not."""
    db.execute(text("INSERT INTO tb_fiscal_class (fc_id, fc_desc) VALUES (1, 'IVA Responsable Inscripto')"))
    db.execute(text("INSERT INTO tb_state (country_id, state_id, state_desc) VALUES (54, 1, 'Provincia Ejemplo')"))
    db.execute(
        text(
            "INSERT INTO tb_customer (comp_id, cust_id, cust_name, cust_name1, fc_id, cust_taxnumber, cust_city, "
            "country_id, state_id, cust_phone1, cust_email, prli_id) VALUES (1, 100, 'CLIENTE A', 'RAZON A SA', 1, "
            "'20000000001', 'Ciudad Ejemplo', 54, 1, '0000-0000', 'cliente.a@example.com', 3)"
        )
    )


def _seed(db) -> None:
    """Customer 100: August (previous period) a monitor; September a monitor (Uno), two books (Dos) and one book
    returned (Dos). Customer 200: two monitors on Sept 1 and 3. A consumidor final document."""
    _products(db)
    _mirror(db)
    a = {"cliente": "CLIENTE A", "cliente_codigo": "100"}
    _doc(db, date(2026, 8, 20), "1210", [_monitor("1000", "800")], **a)
    _doc(db, date(2026, 9, 10), "1210", [_monitor("1000", "800")], **a)
    _doc(db, date(2026, 9, 20), "4420", [_libro("2000", "1500"), _libro("2000", "1500")], vendedor=DOS, **a)
    nc = Ln("-2000", "-1500", codigo="7790000000024", articulo="LIBRO EJEMPLO", cantidad="-1")
    _doc(db, date(2026, 9, 22), "-2210", [nc], tipo="Nc", vendedor=DOS, **a)
    b = {"cliente": "CLIENTE B", "cliente_codigo": "200"}
    _doc(db, date(2026, 9, 1), "1210", [_monitor("1000", "800")], **b)
    _doc(db, date(2026, 9, 3), "1210", [_monitor("1000", "800")], **b)
    _doc(db, date(2026, 9, 15), "1210", [_monitor("1000", "800")], cliente="CONSUMIDOR FINAL", cliente_codigo="1")
    _gbp_documents(db)


# GBP's sale condition id per document date (`st_id`); 99 is one no name is known for.
CONDICION = {date(2026, 9, 20): 26, date(2026, 9, 3): 99}


def _gbp_documents(db) -> None:
    """Each loaded operation's document in our GBP mirror (same point of sale, number -- zero-padded as GBP may print
    it -- and day) with its sale condition: 1 (Contado) unless `CONDICION` says otherwise."""
    for op_id, punto_venta, numero, fecha in db.execute(
        text("SELECT id, punto_venta, numero, fecha FROM ventas_fuera_operaciones")
    ).all():
        db.execute(
            text(
                "INSERT INTO tb_commercial_transactions (ct_transaction, ct_pointofsale, ct_docnumber, ct_date, st_id)"
                " VALUES (:ct, :pv, :num, :fecha, :st)"
            ),
            {
                "ct": 900000 + op_id,
                "pv": punto_venta,
                "num": f"{numero:08d}",
                "fecha": fecha,
                "st": CONDICION.get(fecha, 1),
            },
        )


def _by_code(body: dict) -> dict:
    return {row["codigo"]: row for row in body["rows"]}


class TestClientes:
    def test_one_row_per_customer_with_its_period_figures(self, client, db):
        _seed(db)
        a = _by_code(_get(client, CLIENTES, **SEPTIEMBRE))["100"]
        assert a["nombre"] == "CLIENTE A"
        assert a["vendedores"] == [DOS, UNO]
        # Units net of the returned book; purchases count invoices, not the credit note.
        assert (a["unidades"], a["compras"]) == (2, 2)
        assert (a["devoluciones_unidades"], a["devoluciones_importe"]) == (1, 2000.0)
        # The returned book with VAT (its credit note's 2210), for the screen's Con IVA switch.
        assert a["devoluciones_importe_con_iva"] == 2210.0
        assert (a["ventas_sin_iva"], a["ventas_con_iva"]) == (3000.0, 1210.0 + 4420.0 - 2210.0)
        assert a["ticket_promedio"] == 1500.0
        # 3000 vs the previous period's 1000.
        assert a["variacion_pct"] == 200.0
        assert a["top_marcas"] == ["MarcaDos", "MarcaUno"]
        assert a["top_rubros"] == ["Cat"]
        # GBP's sale condition (`st_id` of the mirrored document) of its last purchase, and the mix newest first; the
        # credit note is no purchase.
        assert a["condicion_venta"] == "06-Tienda Nube"
        assert a["condiciones_venta"] == ["06-Tienda Nube", "01-Contado"]

    def test_its_history_rhythm_and_whether_it_is_late(self, client, db):
        _seed(db)
        body = _get(client, CLIENTES, **SEPTIEMBRE)
        rows = _by_code(body)
        a, b = rows["100"], rows["200"]
        # Invoices on Aug 20, Sep 10 and Sep 20 (the credit note is no purchase); today is Sep 30.
        assert (a["primera_compra"], a["ultima_compra"], a["dias_sin_comprar"]) == ("2026-08-20", "2026-09-20", 10)
        assert a["frecuencia_dias"] == 15.5
        assert a["atrasado"] is False
        # Every 2 days, and 27 days without buying.
        assert (b["frecuencia_dias"], b["dias_sin_comprar"], b["atrasado"]) == (2.0, 27, True)
        assert b["variacion_pct"] is None  # nothing in the previous period
        # A condition id with no name yet reads as its id.
        assert b["condicion_venta"] == "Cond. 99"
        # The first loaded document, for the "desde" of first purchase and returns.
        assert body["datos_desde"] == "2026-08-20"

    def test_consumidor_final_is_no_row_but_is_counted_apart(self, client, db):
        _seed(db)
        body = _get(client, CLIENTES, **SEPTIEMBRE)
        assert set(_by_code(body)) == {"100", "200"}
        assert body["consumidor_final_operaciones"] == 1

    def test_customer_data_from_our_gbp_mirror(self, client, db):
        _seed(db)
        # Another company's customer with the same code is not this one.
        db.execute(
            text(
                "INSERT INTO tb_customer (comp_id, cust_id, cust_name, cust_name1, cust_taxnumber, cust_phone1) "
                "VALUES (2, 100, 'OTRA EMPRESA', 'OTRA SA', '30000000009', '9999-9999')"
            )
        )
        db.execute(text("INSERT INTO tb_salesman (comp_id, sm_id, sm_name) VALUES (2, 10, 'De otra empresa')"))
        db.execute(text("UPDATE tb_customer SET sm_id = 10 WHERE comp_id = 1 AND cust_id = 100"))
        db.execute(text("INSERT INTO tb_salesman (comp_id, sm_id, sm_name) VALUES (1, 10, 'Vendedor ML')"))
        rows = _by_code(_get(client, CLIENTES, **SEPTIEMBRE))
        a = rows["100"]
        assert (a["cuit"], a["condicion_iva"], a["razon_social"]) == (
            "20000000001",
            "IVA Responsable Inscripto",
            "RAZON A SA",
        )
        assert (a["localidad"], a["provincia"]) == ("Ciudad Ejemplo", "Provincia Ejemplo")
        assert (a["telefono"], a["email"], a["lista_precios"]) == ("0000-0000", "cliente.a@example.com", "Lista 3")
        assert [t["valor"] for t in a["telefonos"]] == ["0000-0000"]
        assert a["vendedor_cliente"]["gbp_nombre"] == "Vendedor ML"
        b = rows["200"]  # not in the mirror
        assert b["cuit"] is None and b["condicion_iva"] is None and b["telefono"] is None and b["lista_precios"] is None

    def test_effective_contacts_and_vendedor_gbp_first_then_ours(self, conn, client, db, monkeypatch):
        """PR3: GBP's values win and come first; ours that differ are listed after them (one equal to GBP's is not
        repeated); without a GBP value ours is the one shown. The vendedor assigned in Pricing over GBP's generic one,
        both sent."""
        _seed(db)
        db.execute(
            text(
                "INSERT INTO tb_salesman (comp_id, sm_id, sm_name) VALUES (1, 10, 'Vendedor ML'), (1, 5, 'Vendedora Uno')"
            )
        )
        db.execute(text("UPDATE tb_customer SET sm_id = 10, cust_email = NULL WHERE cust_id = 100"))
        db.execute(
            text(
                "INSERT INTO clientes_contactos (cust_id, tipo, valor, valor_normalizado, fuente) VALUES "
                "(100, 'telefono', '11 2345-6789', '1123456789', 'manual'), "
                "(100, 'telefono', '+54 0000-0000', '00000000', 'whatsapp'), "
                "(100, 'email', 'compras@example.com', 'compras@example.com', 'manual')"
            )
        )
        db.execute(text("INSERT INTO cliente_vendedor (cust_id, sm_id) VALUES (100, 5)"))
        rows = _by_code(_get(client, CLIENTES, **SEPTIEMBRE))
        a = rows["100"]
        assert a["telefono"] == "0000-0000"
        assert [(t["valor"], t["fuente"]) for t in a["telefonos"]] == [("0000-0000", "gbp"), ("11 2345-6789", "manual")]
        assert a["email"] == "compras@example.com"
        assert [(e["valor"], e["fuente"]) for e in a["emails"]] == [("compras@example.com", "manual")]
        assert a["vendedor_cliente"] == {
            "sm_id": 5,
            "nombre": "Vendedora Uno",
            "fuente": "pricing",
            "gbp_sm_id": 10,
            "gbp_nombre": "Vendedor ML",
            # Neither `clientes.asignar_vendedor` nor this customer's seller: shown, not changeable.
            "asignable": False,
        }
        con_permiso = _client(conn, monkeypatch, PERMISOS | {"clientes.asignar_vendedor"})
        assert _by_code(_get(con_permiso, CLIENTES, **SEPTIEMBRE))["100"]["vendedor_cliente"]["asignable"] is True
        b = rows["200"]  # not in the mirror: nothing to show or edit
        assert b["telefonos"] == [] and b["emails"] == [] and b["vendedor_cliente"] is None

    def test_profit_on_the_board_cost_basis_only_with_the_profit_view(self, conn, db, monkeypatch, client):
        _seed(db)
        a = _by_code(_get(client, CLIENTES, **SEPTIEMBRE))["100"]
        # Costo D SI: (800 + 1500 + 1500 - 1500) x 1.065.
        assert (a["costo"], a["total_gauss"]) == (2449.5, 550.5)
        assert a["markup_pct"] == round(550.5 / 2449.5 * 100, 1)
        a = _by_code(_get(client, CLIENTES, costo="costo", **SEPTIEMBRE))["100"]
        assert (a["costo"], a["total_gauss"]) == (2300.0, 700.0)
        hidden = _client(conn, monkeypatch, PERMISOS - FIGURAS_FUERA)
        for row in _get(hidden, CLIENTES, **SEPTIEMBRE)["rows"]:
            assert row["ventas_sin_iva"] > 0
            assert "costo" not in row and "total_gauss" not in row and "markup_pct" not in row

    @pytest.mark.parametrize(
        ("permiso", "clave"),
        [
            ("ventas_fuera.ver_costo", "costo"),
            ("ventas_fuera.ver_ganancia", "total_gauss"),
            ("ventas_fuera.ver_markup", "markup_pct"),
        ],
    )
    def test_each_figure_permission_shows_only_its_figure(self, conn, db, monkeypatch, permiso, clave):
        """metricas-vendedor-scope S3: cost, ganancia and markup are separate permissions."""
        _seed(db)
        c = _client(conn, monkeypatch, (PERMISOS - FIGURAS_FUERA) | {permiso})
        rows = _get(c, CLIENTES, **SEPTIEMBRE)["rows"]
        assert rows
        for row in rows:
            assert {k for k in ("costo", "total_gauss", "markup_pct") if row.get(k) is not None} == {clave}

    def test_the_board_filters_narrow_it_like_the_page(self, client, db):
        _seed(db)
        rows = _by_code(_get(client, CLIENTES, vendedores=DOS, **SEPTIEMBRE))
        assert set(rows) == {"100"}
        assert (rows["100"]["unidades"], rows["100"]["ventas_sin_iva"], rows["100"]["vendedores"]) == (1, 2000.0, [DOS])
        rows = _by_code(_get(client, CLIENTES, marcas="MarcaUno", **SEPTIEMBRE))
        assert (rows["100"]["unidades"], rows["100"]["ventas_sin_iva"], rows["100"]["top_marcas"]) == (
            1,
            1000.0,
            ["MarcaUno"],
        )

    def test_the_ranking_by_brand_counts_only_the_chosen_brands(self, client, db):
        """Owner L4 (metricas-fuera-ranking-clientes): Daniela's "ranking por marcas" is this ranking filtered by one
        or more brands -- units and Venta of those brands only, net of their returns."""
        _seed(db)
        # MarcaDos (the books): only customer A bought it -- two, one returned.
        rows = _by_code(_get(client, CLIENTES, marcas="MarcaDos", **SEPTIEMBRE))
        assert set(rows) == {"100"}
        assert (rows["100"]["unidades"], rows["100"]["ventas_sin_iva"], rows["100"]["compras"]) == (1, 2000.0, 1)
        assert rows["100"]["devoluciones_unidades"] == 1
        # Both brands: every purchase counts again.
        rows = _by_code(_get(client, CLIENTES, marcas="MarcaUno,MarcaDos", **SEPTIEMBRE))
        assert (rows["100"]["unidades"], rows["100"]["ventas_sin_iva"]) == (2, 3000.0)
        assert (rows["200"]["unidades"], rows["200"]["ventas_sin_iva"]) == (2, 2000.0)

    def test_a_seller_s_ranking_by_brand_is_their_own_lines_without_cost_and_no_pm_brands_needed(
        self, conn, db, monkeypatch
    ):
        """The ranking by brand keeps the seller scope (metricas-vendedor-scope S2) and the figure permissions (S3);
        por fuera is NOT narrowed by the user's PM brands (owner L-new2 09/12: "los vendedores no debería necesitar
        el permiso de marca para ver métricas por fuera")."""
        _seed(db)
        # Vendedor Uno also sold a book (MarcaDos) to customer B; Vendedor Dos sold customer A two (one returned).
        _doc(db, date(2026, 9, 5), "2210", [_libro("2000", "1500")], cliente="CLIENTE B", cliente_codigo="200")
        db.execute(
            text(
                "INSERT INTO tb_salesman (comp_id, sm_id, sm_name)"
                " VALUES (1, 31, 'Vendedor Uno Ejemplo'), (1, 32, 'Vendedor Dos Ejemplo')"
            )
        )
        db.flush()
        permisos = PERMISOS - {"ventas_fuera.ver_todos_vendedores"} - FIGURAS_FUERA
        uno = _client(conn, monkeypatch, permisos)
        uno.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
            id=7, es_superadmin=False, activo=True, sm_id=31, _permisos_cache=set(permisos)
        )

        def ranking() -> dict:
            body = _get(uno, CLIENTES, marcas="MarcaDos", **SEPTIEMBRE)
            for row in body["rows"]:
                assert "costo" not in row and "total_gauss" not in row and "markup_pct" not in row
            # The row's purchases (its detail) follow the same scope.
            compras = _get(uno, COMPRAS, cliente="c:200", marcas="MarcaDos", **SEPTIEMBRE)["compras"]
            assert [(c["fecha"], c["vendedor"]) for c in compras] == [("2026-09-05", UNO_GBP)]
            return _by_code(body)

        rows = ranking()
        assert set(rows) == {"200"}
        assert (rows["200"]["unidades"], rows["200"]["ventas_sin_iva"], rows["200"]["vendedores"]) == (
            1,
            2000.0,
            [UNO_GBP],
        )
        # A user with NO PM brands (an empty `marcas_pm` scope) sees the same ranking.
        monkeypatch.setattr(ml_metricas, "_scope_pairs", lambda db, user: [])
        assert ranking() == rows

    def test_a_seller_whose_pm_brands_exclude_the_brand_still_ranks_his_own_lines_of_it(self, conn, db, monkeypatch):
        """Por fuera is never narrowed by the PM brands (owner L-new2 09/12, metricas-vendedor-scope): a seller whose
        PM scope is MarcaUno only still ranks his own MarcaDos lines; the seller scope still drops the other seller's."""
        _seed(db)
        # Vendedor Uno sold a book (MarcaDos) to customer B; Vendedor Dos sold customer A two (one returned).
        _doc(db, date(2026, 9, 5), "2210", [_libro("2000", "1500")], cliente="CLIENTE B", cliente_codigo="200")
        db.execute(
            text(
                "INSERT INTO tb_salesman (comp_id, sm_id, sm_name)"
                " VALUES (1, 31, 'Vendedor Uno Ejemplo'), (1, 32, 'Vendedor Dos Ejemplo')"
            )
        )
        db.flush()
        # His PM brands: MarcaUno only (the (marca, categoría) pairs `_scope_pairs` resolves, upper-cased).
        monkeypatch.setattr(ml_metricas, "_scope_pairs", lambda db, user: [("MARCAUNO", "CAT")])
        permisos = PERMISOS - {"ventas_fuera.ver_todos_vendedores"}
        uno = _client(conn, monkeypatch, permisos)
        uno.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
            id=7, es_superadmin=False, activo=True, sm_id=31, _permisos_cache=set(permisos)
        )

        rows = _by_code(_get(uno, CLIENTES, marcas="MarcaDos", **SEPTIEMBRE))
        assert set(rows) == {"200"}
        assert (rows["200"]["unidades"], rows["200"]["ventas_sin_iva"], rows["200"]["vendedores"]) == (
            1,
            2000.0,
            [UNO_GBP],
        )
        assert rows["200"]["top_marcas"] == ["MarcaDos"]
        compras = _get(uno, COMPRAS, cliente="c:200", marcas="MarcaDos", **SEPTIEMBRE)["compras"]
        assert [(c["fecha"], c["vendedor"]) for c in compras] == [("2026-09-05", UNO_GBP)]

    def test_fuera_permission_and_canal(self, conn, db, monkeypatch, client):
        _seed(db)
        assert _client(conn, monkeypatch, NO_FUERA).get(CLIENTES, params=SEPTIEMBRE).status_code == 403
        assert client.get(CLIENTES, params={**SEPTIEMBRE, "canal": "ml"}).status_code == 422

    def test_mis_clientes_are_those_whose_effective_vendedor_is_the_user_s(self, conn, db, monkeypatch, client):
        """usuario-vendedor S3: `mios` keeps the customers whose effective vendedor (GBP's person, else the one
        assigned in Pricing, which wins) is the logged user's linked vendedor; a user with none linked has no customers."""
        _seed(db)
        db.execute(
            text(
                "INSERT INTO tb_salesman (comp_id, sm_id, sm_name) VALUES (1, 10, 'Vendedor ML'), (1, 5, 'Vendedora Uno')"
            )
        )
        db.execute(text("UPDATE tb_customer SET sm_id = 10 WHERE cust_id = 100"))
        db.execute(text("INSERT INTO cliente_vendedor (cust_id, sm_id) VALUES (100, 5)"))

        def como(sm_id):
            c = _client(conn, monkeypatch)
            c.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
                id=7, es_superadmin=False, activo=True, _permisos_cache=set(PERMISOS), sm_id=sm_id
            )
            return c

        assert set(_by_code(_get(como(5), CLIENTES, mios="true", **SEPTIEMBRE))) == {"100"}
        assert _get(como(6), CLIENTES, mios="true", **SEPTIEMBRE)["rows"] == []
        assert _get(como(None), CLIENTES, mios="true", **SEPTIEMBRE)["rows"] == []
        # Owner 17/12: the one assigned in Pricing wins over GBP's person too; without it, GBP's person counts.
        db.execute(text("UPDATE tb_customer SET sm_id = 6 WHERE cust_id = 100"))
        assert set(_by_code(_get(como(5), CLIENTES, mios="true", **SEPTIEMBRE))) == {"100"}
        assert _get(como(6), CLIENTES, mios="true", **SEPTIEMBRE)["rows"] == []
        db.execute(text("DELETE FROM cliente_vendedor WHERE cust_id = 100"))
        assert set(_by_code(_get(como(6), CLIENTES, mios="true", **SEPTIEMBRE))) == {"100"}
        # Without `mios` every customer is there, whoever asks.
        assert set(_by_code(_get(como(None), CLIENTES, **SEPTIEMBRE))) == {"100", "200"}


class TestComprasDelCliente:
    """Daniela D1 "qué compró, cuánto y cuándo": a customer's documents of the period, each with its products."""

    def test_each_purchase_with_its_products_newest_first(self, client, db):
        _seed(db)
        body = _get(client, COMPRAS, cliente="c:100", **SEPTIEMBRE)
        compras = body["compras"]
        # Sep 22 (the credit note), Sep 20, Sep 10; August is the previous period.
        assert [c["fecha"] for c in compras] == ["2026-09-22", "2026-09-20", "2026-09-10"]
        nc, libros, monitor = compras
        assert re.fullmatch(r"Fc A 0009-\d{8}", libros["documento"])
        assert libros["vendedor"] == DOS
        # The two books of the document read as one product line.
        assert libros["lineas"] == [
            {
                "articulo": "LIBRO EJEMPLO",
                "marca": "MarcaDos",
                "unidades": 2.0,
                "importe_sin_iva": 4000.0,
                "importe_con_iva": 4420.0,
            }
        ]
        assert (libros["unidades"], libros["importe_sin_iva"], libros["importe_con_iva"]) == (2.0, 4000.0, 4420.0)
        assert monitor["lineas"][0]["marca"] == "MarcaUno" and monitor["vendedor"] == UNO
        # A return: its own type, negative.
        assert nc["devolucion"] is True and nc["documento"].startswith("Nc A ")
        assert (nc["unidades"], nc["importe_sin_iva"], nc["importe_con_iva"]) == (-1.0, -2000.0, -2210.0)
        assert libros["devolucion"] is False

    def test_the_board_filters_narrow_it_and_another_customer_is_not_there(self, client, db):
        _seed(db)
        solo_uno = _get(client, COMPRAS, cliente="c:100", vendedores=UNO, **SEPTIEMBRE)["compras"]
        assert [c["fecha"] for c in solo_uno] == ["2026-09-10"]
        assert [c["fecha"] for c in _get(client, COMPRAS, cliente="c:200", **SEPTIEMBRE)["compras"]] == [
            "2026-09-03",
            "2026-09-01",
        ]
        assert _get(client, COMPRAS, cliente="c:999", **SEPTIEMBRE)["compras"] == []

    def test_fuera_permission_and_canal(self, conn, db, monkeypatch, client):
        _seed(db)
        params = {**SEPTIEMBRE, "cliente": "c:100"}
        assert _client(conn, monkeypatch, NO_FUERA).get(COMPRAS, params=params).status_code == 403
        assert client.get(COMPRAS, params={**params, "canal": "ml"}).status_code == 422
        assert client.get(COMPRAS, params=SEPTIEMBRE).status_code == 422  # no customer
