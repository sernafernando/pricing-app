"""The matrix "Zonas por logística" and the barrio written by hand. Invented data, on Postgres as production."""

from __future__ import annotations

import pytest

from app.models.codigo_postal_cordon import CodigoPostalCordon
from app.models.logistica import Logistica
from app.models.mercadolibre_order_shipping import MercadoLibreOrderShipping
from app.services.logisticas_zonas import cps_apagados
from tests.routers._pg_app import engine  # noqa: F401 - the fixture, by name

pytestmark = pytest.mark.postgres
URL = "/api/logisticas-zonas"


@pytest.fixture()
def elite(db, rol_ventas, grant_permiso) -> int:
    grant_permiso(rol_ventas, "envios_flex.ver_codigos_postales")
    grant_permiso(rol_ventas, "envios_flex.gestionar_logisticas")
    logistica = Logistica(nombre="Elite Inventada")
    db.add_all(
        [
            logistica,
            Logistica(nombre="Inactiva Inventada", activa=False),
            Logistica(nombre="A designar"),
            CodigoPostalCordon(codigo_postal="1814", cordon="Cordón 3", localidad="CAÑUELAS"),
            CodigoPostalCordon(codigo_postal="1815", cordon="Cordón 3", localidad="Cañuelas"),
            CodigoPostalCordon(codigo_postal="1629", cordon="Cordón 3", localidad="Pilar"),
        ]
    )
    for i, (cp, ciudad) in enumerate([("1814", "Cañuelas"), ("1814", "Cañuelas"), ("1430", "Capital Federal")]):
        db.add(
            MercadoLibreOrderShipping(
                mlm_id=990 + i, ml_logistic_type="self_service", mlzip_code=cp, mlcity_name=ciudad
            )
        )
    db.flush()
    return logistica.id


def _cambiar(client, headers, logistica_id: int, cps: list[str], hace: bool):
    return client.put(f"{URL}/{logistica_id}", json={"codigos_postales": cps, "hace": hace}, headers=headers)


def test_nothing_configured_does_everything_and_every_known_cp_is_in_sight(client, auth_headers, elite):
    matriz = client.get(URL, headers=auth_headers).json()
    assert matriz["logisticas"] == [{"id": elite, "nombre": "Elite Inventada", "color": None, "apagados": []}]
    assert matriz["codigos_postales"] == [
        # ML only says the city, and nobody gave it a cordón: in sight, without either.
        {"codigo_postal": "1430", "barrio": None, "cordon": None, "cantidad_envios": 1},
        {"codigo_postal": "1629", "barrio": "Pilar", "cordon": "Cordón 3", "cantidad_envios": 0},
        {"codigo_postal": "1814", "barrio": "Cañuelas", "cordon": "Cordón 3", "cantidad_envios": 2},
        {"codigo_postal": "1815", "barrio": "Cañuelas", "cordon": "Cordón 3", "cantidad_envios": 0},
    ]


def test_turning_a_barrio_off_and_on_leaves_who_and_what(client, auth_headers, active_user, db, elite):
    r = _cambiar(client, auth_headers, elite, ["1814", " 1815 ", "1814"], False)
    assert r.json() == {"cambiados": ["1814", "1815"], "apagados": ["1814", "1815"]}
    assert cps_apagados(db, elite) == {"1814", "1815"}
    # The cordón's click only changes what was still on.
    assert _cambiar(client, auth_headers, elite, ["1629", "1814", "1815"], False).json()["cambiados"] == ["1629"]
    # Nothing to change: no history row.
    assert _cambiar(client, auth_headers, elite, ["1629"], False).json()["cambiados"] == []
    assert _cambiar(client, auth_headers, elite, ["1814"], True).json() == {
        "cambiados": ["1814"],
        "apagados": ["1629", "1815"],
    }
    historial = client.get(f"{URL}/historial", headers=auth_headers).json()
    assert [(h["hace"], h["descripcion"]) for h in historial] == [
        (True, "Cañuelas (Cordón 3), CP 1814"),
        (False, "Pilar (Cordón 3), CP 1629"),
        (False, "Cañuelas (Cordón 3), 2 CP"),
    ]
    assert {(h["usuario"], h["logistica"]) for h in historial} == {(active_user.nombre, "Elite Inventada")}


