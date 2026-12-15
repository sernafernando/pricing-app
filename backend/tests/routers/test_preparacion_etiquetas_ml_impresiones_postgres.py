# ruff: noqa: F811 - the fixtures imported from the neighbour test module are taken as parameters
"""Preparación → Etiquetas ML: one shipping type per print (S4), no accidental duplicate label (S2) and the print log
(S3), on a real Postgres: the partial unique index of `preparacion_impresion_envios` is the guard under test."""

import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.orm import Session

from app.core.constants import BUSINESS_TIMEZONE
from app.models.ml_orders_ops import MlShipmentOps
from app.models.preparacion_impresion import PreparacionImpresion, PreparacionImpresionEnvio
from app.models.preparacion_impresion_lote import PreparacionImpresionLote
from app.models.usuario import Usuario
from app.services.preparacion_etiquetas import impresiones
from tests.routers._etiquetas_ml_pg import USUARIO_ID, cliente
from tests.routers.test_preparacion_etiquetas_ml_router_postgres import (  # noqa: F401 - fixtures
    TODOS,
    URL,
    _envio,
    _fetch_ok,
    config,
    escenario,
    hacer_cliente,
    pedido,
    pgdb,
)

pytestmark = pytest.mark.postgres

IMPRIMIR = f"{URL}/imprimir"
HISTORIAL = f"{URL}/impresiones"
YA_IMPRESA = "Ya impresa: para volver a imprimirla usá Reimprimir"
FETCH = "app.services.ml_webhook_service.fetch_shipment_labels_zpl"


class _ML:
    """ML stand-in that records every call and answers the asked labels (all, or only `devuelve`)."""

    def __init__(self, devuelve=None, falla=False):
        self.llamadas = []
        self.devuelve = devuelve
        self.falla = falla

    async def __call__(self, ids):
        self.llamadas.append(list(ids))
        if self.falla:
            raise RuntimeError("ML se cayó")
        return await _fetch_ok([i for i in ids if self.devuelve is None or i in self.devuelve])


def _imprimir(c, body, ml=None):
    ml = ml or _ML()
    with patch(FETCH, ml):
        resp = c.post(IMPRIMIR, json=body)
    return resp, ml


def _reclamos(pgdb):
    pgdb.expire_all()
    filas = pgdb.query(PreparacionImpresionEnvio).order_by(PreparacionImpresionEnvio.id)
    return [(f.shipment_id, f.reimpresion, f.estado) for f in filas]


def _impresiones(pgdb):
    pgdb.expire_all()
    return pgdb.query(PreparacionImpresion).order_by(PreparacionImpresion.created_at).all()


# ── S4: one shipping type per print ─────────────────────────────────────────


@pytest.mark.parametrize(
    "body",
    [
        {"shipment_ids": ["101"], "modo": "seleccion"},  # "Todos": no type
        {"shipment_ids": ["101"], "modo": "seleccion", "tipo": "todos"},
        {"shipment_ids": ["101"], "tipo": "flex"},  # no mode
        {"shipment_ids": ["101"], "tipo": "flex", "modo": "otro"},
    ],
)
def test_sin_un_tipo_o_modo_valido_es_422_y_no_imprime(hacer_cliente, escenario, pgdb, body):
    resp, ml = _imprimir(hacer_cliente(), body)
    assert resp.status_code == 422
    assert ml.llamadas == [] and _impresiones(pgdb) == [] and _reclamos(pgdb) == []


def test_tipos_mezclados_es_422_sin_imprimir_ni_registrar(hacer_cliente, escenario, pgdb):
    resp, ml = _imprimir(hacer_cliente(), pedido(["101", "102", "103"]))
    assert resp.status_code == 422
    detalle = resp.json()["detail"]
    assert detalle.startswith("No se pueden mezclar tipos de envío:")
    assert "102 (turbo)" in detalle and "103 (colecta)" in detalle and "101" not in detalle
    assert ml.llamadas == [] and _impresiones(pgdb) == [] and _reclamos(pgdb) == []
    assert pgdb.query(PreparacionImpresionLote).count() == 0


def test_un_envio_de_otro_tipo_que_el_pedido_es_422(hacer_cliente, escenario, pgdb):
    resp, ml = _imprimir(hacer_cliente(), pedido(["103"], tipo="flex"))
    assert resp.status_code == 422 and ml.llamadas == []


def test_un_solo_tipo_imprime(hacer_cliente, escenario, pgdb):
    resp, ml = _imprimir(hacer_cliente(), pedido(["103", "104"], tipo="colecta"))
    assert resp.status_code == 200, resp.text
    assert resp.json()["impresos"] == ["103", "104"] and ml.llamadas == [["103", "104"]]
    assert resp.json()["ya_impresos"] == []


