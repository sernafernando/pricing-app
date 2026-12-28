# ruff: noqa: F811 - the fixtures imported from the neighbour test module are taken as parameters
"""Preparación → Etiquetas ML: a copy of every printed label is kept some days (owner, 28/12: "si perdieron el paquete
perdieron la etiqueta, van pegados... lo que necesito es la etiqueta para poder volver a enviarlo"). Real Postgres;
invented data."""

import logging
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.mercadolibre_order_shipping import MercadoLibreOrderShipping
from app.models.ml_orders_ops import MlShipmentOps
from app.models.preparacion_etiqueta_copia import PreparacionEtiquetaCopia
from app.services.preparacion_etiquetas import copias
from app.workers.handlers import preparacion_copias
from tests.routers.test_preparacion_etiquetas_ml_impresiones_postgres import (
    _ML,
    FETCH,
    NO_CONTESTA,
    _drain,
    _en_ml,
    _impresiones,
    _imprimir,
    _reclamos,
)
from tests.routers.test_preparacion_etiquetas_ml_router_postgres import (  # noqa: F401 - fixtures
    CONFIG_URL,
    GET_SHIPMENT,
    NUEVA,
    URL,
    _por_id,
    _zpl,
    config,
    escenario,
    hacer_cliente,
    pedido,
    pgdb,
)

pytestmark = pytest.mark.postgres

COPIAS = f"{URL}/copias"
SOLO_PESTANA = {"preparacion.etiquetas_ml"}


def _etiqueta(shipment_id: str) -> str:
    """What ML gives for one shipment, with the structure of two real files (28/12) and invented data: a line break, the
    label, and a settings block of its own AFTER it. Plus accents and a NUL, to see that every byte stays."""
    qr = f'{{"id":"{shipment_id}","sender_id":1,"hash_code":null,"security_digit":null}}'
    return (
        "\n^XA\n^CI28\n^LH5,15\n^FX demo ^FS\n^FO20,10^GB760,45,45^FS\n^FO1,1^A0N,24,24^FB500,2,0,L^FH^FDJosé Ñandú, "
        f"Demo 123\x00^FS\n^FO10,10^GFA,8,8,1,00FF^FS\n^FO40,40^BY2,2,0^BQN,2,6^FDLA,{qr}^FS\n^XZ\n^XA^MCY^XZ"
    )


class _MLReal(_ML):
    async def __call__(self, ids):
        self.llamadas.append(list(ids))
        return {"ok": True, "zpl": "".join(_etiqueta(i) for i in ids)}


class _MLNoLaDa(_ML):
    async def __call__(self, ids):
        self.llamadas.append(list(ids))
        return {"ok": False, "error": "Shipment is not in a printable status", "code": "NOT_PRINTABLE_STATUS"}


def _guardadas(pgdb) -> dict[str, str]:
    pgdb.expire_all()
    return {c.shipment_id: c.zpl.decode() for c in pgdb.query(PreparacionEtiquetaCopia)}


def _estado(pgdb, shipment_id: int, status: str) -> None:
    pgdb.query(MlShipmentOps).filter_by(shipment_id=shipment_id).update({"status": status, "substatus": None})
    pgdb.commit()


@pytest.fixture()
def despachado(hacer_cliente, escenario, pgdb):
    """101 was printed and is already with the mensajería: ML does not give its label anymore."""
    _imprimir(hacer_cliente(), pedido(["101"]), _MLReal())
    _estado(pgdb, 101, "shipped")
    return "101"


# ── The copy ────────────────────────────────────────────────────────────────


def test_la_copia_es_byte_por_byte_lo_que_va_a_la_zebra(hacer_cliente, escenario, pgdb):
    resp, _ = _imprimir(hacer_cliente(), pedido(["103", "104"], tipo="colecta"), _MLReal())
    guardadas = _guardadas(pgdb)
    assert guardadas == {"103": _etiqueta("103"), "104": _etiqueta("104")}
    assert guardadas["103"] + guardadas["104"] == resp.json()["zpl"]


def test_volver_a_imprimir_renueva_la_copia(hacer_cliente, escenario, pgdb):
    c = hacer_cliente()
    _imprimir(c, pedido(["101"]), _MLReal())
    vieja = datetime.now(timezone.utc) - timedelta(days=5)
    pgdb.query(PreparacionEtiquetaCopia).update({"guardada_at": vieja})
    pgdb.commit()
    _imprimir(c, pedido(["101"], reimpresion=True), _ML())
    assert _guardadas(pgdb) == {"101": _etiqueta("101")}
    assert pgdb.query(PreparacionEtiquetaCopia).one().guardada_at > vieja + timedelta(days=4)


