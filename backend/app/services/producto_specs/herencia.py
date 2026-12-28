"""The one rule a notebook variant's specs follow (abm-variantes, owner's rules 4-8 and 12), pure: no database.

What comes after the "-" of its code is what differs from the base; everything else, Windows included, is the base's.
  * a field the code names: the code's value (origin `codigo`);
  * any other field: the base's, a "no aplica" too (origin `base`: complete even when it is empty);
  * a field the base has empty: the variant keeps its own, unless its own component is another one (an edition of
    another system, a model of another processor);
  * the product's own GBP title says FreeDOS: it is FreeDOS, whatever the base says; and when its code says Windows the
    two contradict each other: the system stays empty until a person loads it;
  * a code that is not understood: RAM, disk and system are only what a person loaded, else empty.
"""

from __future__ import annotations

from typing import Any, Mapping

from app.services.producto_specs.campos import (
    FREEDOS,
    NOTEBOOK,
    ORIGEN_BASE,
    ORIGEN_CODIGO,
    ORIGENES_A_MANO,
    ORIGEN_NO_APLICA,
    PLACA_DE_VIDEO,
    PROCESADOR,
    SISTEMA_OPERATIVO,
    campos_de,
    clave,
)
from app.services.producto_specs.familias import CAMPOS_DEL_CODIGO, CAMPOS_DEL_SISTEMA, Vinculo
from app.services.producto_specs.normalize import mismo_modelo

# Groups whose fields describe one component: an own value fills a gap of the base only when it is the same one.
_UN_COMPONENTE = (PROCESADOR, SISTEMA_OPERATIVO, PLACA_DE_VIDEO)


def no_aplica(valor: Any, origen: str | None) -> bool:
    """The field does not apply: marked by hand, or inherited empty from a base where it is."""
    return origen == ORIGEN_NO_APLICA or (origen == ORIGEN_BASE and valor is None)


def componentes_distintos(tipo: str, uno: Mapping[str, Any], otro: Mapping[str, Any]) -> set[str]:
    """The groups (processor, system, graphics) in which the two describe a different component. The model alone says
    which processor it is: its line is often written wrong ("Core i5" 225U)."""
    distintos = {
        c.grupo
        for c in campos_de(tipo)
        if c.grupo in _UN_COMPONENTE
        and uno.get(c.nombre) is not None
        and otro.get(c.nombre) is not None
        and clave(str(uno[c.nombre])) != clave(str(otro[c.nombre]))
    }
    if uno.get("cpu_modelo") and otro.get("cpu_modelo") and mismo_modelo(uno["cpu_modelo"], otro["cpu_modelo"]):
        distintos.discard(PROCESADOR)
    return distintos


def heredar(
    vinculo: Vinculo,
    base: tuple[Mapping[str, Any], Mapping[str, str]],
    propio: tuple[Mapping[str, Any], Mapping[str, str]],
    *,
    freedos: bool = False,
) -> tuple[dict[str, Any], dict[str, str]]:
    """The variant's (values, origins) from its base's and its own (what its sources and a person say).
    `freedos`: the variant's own GBP title says FreeDOS."""
    base_valores, base_origenes = base
    valores, origenes = propio
    values: dict[str, Any] = {campo: None for campo in valores}
    out: dict[str, str] = {}
    dice = vinculo.dice or {}
    editables = vinculo.editables(freedos)
    # Its own title decides the system, unless the base already says the same.
    sistema_propio = freedos and base_valores.get("so_nombre") != FREEDOS
    otro = componentes_distintos(NOTEBOOK, base_valores, valores)
    for campo in campos_de(NOTEBOOK):
        nombre = campo.nombre
        if nombre in editables and origenes.get(nombre) in ORIGENES_A_MANO:
            values[nombre], out[nombre] = valores.get(nombre), origenes[nombre]
            continue
        if nombre in CAMPOS_DEL_SISTEMA and (sistema_propio or vinculo.contradice(freedos)):
            if not vinculo.contradice(freedos) and nombre in origenes:
                values[nombre], out[nombre] = valores.get(nombre), origenes[nombre]
            continue
        if nombre in dice:
            values[nombre], out[nombre] = dice[nombre], ORIGEN_CODIGO
            continue
        if nombre in CAMPOS_DEL_CODIGO and vinculo.dice is None and not (freedos and nombre in CAMPOS_DEL_SISTEMA):
            continue
        if base_valores.get(nombre) is not None or no_aplica(None, base_origenes.get(nombre)):
            values[nombre], out[nombre] = base_valores.get(nombre), ORIGEN_BASE
            continue
        if campo.grupo not in otro and nombre in origenes:
            values[nombre], out[nombre] = valores.get(nombre), origenes[nombre]
    return values, out
