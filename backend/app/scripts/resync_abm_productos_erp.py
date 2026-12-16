"""
List (and optionally fix) what the ERP sync does for products the ERP query no longer returns (e.g. moved to the
excluded PRODUCCIÓN category, #2738):

- ABM fields that drifted from `tb_item` (code, description, brand, category, subcategory);
- products to hide from sale (`activo=False`) because their GBP category is excluded, with their open ML / Tienda
  Nube publications, which are never touched: the owner decides on them;
- products to show again because their category is for sale again.

    python -m app.scripts.resync_abm_productos_erp            # dry-run: prints all of it, writes nothing
    python -m app.scripts.resync_abm_productos_erp --apply    # writes the ABM fields and `activo`

The regular ERP sync (`sincronizar_erp`) applies the same on every run; this script is for checking first.
"""

import argparse
from typing import Any, Dict, List

from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.services.erp_sync import (
    abm_desactualizados,
    fetch_productos_local,
    publicaciones_abiertas,
    refrescar_abm_fuera_de_query,
    sincronizar_visibilidad,
    visibilidad_pendiente,
)


def run(db: Session, apply: bool) -> Dict[str, Any]:
    """Print the ABM drift and the visibility changes (with the open publications); with `apply`, write them.

    Returns `{"abm": [...], "ocultar": [...], "mostrar": [...], "publicaciones": {item_id: [...]}}`.
    """
    emitidos = {int(p["Item_ID"]) for p in fetch_productos_local(db) if p.get("Item_ID")}
    db.rollback()
    if not emitidos:
        print("La query de productos no devolvió nada: espejo del ERP roto, no se hace nada")
        return {"abm": [], "ocultar": [], "mostrar": [], "publicaciones": {}}
    desactualizados = abm_desactualizados(db, emitidos)
    pendiente = visibilidad_pendiente(db)
    publicaciones = publicaciones_abiertas(db, pendiente["ocultar"])

    for d in desactualizados:
        cambios = ", ".join(f"{campo}: {antes!r} -> {despues!r}" for campo, (antes, despues) in d["cambios"].items())
        print(f"item {d['item_id']}: {cambios}")
    print(f"{len(desactualizados)} productos con ABM desactualizado")
    for item_id in pendiente["ocultar"]:
        abiertas = publicaciones.get(item_id)
        print(f"ocultar item {item_id}: publicaciones abiertas: {', '.join(abiertas) if abiertas else 'ninguna'}")
    print(f"{len(pendiente['ocultar'])} productos a ocultar ({len(publicaciones)} con publicaciones abiertas)")
    for item_id in pendiente["mostrar"]:
        print(f"mostrar item {item_id}")
    print(f"{len(pendiente['mostrar'])} productos a mostrar de nuevo")

    if apply:
        actualizados = refrescar_abm_fuera_de_query(db, emitidos)
        visibilidad = sincronizar_visibilidad(db)
        db.commit()
        print(
            f"{actualizados} productos actualizados, {len(visibilidad['ocultados'])} ocultados, "
            f"{len(visibilidad['reactivados'])} mostrados de nuevo"
        )
    else:
        db.rollback()
    return {"abm": desactualizados, **pendiente, "publicaciones": publicaciones}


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
