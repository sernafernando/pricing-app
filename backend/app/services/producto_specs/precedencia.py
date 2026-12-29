"""Which value each spec of a product takes when its sources differ (owner, 29/12), pure: no database.

The sources come in order and the first one that says a field wins, with two exceptions:
  * a component is never half of one and half of another: a source that names another processor, system or video card
    than the one already taken gives nothing of it, so there is never a "FreeDOS Pro";
  * a value that says the same as another one but less precisely never replaces it (`mas_preciso`).
What the row already has is one more source, so nothing is emptied because an ad or a title stopped saying it.
"""

from __future__ import annotations

import re
from decimal import Decimal
from itertools import combinations
from typing import Any, Iterable, Mapping

from app.services.producto_specs.campos import (
    CAMPOS,
    FREEDOS,
    FUENTE,
    GABINETE,
    MOTHER,
    ORIGENES_A_MANO,
    PLACA_DE_VIDEO,
    POR_NOMBRE,
    PROCESADOR,
    REFRIGERACION,
    SISTEMA_OPERATIVO,
    clave,
)
from app.services.producto_specs.normalize import linea_mejor, mismo_modelo

Valores = Mapping[str, Any]
Fuente = tuple[Mapping[str, str], Valores]  # (the origin of each field, its value)

# What names each component. A field that is not here (video memory, watts, edition) only describes it.
_IDENTIDAD = {
    PROCESADOR: ("cpu_marca", "cpu_linea", "cpu_modelo"),
    SISTEMA_OPERATIVO: ("so_nombre",),
    PLACA_DE_VIDEO: ("gpu_tipo", "gpu_marca", "gpu_modelo"),
    GABINETE: ("gabinete_marca", "gabinete_modelo"),
    FUENTE: ("fuente_marca", "fuente_modelo"),
    MOTHER: ("mother_marca", "mother_modelo"),
    REFRIGERACION: ("refrigeracion_marca", "refrigeracion_modelo"),
}
_CAMPOS_DEL_GRUPO: dict[str, list[str]] = {}
for _campo in CAMPOS:
    _CAMPOS_DEL_GRUPO.setdefault(_campo.grupo, []).append(_campo.nombre)
# What the GBP title decides even against ads that all agree (owner, 29/12).
_DEL_TITULO = {"ram_gb", "disco_gb", "so_nombre", "so_edicion"}
_SOLO_LUZ = ("led", "lcd")  # the backlight nearly every screen has, not a kind of panel
_REDONDEAN_15_6 = (Decimal(15), Decimal("15.5"))


def mas_preciso(campo: str, valor: Any, vago: Any) -> bool:
    """`valor` says what `vago` says, with more detail: a panel over "LED", 15.6 inches over 15, LPDDR5 over DDR5."""
    if valor is None or vago is None:
        return False
    if campo == "pantalla_panel":
        return clave(vago) in _SOLO_LUZ and clave(valor) not in _SOLO_LUZ
    if campo == "pantalla_pulgadas":
        return Decimal(str(valor)) == Decimal("15.6") and vago in _REDONDEAN_15_6
    if campo == "ram_tipo":
        return re.fullmatch(rf"lp{re.escape(clave(vago))}x?", clave(valor)) is not None
    return False


def _distintos(uno: Any, otro: Any) -> bool:
    if uno is None or otro is None:
        return False
    return clave(uno) != clave(otro) if isinstance(uno, str) and isinstance(otro, str) else uno != otro


def otro_componente(grupo: str, uno: Valores, otro: Valores) -> bool:
    """The two name different components of this group (the same processor may be written shorter)."""
    if grupo == PROCESADOR and uno.get("cpu_modelo") and otro.get("cpu_modelo"):
        return not mismo_modelo(uno["cpu_modelo"], otro["cpu_modelo"])
    return any(_distintos(uno.get(c), otro.get(c)) for c in _IDENTIDAD.get(grupo, ()))


def sin_contradecir(specs: Valores, manda: Valores) -> dict:
    """`specs` without what `manda` contradicts, a whole component when it is another one; all the rest stays."""
    fuera = {c for c, v in specs.items() if c in POR_NOMBRE and _distintos(v, manda.get(c))}
    fuera -= {c for c in fuera if mas_preciso(c, specs[c], manda[c])}
    if specs.get("cpu_modelo") and manda.get("cpu_modelo") and mismo_modelo(specs["cpu_modelo"], manda["cpu_modelo"]):
        fuera.discard("cpu_modelo")
        if linea_mejor(specs, manda):
            fuera.discard("cpu_linea")
    for grupo in _IDENTIDAD:
        if otro_componente(grupo, specs, manda):
            fuera.update(_CAMPOS_DEL_GRUPO[grupo])
    return {c: v for c, v in specs.items() if c not in fuera}


