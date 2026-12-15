"""Preparación → Etiquetas ML: listing, printing, auto-load into Envíos Flex / Colecta, and the size config."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from app.core.constants import BUSINESS_TIMEZONE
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
        resp = cliente_http.post(f"{URL}/imprimir", json={"shipment_ids": ids})
    assert resp.status_code == 200, resp.text
    return resp.json()["lote_id"]


def _lotes(pgdb):
    from app.models.preparacion_impresion_lote import PreparacionImpresionLote as L

    pgdb.expire_all()
    return {str(lote.id): (lote.usuario_id, lote.shipment_ids) for lote in pgdb.query(L)}


def test_imprimir_registra_un_lote_con_lo_que_ml_imprimio(hacer_cliente, mensajerias, pgdb):
    lote_id = _imprimir(hacer_cliente(), ["101", "102"], ml_devuelve={"101"})
    assert _lotes(pgdb) == {lote_id: (USUARIO_ID, ["101"])}


def test_asignar_sin_sobrescribir_respeta_la_otra_mensajeria_y_audita(hacer_cliente, mensajerias, pgdb):
    c = hacer_cliente()
    lote_id = _imprimir(c, ["101", "102", "103"])
    resp = c.post(MENSAJERIA_URL, json={"lote_id": lote_id, "preset_id": 10, "sobrescribir": False})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "mensajeria": "Moto Sur",
        "asignadas": ["102"],
        "conservadas": ["101"],
        "sin_etiqueta": ["103"],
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


# ── "¿Para cuándo?": fecha de envío del lote impreso (etiquetas-fecha-lote S2-S4) ──

FECHA_URL = f"{URL}/fecha"


def _fechas(pgdb):
    pgdb.expire_all()
    return {e.shipping_id: e.fecha_envio for e in pgdb.query(EtiquetaEnvio).order_by(EtiquetaEnvio.shipping_id)}


def _imprimir_body(cliente_http, ids, ml_devuelve=None):
    async def fetch(pedidos):
        return await _fetch_ok([i for i in pedidos if ml_devuelve is None or i in ml_devuelve])

    with patch("app.services.ml_webhook_service.fetch_shipment_labels_zpl", fetch):
        resp = cliente_http.post(f"{URL}/imprimir", json={"shipment_ids": ids})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _auditorias_fecha(pgdb):
    from app.models.auditoria import Auditoria, TipoAccion

    pgdb.expire_all()
    filas = pgdb.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.ETIQUETAS_FECHA_IMPRESION)
    return filas.order_by(Auditoria.entidad_id).all()


HOY = date.today()
MANANA = HOY + timedelta(days=1)


def test_la_fecha_elegida_va_a_lo_que_cargo_la_impresion_y_se_audita(hacer_cliente, escenario, pgdb):
    c = hacer_cliente()
    body = _imprimir_body(c, ["101", "102", "103"])
    assert body["sin_fecha"] == 2  # 101 and 102 loaded into Envíos Flex now; 103 is a colecta
    assert _fechas(pgdb) == {"101": HOY, "102": HOY}  # what the auto-load writes until the print is confirmed

    resp = c.post(FECHA_URL, json={"lote_id": body["lote_id"], "fecha_envio": MANANA.isoformat()})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"fecha_envio": MANANA.isoformat(), "asignadas": ["101", "102"]}
    assert _fechas(pgdb) == {"101": MANANA, "102": MANANA}

    # One row per shipment, on the shipment (never read as a product's history).
    filas = _auditorias_fecha(pgdb)
    assert [(a.entidad_tipo, a.entidad_id, a.item_id, a.usuario_id) for a in filas] == [
        ("etiqueta_envio", 101, None, USUARIO_ID),
        ("etiqueta_envio", 102, None, USUARIO_ID),
    ]
    for audit in filas:
        assert audit.fecha is not None
        assert audit.valores_anteriores == {"fecha_envio": HOY.isoformat()}
        assert audit.valores_nuevos == {
            "fecha_envio": MANANA.isoformat(),
            "origen": "impresion",
            "lote_id": body["lote_id"],
        }


def test_una_reimpresion_conserva_la_fecha_de_la_impresion_original(hacer_cliente, escenario, pgdb):
    original = HOY - timedelta(days=2)
    pgdb.add(EtiquetaEnvio(shipping_id="101", fecha_envio=original))
    pgdb.commit()
    c = hacer_cliente()
    body = _imprimir_body(c, ["101", "102"])
    assert body["sin_fecha"] == 1
    resp = c.post(FECHA_URL, json={"lote_id": body["lote_id"], "fecha_envio": MANANA.isoformat()})
    assert resp.json()["asignadas"] == ["102"]
    assert _fechas(pgdb) == {"101": original, "102": MANANA}


def test_solo_lo_que_ml_imprimio_recibe_la_fecha(hacer_cliente, escenario, pgdb):
    c = hacer_cliente()
    body = _imprimir_body(c, ["101", "102"], ml_devuelve={"101"})
    c.post(FECHA_URL, json={"lote_id": body["lote_id"], "fecha_envio": MANANA.isoformat()})
    assert _fechas(pgdb) == {"101": MANANA}


def test_la_fecha_se_asigna_una_sola_vez_y_el_lote_sigue_para_la_mensajeria(hacer_cliente, mensajerias, pgdb):
    pgdb.query(EtiquetaEnvio).filter(EtiquetaEnvio.shipping_id == "102").delete()
    pgdb.commit()
    c = hacer_cliente()
    body = _imprimir_body(c, ["101", "102"])
    payload = {"lote_id": body["lote_id"], "fecha_envio": MANANA.isoformat()}
    assert c.post(FECHA_URL, json=payload).json()["asignadas"] == ["102"]
    otra = {**payload, "fecha_envio": (MANANA + timedelta(days=3)).isoformat()}
    assert c.post(FECHA_URL, json=otra).json()["asignadas"] == []
    assert _fechas(pgdb)["102"] == MANANA
    assert len(_auditorias_fecha(pgdb)) == 1
    resp = c.post(MENSAJERIA_URL, json={"lote_id": body["lote_id"], "preset_id": 10, "sobrescribir": False})
    assert resp.status_code == 200 and resp.json()["asignadas"] == ["102"]


def test_sin_carga_automatica_no_hay_nada_que_fechar(hacer_cliente, escenario, config, pgdb):
    config.auto_cargar = False
    pgdb.commit()
    c = hacer_cliente()
    body = _imprimir_body(c, ["101"])
    assert body["sin_fecha"] == 0
    resp = c.post(FECHA_URL, json={"lote_id": body["lote_id"], "fecha_envio": MANANA.isoformat()})
    assert resp.status_code == 200 and resp.json()["asignadas"] == []
    assert _fechas(pgdb) == {} and _auditorias_fecha(pgdb) == []


def test_la_fecha_nunca_acepta_una_lista_de_envios_ni_un_dia_pasado(hacer_cliente, escenario, pgdb):
    c = hacer_cliente()
    body = _imprimir_body(c, ["101"])
    payload = {"lote_id": body["lote_id"], "fecha_envio": MANANA.isoformat()}
    assert c.post(FECHA_URL, json={**payload, "shipment_ids": ["102"]}).status_code == 422
    assert c.post(FECHA_URL, json={"shipment_ids": ["101"], "fecha_envio": MANANA.isoformat()}).status_code == 422
    # "Today" is the business day in Argentina, whatever the server's clock zone.
    ayer = (datetime.now(ZoneInfo(BUSINESS_TIMEZONE)).date() - timedelta(days=1)).isoformat()
    assert c.post(FECHA_URL, json={**payload, "fecha_envio": ayer}).status_code == 422
    assert _fechas(pgdb) == {"101": HOY} and _auditorias_fecha(pgdb) == []


def test_la_fecha_pide_el_lote_propio_vigente_y_el_permiso_de_imprimir(hacer_cliente, escenario, pgdb):
    from app.models.preparacion_impresion_lote import PreparacionImpresionLote as L

    lote_id = _imprimir_body(hacer_cliente(), ["101"])["lote_id"]
    payload = {"lote_id": lote_id, "fecha_envio": MANANA.isoformat()}
    assert hacer_cliente({"envios_flex.subir_etiquetas"}).post(FECHA_URL, json=payload).status_code == 403
    assert cliente(pgdb, TODOS, usuario_id=USUARIO_ID + 1).post(FECHA_URL, json=payload).status_code == 404
    desconocido = {**payload, "lote_id": "00000000-0000-0000-0000-000000000000"}
    assert hacer_cliente().post(FECHA_URL, json=desconocido).status_code == 404
    pgdb.query(L).update({"expira_at": AHORA - timedelta(minutes=1)})
    pgdb.commit()
    assert hacer_cliente().post(FECHA_URL, json=payload).status_code == 410
    assert _fechas(pgdb) == {"101": HOY} and _auditorias_fecha(pgdb) == []
