"""Preparación → Etiquetas ML: listing, printing, auto-load into Envíos Flex / Colecta, and the size config."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.schema import CreateIndex, CreateTable

from app.core.constants import BUSINESS_TIMEZONE
from app.models.codigo_postal_cordon import CodigoPostalCordon
from app.models.colecta import Colecta
from app.models.etiqueta_colecta import EtiquetaColecta
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.etiqueta_pdf import EtiquetaPdf
from app.models.mercadolibre_order_shipping import MercadoLibreOrderShipping
from app.models.ml_orders_ops import MlOrderItemOps, MlOrdersOps, MlShipmentOps
from app.models.preparacion_etiquetas_config import PreparacionEtiquetasConfig, PreparacionEtiquetasConfigHistorial
from app.models.preparacion_etiqueta_copia import PreparacionEtiquetaCopia
from app.models.preparacion_impresion import PreparacionImpresion, PreparacionImpresionEnvio
from app.models.tb_item import TBItem
from tests.conftest import _restore_pristine_pg_types
from tests.routers._etiquetas_ml_pg import USUARIO_ID, cliente, pg_session

pytestmark = pytest.mark.postgres

URL = "/api/preparacion/etiquetas-ml"
TODOS = {
    "preparacion.etiquetas_ml",
    "envios_flex.subir_etiquetas",
    "envios_flex.config",
    "envios_flex.asignar_logistica",
}
AHORA = datetime.now(timezone.utc)


def _zpl(shipment_id: str) -> str:
    return (
        f'^XA^FO10,10^BQN,2,4^FDLA,{{"id":"{shipment_id}","t":"lm","sender_id":1,"hash_code":"h{shipment_id}"}}^FS^XZ\n'
    )


async def _fetch_ok(ids):
    return {"ok": True, "zpl": "".join(_zpl(i) for i in ids)}


def pedido(ids, tipo="flex", modo="seleccion", **extra):
    """An /imprimir body: one shipping type (S4) and the print mode the screen sends."""
    return {"shipment_ids": ids, "tipo": tipo, "modo": modo, **extra}


# The print log and its per-shipment claims (S2, S3): built from the ORM without foreign keys, like the rest of the
# world, but with their indexes: the partial unique index is the duplicate-print guard under test.
# `etiquetas_pdf` too: the "Generar PDF" tests of Envíos Flex (test_etiquetas_pdf_comerciales_postgres) store there.
IMPRESION_TABLES = [
    PreparacionImpresion.__table__,
    PreparacionImpresionEnvio.__table__,
    EtiquetaPdf.__table__,
    PreparacionEtiquetaCopia.__table__,
    MercadoLibreOrderShipping.__table__,
]


def _crear_tablas_impresion(engine) -> None:
    _restore_pristine_pg_types(IMPRESION_TABLES)
    with engine.begin() as conn:
        for table in IMPRESION_TABLES:
            conn.execute(CreateTable(table, include_foreign_key_constraints=[]))
            for index in table.indexes:
                conn.execute(CreateIndex(index))


# The live ML read imprimir does before deciding (GET /shipments). By default ML answers every shipment as pending
# (ready_to_print), so our stored copy decides what is printed at ML, as before; a test patches it for another answer.
GET_SHIPMENT = "app.services.ml_orders_ingestion.shipment_refresh.ml_webhook_client.get_shipment"


async def ml_pendiente(shipment_id, **_):
    return {"id": int(shipment_id), "status": "ready_to_ship", "substatus": "ready_to_print"}


@pytest.fixture()
def pgdb():
    with (
        patch("app.api.endpoints.preparacion_etiquetas_ml.enriquecer_etiquetas_sync"),
        patch(GET_SHIPMENT, ml_pendiente),
        # The automatic retries wait nothing in tests (their count and order are what is tested).
        patch("app.services.preparacion_etiquetas.envios.ESPERAS_ML", (0.0, 0.0, 0.0), create=True),
        patch("app.api.endpoints.preparacion_etiquetas_ml.ESPERAS_LECTURA_ML", (0.0, 0.0, 0.0, 0.0), create=True),
    ):
        with pg_session("prep_etq_ml") as session:
            _crear_tablas_impresion(session.get_bind())
            yield session


@pytest.fixture()
def hacer_cliente(pgdb):
    return lambda permisos=TODOS: cliente(pgdb, permisos)


@pytest.fixture()
def config(pgdb):
    c = PreparacionEtiquetasConfig(
        id=1,
        chico_max_volumen_cm3=Decimal(4000),
        chico_max_peso_kg=Decimal(1),
        mediano_max_volumen_cm3=Decimal(20000),
        mediano_max_peso_kg=Decimal(5),
        grande_lado_cm=Decimal(60),
        auto_cargar=True,
    )
    pgdb.add(c)
    pgdb.commit()
    return c


def _producto(pgdb, item_id, codigo, peso_g, volumen, lado=20):
    pgdb.add(
        TBItem(
            comp_id=1,
            item_id=item_id,
            item_code=codigo,
            item_desc=f"Producto {codigo}",
            item_weight=peso_g,
            item_volume=volumen,
            item_wide=lado,
            item_large=10,
            item_higth=10,
        )
    )


def _envio(
    pgdb, shipment_id, logistic, lineas, substatus="ready_to_print", turbo=False, dias=1, order_id=None, despacho=None
):
    """`despacho`: ML's dispatch cutoff (`estimated_delivery_time.pay_before`) as ML writes it; None leaves it out."""
    order_id = order_id or shipment_id * 10
    opcion: dict[str, int | dict[str, str]] = {"shipping_method_id": 515282 if turbo else 73328}
    if despacho is not None:
        opcion["estimated_delivery_time"] = {"pay_before": despacho}
    pgdb.add(
        MlShipmentOps(
            shipment_id=shipment_id,
            order_id=order_id,
            status="ready_to_ship",
            substatus=substatus,
            logistic_type=logistic,
            date_created=AHORA - timedelta(days=dias),
            raw_shipment={"shipping_option": opcion},
        )
    )
    pgdb.add(MlOrdersOps(order_id=order_id, shipping_id=shipment_id, seller_id=1, ml_last_updated=AHORA))
    for sku, cantidad, *precio in lineas:
        pgdb.add(
            MlOrderItemOps(
                order_id=order_id,
                item_id=f"MLA{sku}",
                seller_sku=sku,
                quantity=cantidad,
                title=sku,
                unit_price=precio[0] if precio else None,
            )
        )


@pytest.fixture()
def escenario(pgdb, config):
    _producto(pgdb, 1, "CHICO1", 400, 1500)  # 1 u. = chico, 3 u. = mediano
    _producto(pgdb, 2, "GRANDE1", 8000, 30000)
    _producto(pgdb, 3, "SINMED", None, None)
    _envio(pgdb, 101, "self_service", [("CHICO1", 1)])
    _envio(pgdb, 102, "self_service", [("CHICO1", 3)], turbo=True)
    _envio(pgdb, 103, "cross_docking", [("GRANDE1", 1)])
    _envio(pgdb, 104, "cross_docking", [("SINMED", 2)])
    _envio(pgdb, 105, "self_service", [("CHICO1", 1)], substatus="printed")
    _envio(pgdb, 106, "fulfillment", [("CHICO1", 1)])  # Full: ML does not let us print it
    _envio(pgdb, 107, "self_service", [("CHICO1", 1)], dias=45)  # stale row
    # Pack: two orders in one shipment -> "varios"
    _envio(pgdb, 108, "cross_docking", [("CHICO1", 1)], order_id=1081)
    pgdb.add(MlOrdersOps(order_id=1082, shipping_id=108, seller_id=1, ml_last_updated=AHORA))
    pgdb.add(MlOrderItemOps(order_id=1082, item_id="MLAG", seller_sku="GRANDE1", quantity=1, title="g"))
    pgdb.commit()


def _por_id(resp):
    assert resp.status_code == 200, resp.text
    return {e["shipment_id"]: e for e in resp.json()}


def test_lista_solo_pendientes_flex_turbo_colecta_con_tamano_y_grupo(hacer_cliente, escenario):
    envios = _por_id(hacer_cliente().get(URL))
    assert set(envios) == {"101", "102", "103", "104", "108"}
    assert (envios["101"]["tipo"], envios["101"]["tamano"], envios["101"]["grupo"]) == ("flex", "chico", "CHICO1")
    assert (envios["102"]["tipo"], envios["102"]["tamano"], envios["102"]["unidades"]) == ("turbo", "mediano", 3)
    assert (envios["103"]["tipo"], envios["103"]["tamano"]) == ("colecta", "grande")
    assert envios["104"]["tamano"] == "sin_medidas"
    assert (envios["108"]["grupo"], envios["108"]["tamano"], envios["108"]["unidades"]) == ("varios", "grande", 2)
    assert envios["101"]["productos"] == [{"codigo": "CHICO1", "descripcion": "Producto CHICO1", "cantidad": 1}]