def test_si_no_se_puede_guardar_se_imprime_igual_y_el_log_no_lleva_datos_del_comprador(
    hacer_cliente, escenario, pgdb, caplog
):
    pgdb.execute(text("ALTER TABLE preparacion_etiqueta_copias ADD CONSTRAINT no CHECK (shipment_id <> '101')"))
    pgdb.commit()
    with caplog.at_level(logging.DEBUG):
        resp, _ = _imprimir(hacer_cliente(), pedido(["101"]), _MLReal())
    assert resp.status_code == 200 and resp.json()["impresos"] == ["101"] and resp.json()["zpl"] == _etiqueta("101")
    assert resp.json()["flex"]["nuevas"] == 1
    assert "no se pudo guardar la copia" in caplog.text and "101" in caplog.text
    assert "Demo 123" not in caplog.text and "xa^" not in caplog.text.lower()


def test_una_etiqueta_sin_numero_no_entra_en_la_copia_de_otro_envio(hacer_cliente, escenario, pgdb, caplog):
    """ML returns 103's label with a QR nobody can read: its buyer must not come out with 104's copy."""

    class _QrIlegible(_ML):
        async def __call__(self, ids):
            return {
                "ok": True,
                "zpl": "^XA^FDPersona Demo 103^FS^XZ" + _etiqueta("104") + "\n^XA^FDPersona Demo 9^FS^XZ\n",
            }

    with caplog.at_level(logging.WARNING):
        _imprimir(hacer_cliente(), pedido(["103", "104"], tipo="colecta"), _QrIlegible())
    assert _guardadas(pgdb) == {"104": _etiqueta("104")}
    assert "2 etiquetas sin número de envío" in caplog.text and "Persona Demo" not in caplog.text


OTRO = "Persona Demo 9"
A, B = _etiqueta("103"), _etiqueta("104")


@pytest.mark.parametrize(
    ("zpl", "copias_esperadas"),
    [
        # Another buyer's label whose number nobody can read, whatever it is drawn with.
        (f"{A}\n^XA^FO1,1^GFA,8,8,1,{OTRO}^FS^XZ{B}", {"103": A, "104": B}),
        (f"{A}\n^XA^FO1,1^FV{OTRO}^FS^XZ{B}", {"103": A, "104": B}),
        (f"{A}\n^XA^fo1,1^fd{OTRO}^fs^XZ{B}", {"103": A, "104": B}),
        (f"{A}\n^XA^XGR:{OTRO}.GRF,1,1^XZ{B}", {"103": A, "104": B}),
        (f"{A}\n^XA^FX{OTRO}^XZ{B}", {"103": A, "104": B}),
        (f"{A}\n~DGR:{OTRO}.GRF,8,1,00^XA^MCY^XZ{B}", {"103": A, "104": B}),
        # Cut before its ^XZ: at the end, and in the middle, where it runs into the next label.
        (f"{A}^XA^FO1,1^FD{OTRO}", {"103": A}),
        (f"{A}^XA^FO1,1^FD{OTRO}{_zpl('104')}", {"103": A}),
        (f"{A}^xa^FO1,1^FD{OTRO}^xz{_zpl('104')}", {"103": A}),
        (f"{A}^XA^FO1,1^FD{OTRO}{B}", {"103": A}),
        # Without its ^XA, and two numbers in one label.
        (f"{A}^FO1,1^FD{OTRO}^FS{_zpl('104')}", {"103": A}),
        (f"{A}{_zpl('104').replace('^XZ', '')}{_zpl('105')[3:]}", {"103": A}),
    ],
)
def test_ante_la_duda_no_hay_copia(zpl, copias_esperadas):
    separadas, dudosas = copias.separar(zpl)
    assert separadas == copias_esperadas
    assert dudosas == 1


def test_cada_copia_es_lo_que_ml_da_para_ese_envio_solo():
    """In a batch ML sends the labels one after the other, each with its settings block behind."""
    ids = ("103", "104", "105")
    lote = "".join(_etiqueta(i) for i in ids)
    assert copias.separar(lote) == ({i: _etiqueta(i) for i in ids}, 0)


