"""The sale entry screen's endpoints (odoo-roadmap track C, P5): who may use them, what can be chosen, the prices of
Tienda, and drafts that are saved, corrected and never overwritten. On Postgres, for the costo SI reader and the
tables' own rules. Invented data."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import get_current_user
from app.core.database import get_async_db, get_db
from app.main import app as fastapi_app
from app.models.equipo import Equipo
from app.models.markup_tienda import MarkupTiendaBrand
from app.models.odoo_cliente import OdooCliente
from app.models.odoo_producto import SINCRONIZADO, OdooProducto
from app.models.precio_gremio_override import PrecioGremioOverride
from app.models.producto import ProductoERP, ProductoPricing
from app.models.rol import Rol
from app.models.tb_brand import TBBrand
from app.models.tb_customer import TBCustomer
from app.models.tb_salesman import TBSalesman
from app.models.tipo_cambio import TipoCambio
from app.models.usuario import AuthProvider, RolUsuario, Usuario
from app.models.venta_pedido import VentaPedido
from app.services import ventas_pedidos
from tests.routers._pg_app import engine  # noqa: F401 - Postgres instead of the conftest's SQLite

pytestmark = pytest.mark.postgres

URL = "/api/ventas-fuera-pedidos"
PERMISO = "ventas_fuera.enter_orders"
CLIENTE, SOLO_GBP, INACTIVO = 501, 502, 503
CABLE, MOUSE, SIN_ODOO, EXENTO = 7001, 7002, 7003, 7004
ANA, BETO = 11, 12


@pytest.fixture()
def db(engine: Engine) -> Iterator[Session]:  # noqa: F811
    connection = engine.connect()
    transaction = connection.begin()
    # As the application's sessions: nothing is flushed by itself.
    session = sessionmaker(bind=connection, autoflush=False, join_transaction_mode="create_savepoint")()
    session.add(Equipo(nombre="Global", es_global=True))
    _sembrar(session)
    yield session
    session.close()
    transaction.rollback()
    connection.close()


def _sembrar(db: Session) -> None:
    db.add(TipoCambio(moneda="USD", fecha=date(2026, 1, 1), compra=1000.0, venta=1000.0))
    for sm_id, nombre in ((ANA, "Ana Demo"), (BETO, "Beto Demo")):
        db.add(TBSalesman(comp_id=1, sm_id=sm_id, sm_name=nombre, sm_disabled=False))
    for cust_id, nombre, documento in (
        (CLIENTE, "Comercio Demo SA", "30-00000000-7"),
        (SOLO_GBP, "Comercio Viejo SRL", "30-00000001-5"),
        (INACTIVO, "Comercio Cerrado", "30-00000002-3"),
    ):
        db.add(
            TBCustomer(
                comp_id=1,
                cust_id=cust_id,
                cust_name=nombre,
                cust_taxnumber=documento,
                cust_city="Ciudad Demo",
                cust_inactive=cust_id == INACTIVO,
            )
        )
    db.add(
        OdooCliente.desde_gbp(
            CLIENTE,
            nombre="Comercio Demo SA",
            documento_tipo="CUIT",
            documento="30000000007",
            condicion_fiscal="Responsable Inscripto",
            origen="alta",
        )
    )
    db.add(TBBrand(comp_id=1, brand_id=1, brand_desc="DEMO"))
    db.add(MarkupTiendaBrand(comp_id=1, brand_id=1, brand_desc="DEMO", markup_porcentaje=20.0, activo=True))
    for item_id, descripcion, iva in (
        (CABLE, "Cable demo", 21.0),
        (MOUSE, "Mouse demo", 10.5),
        (SIN_ODOO, "Teclado demo", 21.0),
        (EXENTO, "Libro demo", 0.0),
    ):
        db.add(
            ProductoERP(
                item_id=item_id,
                codigo=f"C{item_id}",
                descripcion=descripcion,
                marca="DEMO",
                costo=1000.0 if item_id != MOUSE else 0.0,
                moneda_costo="ARS",
                iva=iva,
                activo=True,
            )
        )
        if item_id != SIN_ODOO:
            db.add(
                OdooProducto(
                    pricing_item_id=item_id,
                    odoo_product_id=item_id,
                    odoo_template_id=item_id,
                    estado=SINCRONIZADO,
                    hash_enviado="x",
                )
            )
    db.flush()
    db.add(ProductoPricing(item_id=CABLE, markup_calculado=30.0))
    db.flush()


@pytest.fixture()
def usuario(db: Session) -> Usuario:
    rol = Rol(codigo="ADMIN", nombre="Administrador", es_sistema=True, orden=1, activo=True)
    db.add(rol)
    db.flush()
    user = Usuario(
        username="operador",
        email="operador@example.com",
        nombre="Operador Demo",
        password_hash="x",
        rol=RolUsuario.ADMIN,
        rol_id=rol.id,
        auth_provider=AuthProvider.LOCAL,
        activo=True,
    )
    db.add(user)
    db.flush()
    user._permisos_cache = {PERMISO}
    return user


@pytest.fixture()
def client(db: Session, usuario: Usuario) -> Iterator[TestClient]:
    def _db():
        yield db

    async def _async_db():
        yield db

    fastapi_app.dependency_overrides |= {
        get_db: _db,
        get_async_db: _async_db,
        get_current_user: lambda: usuario,
    }
    with TestClient(fastapi_app) as c:
        yield c
    fastapi_app.dependency_overrides.clear()


def _pedido(**cambios) -> dict:
    return {
        "pricing_cust_id": CLIENTE,
        "sm_id": ANA,
        "lineas": [
            {"item_id": CABLE, "cantidad": 3, "precio_neto": "100.50"},
            {"item_id": MOUSE, "cantidad": 1, "precio_neto": "1000"},
        ],
        **cambios,
    }


def _guardar(client: TestClient, **cambios) -> dict:
    r = client.post(URL, json=_pedido(**cambios))
    assert r.status_code == 201, r.text
    return r.json()


def _mensaje(r) -> str:
    return str(r.json())


# --- who ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("metodo", "ruta"),
    [("get", ""), ("post", ""), ("put", "/1"), ("get", "/opciones"), ("get", "/clientes?q=demo")]
    + [("get", "/productos?q=demo"), ("get", "/productos/elegidos?item_id=1"), ("get", "/clientes/1")],
)
def test_only_with_its_own_permission(client, usuario, metodo, ruta) -> None:
    """The permissions of the neighbouring screens do not open it."""
    usuario._permisos_cache = {"ventas_fuera.subir_pdf", "ventas_fuera.ver_metricas_pdf", "clientes.ver"}
    assert client.request(metodo, URL + ruta, json=_pedido()).status_code == 403


# --- what can be chosen ------------------------------------------------------------------------------------------


def test_customers_are_found_as_in_clientes_and_only_those_with_their_own_record_can_be_chosen(client) -> None:
    filas = client.get(f"{URL}/clientes", params={"q": "comercio"}).json()
    assert [(f["cust_id"], f["motivo"]) for f in filas] == [(CLIENTE, None), (SOLO_GBP, "Falta pasarlo a Odoo")]
    assert filas[0] == {
        "cust_id": CLIENTE,
        "nombre": "Comercio Demo SA",
        "documento_tipo": "CUIT",
        "documento": "30000000007",
        "condicion_iva": "Responsable Inscripto",
        "localidad": "Ciudad Demo",
        "motivo": None,
    }
    assert [f["cust_id"] for f in client.get(f"{URL}/clientes", params={"q": "30000000007"}).json()] == [CLIENTE]


def test_a_customer_is_read_by_its_number(client) -> None:
    """The one the customer window has just created or found."""
    assert client.get(f"{URL}/clientes/{CLIENTE}").json()["nombre"] == "Comercio Demo SA"
    assert client.get(f"{URL}/clientes/{SOLO_GBP}").json()["motivo"] == "Falta pasarlo a Odoo"
    assert client.get(f"{URL}/clientes/{INACTIVO}").json()["motivo"] == "Está inactivo"
    assert client.get(f"{URL}/clientes/999").status_code == 404


def test_products_carry_the_prices_of_tienda_and_why_one_cannot_be_chosen(client) -> None:
    filas = {f["item_id"]: f for f in client.get(f"{URL}/productos", params={"q": "demo"}).json()}
    # Costo D 6.5 % by default: gremio 1000 x 1.065 x 1.20, sugerido 1000 x 1.065 x 1.30.
    assert (filas[CABLE]["precio_gremio"], filas[CABLE]["precio_sugerido"]) == ("1278.00", "1384.50")
    assert filas[CABLE]["motivo"] is None and filas[CABLE]["iva"] == "21.00"
    assert (filas[MOUSE]["precio_gremio"], filas[MOUSE]["precio_sugerido"]) == (None, None)  # no cost, no price
    assert "Odoo" in filas[SIN_ODOO]["motivo"]
    assert "IVA" in filas[EXENTO]["motivo"]
    assert not any("costo" in campo or "markup" in campo for campo in filas[CABLE])


def test_the_products_of_a_draft_are_read_again(client) -> None:
    filas = client.get(f"{URL}/productos/elegidos", params={"item_id": [MOUSE, CABLE, 999]}).json()
    assert [f["item_id"] for f in filas] == [MOUSE, CABLE]
    assert filas[1]["precio_gremio"] == "1278.00"


def test_the_prices_are_the_ones_tienda_shows(client, db, usuario) -> None:
    db.add(PrecioGremioOverride(item_id=MOUSE, precio_gremio_sin_iva_manual=555.5, precio_gremio_con_iva_manual=613.83))
    db.flush()
    usuario._permisos_cache = {PERMISO, "productos.ver_tienda"}
    original = db.execute

    class _Vacio:
        def fetchall(self) -> list:
            return []

    def execute(statement, *args, **kwargs):  # Tienda also reads views this schema does not have
        ajena = any(v in str(statement) for v in ("tienda_nube_productos", "v_ml_catalog_status_latest"))
        return _Vacio() if ajena else original(statement, *args, **kwargs)

    db.execute = execute
    tienda = {p["item_id"]: p for p in client.get("/api/productos/tienda").json()["productos"]}
    for fila in client.get(f"{URL}/productos", params={"q": "demo"}).json():
        for campo in ("precio_gremio", "precio_sugerido"):
            esperado = tienda[fila["item_id"]][f"{campo}_sin_iva"]
            assert fila[campo] == (None if esperado is None else f"{Decimal(str(esperado)):.2f}")
    assert tienda[MOUSE]["precio_gremio_sin_iva"] == 555.5


# --- drafts ------------------------------------------------------------------------------------------------------


def test_a_draft_keeps_the_sale_and_its_totals_by_rate(client, db) -> None:
    pedido = _guardar(client)
    assert (pedido["estado"], pedido["editable"], pedido["creado_por"]) == ("borrador", True, "Operador Demo")
    assert pedido["cliente"]["nombre"] == "Comercio Demo SA"
    assert pedido["vendedor"] == {"sm_id": ANA, "nombre": "Ana Demo"}
    # The description and the IVA rate are the product's, nobody types them.
    linea = pedido["lineas"][0]
    assert (linea["codigo"], linea["descripcion"], linea["iva"]) == ("C7001", "Cable demo", "21.00")
    assert pedido["neto"] == "1301.50"
    assert pedido["iva"] == [{"tasa": "10.50", "importe": "105.00"}, {"tasa": "21.00", "importe": "63.32"}]
    assert pedido["total"] == "1469.82"
    guardado = db.get(VentaPedido, pedido["id"])
    assert (guardado.canal, guardado.moneda, guardado.stock_estado) == ("fuera", "ARS", "pendiente")
    assert client.get(URL).json() == {"total": 1, "pedidos": [pedido]}


@pytest.mark.parametrize(
    ("cambios", "texto"),
    [
        ({"pricing_cust_id": SOLO_GBP}, "Odoo"),
        ({"pricing_cust_id": INACTIVO}, "inactivo"),
        ({"pricing_cust_id": 999}, "cliente"),
        ({"sm_id": None}, "vendedor"),
        ({"sm_id": 99}, "endedor"),
        ({"lineas": []}, "lineas"),
        ({"lineas": [{"item_id": SIN_ODOO, "cantidad": 1, "precio_neto": "1"}]}, "Teclado demo"),
        ({"lineas": [{"item_id": EXENTO, "cantidad": 1, "precio_neto": "1"}]}, "Libro demo"),
        ({"lineas": [{"item_id": 1, "cantidad": 1, "precio_neto": "1"}]}, "producto"),
        ({"lineas": [{"item_id": CABLE, "cantidad": 0, "precio_neto": "1"}]}, "cantidad"),
        ({"lineas": [{"item_id": CABLE, "cantidad": 1, "precio_neto": "0"}]}, "precio_neto"),
        ({"lineas": [{"item_id": CABLE, "cantidad": 1, "precio_neto": "1.005"}]}, "precio_neto"),
        ({"estado": "facturado"}, "estado"),
    ],
)
def test_what_cannot_be_invoiced_is_not_saved(client, db, cambios, texto) -> None:
    r = client.post(URL, json=_pedido(**cambios))
    assert r.status_code == 422 and texto in _mensaje(r), r.text
    assert db.query(VentaPedido).count() == 0


def test_a_user_with_a_seller_of_their_own_enters_only_their_sales(client, usuario) -> None:
    usuario.sm_id = BETO
    opciones = client.get(f"{URL}/opciones").json()
    assert (opciones["vendedor"]["sm_id"], opciones["vendedor_editable"]) == (BETO, False)
    assert _guardar(client, sm_id=None)["vendedor"]["sm_id"] == BETO
    assert client.post(URL, json=_pedido(sm_id=ANA)).status_code == 403
    usuario._permisos_cache = {PERMISO, "clientes.asignar_vendedor"}
    ajena = _guardar(client, sm_id=ANA)
    assert client.get(URL).json()["total"] == 2
    usuario._permisos_cache = {PERMISO}
    assert [p["vendedor"]["sm_id"] for p in client.get(URL).json()["pedidos"]] == [BETO]
    cambio = _pedido(sm_id=None) | {"actualizado_el": ajena["actualizado_el"]}
    assert client.put(f"{URL}/{ajena['id']}", json=cambio).status_code == 403
    usuario._permisos_cache = {PERMISO, "clientes.asignar_vendedor"}
    assert _guardar(client, sm_id=ANA)["vendedor"]["sm_id"] == ANA


def test_the_total_is_the_one_odoo_invoices(client) -> None:
    """The company rounds globally: the IVA of each rate over its whole base. Line by line it would be 69.75."""
    lineas = [
        {"item_id": item, "cantidad": 1, "precio_neto": precio}
        for item, precio in [(CABLE, "10.03"), (MOUSE, "10.05")] * 3
    ]
    pedido = _guardar(client, lineas=lineas)
    assert pedido["iva"] == [{"tasa": "10.50", "importe": "3.17"}, {"tasa": "21.00", "importe": "6.32"}]
    assert (pedido["neto"], pedido["total"]) == ("60.24", "69.73")


def test_the_price_has_two_decimals_before_it_is_multiplied(client, db) -> None:
    """Odoo keeps two ('Product Price'); the table has room for six."""
    pedido = _guardar(client, lineas=[{"item_id": CABLE, "cantidad": 10000, "precio_neto": "82.64"}])
    db.get(VentaPedido, pedido["id"]).lineas[0].precio_neto = Decimal("82.644628")
    db.commit()
    (leido,) = client.get(URL).json()["pedidos"]
    assert (leido["lineas"][0]["precio_neto"], leido["lineas"][0]["subtotal"]) == ("82.64", "826400.00")
    assert (leido["neto"], leido["total"]) == ("826400.00", "999944.00")


def test_a_draft_is_corrected_whole(client) -> None:
    pedido = _guardar(client)
    lineas = [{"item_id": MOUSE, "cantidad": 2, "precio_neto": "10"}]
    cuerpo = _pedido(sm_id=BETO, lineas=lineas) | {"actualizado_el": pedido["actualizado_el"]}
    r = client.put(f"{URL}/{pedido['id']}", json=cuerpo)
    assert r.status_code == 200, r.text
    assert [(ln["item_id"], ln["cantidad"]) for ln in r.json()["lineas"]] == [(MOUSE, 2)]
    assert (r.json()["total"], r.json()["vendedor"]["sm_id"]) == ("22.10", BETO)
    assert r.json()["creado_por"] == "Operador Demo"


def test_what_somebody_else_saved_meanwhile_is_not_overwritten(client) -> None:
    pedido = _guardar(client)
    cuerpo = _pedido() | {"actualizado_el": pedido["actualizado_el"]}
    uno = cuerpo | {"lineas": [{"item_id": CABLE, "cantidad": 9, "precio_neto": "5"}]}
    assert client.put(f"{URL}/{pedido['id']}", json=uno).status_code == 200  # only the lines changed
    r = client.put(f"{URL}/{pedido['id']}", json=cuerpo)
    assert r.status_code == 409 and "cambió" in _mensaje(r)
    assert client.get(URL).json()["pedidos"][0]["lineas"][0]["cantidad"] == 9


def test_only_a_draft_is_changed_here(client, db) -> None:
    pedido = _guardar(client)
    ventas_pedidos.confirmar(db, pedido["id"])
    (listado,) = client.get(URL).json()["pedidos"]
    assert (listado["estado"], listado["editable"]) == ("confirmado", False)
    cuerpo = _pedido() | {"actualizado_el": listado["actualizado_el"]}
    assert client.put(f"{URL}/{pedido['id']}", json=cuerpo).status_code == 409


def test_a_sale_that_does_not_exist(client) -> None:
    cuerpo = _pedido() | {"actualizado_el": datetime.now(UTC).isoformat()}
    assert client.put(f"{URL}/999", json=cuerpo).status_code == 404