def test_filtros_tipo_tamano_e_impresos(hacer_cliente, escenario):
    c = hacer_cliente()
    assert set(_por_id(c.get(URL, params={"tipo": "flex"}))) == {"101"}
    assert set(_por_id(c.get(URL, params={"tipo": "turbo"}))) == {"102"}
    assert set(_por_id(c.get(URL, params={"tipo": "colecta"}))) == {"103", "104", "108"}
    assert set(_por_id(c.get(URL, params={"tamano": "grande"}))) == {"103", "108"}
    con_impresos = _por_id(c.get(URL, params={"incluir_impresos": True}))
    assert con_impresos["105"]["impreso"] is True and con_impresos["101"]["impreso"] is False


@pytest.fixture()
def con_domicilio_y_zona(pgdb, escenario):
    pgdb.add_all(
        [
            CodigoPostalCordon(codigo_postal="1414", cordon="CABA"),
            CodigoPostalCordon(codigo_postal="1708", cordon="Cordón 2"),
            CodigoPostalCordon(codigo_postal="1900", cordon=None),  # known CP, zone not assigned
        ]
    )
    _envio(pgdb, 109, "self_service", [("CHICO1", 1)])
    _envio(pgdb, 110, "self_service", [("CHICO1", 1)])
    pgdb.flush()
    for shipment_id, domicilio, cp in [
        (101, "business", "1414"),  # flex
        (102, "residential", "1708"),  # turbo
        (103, "residential", "1414"),  # colecta: no zone even with a known CP
        (104, "something_new", "1900"),  # colecta
        (109, "residential", "5000"),  # flex, interior: CP not in cp_cordones
        (110, "business", "1900"),  # flex, CP without zone
    ]:
        envio = pgdb.get(MlShipmentOps, shipment_id)
        envio.receiver_address = {"zip_code": cp, "delivery_preference": domicilio}
    pgdb.commit()


def test_cada_envio_trae_tipo_de_domicilio_y_zona_solo_flex_y_turbo(hacer_cliente, con_domicilio_y_zona):
    envios = _por_id(hacer_cliente().get(URL))
    assert (envios["101"]["domicilio"], envios["101"]["zona"]) == ("comercial", "caba")
    assert (envios["102"]["domicilio"], envios["102"]["zona"]) == ("particular", "cordon_2")
    assert (envios["109"]["domicilio"], envios["109"]["zona"]) == ("particular", "interior")
    assert (envios["110"]["domicilio"], envios["110"]["zona"]) == ("comercial", "interior")
    # Colecta has no zone; the address type stays for every method.
    assert (envios["103"]["domicilio"], envios["103"]["zona"]) == ("particular", None)
    assert (envios["104"]["domicilio"], envios["104"]["zona"]) == ("sin_dato", None)
    assert (envios["108"]["domicilio"], envios["108"]["zona"]) == ("sin_dato", None)  # no address at all


def test_filtros_domicilio_y_zona_se_combinan_con_tipo_y_tamano(hacer_cliente, con_domicilio_y_zona):
    c = hacer_cliente()
    assert set(_por_id(c.get(URL, params={"domicilio": "comercial"}))) == {"101", "110"}
    assert set(_por_id(c.get(URL, params={"domicilio": "particular"}))) == {"102", "103", "109"}
    assert set(_por_id(c.get(URL, params={"domicilio": "sin_dato", "tipo": "colecta"}))) == {"104", "108"}
    assert set(_por_id(c.get(URL, params={"zona": "caba", "tipo": "flex"}))) == {"101"}
    assert set(_por_id(c.get(URL, params={"zona": "interior", "tipo": "flex"}))) == {"109", "110"}
    assert set(_por_id(c.get(URL, params={"zona": "cordon_2", "tipo": "turbo", "domicilio": "particular"}))) == {"102"}
    assert set(_por_id(c.get(URL, params={"zona": "interior", "tipo": "flex", "domicilio": "comercial"}))) == {"110"}
    assert set(_por_id(c.get(URL, params={"zona": "caba", "tipo": "flex", "tamano": "mediano"}))) == set()
    assert c.get(URL, params={"zona": "cordon_9"}).status_code == 422


def test_permiso_de_la_pestana(hacer_cliente, escenario):
    c = hacer_cliente(permisos=set())
    assert c.get(URL).status_code == 403
    assert c.post(f"{URL}/imprimir", json=pedido(["101"])).status_code == 403


def test_imprimir_en_orden_y_carga_flex_y_colecta_idempotente(hacer_cliente, escenario, pgdb):
    llamadas = []

    async def fetch(ids):
        llamadas.append(list(ids))
        return await _fetch_ok(ids)

    c = hacer_cliente()
    with patch("app.services.ml_webhook_service.fetch_shipment_labels_zpl", fetch):
        flex = c.post(f"{URL}/imprimir", json=pedido(["101", "106", "999"]))
        turbo = c.post(f"{URL}/imprimir", json=pedido(["102"], tipo="turbo"))
        colecta = c.post(f"{URL}/imprimir", json=pedido(["104", "103"], tipo="colecta"))
    assert flex.status_code == turbo.status_code == colecta.status_code == 200, (flex.text, colecta.text)
    # One ML call per print, in the order asked.
    assert llamadas == [["101"], ["102"], ["104", "103"]]
    assert flex.json()["impresos"] == ["101"] and colecta.json()["impresos"] == ["104", "103"]
    assert colecta.json()["zpl"].index('"id":"104"') < colecta.json()["zpl"].index('"id":"103"')
    assert {e["shipment_id"] for e in flex.json()["errores"]} == {"106", "999"}
    # Turbo is loaded in Envíos Flex like Flex.
    assert flex.json()["flex"] == turbo.json()["flex"] == {"nuevas": 1, "duplicadas": 0, "errores": 0}
    assert colecta.json()["colecta"] == {"nuevas": 2, "duplicadas": 0, "errores": 0}
    assert {e.shipping_id for e in pgdb.query(EtiquetaEnvio)} == {"101", "102"}
    etiquetas_colecta = pgdb.query(EtiquetaColecta).all()
    assert {e.shipping_id for e in etiquetas_colecta} == {"103", "104"}
    assert all(e.upload_batch_id is not None for e in etiquetas_colecta)
    assert pgdb.query(Colecta).count() == 1

    # Explicit reprint: nothing duplicated.
    with patch("app.services.ml_webhook_service.fetch_shipment_labels_zpl", _fetch_ok):
        again_flex = c.post(f"{URL}/imprimir", json=pedido(["101"], reimpresion=True)).json()
        again_colecta = c.post(f"{URL}/imprimir", json=pedido(["103"], tipo="colecta", reimpresion=True)).json()
    assert again_flex["flex"] == {"nuevas": 0, "duplicadas": 1, "errores": 0}
    assert again_colecta["colecta"] == {"nuevas": 0, "duplicadas": 1, "errores": 0}
    assert pgdb.query(EtiquetaEnvio).count() == 2 and pgdb.query(EtiquetaColecta).count() == 2


def test_un_envio_rechazado_no_frena_al_resto(hacer_cliente, escenario):
    async def fetch(ids):
        if "104" in ids:
            return {"ok": False, "error": "no imprimible", "code": "NOT_PRINTABLE_STATUS"}
        return await _fetch_ok(ids)

    with patch("app.services.ml_webhook_service.fetch_shipment_labels_zpl", fetch):
        body = hacer_cliente().post(f"{URL}/imprimir", json=pedido(["103", "104"], tipo="colecta")).json()
    assert body["impresos"] == ["103"]
    assert body["errores"] == [{"shipment_id": "104", "error": "no imprimible"}]


def test_interruptor_apagado_imprime_sin_cargar(hacer_cliente, escenario, config, pgdb):
    config.auto_cargar = False
    pgdb.commit()
    c = hacer_cliente()
    with patch("app.services.ml_webhook_service.fetch_shipment_labels_zpl", _fetch_ok):
        flex = c.post(f"{URL}/imprimir", json=pedido(["101"])).json()
        colecta = c.post(f"{URL}/imprimir", json=pedido(["103"], tipo="colecta")).json()
    assert flex["impresos"] == ["101"] and colecta["impresos"] == ["103"]
    assert flex["carga_activa"] is False and colecta["carga_activa"] is False
    assert flex["flex"] is None and colecta["colecta"] is None
    assert pgdb.query(EtiquetaEnvio).count() == 0 and pgdb.query(EtiquetaColecta).count() == 0


def test_sin_permiso_de_subir_imprime_y_avisa(hacer_cliente, escenario, pgdb):
    c = hacer_cliente(permisos={"preparacion.etiquetas_ml"})
    with patch("app.services.ml_webhook_service.fetch_shipment_labels_zpl", _fetch_ok):
        body = c.post(f"{URL}/imprimir", json=pedido(["101"])).json()
    assert body["impresos"] == ["101"]
    assert "envios_flex.subir_etiquetas" in body["carga_omitida"]
    assert pgdb.query(EtiquetaEnvio).count() == 0


CONFIG_URL = "/api/config-operaciones/tamanos-bulto"
NUEVA = {
    "chico_max_volumen_cm3": 5000,
    "chico_max_peso_kg": 1.5,
    "mediano_max_volumen_cm3": 25000,
    "mediano_max_peso_kg": 6,
    "grande_lado_cm": 70,
    "auto_cargar": False,
}