def test_la_configuracion_y_los_graficos_propios_siguen_en_la_copia():
    inicio = "^XA^MCN^PR4,4^CI28^XZ"
    propia = "\n~DGR:LOGO.GRF,8,1,00\n" + _zpl("104")
    assert copias.separar(f"{inicio}{A}{propia}") == ({"103": inicio + A, "104": propia}, 0)


# ── Envíos Flex: the printer button of one shipment ─────────────────────────


def _de_envios_flex(c, ml, shipping_id="101"):
    with patch(FETCH, ml):
        return c.get(f"/api/etiquetas-envio/{shipping_id}/etiqueta")


@pytest.fixture()
def en_flex(hacer_cliente, escenario, pgdb):
    """101 is loaded in Envíos Flex, without a copy of its label yet."""
    _imprimir(hacer_cliente(), pedido(["101"]))
    pgdb.query(PreparacionEtiquetaCopia).delete()
    pgdb.commit()
    return hacer_cliente({"envios_flex.ver"})


def test_la_etiqueta_impresa_desde_envios_flex_tambien_deja_copia(en_flex, hacer_cliente, pgdb):
    r = _de_envios_flex(en_flex, _MLReal())
    assert r.json() == {"ok": True, "zpl": _etiqueta("101")}
    assert _guardadas(pgdb) == {"101": _etiqueta("101")}
    # Once dispatched it is found, downloaded and printed again from the labels tab, as any other copy.
    _estado(pgdb, 101, "shipped")
    c = hacer_cliente()
    assert set(_por_id(c.get(URL, params={"buscar": "101"}))) == {"101"}
    body = _imprimir(c, pedido(["101"], reimpresion=True))[0].json()
    assert (body["zpl"], body["copias"]) == (_etiqueta("101"), ["101"])


def test_envios_flex_entrega_la_etiqueta_aunque_no_se_pueda_guardar(en_flex, pgdb, caplog):
    pgdb.execute(text("ALTER TABLE preparacion_etiqueta_copias ADD CONSTRAINT no CHECK (shipment_id <> '101')"))
    pgdb.commit()
    with caplog.at_level(logging.DEBUG):
        r = _de_envios_flex(en_flex, _MLReal())
    assert r.json() == {"ok": True, "zpl": _etiqueta("101")}
    assert "no se pudo guardar la copia" in caplog.text and "Demo 123" not in caplog.text


@pytest.fixture()
def con_copia(en_flex, pgdb):
    """The same, with the copy its first print from Envíos Flex left."""
    _de_envios_flex(en_flex, _MLReal())
    return en_flex


def _sin_leer(pgdb):
    """ML notified a change of 101 that the drain has not read yet."""
    fila = pgdb.query(MlShipmentOps).filter_by(shipment_id=101).one()
    fila.notified_at = fila.last_synced_at + timedelta(seconds=1)
    pgdb.commit()


@contextmanager
def _sin_preguntarle_a_ml():
    """Any question to ML about how a shipment is fails the test."""

    async def nunca(*_, **__):
        raise AssertionError("asked ML how the shipment is")

    with patch("app.services.ml_orders_ingestion.shipment_refresh.fetch_shipments", nunca):
        yield


def _espejo_cancelado(pgdb):
    """The ERP mirror of the shipment, the state both screens show, says cancelled."""
    pgdb.add(MercadoLibreOrderShipping(comp_id=1, mlm_id=1, mlo_id=1, mlshippingid="101", mlstatus="cancelled"))
    pgdb.commit()


@pytest.mark.parametrize("estado", ["ready_to_ship", "pending", "shipped", "despachado sin leer"])
def test_envios_flex_reimprime_de_la_copia_sin_llamar_a_ml(con_copia, pgdb, estado):
    """Owner, 28/12: «para qué consumir una llamada si ya tenemos la copia?». Neither for the label nor for the state:
    with the drain working, our newest row decides. A dispatched one is final, even with an ML notice still unread."""
    vieja = datetime.now(timezone.utc) - timedelta(days=5)
    pgdb.query(PreparacionEtiquetaCopia).update({"guardada_at": vieja})
    _drain(pgdb)
    _estado(pgdb, 101, "shipped" if estado == "despachado sin leer" else estado)
    if estado == "despachado sin leer":
        _sin_leer(pgdb)
    ml = _ML()
    with _sin_preguntarle_a_ml():
        assert _de_envios_flex(con_copia, ml).json() == {"ok": True, "zpl": _etiqueta("101"), "copia": True}
    assert ml.llamadas == []
    assert pgdb.query(PreparacionEtiquetaCopia).one().guardada_at > vieja + timedelta(days=4)


