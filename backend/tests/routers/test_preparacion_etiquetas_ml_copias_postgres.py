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
from sqlalchemy.orm import Session

from app.models.ml_orders_ops import MlShipmentOps
from app.models.preparacion_etiqueta_copia import PreparacionEtiquetaCopia
from app.services.preparacion_etiquetas import copias
from app.workers.handlers import preparacion_copias
from tests.routers.test_preparacion_etiquetas_ml_impresiones_postgres import (
    _ML,
    FETCH,
    NO_CONTESTA,
    _en_ml,
    _impresiones,
    _imprimir,
    _reclamos,
)
from tests.routers.test_preparacion_etiquetas_ml_router_postgres import (  # noqa: F401 - fixtures
    CONFIG_URL,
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
    """A label with what a real one may bring: a settings block of its own first, accents, CRLF, a NUL."""
    return f"^XA^MCY^XZ\r\n^XA^CI28^FO1,1^FDJosé Ñandú, Demo 123\x00^FS{_zpl(shipment_id)[3:]}"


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
    _imprimir(c, pedido(["101"]))
    vieja = datetime.now(timezone.utc) - timedelta(days=5)
    pgdb.query(PreparacionEtiquetaCopia).update({"guardada_at": vieja})
    pgdb.commit()
    _imprimir(c, pedido(["101"], reimpresion=True), _MLReal())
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
                "zpl": "^XA^FDPersona Demo 103^FS^XZ\n" + _etiqueta("104") + "^XA^FDPersona Demo 9^FS^XZ\n",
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
        (f"{A}^XA^FO1,1^GFA,8,8,1,{OTRO}^FS^XZ\n{B}", {"103": A, "104": B}),
        (f"{A}^XA^FO1,1^FV{OTRO}^FS^XZ\n{B}", {"103": A, "104": B}),
        (f"{A}^XA^fo1,1^fd{OTRO}^fs^XZ\n{B}", {"103": A, "104": B}),
        (f"{A}^XA^XGR:{OTRO}.GRF,1,1^XZ\n{B}", {"103": A, "104": B}),
        (f"{A}^XA^FX{OTRO}^XZ\n{B}", {"103": A, "104": B}),
        (f"{A}~DGR:{OTRO}.GRF,8,1,00^XA^MCY^XZ\n{B}", {"103": A, "104": B}),
        # Cut before its ^XZ: at the end, and in the middle, where it runs into the next label.
        (f"{A}^XA^FO1,1^FD{OTRO}", {"103": A}),
        (f"{A}^XA^FO1,1^FD{OTRO}{_zpl('104')}", {"103": A}),
        (f"{A}^xa^FO1,1^FD{OTRO}^xz{_zpl('104')}", {"103": A}),
        # It runs into the settings before the next label: only those are lost.
        (f"{A}^XA^FO1,1^FD{OTRO}{B}", {"103": A, "104": B.split("^XZ\r\n", 1)[1]}),
        # Without its ^XA, and two numbers in one label.
        (f"{A}^FO1,1^FD{OTRO}^FS{_zpl('104')}", {"103": A}),
        (f"{A}{_zpl('104').replace('^XZ', '')}{_zpl('105')[3:]}", {"103": A}),
    ],
)
def test_ante_la_duda_no_hay_copia(zpl, copias_esperadas):
    separadas, dudosas = copias.separar(zpl)
    assert separadas == copias_esperadas
    assert dudosas == 1


def test_la_configuracion_y_los_graficos_propios_siguen_en_la_copia():
    propia = "~DGR:LOGO.GRF,8,1,00\n" + _zpl("104")
    cierre = "^XA^MCN^PR4,4^CI28^XZ\n"
    assert copias.separar(f"{A}{propia}{cierre}") == ({"103": A, "104": propia + cierre}, 0)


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


def test_si_ml_no_la_da_envios_flex_no_toca_la_copia(en_flex, pgdb):
    _de_envios_flex(en_flex, _MLReal())
    r = _de_envios_flex(en_flex, _MLNoLaDa())
    assert (r.json()["ok"], r.json()["code"]) == (False, "NOT_PRINTABLE_STATUS")
    assert _guardadas(pgdb) == {"101": _etiqueta("101")}


# ── Descargar ───────────────────────────────────────────────────────────────


def test_descargar_una_o_varias_y_dice_cuales_no_tienen_copia(hacer_cliente, despachado, pgdb):
    _imprimir(hacer_cliente(), pedido(["103"], tipo="colecta"), _MLReal())
    r = hacer_cliente(SOLO_PESTANA).post(COPIAS, json={"shipment_ids": ["103", "105", "101", "103"]})
    assert r.status_code == 200, r.text
    assert r.json() == {
        "zpl": _etiqueta("103") + _etiqueta("101"),
        "encontradas": ["103", "101"],
        "sin_copia": ["105"],
    }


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


def test_si_ml_la_niega_al_reimprimir_usa_la_copia(hacer_cliente, escenario, pgdb):
    """Our row still says ready to ship, and ML does not give the label anymore."""
    c = hacer_cliente()
    _imprimir(c, pedido(["101"]), _MLReal())
    resp, ml = _imprimir(c, pedido(["101"], reimpresion=True), _MLNoLaDa())
    body = resp.json()
    assert ml.llamadas == [["101"]]
    assert (body["zpl"], body["copias"], body["errores"]) == (_etiqueta("101"), ["101"], [])


def test_un_cancelado_que_solo_sabe_ml_no_se_reimprime_de_la_copia(hacer_cliente, escenario, pgdb):
    """Our row still says ready to ship: ML says cancelled, or it does not answer and refuses the label."""
    c = hacer_cliente()
    _imprimir(c, pedido(["101"]), _MLReal())
    with _en_ml(**{"101": NO_CONTESTA}):
        body = _imprimir(c, pedido(["101"], reimpresion=True), _MLNoLaDa())[0].json()
    assert (body["zpl"], body["copias"], body["impresos"]) == ("", [], [])
    assert body["errores"] == [
        {
            "shipment_id": "101",
            "error": "MercadoLibre no dio la etiqueta y no se pudo confirmar si el envío está cancelado; reintentá",
        }
    ]
    with _en_ml(**{"101": {"status": "cancelled"}}):
        body = _imprimir(c, pedido(["101"], reimpresion=True), _MLNoLaDa())[0].json()
    assert (body["zpl"], body["copias"]) == ("", [])
    assert body["errores"] == [{"shipment_id": "101", "error": "El envío está cancelado"}]


def test_si_ml_la_da_no_usa_la_copia(hacer_cliente, escenario):
    c = hacer_cliente()
    _imprimir(c, pedido(["101"]), _MLReal())
    resp, _ = _imprimir(c, pedido(["101"], reimpresion=True))
    assert (resp.json()["zpl"], resp.json()["copias"]) == (_zpl("101"), [])


def test_reimprimir_sin_copia_lo_dice(hacer_cliente, despachado, pgdb):
    pgdb.query(PreparacionEtiquetaCopia).delete()
    pgdb.commit()
    body = _imprimir(hacer_cliente(), pedido(["101"], reimpresion=True))[0].json()
    assert (body["zpl"], body["copias"]) == ("", [])
    assert body["errores"] == [
        {"shipment_id": "101", "error": "MercadoLibre ya no da esta etiqueta y no hay copia guardada"}
    ]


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