def test_config_se_lee_edita_y_audita(hacer_cliente, config, pgdb):
    c = hacer_cliente()
    actual = c.get(CONFIG_URL).json()
    assert (actual["chico_max_volumen_cm3"], actual["auto_cargar"]) == ("4000.00", True)

    r = c.put(CONFIG_URL, json=NUEVA)
    assert r.status_code == 200, r.text
    assert (r.json()["mediano_max_peso_kg"], r.json()["auto_cargar"]) == ("6.000", False)
    [h] = pgdb.query(PreparacionEtiquetasConfigHistorial).all()
    assert h.usuario_id == USUARIO_ID
    assert (h.antes["grande_lado_cm"], h.despues["grande_lado_cm"]) == (60.0, 70.0)

    # Saving the same values again leaves no new history row.
    c.put(CONFIG_URL, json=NUEVA)
    assert pgdb.query(PreparacionEtiquetasConfigHistorial).count() == 1


def test_config_valida_y_pide_permiso(hacer_cliente, config):
    assert hacer_cliente().put(CONFIG_URL, json={**NUEVA, "mediano_max_peso_kg": 1}).status_code == 422
    assert hacer_cliente().put(CONFIG_URL, json={**NUEVA, "grande_lado_cm": 0}).status_code == 422
    sin = hacer_cliente(permisos={"preparacion.etiquetas_ml"})
    assert sin.get(CONFIG_URL).status_code == 403
    assert sin.put(CONFIG_URL, json=NUEVA).status_code == 403


def test_el_corte_editado_cambia_la_clasificacion(hacer_cliente, escenario):
    c = hacer_cliente()
    assert _por_id(c.get(URL))["102"]["tamano"] == "mediano"  # 4.500 cm3 / 1,2 kg
    c.put(CONFIG_URL, json=NUEVA)  # chico now up to 5.000 cm3 / 1,5 kg
    assert _por_id(c.get(URL))["102"]["tamano"] == "chico"


