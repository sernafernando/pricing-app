"""Preparación → Etiquetas ML: listing, printing, auto-load into Envíos Flex / Colecta, and the size config."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

import pytest

from app.models.codigo_postal_cordon import CodigoPostalCordon
from app.models.colecta import Colecta
from app.models.etiqueta_colecta import EtiquetaColecta
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.ml_orders_ops import MlOrderItemOps, MlOrdersOps, MlShipmentOps
from app.models.preparacion_etiquetas_config import PreparacionEtiquetasConfig, PreparacionEtiquetasConfigHistorial
from app.models.tb_item import TBItem
from tests.routers._etiquetas_ml_pg import USUARIO_ID, cliente, pg_session

pytestmark = pytest.mark.postgres

URL = "/api/preparacion/etiquetas-ml"
TODOS = {"preparacion.etiquetas_ml", "envios_flex.subir_etiquetas", "envios_flex.config"}
AHORA = datetime.now(timezone.utc)


def _zpl(shipment_id: str) -> str:
    return (
        f'^XA^FO10,10^BQN,2,4^FDLA,{{"id":"{shipment_id}","t":"lm","sender_id":1,"hash_code":"h{shipment_id}"}}^FS^XZ\n'
    )


async def _fetch_ok(ids):
    return {"ok": True, "zpl": "".join(_zpl(i) for i in ids)}


@pytest.fixture()
def pgdb():
    with patch("app.api.endpoints.preparacion_etiquetas_ml.enriquecer_etiquetas_sync"):
        with pg_session("prep_etq_ml") as session:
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


def _envio(pgdb, shipment_id, logistic, lineas, substatus="ready_to_print", turbo=False, dias=1, order_id=None):
    order_id = order_id or shipment_id * 10
    pgdb.add(
        MlShipmentOps(
            shipment_id=shipment_id,
            order_id=order_id,
            status="ready_to_ship",
            substatus=substatus,
            logistic_type=logistic,
            date_created=AHORA - timedelta(days=dias),
            raw_shipment={"shipping_option": {"shipping_method_id": 515282 if turbo else 73328}},
        )
    )
    pgdb.add(MlOrdersOps(order_id=order_id, shipping_id=shipment_id, seller_id=1, ml_last_updated=AHORA))
    for sku, cantidad in lineas:
        pgdb.add(MlOrderItemOps(order_id=order_id, item_id=f"MLA{sku}", seller_sku=sku, quantity=cantidad, title=sku))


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
    assert c.post(f"{URL}/imprimir", json={"shipment_ids": ["101"]}).status_code == 403


def test_imprimir_en_orden_y_carga_flex_y_colecta_idempotente(hacer_cliente, escenario, pgdb):
    llamadas = []

    async def fetch(ids):
        llamadas.append(list(ids))
        return await _fetch_ok(ids)

    c = hacer_cliente()
    with patch("app.services.ml_webhook_service.fetch_shipment_labels_zpl", fetch):
        r = c.post(f"{URL}/imprimir", json={"shipment_ids": ["101", "102", "103", "106", "999"]})
    assert r.status_code == 200, r.text
    body = r.json()
    # Flex and Turbo go in one ML call, Colecta in another, in the order asked.
    assert llamadas == [["101", "102"], ["103"]]
    assert body["impresos"] == ["101", "102", "103"]
    assert body["zpl"].index('"id":"101"') < body["zpl"].index('"id":"102"') < body["zpl"].index('"id":"103"')
    assert {e["shipment_id"] for e in body["errores"]} == {"106", "999"}
    assert body["flex"] == {"nuevas": 2, "duplicadas": 0, "errores": 0}
    assert body["colecta"] == {"nuevas": 1, "duplicadas": 0, "errores": 0}
    assert {e.shipping_id for e in pgdb.query(EtiquetaEnvio)} == {"101", "102"}
    [etiqueta_colecta] = pgdb.query(EtiquetaColecta).all()
    assert etiqueta_colecta.shipping_id == "103" and etiqueta_colecta.upload_batch_id is not None
    assert pgdb.query(Colecta).count() == 1

    # Reprint: nothing duplicated.
    with patch("app.services.ml_webhook_service.fetch_shipment_labels_zpl", _fetch_ok):
        again = c.post(f"{URL}/imprimir", json={"shipment_ids": ["101", "103"]}).json()
    assert again["flex"] == {"nuevas": 0, "duplicadas": 1, "errores": 0}
    assert again["colecta"] == {"nuevas": 0, "duplicadas": 1, "errores": 0}
    assert pgdb.query(EtiquetaEnvio).count() == 2 and pgdb.query(EtiquetaColecta).count() == 1


def test_un_envio_rechazado_no_frena_al_resto(hacer_cliente, escenario):
    async def fetch(ids):
        if "102" in ids:
            return {"ok": False, "error": "no imprimible", "code": "NOT_PRINTABLE_STATUS"}
        return await _fetch_ok(ids)

    with patch("app.services.ml_webhook_service.fetch_shipment_labels_zpl", fetch):
        body = hacer_cliente().post(f"{URL}/imprimir", json={"shipment_ids": ["101", "102"]}).json()
    assert body["impresos"] == ["101"]
    assert body["errores"] == [{"shipment_id": "102", "error": "no imprimible"}]


def test_interruptor_apagado_imprime_sin_cargar(hacer_cliente, escenario, config, pgdb):
    config.auto_cargar = False
    pgdb.commit()
    with patch("app.services.ml_webhook_service.fetch_shipment_labels_zpl", _fetch_ok):
        body = hacer_cliente().post(f"{URL}/imprimir", json={"shipment_ids": ["101", "103"]}).json()
    assert body["impresos"] == ["101", "103"] and body["carga_activa"] is False
    assert body["flex"] is None and body["colecta"] is None
    assert pgdb.query(EtiquetaEnvio).count() == 0 and pgdb.query(EtiquetaColecta).count() == 0


def test_sin_permiso_de_subir_imprime_y_avisa(hacer_cliente, escenario, pgdb):
    c = hacer_cliente(permisos={"preparacion.etiquetas_ml"})
    with patch("app.services.ml_webhook_service.fetch_shipment_labels_zpl", _fetch_ok):
        body = c.post(f"{URL}/imprimir", json={"shipment_ids": ["101"]}).json()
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
        r = hacer_cliente().post(f"{URL}/imprimir", json={"shipment_ids": ["101"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["impresos"] == ["101"] and '"id":"101"' in body["zpl"]
    assert "no se pudo cargar" in body["carga_omitida"] and "detalle interno" not in body["carga_omitida"]
    assert body["flex"] is None
    assert pgdb.query(EtiquetaEnvio).count() == 0


def test_solo_cuenta_como_impreso_lo_que_ml_devolvio(hacer_cliente, escenario):
    async def fetch(ids):
        return await _fetch_ok([i for i in ids if i != "102"])  # ML answers the batch without 102's label

    with patch("app.services.ml_webhook_service.fetch_shipment_labels_zpl", fetch):
        body = hacer_cliente().post(f"{URL}/imprimir", json={"shipment_ids": ["101", "102"]}).json()
    assert body["impresos"] == ["101"]
    assert body["errores"] == [{"shipment_id": "102", "error": "ML no devolvió su etiqueta"}]
    assert body["flex"] == {"nuevas": 1, "duplicadas": 0, "errores": 0}


def test_reimprimir_colecta_ya_cargada_no_crea_una_colecta_vacia(hacer_cliente, escenario, pgdb):
    c = hacer_cliente()
    with patch("app.services.ml_webhook_service.fetch_shipment_labels_zpl", _fetch_ok):
        c.post(f"{URL}/imprimir", json={"shipment_ids": ["103"]})
        # The colecta it went to is dispatched: a new print would have to open another one.
        pgdb.query(Colecta).update({"estado": Colecta.ESTADO_DESPACHADA})
        pgdb.commit()
        body = c.post(f"{URL}/imprimir", json={"shipment_ids": ["103"]}).json()
    assert body["colecta"] == {"nuevas": 0, "duplicadas": 1, "errores": 0}
    assert pgdb.query(Colecta).count() == 1


def test_las_flex_nuevas_se_enriquecen_como_en_el_upload(hacer_cliente, escenario):
    enriquecidas = []
    with (
        patch("app.services.ml_webhook_service.fetch_shipment_labels_zpl", _fetch_ok),
        patch("app.api.endpoints.preparacion_etiquetas_ml.enriquecer_etiquetas_sync", enriquecidas.append),
    ):
        hacer_cliente().post(f"{URL}/imprimir", json={"shipment_ids": ["101", "102", "103"]})
    assert enriquecidas == [["101", "102"]]


async def _fetch_colecta_carrier_primero(ids):
    zpl = "".join(
        f'^XA^FDLA,{{"carrier_data":"HE0|Domicilio|3460|","id":"{i}","t":"lm","sender_id":1}}^FS^XZ\n' for i in ids
    )
    return {"ok": True, "zpl": zpl}


def test_colecta_con_carrier_data_adelante_se_imprime_carga_y_no_duplica(hacer_cliente, escenario, pgdb):
    c = hacer_cliente()
    with patch("app.services.ml_webhook_service.fetch_shipment_labels_zpl", _fetch_colecta_carrier_primero):
        body = c.post(f"{URL}/imprimir", json={"shipment_ids": ["103"]}).json()
        assert body["impresos"] == ["103"] and body["errores"] == []
        assert body["colecta"] == {"nuevas": 1, "duplicadas": 0, "errores": 0}
        pgdb.query(Colecta).update({"estado": Colecta.ESTADO_DESPACHADA})
        pgdb.commit()
        again = c.post(f"{URL}/imprimir", json={"shipment_ids": ["103"]}).json()
    assert again["colecta"] == {"nuevas": 0, "duplicadas": 1, "errores": 0}
    assert pgdb.query(Colecta).count() == 1


def test_colecta_sin_qr_no_abre_una_colecta(hacer_cliente, escenario, pgdb):
    async def fetch(ids):
        return {"ok": True, "zpl": "^XA^FDsin qr^FS^XZ"}

    with patch("app.services.ml_webhook_service.fetch_shipment_labels_zpl", fetch):
        body = hacer_cliente().post(f"{URL}/imprimir", json={"shipment_ids": ["103"]}).json()
    assert body["impresos"] == [] and body["errores"] == [{"shipment_id": "103", "error": "ML no devolvió su etiqueta"}]
    assert pgdb.query(Colecta).count() == 0