@pytest.mark.parametrize("lo_sabe", ["nuestra fila", "el espejo del ERP"])
def test_envios_flex_nunca_imprime_un_cancelado(con_copia, pgdb, lo_sabe):
    _drain(pgdb)
    _estado(pgdb, 101, "cancelled") if lo_sabe == "nuestra fila" else _espejo_cancelado(pgdb)
    ml = _ML()
    with _sin_preguntarle_a_ml():
        r = _de_envios_flex(con_copia, ml)
        pgdb.query(PreparacionEtiquetaCopia).delete()
        pgdb.commit()
        assert _de_envios_flex(con_copia, ml).json() == r.json()
    assert r.json() == {"ok": False, "error": "El envío está cancelado: no se imprime su etiqueta", "code": "CANCELLED"}
    assert ml.llamadas == []


@pytest.mark.parametrize("caso", ["sin fila", "drain caido", "aviso sin leer"])
def test_envios_flex_con_datos_viejos_le_pregunta_el_estado_a_ml(con_copia, pgdb, caso):
    if caso == "sin fila":
        _drain(pgdb)
        pgdb.query(MlShipmentOps).filter_by(shipment_id=101).delete()
        pgdb.commit()
    elif caso == "drain caido":
        _drain(pgdb, timedelta(hours=2))
    else:
        _drain(pgdb)
        _sin_leer(pgdb)
    ml = _ML()
    with _en_ml(**{"101": {"status": "cancelled"}}):
        assert _de_envios_flex(con_copia, ml).json()["code"] == "CANCELLED"
    with _en_ml(**{"101": {"status": "shipped"}}):
        assert _de_envios_flex(con_copia, ml).json() == {"ok": True, "zpl": _etiqueta("101"), "copia": True}
    assert ml.llamadas == []
    # Nobody says how it is: the copy stays put, and ML decides by giving the label or not.
    with _en_ml(**{"101": NO_CONTESTA}):
        r = _de_envios_flex(con_copia, _MLNoLaDa()).json()
        assert (r["ok"], r["error"]) == (
            False,
            "No se pudo confirmar si el envío está cancelado; reintentá en unos minutos",
        )
        assert _de_envios_flex(con_copia, ml).json() == {"ok": True, "zpl": _zpl("101")}


def test_envios_flex_con_el_drain_caido_un_despachado_no_se_pregunta(con_copia, pgdb):
    _drain(pgdb, timedelta(hours=2))
    _estado(pgdb, 101, "delivered")
    with _sin_preguntarle_a_ml():
        assert _de_envios_flex(con_copia, _ML()).json()["copia"] is True


def test_envios_flex_sin_copia_no_pregunta_el_estado(en_flex, pgdb):
    with _sin_preguntarle_a_ml():
        assert _de_envios_flex(en_flex, _MLReal()).json() == {"ok": True, "zpl": _etiqueta("101")}


def test_envios_flex_sin_copia_y_todavia_no_lista(en_flex, pgdb, caplog):
    _drain(pgdb)
    _estado(pgdb, 101, "pending")
    with caplog.at_level(logging.WARNING):
        r = _de_envios_flex(en_flex, _MLNoLaDa()).json()
    assert r["error"] == "MercadoLibre todavía no da esta etiqueta: el envío no está listo para imprimir"
    assert "ML no dio la etiqueta de 101" in caplog.text and "NOT_PRINTABLE_STATUS" in caplog.text


def test_envios_flex_sin_copia_y_ml_no_la_da_lo_dice_claro(en_flex, pgdb):
    _estado(pgdb, 101, "shipped")
    r = _de_envios_flex(en_flex, _MLNoLaDa()).json()
    assert (r["ok"], r["code"]) == (False, "NOT_PRINTABLE_STATUS")
    assert r["error"] == "MercadoLibre ya no da esta etiqueta y no hay copia guardada"

    async def causa_nueva(ids):
        return {"ok": False, "error": "Some new reason", "code": "some_new_cause"}

    assert _de_envios_flex(en_flex, causa_nueva).json()["error"] == r["error"]

    async def saturado(ids):
        return {"ok": False, "error": "ML está saturado (demasiados pedidos)", "code": "ML_RATE_LIMITED"}

    # Not now is not never: that one keeps its own reason.
    assert _de_envios_flex(en_flex, saturado).json()["error"] == "ML está saturado (demasiados pedidos)"