def test_si_falla_la_carga_devuelve_igual_el_zpl(hacer_cliente, escenario, pgdb):
    def explota(*args, **kwargs):
        raise RuntimeError("detalle interno de la base")

    with (
        patch("app.services.ml_webhook_service.fetch_shipment_labels_zpl", _fetch_ok),
        patch("app.api.endpoints.preparacion_etiquetas_ml.registrar_zpl_flex", explota),
    ):
        r = hacer_cliente().post(f"{URL}/imprimir", json=pedido(["101"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["impresos"] == ["101"] and '"id":"101"' in body["zpl"]
    assert "no se pudo cargar" in body["carga_omitida"] and "detalle interno" not in body["carga_omitida"]
    assert body["flex"] is None
    assert pgdb.query(EtiquetaEnvio).count() == 0


def test_solo_cuenta_como_impreso_lo_que_ml_devolvio(hacer_cliente, escenario):
    async def fetch(ids):
        return await _fetch_ok([i for i in ids if i != "104"])  # ML answers the batch without 104's label

    with patch("app.services.ml_webhook_service.fetch_shipment_labels_zpl", fetch):
        body = hacer_cliente().post(f"{URL}/imprimir", json=pedido(["103", "104"], tipo="colecta")).json()
    assert body["impresos"] == ["103"]
    assert body["errores"] == [{"shipment_id": "104", "error": "ML no devolvió su etiqueta"}]
    assert body["colecta"] == {"nuevas": 1, "duplicadas": 0, "errores": 0}


def test_reimprimir_colecta_ya_cargada_no_crea_una_colecta_vacia(hacer_cliente, escenario, pgdb):
    c = hacer_cliente()
    with patch("app.services.ml_webhook_service.fetch_shipment_labels_zpl", _fetch_ok):
        c.post(f"{URL}/imprimir", json=pedido(["103"], tipo="colecta"))
        # The colecta it went to is dispatched: a new print would have to open another one.
        pgdb.query(Colecta).update({"estado": Colecta.ESTADO_DESPACHADA})
        pgdb.commit()
        body = c.post(f"{URL}/imprimir", json=pedido(["103"], tipo="colecta", reimpresion=True)).json()
    assert body["colecta"] == {"nuevas": 0, "duplicadas": 1, "errores": 0}
    assert pgdb.query(Colecta).count() == 1


def test_las_flex_nuevas_se_enriquecen_como_en_el_upload(hacer_cliente, escenario):
    enriquecidas = []
    with (
        patch("app.services.ml_webhook_service.fetch_shipment_labels_zpl", _fetch_ok),
        patch("app.api.endpoints.preparacion_etiquetas_ml.enriquecer_etiquetas_sync", enriquecidas.append),
    ):
        c = hacer_cliente()
        for ids, tipo in ((["101"], "flex"), (["102"], "turbo"), (["103"], "colecta")):
            c.post(f"{URL}/imprimir", json=pedido(ids, tipo=tipo))
    # Flex and Turbo are enriched; a colecta is not loaded in Envíos Flex.
    assert enriquecidas == [["101"], ["102"]]


async def _fetch_colecta_carrier_primero(ids):
    zpl = "".join(
        f'^XA^FDLA,{{"carrier_data":"HE0|Domicilio|3460|","id":"{i}","t":"lm","sender_id":1}}^FS^XZ\n' for i in ids
    )
    return {"ok": True, "zpl": zpl}


def test_colecta_con_carrier_data_adelante_se_imprime_carga_y_no_duplica(hacer_cliente, escenario, pgdb):
    c = hacer_cliente()
    with patch("app.services.ml_webhook_service.fetch_shipment_labels_zpl", _fetch_colecta_carrier_primero):
        body = c.post(f"{URL}/imprimir", json=pedido(["103"], tipo="colecta")).json()
        assert body["impresos"] == ["103"] and body["errores"] == []
        assert body["colecta"] == {"nuevas": 1, "duplicadas": 0, "errores": 0}
        pgdb.query(Colecta).update({"estado": Colecta.ESTADO_DESPACHADA})
        pgdb.commit()
        again = c.post(f"{URL}/imprimir", json=pedido(["103"], tipo="colecta", reimpresion=True)).json()
    assert again["colecta"] == {"nuevas": 0, "duplicadas": 1, "errores": 0}
    assert pgdb.query(Colecta).count() == 1


def test_colecta_sin_qr_no_abre_una_colecta(hacer_cliente, escenario, pgdb):
    async def fetch(ids):
        return {"ok": True, "zpl": "^XA^FDsin qr^FS^XZ"}

    with patch("app.services.ml_webhook_service.fetch_shipment_labels_zpl", fetch):
        body = hacer_cliente().post(f"{URL}/imprimir", json=pedido(["103"], tipo="colecta")).json()
    assert body["impresos"] == [] and body["errores"] == [{"shipment_id": "103", "error": "ML no devolvió su etiqueta"}]
    assert pgdb.query(Colecta).count() == 0


# ── Precio de venta ML (S3, S4, S7) ────────────────────────────────────────


@pytest.fixture()
def con_precios(pgdb, config):
    _producto(pgdb, 1, "CHICO1", 400, 1500)
    _producto(pgdb, 2, "GRANDE1", 8000, 30000)
    _envio(pgdb, 201, "self_service", [("CHICO1", 2, Decimal("30000.50"))])  # 60001.00
    _envio(pgdb, 202, "self_service", [("CHICO1", 1, Decimal("150000"))])
    _envio(pgdb, 203, "self_service", [("CHICO1", 1)])  # the order line carries no price: "sin precio"
    # Pack: two orders in one shipment; the price is the sum of every product, never the shipping cost.
    _envio(pgdb, 204, "cross_docking", [("CHICO1", 1, Decimal("10000"))], order_id=2041)
    pgdb.add(MlOrdersOps(order_id=2042, shipping_id=204, seller_id=1, ml_last_updated=AHORA))
    pgdb.add(
        MlOrderItemOps(order_id=2042, item_id="MLAG", seller_sku="GRANDE1", quantity=3, title="g", unit_price=5000)
    )
    pgdb.commit()


def test_cada_envio_trae_el_total_de_productos_de_sus_ordenes(hacer_cliente, con_precios):
    envios = _por_id(hacer_cliente().get(URL))
    assert {sid: e["precio"] for sid, e in envios.items()} == {
        "201": "60001.00",
        "202": "150000.00",
        "203": None,
        "204": "25000.00",
    }


def test_filtro_de_precio_minimo_y_maximo_deja_los_sin_precio(hacer_cliente, con_precios):
    c = hacer_cliente()
    assert set(_por_id(c.get(URL, params={"precio_max": 60001}))) == {"201", "203", "204"}
    assert set(_por_id(c.get(URL, params={"precio_min": 60001}))) == {"201", "202", "203"}
    assert set(_por_id(c.get(URL, params={"precio_min": 20000, "precio_max": 100000}))) == {"201", "203", "204"}
    assert c.get(URL, params={"precio_min": -1}).status_code == 422


# ── Mensajería del preset al imprimir (S6) ─────────────────────────────────

MENSAJERIA_URL = f"{URL}/mensajeria"


def _logistica(pgdb, id_, nombre, activa=True):
    from app.models.logistica import Logistica

    pgdb.add(Logistica(id=id_, nombre=nombre, activa=activa))


def _preset_etiquetas(pgdb, id_, mensajeria, vista="etiquetas_ml", usuario_id=None):
    from app.models.ml_publicaciones_preset import MlPublicacionesPreset

    params = {"tipo": "flex"}
    if mensajeria is not None:
        params["mensajeria"] = str(mensajeria)
    pgdb.add(
        MlPublicacionesPreset(
            id=id_,
            usuario_id=usuario_id,
            vista=vista,
            nombre=f"Preset {id_}",
            payload={"columns": {"visibility": {}, "order": []}, "params": params},
        )
    )


@pytest.fixture()
def mensajerias(pgdb, escenario):
    _logistica(pgdb, 1, "Moto Sur")
    _logistica(pgdb, 2, "Camioneta")
    _logistica(pgdb, 3, "Vieja", activa=False)
    _preset_etiquetas(pgdb, 10, 1)
    _preset_etiquetas(pgdb, 11, None)
    _preset_etiquetas(pgdb, 12, 3)
    _preset_etiquetas(pgdb, 13, 1, vista="tienda")
    _preset_etiquetas(pgdb, 14, 1, usuario_id=99)  # someone's personal preset
    # 101 already loaded in Envíos Flex with another mensajería; 102 loaded without one; 103 is a colecta.
    # 102 is Flex here: a print takes one shipping type (S4), and these tests print 101 and 102 together.
    pgdb.get(MlShipmentOps, 102).raw_shipment = {"shipping_option": {"shipping_method_id": 73328}}
    pgdb.add(EtiquetaEnvio(shipping_id="101", fecha_envio=AHORA.date(), logistica_id=2))
    pgdb.add(EtiquetaEnvio(shipping_id="102", fecha_envio=AHORA.date()))
    # 107 is in Envíos Flex but not printable here (a stale shipment): this tab never touches it.
    pgdb.add(EtiquetaEnvio(shipping_id="107", fecha_envio=AHORA.date(), logistica_id=2))
    pgdb.commit()


def _historial(pgdb):
    from sqlalchemy import select

    from app.models.etiqueta_envio_logistica_historial import EtiquetaEnvioLogisticaHistorial as H

    pgdb.expire_all()
    filas = pgdb.execute(select(H).order_by(H.shipping_id)).scalars()
    return [(h.shipping_id, h.logistica_anterior_id, h.logistica_nueva_id, h.usuario_id, h.origen) for h in filas]


def _logisticas(pgdb):
    pgdb.expire_all()
    return {e.shipping_id: e.logistica_id for e in pgdb.query(EtiquetaEnvio).order_by(EtiquetaEnvio.shipping_id)}


def test_conflictos_cuenta_las_que_ya_tienen_otra_mensajeria(hacer_cliente, mensajerias, pgdb):
    resp = hacer_cliente().post(
        f"{MENSAJERIA_URL}/conflictos", json={"preset_id": 10, "shipment_ids": ["101", "102", "103"]}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"mensajeria": "Moto Sur", "cambiarian": ["101"]}
    assert _historial(pgdb) == []


def _imprimir(cliente_http, ids, ml_devuelve=None):
    """Print through the tab (ML answers `ml_devuelve`, by default every id) and return its print batch id."""

    async def fetch(pedidos):
        return await _fetch_ok([i for i in pedidos if ml_devuelve is None or i in ml_devuelve])

    with patch("app.services.ml_webhook_service.fetch_shipment_labels_zpl", fetch):
        resp = cliente_http.post(f"{URL}/imprimir", json=pedido(ids))
    assert resp.status_code == 200, resp.text
    return resp.json()["lote_id"]


def _lotes(pgdb):
    from app.models.preparacion_impresion_lote import PreparacionImpresionLote as L

    pgdb.expire_all()
    return {str(lote.id): (lote.usuario_id, lote.shipment_ids) for lote in pgdb.query(L)}


def test_imprimir_registra_un_lote_con_lo_que_ml_imprimio(hacer_cliente, mensajerias, pgdb):
    lote_id = _imprimir(hacer_cliente(), ["101", "102"], ml_devuelve={"101"})
    assert _lotes(pgdb) == {lote_id: (USUARIO_ID, ["101"])}


def test_asignar_sin_sobrescribir_respeta_la_otra_mensajeria_y_audita(hacer_cliente, mensajerias, config, pgdb):
    # 111: a Flex printed with the auto-load off, so it is not in Envíos Flex and has nothing to assign.
    _envio(pgdb, 111, "self_service", [("CHICO1", 1)])
    config.auto_cargar = False
    pgdb.commit()
    c = hacer_cliente()
    lote_id = _imprimir(c, ["101", "102", "111"])
    resp = c.post(MENSAJERIA_URL, json={"lote_id": lote_id, "preset_id": 10, "sobrescribir": False})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "mensajeria": "Moto Sur",
        "asignadas": ["102"],
        "conservadas": ["101"],
        "sin_etiqueta": ["111"],
        "fuera_de_zona": [],
    }
    assert _logisticas(pgdb) == {"101": 2, "102": 1, "107": 2}
    assert _historial(pgdb) == [("102", None, 1, USUARIO_ID, "impresion")]


def test_asignar_sobrescribiendo_guarda_la_anterior_en_el_historial(hacer_cliente, mensajerias, pgdb):
    c = hacer_cliente()
    lote_id = _imprimir(c, ["101", "102"])
    resp = c.post(MENSAJERIA_URL, json={"lote_id": lote_id, "preset_id": 10, "sobrescribir": True})
    assert resp.status_code == 200, resp.text
    assert resp.json()["asignadas"] == ["101", "102"]
    assert _logisticas(pgdb) == {"101": 1, "102": 1, "107": 2}
    assert _historial(pgdb) == [("101", 2, 1, USUARIO_ID, "impresion"), ("102", None, 1, USUARIO_ID, "impresion")]


def test_la_misma_mensajeria_no_es_un_cambio(hacer_cliente, mensajerias, pgdb):
    pgdb.query(EtiquetaEnvio).filter(EtiquetaEnvio.shipping_id == "101").update({"logistica_id": 1})
    pgdb.commit()
    antes = _historial(pgdb)  # the setup's own change
    c = hacer_cliente()
    lote_id = _imprimir(c, ["101"])
    resp = c.post(MENSAJERIA_URL, json={"lote_id": lote_id, "preset_id": 10, "sobrescribir": False})
    assert resp.json()["asignadas"] == ["101"] and resp.json()["conservadas"] == []
    assert _historial(pgdb) == antes


def test_solo_lo_impreso_recibe_la_mensajeria(hacer_cliente, mensajerias, pgdb):
    """102 was asked but ML did not print it: it stays pending and gets nothing (verify #2709 S6 a)."""
    c = hacer_cliente()
    lote_id = _imprimir(c, ["101", "102"], ml_devuelve={"101"})
    resp = c.post(MENSAJERIA_URL, json={"lote_id": lote_id, "preset_id": 10, "sobrescribir": True})
    assert resp.json()["asignadas"] == ["101"]
    assert _logisticas(pgdb) == {"101": 1, "102": None, "107": 2}


def test_nunca_acepta_una_lista_de_envios_del_cliente(hacer_cliente, mensajerias, pgdb):
    c = hacer_cliente()
    lote_id = _imprimir(c, ["101"])
    body = {"lote_id": lote_id, "preset_id": 10, "sobrescribir": True, "shipment_ids": ["102", "107"]}
    assert c.post(MENSAJERIA_URL, json=body).status_code == 422
    assert c.post(MENSAJERIA_URL, json={"preset_id": 10, "shipment_ids": ["102"]}).status_code == 422
    assert _logisticas(pgdb) == {"101": 2, "102": None, "107": 2}


def test_un_lote_se_usa_una_sola_vez(hacer_cliente, mensajerias, pgdb):
    c = hacer_cliente()
    lote_id = _imprimir(c, ["102"])
    body = {"lote_id": lote_id, "preset_id": 10, "sobrescribir": False}
    assert c.post(MENSAJERIA_URL, json=body).status_code == 200
    assert c.post(MENSAJERIA_URL, json=body).status_code == 404
    assert _lotes(pgdb) == {}
    assert _historial(pgdb) == [("102", None, 1, USUARIO_ID, "impresion")]


def test_el_lote_de_otro_usuario_no_sirve(hacer_cliente, mensajerias, pgdb):
    lote_id = _imprimir(hacer_cliente(), ["102"])
    otro = cliente(pgdb, TODOS, usuario_id=USUARIO_ID + 1)
    assert otro.post(MENSAJERIA_URL, json={"lote_id": lote_id, "preset_id": 10}).status_code == 404
    assert _logisticas(pgdb) == {"101": 2, "102": None, "107": 2}
    assert lote_id in _lotes(pgdb)  # still there for its owner


def test_un_lote_vencido_no_sirve_y_se_limpia(hacer_cliente, mensajerias, pgdb):
    from app.models.preparacion_impresion_lote import PreparacionImpresionLote as L

    c = hacer_cliente()
    lote_id = _imprimir(c, ["102"])
    pgdb.query(L).update({"expira_at": AHORA - timedelta(minutes=1)})
    pgdb.commit()
    assert c.post(MENSAJERIA_URL, json={"lote_id": lote_id, "preset_id": 10}).status_code == 410
    assert _logisticas(pgdb) == {"101": 2, "102": None, "107": 2}
    # The next print deletes the expired batches: the table never grows.
    nuevo = _imprimir(c, ["101"])
    assert set(_lotes(pgdb)) == {nuevo}


@pytest.mark.parametrize(
    ("preset_id", "status"),
    [
        (11, 422),  # the preset has no mensajería
        (12, 422),  # its mensajería is inactive
        (13, 404),  # a preset of another view
        (14, 404),  # a personal preset: Etiquetas ML's are shared only
        (999, 404),
    ],
)
def test_preset_invalido_no_asigna_nada(hacer_cliente, mensajerias, pgdb, preset_id, status):
    c = hacer_cliente()
    lote_id = _imprimir(c, ["101", "102"])
    body = {"lote_id": lote_id, "preset_id": preset_id, "sobrescribir": True}
    assert c.post(MENSAJERIA_URL, json=body).status_code == status
    conflictos = {"preset_id": preset_id, "shipment_ids": ["101", "102"]}
    assert c.post(f"{MENSAJERIA_URL}/conflictos", json=conflictos).status_code == status
    assert _logisticas(pgdb) == {"101": 2, "102": None, "107": 2}
    assert _historial(pgdb) == []


def test_asignar_pide_el_permiso_de_la_pestana(hacer_cliente, mensajerias, pgdb):
    lote_id = _imprimir(hacer_cliente(), ["102"])
    sin_pestana = hacer_cliente({"envios_flex.subir_etiquetas"})
    assert sin_pestana.post(MENSAJERIA_URL, json={"lote_id": lote_id, "preset_id": 10}).status_code == 403
    assert _logisticas(pgdb) == {"101": 2, "102": None, "107": 2}


def test_conflictos_solo_mira_envios_de_la_pestana(hacer_cliente, mensajerias, pgdb):
    # "²" is a Unicode digit for str.isdigit() but not an int: ignored, never a 500.
    body = {"preset_id": 10, "shipment_ids": ["102", "107", "999", "²"]}
    assert hacer_cliente().post(f"{MENSAJERIA_URL}/conflictos", json=body).json()["cambiarian"] == []


def test_pisar_otra_mensajeria_pide_el_permiso_de_asignar_logistica(hacer_cliente, mensajerias, pgdb):
    solo_pestana = hacer_cliente({"preparacion.etiquetas_ml", "envios_flex.subir_etiquetas"})
    lote_id = _imprimir(solo_pestana, ["101", "102"])
    body = {"lote_id": lote_id, "preset_id": 10, "sobrescribir": True}
    assert solo_pestana.post(MENSAJERIA_URL, json=body).status_code == 403
    assert _logisticas(pgdb) == {"101": 2, "102": None, "107": 2}
    # The batch is still usable without overwriting: only the shipments without a mensajería get it.
    resp = solo_pestana.post(MENSAJERIA_URL, json={**body, "sobrescribir": False})
    assert resp.json()["asignadas"] == ["102"] and resp.json()["conservadas"] == ["101"]


# ── "¿Para cuándo?" (etiquetas-fecha-lote S2/S2c): the automatic load registers like the manual upload, with the
# modal's date as its fecha_envio, for Flex, Turbo and Colecta; a reprint (duplicate) keeps its date ──

# The business day is Argentina's (the endpoint's `_hoy`), not the runner's: a UTC clock is already on tomorrow from
# 21:00 ART. `dia_fijo` pins the endpoint to this same day, so a suite crossing midnight cannot see two days either.
HOY = datetime.now(ZoneInfo(BUSINESS_TIMEZONE)).date()
MANANA = HOY + timedelta(days=1)


@pytest.fixture()
def dia_fijo():
    with patch("app.api.endpoints.preparacion_etiquetas_ml._hoy", lambda: HOY):
        yield HOY


def _imprimir_para(cliente_http, ids, fecha=None, tipo="flex", **extra):
    body = pedido(ids, tipo=tipo, **extra)
    if fecha is not None:
        body["fecha_envio"] = fecha.isoformat()
    with patch("app.services.ml_webhook_service.fetch_shipment_labels_zpl", _fetch_ok):
        return cliente_http.post(f"{URL}/imprimir", json=body)


def _fechas_flex(pgdb):
    pgdb.expire_all()
    return {e.shipping_id: e.fecha_envio for e in pgdb.query(EtiquetaEnvio)}


def _en_colecta(pgdb):
    pgdb.expire_all()
    filas = pgdb.query(EtiquetaColecta, Colecta).join(Colecta, EtiquetaColecta.colecta_id == Colecta.id)
    return {e.shipping_id: (c.fecha, c.numero, e.fecha_carga) for e, c in filas}


def test_la_fecha_elegida_carga_flex_turbo_y_colecta_como_la_subida_manual(hacer_cliente, escenario, pgdb, dia_fijo):
    c = hacer_cliente()
    flex = _imprimir_para(c, ["101"], MANANA)
    turbo = _imprimir_para(c, ["102"], MANANA, tipo="turbo")
    colecta = _imprimir_para(c, ["103"], MANANA, tipo="colecta")
    assert flex.status_code == turbo.status_code == colecta.status_code == 200, (flex.text, colecta.text)
    assert flex.json()["flex"]["nuevas"] == turbo.json()["flex"]["nuevas"] == 1
    assert colecta.json()["colecta"]["nuevas"] == 1
    # 101 Flex and 102 Turbo: the fecha_envio of the manual upload.
    assert _fechas_flex(pgdb) == {"101": MANANA, "102": MANANA}
    # 103 Colecta: the colecta of that day, as the manual colecta upload resolves it; none opened for today.
    assert _en_colecta(pgdb) == {"103": (MANANA, 1, MANANA)}
    assert [(c.fecha, c.numero) for c in pgdb.query(Colecta)] == [(MANANA, 1)]


def test_sin_fecha_es_hoy_como_antes(hacer_cliente, escenario, pgdb, dia_fijo):
    c = hacer_cliente()
    assert _imprimir_para(c, ["101"]).status_code == 200
    assert _imprimir_para(c, ["103"], tipo="colecta").status_code == 200
    assert _fechas_flex(pgdb) == {"101": HOY}
    assert _en_colecta(pgdb) == {"103": (HOY, 1, HOY)}


def test_una_reimpresion_conserva_la_fecha_de_su_primera_impresion(hacer_cliente, escenario, pgdb, dia_fijo):
    original = HOY - timedelta(days=2)
    vieja = Colecta(fecha=original, numero=3, estado=Colecta.ESTADO_PENDIENTE)
    pgdb.add(vieja)
    pgdb.flush()
    pgdb.add(EtiquetaColecta(shipping_id="103", fecha_carga=original, colecta_id=vieja.id))
    pgdb.add(EtiquetaEnvio(shipping_id="101", fecha_envio=original))
    pgdb.commit()
    c = hacer_cliente()
    assert _imprimir_para(c, ["101"], MANANA).json()["flex"] == {"nuevas": 0, "duplicadas": 1, "errores": 0}
    assert _imprimir_para(c, ["102"], MANANA, tipo="turbo").json()["flex"] == {
        "nuevas": 1,
        "duplicadas": 0,
        "errores": 0,
    }
    colecta = _imprimir_para(c, ["103"], MANANA, tipo="colecta").json()
    assert colecta["colecta"] == {"nuevas": 0, "duplicadas": 1, "errores": 0}
    assert _fechas_flex(pgdb) == {"101": original, "102": MANANA}
    assert _en_colecta(pgdb) == {"103": (original, 3, original)}
    # colecta.fecha is never touched; a reprint opens no colecta.
    assert [(c.fecha, c.numero) for c in pgdb.query(Colecta)] == [(original, 3)]


def test_una_colecta_ya_abierta_de_ese_dia_recibe_las_nuevas_y_no_cambia(hacer_cliente, escenario, pgdb, dia_fijo):
    abierta = Colecta(fecha=MANANA, numero=2, estado=Colecta.ESTADO_PENDIENTE)
    pgdb.add(abierta)
    pgdb.commit()
    _imprimir_para(hacer_cliente(), ["103"], MANANA, tipo="colecta")
    assert _en_colecta(pgdb) == {"103": (MANANA, 2, MANANA)}
    assert [(c.fecha, c.numero) for c in pgdb.query(Colecta)] == [(MANANA, 2)]


def test_un_dia_pasado_no_imprime_nada(hacer_cliente, escenario, pgdb, dia_fijo):
    llamadas = []

    async def fetch(ids):
        llamadas.append(ids)
        return await _fetch_ok(ids)

    ayer = HOY - timedelta(days=1)
    with patch("app.services.ml_webhook_service.fetch_shipment_labels_zpl", fetch):
        resp = hacer_cliente().post(f"{URL}/imprimir", json=pedido(["101"], fecha_envio=ayer.isoformat()))
    assert resp.status_code == 422
    assert llamadas == [] and _fechas_flex(pgdb) == {}


def test_lo_impreso_trae_la_fecha_de_su_primera_impresion(hacer_cliente, escenario, pgdb, dia_fijo):
    c = hacer_cliente()
    _imprimir_para(c, ["101"], MANANA)
    _imprimir_para(c, ["103"], MANANA, tipo="colecta")
    envios = _por_id(c.get(URL, params={"incluir_impresos": True}))
    # Flex: Envíos Flex's fecha_envio; Colecta: the date of its colecta.
    assert envios["101"]["impreso"] is True and envios["101"]["fecha_envio_original"] == MANANA.isoformat()
    assert envios["103"]["impreso"] is True and envios["103"]["fecha_envio_original"] == MANANA.isoformat()
    # Pending: no original date; printed at ML but never loaded here: none either.
    assert envios["102"]["impreso"] is False and envios["102"]["fecha_envio_original"] is None
    assert envios["105"]["impreso"] is True and envios["105"]["fecha_envio_original"] is None


def test_una_reimpresion_sin_fecha_conserva_la_original_y_no_usa_hoy(hacer_cliente, escenario, pgdb, dia_fijo):
    c = hacer_cliente()
    _imprimir_para(c, ["101"], MANANA)
    _imprimir_para(c, ["102"], MANANA, tipo="turbo")
    _imprimir_para(c, ["103"], MANANA, tipo="colecta")
    # The reprint skips the date modal: no fecha_envio.
    flex = _imprimir_para(c, ["101"], reimpresion=True)
    turbo = _imprimir_para(c, ["102"], tipo="turbo", reimpresion=True)
    colecta = _imprimir_para(c, ["103"], tipo="colecta", reimpresion=True)
    assert flex.json()["impresos"] == ["101"] and colecta.json()["impresos"] == ["103"]
    assert flex.json()["flex"] == turbo.json()["flex"] == {"nuevas": 0, "duplicadas": 1, "errores": 0}
    assert colecta.json()["colecta"] == {"nuevas": 0, "duplicadas": 1, "errores": 0}
    assert _fechas_flex(pgdb) == {"101": MANANA, "102": MANANA}
    assert _en_colecta(pgdb) == {"103": (MANANA, 1, MANANA)}
    # No colecta opened for today.
    assert [(col.fecha, col.numero) for col in pgdb.query(Colecta)] == [(MANANA, 1)]


# 01:30 UTC on March 10 is still March 9 (22:30) in Argentina: the server clock and the business day differ.
RELOJ = datetime(2027, 3, 10, 1, 30, tzinfo=timezone.utc)


class _RelojFijo(datetime):
    @classmethod
    def now(cls, tz=None):
        return RELOJ.astimezone(tz) if tz is not None else RELOJ.replace(tzinfo=None)


class _DiaDelServidor(date):
    @classmethod
    def today(cls):
        return RELOJ.date()  # a server whose clock runs in UTC


def test_sin_fecha_es_el_dia_habil_de_argentina_no_el_del_reloj_del_servidor(hacer_cliente, escenario, pgdb):
    endpoint = "app.api.endpoints.preparacion_etiquetas_ml"
    with patch(f"{endpoint}.datetime", _RelojFijo), patch(f"{endpoint}.date", _DiaDelServidor):
        c = hacer_cliente()
        assert _imprimir_para(c, ["101"]).status_code == 200
        assert _imprimir_para(c, ["103"], tipo="colecta").status_code == 200
    dia_argentino = date(2027, 3, 9)
    assert _fechas_flex(pgdb) == {"101": dia_argentino}
    assert _en_colecta(pgdb) == {"103": (dia_argentino, 1, dia_argentino)}


# Only what ML expects dispatched today (or late) is listed: the dispatch day is the Argentine day of ML's dispatch
# cutoff, `estimated_delivery_time.pay_before` (09:00 the day of the colecta; the same day as `/shipments/{id}/sla`).
def _hoy_ar() -> date:
    """Read per test, not at import: a suite running across midnight in Argentina must not see two different days."""
    return datetime.now(ZoneInfo(BUSINESS_TIMEZONE)).date()


def _cutoff(dia: date, hora: str = "09:00") -> str:
    return f"{dia.isoformat()}T{hora}:00.000-03:00"


@pytest.fixture()
def con_despacho(pgdb, config):
    HOY_AR = _hoy_ar()
    _producto(pgdb, 1, "CHICO1", 400, 1500)
    _envio(pgdb, 201, "cross_docking", [("CHICO1", 1)], despacho=_cutoff(HOY_AR))
    _envio(pgdb, 202, "cross_docking", [("CHICO1", 1)], despacho=_cutoff(HOY_AR + timedelta(days=1)))
    _envio(pgdb, 203, "cross_docking", [("CHICO1", 1)], despacho=_cutoff(HOY_AR + timedelta(days=4)))
    _envio(pgdb, 204, "cross_docking", [("CHICO1", 1)], despacho=_cutoff(HOY_AR - timedelta(days=1)))  # late
    _envio(pgdb, 205, "self_service", [("CHICO1", 1)], despacho=_cutoff(HOY_AR, "23:00"))
    _envio(pgdb, 206, "self_service", [("CHICO1", 1)], despacho=_cutoff(HOY_AR + timedelta(days=1), "13:00"))
    _envio(pgdb, 207, "self_service", [("CHICO1", 1)])  # no cutoff from ML: listed, "sin fecha de despacho"
    # Printed at ML for a later day: not offered for reprint today either.
    _envio(
        pgdb, 208, "cross_docking", [("CHICO1", 1)], substatus="printed", despacho=_cutoff(HOY_AR + timedelta(days=2))
    )
    _envio(pgdb, 209, "cross_docking", [("CHICO1", 1)], substatus="printed", despacho=_cutoff(HOY_AR))
    pgdb.commit()


def test_solo_lista_lo_que_ml_espera_despachado_hoy_o_atrasado(hacer_cliente, con_despacho):
    HOY_AR = _hoy_ar()
    c = hacer_cliente()
    envios = _por_id(c.get(URL))
    # Today and late are listed; tomorrow and later are not (202, 203, 206).
    assert set(envios) == {"201", "204", "205", "207"}
    assert envios["201"]["fecha_despacho"] == HOY_AR.isoformat()
    assert envios["204"]["fecha_despacho"] == (HOY_AR - timedelta(days=1)).isoformat()
    assert envios["205"]["fecha_despacho"] == HOY_AR.isoformat()
    # Missing: listed, with no dispatch date, so the screen shows it as "sin fecha de despacho".
    assert envios["207"]["fecha_despacho"] is None
    assert set(_por_id(c.get(URL, params={"tipo": "colecta"}))) == {"201", "204"}
    assert set(_por_id(c.get(URL, params={"tipo": "flex"}))) == {"205", "207"}


def test_reimprimir_tampoco_ofrece_las_de_otro_dia(hacer_cliente, con_despacho):
    con_impresos = _por_id(hacer_cliente().get(URL, params={"incluir_impresos": True}))
    assert set(con_impresos) == {"201", "204", "205", "207", "209"}


def test_el_dia_de_despacho_es_el_de_argentina_no_el_de_utc(hacer_cliente, pgdb, config):
    HOY_AR = _hoy_ar()
    _producto(pgdb, 1, "CHICO1", 400, 1500)
    # 23:30 today in Argentina is already tomorrow in UTC: it is still today's dispatch.
    manana_utc = HOY_AR + timedelta(days=1)
    _envio(pgdb, 301, "self_service", [("CHICO1", 1)], despacho=f"{manana_utc.isoformat()}T02:30:00.000Z")
    # 01:00 tomorrow in Argentina, written in UTC: tomorrow's.
    _envio(pgdb, 302, "self_service", [("CHICO1", 1)], despacho=f"{manana_utc.isoformat()}T04:00:00.000Z")
    pgdb.commit()
    envios = _por_id(hacer_cliente().get(URL))
    assert set(envios) == {"301"} and envios["301"]["fecha_despacho"] == HOY_AR.isoformat()


def test_un_cutoff_ilegible_es_sin_fecha_de_despacho(hacer_cliente, pgdb, config):
    _producto(pgdb, 1, "CHICO1", 400, 1500)
    _envio(pgdb, 401, "cross_docking", [("CHICO1", 1)], despacho="no es una fecha")
    pgdb.commit()
    assert _por_id(hacer_cliente().get(URL))["401"]["fecha_despacho"] is None


# "Ver etiquetas de mañana" (owner, 28/12): the next dispatch day with labels, listed and printed on its own.
PROXIMO = f"{URL}/proximo-dia"
FETCH = "app.services.ml_webhook_service.fetch_shipment_labels_zpl"


def _conteo(fecha, para_imprimir=0, impresas=0, sin_habilitar=0):
    return {
        "fecha": fecha.isoformat(),
        "para_imprimir": para_imprimir,
        "impresas": impresas,
        "sin_habilitar": sin_habilitar,
    }


def _retenido(pgdb, shipment_id, logistic, dia, substatus="buffered", habilita=None):
    """A shipment ML has not enabled the label of yet, as the real capture of 07/10 has it: `pending` / `buffered`."""
    _envio(pgdb, shipment_id, logistic, [("CHICO1", 1)], substatus=substatus, despacho=_cutoff(dia))
    pgdb.flush()
    fila = pgdb.get(MlShipmentOps, shipment_id)
    fila.status = "pending"
    opcion = dict(fila.raw_shipment["shipping_option"])
    opcion["buffering"] = {"date": f"{habilita.isoformat()}T00:00:00.000Z" if habilita else None}
    fila.raw_shipment = {"shipping_option": opcion}
    pgdb.commit()


def test_el_proximo_dia_es_manana_con_cuantas_hay(hacer_cliente, con_despacho, pgdb):
    manana = _hoy_ar() + timedelta(days=1)
    _retenido(pgdb, 210, "cross_docking", manana, habilita=manana)
    c = hacer_cliente()
    assert c.get(PROXIMO).json() == _conteo(manana, 2, 0, 1)
    colecta = c.get(PROXIMO, params={"tipo": "colecta"}).json()
    assert colecta == _conteo(manana, 1, 0, 1)


def test_si_manana_no_hay_es_el_proximo_dia_con_etiquetas_de_ese_tipo(hacer_cliente, pgdb, config):
    # Tomorrow only has Flex, like a Saturday: Colecta's next day is the one with colectas.
    hoy = _hoy_ar()
    _producto(pgdb, 1, "CHICO1", 400, 1500)
    _envio(pgdb, 501, "self_service", [("CHICO1", 1)], despacho=_cutoff(hoy + timedelta(days=1)))
    _envio(pgdb, 502, "cross_docking", [("CHICO1", 1)], despacho=_cutoff(hoy + timedelta(days=5)))
    _envio(pgdb, 503, "cross_docking", [("CHICO1", 1)], despacho=_cutoff(hoy + timedelta(days=3)))
    pgdb.commit()
    c = hacer_cliente()
    assert c.get(PROXIMO).json()["fecha"] == (hoy + timedelta(days=1)).isoformat()
    colecta = c.get(PROXIMO, params={"tipo": "colecta"}).json()
    assert colecta == _conteo(hoy + timedelta(days=3), 1)


def test_sin_etiquetas_mas_adelante_el_proximo_dia_es_manana_en_cero(hacer_cliente, escenario):
    assert hacer_cliente().get(PROXIMO).json() == _conteo(_hoy_ar() + timedelta(days=1))


def test_impresas_todas_las_de_manana_sigue_siendo_manana(hacer_cliente, pgdb, config):
    hoy = _hoy_ar()
    _producto(pgdb, 1, "CHICO1", 400, 1500)
    _envio(pgdb, 511, "self_service", [("CHICO1", 1)], substatus="printed", despacho=_cutoff(hoy + timedelta(days=1)))
    _envio(pgdb, 512, "self_service", [("CHICO1", 1)], despacho=_cutoff(hoy + timedelta(days=2)))
    pgdb.commit()
    assert hacer_cliente().get(PROXIMO).json() == _conteo(hoy + timedelta(days=1), 0, 1)


def test_proximo_dia_pide_el_permiso_de_la_pestana(hacer_cliente, escenario):
    assert hacer_cliente({"envios_flex.ver"}).get(PROXIMO).status_code == 403


def test_la_vista_de_un_dia_trae_solo_ese_dia_con_las_que_ml_no_habilita_marcadas(hacer_cliente, con_despacho, pgdb):
    manana = _hoy_ar() + timedelta(days=1)
    _retenido(pgdb, 210, "cross_docking", manana, habilita=manana)
    _retenido(pgdb, 211, "cross_docking", _hoy_ar() + timedelta(days=2))
    c = hacer_cliente()
    envios = _por_id(c.get(URL, params={"fecha_despacho": manana.isoformat()}))
    # Neither today's or late ones, nor a later day's, nor the ones without a dispatch day.
    assert set(envios) == {"202", "206", "210"}
    assert [envios[i]["sin_habilitar"] for i in ("202", "206", "210")] == [False, False, True]
    assert envios["210"]["habilita_el"] == manana.isoformat()
    # The other filters work the same there.
    colecta = {"fecha_despacho": manana.isoformat(), "tipo": "colecta"}
    assert set(_por_id(c.get(URL, params=colecta))) == {"202", "210"}
    assert set(_por_id(c.get(URL, params={**colecta, "tamano": "grande"}))) == set()
    assert set(_por_id(c.get(URL, params={"fecha_despacho": manana.isoformat(), "buscar": "202 201 203"}))) == {"202"}
    # Today's list never has them.
    assert "210" not in _por_id(c.get(URL))


def test_un_lote_de_hoy_nunca_lleva_una_de_manana(hacer_cliente, con_despacho, pgdb):
    c = hacer_cliente()
    with patch(FETCH, AsyncMock(side_effect=_fetch_ok)) as ml:
        r = c.post(f"{URL}/imprimir", json=pedido(["201", "202", "204"], tipo="colecta")).json()
    assert r["impresos"] == ["201", "204"]
    assert ml.call_args.args[0] == ["201", "204"]
    dia = _hoy_ar() + timedelta(days=1)
    assert r["errores"] == [
        {"shipment_id": "202", "error": f"No es de esta lista: se despacha el {dia:%d/%m}. Actualizá la lista"}
    ]


def test_un_lote_de_manana_nunca_lleva_una_de_hoy_ni_de_otro_dia(hacer_cliente, con_despacho, pgdb):
    manana = (_hoy_ar() + timedelta(days=1)).isoformat()
    c = hacer_cliente()
    dia = {"fecha_despacho": manana}  # the screen sends it among the filters too, for the history
    cuerpo = pedido(["201", "202", "203"], tipo="colecta", filtros=dia, fecha_envio=manana, **dia)
    with patch(FETCH, AsyncMock(side_effect=_fetch_ok)):
        r = c.post(f"{URL}/imprimir", json=cuerpo).json()
    assert r["impresos"] == ["202"]
    assert {e["shipment_id"] for e in r["errores"]} == {"201", "203"}
    # Registered for tomorrow, in the colecta of that day, as any print with that date.
    assert _en_colecta(pgdb)["202"][0].isoformat() == manana
    # And the prints' history says which day's list it was.
    assert c.get(f"{URL}/impresiones").json()[0]["filtros"]["fecha_despacho"] == manana


def test_la_vista_de_manana_no_imprime_una_sin_fecha_de_despacho(hacer_cliente, con_despacho):
    manana = (_hoy_ar() + timedelta(days=1)).isoformat()
    with patch(FETCH, AsyncMock(side_effect=_fetch_ok)):
        r = hacer_cliente().post(f"{URL}/imprimir", json=pedido(["206", "207"], fecha_despacho=manana)).json()
    assert r["impresos"] == ["206"]
    assert r["errores"][0]["shipment_id"] == "207"


def test_la_que_ml_no_habilita_no_se_imprime(hacer_cliente, con_despacho, pgdb):
    manana = _hoy_ar() + timedelta(days=1)
    _retenido(pgdb, 210, "cross_docking", manana)
    with patch(FETCH, AsyncMock(side_effect=_fetch_ok)) as ml:
        r = (
            hacer_cliente()
            .post(f"{URL}/imprimir", json=pedido(["210"], tipo="colecta", fecha_despacho=manana.isoformat()))
            .json()
        )
    assert r["impresos"] == [] and not ml.called


def test_reimprimir_por_numero_sirve_en_cualquier_dia(hacer_cliente, con_despacho):
    # 208 was printed for the day after tomorrow: an explicit reprint is of one label, never of a day's batch.
    with patch(FETCH, AsyncMock(side_effect=_fetch_ok)):
        cuerpo = pedido(["208"], tipo="colecta", modo="individual", reimpresion=True)
        assert hacer_cliente().post(f"{URL}/imprimir", json=cuerpo).json()["impresos"] == ["208"]


def test_las_de_manana_impresas_en_la_pagina_de_ml_salen_como_impresas(hacer_cliente, pgdb, config):
    # Printed on ML's site a Colecta label goes on to `ready_for_pickup` (101 on 28/12): never offered as pending.
    manana = _hoy_ar() + timedelta(days=1)
    _producto(pgdb, 1, "CHICO1", 400, 1500)
    for sid, substatus in (
        (521, "ready_to_print"),
        (522, "printed"),
        (523, "ready_for_pickup"),
        (524, "in_hub"),
        (525, "picked_up"),
    ):
        _envio(pgdb, sid, "cross_docking", [("CHICO1", 1)], substatus=substatus, despacho=_cutoff(manana))
    pgdb.commit()
    c = hacer_cliente()
    vista = {"fecha_despacho": manana.isoformat()}
    assert c.get(PROXIMO).json() == _conteo(manana, 1, 2)
    assert set(_por_id(c.get(URL, params=vista))) == {"521"}
    envios = _por_id(c.get(URL, params={**vista, "incluir_impresos": True}))
    assert {sid: e["impreso"] for sid, e in envios.items()} == {"521": False, "522": True, "523": True}
    with patch(FETCH, AsyncMock(side_effect=_fetch_ok)) as ml:
        cuerpo = pedido(["521", "522", "523", "524", "525"], tipo="colecta", fecha_despacho=manana.isoformat())
        respuesta = c.post(f"{URL}/imprimir", json=cuerpo)
    assert respuesta.status_code == 200
    assert respuesta.json()["impresos"] == ["521"]
    assert {error["shipment_id"] for error in respuesta.json()["errores"]} >= {"524", "525"}
    assert ml.call_args.args[0] == ["521"]
    # Printed from here: out of the count at once, before ML's sync.
    assert c.get(PROXIMO).json() == _conteo(manana, 0, 3)


@pytest.mark.parametrize(
    ("status", "substatus"),
    [
        ("ready_to_ship", "in_hub"),
        ("ready_to_ship", "in_packing_list"),
        ("ready_to_ship", "authorized_by_carrier"),
        ("shipped", "printed"),
    ],
)
def test_tomorrow_search_omits_a_dispatched_label_even_with_a_saved_copy(
    hacer_cliente, pgdb, config, status, substatus
):
    tomorrow = _hoy_ar() + timedelta(days=1)
    _producto(pgdb, 1, "CHICO1", 400, 1500)
    _envio(pgdb, 527, "cross_docking", [("CHICO1", 1)], substatus=substatus, despacho=_cutoff(tomorrow))
    pgdb.flush()
    pgdb.query(MlShipmentOps).filter_by(shipment_id=527).update({"status": status})
    pgdb.add(PreparacionEtiquetaCopia(shipment_id="527", zpl=b"^XA^XZ"))
    pgdb.commit()
    client = hacer_cliente()
    response = client.get(URL, params={"buscar": "527", "fecha_despacho": tomorrow.isoformat()})
    assert response.status_code == 200
    assert response.json() == []
    # Today's explicit search still allows a saved label even after dispatch.
    assert set(_por_id(client.get(URL, params={"buscar": "527"}))) == {"527"}


@pytest.mark.parametrize("substatus", ["picked_up", "in_hub", "in_packing_list", "authorized_by_carrier"])
def test_tomorrow_batch_omits_a_shipment_that_just_left(hacer_cliente, pgdb, config, substatus):
    tomorrow = _hoy_ar() + timedelta(days=1)
    _producto(pgdb, 1, "CHICO1", 400, 1500)
    _envio(pgdb, 528, "cross_docking", [("CHICO1", 1)], despacho=_cutoff(tomorrow))
    pgdb.commit()
    fresh = {"528": {"status": "ready_to_ship", "substatus": substatus}}
    with (
        patch("app.api.endpoints.preparacion_etiquetas_ml._leer_en_ml", return_value=fresh),
        patch(FETCH, AsyncMock(side_effect=_fetch_ok)) as fetch,
    ):
        response = hacer_cliente().post(
            f"{URL}/imprimir", json=pedido(["528"], tipo="colecta", fecha_despacho=tomorrow.isoformat())
        )
    assert response.status_code == 200
    assert response.json()["impresos"] == []
    assert response.json()["errores"] == [{"shipment_id": "528", "error": "El envío no está listo para imprimir"}]
    fetch.assert_not_called()


@pytest.mark.parametrize("substatus", ["printed", "ready_for_pickup", "in_hub"])
def test_la_impresa_en_la_pagina_de_ml_se_reimprime_si_se_pierde_el_papel(hacer_cliente, pgdb, config, substatus):
    # No lock of ours: ML is asked for the label again, and if it does not give it the screen says why.
    manana = _hoy_ar() + timedelta(days=1)
    _producto(pgdb, 1, "CHICO1", 400, 1500)
    _envio(pgdb, 531, "cross_docking", [("CHICO1", 1)], substatus=substatus, despacho=_cutoff(manana))
    pgdb.commit()
    cuerpo = pedido(["531"], tipo="colecta", modo="individual", reimpresion=True, fecha_despacho=manana.isoformat())
    negada = {"ok": False, "code": "NOT_PRINTABLE_STATUS", "error": "ML no da esta etiqueta"}
    with patch(FETCH, AsyncMock(return_value=negada)):
        r = hacer_cliente().post(f"{URL}/imprimir", json=cuerpo).json()
    assert r["impresos"] == []
    assert r["errores"] == [{"shipment_id": "531", "error": "ML no da esta etiqueta"}]
    with patch(FETCH, AsyncMock(side_effect=_fetch_ok)) as ml:
        assert hacer_cliente().post(f"{URL}/imprimir", json=cuerpo).json()["impresos"] == ["531"]
    assert ml.call_args.args[0] == ["531"]


# ── Zonas que la mensajería elegida no hace (logisticas-zonas, parte 3) ────


@pytest.fixture()
def con_zona_apagada(pgdb, config):
    """Mensajería 1 does everything but 1814 (Cañuelas). 601 and 602 (Turbo) go there; 603 to Balvanera; 604 has no
    postal code; 605 is a colecta to 1814; 606 is one of 1814 already printed."""
    from app.models.logistica_cp_apagado import LogisticaCpApagado

    _producto(pgdb, 1, "CHICO1", 400, 1500)
    _logistica(pgdb, 1, "Elite Demo")
    _logistica(pgdb, 2, "Otra Demo")
    _preset_etiquetas(pgdb, 10, 1)
    pgdb.add(CodigoPostalCordon(codigo_postal="1814", cordon="Cordón 3", localidad="CAÑUELAS"))
    pgdb.add(LogisticaCpApagado(logistica_id=1, codigo_postal="1814"))
    _envio(pgdb, 601, "self_service", [("CHICO1", 1)])
    _envio(pgdb, 602, "self_service", [("CHICO1", 1)], turbo=True)
    _envio(pgdb, 603, "self_service", [("CHICO1", 1)])
    _envio(pgdb, 604, "self_service", [("CHICO1", 1)])
    _envio(pgdb, 605, "cross_docking", [("CHICO1", 1)])
    _envio(pgdb, 606, "self_service", [("CHICO1", 1)], substatus="printed")
    pgdb.flush()
    for sid, cp in ((601, "1814"), (602, " 1814 "), (603, "1034"), (605, "1814"), (606, "1814")):
        pgdb.get(MlShipmentOps, sid).receiver_address = {"zip_code": cp}
    pgdb.commit()


def test_la_lista_marca_las_zonas_que_la_mensajeria_no_hace_y_no_esconde_ninguna(hacer_cliente, con_zona_apagada):
    c = hacer_cliente()
    params = {"logistica_id": 1, "incluir_impresos": True}
    zonas = {sid: e["fuera_de_zona"] for sid, e in _por_id(c.get(URL, params=params)).items()}
    canuelas = "Cañuelas (CP 1814)"
    assert zonas == {"601": canuelas, "602": canuelas, "603": None, "604": None, "605": None, "606": None}
    for otros in ({"logistica_id": 2}, {}):
        assert {e["fuera_de_zona"] for e in c.get(URL, params=otros).json()} == {None}


def test_con_esa_mensajeria_no_se_imprimen_aunque_la_pantalla_las_mande(hacer_cliente, con_zona_apagada):
    c = hacer_cliente()
    with patch(FETCH, AsyncMock(side_effect=_fetch_ok)) as ml:
        r = c.post(f"{URL}/imprimir", json=pedido(["601", "603", "604"], logistica_id=1)).json()
        assert ml.call_args.args[0] == ["603", "604"]
        assert r["errores"] == [{"shipment_id": "601", "error": "La mensajería elegida no hace Cañuelas (CP 1814)"}]
        # Without that mensajería it can be printed: none is left behind.
        assert c.post(f"{URL}/imprimir", json=pedido(["601"])).json()["impresos"] == ["601"]
        # A colecta has no zones, and a reprint is of a label somebody already has.
        assert c.post(f"{URL}/imprimir", json=pedido(["605"], tipo="colecta", logistica_id=1)).json()["impresos"]
        cuerpo = pedido(["606"], modo="individual", reimpresion=True, logistica_id=1)
        assert c.post(f"{URL}/imprimir", json=cuerpo).json()["impresos"] == ["606"]


def test_la_mensajeria_del_preset_no_se_asigna_a_una_zona_que_no_hace(hacer_cliente, con_zona_apagada, pgdb):
    # Printed by a page that did not say its mensajería (one opened before this).
    c = hacer_cliente()
    with patch(FETCH, _fetch_ok):
        lote = c.post(f"{URL}/imprimir", json=pedido(["601", "603"])).json()["lote_id"]
    r = c.post(MENSAJERIA_URL, json={"lote_id": lote, "preset_id": 10}).json()
    assert (r["asignadas"], r["fuera_de_zona"], r["sin_etiqueta"]) == (["603"], ["601"], [])
    assert _logisticas(pgdb) == {"601": None, "603": 1}


def test_asignar_igual_imprime_y_asigna_solo_las_que_se_aceptaron(hacer_cliente, con_zona_apagada, pgdb):
    c = hacer_cliente()
    # 606 (same zone, printed already) goes back to pending: in the same print, and nobody accepted it.
    pgdb.get(MlShipmentOps, 606).substatus = "ready_to_print"
    pgdb.commit()
    cuerpo = pedido(["601", "603", "606"], logistica_id=1, asignar_igual=["601"])
    with patch(FETCH, _fetch_ok):
        r = c.post(f"{URL}/imprimir", json=cuerpo).json()
    assert sorted(r["impresos"]) == ["601", "603"]
    assert [e["shipment_id"] for e in r["errores"]] == ["606"]
    igual = {"lote_id": r["lote_id"], "preset_id": 10, "asignar_igual": ["601"]}
    r = c.post(MENSAJERIA_URL, json=igual).json()
    assert (sorted(r["asignadas"]), r["fuera_de_zona"]) == (["601", "603"], [])
    assert _logisticas(pgdb) == {"601": 1, "603": 1}
