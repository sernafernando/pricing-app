"""The list of what would change in the notebook variants that existed before they followed their base, and its
application once the owner approved it (abm-variantes).

    python -m app.scripts.herencia_specs > lista.csv                 # reads only; the list's code goes to stderr
    python -m app.scripts.herencia_specs --aplicar CODE --respaldo rows.json

`--sin-base BASE_CODE` (repeatable) leaves a family out; apply with the same ones the list was made with. Applying
refuses when the list is no longer the approved one. The backup holds every row it touches, as they were.

Four kinds of rows are listed apart, and applying does not touch them: the leftover variants (`seguir.SOBRANTES_DE`),
which never start following their base; the variants a person made stop following it on the screen; the ones whose code
is not understood, which would lose the RAM, disk and system they have; and what the next pre-load changes in any notebook or PC by itself.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from dataclasses import astuple, dataclass, field
from pathlib import Path
from typing import Iterable, Optional

from sqlalchemy.orm import Session

from app.core.database import get_background_db
from app.services.producto_specs import store
from app.services.producto_specs.campos import NOTEBOOK
from app.services.producto_specs.seguir import Cambio, cambios_de, es_sobrante, soltadas_a_mano


class ListaDistinta(RuntimeError):
    """The data changed since the list was approved."""


@dataclass
class Lista:
    variantes: list[int] = field(default_factory=list)  # every variant that would start following its base
    tocadas: list[int] = field(default_factory=list)  # every row applying it reaches
    sobrantes: list[tuple] = field(default_factory=list)  # (base, code, description): listed apart, not touched
    cambios: list[Cambio] = field(default_factory=list)
    precarga: list[Cambio] = field(default_factory=list)  # what the pre-load changes by itself: not applied here
    sin_entender: list[tuple] = field(default_factory=list)  # (base, code, description): the code is not understood
    destildadas: list[tuple] = field(default_factory=list)  # (base, code, description): a person made them stop

    @property
    def huella(self) -> str:
        datos = json.dumps(
            [self.variantes, self.sobrantes, self.sin_entender, self.destildadas, [astuple(c) for c in self.cambios]],
            default=str,
            ensure_ascii=False,
        )
        return hashlib.sha256(datos.encode()).hexdigest()[:12]


def listar(db: Session, *, sin_bases: Iterable[str] = ()) -> Lista:
    """What following their base would change in the variants that do not yet. Writes and locks nothing."""
    afuera = set(sin_bases)
    notebooks = {p.item_id: p for p in store.productos(db) if p.tipo == NOTEBOOK}
    familias = store.familias_de(db, notebooks.values())
    raices = familias.raices()
    a_mano = soltadas_a_mano(db)
    lista = Lista()
    for c in store.calcular(db, solo_lectura=True):
        if c.actual is not None:
            lista.precarga += cambios_de(c, notebooks)
        if c.vinculo is None or c.actual is None or c.hereda:
            continue
        base = notebooks[raices[c.producto.item_id]].codigo
        apartada = (base, c.producto.codigo or str(c.producto.item_id), c.producto.descripcion)
        if es_sobrante(c.producto):
            lista.sobrantes.append(apartada)
        elif base in afuera:
            continue
        elif c.producto.item_id in a_mano:
            lista.destildadas.append(apartada)
        elif c.vinculo.dice is None:
            lista.sin_entender.append(apartada)
        else:
            lista.variantes.append(c.producto.item_id)
    lista.variantes.sort()
    lista.sobrantes.sort(key=str)
    lista.sin_entender.sort(key=str)
    lista.destildadas.sort(key=str)
    for c in store.calcular(db, lista.variantes, solo_lectura=True, heredan=lista.variantes):
        if c.vinculo is None or c.actual is None:
            continue
        lista.tocadas.append(c.producto.item_id)
        lista.cambios += cambios_de(c, notebooks)
    for cambios in (lista.cambios, lista.precarga):
        cambios.sort(key=lambda c: (c.base or "", c.codigo or "", c.campo))
    return lista


def aplicar(db: Session, huella: str, *, sin_bases: Iterable[str] = (), respaldo: Optional[Path] = None) -> Lista:
    """Make the approved variants follow their base, after writing `respaldo`. The caller commits."""
    # Nobody edits a family between the check, the backup and the change.
    raices = store.familias_de(db).raices()
    store.filas(db, {*raices, *raices.values()}, bloquear=True)
    lista = listar(db, sin_bases=sin_bases)
    if lista.huella != huella:
        raise ListaDistinta(f"la lista de ahora es {lista.huella}, no {huella}")
    if respaldo:
        with respaldo.open("x", encoding="utf-8") as salida:  # never over another backup
            json.dump(store.filas(db, lista.tocadas), salida, default=str, ensure_ascii=False)
    store.activar_herencia(db, lista.variantes)
    return lista


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sin-base", action="append", default=[], metavar="CODIGO")
    parser.add_argument("--aplicar", metavar="CODE")
    parser.add_argument("--respaldo", type=Path)
    args = parser.parse_args()
    if args.aplicar and not args.respaldo:
        parser.error("--aplicar necesita --respaldo")
    with get_background_db() as db:
        if args.aplicar:
            lista = aplicar(db, args.aplicar, sin_bases=args.sin_base, respaldo=args.respaldo)
            db.commit()
        else:
            lista = listar(db, sin_bases=args.sin_base)
            salida = csv.writer(sys.stdout)
            salida.writerow((*Cambio.__dataclass_fields__, "cuando"))
            salida.writerows((*astuple(c), "al aplicar la lista") for c in lista.cambios)
            salida.writerows((*astuple(c), "sola, en la próxima precarga") for c in lista.precarga)
            salida.writerows((*s, "", "", "", "", "", "sobrante: no sigue a la base") for s in lista.sobrantes)
            salida.writerows((*s, "", "", "", "", "", "sin entender: no sigue a la base") for s in lista.sin_entender)
            salida.writerows(
                (*s, "", "", "", "", "", "destildada por una persona: no sigue a la base") for s in lista.destildadas
            )
    destildadas = ", ".join(codigo for _, codigo, _ in lista.destildadas) or "ninguna"
    sin_entender = ", ".join(codigo for _, codigo, _ in lista.sin_entender) or "ninguna"
    print(
        f"{'aplicada' if args.aplicar else 'lista'} {lista.huella}: {len(lista.variantes)} variantes, "
        f"{len(lista.cambios)} cambios, {len(lista.precarga)} de la precarga, "
        f"{len(lista.sobrantes)} sobrantes, sin entender: {sin_entender}; destildadas: {destildadas}",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
