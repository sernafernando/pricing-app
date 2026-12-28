"""The sale entry screen's endpoints (odoo-roadmap track C, P5): who may use them, what can be chosen, the prices of
Tienda, and drafts that are saved, corrected and never overwritten. On Postgres, for the costo SI reader and the
tables' own rules. Invented data."""

from __future__ import annotations

import uuid
from contextlib import nullcontext
from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.database import get_async_db, get_db
from app.main import app as fastapi_app
from app.models.equipo import Equipo
from app.models.markup_tienda import MarkupTiendaBrand
from app.models.configuracion import Configuracion
from app.models.odoo_cliente import AltaClienteEnCurso, OdooCliente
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
from app.scripts import odoo_pasar_al_elegir
from app.services import ventas_pedidos
from app.services.odoo import on_choice
from tests.routers._pg_app import engine  # noqa: F401 - Postgres instead of the conftest's SQLite

pytestmark = pytest.mark.postgres

URL = "/api/ventas-fuera-pedidos"
PERMISO = "ventas_fuera.enter_orders"
VER_MARKUP = "ventas_fuera.ver_markup"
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
            _linea("100.50", cantidad=3),
            _linea("1000", item_id=MOUSE),
        ],
        "total": "1469.82",
        **cambios,
    }


def _linea(valor=None, modo="sin_iva", item_id=CABLE, cantidad=1, **datos) -> dict:
    return {"item_id": item_id, "cantidad": cantidad, "modo": modo if valor else None, "valor": valor, **datos}


def _calcular(client: TestClient, lineas: list[dict], pedido=None) -> dict:
    r = client.post(f"{URL}/calcular", json={"lineas": lineas, "pedido": pedido})
    assert r.status_code == 200, r.text
    return r.json()


def _con_total(client: TestClient, cuerpo: dict) -> dict:
    """With the total the screen was showing."""
    return cuerpo | {"total": _calcular(client, cuerpo["lineas"])["total"]}


def _guardar(client: TestClient, **cambios) -> dict:
    r = client.post(URL, json=_con_total(client, _pedido(**cambios)))
    assert r.status_code == 201, r.text
    return r.json()


def _mensaje(r) -> str:
    return str(r.json())


# --- who ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("metodo", "ruta"),
    [("get", ""), ("post", ""), ("put", "/1"), ("get", "/opciones"), ("get", "/clientes?q=demo")]
    + [("get", "/productos?q=demo"), ("get", "/productos/elegidos?item_id=1"), ("get", "/clientes/1")]
    + [("post", "/calcular")],
)
def test_only_with_its_own_permission(client, usuario, metodo, ruta) -> None:
    """The permissions of the neighbouring screens do not open it."""
    usuario._permisos_cache = {"ventas_fuera.subir_pdf", "ventas_fuera.ver_metricas_pdf", "clientes.ver"}
    assert client.request(metodo, URL + ruta, json=_pedido()).status_code == 403


# --- what can be chosen ------------------------------------------------------------------------------------------


def test_customers_are_found_as_in_clientes_and_only_those_with_their_own_record_can_be_chosen(client) -> None:
    filas = client.get(f"{URL}/clientes", params={"q": "comercio"}).json()
    assert [(f["cust_id"], f["motivo"]) for f in filas] == [(CLIENTE, None), (SOLO_GBP, None)]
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
    assert client.get(f"{URL}/clientes/{SOLO_GBP}").json()["motivo"] is None
    assert client.get(f"{URL}/clientes/{INACTIVO}").json()["motivo"] == "Está inactivo"
    assert client.get(f"{URL}/clientes/999").status_code == 404


