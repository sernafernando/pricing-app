# ruff: noqa: F811 - the fixtures of the shipments' tests are imported by name
"""A logistics does not get a NEW shipment of a zone it does not do without somebody saying so (owner, 28/12: ELITE does
not reach Cañuelas these days). It is a question, never a lock: with `asignar_igual` it is assigned, and the history says
who did it. What it already had stays with it. Invented data."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select

from app.models.codigo_postal_cordon import CodigoPostalCordon
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.etiqueta_envio_logistica_historial import EtiquetaEnvioLogisticaHistorial as Historial
from app.models.logistica import Logistica
from app.models.logistica_cp_apagado import LogisticaCpApagado
from app.models.mercadolibre_order_shipping import MercadoLibreOrderShipping
from app.models.ml_orders_ops import MlShipmentOps
from app.models.operador import Operador
from app.models.transporte import Transporte
from tests.routers._pg_app import engine  # noqa: F401 - the fixture, by name
from tests.routers.test_sale_shipments_postgres import _data, _load, _loaded, _open  # noqa: F401 - fixture
from tests.routers.test_ventas_fuera_pedidos_postgres import (  # noqa: F401 - fixtures
    PERMISO,
    URL,
    _guardar,
    client,
    db,
    usuario,
)

pytestmark = pytest.mark.postgres

ENVIOS = "/api/etiquetas-envio"
PREGUNTA = "Elite Demo no hace Cañuelas (CP 1814)."
IGUAL = {"asignar_igual": True}


@pytest.fixture()
def mundo(db, usuario):
    """Elite does everything but 1814 (Cañuelas); Otra does everything. Labels: 71 of Cañuelas and 72 of Balvanera, by
    GBP's copy; 73 of Cañuelas, printed a moment ago (only the ingestion has it); 74 without a postal code."""
    usuario._permisos_cache = {
        PERMISO,
        "envios_flex.ver",
        "envios_flex.asignar_logistica",
        "envios_flex.subir_etiquetas",
        "envios_flex.pistoleado",
        "pedidos.crear_envio_flex",
    }
    elite, otra = Logistica(nombre="Elite Demo", activa=True), Logistica(nombre="Otra Demo", activa=True)
    operador = Operador(pin="1234", nombre="Operador Demo", activo=True)
    db.add_all(
        [
            elite,
            otra,
            operador,
            CodigoPostalCordon(codigo_postal="1814", cordon="Cordón 3", localidad="CAÑUELAS"),
            CodigoPostalCordon(codigo_postal="1034", cordon="CABA", localidad="Balvanera"),
            MercadoLibreOrderShipping(mlm_id=1, mlshippingid="71", mlzip_code="1814"),
            MercadoLibreOrderShipping(mlm_id=2, mlshippingid="72", mlzip_code="1034"),
            MlShipmentOps(shipment_id=73, receiver_address={"zip_code": "1814"}),
        ]
    )
    db.add_all([EtiquetaEnvio(shipping_id=s, fecha_envio=date(2026, 12, 29)) for s in ("71", "72", "73", "74")])
    db.flush()
    db.add(LogisticaCpApagado(logistica_id=elite.id, codigo_postal="1814"))
    db.flush()
    return elite, otra, operador


def _pregunta(r) -> tuple:
    error = r.json()["error"]
    assert (error["logistica"], error["zona"]) == ("Elite Demo", "Cañuelas (CP 1814)")
    return r.status_code, error["code"], error["message"]


def _quien(db, sid: str) -> list:
    """Who gave it which logistics."""
    filas = db.scalars(select(Historial).where(Historial.shipping_id == sid).order_by(Historial.id))
    return [(f.logistica_nueva_id, f.usuario_id) for f in filas]


def _de(db, *ids: str) -> list:
    filas = db.execute(select(EtiquetaEnvio.shipping_id, EtiquetaEnvio.logistica_id)).all()
    return [dict(map(tuple, filas))[i] for i in ids]


def test_one_label(client, db, mundo):
    elite, otra, _ = mundo
    r = client.put(f"{ENVIOS}/71/logistica", json={"logistica_id": elite.id})
    assert _pregunta(r) == (409, "FUERA_DE_ZONA", PREGUNTA)
    assert _de(db, "71") == [None]
    assert client.put(f"{ENVIOS}/71/logistica", json={"logistica_id": otra.id}).status_code == 200
    assert client.put(f"{ENVIOS}/72/logistica", json={"logistica_id": elite.id}).status_code == 200
    # Nobody knows its postal code: it is never held back.
    assert client.put(f"{ENVIOS}/74/logistica", json={"logistica_id": elite.id}).status_code == 200
    assert _de(db, "71", "72", "74") == [otra.id, elite.id, elite.id]
    assert client.put(f"{ENVIOS}/71/logistica", json={"logistica_id": elite.id, **IGUAL}).status_code == 200
    assert _de(db, "71") == [elite.id]


