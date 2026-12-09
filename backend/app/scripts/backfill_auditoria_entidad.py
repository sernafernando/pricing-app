"""Move the entity id of old non-product audit rows out of `auditoria.item_id` (migration 20270105_auditoria_entidad).

Before that migration, the actions of `ENTIDAD_POR_TIPO` (WhatsApp internal numbers, chats and accesses, GBP customer
contacts, sellers and call recordings, pricing user links) wrote their entity's id in `item_id`, the product column,
so a product with the same id showed them in its history. New rows already use `entidad_tipo` / `entidad_id`.

For every such row with an `item_id` and no `entidad_id`, `--apply` sets `entidad_tipo` (its action's entity),
`entidad_id` = the old `item_id` and `item_id` = NULL, in ONE transaction, all or nothing. Running it again moves
nothing (the rows already moved no longer match).

A Tienda Nube unpublish (`TN_DESPUBLICAR`) is about a TN product whose variants may be linked to ERP items of ours
(`tienda_nube_productos.item_id`). Like the service writes it now, an old one also names those products: the row
keeps the first linked item in `item_id`, and one copy of it is added per other linked item. With no link,
`item_id` = NULL.

Dry run is the DEFAULT: it counts the rows it would move per action and changes nothing. Prints one JSON line
(`dry_run`, `filas`: rows per action, `total`, `tn_despublicar`: of those unpublish rows, `con_producto` /
`sin_producto` linked to our products or not, and `filas_nuevas`, the copies for the extra linked products). No row
content is printed. Run from `backend/` with `-m`:
    venv/bin/python -m app.scripts.backfill_auditoria_entidad
    venv/bin/python -m app.scripts.backfill_auditoria_entidad --apply --backup /root/backup_auditoria_entidad.json

`--apply` requires `--backup`, a NEW file (an existing one is never overwritten); a dry run refuses `--backup`.
Backup: `{"updated_rows": [...], "inserted_ids": [...]}`. Before changing anything it writes there every row it will
update, with all its columns as they were (`tipo_accion` as stored, `fecha` in ISO format); if the backup cannot be
written nothing changes. Once the changes are made, and BEFORE the commit, the file is replaced atomically (a synced
temporary file renamed over it) with the same rows plus `inserted_ids`, the ids of the copies added for extra
linked products. A restore is then exact: put `updated_rows` back and delete `inserted_ids`. If anything fails
before the commit the database is rolled back and the backup only describes what would have changed.
"""

from __future__ import annotations

import argparse
import enum
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.orm import Session

from app.models.auditoria import ENTIDAD_POR_TIPO, ENTIDAD_TN_PRODUCTO, Auditoria, TipoAccion
from app.models.tienda_nube_producto import TiendaNubeProducto

# What an audit row copied for another linked product keeps from the original
_COPIADAS = (
    "usuario_id",
    "tipo_accion",
    "valores_anteriores",
    "valores_nuevos",
    "es_masivo",
    "productos_afectados",
    "comentario",
    "fecha",
)


def _pendientes(tipo) -> tuple:
    return (Auditoria.tipo_accion == tipo, Auditoria.item_id.isnot(None), Auditoria.entidad_id.is_(None))


def _tn_despublicar(db: Session, apply: bool) -> tuple[int, dict, list[int]]:
    """Old TN unpublish rows: the TN product id becomes the entity and `item_id` our linked product(s), if any.
    Returns the rows moved, the counts and the ids of the copies inserted (with `apply`)."""
    stats = {"con_producto": 0, "sin_producto": 0, "filas_nuevas": 0}
    copias = []
    filas = db.scalars(select(Auditoria).where(*_pendientes(TipoAccion.TN_DESPUBLICAR)).order_by(Auditoria.id)).all()
    for fila in filas:
        tn_id = fila.item_id
        vinculos = db.scalars(
            select(TiendaNubeProducto.item_id)
            .where(TiendaNubeProducto.product_id == tn_id, TiendaNubeProducto.item_id.isnot(None))
            .distinct()
        )
        items = sorted(vinculos)
        stats["con_producto" if items else "sin_producto"] += 1
        stats["filas_nuevas"] += max(len(items) - 1, 0)
        if apply:
            fila.entidad_tipo, fila.entidad_id = ENTIDAD_TN_PRODUCTO, tn_id
            fila.item_id = items[0] if items else None
            for item_id in items[1:]:
                valores = {columna: getattr(fila, columna) for columna in _COPIADAS}
                copias.append(Auditoria(item_id=item_id, entidad_tipo=ENTIDAD_TN_PRODUCTO, entidad_id=tn_id, **valores))
                db.add(copias[-1])
    if apply:
        db.flush()
    return len(filas), stats, sorted(copia.id for copia in copias)


