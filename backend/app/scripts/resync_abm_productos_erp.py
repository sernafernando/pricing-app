"""
List (and optionally fix) `productos_erp` rows whose ABM fields drifted from `tb_item` because the ERP product query
no longer returns them (e.g. moved to the excluded PRODUCCIÓN category).

    python -m app.scripts.resync_abm_productos_erp            # dry-run: prints the drift, writes nothing
    python -m app.scripts.resync_abm_productos_erp --apply    # writes code, description, brand, category, subcategory

The regular ERP sync (`sincronizar_erp`) applies the same refresh on every run; this script is for checking first.
"""

import argparse
from typing import Any, Dict, List

from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.services.erp_sync import abm_desactualizados, fetch_productos_local, refrescar_abm_fuera_de_query


def run(db: Session, apply: bool) -> List[Dict[str, Any]]:
    """Print every drifted product; with `apply`, write the ERP values. Returns the drift found."""
    emitidos = {int(p["Item_ID"]) for p in fetch_productos_local(db) if p.get("Item_ID")}
    db.rollback()
    desactualizados = abm_desactualizados(db, emitidos) if emitidos else []
    for d in desactualizados:
        cambios = ", ".join(f"{campo}: {antes!r} -> {despues!r}" for campo, (antes, despues) in d["cambios"].items())
        print(f"item {d['item_id']}: {cambios}")
    print(f"{len(desactualizados)} productos con ABM desactualizado")
    if apply:
        print(f"{refrescar_abm_fuera_de_query(db, emitidos)} productos actualizados")
    else:
        db.rollback()
    return desactualizados


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="write the changes (default: dry-run)")
    args = parser.parse_args()
    db = SessionLocal()
    try:
        run(db, apply=args.apply)
    finally:
        db.close()


if __name__ == "__main__":
    main()
