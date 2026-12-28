# ruff: noqa: F811 - the fixtures imported from the neighbour test module are taken as parameters
"""Preparación → Etiquetas ML: one shipping type per print (S4), no accidental duplicate label (S2) and the print log
(S3), on a real Postgres: the partial unique index of `preparacion_impresion_envios` is the guard under test."""

import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from zoneinfo import ZoneInfo

import anyio
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.constants import BUSINESS_TIMEZONE
from app.core.database import get_db
from app.main import app
from app.models.ml_orders_ops import MlOpsSyncCursor, MlShipmentOps
from app.models.preparacion_impresion import PreparacionImpresion, PreparacionImpresionEnvio
from app.models.preparacion_impresion_lote import PreparacionImpresionLote
from app.models.usuario import Usuario
from app.services.preparacion_etiquetas import impresiones
from app.services.ml_webhook_client import MLRateLimited
from app.services.preparacion_etiquetas.envios import PERDIDA
from tests.routers._etiquetas_ml_pg import USUARIO_ID, cliente
from tests.routers.test_preparacion_etiquetas_ml_router_postgres import (  # noqa: F401 - fixtures
    GET_SHIPMENT,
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


# One shipment per ML call: a print of several shipments makes several calls, with a heartbeat before each.
def _uno_por_llamada():
    return patch("app.services.preparacion_etiquetas.envios.LOTE_ML", 1)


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
    # The app's HTTPException envelope (app.core.exceptions.http_exception_handler): {"error": {"code", "message"}}.
    error = resp.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    detalle = error["message"]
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

    for a_ml in ([["105"]], []):  # a reprint is never restricted; the second one comes out of the copy
        resp, ml = _imprimir(c, pedido(["105"], modo="individual", reimpresion=True))
        assert resp.json()["impresos"] == ["105"] and resp.json()["ya_impresos"] == [] and ml.llamadas == a_ml
    assert _reclamos(pgdb) == [("105", True, "impreso"), ("105", True, "impreso")]
    assert [i.reimpresion for i in _impresiones(pgdb)] == [False, True, True]


# ── 16/12: printed from ML while our stored copy still said ready_to_print ──

YA_IMPRESA_ML = "Ya impresa desde ML: para volver a imprimirla usá Reimprimir"


NO_CONTESTA = None


def _en_ml(**por_id):
    """ML's live answer to GET /shipments/{id}: these ids with this state (`NO_CONTESTA`: ML does not answer), the
    rest as pending."""

    async def get_shipment(shipment_id, **_):
        envio = por_id.get(str(shipment_id), {"substatus": "ready_to_print"})
        if envio is NO_CONTESTA:
            return None
        return {
            "id": int(shipment_id),
            "order_id": int(shipment_id) * 10,
            "status": "ready_to_ship",
            "logistic_type": "self_service",
            "date_created": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
            "last_updated": datetime.now(timezone.utc).isoformat(),
            "shipping_option": {"shipping_method_id": 73328},
            **envio,
        }

    return patch(GET_SHIPMENT, get_shipment)


IMPRESA_EN_ML = {"substatus": "printed", "date_first_printed": "2026-12-16T07:09:20.567-04:00"}


def test_impresa_desde_ml_con_nuestra_copia_vieja_no_se_vuelve_a_imprimir(hacer_cliente, escenario, pgdb):
    c = hacer_cliente()
    with _en_ml(**{"103": IMPRESA_EN_ML}):
        resp, ml = _imprimir(c, pedido(["103", "104"], tipo="colecta"))
        body = resp.json()
        assert resp.status_code == 200, resp.text
        assert body["impresos"] == ["104"] and ml.llamadas == [["104"]]
        assert body["ya_impresos"] == ["103"]
        assert body["errores"] == [{"shipment_id": "103", "error": YA_IMPRESA_ML}]
        assert _reclamos(pgdb) == [("104", False, "impreso")]

        # Reprinting stays an explicit option.
        resp, ml = _imprimir(c, pedido(["103"], tipo="colecta", modo="individual", reimpresion=True))
        assert resp.json()["impresos"] == ["103"] and ml.llamadas == [["103"]]


def test_la_que_imprimimos_nosotros_sigue_diciendo_ya_impresa_aunque_ml_la_marque_impresa(
    hacer_cliente, escenario, pgdb
):
    c = hacer_cliente()
    _imprimir(c, pedido(["101"]))
    # Our download made ML mark it printed: retrying without Reimprimir is refused as ours, not "desde ML".
    with _en_ml(**{"101": IMPRESA_EN_ML}):
        resp, ml = _imprimir(c, pedido(["101"]))
    assert resp.json()["errores"] == [{"shipment_id": "101", "error": YA_IMPRESA}] and ml.llamadas == []


SIN_CONFIRMAR = "No se pudo confirmar con ML si ya está impresa; reintentá"


def test_si_ml_no_contesta_no_se_imprime_y_se_puede_reintentar_o_reimprimir(hacer_cliente, escenario, pgdb):
    c = hacer_cliente()
    with _en_ml(**{"103": NO_CONTESTA}):
        resp, ml = _imprimir(c, pedido(["103", "104"], tipo="colecta"))
    body = resp.json()
    assert resp.status_code == 200, resp.text
    assert body["impresos"] == ["104"] and ml.llamadas == [["104"]]
    assert body["errores"] == [{"shipment_id": "103", "error": SIN_CONFIRMAR}]
    assert _reclamos(pgdb) == [("104", False, "impreso")]

    # Retrying once ML answers prints it; an explicit reprint does not need ML's answer.
    resp, ml = _imprimir(c, pedido(["103"], tipo="colecta"))
    assert resp.json()["impresos"] == ["103"]
    with _en_ml(**{"104": NO_CONTESTA}):
        resp, ml = _imprimir(c, pedido(["104"], tipo="colecta", modo="individual", reimpresion=True))
    assert resp.json()["impresos"] == ["104"] and ml.llamadas == [["104"]]


def test_si_ml_tarda_mas_que_el_tope_no_imprime_nada_de_eso(hacer_cliente, escenario, pgdb):
    async def lento(shipment_id, **_):
        await anyio.sleep(5)
        return {"id": int(shipment_id), "status": "ready_to_ship", "substatus": "ready_to_print"}

    with patch(GET_SHIPMENT, lento), patch("app.api.endpoints.preparacion_etiquetas_ml.LECTURA_ML_SEGUNDOS", 0.3):
        resp, ml = _imprimir(hacer_cliente(), pedido(["103", "104"], tipo="colecta"))
    body = resp.json()
    assert (body["impresos"], body["zpl"], ml.llamadas, _reclamos(pgdb)) == ([], "", [], [])
    assert body["errores"] == [{"shipment_id": s, "error": SIN_CONFIRMAR} for s in ("103", "104")]


# ── 18/12, owner: "que reintente solo, no que reintente el usuario y que imprima el lote completo" ──

SATURADO = {"ok": False, "error": "ML está saturado (demasiados pedidos)", "code": "ML_RATE_LIMITED"}


class _MLSaturado(_ML):
    """ML labels endpoint answering 429 for the first `veces` calls, then every label."""

    def __init__(self, veces):
        super().__init__()
        self.veces = veces

    async def __call__(self, ids):
        self.llamadas.append(list(ids))
        if len(self.llamadas) <= self.veces:
            return SATURADO
        return await _fetch_ok(list(ids))


def test_ml_saturado_se_reintenta_solo_y_sale_el_lote_completo_de_una(hacer_cliente, escenario, pgdb):
    resp, ml = _imprimir(hacer_cliente(), pedido(["103", "104", "108"], tipo="colecta"), _MLSaturado(veces=2))
    body = resp.json()
    assert resp.status_code == 200, resp.text
    # The same whole batch asked again by itself, never split label by label, and delivered as one ZPL.
    assert ml.llamadas == [["103", "104", "108"]] * 3
    assert body["impresos"] == ["103", "104", "108"] and body["errores"] == [] and body["reintentar"] == []
    assert all(f'"id":"{s}"' in body["zpl"] for s in ("103", "104", "108"))


def test_si_ml_sigue_saturado_avisa_cuales_y_un_reintento_las_imprime(hacer_cliente, escenario, pgdb):
    c = hacer_cliente()
    resp, ml = _imprimir(c, pedido(["103", "104"], tipo="colecta"), _MLSaturado(veces=99))
    body = resp.json()
    assert len(ml.llamadas) == 4  # first try + 3 automatic retries, the batch whole
    assert (body["impresos"], body["zpl"], body["reintentar"]) == ([], "", ["103", "104"])
    assert body["errores"] == [{"shipment_id": s, "error": SATURADO["error"]} for s in ("103", "104")]
    # Their claims were released: the one "reintentar las que fallaron" prints them.
    resp, ml = _imprimir(c, pedido(["103", "104"], tipo="colecta"))
    assert resp.json()["impresos"] == ["103", "104"] and ml.llamadas == [["103", "104"]]


def test_un_lote_que_ml_rechaza_por_un_envio_se_sigue_separando_de_a_uno(hacer_cliente, escenario, pgdb):
    """Not transient: ML refuses the whole call because of one shipment. That case still goes one by one."""

    class _Rechaza104(_ML):
        async def __call__(self, ids):
            self.llamadas.append(list(ids))
            if "104" in ids:
                return {"ok": False, "error": "No se puede imprimir", "code": "NOT_PRINTABLE_STATUS"}
            return await _fetch_ok(list(ids))

    resp, ml = _imprimir(hacer_cliente(), pedido(["103", "104"], tipo="colecta"), _Rechaza104())
    assert ml.llamadas == [["103", "104"], ["103"], ["104"]]
    assert resp.json()["impresos"] == ["103"] and resp.json()["reintentar"] == []


def test_la_consulta_a_ml_reintenta_sola_un_429_antes_de_decidir(hacer_cliente, escenario, pgdb):
    llamadas = []

    async def get_shipment(shipment_id, raise_on_429=False):
        llamadas.append(int(shipment_id))
        if llamadas.count(int(shipment_id)) <= 2:
            raise MLRateLimited("429")
        return {"id": int(shipment_id), "status": "ready_to_ship", "substatus": "ready_to_print"}

    with patch(GET_SHIPMENT, get_shipment):
        resp, ml = _imprimir(hacer_cliente(), pedido(["103", "104"], tipo="colecta"))
    assert resp.json()["impresos"] == ["103", "104"] and resp.json()["errores"] == []
    assert sorted(llamadas) == [103, 103, 103, 104, 104, 104]


def test_lo_que_nuestra_copia_ya_tiene_impreso_no_se_consulta_a_ml(hacer_cliente, escenario, pgdb):
    llamadas = []

    async def get_shipment(shipment_id, **_):
        llamadas.append(int(shipment_id))
        return {"id": int(shipment_id), "status": "ready_to_ship", "substatus": "ready_to_print"}

    with patch(GET_SHIPMENT, get_shipment):
        resp, _ = _imprimir(hacer_cliente(), pedido(["101", "105"]))
    assert llamadas == [101]  # 105 is stored printed: refused without asking ML
    assert resp.json()["ya_impresos"] == ["105"] and resp.json()["impresos"] == ["101"]


# ── 18/12, owner: "pero no estamos consultando el estado de cada envío que entra por webhook ya?" ──


def _drain(pgdb, hace=timedelta(seconds=30), state="idle"):
    pgdb.merge(MlOpsSyncCursor(name="ml_activity", last_success_at=datetime.now(timezone.utc) - hace, state=state))
    pgdb.commit()


def _get_contado():
    llamadas = []

    async def get_shipment(shipment_id, **_):
        llamadas.append(int(shipment_id))
        return {"id": int(shipment_id), "status": "ready_to_ship", "substatus": "ready_to_print"}

    return llamadas, get_shipment


def test_con_el_drain_al_dia_se_confia_en_la_fila_y_no_se_consulta_a_ml(hacer_cliente, escenario, pgdb):
    _drain(pgdb)
    llamadas, get_shipment = _get_contado()
    with patch(GET_SHIPMENT, get_shipment):
        resp, _ = _imprimir(hacer_cliente(), pedido(["103", "104"], tipo="colecta"))
    assert llamadas == []
    assert resp.json()["impresos"] == ["103", "104"]


def test_un_envio_notificado_despues_de_su_lectura_se_consulta_a_ml(hacer_cliente, escenario, pgdb):
    _drain(pgdb)
    fila = pgdb.get(MlShipmentOps, 104)
    fila.notified_at = fila.last_synced_at + timedelta(seconds=1)
    pgdb.commit()
    llamadas, get_shipment = _get_contado()
    with patch(GET_SHIPMENT, get_shipment):
        resp, _ = _imprimir(hacer_cliente(), pedido(["103", "104"], tipo="colecta"))
    assert llamadas == [104]
    assert resp.json()["impresos"] == ["103", "104"]


@pytest.mark.parametrize("hace, state", [(timedelta(hours=1), "idle"), (timedelta(seconds=30), "error")])
def test_con_el_drain_atrasado_o_en_error_se_consulta_todo_a_ml(hacer_cliente, escenario, pgdb, hace, state):
    _drain(pgdb, hace, state)
    llamadas, get_shipment = _get_contado()
    with patch(GET_SHIPMENT, get_shipment):
        _imprimir(hacer_cliente(), pedido(["103", "104"], tipo="colecta"))
    assert sorted(llamadas) == [103, 104]


def test_ml_ya_no_la_tiene_para_enviar_y_no_se_imprime(hacer_cliente, escenario, pgdb):
    # 17/12: a pack split cancels the original shipment at ML; our copy still says ready_to_ship.
    with _en_ml(**{"103": {"status": "cancelled", "substatus": "pack_splitted"}}):
        resp, ml = _imprimir(hacer_cliente(), pedido(["103"], tipo="colecta"))
    assert resp.status_code == 200, resp.text
    assert resp.json()["impresos"] == [] and ml.llamadas == []
    assert resp.json()["errores"] == [{"shipment_id": "103", "error": "El envío no está listo para imprimir"}]


def test_lo_que_ml_contesta_al_imprimir_queda_guardado_y_sale_de_pendientes(hacer_cliente, escenario, pgdb):
    c = hacer_cliente()
    with (
        patch.object(settings, "ML_ORDERS_OPS_ENABLED", True),
        _en_ml(**{"101": IMPRESA_EN_ML, "103": {"status": "cancelled", "substatus": "pack_splitted"}}),
    ):
        _imprimir(c, pedido(["101"]))
        _imprimir(c, pedido(["103"], tipo="colecta"))
    pgdb.expire_all()
    filas = pgdb.query(MlShipmentOps).filter(MlShipmentOps.shipment_id.in_([101, 103]))
    estados = {e.shipment_id: (e.status, e.substatus) for e in filas}
    assert estados == {101: ("ready_to_ship", "printed"), 103: ("cancelled", "pack_splitted")}
    pendientes = [e["shipment_id"] for e in c.get(URL).json()]
    assert "101" not in pendientes and "103" not in pendientes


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


# ── S2 under load: a slow print keeps its claims, a lost claim is never delivered, no deadlock ──


class _MLLento:
    """Fake ML for concurrent prints. Call number n (1-based, across every print) in `bloquear` signals `llego[n]` and
    waits for `seguir[n]`; one in `fallan` raises; every call answers after `pausa` seconds. Never blocks the loop."""

    def __init__(self, bloquear=(), fallan=(), pausa=0.0):
        self.lock = threading.Lock()
        self.llamadas = []
        self.llego = {n: threading.Event() for n in bloquear}
        self.seguir = {n: threading.Event() for n in bloquear}
        self.fallan = set(fallan)
        self.pausa = pausa

    async def __call__(self, ids):
        with self.lock:
            self.llamadas.append(list(ids))
            n = len(self.llamadas)
        if n in self.llego:
            self.llego[n].set()
            await anyio.to_thread.run_sync(self.seguir[n].wait, 20)
        if self.pausa:
            await anyio.sleep(self.pausa)
        if n in self.fallan:
            raise RuntimeError("ML se cayó")
        return await _fetch_ok(ids)


def _clientes_por_conexion(pgdb, cuantos=2):
    """Clients whose every request opens its own session on the test schema: two requests at once use two
    connections, as in production (the default test client shares one session)."""
    cliente(pgdb, TODOS)  # the user and permissions
    engine = pgdb.get_bind()

    def _db():
        sesion = Session(bind=engine)
        try:
            yield sesion
        finally:
            sesion.close()

    app.dependency_overrides[get_db] = _db
    return [TestClient(app, raise_server_exceptions=False) for _ in range(cuantos)]


def _en_hilo(funcion):
    resultado = {}

    def correr():
        try:
            resultado["resp"] = funcion()
        except BaseException as e:  # noqa: BLE001 - asserted by the test
            resultado["error"] = e

    hilo = threading.Thread(target=correr)
    hilo.start()
    return hilo, resultado


def _envejecer(pgdb, ids):
    """Time passes beyond the stale limit for these claims, as if their print had died."""
    hace = datetime.now(timezone.utc) - impresiones.RECLAMO_VENCIDO - timedelta(minutes=1)
    pgdb.query(PreparacionImpresionEnvio).filter(PreparacionImpresionEnvio.shipment_id.in_(ids)).update(
        {"claimed_at": hace}, synchronize_session=False
    )
    pgdb.commit()


@pytest.fixture()
def dos_flex(pgdb, escenario):
    _envio(pgdb, 111, "self_service", [("CHICO1", 1)])  # a second pending Flex next to 101
    pgdb.commit()


def test_el_latido_mantiene_viva_una_impresion_lenta(dos_flex, pgdb):
    """A is downloading for longer than the stale limit: its heartbeat before the next ML call refreshes its claims,
    so B cannot take them over and the labels print once."""
    a, b = _clientes_por_conexion(pgdb)
    ml = _MLLento(bloquear=(1, 2))
    with patch(FETCH, ml), _uno_por_llamada():
        hilo, de_a = _en_hilo(lambda: a.post(IMPRIMIR, json=pedido(["101", "111"])))
        assert ml.llego[1].wait(20)
        _envejecer(pgdb, ["101", "111"])  # A's first ML call outlives the stale limit
        ml.seguir[1].set()
        assert ml.llego[2].wait(20)  # A's heartbeat ran before its second ML call
        de_b = b.post(IMPRIMIR, json=pedido(["111", "101"]))
        ml.seguir[2].set()
        hilo.join(30)
    assert "error" not in de_a
    assert de_b.status_code == 200, de_b.text
    assert (de_b.json()["impresos"], de_b.json()["ya_impresos"]) == ([], ["111", "101"])
    assert ml.llamadas == [["101"], ["111"]]  # B never reached ML
    cuerpo = de_a["resp"].json()
    assert cuerpo["impresos"] == ["101", "111"] and cuerpo["ya_impresos"] == []
    assert '"id":"101"' in cuerpo["zpl"] and '"id":"111"' in cuerpo["zpl"]
    assert sorted(_reclamos(pgdb)) == [("101", False, "impreso"), ("111", False, "impreso")]


def test_una_impresion_que_pierde_el_reclamo_no_entrega_esa_etiqueta(dos_flex, pgdb):
    """A's claims are taken over while it waits on ML (forced: backdated, then B claims). A already downloaded 101:
    it drops that label; 111 it does not even download. Only B delivers them."""
    a, b = _clientes_por_conexion(pgdb)
    ml = _MLLento(bloquear=(1,))
    with patch(FETCH, ml), _uno_por_llamada():
        hilo, de_a = _en_hilo(lambda: a.post(IMPRIMIR, json=pedido(["101", "111"])))
        assert ml.llego[1].wait(20)  # A is downloading 101
        _envejecer(pgdb, ["101", "111"])
        de_b = b.post(IMPRIMIR, json=pedido(["101", "111"]))
        ml.seguir[1].set()
        hilo.join(30)
    assert "error" not in de_a
    assert de_b.json()["impresos"] == ["101", "111"] and de_b.json()["ya_impresos"] == []
    cuerpo = de_a["resp"].json()
    assert de_a["resp"].status_code == 200, de_a["resp"].text
    assert (cuerpo["zpl"], cuerpo["impresos"], cuerpo["lote_id"], cuerpo["flex"]) == ("", [], None, None)
    assert sorted(cuerpo["ya_impresos"]) == ["101", "111"]
    assert sorted((e["shipment_id"], e["error"]) for e in cuerpo["errores"]) == [("101", PERDIDA), ("111", PERDIDA)]
    # A downloaded 101 once (dropped); B downloaded both; nobody downloaded 111 for A.
    assert ml.llamadas == [["101"], ["101"], ["111"]]
    pgdb.expire_all()
    filas = pgdb.query(PreparacionImpresionEnvio).all()
    assert {(f.shipment_id, f.estado, str(f.impresion_id)) for f in filas} == {
        ("101", "impreso", de_b.json()["impresion_id"]),
        ("111", "impreso", de_b.json()["impresion_id"]),
    }
    log_a = pgdb.get(PreparacionImpresion, uuid.UUID(cuerpo["impresion_id"]))
    assert log_a.impresos == []


def test_si_la_que_tomo_el_reclamo_falla_libera_solo_lo_suyo_y_nadie_duplica(dos_flex, pgdb):
    """B takes over A's claims and its ML call raises: B releases what it owns; A, which lost them, delivers nothing.
    Both shipments are printable again, once."""
    a, b = _clientes_por_conexion(pgdb)
    ml = _MLLento(bloquear=(1,), fallan=(2,))
    with patch(FETCH, ml), _uno_por_llamada():
        hilo, de_a = _en_hilo(lambda: a.post(IMPRIMIR, json=pedido(["101", "111"])))
        assert ml.llego[1].wait(20)
        _envejecer(pgdb, ["101", "111"])
        de_b = b.post(IMPRIMIR, json=pedido(["101", "111"]))
        ml.seguir[1].set()
        hilo.join(30)
    assert de_b.status_code == 500
    assert de_a["resp"].json()["impresos"] == [] and de_a["resp"].json()["zpl"] == ""
    assert _reclamos(pgdb) == []
    with patch(FETCH, _ML()):
        otra = b.post(IMPRIMIR, json=pedido(["101", "111"]))
    assert otra.json()["impresos"] == ["101", "111"]


def test_liberar_nunca_borra_el_reclamo_impreso_de_otra_impresion(hacer_cliente, dos_flex, pgdb):
    c = hacer_cliente()
    _imprimir(c, pedido(["101"]))  # A: 101 impreso
    resp, _ = _imprimir(c, pedido(["101", "111"]), _ML(falla=True))  # B: claims only 111, ML raises
    assert resp.status_code == 500
    assert _reclamos(pgdb) == [("101", False, "impreso")]
    assert _imprimir(c, pedido(["101"]))[0].json()["ya_impresos"] == ["101"]


def test_dos_imprimir_simultaneos_del_mismo_envio_solo_uno_entrega(escenario, pgdb):
    a, b = _clientes_por_conexion(pgdb)
    barrera = threading.Barrier(2)
    ml = _MLLento(pausa=0.3)

    def imprimir(c):
        barrera.wait(20)
        return c.post(IMPRIMIR, json=pedido(["101"]))

    with patch(FETCH, ml):
        hilos = [_en_hilo(lambda c=c: imprimir(c)) for c in (a, b)]
        for hilo, _ in hilos:
            hilo.join(30)
    cuerpos = sorted((r["resp"].json() for _, r in hilos), key=lambda x: x["impresos"])
    assert [r["resp"].status_code for _, r in hilos] == [200, 200]
    perdedor, ganador = cuerpos
    assert ganador["impresos"] == ["101"] and '"id":"101"' in ganador["zpl"]
    assert (perdedor["impresos"], perdedor["ya_impresos"], perdedor["zpl"]) == ([], ["101"], "")
    assert ml.llamadas == [["101"]]


def test_selecciones_superpuestas_en_orden_inverso_no_se_bloquean(pgdb):
    """Two prints claim the same 200 shipments, one ascending and one descending, at the same time: claims are taken
    in shipment id order, so they never deadlock (a deadlock is a 500 for one of them)."""
    engine = pgdb.get_bind()
    for ronda in range(5):
        ids = [f"{ronda}{i:03d}" for i in range(200)]
        barrera = threading.Barrier(2)
        resultados: dict[str, list[str]] = {}
        fallas: list[BaseException] = []

        def reclamar(nombre, orden):
            try:
                with Session(bind=engine) as s:
                    barrera.wait(20)
                    resultados[nombre] = impresiones.reclamar(s, uuid.uuid4(), orden, reimpresion=False)
                    time.sleep(0.05)
                    s.commit()
            except BaseException as e:  # noqa: BLE001 - asserted below
                fallas.append(e)

        hilos = [
            threading.Thread(target=reclamar, args=("asc", ids)),
            threading.Thread(target=reclamar, args=("desc", list(reversed(ids)))),
        ]
        for h in hilos:
            h.start()
        for h in hilos:
            h.join(60)
        assert fallas == [], fallas
        asc, desc = set(resultados["asc"]), set(resultados["desc"])
        assert asc | desc == set(ids) and not asc & desc
        # Each one gets its claims back in the order it asked (the ZPL keeps the user's order).
        assert resultados["desc"] == [i for i in reversed(ids) if i in desc]
        assert resultados["asc"] == [i for i in ids if i in asc]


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
    # The current user is one app-wide override: build each user's client right before its request.
    def como(usuario_id):
        return cliente(pgdb, TODOS, usuario_id=usuario_id)

    primera = _imprimir(como(USUARIO_ID), pedido(["101"]))[0].json()["impresion_id"]
    segunda = _imprimir(como(USUARIO_ID + 1), pedido(["102"], tipo="turbo", reimpresion=True))[0].json()["impresion_id"]
    tercera = _imprimir(como(USUARIO_ID), pedido(["103"], tipo="colecta", modo="individual"))[0].json()["impresion_id"]
    ana = como(USUARIO_ID)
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
