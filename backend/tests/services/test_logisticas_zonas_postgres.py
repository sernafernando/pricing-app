"""The contract other screens read: which postal codes a logistics does not do, and the zone of a postal code."""

from __future__ import annotations

import pytest

from app.models.codigo_postal_cordon import CodigoPostalCordon
from app.models.logistica import Logistica
from app.models.logistica_cp_apagado import LogisticaCpApagado
from app.services.logisticas_zonas import barrio_de, clave_barrio, cps_apagados, zonas_de_cps
from tests.routers._pg_app import engine  # noqa: F401 - the fixture, by name


@pytest.mark.parametrize(
    "manual, localidad, esperado",
    [
        (None, "Balvanera", "Balvanera"),
        (None, "  LA   BOCA ", "La Boca"),
        (None, "Capital Federal", None),
        (None, "C.A.B.A.", None),
        (None, None, None),
        ("Once", "Balvanera", "Once"),
        ("  ", "Balvanera", "Balvanera"),
        ("Capital Federal", None, "Capital Federal"),  # by hand, it is what somebody wants
    ],
)
def test_the_barrio_is_the_written_one_or_mls_unless_it_is_the_whole_city(manual, localidad, esperado):
    assert barrio_de(manual, localidad) == esperado


def test_one_barrio_whatever_its_accents_and_capitals():
    assert clave_barrio(" CAÑUELAS") == clave_barrio("Canuelas") == "canuelas"


@pytest.mark.postgres
def test_only_what_is_turned_off_and_only_of_that_logistics(db):
    elite, otra = Logistica(nombre="Elite Inventada"), Logistica(nombre="Otra Inventada")
    db.add_all([elite, otra, CodigoPostalCordon(codigo_postal="1814", cordon="Cordón 3", localidad="CAÑUELAS")])
    db.flush()
    assert cps_apagados(db, elite.id) == frozenset()
    db.add(LogisticaCpApagado(logistica_id=elite.id, codigo_postal="1814"))
    db.flush()
    assert cps_apagados(db, elite.id) == {"1814"}
    assert cps_apagados(db, otra.id) == frozenset()
    assert zonas_de_cps(db, ["1814", "9999"]) == {"1814": ("Cordón 3", "Cañuelas"), "9999": (None, None)}
    assert zonas_de_cps(db, []) == {}