# ── S2: a printed label never prints again by accident ──────────────────────


def test_la_segunda_impresion_del_mismo_envio_se_rechaza(hacer_cliente, escenario, pgdb):
    c = hacer_cliente()
    primera, _ = _imprimir(c, pedido(["101"]))
    assert primera.json()["impresos"] == ["101"]
    # ML's substatus is still ready_to_print (the ingestion sync has not run): our own claim refuses it.
    segunda, ml = _imprimir(c, pedido(["101"]))
    assert segunda.status_code == 200, segunda.text
    body = segunda.json()
    assert ml.llamadas == []
    assert (body["zpl"], body["impresos"], body["ya_impresos"]) == ("", [], ["101"])
    assert body["errores"] == [{"shipment_id": "101", "error": YA_IMPRESA}]
    assert body["lote_id"] is None
    assert _reclamos(pgdb) == [("101", False, "impreso")]
    # The refused attempt is logged too: who tried to print what (S3), with nothing printed.
    assert [i.impresos for i in _impresiones(pgdb)] == [["101"], []]


def test_otro_usuario_tampoco_la_vuelve_a_imprimir(hacer_cliente, escenario, pgdb):
    _imprimir(hacer_cliente(), pedido(["101"]))
    otro = cliente(pgdb, TODOS, usuario_id=USUARIO_ID + 1)
    resp, ml = _imprimir(otro, pedido(["101"], modo="lote"))
    assert resp.json()["ya_impresos"] == ["101"] and ml.llamadas == []


def test_impresa_en_ml_se_rechaza_salvo_reimpresion(hacer_cliente, escenario, pgdb):
    c = hacer_cliente()
    resp, ml = _imprimir(c, pedido(["105"]))
    assert resp.json()["ya_impresos"] == ["105"] and resp.json()["impresos"] == [] and ml.llamadas == []
    assert _reclamos(pgdb) == []

    for _ in range(2):  # a reprint is never restricted
        resp, ml = _imprimir(c, pedido(["105"], modo="individual", reimpresion=True))
        assert resp.json()["impresos"] == ["105"] and resp.json()["ya_impresos"] == [] and ml.llamadas == [["105"]]
    assert _reclamos(pgdb) == [("105", True, "impreso"), ("105", True, "impreso")]
    assert [i.reimpresion for i in _impresiones(pgdb)] == [False, True, True]


def test_reimprimir_lo_que_imprimimos_no_libera_el_reclamo_original(hacer_cliente, escenario, pgdb):
    c = hacer_cliente()
    _imprimir(c, pedido(["101"]))
    resp, _ = _imprimir(c, pedido(["101"], reimpresion=True))
    assert resp.json()["impresos"] == ["101"]
    assert _reclamos(pgdb) == [("101", False, "impreso"), ("101", True, "impreso")]
    assert _imprimir(c, pedido(["101"]))[0].json()["ya_impresos"] == ["101"]


def test_si_ml_falla_se_libera_el_reclamo(hacer_cliente, escenario, pgdb):
    c = hacer_cliente()
    resp, ml = _imprimir(c, pedido(["101"]), _ML(falla=True))
    assert resp.status_code == 500 and ml.llamadas == [["101"]]
    assert _reclamos(pgdb) == []
    otra, _ = _imprimir(c, pedido(["101"]))
    assert otra.json()["impresos"] == ["101"] and otra.json()["ya_impresos"] == []
    assert _reclamos(pgdb) == [("101", False, "impreso")]


def test_ml_rechaza_y_el_envio_queda_reclamable(hacer_cliente, escenario, pgdb):
    async def rechaza(ids):
        return {"ok": False, "error": "no imprimible"}

    c = hacer_cliente()
    with patch(FETCH, rechaza):
        assert c.post(IMPRIMIR, json=pedido(["101"])).json()["impresos"] == []
    assert _reclamos(pgdb) == []
    assert _imprimir(c, pedido(["101"]))[0].json()["impresos"] == ["101"]


def test_las_que_ml_no_devolvio_quedan_reclamables(hacer_cliente, escenario, pgdb):
    c = hacer_cliente()
    resp, _ = _imprimir(c, pedido(["103", "104"], tipo="colecta"), _ML(devuelve={"103"}))
    assert resp.json()["impresos"] == ["103"]
    assert _reclamos(pgdb) == [("103", False, "impreso")]
    assert _impresiones(pgdb)[0].impresos == ["103"]
    otra, _ = _imprimir(c, pedido(["104"], tipo="colecta"))
    assert otra.json()["impresos"] == ["104"]