def test_products_carry_the_prices_of_tienda_and_why_one_cannot_be_chosen(client, usuario) -> None:
    filas = {f["item_id"]: f for f in client.get(f"{URL}/productos", params={"q": "demo"}).json()}
    # Costo D 6.5 % by default: gremio 1000 x 1.065 x 1.20, sugerido 1000 x 1.065 x 1.30.
    assert (filas[CABLE]["precio_gremio"], filas[CABLE]["precio_sugerido"]) == ("1278.00", "1384.50")
    assert filas[CABLE]["motivo"] is None and filas[CABLE]["iva"] == "21.00"
    assert (filas[MOUSE]["precio_gremio"], filas[MOUSE]["precio_sugerido"]) == (None, None)  # no cost, no price
    assert filas[SIN_ODOO]["motivo"] is None
    assert "IVA" in filas[EXENTO]["motivo"]
    assert (filas[CABLE]["precio_gremio_con_iva"], filas[CABLE]["precio_sugerido_con_iva"]) == ("1546.38", "1675.25")
    assert "costo" not in str(filas) and filas[CABLE]["markup_gremio"] is None
    usuario._permisos_cache = {PERMISO, VER_MARKUP}
    filas = {f["item_id"]: f for f in client.get(f"{URL}/productos", params={"q": "demo"}).json()}
    assert (filas[CABLE]["markup_gremio"], filas[CABLE]["markup_sugerido"]) == ("20.00", "30.00")
    assert filas[MOUSE]["markup_gremio"] is None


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
    assert client.get(URL).json()["pedidos"] == [pedido | {"state": "draft", "shipment": None}]


@pytest.mark.parametrize(
    ("cambios", "texto"),
    [
        ({"pricing_cust_id": INACTIVO}, "inactivo"),
        ({"pricing_cust_id": 999}, "cliente"),
        ({"sm_id": None}, "vendedor"),
        ({"sm_id": 99}, "endedor"),
        ({"lineas": []}, "lineas"),
        ({"lineas": [_linea("1", item_id=EXENTO)]}, "Libro demo"),
        ({"lineas": [_linea("1", item_id=1)]}, "producto"),
        ({"lineas": [_linea("1", cantidad=0)]}, "cantidad"),
        ({"lineas": [_linea("0")]}, "mayor a cero"),
        ({"lineas": [_linea("1.005")]}, "dos decimales"),
        ({"lineas": [_linea("1", modo="con_iva"), _linea()]}, "Cable demo: falta el precio"),
        ({"lineas": [_linea("0.01", modo="importe_sin_iva", cantidad=99_999, linea_id=1)]}, "guardado"),
        ({"lineas": [{"item_id": CABLE, "cantidad": 1, "linea_id": 1}]}, "otra venta"),
        ({"estado": "facturado"}, "estado"),
    ],
)
def test_what_cannot_be_invoiced_is_not_saved(client, db, cambios, texto) -> None:
    r = client.post(URL, json=_pedido(**cambios))
    assert r.status_code == 422 and texto in _mensaje(r), r.text
    assert db.query(VentaPedido).count() == 0


def _fuera_de_odoo() -> dict:
    return _pedido(pricing_cust_id=SOLO_GBP, lineas=[_linea("100", item_id=SIN_ODOO)])


def test_what_is_not_in_odoo_is_chosen_and_saved_and_waits(client, db) -> None:
    """Switched off, as it starts: nothing calls Odoo, and the record the sale points at is made here."""
    chosen = {"cust_id": SOLO_GBP, "item_ids": [SIN_ODOO, CABLE, EXENTO]}
    off = {"texto": on_choice.OFF, "demorado": True}
    for _ in range(2):
        r = client.post(f"{URL}/odoo", json=chosen)
        # The cable is in Odoo; the book cannot be invoiced: its reason is another.
        assert (r.status_code, r.json()["cliente"], r.json()["productos"][str(SIN_ODOO)]) == (202, off, off), r.text
        assert str(CABLE) not in r.json()["productos"]
    record = db.get(OdooCliente, SOLO_GBP)
    assert (record.origen, record.documento, record.odoo_estado) == ("backfill", "30000000015", "pendiente")
    assert db.get(OdooProducto, SIN_ODOO).estado == "pendiente"
    assert _guardar(client, **_fuera_de_odoo())["cliente"]["cust_id"] == SOLO_GBP


def test_saving_is_enough_to_leave_it_waiting(client, db) -> None:
    _guardar(client, **_fuera_de_odoo())
    assert db.get(OdooCliente, SOLO_GBP).odoo_estado == "pendiente"
    assert db.get(OdooProducto, SIN_ODOO).estado == "pendiente"