def test_envios_flex_imprime_igual_si_no_puede_leer_las_copias(con_copia, pgdb, caplog):
    pgdb.execute(text("DROP TABLE preparacion_etiqueta_copias"))
    pgdb.commit()
    with caplog.at_level(logging.DEBUG):
        assert _de_envios_flex(con_copia, _MLReal()).json() == {"ok": True, "zpl": _etiqueta("101")}
    assert "no se pudo leer la copia" in caplog.text and "Demo 123" not in caplog.text


def test_envios_flex_pide_el_permiso_de_siempre(con_copia, hacer_cliente):
    r = _de_envios_flex(hacer_cliente(SOLO_PESTANA), _ML())
    assert r.status_code == 403 and "Demo 123" not in r.text


# ── Checkeo Colecta: Reimprimir in each row ─────────────────────────────────


def _de_colecta(c, ml, shipping_id="103"):
    with patch(FETCH, ml):
        return c.get(f"/api/etiquetas-colecta/{shipping_id}/etiqueta")


@pytest.fixture()
def en_colecta(hacer_cliente, escenario, pgdb):
    """103 is in a colecta, with the copy its print left."""
    _drain(pgdb)
    _imprimir(hacer_cliente(), pedido(["103"], tipo="colecta"), _MLReal())
    return hacer_cliente(SOLO_PESTANA)


def test_colecta_reimprime_como_envios_flex(en_colecta, pgdb):
    ml = _ML()
    with _sin_preguntarle_a_ml():
        assert _de_colecta(en_colecta, ml).json() == {"ok": True, "zpl": _etiqueta("103"), "copia": True}
    assert ml.llamadas == []
    pgdb.query(PreparacionEtiquetaCopia).delete()
    pgdb.commit()
    assert _de_colecta(en_colecta, _MLReal()).json() == {"ok": True, "zpl": _etiqueta("103")}
    assert _guardadas(pgdb) == {"103": _etiqueta("103")}
    _estado(pgdb, 103, "cancelled")
    assert _de_colecta(en_colecta, ml).json()["code"] == "CANCELLED"


def test_colecta_pide_el_permiso_de_etiquetas_ml_y_que_este_en_una_colecta(en_colecta, hacer_cliente):
    assert _de_colecta(en_colecta, _ML(), "104").status_code == 404
    r = _de_colecta(hacer_cliente({"envios_flex.ver", "envios_flex.subir_etiquetas"}), _ML())
    assert r.status_code == 403 and "Demo 123" not in r.text


# ── Descargar ───────────────────────────────────────────────────────────────


def test_descargar_una_o_varias_y_dice_cuales_no_tienen_copia(hacer_cliente, despachado, pgdb):
    _imprimir(hacer_cliente(), pedido(["103"], tipo="colecta"), _MLReal())
    r = hacer_cliente(SOLO_PESTANA).post(COPIAS, json={"shipment_ids": ["103", "105", "101", "103"]})
    assert r.status_code == 200, r.text
    assert r.json() == {
        "zpl": _etiqueta("103") + _etiqueta("101"),
        "encontradas": ["103", "101"],
        "sin_copia": ["105"],
        "canceladas": [],
        "sin_confirmar": [],
    }


@pytest.mark.parametrize("lo_sabe", ["nuestra fila", "el espejo del ERP", "ML, con el drain caido"])
def test_descargar_deja_afuera_los_cancelados_y_baja_el_resto(hacer_cliente, escenario, pgdb, lo_sabe):
    """Owner, 28/12: «dale, bloquealo». The same rule as Reimprimir."""
    c = hacer_cliente()
    _imprimir(c, pedido(["101"]), _MLReal())
    _imprimir(c, pedido(["103"], tipo="colecta"), _MLReal())
    en_ml = {}
    if lo_sabe == "nuestra fila":
        _estado(pgdb, 101, "cancelled")
    elif lo_sabe == "el espejo del ERP":
        _espejo_cancelado(pgdb)
    else:
        en_ml = {"101": {"status": "cancelled"}}
    with _en_ml(**en_ml):
        varias = c.post(COPIAS, json={"shipment_ids": ["101", "103"]}).json()
        una = c.post(COPIAS, json={"shipment_ids": ["101"]}).json()
    assert (varias["zpl"], varias["encontradas"]) == (_etiqueta("103"), ["103"])
    assert (varias["canceladas"], varias["sin_copia"]) == (["101"], [])
    assert (una["zpl"], una["encontradas"], una["canceladas"]) == ("", [], ["101"])


