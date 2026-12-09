"""Move the entity id of old non-product audit rows out of `auditoria.item_id` (migration 20270105_auditoria_entidad).

Before that migration, the actions of `ENTIDAD_POR_TIPO` (WhatsApp internal numbers, chats and accesses, GBP customer
contacts, sellers and call recordings, pricing user links) wrote their entity's id in `item_id`, the product column,
so a product with the same id showed them in its history. New rows already use `entidad_tipo` / `entidad_id`.

For every such row with an `item_id` and no `entidad_id`, `--apply` sets `entidad_tipo` (its action's entity),
`entidad_id` = the old `item_id` and `item_id` = NULL, in ONE transaction, all or nothing. Running it again moves
nothing (the rows already moved no longer match).

Dry run is the DEFAULT: it counts the rows it would move per action and changes nothing. Prints one JSON line
(`dry_run`, `filas`: rows per action, `total`). No row content is printed. Run from `backend/` with `-m`:
    venv/bin/python -m app.scripts.backfill_auditoria_entidad
    venv/bin/python -m app.scripts.backfill_auditoria_entidad --apply
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Callable, Optional

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models.auditoria import ENTIDAD_POR_TIPO, Auditoria


def _pendientes(tipo) -> tuple:
    return (Auditoria.tipo_accion == tipo, Auditoria.item_id.isnot(None), Auditoria.entidad_id.is_(None))


def run(session_factory: Callable[[], Session], apply: bool) -> dict:
    """Count (and with `apply`, move) the rows still carrying their entity in `item_id`, per action value."""
    db = session_factory()
    try:
        filas = {}
        for tipo, entidad in ENTIDAD_POR_TIPO.items():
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
            db.commit()
        else:
            db.rollback()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
    return {"dry_run": not apply, "filas": filas, "total": sum(filas.values())}


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Move the entity id of old non-product audit rows out of item_id (dry run by default)."
    )
    parser.add_argument("--apply", action="store_true", help="Move the rows; without it nothing changes.")
    args = parser.parse_args(argv)
    from app.core import database  # resolved at call time, so tests can point it elsewhere

    print(json.dumps(run(database.SessionLocal, apply=args.apply), ensure_ascii=False))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