def test_switched_on_the_screen_says_it_is_passing_and_then_nothing(client, db, monkeypatch) -> None:
    monkeypatch.setattr("app.services.odoo.clientes.configurado", lambda: True)
    db.add(Configuracion(clave=on_choice.SWITCH, valor=on_choice.ON, tipo="string"))
    client.post(f"{URL}/odoo", json={"cust_id": SOLO_GBP, "item_ids": [SIN_ODOO]})
    passing = {"texto": "Pasando a Odoo…", "demorado": False}
    query = {"cust_id": SOLO_GBP, "item_id": [SIN_ODOO, CABLE]}
    assert client.get(f"{URL}/odoo", params=query).json() == {
        "cliente": passing,
        "productos": {str(SIN_ODOO): passing},
    }
    db.get(OdooCliente, SOLO_GBP).marcar_odoo_creado(77)
    product = db.get(OdooProducto, SIN_ODOO)
    product.odoo_product_id = product.odoo_template_id = 9
    db.flush()
    assert client.get(f"{URL}/odoo", params=query).json() == {"cliente": None, "productos": {}}


def test_the_script_turns_it_on_and_off(client, db, monkeypatch, capsys) -> None:
    monkeypatch.setattr(odoo_pasar_al_elegir, "get_background_db", lambda: nullcontext(db))
    client.post(f"{URL}/odoo", json={"cust_id": SOLO_GBP, "item_ids": [SIN_ODOO]})
    for arguments, state in (
        ([], "APAGADO"),
        (["--encender"], "ENCENDIDO"),
        ([], "ENCENDIDO"),
        (["--apagar"], "APAGADO"),
    ):
        assert odoo_pasar_al_elegir.main(arguments) == 0
        assert f"{state}. Esperan 1 clientes y 1 productos" in capsys.readouterr().out
        assert on_choice.is_on(db) == (state == "ENCENDIDO")


def test_a_customer_still_being_created_waits_for_that(client, db) -> None:
    db.add(AltaClienteEnCurso(documento="30000000015", datos={}))
    db.flush()
    r = client.post(URL, json=_con_total(client, _pedido(pricing_cust_id=SOLO_GBP)))
    assert r.status_code == 422 and "terminando de crear" in _mensaje(r)


def test_our_own_company_is_not_chosen(client, db, monkeypatch) -> None:
    monkeypatch.setattr(settings, "AFIP_CUIT", "30000000015")
    assert client.get(f"{URL}/clientes/{SOLO_GBP}").json()["motivo"] == "Es nuestra propia empresa"
    client.post(f"{URL}/odoo", json={"cust_id": SOLO_GBP})
    assert db.get(OdooCliente, SOLO_GBP) is None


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
    lineas = [_linea(precio, item_id=item) for item, precio in [(CABLE, "10.03"), (MOUSE, "10.05")] * 3]
    pedido = _guardar(client, lineas=lineas)
    assert pedido["iva"] == [{"tasa": "10.50", "importe": "3.17"}, {"tasa": "21.00", "importe": "6.32"}]
    assert (pedido["neto"], pedido["total"]) == ("60.24", "69.73")


def test_a_draft_is_corrected_whole(client) -> None:
    pedido = _guardar(client)
    lineas = [_linea("10", item_id=MOUSE, cantidad=2)]
    cuerpo = _con_total(client, _pedido(sm_id=BETO, lineas=lineas)) | {"actualizado_el": pedido["actualizado_el"]}
    r = client.put(f"{URL}/{pedido['id']}", json=cuerpo)
    assert r.status_code == 200, r.text
    assert [(ln["item_id"], ln["cantidad"]) for ln in r.json()["lineas"]] == [(MOUSE, 2)]
    assert (r.json()["total"], r.json()["vendedor"]["sm_id"]) == ("22.10", BETO)
    assert r.json()["creado_por"] == "Operador Demo"


