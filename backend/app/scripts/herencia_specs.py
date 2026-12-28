"""The list of what would change in the notebook variants that existed before they followed their base, and its
application once the owner approved it (abm-variantes).

    python -m app.scripts.herencia_specs > lista.csv                 # reads only; the list's code goes to stderr
    python -m app.scripts.herencia_specs --aplicar CODE --respaldo rows.json

`--sin-base BASE_CODE` (repeatable) leaves a family out; apply with the same ones the list was made with. Applying
refuses when the list is no longer the approved one. The backup holds every row it touches, as they were.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from dataclasses import astuple, dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

from sqlalchemy.orm import Session

from app.core.database import get_background_db
from app.services.producto_specs import store
from app.services.producto_specs.campos import NOTEBOOK, campos_de


class ListaDistinta(RuntimeError):
    """The data changed since the list was approved."""


@dataclass(frozen=True)
class Cambio:
    base: Optional[str]
    codigo: Optional[str]
    descripcion: Optional[str]
    campo: str
    hoy: Any
    nuevo: Any
    origen_hoy: Optional[str]
    origen: Optional[str]


@dataclass
class Lista:
    variantes: list[int] = field(default_factory=list)  # every variant that would start following its base
    cambios: list[Cambio] = field(default_factory=list)
    sin_entender: list[str] = field(default_factory=list)  # codes that are not understood: a person loads them

    @property
    def huella(self) -> str:
        datos = json.dumps([self.variantes, [astuple(c) for c in self.cambios]], default=str, ensure_ascii=False)
        return hashlib.sha256(datos.encode()).hexdigest()[:12]


def listar(db: Session, *, sin_bases: Iterable[str] = ()) -> Lista:
    """What following their base would change in the variants that do not yet. Writes and locks nothing."""
    afuera = set(sin_bases)
    notebooks = {p.item_id: p for p in store.productos(db) if p.tipo == NOTEBOOK}
    familias = store.familias_de(db, notebooks.values())
    raices = familias.raices()
    pendientes = {
        c.producto.item_id
        for c in store.calcular(db, raices, solo_lectura=True)
        if c.vinculo
        and c.actual
        and not c.actual["hereda"]
        and notebooks[raices[c.producto.item_id]].codigo not in afuera
    }
    lista = Lista(variantes=sorted(pendientes))
    for c in store.calcular(db, pendientes, solo_lectura=True, heredan=pendientes):
        if c.producto.item_id not in pendientes:
            continue
        if c.vinculo.dice is None:
            lista.sin_entender.append(c.producto.codigo or str(c.producto.item_id))
        origenes = c.actual.get("origenes") or {}
        for campo in campos_de(NOTEBOOK):
            hoy, nuevo = (store.numero_json(v.get(campo.nombre)) for v in (c.actual, c.values))
            if hoy != nuevo:
                lista.cambios.append(
                    Cambio(
                        notebooks[c.vinculo.base].codigo,
                        c.producto.codigo,
                        c.producto.descripcion,
                        campo.nombre,
                        hoy,
                        nuevo,
                        origenes.get(campo.nombre),
                        c.origenes.get(campo.nombre),
                    )
                )
    lista.cambios.sort(key=lambda c: (c.base or "", c.codigo or "", c.campo))
    lista.sin_entender.sort()
    return lista


def aplicar(db: Session, huella: str, *, sin_bases: Iterable[str] = ()) -> Lista:
    """Make the approved variants follow their base. The caller commits."""
    lista = listar(db, sin_bases=sin_bases)
    if lista.huella != huella:
        raise ListaDistinta(f"la lista de ahora es {lista.huella}, no {huella}")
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
        lista = listar(db, sin_bases=args.sin_base)
        if args.aplicar:
            rows = store.filas(db, lista.variantes)
            with args.respaldo.open("x", encoding="utf-8") as salida:  # never over another backup
                json.dump(rows, salida, default=str, ensure_ascii=False)
            aplicar(db, args.aplicar, sin_bases=args.sin_base)
            db.commit()
        else:
            salida = csv.writer(sys.stdout)
            salida.writerow(Cambio.__dataclass_fields__)
            salida.writerows(astuple(c) for c in lista.cambios)
    print(
        f"{'aplicada' if args.aplicar else 'lista'} {lista.huella}: {len(lista.variantes)} variantes, "
        f"{len(lista.cambios)} cambios, sin entender: {', '.join(lista.sin_entender) or 'ninguna'}",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