def test_many_labels_assigns_the_rest_and_says_which_ones_not(client, db, mundo):
    elite, *_ = mundo
    r = client.put(
        f"{ENVIOS}/asignar-masivo", json={"shipping_ids": ["71", "72", "73", "74"], "logistica_id": elite.id}
    )
    assert r.status_code == 200, r.text
    assert (r.json()["actualizadas"], r.json()["salteadas"]) == (2, 0)
    assert r.json()["fuera_de_zona"] == [
        {"shipping_id": "71", "zona": "Cañuelas (CP 1814)"},
        {"shipping_id": "73", "zona": "Cañuelas (CP 1814)"},
    ]
    assert _de(db, "71", "72", "73", "74") == [None, elite.id, None, elite.id]
    # "Asignar igual", for the ones that stayed apart.
    r = client.put(f"{ENVIOS}/asignar-masivo", json={"shipping_ids": ["71", "73"], "logistica_id": elite.id, **IGUAL})
    assert (r.json()["actualizadas"], r.json()["fuera_de_zona"]) == (2, [])
    assert _de(db, "71", "73") == [elite.id, elite.id]


def test_the_ones_it_already_had_stay_and_are_not_told(client, db, mundo):
    elite, *_ = mundo
    db.scalars(select(EtiquetaEnvio).where(EtiquetaEnvio.shipping_id == "71")).one().logistica_id = elite.id
    db.flush()
    r = client.put(f"{ENVIOS}/asignar-masivo", json={"shipping_ids": ["71", "72"], "logistica_id": elite.id})
    assert r.json()["fuera_de_zona"] == []
    assert _de(db, "71", "72") == [elite.id, elite.id]
    assert client.put(f"{ENVIOS}/71/logistica", json={"logistica_id": elite.id}).status_code == 200


@pytest.mark.parametrize("asigna", [True, False])
def test_a_scan_that_would_assign_it_asks_first(client, db, mundo, asigna):
    elite, _, operador = mundo
    elite.pistoleado_asigna = asigna
    db.flush()

    def escanear(sid, **mas):
        cuerpo = {"shipping_id": sid, "caja": "CAJA 1", "logistica_id": elite.id, "operador_id": operador.id}
        return client.post(f"{ENVIOS}/pistolear", json={**cuerpo, "forzar_asignacion": not asigna, **mas})

    r = escanear("71")
    assert _pregunta(r) == (422, "FUERA_DE_ZONA", PREGUNTA)
    assert escanear("72").status_code == 200
    assert _de(db, "71", "72") == [None, elite.id]
    assert escanear("71", **IGUAL).status_code == 200
    assert _de(db, "71") == [elite.id]


def test_a_scan_accepted_never_takes_it_from_another_logistics(client, db, mundo):
    # "Asignar igual" answers about the zone only: the label of another logistics is still told as such.
    elite, otra, operador = mundo
    db.scalars(select(EtiquetaEnvio).where(EtiquetaEnvio.shipping_id == "71")).one().logistica_id = otra.id
    db.flush()
    cuerpo = {"shipping_id": "71", "caja": "CAJA 1", "logistica_id": elite.id, "operador_id": operador.id, **IGUAL}
    r = client.post(f"{ENVIOS}/pistolear", json=cuerpo)
    assert (r.status_code, r.json()["error"]["code"]) == (422, "LOGISTICA_NO_COINCIDE")
    assert _de(db, "71") == [otra.id]


def test_a_shipment_loaded_by_hand(client, db, usuario, mundo):
    elite, otra, operador = mundo
    envio = {**_data(zip_code="1814"), "status": "ready_to_ship", "operador_id": operador.id}
    for camino in ("manual-envio", "desde-pedido"):
        r = client.post(f"{ENVIOS}/{camino}", json={**envio, "logistica_id": elite.id})
        assert _pregunta(r) == (409, "FUERA_DE_ZONA", PREGUNTA), camino
        r = client.post(f"{ENVIOS}/{camino}", json={**envio, "logistica_id": elite.id, **IGUAL})
        assert r.status_code in (200, 201), r.text
        creado = r.json()["shipping_id"]
        assert (_de(db, creado), _quien(db, creado)) == ([elite.id], [(elite.id, usuario.id)])

    r = client.post(f"{ENVIOS}/manual-envio", json={**envio, "zip_code": "1034", "logistica_id": elite.id})
    assert r.status_code in (200, 201), r.text
    sid = r.json()["shipping_id"]
    assert _quien(db, sid) == []
    # Moved to a zone it does not do.
    movido = {**envio, "logistica_id": elite.id}
    assert _pregunta(client.put(f"{ENVIOS}/manual-envio/{sid}", json=movido)) == (409, "FUERA_DE_ZONA", PREGUNTA)
    assert client.put(f"{ENVIOS}/manual-envio/{sid}", json={**movido, **IGUAL}).status_code == 200
    # The logistics is the same, and who accepted it for that place is there. It is no change to undo.
    assert _quien(db, sid) == [(elite.id, usuario.id)]
    assert client.post(f"{ENVIOS}/{sid}/logistica/deshacer", json={}).status_code == 409
    masivo = client.post(f"{ENVIOS}/deshacer-logistica-masivo", json={"shipping_ids": [sid]})
    assert (masivo.status_code, masivo.json()["revertidas"]) == (200, 0)
    assert _de(db, sid) == [elite.id]
    assert client.put(f"{ENVIOS}/manual-envio/{sid}", json={**movido, "zip_code": "1034"}).status_code == 200
    assert len(_quien(db, sid)) == 1
    # Its zone is turned off afterwards: correcting anything else does not take it away.
    db.add(LogisticaCpApagado(logistica_id=elite.id, codigo_postal="1034"))
    db.flush()
    corregido = {**envio, "zip_code": "1034", "phone": "1100000000", "logistica_id": elite.id}
    assert client.put(f"{ENVIOS}/manual-envio/{sid}", json=corregido).status_code == 200