def test_descargar_sin_saber_si_esta_cancelado_no_la_baja(hacer_cliente, escenario, pgdb):
    c = hacer_cliente()
    _imprimir(c, pedido(["101"]), _MLReal())
    with _en_ml(**{"101": NO_CONTESTA}):
        body = c.post(COPIAS, json={"shipment_ids": ["101"]}).json()
    assert (body["zpl"], body["sin_confirmar"], body["sin_copia"]) == ("", ["101"], [])
    _drain(pgdb)
    with _sin_preguntarle_a_ml():
        assert c.post(COPIAS, json={"shipment_ids": ["101"]}).json()["zpl"] == _etiqueta("101")


def test_con_un_aviso_de_ml_sin_leer_se_pregunta_solo_por_ese(hacer_cliente, escenario, pgdb):
    """The drain works, but ML already notified a change of 101 we have not read: it may be the cancel."""
    _drain(pgdb)
    c = hacer_cliente()
    _imprimir(c, pedido(["101"]), _MLReal())
    _imprimir(c, pedido(["103"], tipo="colecta"), _MLReal())
    _sin_leer(pgdb)
    preguntados = []

    async def cancelado(shipment_id, **_):
        preguntados.append(int(shipment_id))
        return {"id": int(shipment_id), "status": "cancelled"}

    ml = _ML()
    with patch(GET_SHIPMENT, cancelado):
        bajadas = c.post(COPIAS, json={"shipment_ids": ["101", "103"]}).json()
        reimpresa = _imprimir(c, pedido(["101"], reimpresion=True), ml)[0].json()
    assert (bajadas["encontradas"], bajadas["canceladas"]) == (["103"], ["101"])
    assert reimpresa["errores"] == [{"shipment_id": "101", "error": "El envío está cancelado"}]
    assert (reimpresa["zpl"], ml.llamadas, preguntados) == ("", [], [101, 101])


def test_un_aviso_de_ml_ya_leido_no_pregunta_nada(hacer_cliente, escenario, pgdb):
    """Read at the same moment as the notice, or later, the row is fresh."""
    _drain(pgdb)
    c = hacer_cliente()
    _imprimir(c, pedido(["101"]), _MLReal())
    pgdb.execute(text("UPDATE ml_shipments_ops SET notified_at = last_synced_at WHERE shipment_id = 101"))
    pgdb.commit()
    with _sin_preguntarle_a_ml():
        assert c.post(COPIAS, json={"shipment_ids": ["101"]}).json()["encontradas"] == ["101"]


def test_descargar_no_baja_nada_si_no_se_pudo_ver_cuales_tienen_copia(hacer_cliente, escenario, pgdb):
    """Without that answer nobody checked whether the shipment is cancelled, so its label does not come out."""
    c = hacer_cliente()
    _imprimir(c, pedido(["101"]), _MLReal())
    with patch("app.services.preparacion_etiquetas.copias.con_copia", side_effect=SQLAlchemyError("db")):
        body = c.post(COPIAS, json={"shipment_ids": ["101"]}).json()
    assert (body["zpl"], body["encontradas"]) == ("", [])


def test_descargar_pide_el_mismo_permiso_que_imprimir(hacer_cliente, despachado):
    r = hacer_cliente({"envios_flex.subir_etiquetas"}).post(COPIAS, json={"shipment_ids": ["101"]})
    assert r.status_code == 403 and "Demo 123" not in r.text


# ── Reimprimir de la copia ──────────────────────────────────────────────────


def test_reimprimir_un_despachado_usa_la_copia_y_lo_dice(hacer_cliente, despachado, pgdb):
    resp, ml = _imprimir(
        hacer_cliente(), pedido(["101"], modo="individual", reimpresion=True, filtros={"buscar": "101"})
    )
    body = resp.json()
    assert _impresiones(pgdb)[-1].filtros == {"buscar": "101"}
    assert (body["zpl"], body["impresos"], body["copias"], body["errores"]) == (_etiqueta("101"), ["101"], ["101"], [])
    assert ml.llamadas == []
    assert _reclamos(pgdb)[-1] == ("101", True, "impreso")
    assert _impresiones(pgdb)[-1].impresos == ["101"]
    assert body["flex"] == {"nuevas": 0, "duplicadas": 1, "errores": 0}


