"""Which notebook is the base of which, and what the end of a variant's code says (abm-variantes S1, S2, S4).

A notebook whose code is another notebook's code + "-" + something is a variant of it, and that something is what
differs from the base. With several candidates the shortest code is the base ("X-16WH" belongs to "X", not to "X-16").
When the code does not say it, the ERP combo does, with Auditoría de stock's rule (`combos.clases`): a
notebook combo with one notebook component is a variant of that notebook (with two, of the most expensive one). What
comes after the "-" of such a code is read too: "199251770203-24WP" is 24 GB and Windows Pro, whatever its base's code.

Only notebooks have variants: a PC is one product even when it is built as a combo of its parts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Iterable, Mapping, Optional

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from app.services.combos.clases import VARIANTE, classify_combos, erp_categories_select

# The fields a code can name. In a variant whose code is not understood, a person loads them.
CAMPOS_DEL_SISTEMA = ("so_nombre", "so_edicion")
CAMPOS_DEL_CODIGO = ("ram_gb", "disco_gb", *CAMPOS_DEL_SISTEMA)

_SUFIJO = re.compile(r"(?P<ram>16|24|32|40|64)?(?P<disco>1T|512G?)?(?P<so>WH|WP)?", re.IGNORECASE)
_DISCO_GB = {"1T": 1024, "512": 512, "512G": 512}
_EDICION = {"WH": "Home", "WP": "Pro"}


def leer_sufijo(sufijo: Optional[str]) -> Optional[dict[str, Any]]:
    """The specs named by the end of a variant's code, or None when any part of it is unknown (never guessed)."""
    match = _SUFIJO.fullmatch(sufijo or "")
    if not match or not match.group(0):
        return None
    specs: dict[str, Any] = {}
    if match["ram"]:
        specs["ram_gb"] = int(match["ram"])
    if match["disco"]:
        specs["disco_gb"] = _DISCO_GB[match["disco"].upper()]
    if match["so"]:
        specs.update(so_nombre="Windows", so_edicion=_EDICION[match["so"].upper()])
    return specs


@dataclass(frozen=True)
class Vinculo:
    """A variant's tie to its base. `dice`: what its code names; None when the code is not understood."""

    base: int
    sufijo: Optional[str]  # None: the base comes from the combo and the code says nothing that can be read
    dice: Optional[dict[str, Any]] = field(default=None, hash=False)

    def contradice(self, freedos: bool) -> bool:
        """The code says Windows and the product's own GBP title says FreeDOS (`freedos`): a person decides."""
        return freedos and "so_nombre" in (self.dice or {})

    def editables(self, freedos: bool) -> list[str]:
        """What a person can load in this variant: what its code fails to say, and the system its title settles."""
        if self.dice is None:
            return list(CAMPOS_DEL_CODIGO)
        return list(CAMPOS_DEL_SISTEMA) if freedos else []

    def fijos(self, freedos: bool) -> list[str]:
        """The fields a correction of the base does not change."""
        propios = {*(self.dice or {}), *self.editables(freedos)}
        return [c for c in CAMPOS_DEL_CODIGO if c in propios]


class Familias:
    """The variant -> base ties of a set of notebooks, without cycles."""

    def __init__(self, vinculos: Mapping[int, Vinculo]) -> None:
        self._vinculos = {i: v for i, v in vinculos.items() if _raiz(i, vinculos) is not None}
        self._hijos: dict[int, list[int]] = {}
        for variante, vinculo in self._vinculos.items():
            self._hijos.setdefault(vinculo.base, []).append(variante)

    def vinculo(self, item_id: int) -> Optional[Vinculo]:
        return self._vinculos.get(item_id)

    def raices(self) -> dict[int, int]:
        """variant -> the notebook at the root of its family (a combo built on another variant has a longer way)."""
        return {i: _raiz(i, self._vinculos) for i in self._vinculos}

    def descendientes(self, item_id: int) -> list[int]:
        """Its variants, and theirs, each one after its own base."""
        out: list[int] = []
        pendientes = [item_id]
        while pendientes:
            hijos = self._hijos.get(pendientes.pop(0), [])
            out += hijos
            pendientes += hijos
        return out

    def profundidad(self, item_id: int) -> int:
        n = 0
        while (vinculo := self._vinculos.get(item_id)) is not None:
            item_id, n = vinculo.base, n + 1
        return n


def _raiz(item_id: int, vinculos: Mapping[int, Vinculo]) -> Optional[int]:
    """The root base of a variant; None when the ties go around in a cycle, which then stays a product of its own."""
    seen = {item_id}
    base = vinculos[item_id].base
    while base in vinculos:
        if base in seen:
            return None
        seen.add(base)
        base = vinculos[base].base
    return base


def _por_codigo(codigos: Mapping[int, Optional[str]]) -> dict[int, Vinculo]:
    por_codigo: dict[str, int] = {}
    for item_id in sorted(codigos):  # a repeated code belongs to its first item
        if codigos[item_id]:
            por_codigo.setdefault(codigos[item_id].strip().upper(), item_id)
    out: dict[int, Vinculo] = {}
    for item_id, codigo in codigos.items():
        partes = (codigo or "").strip().split("-")
        for corte in range(1, len(partes)):
            base = por_codigo.get("-".join(partes[:corte]).upper())
            if base is not None and base != item_id:
                sufijo = "-".join(partes[corte:])
                out[item_id] = Vinculo(base, sufijo, leer_sufijo(sufijo))
                break
    return out


def _por_combo(db: Session, ids: set[int]) -> dict[int, int]:
    components: dict[int, list[tuple[int, Decimal]]] = {}
    rows = db.execute(
        text(
            "SELECT combo_item_id, componente_item_id, cantidad FROM combo_componentes "
            "WHERE combo_item_id IN :ids AND cantidad > 0"
        ).bindparams(bindparam("ids", expanding=True)),
        {"ids": sorted(ids) or [-1]},
    ).all()
    for combo, item, qty in rows:
        components.setdefault(combo, []).append((item, Decimal(qty)))
    involved = sorted(set(components) | {item for parts in components.values() for item, _ in parts})
    if not involved:
        return {}
    categories = {i: (cat, sub) for i, cat, sub in db.execute(erp_categories_select(involved)).all()}
    costs = dict(
        db.execute(
            text("SELECT item_id, costo FROM productos_erp WHERE item_id IN :ids").bindparams(
                bindparam("ids", expanding=True)
            ),
            {"ids": involved},
        ).all()
    )
    return {
        combo: kind.base
        for combo, kind in classify_combos(components, categories, costs).items()
        if kind.kind == VARIANTE and kind.base in ids and kind.base != combo
    }


def _de_combo(base: int, codigo: Optional[str]) -> Vinculo:
    """The code does not start with the base's, but what comes after its "-" still says what differs, when it reads."""
    sufijo = (codigo or "").strip().partition("-")[2]
    dice = leer_sufijo(sufijo)
    return Vinculo(base, sufijo if dice else None, dice)


def cargar(db: Session, notebooks: Iterable[tuple[int, Optional[str]]]) -> Familias:
    """The families among `notebooks`: (item_id, code) of every notebook of the ERP."""
    codigos = dict(notebooks)
    vinculos = {i: _de_combo(base, codigos[i]) for i, base in _por_combo(db, set(codigos)).items()}
    vinculos.update(_por_codigo(codigos))
    return Familias(vinculos)