def test_a_new_sale_whose_answer_was_lost_is_not_saved_twice(client, db) -> None:
    """A12: twice in the table, one sale could be invoiced twice."""
    clave = str(uuid.uuid4())
    primera = _guardar(client, request_key=clave)
    assert _guardar(client, request_key=clave) == primera
    # What was corrected before asking again is saved in that same sale, also when that answer is lost too.
    for _ in range(2):
        otra = _guardar(client, request_key=clave, lineas=[_linea("200")])
        assert (otra["id"], [linea["item_id"] for linea in otra["lineas"]]) == (primera["id"], [CABLE])
    assert db.query(VentaPedido).count() == 1
    assert _guardar(client, request_key=str(uuid.uuid4()))["id"] != primera["id"]
    # A page opened before the change sends no key.
    assert _guardar(client)["id"] != _guardar(client)["id"]


def test_the_key_of_a_new_sale_does_not_change_what_came_after(client, db, usuario) -> None:
    clave = str(uuid.uuid4())
    primera = _guardar(client, request_key=clave)
    ruta = f"{URL}/{primera['id']}"
    corregida = _con_total(client, _pedido(lineas=[_linea("300")])) | {"actualizado_el": primera["actualizado_el"]}
    assert client.put(ruta, json=corregida).status_code == 200
    r = client.post(URL, json=_pedido(request_key=clave))
    assert r.status_code == 409 and f"N° {primera['id']}" in _mensaje(r)
    assert client.get(ruta).json()["total"] == "363.00"
    # The key is of who sent it.
    db.get(VentaPedido, primera["id"]).creado_por_usuario_id = None
    db.flush()
    assert client.post(URL, json=_pedido(request_key=clave)).status_code == 409
    assert client.put(ruta, json=corregida | {"request_key": clave}).status_code == 422
    assert db.query(VentaPedido).count() == 1


def test_what_somebody_else_saved_meanwhile_is_not_overwritten(client) -> None:
    pedido = _guardar(client)
    cuerpo = _pedido() | {"actualizado_el": pedido["actualizado_el"]}
    uno = _con_total(client, cuerpo | {"lineas": [_linea("5", cantidad=9)]})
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


# --- prices ------------------------------------------------------------------------------------------------------


def _reabrir(pedido: dict) -> list[dict]:
    return [{"item_id": ln["item_id"], "cantidad": ln["cantidad"], "linea_id": ln["id"]} for ln in pedido["lineas"]]


def _corregir(client: TestClient, pedido: dict, lineas: list[dict], **cambios):
    cuerpo = _con_total(client, _pedido(lineas=lineas)) | {"actualizado_el": pedido["actualizado_el"]} | cambios
    return client.put(f"{URL}/{pedido['id']}", json=cuerpo)


def test_a_price_with_iva_is_invoiced_as_it_was_typed(client, db) -> None:
    calculo = _calcular(client, [_linea("1000", "con_iva", cantidad=10)])
    assert (calculo["neto"], calculo["iva"][0]["importe"], calculo["total"]) == ("8264.46", "1735.54", "10000.00")
    linea = calculo["lineas"][0]
    assert (linea["precio_neto"], linea["precio_con_iva"], linea["subtotal_con_iva"]) == (
        "826.45",
        "1000.00",
        "10000.00",
    )
    pedido = _guardar(client, lineas=[_linea("1000", "con_iva", cantidad=10)])
    assert (pedido["total"], pedido["lineas"][0]["modo"], pedido["lineas"][0]["valor"]) == (
        "10000.00",
        "con_iva",
        "1000.00",
    )
    guardada = db.get(VentaPedido, pedido["id"]).lineas[0]
    assert guardada.precio_neto == Decimal("826.4462809917")  # what goes to Odoo
    # The cost of that moment stays with it, and nobody without the permission is told.
    assert (guardada.unit_cost, guardada.unit_cost_rate) == (Decimal("1065"), None)
    assert (linea["markup"], linea["motivo_markup"], calculo["markup"], calculo["sin_costo"]) == (None, None, None, [])


def test_nothing_is_saved_with_another_total_than_the_one_shown(client, db) -> None:
    r = client.post(URL, json=_pedido(total="1469.81"))
    assert r.status_code == 409 and "importes cambiaron" in _mensaje(r)
    assert db.query(VentaPedido).count() == 0