def _como_json(valor):
    if isinstance(valor, enum.Enum):
        return valor.name  # the column stores the member NAME
    if isinstance(valor, datetime):
        return valor.isoformat()
    return valor


def _escribir(archivo, contenido: dict) -> None:
    json.dump(contenido, archivo, ensure_ascii=False, indent=1)
    archivo.flush()
    os.fsync(archivo.fileno())


def _guardar_backup(db: Session, backup: Path) -> list[dict]:
    """Every row `--apply` will update, all columns as they are now, into a NEW file (`x`: never overwrites)."""
    pendientes = [and_(*_pendientes(tipo)) for tipo in ENTIDAD_POR_TIPO]
    filas = db.scalars(select(Auditoria).where(or_(*pendientes)).order_by(Auditoria.id)).all()
    columnas = [columna.key for columna in Auditoria.__table__.columns]
    actualizadas = [{c: _como_json(getattr(fila, c)) for c in columnas} for fila in filas]
    with backup.open("x") as archivo:
        _escribir(archivo, {"updated_rows": actualizadas, "inserted_ids": []})
    return actualizadas


def _completar_backup(backup: Path, actualizadas: list[dict], insertadas: list[int]) -> None:
    """Replace the backup atomically with the inserted ids added: a synced temporary file renamed over it."""
    temporal = backup.with_name(backup.name + ".tmp")
    with temporal.open("x") as archivo:
        _escribir(archivo, {"updated_rows": actualizadas, "inserted_ids": insertadas})
    os.replace(temporal, backup)
    carpeta = os.open(backup.parent, os.O_RDONLY)
    try:
        os.fsync(carpeta)  # the rename itself
    finally:
        os.close(carpeta)


def run(session_factory: Callable[[], Session], apply: bool, backup: Optional[Path] = None) -> dict:
    """Count (and with `apply`, move) the rows still carrying their entity in `item_id`, per action value. `apply`
    needs `backup`, a new file that gets the rows to update before anything changes and the ids of the rows it
    inserts before the commit; a dry run refuses one."""
    if apply and backup is None:
        raise ValueError("--apply requires --backup")
    if not apply and backup is not None:
        raise ValueError("--backup is only for --apply; a dry run changes nothing")
    db = session_factory()
    try:
        if apply:
            actualizadas = _guardar_backup(db, backup)
        filas = {}
        movidas_tn, tn, insertadas = _tn_despublicar(db, apply)
        if movidas_tn:
            filas[TipoAccion.TN_DESPUBLICAR.value] = movidas_tn
        for tipo, entidad in ENTIDAD_POR_TIPO.items():
            if tipo == TipoAccion.TN_DESPUBLICAR:
                continue
            if apply:
                movidas = db.execute(
                    update(Auditoria)
                    .where(*_pendientes(tipo))
                    .values(entidad_tipo=entidad, entidad_id=Auditoria.item_id, item_id=None)
                    .execution_options(synchronize_session=False)
                ).rowcount
            else:
                movidas = db.scalar(select(func.count()).select_from(Auditoria).where(*_pendientes(tipo)))
            if movidas:
                filas[tipo.value] = movidas
        if apply:
            _completar_backup(backup, actualizadas, insertadas)
            db.commit()
        else:
            db.rollback()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
    return {"dry_run": not apply, "filas": filas, "total": sum(filas.values()), "tn_despublicar": tn}


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Move the entity id of old non-product audit rows out of item_id (dry run by default)."
    )
    parser.add_argument("--apply", action="store_true", help="Move the rows; without it nothing changes.")
    parser.add_argument(
        "--backup", type=Path, help="NEW JSON file for the rows to update, as they were (required with --apply)"
    )
    args = parser.parse_args(argv)
    if args.apply and args.backup is None:
        parser.error("--apply requires --backup")
    if not args.apply and args.backup is not None:
        parser.error("--backup is only for --apply; a dry run changes nothing")
    if args.apply and args.backup.exists():
        parser.error(f"--backup {args.backup} already exists; it is never overwritten")
    from app.core import database  # resolved at call time, so tests can point it elsewhere

    print(json.dumps(run(database.SessionLocal, apply=args.apply, backup=args.backup), ensure_ascii=False))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
