"""`ml_shipments.refresh_open`: open ML shipments are re-read from ML directly, not only when their order moves.

17/12: shipment 48860602733 stayed 'Listo para enviar' after ML cancelled it (pack_splitted) without touching its
order, and on 16/12 labels printed from ML stayed pending here. ML is a stand-in answering GET /shipments only."""

import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import update

from app.core.config import settings
from app.models.ml_orders_ops import MlShipmentOps
from app.services.ml_orders_ingestion import shipment_refresh
from app.services.ml_webhook_client import MLRateLimited
from app.workers.handlers.ml_shipments_refresh import refresh_open
from app.workers.registry import REGISTRY
from tests.routers._etiquetas_ml_pg import pg_session

pytestmark = pytest.mark.postgres

AHORA = datetime.now(timezone.utc)
LEIDO_HACE_RATO = AHORA - timedelta(minutes=30)
GET_SHIPMENT = "app.services.ml_orders_ingestion.shipment_refresh.ml_webhook_client.get_shipment"


@pytest.fixture()
def pgdb(monkeypatch):
    monkeypatch.setattr(settings, "ML_ORDERS_OPS_ENABLED", True)
    with pg_session("shp_refresh") as session:

        @contextmanager
        def _background_db():
            yield session

        monkeypatch.setattr(shipment_refresh, "get_background_db", _background_db)
        yield session


def _envio(
    db,
    shipment_id,
    status="ready_to_ship",
    substatus="ready_to_print",
    leido=LEIDO_HACE_RATO,
    dias=1,
    logistic="cross_docking",
):
    db.add(
        MlShipmentOps(
            shipment_id=shipment_id,
            order_id=shipment_id * 10,
            status=status,
            substatus=substatus,
            logistic_type=logistic,
            date_created=AHORA - timedelta(days=dias),
            last_updated=AHORA - timedelta(hours=1),
        )
    )
    db.flush()
    db.execute(update(MlShipmentOps).where(MlShipmentOps.shipment_id == shipment_id).values(last_synced_at=leido))
    db.commit()


def _ml(**por_id):
    """GET /shipments/{id}: the given ids answer with that state, newer than our copy; the rest do not answer."""
    llamadas = []

    async def get_shipment(shipment_id, **_):
        llamadas.append(int(shipment_id))
        estado = por_id.get(str(shipment_id))
        if estado is None:
            return None
        return {
            "id": int(shipment_id),
            "order_id": int(shipment_id) * 10,
            "logistic_type": "cross_docking",
            "date_created": (AHORA - timedelta(days=1)).isoformat(),
            "last_updated": AHORA.isoformat(),
            **estado,
        }

    return llamadas, patch(GET_SHIPMENT, get_shipment)


def _ctx(minutos=5):
    return SimpleNamespace(deadline=datetime.now(timezone.utc) + timedelta(minutes=minutos))


def _estado(db, shipment_id):
    db.expire_all()
    fila = db.get(MlShipmentOps, shipment_id)
    return fila.status, fila.substatus


def test_un_paquete_dividido_queda_cancelado_aunque_su_orden_no_cambie(pgdb):
    _envio(pgdb, 48860602733, substatus="ready_for_pickup", leido=AHORA - shipment_refresh.REFRESH_PRINTED_AFTER * 2)
    _, ml = _ml(**{"48860602733": {"status": "cancelled", "substatus": "pack_splitted"}})
    with ml:
        refresh_open.run(_ctx())
    assert _estado(pgdb, 48860602733) == ("cancelled", "pack_splitted")


def test_una_etiqueta_impresa_desde_ml_deja_de_estar_pendiente(pgdb):
    _envio(pgdb, 501)
    _, ml = _ml(**{"501": {"status": "ready_to_ship", "substatus": "printed"}})
    with ml:
        resultado = refresh_open.run(_ctx())
    assert resultado.success and resultado.detail == {"due": 1, "read": 1, "rate_limited": 0}
    assert _estado(pgdb, 501) == ("ready_to_ship", "printed")


def test_solo_relee_los_abiertos_no_leidos_hace_poco_y_dentro_de_la_ventana(pgdb):
    _envio(pgdb, 601)  # due
    _envio(pgdb, 602, leido=AHORA - timedelta(minutes=1))  # read a minute ago
    _envio(pgdb, 603, status="delivered", substatus=None)  # closed
    _envio(pgdb, 604, dias=shipment_refresh.OPEN_DAYS + 1)  # not recent
    _envio(pgdb, 605, logistic="fulfillment")  # Full: ML handles it
    llamadas, ml = _ml()
    with ml:
        refresh_open.run(_ctx())
    assert llamadas == [601]