def test_a_whole_big_cordon_goes_in_one_click(client, auth_headers, elite):
    cps = [str(n) for n in range(20000, 40000)]
    assert _cambiar(client, auth_headers, elite, cps, False).json()["cambiados"] == cps


def test_refuses_an_unknown_or_inactive_logistics_and_an_empty_cp(client, auth_headers, db, elite):
    inactiva = db.query(Logistica.id).filter(Logistica.activa.is_(False)).scalar()
    assert _cambiar(client, auth_headers, inactiva, ["1814"], False).status_code == 404
    assert _cambiar(client, auth_headers, 999999, ["1814"], False).status_code == 404
    assert _cambiar(client, auth_headers, elite, [" "], False).status_code == 422
    assert _cambiar(client, auth_headers, elite, [], False).status_code == 422


def test_the_barrio_by_hand_wins_and_can_go_back_to_mls(client, auth_headers, db, elite):
    def barrio(cp: str) -> tuple:
        [fila] = [
            c for c in client.get("/api/codigos-postales", headers=auth_headers).json() if c["codigo_postal"] == cp
        ]
        return fila["barrio"], fila["barrio_a_mano"], fila["cordon"]

    def escribir(cps: list[str], nombre):
        return client.put(
            "/api/codigos-postales/barrio", json={"codigos_postales": cps, "barrio": nombre}, headers=auth_headers
        )

    assert barrio("1430") == (None, False, None)
    assert escribir(["1430", "1814"], "  Villa   Urquiza ").json() == {"actualizados": 2}
    assert barrio("1430") == ("Villa Urquiza", True, None)
    assert barrio("1814") == ("Villa Urquiza", True, "Cordón 3")
    encontrados = client.get("/api/codigos-postales?search=urquiza", headers=auth_headers).json()
    assert {c["codigo_postal"] for c in encontrados} == {"1430", "1814"}
    assert escribir(["1814"], "").status_code == 200
    assert barrio("1814") == ("Cañuelas", False, "Cordón 3")
    assert escribir([" "], "X").status_code == 400


def test_renaming_a_whole_barrio_reaches_its_postal_codes_without_shipments(client, auth_headers, db, elite):
    # 1815 is Cañuelas too, but the list only shows the postal codes that had a shipment.
    cuerpo = {
        "codigos_postales": ["1814"],
        "barrio": "Cañuelas Centro",
        "barrio_entero": {"cordon": "Cordón 3", "barrio": "CANUELAS"},
    }
    r = client.put("/api/codigos-postales/barrio", json=cuerpo, headers=auth_headers)
    assert r.json() == {"actualizados": 2}
    barrios = {
        c["codigo_postal"]: c["barrio"] for c in client.get(URL, headers=auth_headers).json()["codigos_postales"]
    }
    assert barrios == {"1430": None, "1629": "Pilar", "1814": "Cañuelas Centro", "1815": "Cañuelas Centro"}


def test_the_history_names_a_barrio_nobody_registered_and_any_name_fits(client, auth_headers, db, elite):
    db.add(
        MercadoLibreOrderShipping(
            mlm_id=995, ml_logistic_type="self_service", mlzip_code="1900", mlcity_name="La Plata"
        )
    )
    db.add(CodigoPostalCordon(codigo_postal="1901", cordon="Cordón 3", localidad="Barrio Inventado " * 14))
    db.flush()
    assert _cambiar(client, auth_headers, elite, ["1900"], False).status_code == 200
    assert _cambiar(client, auth_headers, elite, ["1901"], False).status_code == 200
    historial = client.get(f"{URL}/historial", headers=auth_headers).json()
    assert historial[1]["descripcion"] == "La Plata (Sin cordón), CP 1900"
    assert historial[0]["descripcion"].startswith("Barrio Inventado") and len(historial[0]["descripcion"]) == 200