def test_a_markup_only_with_its_permission_and_with_a_cost(client, usuario) -> None:
    por_markup = [_linea("30", "markup")]
    for ruta, cuerpo in (("/calcular", {"lineas": por_markup}), ("", _pedido(lineas=por_markup))):
        assert client.post(URL + ruta, json=cuerpo).status_code == 403
    pedido = {"modo": "markup", "valor": "10"}
    assert client.post(f"{URL}/calcular", json={"lineas": [_linea("1")], "pedido": pedido}).status_code == 403
    assert client.get(f"{URL}/opciones").json()["ver_markup"] is False
    usuario._permisos_cache = {PERMISO, VER_MARKUP}
    assert client.get(f"{URL}/opciones").json()["ver_markup"] is True
    calculo = _calcular(client, [*por_markup, _linea("900"), _linea(item_id=MOUSE)])
    primera, segunda, sin_costo = calculo["lineas"]
    assert (primera["precio_neto"], primera["precio_con_iva"], primera["markup"]) == ("1384.50", "1675.25", "30.00")
    assert (segunda["markup"], segunda["bajo_costo"], primera["bajo_costo"]) == ("-15.49", True, False)
    assert "Sin costo" in sin_costo["motivo_markup"]
    # On the totals: 2284.50 against 2130.00, and not the average of 30 and -15.49.
    assert (calculo["markup"], calculo["sin_costo"]) == ("7.25", ["Mouse demo"])
    r = client.post(f"{URL}/calcular", json={"lineas": [_linea("30", "markup", item_id=MOUSE)]})
    assert r.status_code == 422 and "no tiene costo" in _mensaje(r)


def test_a_later_cost_does_not_move_a_saved_price(client, db, usuario) -> None:
    usuario._permisos_cache = {PERMISO, VER_MARKUP}
    pedido = _guardar(client, lineas=[_linea("30", "markup")])
    db.get(ProductoERP, CABLE).costo = 2000.0
    db.flush()
    linea = _calcular(client, _reabrir(pedido))["lineas"][0]
    assert (linea["precio_neto"], linea["markup"]) == ("1384.50", "30.00")
    usuario._permisos_cache = {PERMISO}  # who may not see markups corrects it too, and sees a price
    linea = _calcular(client, _reabrir(pedido))["lineas"][0]
    assert (linea["modo"], linea["valor"], linea["markup"]) == ("sin_iva", "1384.50", None)
    r = _corregir(client, pedido, [*_reabrir(pedido), _linea("10", item_id=MOUSE)])
    assert r.status_code == 200, r.text
    guardada = db.get(VentaPedido, pedido["id"]).lineas[0]
    assert (guardada.price_mode, guardada.price_entered, guardada.unit_cost) == ("markup", 30, 1065)
    # Typed again, it is today's cost.
    usuario._permisos_cache = {PERMISO, VER_MARKUP}
    assert _calcular(client, [_linea("30", "markup")])["lineas"][0]["precio_neto"] == "2769.00"


def test_a_saved_price_is_only_of_its_own_sale(client, usuario) -> None:
    ajena, propia = _guardar(client), _guardar(client)
    r = client.put(
        f"{URL}/{propia['id']}",
        json=_pedido(lineas=_reabrir(ajena)) | {"actualizado_el": propia["actualizado_el"]},
    )
    assert r.status_code == 422 and "otra venta" in _mensaje(r)
    usuario.sm_id = BETO  # another seller's prices are not read either
    r = client.post(f"{URL}/calcular", json={"lineas": _reabrir(ajena)})
    assert r.status_code == 422 and "ya no está" in _mensaje(r)


