"""Parcel size of an ML shipment from its products' GBP dimensions.

A shipment is one parcel: its volume and weight are the sums of each line's product times its quantity, and its
longest side is the longest side of any of its products. Each measure gets a size on its own and the parcel takes
the largest one: chico when volume <= chico_max_volumen_cm3 and weight <= chico_max_peso_kg, mediano when within the
mediano cutoffs, grande otherwise, and grande whenever a side is longer than grande_lado_cm.

GBP keeps weight in grams, sides in cm and volume in cm3 (`tb_item`). A product without weight or without volume
(and without the three sides to compute it) makes the whole shipment "sin_medidas".
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable, Optional

CHICO = "chico"
MEDIANO = "mediano"
GRANDE = "grande"
SIN_MEDIDAS = "sin_medidas"
TAMANOS = (CHICO, MEDIANO, GRANDE, SIN_MEDIDAS)


@dataclass(frozen=True)
class Cortes:
    chico_max_volumen_cm3: Decimal
    chico_max_peso_kg: Decimal
    mediano_max_volumen_cm3: Decimal
    mediano_max_peso_kg: Decimal
    grande_lado_cm: Decimal


@dataclass(frozen=True)
class MedidasProducto:
    peso_g: Optional[Decimal]
    volumen_cm3: Optional[Decimal]
    ancho_cm: Optional[Decimal]
    largo_cm: Optional[Decimal]
    alto_cm: Optional[Decimal]


@dataclass(frozen=True)
class Bulto:
    tamano: str
    volumen_cm3: Optional[Decimal]
    peso_kg: Optional[Decimal]
    lado_max_cm: Optional[Decimal]


def _positivo(valor) -> Optional[Decimal]:
    if valor is None:
        return None
    valor = Decimal(str(valor))
    return valor if valor > 0 else None


def _volumen(m: MedidasProducto) -> Optional[Decimal]:
    volumen = _positivo(m.volumen_cm3)
    if volumen is not None:
        return volumen
    lados = [_positivo(m.ancho_cm), _positivo(m.largo_cm), _positivo(m.alto_cm)]
    if all(lado is not None for lado in lados):
        return lados[0] * lados[1] * lados[2]
    return None


def medir_bulto(lineas: Iterable[tuple[Optional[MedidasProducto], int]]) -> tuple[Optional[Decimal], ...]:
    """(volume cm3, weight kg, longest side cm) of a parcel; volume and weight are None when any product lacks it."""
    volumen = Decimal(0)
    peso_g = Decimal(0)
    lado_max: Optional[Decimal] = None
    completo = True
    for medidas, cantidad in lineas:
        if medidas is None:
            completo = False
            continue
        v, p = _volumen(medidas), _positivo(medidas.peso_g)
        if v is None or p is None:
            completo = False
        else:
            volumen += v * cantidad
            peso_g += p * cantidad
        for lado in (medidas.ancho_cm, medidas.largo_cm, medidas.alto_cm):
            lado = _positivo(lado)
            if lado is not None and (lado_max is None or lado > lado_max):
                lado_max = lado
    if not completo:
        return None, None, lado_max
    return volumen, peso_g / 1000, lado_max


def clasificar(
    volumen_cm3: Optional[Decimal], peso_kg: Optional[Decimal], lado_max_cm: Optional[Decimal], cortes: Cortes
) -> str:
    """Size of one parcel: the largest of its volume, weight and longest-side sizes."""
    if lado_max_cm is not None and lado_max_cm > cortes.grande_lado_cm:
        return GRANDE
    if volumen_cm3 is None or peso_kg is None:
        return SIN_MEDIDAS
    if volumen_cm3 <= cortes.chico_max_volumen_cm3 and peso_kg <= cortes.chico_max_peso_kg:
        return CHICO
    if volumen_cm3 <= cortes.mediano_max_volumen_cm3 and peso_kg <= cortes.mediano_max_peso_kg:
        return MEDIANO
    return GRANDE


def bulto(lineas: Iterable[tuple[Optional[MedidasProducto], int]], cortes: Cortes) -> Bulto:
    volumen, peso_kg, lado = medir_bulto(list(lineas))
    return Bulto(clasificar(volumen, peso_kg, lado, cortes), volumen, peso_kg, lado)