def _reclamo_previo(pgdb, shipment_id, estado, hace):
    impresion = PreparacionImpresion(
        id=uuid.uuid4(), usuario_id=USUARIO_ID, modo="seleccion", tipo="flex", filtros={}, shipment_ids=[shipment_id]
    )
    pgdb.add(impresion)
    pgdb.flush()
    pgdb.add(
        PreparacionImpresionEnvio(
            impresion_id=impresion.id,
            shipment_id=shipment_id,
            reimpresion=False,
            estado=estado,
            claimed_at=datetime.now(timezone.utc) - hace,
        )
    )
    pgdb.commit()
    return impresion.id


def test_un_reclamo_pendiente_vencido_se_retoma(hacer_cliente, escenario, pgdb):
    """A request that died mid-download left a `pendiente` claim: after the stale window it can be printed."""
    viejo = _reclamo_previo(pgdb, "101", "pendiente", impresiones.RECLAMO_VENCIDO + timedelta(seconds=30))
    resp, ml = _imprimir(hacer_cliente(), pedido(["101"]))
    assert resp.json()["impresos"] == ["101"] and ml.llamadas == [["101"]]
    pgdb.expire_all()
    [fila] = pgdb.query(PreparacionImpresionEnvio).all()
    assert (fila.estado, str(fila.impresion_id)) == ("impreso", resp.json()["impresion_id"])
    assert fila.impresion_id != viejo


@pytest.mark.parametrize(
    ("estado", "hace"),
    [("pendiente", timedelta(seconds=5)), ("impreso", timedelta(days=3))],
    ids=["pendiente-vivo", "impreso"],
)
def test_un_reclamo_vivo_o_impreso_no_se_retoma(hacer_cliente, escenario, pgdb, estado, hace):
    _reclamo_previo(pgdb, "101", estado, hace)
    resp, ml = _imprimir(hacer_cliente(), pedido(["101"]))
    assert resp.json()["ya_impresos"] == ["101"] and ml.llamadas == []
    assert _reclamos(pgdb) == [("101", False, estado)]


