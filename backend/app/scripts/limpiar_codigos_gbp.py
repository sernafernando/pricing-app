"""One-off cleanup of the product codes stored with the spaces GBP had at their start or end (handoffs/
ean-con-espacios-tarea.md; owner 30/12). The syncs clean them on the way in (`clean_code`); this cleans what was stored
before. Only the edges: a space in the middle is part of the code and stays.

`productos_erp` is not here: the product sync rewrites it by itself once the entry fix is deployed. While it still has
one of these codes, `--aplicar` refuses to run, because GBP's copy would get dirty again.

    python app/scripts/limpiar_codigos_gbp.py
        dry-run (default) of GBP's item copy and our own tables: each value before and after, and the code of the plan
    python app/scripts/limpiar_codigos_gbp.py --ventas
        dry-run of the sales copies only (metrics and lines of past sales): a separate decision, and after the first one,
        because the new sales copy the code from GBP's item copy
    ... --aplicar --codigo <code of the dry-run>
        writes exactly that plan in one transaction, with a copy of every value in codigos_gbp_backup_<YYYYMMDDHHMMSS>;
        refuses when the data changed since the dry-run or two products would end with the same code
    python app/scripts/limpiar_codigos_gbp.py --deshacer codigos_gbp_backup_<...>
        puts the values back, except those that changed since

It changes the code and nothing else: no amount, no product, no date. Run in prod only with the owner's OK.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

backend_dir = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_dir))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.utils.text import CODE_EDGES, clean_code  # noqa: E402

# (table, column, key columns)
DATOS = (
    ("tb_item", "item_code", ("comp_id", "item_id")),
    ("rma_caso_items", "ean", ("id",)),
    ("rma_control_deposito_items", "ean", ("id",)),
    ("markups_tienda_producto", "codigo", ("id",)),
    ("calculos_pricing", "ean", ("id",)),
)
VENTAS = (
    ("ml_ventas_metricas", "codigo", ("id",)),
    ("ventas_ml", "codigo_item", ("id_venta",)),
    ("tplink_ventas_metricas", "codigo", ("id",)),
    ("ventas_fuera_ml_metricas", "codigo", ("id",)),
    ("ventas_tienda_nube_metricas", "codigo", ("id",)),
    ("ventas_fuera_operacion_lineas", "codigo", ("id",)),
)
_CLAVES = {(tabla, columna): clave for tabla, columna, clave in DATOS + VENTAS}
_BACKUP = re.compile(r"^codigos_gbp_backup_\d{14}$")
# Anything but a visible ASCII character at an edge: a wide net for the database, `clean_code` decides.
_SOSPECHOSO = "'^[^!-~]|[^!-~]$'"


class NoSePuede(Exception):
    """Nothing was written, and why."""


@dataclass(frozen=True)
class Cambio:
    tabla: str
    columna: str
    clave: tuple[int, ...]
    antes: str
    despues: str


def planear(db: Session, tablas: Sequence[tuple[str, str, tuple[str, ...]]]) -> list[Cambio]:
    plan = []
    for tabla, columna, clave in tablas:
        columnas = ", ".join(clave)
        filas = db.execute(
            text(f"SELECT {columna}, {columnas} FROM {tabla} WHERE {columna} ~ {_SOSPECHOSO} ORDER BY {columnas}")
        )
        for valor, *numeros in filas:
            limpio = clean_code(valor)
            if limpio != valor:
                plan.append(Cambio(tabla, columna, tuple(numeros), valor, limpio))
    return plan


def choques(db: Session, plan: Sequence[Cambio]) -> list[tuple[str, int, int]]:
    """(clean code, item, the other item that has it): two products would end with the same code."""
    items = {c.clave: c.despues for c in plan if c.tabla == "tb_item"}
    filas = db.execute(
        text(
            "SELECT comp_id, item_id, btrim(item_code, :bordes) FROM tb_item WHERE btrim(item_code, :bordes) = ANY(:codigos)"
        ),
        {"codigos": sorted({codigo for codigo in items.values() if codigo}), "bordes": CODE_EDGES},
    ).all()
    return [
        (codigo, clave[1], item_id)
        for clave, codigo in items.items()
        for comp_id, item_id, otro in filas
        if otro == codigo and comp_id == clave[0] and item_id != clave[1]
    ]


def impedimento(db: Session, plan: Sequence[Cambio]) -> str | None:
    """Why the plan cannot be written now, or None."""
    if repetidos := choques(db, plan):
        return f"Hay códigos que quedarían repetidos en dos productos (código, producto, otro): {repetidos}"
    if sucios := planear(db, [("productos_erp", "codigo", ("item_id",))]):
        return (
            f"productos_erp todavía tiene {len(sucios)} códigos con espacios: primero va el arreglo de la entrada"
            " y una sincronización de productos"
        )
    ventas = {tabla for tabla, _, _ in VENTAS}
    if any(c.tabla in ventas for c in plan):
        items = {c.clave for c in plan if c.tabla == "tb_item"}
        if sucios := [c for c in planear(db, DATOS[:1]) if c.clave not in items]:
            return (
                f"tb_item todavía tiene {len(sucios)} códigos con espacios y las ventas nuevas los copian de ahí:"
                " primero va la limpieza sin --ventas"
            )
    return None


def codigo_del_plan(plan: Sequence[Cambio]) -> str:
    datos = json.dumps([[c.tabla, c.columna, c.clave, c.antes, c.despues] for c in plan])
    return hashlib.sha256(datos.encode()).hexdigest()[:10]


def _limites(db: Session) -> None:
    db.execute(text("SET LOCAL lock_timeout = '5s'"))
    db.execute(text("SET LOCAL statement_timeout = '50s'"))


def _escribir(db: Session, tabla: str, columna: str, clave: Sequence[int], de: str, a: str) -> bool:
    """One value, only while it is still `de`."""
    donde = " AND ".join(f"{nombre} = :k{i}" for i, nombre in enumerate(_CLAVES[tabla, columna]))
    valores = {f"k{i}": numero for i, numero in enumerate(clave)}
    orden = text(f"UPDATE {tabla} SET {columna} = :a WHERE {donde} AND {columna} = :de")
    return db.execute(orden, valores | {"a": a, "de": de}).rowcount == 1


def aplicar(db: Session, tablas: Sequence[tuple[str, str, tuple[str, ...]]], codigo: str, ahora: datetime) -> str:
    """Write the plan the dry-run showed, all or nothing. Returns the name of the copy."""
    db.rollback()
    _limites(db)
    plan = planear(db, tablas)
    if not plan:
        raise NoSePuede("No hay nada para limpiar")
    if codigo != codigo_del_plan(plan):
        raise NoSePuede("Los datos cambiaron desde la prueba en seco: hay que correrla de nuevo y mirar el plan")
    if motivo := impedimento(db, plan):
        raise NoSePuede(motivo)
    backup = f"codigos_gbp_backup_{ahora:%Y%m%d%H%M%S}"
    db.execute(
        text(
            f"CREATE TABLE {backup} (tabla TEXT NOT NULL, columna TEXT NOT NULL, clave JSONB NOT NULL,"
            " antes TEXT NOT NULL, despues TEXT NOT NULL)"
        )
    )
    db.execute(
        text(f"INSERT INTO {backup} VALUES (:tabla, :columna, CAST(:clave AS JSONB), :antes, :despues)"),
        [
            {
                "tabla": c.tabla,
                "columna": c.columna,
                "clave": json.dumps(c.clave),
                "antes": c.antes,
                "despues": c.despues,
            }
            for c in plan
        ],
    )
    for c in plan:
        if not _escribir(db, c.tabla, c.columna, c.clave, c.antes, c.despues):
            raise NoSePuede(f"{c.tabla} {c.clave} cambió mientras se escribía: no se guardó nada")
    db.commit()
    return backup


def deshacer(db: Session, backup: str) -> tuple[int, int]:
    """Put the copied values back. Returns (restored, left because they changed since)."""
    if not _BACKUP.fullmatch(backup) or not db.scalar(text("SELECT to_regclass(:t)"), {"t": backup}):
        raise NoSePuede(f"{backup} no es una copia de este script")
    _limites(db)
    filas = db.execute(text(f"SELECT tabla, columna, clave, antes, despues FROM {backup}")).all()
    vueltos = sum(
        _escribir(db, tabla, columna, clave, de=nuevo, a=viejo) for tabla, columna, clave, viejo, nuevo in filas
    )
    db.commit()
    return vueltos, len(filas) - vueltos


def imprimir(plan: Sequence[Cambio], tablas: Sequence[tuple[str, str, tuple[str, ...]]]) -> None:
    for tabla, columna, _ in tablas:
        filas = [c for c in plan if c.tabla == tabla]
        print(f"{tabla}.{columna}: {len(filas)}")
        for antes, despues in sorted({(c.antes, c.despues) for c in filas}):
            print(f"    {antes!r} -> {despues!r}")
    print(f"Valores a limpiar: {len(plan)}")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--ventas", action="store_true", help="the sales copies instead of the item copy and our tables"
    )
    parser.add_argument("--codigo", default=None, help="the code the dry-run printed")
    accion = parser.add_mutually_exclusive_group()
    accion.add_argument("--aplicar", action="store_true", help="write the plan (with a copy); default is a dry-run")
    accion.add_argument("--deshacer", metavar="TABLE", default=None, help="undo the run that made this table")
    args = parser.parse_args(argv)
    if args.aplicar != bool(args.codigo):
        parser.error("--aplicar and --codigo go together")
    if args.ventas and args.deshacer is not None:
        parser.error("--deshacer takes everything from the copy: without --ventas")
    return args


def main(argv: Sequence[str] | None = None, sesion: Callable[[], Session] | None = None) -> None:
    args = parse_args(argv)
    if sesion is None:
        from app.core.database import SessionLocal

        sesion = SessionLocal
    db = sesion()
    tablas = VENTAS if args.ventas else DATOS
    try:
        if args.deshacer is not None:
            vueltos, quedan = deshacer(db, args.deshacer)
            print(f"Valores devueltos: {vueltos}. Se dejan, porque cambiaron después: {quedan}")
        elif args.aplicar:
            backup = aplicar(db, tablas, args.codigo, datetime.now())
            print(f"Listo. Para deshacer: --deshacer {backup}")
        else:
            db.execute(text("SET TRANSACTION READ ONLY"))
            _limites(db)
            print("PRUEBA EN SECO (no escribe nada)")
            plan = planear(db, tablas)
            imprimir(plan, tablas)
            if motivo := impedimento(db, plan):
                print(f"TODAVÍA NO SE PUEDE APLICAR. {motivo}")
            elif plan:
                opcion = "--ventas " if args.ventas else ""
                print(f"Para escribir este plan: {opcion}--aplicar --codigo {codigo_del_plan(plan)}")
    except NoSePuede as motivo:
        print(motivo)
        raise SystemExit(1) from motivo
    finally:
        db.rollback()
        db.close()


if __name__ == "__main__":
    main()