def en_disputa(avisos: Iterable[Valores]) -> set[str]:
    """The fields the ads contradict each other on. The same said with less detail is not a contradiction."""
    distintos: list[Valores] = []
    for aviso in avisos:
        if aviso not in distintos:
            distintos.append(aviso)
    return {
        campo
        for uno, otro in combinations(distintos, 2)
        for campo in (uno.keys() - sin_contradecir(uno, otro).keys())
        & (otro.keys() - sin_contradecir(otro, uno).keys())
    }


def lo_que_decide(titulo: Valores, avisos: Iterable[Valores]) -> dict:
    """What the GBP title says of the fields it decides: RAM and disk size, the system, and any other one the ads
    contradict each other on, with its whole component."""
    decide = _DEL_TITULO | en_disputa(avisos)
    for grupo, identidad in _IDENTIDAD.items():
        if decide & set(identidad):
            decide |= set(_CAMPOS_DEL_GRUPO[grupo])
    return {c: v for c, v in titulo.items() if c in decide}


def lo_que_decide_ante_una_cerrada(titulo: Valores, decide: Valores, cerrada: Valores, vivas: list[Valores]) -> dict:
    """What the title says against an ad that is closed: everything but what a live ad says too, a whole component when
    the live one backs all that the title contradicts of it. `decide`: what the title decides anyway."""
    contradice = {c for c, v in cerrada.items() if _distintos(v, titulo.get(c))}
    respaldos = [{c for c, v in viva.items() if v is not None} - en_disputa([cerrada, viva]) for viva in vivas]
    respaldado: set[str] = set()
    for grupo, campos in _CAMPOS_DEL_GRUPO.items():
        identidad = contradice & set(_IDENTIDAD.get(grupo, ()))
        if identidad and any(identidad <= r for r in respaldos):
            respaldado |= set(campos)
        elif not identidad:
            respaldado |= {c for c in contradice & set(campos) if any(c in r for r in respaldos)}
    return {c: v for c, v in titulo.items() if c in decide or c not in respaldado}


def sin_contradecir_el_titulo(specs: Valores, titulo: Valores) -> dict:
    """The same, against a GBP title: "FHD" there is the usual short name of a 1920x1200 screen too."""
    if specs.get("pantalla_resolucion") == "1920x1200" and titulo.get("pantalla_resolucion") == "1920x1080":
        titulo = {c: v for c, v in titulo.items() if c != "pantalla_resolucion"}
    return sin_contradecir(specs, titulo)


def elegir(
    fuentes: Iterable[Fuente], si_falta: Fuente, aplicables: Iterable[str]
) -> tuple[dict[str, Any], dict[str, str]]:
    """(values, origins) of the first source that says each field. A source says a field when it gives its origin: an
    empty value a person left is a value too, and stays though the product's type changes. `si_falta`: the last source,
    only for the fields nobody says."""
    aplicables = set(aplicables)
    values: dict[str, Any] = {}
    origenes: dict[str, str] = {}
    for fuente in (*fuentes, si_falta):
        origen, dice = fuente
        for grupo, campos in _CAMPOS_DEL_GRUPO.items():
            if otro_componente(grupo, values, dice):
                continue
            for campo in campos:
                if campo not in origen or (campo not in aplicables and origen[campo] not in ORIGENES_A_MANO):
                    continue
                fijo = fuente is si_falta or origenes.get(campo) in ORIGENES_A_MANO
                if campo not in values or (not fijo and mas_preciso(campo, dice.get(campo), values[campo])):
                    values[campo], origenes[campo] = dice.get(campo), origen[campo]
    freedos_sin_edicion(values, origenes)
    return values, origenes


def freedos_sin_edicion(values: dict[str, Any], origenes: dict[str, str]) -> None:
    """The edition is Windows': a FreeDOS has none, unless a person wrote it."""
    if values.get("so_nombre") == FREEDOS and values.get("so_edicion") is not None:
        if origenes.get("so_edicion") not in ORIGENES_A_MANO:
            values["so_edicion"] = None
            origenes.pop("so_edicion", None)