def test_dos_reclamos_simultaneos_del_mismo_envio_solo_uno_gana(pgdb):
    """Two connections claim shipment 101 at the same time: the second blocks on the partial unique index until the
    first commits, then gets nothing. A read-then-write check would let both through."""
    engine = pgdb.get_bind()
    reclamado = threading.Event()
    resultados: dict[str, list[str]] = {}
    fallas: list[BaseException] = []

    def primero():
        try:
            with Session(bind=engine) as s:
                resultados["primero"] = impresiones.reclamar(s, uuid.uuid4(), ["101"], reimpresion=False)
                reclamado.set()
                time.sleep(0.5)  # the second one is waiting on our uncommitted row
                s.commit()
        except BaseException as e:  # noqa: BLE001 - reported below
            fallas.append(e)
            reclamado.set()

    def segundo():
        try:
            reclamado.wait(5)
            with Session(bind=engine) as s:
                resultados["segundo"] = impresiones.reclamar(s, uuid.uuid4(), ["101", "102"], reimpresion=False)
                s.commit()
        except BaseException as e:  # noqa: BLE001 - reported below
            fallas.append(e)

    hilos = [threading.Thread(target=primero), threading.Thread(target=segundo)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join(10)
    assert fallas == []
    assert resultados == {"primero": ["101"], "segundo": ["102"]}
    pgdb.expire_all()
    assert pgdb.query(PreparacionImpresionEnvio).filter_by(shipment_id="101").count() == 1


def test_la_lista_oculta_lo_recien_impreso_antes_del_sync(hacer_cliente, escenario, pgdb):
    c = hacer_cliente()
    _imprimir(c, pedido(["101"]))
    assert pgdb.get(MlShipmentOps, 101).substatus == "ready_to_print"  # ML's sync has not caught up
    pendientes = {e["shipment_id"] for e in c.get(URL).json()}
    assert "101" not in pendientes and "102" in pendientes
    todos = {e["shipment_id"]: e["impreso"] for e in c.get(URL, params={"incluir_impresos": True}).json()}
    assert todos["101"] is True and todos["102"] is False


# ── S3: the print log ───────────────────────────────────────────────────────

FILTROS = {
    "tipo": "flex",
    "tamano": "chico",
    "zona": "caba",
    "precio_min": "1000",
    "preset": {"id": 10, "nombre": "Moto Sur chicos"},
}


@pytest.fixture()
def usuarios(pgdb):
    pgdb.add_all([Usuario(id=USUARIO_ID, nombre="Ana Operadora"), Usuario(id=USUARIO_ID + 1, nombre="Beto Depósito")])
    pgdb.commit()


def test_el_log_guarda_quien_cuando_modo_tipo_filtros_fecha_y_envios(hacer_cliente, escenario, usuarios, pgdb):
    manana = datetime.now(ZoneInfo(BUSINESS_TIMEZONE)).date() + timedelta(days=1)
    body = pedido(["101", "106"], modo="lote", filtros=FILTROS, fecha_envio=manana.isoformat())
    c = hacer_cliente()
    resp, _ = _imprimir(c, body)
    assert resp.status_code == 200, resp.text
    impresion_id = resp.json()["impresion_id"]

    detalle = c.get(f"{HISTORIAL}/{impresion_id}")
    assert detalle.status_code == 200, detalle.text
    d = detalle.json()
    assert d["id"] == impresion_id
    assert d["usuario"] == {"id": USUARIO_ID, "nombre": "Ana Operadora"}
    assert (d["modo"], d["reimpresion"], d["tipo"]) == ("lote", False, "flex")
    assert d["filtros"] == FILTROS and d["fecha_envio"] == manana.isoformat()
    assert (d["cantidad"], d["pedidos"]) == (1, 2)
    assert d["envios"] == [
        {"shipment_id": "101", "impreso": True, "reimpresion": False},
        {"shipment_id": "106", "impreso": False, "reimpresion": False},
    ]
    creado = datetime.fromisoformat(d["created_at"])
    assert abs(creado - datetime.now(timezone.utc)) < timedelta(minutes=1)


def test_el_historial_filtra_por_usuario_y_fecha_del_mas_nuevo_al_mas_viejo(hacer_cliente, escenario, usuarios, pgdb):
    ana = hacer_cliente()
    beto = cliente(pgdb, TODOS, usuario_id=USUARIO_ID + 1)
    primera = _imprimir(ana, pedido(["101"]))[0].json()["impresion_id"]
    segunda = _imprimir(beto, pedido(["102"], tipo="turbo", reimpresion=True))[0].json()["impresion_id"]
    tercera = _imprimir(ana, pedido(["103"], tipo="colecta", modo="individual"))[0].json()["impresion_id"]
    # The first one was yesterday in Argentina.
    hoy = datetime.now(ZoneInfo(BUSINESS_TIMEZONE)).date()
    pgdb.query(PreparacionImpresion).filter(PreparacionImpresion.id == uuid.UUID(primera)).update(
        {"created_at": datetime.now(timezone.utc) - timedelta(days=1)}
    )
    pgdb.commit()

    todas = ana.get(HISTORIAL)
    assert todas.status_code == 200, todas.text
    assert [i["id"] for i in todas.json()] == [tercera, segunda, primera]
    item = todas.json()[1]
    assert item["usuario"] == {"id": USUARIO_ID + 1, "nombre": "Beto Depósito"}
    assert (item["tipo"], item["reimpresion"], item["cantidad"], item["pedidos"]) == ("turbo", True, 1, 1)
    assert "envios" not in item

    def ids(**params):
        return [i["id"] for i in ana.get(HISTORIAL, params=params).json()]

    assert ids(usuario_id=USUARIO_ID) == [tercera, primera]
    assert ids(usuario_id=USUARIO_ID + 1) == [segunda]
    assert ids(desde=hoy.isoformat()) == [tercera, segunda]
    assert ids(hasta=(hoy - timedelta(days=1)).isoformat()) == [primera]
    assert ids(desde=hoy.isoformat(), hasta=hoy.isoformat(), usuario_id=USUARIO_ID) == [tercera]
    assert ids(limit=1) == [tercera]
    assert ana.get(HISTORIAL, params={"limit": 0}).status_code == 422


def test_detalle_inexistente_es_404(hacer_cliente, escenario):
    c = hacer_cliente()
    assert c.get(f"{HISTORIAL}/{uuid.uuid4()}").status_code == 404
    assert c.get(f"{HISTORIAL}/no-es-un-id").status_code == 422


def test_el_historial_pide_el_permiso_de_la_pestana(hacer_cliente, escenario, pgdb):
    impresion_id = _imprimir(hacer_cliente(), pedido(["101"]))[0].json()["impresion_id"]
    sin = hacer_cliente(permisos={"envios_flex.subir_etiquetas"})
    assert sin.get(HISTORIAL).status_code == 403
    assert sin.get(f"{HISTORIAL}/{impresion_id}").status_code == 403


def test_filtros_demasiado_grandes_es_422(hacer_cliente, escenario, pgdb):
    resp, ml = _imprimir(hacer_cliente(), pedido(["101"], filtros={"x": "a" * 5000}))
    assert resp.status_code == 422 and ml.llamadas == [] and _impresiones(pgdb) == []