def test_reimprimir_usa_la_copia_primero_y_solo_pide_a_ml_la_que_no_tiene(hacer_cliente, escenario, pgdb):
    """Both still ready to ship at ML, which would give their label again."""
    _drain(pgdb)
    c = hacer_cliente()
    _imprimir(c, pedido(["103", "104"], tipo="colecta"), _MLReal())
    ml = _ML()
    with _sin_preguntarle_a_ml():
        body = _imprimir(c, pedido(["104", "103"], tipo="colecta", reimpresion=True), ml)[0].json()
        assert ml.llamadas == []
        assert (body["zpl"], body["copias"]) == (_etiqueta("104") + "\n" + _etiqueta("103"), ["104", "103"])
        pgdb.query(PreparacionEtiquetaCopia).filter_by(shipment_id="104").delete()
        pgdb.commit()
        body, ml = _imprimir(c, pedido(["103", "104"], tipo="colecta", reimpresion=True), _MLReal())
    body = body.json()
    assert ml.llamadas == [["104"]]
    assert (body["copias"], sorted(body["impresos"]), body["errores"]) == (["103"], ["103", "104"], [])
    assert _etiqueta("103") in body["zpl"] and _etiqueta("104") in body["zpl"]


@pytest.mark.parametrize("lo_sabe", ["nuestra fila", "el espejo del ERP", "ML, con el drain caido"])
def test_reimprimir_nunca_saca_un_cancelado(hacer_cliente, escenario, pgdb, lo_sabe):
    c = hacer_cliente()
    _imprimir(c, pedido(["101"]), _MLReal())
    ml, en_ml = _ML(), {}
    if lo_sabe == "nuestra fila":
        _estado(pgdb, 101, "cancelled")
    elif lo_sabe == "el espejo del ERP":
        _espejo_cancelado(pgdb)
    else:
        en_ml = {"101": {"status": "cancelled"}}
    with _en_ml(**en_ml):
        body = _imprimir(c, pedido(["101"], reimpresion=True), ml)[0].json()
    assert (body["zpl"], body["copias"], body["impresos"], ml.llamadas) == ("", [], [], [])
    assert body["errores"] == [{"shipment_id": "101", "error": "El envío está cancelado"}]


def test_reimprimir_con_el_drain_caido_y_ml_mudo_no_saca_la_copia(hacer_cliente, escenario, pgdb):
    c = hacer_cliente()
    _imprimir(c, pedido(["101"]), _MLReal())
    with _en_ml(**{"101": NO_CONTESTA}):
        body = _imprimir(c, pedido(["101"], reimpresion=True), _MLNoLaDa())[0].json()
    assert (body["zpl"], body["copias"]) == ("", [])
    assert body["errores"] == [
        {"shipment_id": "101", "error": "No se pudo confirmar si el envío está cancelado; reintentá en unos minutos"}
    ]


def test_reimprimir_sin_copia_lo_dice(hacer_cliente, despachado, pgdb):
    pgdb.query(PreparacionEtiquetaCopia).delete()
    pgdb.commit()
    body = _imprimir(hacer_cliente(), pedido(["101"], reimpresion=True))[0].json()
    assert (body["zpl"], body["copias"]) == ("", [])
    assert body["errores"] == [
        {"shipment_id": "101", "error": "MercadoLibre ya no da esta etiqueta y no hay copia guardada"}
    ]


def test_reimprimir_sin_copia_una_todavia_no_lista_no_dice_que_ml_ya_no_la_da(hacer_cliente, escenario, pgdb):
    _estado(pgdb, 101, "pending")
    body = _imprimir(hacer_cliente(), pedido(["101"], reimpresion=True))[0].json()
    assert body["errores"] == [
        {
            "shipment_id": "101",
            "error": "MercadoLibre todavía no da esta etiqueta: el envío no está listo para imprimir",
        }
    ]


