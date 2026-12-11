"""Parcel size rule (owner, 2026-12-11): chico <= 4.000 cm3 and <= 1 kg; mediano <= 20.000 cm3 and <= 5 kg; grande the
rest; any side > 60 cm is grande; the largest category wins."""

from decimal import Decimal as D

import pytest

from app.services.preparacion_etiquetas.clasificacion import (
    CHICO,
    GRANDE,
    MEDIANO,
    SIN_MEDIDAS,
    Cortes,
    MedidasProducto,
    bulto,
    clasificar,
)

CORTES = Cortes(D(4000), D(1), D(20000), D(5), D(60))


@pytest.mark.parametrize(
    "volumen,peso,lado,esperado",
    [
        (D(4000), D(1), D(20), CHICO),  # both at the chico limit
        (D("4000.01"), D(1), D(20), MEDIANO),  # volume just over chico
        (D(4000), D("1.001"), D(20), MEDIANO),  # weight just over chico wins over a chico volume
        (D(20000), D(5), D(40), MEDIANO),  # both at the mediano limit
        (D("20000.01"), D(1), D(40), GRANDE),
        (D(100), D("5.001"), D(10), GRANDE),  # heavy but tiny: weight wins
        (D(100), D("0.1"), D(60), CHICO),  # a 60 cm side is still allowed
        (D(100), D("0.1"), D("60.01"), GRANDE),  # any side over 60 cm is grande
        (None, None, None, SIN_MEDIDAS),
        (None, None, D(61), GRANDE),  # a long side is grande even without volume/weight
    ],
)
def test_clasificar_limites(volumen, peso, lado, esperado):
    assert clasificar(volumen, peso, lado, CORTES) == esperado


def test_el_bulto_suma_cada_linea_por_su_cantidad():
    # 3 units of 1.500 cm3 / 400 g = 4.500 cm3 / 1,2 kg -> mediano, though one unit alone is chico.
    m = MedidasProducto(peso_g=D(400), volumen_cm3=D(1500), ancho_cm=D(10), largo_cm=D(15), alto_cm=D(10))
    assert bulto([(m, 1)], CORTES).tamano == CHICO
    b = bulto([(m, 3)], CORTES)
    assert (b.tamano, b.volumen_cm3, b.peso_kg, b.lado_max_cm) == (MEDIANO, D(4500), D("1.2"), D(15))


def test_sin_volumen_usa_los_tres_lados():
    m = MedidasProducto(peso_g=D(100), volumen_cm3=None, ancho_cm=D(10), largo_cm=D(10), alto_cm=D(10))
    assert bulto([(m, 1)], CORTES).volumen_cm3 == D(1000)


def test_un_producto_sin_medidas_deja_al_envio_sin_medidas():
    con = MedidasProducto(peso_g=D(100), volumen_cm3=D(100), ancho_cm=None, largo_cm=None, alto_cm=None)
    sin_peso = MedidasProducto(peso_g=D(0), volumen_cm3=D(100), ancho_cm=None, largo_cm=None, alto_cm=None)
    assert bulto([(con, 1), (sin_peso, 1)], CORTES).tamano == SIN_MEDIDAS
    assert bulto([(con, 1), (None, 1)], CORTES).tamano == SIN_MEDIDAS
