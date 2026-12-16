"""
Backfill único e idempotente de los % guardados de Productos (markups y precio Web Transferencia) que quedaron
desfasados del recálculo compartido (`recalcular_tras_cambio_de_precio`), por ejemplo después de una promo.

Ejecutar (primero SIEMPRE en dry-run, que es el default):
    python -m app.scripts.backfill_markups_productos                 # dry-run: lista antes → después, no escribe
    python -m app.scripts.backfill_markups_productos --items 337 912 # solo esos productos
    python -m app.scripts.backfill_markups_productos --aplicar       # escribe (otra corrida no encuentra nada)

Va de a 200 productos; cada lote espera hasta 5 s una fila que esté editando alguien (lock_timeout). Si se corta por
eso, volver a correrlo: es idempotente y los lotes ya aplicados no aparecen de nuevo.
"""

import sys
from pathlib import Path

backend_dir = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_dir))

from dotenv import load_dotenv

load_dotenv(dotenv_path=backend_dir / ".env")

import argparse
from collections import Counter

from app.core.database import SessionLocal
from app.services.markups_backfill import backfill


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--aplicar", action="store_true", help="Escribe los cambios (sin esto: dry-run)")
    parser.add_argument("--items", type=int, nargs="+", help="Solo estos item_id")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        diferencias = backfill(db, args.items, aplicar=args.aplicar)
    finally:
        db.close()

    print("item_id\tcolumna\tantes\tdespues")
    for d in diferencias:
        print(f"{d.item_id}\t{d.columna}\t{d.antes}\t{d.despues}")
    productos = {d.item_id for d in diferencias}
    print(
        f"\n{'APLICADO' if args.aplicar else '[DRY-RUN] nada escrito'}: {len(productos)} productos, {len(diferencias)} valores"
    )
    print(f"Por columna: {dict(Counter(d.columna for d in diferencias))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