def test_si_falla_la_lectura_de_la_copia_no_queda_nada_reservado(hacer_cliente, despachado, pgdb):
    """A claim left open would refuse the next print of this shipment."""
    antes = _reclamos(pgdb)
    with patch("app.services.preparacion_etiquetas.copias.leer", side_effect=RuntimeError("db")):
        assert _imprimir(hacer_cliente(), pedido(["101"], reimpresion=True))[0].status_code == 500
    pgdb.rollback()
    assert _reclamos(pgdb) == antes


def test_un_envio_cancelado_no_se_reimprime_de_la_copia(hacer_cliente, despachado, pgdb):
    _estado(pgdb, 101, "cancelled")
    body = _imprimir(hacer_cliente(), pedido(["101"], reimpresion=True))[0].json()
    assert (body["zpl"], body["copias"]) == ("", [])
    assert body["errores"] == [{"shipment_id": "101", "error": "El envío está cancelado"}]


def test_sin_reimprimir_la_copia_no_se_usa(hacer_cliente, despachado):
    body = _imprimir(hacer_cliente(), pedido(["101"]))[0].json()
    assert (body["zpl"], body["copias"]) == ("", [])
    assert body["errores"] == [{"shipment_id": "101", "error": "El envío no está listo para imprimir"}]


def test_la_copia_tampoco_mezcla_tipos(hacer_cliente, despachado):
    resp, _ = _imprimir(hacer_cliente(), pedido(["101"], tipo="colecta", reimpresion=True))
    assert resp.status_code == 422 and "101 (flex)" in resp.text


# ── Buscar por número: a shipped parcel is not in the list ──────────────────


def test_un_despachado_se_encuentra_por_su_numero(hacer_cliente, despachado, pgdb):
    c = hacer_cliente()
    assert "101" not in _por_id(c.get(URL, params={"incluir_impresos": True}))
    # Several numbers, however they were pasted; 107 is an old row without a copy.
    envios = _por_id(c.get(URL, params={"buscar": "101, 103\n107 x"}))
    assert set(envios) == {"101", "103"}
    assert (envios["101"]["impreso"], envios["101"]["tipo"], envios["103"]["impreso"]) == (True, "flex", False)
    assert (envios["101"]["fuera"], envios["103"]["fuera"]) == ("despachado", None)
    # The number wins over the other filters, never over the shipping type.
    assert set(_por_id(c.get(URL, params={"buscar": "101", "tamano": "grande", "precio_min": 9}))) == {"101"}
    assert _por_id(c.get(URL, params={"buscar": "101", "tipo": "colecta"})) == {}
    assert _por_id(c.get(URL, params={"buscar": "x"})) == {}
    _estado(pgdb, 101, "cancelled")
    assert _por_id(c.get(URL, params={"buscar": "101"}))["101"]["fuera"] == "cancelado"


# ── Days to keep ────────────────────────────────────────────────────────────


def test_dias_de_la_copia_en_la_configuracion(hacer_cliente, config, pgdb):
    c = hacer_cliente()
    assert c.get(CONFIG_URL).json()["dias_copia"] == 7
    assert c.put(CONFIG_URL, json={**NUEVA, "dias_copia": 3}).json()["dias_copia"] == 3
    # A page opened before this version does not send it: it stays.
    assert c.put(CONFIG_URL, json=NUEVA).json()["dias_copia"] == 3
    for malo in (0, -1, 1.5, "", None, 99999999999):
        assert c.put(CONFIG_URL, json={**NUEVA, "dias_copia": malo}).status_code == 422, malo


def test_el_worker_borra_las_vencidas(config, pgdb, monkeypatch):
    ahora = datetime.now(timezone.utc)
    copias.guardar(pgdb, {"1": "a", "2": "b"})
    pgdb.flush()
    pgdb.query(PreparacionEtiquetaCopia).filter_by(shipment_id="1").update({"guardada_at": ahora - timedelta(days=4)})
    pgdb.commit()
    engine = pgdb.get_bind()

    @contextmanager
    def sesion():
        with Session(engine) as s, s.begin():
            yield s

    monkeypatch.setattr(preparacion_copias, "get_background_db", sesion)

    class Ctx:
        def stop_requested(self) -> bool:
            return False

    assert preparacion_copias.handler.run(Ctx()).detail == {"borradas": 0}
    config.dias_copia = 3
    pgdb.commit()
    assert preparacion_copias.handler.run(Ctx()).detail == {"borradas": 1}
    assert set(_guardadas(pgdb)) == {"2"}