def test_un_pendiente_se_relee_a_los_10_minutos_y_uno_ya_impreso_recien_a_la_hora(pgdb):
    """18/12: every change ML notifies is re-read by the drain; this pass covers only the notification that never came,
    so a printed label (or one waiting for pickup) is re-read far less often than a pending one."""
    _envio(pgdb, 801)  # pending, read 30 minutes ago: due
    _envio(pgdb, 802, substatus="printed")  # printed, read 30 minutes ago: not yet
    _envio(pgdb, 803, substatus="ready_for_pickup", leido=AHORA - timedelta(minutes=61))  # printed, an hour: due
    llamadas, ml = _ml()
    with ml:
        refresh_open.run(_ctx())
    assert sorted(llamadas) == [801, 803]


def test_uno_que_ml_no_cambio_se_marca_leido_y_la_proxima_pasada_sigue_con_otros(pgdb):
    _envio(pgdb, 701)
    _envio(pgdb, 702, leido=LEIDO_HACE_RATO + timedelta(minutes=1))
    # Same `last_updated` as our copy: the upsert skips it as stale, the row is still marked as read now.
    sin_cambios = {
        "status": "ready_to_ship",
        "substatus": "ready_to_print",
        "last_updated": (AHORA - timedelta(hours=1)).isoformat(),
    }
    llamadas, ml = _ml(**{"701": sin_cambios, "702": sin_cambios})
    with ml:
        shipment_refresh.refresh_open_shipments(limit=1)
        shipment_refresh.refresh_open_shipments(limit=1)
    assert llamadas == [701, 702]


def test_si_ml_no_contesta_la_copia_queda_como_estaba(pgdb):
    _envio(pgdb, 801)
    _, ml = _ml()
    with ml:
        assert refresh_open.run(_ctx()).detail == {"due": 1, "read": 0, "rate_limited": 0}
    assert _estado(pgdb, 801) == ("ready_to_ship", "ready_to_print")


def test_lo_que_ml_no_contesta_a_tiempo_queda_afuera():
    async def get_shipment(shipment_id, **_):
        if int(shipment_id) == 2:
            await asyncio.sleep(5)
        return {"id": int(shipment_id)}

    with patch(GET_SHIPMENT, get_shipment):
        assert set(asyncio.run(shipment_refresh.fetch_shipments([1, 2], timeout=0.5)).payloads) == {1}


def test_sin_tiempo_en_el_worker_no_empieza(pgdb):
    _envio(pgdb, 951)
    llamadas, ml = _ml()
    with ml:
        assert refresh_open.run(_ctx(minutos=-1)).detail == {"due": 0, "read": 0, "rate_limited": 0}
    assert llamadas == []


def test_un_429_frena_la_pasada_y_espera_antes_de_volver_a_llamar(pgdb, monkeypatch):
    monkeypatch.setattr(shipment_refresh, "CONCURRENCY", 1)
    monkeypatch.setattr(shipment_refresh, "_backoff_until", None)
    for sid in (1001, 1002, 1003):
        _envio(pgdb, sid)
    llamadas = []

    async def get_shipment(shipment_id, raise_on_429=False):
        llamadas.append(int(shipment_id))
        assert raise_on_429, "the periodic pass must ask to see the 429"
        raise MLRateLimited("429")

    with patch(GET_SHIPMENT, get_shipment):
        assert refresh_open.run(_ctx()).detail == {"due": 3, "read": 0, "rate_limited": 1}
        assert llamadas == [1001]  # no more calls after the 429
        assert refresh_open.run(_ctx()).detail["backoff"] == 1  # the next pass waits
    assert llamadas == [1001]

    monkeypatch.setattr(shipment_refresh, "_backoff_until", datetime.now(timezone.utc) - timedelta(seconds=1))
    _, ml = _ml(**{str(s): {"status": "ready_to_ship", "substatus": "printed"} for s in (1001, 1002, 1003)})
    with ml:
        assert refresh_open.run(_ctx()).detail["read"] == 3  # after the backoff it reads again


def test_con_la_ingesta_apagada_no_llama_a_ml(pgdb, monkeypatch):
    monkeypatch.setattr(settings, "ML_ORDERS_OPS_ENABLED", False)
    _envio(pgdb, 901)
    get_shipment = AsyncMock(return_value=None)
    with patch(GET_SHIPMENT, get_shipment):
        refresh_open.run(_ctx())
    get_shipment.assert_not_called()


def test_el_job_corre_cada_dos_minutos_en_el_worker():
    assert refresh_open in REGISTRY
    assert (refresh_open.name, refresh_open.interval, refresh_open.channels) == (
        "ml_shipments.refresh_open",
        timedelta(minutes=2),
        (),
    )