@pytest.mark.parametrize("desde_otra", [True, False])
def test_after_moving_it_with_assign_anyway_the_window_offers_what_undo_does(client, db, mundo, desde_otra):
    elite, otra, operador = mundo
    envio = {**_data(zip_code="1034"), "status": "ready_to_ship", "operador_id": operador.id, "logistica_id": elite.id}
    sid = client.post(f"{ENVIOS}/manual-envio", json=envio).json()["shipping_id"]
    if desde_otra:
        # What the trigger of production leaves when it goes from Otra to Elite: this database does not have it.
        db.add(Historial(shipping_id=sid, logistica_anterior_id=otra.id, logistica_nueva_id=elite.id))
        db.flush()
    assert client.put(f"{ENVIOS}/manual-envio/{sid}", json={**envio, "zip_code": "1814", **IGUAL}).status_code == 200

    ventana = client.get(f"{ENVIOS}/{sid}/logistica/historial").json()
    assert ventana["cambios"][0]["anterior"]["id"] == ventana["cambios"][0]["nueva"]["id"] == elite.id  # who accepted
    r = client.post(f"{ENVIOS}/{sid}/logistica/deshacer", json={})
    if desde_otra:
        assert (ventana["puede_deshacer"], ventana["deshacer_a"]["nombre"]) == (True, "Otra Demo")
        assert (r.status_code, _de(db, sid)) == (200, [otra.id])
    else:
        assert (ventana["puede_deshacer"], ventana["deshacer_a"]) == (False, None)
        assert (r.status_code, _de(db, sid)) == (409, [elite.id])


def test_through_a_transport_what_counts_is_where_the_transport_is(client, db, mundo):
    elite, _, operador = mundo
    transporte = Transporte(nombre="Transporte Demo", activa=True, cp="1034")
    db.add(transporte)
    db.flush()
    envio = {**_data(zip_code="1814"), "status": "ready_to_ship", "operador_id": operador.id}
    r = client.post(f"{ENVIOS}/manual-envio", json={**envio, "logistica_id": elite.id, "transporte_id": transporte.id})
    assert r.status_code in (200, 201), r.text


def test_a_shipment_of_a_sale(client, db, usuario, mundo):
    elite, otra, _ = mundo
    venta = _guardar(client)
    r = _load(client, venta, zip_code="1814", logistica_id=elite.id)
    assert _pregunta(r) == (409, "FUERA_DE_ZONA", PREGUNTA)
    sid = _loaded(client, venta, zip_code="1814", logistica_id=otra.id)["shipping_id"]
    cambio = _data(zip_code="1814", logistica_id=elite.id)
    r = client.put(f"{URL}/{venta['id']}/envios/{sid}", json=cambio)
    assert _pregunta(r) == (409, "FUERA_DE_ZONA", PREGUNTA)
    assert client.put(f"{URL}/{venta['id']}/envios/{sid}", json={**cambio, **IGUAL}).status_code == 200
    assert _de(db, sid) == [elite.id]
    otro = _loaded(client, venta, zip_code="1814", logistica_id=elite.id, seen=1, **IGUAL)["shipping_id"]
    assert (_de(db, otro), _quien(db, otro)) == ([elite.id], [(elite.id, usuario.id)])
    # The same logistics, moved to a zone it does not do.
    cerca = _loaded(client, venta, zip_code="1034", logistica_id=elite.id, seen=2)["shipping_id"]
    assert client.put(f"{URL}/{venta['id']}/envios/{cerca}", json={**cambio, **IGUAL}).status_code == 200
    assert _quien(db, cerca) == [(elite.id, usuario.id)]


def test_with_nothing_turned_off_it_does_everything(client, db, mundo):
    elite, *_ = mundo
    db.query(LogisticaCpApagado).delete()
    r = client.put(
        f"{ENVIOS}/asignar-masivo", json={"shipping_ids": ["71", "72", "73", "74"], "logistica_id": elite.id}
    )
    assert (r.json()["actualizadas"], r.json()["fuera_de_zona"]) == (4, [])