def test_the_price_of_the_whole_order(client, db) -> None:
    lineas = [_linea("300", "con_iva"), _linea("100", "con_iva", item_id=MOUSE, cantidad=2), _linea("50", fijo=True)]
    calculo = _calcular(client, lineas, {"modo": "con_iva", "valor": "999.99"})
    assert calculo["total"] == "999.99"
    assert [ln["modo"] for ln in calculo["lineas"]] == ["importe_con_iva", "importe_con_iva", "sin_iva"]
    assert calculo["lineas"][2]["valor"] == "50.00"  # the fixed one
    nuevas = [ln | {"modo": c["modo"], "valor": c["valor"]} for ln, c in zip(lineas, calculo["lineas"])]
    pedido = _guardar(client, lineas=nuevas)
    assert (pedido["total"], [ln["fijo"] for ln in pedido["lineas"]]) == ("999.99", [False, False, True])
    # Opened again it is the same, and an amount is of the quantity it was given for.
    assert _calcular(client, _reabrir(pedido))["total"] == "999.99"
    otra = [_reabrir(pedido)[0] | {"cantidad": 5}]
    assert "cambió la cantidad" in _mensaje(client.post(f"{URL}/calcular", json={"lineas": otra}))
    r = client.post(f"{URL}/calcular", json={"lineas": nuevas, "pedido": {"modo": "sin_iva", "valor": "50"}})
    assert r.status_code == 422 and "líneas fijas" in _mensaje(r)


def test_who_cannot_see_markups_never_gets_a_spread_by_cost(client, db, usuario) -> None:
    db.add(
        ProductoERP(
            item_id=77,
            codigo="C77",
            descripcion="Funda demo",
            marca="DEMO",
            costo=1000.0,
            moneda_costo="ARS",
            iva=21.0,
            activo=True,
        )  # fmt: skip
    )
    db.add(
        OdooProducto(pricing_item_id=77, odoo_product_id=77, odoo_template_id=77, estado=SINCRONIZADO, hash_enviado="x")
    )
    # The same cost and brand, but its Gremio was typed: 2556, twice the cable's 1278.
    db.add(PrecioGremioOverride(item_id=77, precio_gremio_sin_iva_manual=2556, precio_gremio_con_iva_manual=3092.76))
    db.flush()
    assert client.get(f"{URL}/productos/elegidos", params={"item_id": [77]}).json()[0]["precio_gremio"] == "2556.00"
    pedido = {"modo": "sin_iva", "valor": "3000"}
    sin_precio = [_linea(), _linea(item_id=77)]
    assert [ln["valor"] for ln in _calcular(client, sin_precio, pedido)["lineas"]] == ["1000.00", "2000.00"]
    # One already priced keeps its weight next to the other's Gremio.
    con_uno = [_linea("5112"), _linea(item_id=77)]
    assert [ln["valor"] for ln in _calcular(client, con_uno, pedido)["lineas"]] == ["2000.00", "1000.00"]
    # Without a Gremio its price is asked for, by name and without a word about its cost.
    r = client.post(f"{URL}/calcular", json={"lineas": [_linea(), _linea(item_id=MOUSE)], "pedido": pedido})
    assert r.status_code == 422 and "Poné primero un precio en Mouse demo" in _mensaje(r)
    assert "costo" not in _mensaje(r) and "Cable" not in _mensaje(r)
    # Who may see markups keeps the same markup for all.
    usuario._permisos_cache = {PERMISO, VER_MARKUP}
    assert [ln["valor"] for ln in _calcular(client, sin_precio, pedido)["lineas"]] == ["1500.00", "1500.00"]


def test_the_markup_of_the_whole_order_leaves_out_what_has_no_cost(client, usuario) -> None:
    usuario._permisos_cache = {PERMISO, VER_MARKUP}
    pedido = _guardar(client, lineas=[_linea("30", "markup", cantidad=2), _linea("77", item_id=MOUSE)])
    calculo = _calcular(client, _reabrir(pedido), {"modo": "markup", "valor": "12.5"})
    cable, mouse = calculo["lineas"]
    assert (cable["modo"], Decimal(cable["valor"]), cable["linea_id"]) == ("markup", Decimal("12.5"), None)
    assert (mouse["valor"], mouse["linea_id"]) == ("77.00", pedido["lineas"][1]["id"])
    assert (calculo["markup"], calculo["sin_costo"]) == ("12.50", ["Mouse demo"])
