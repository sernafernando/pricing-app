"""
Backfill único e idempotente de los % guardados de Productos (markups y precio Web Transferencia) que quedaron
desfasados del recálculo compartido (`recalcular_tras_cambio_de_precio`), por ejemplo después de una promo.

Ejecutar (primero SIEMPRE en dry-run, que es el default):
    python -m app.scripts.backfill_markups_productos                 # dry-run: lista antes → después, no escribe
    python -m app.scripts.backfill_markups_productos --items 337 912 # solo esos productos
    python -m app.scripts.backfill_markups_productos --aplicar       # escribe (otra corrida no encuentra nada)
    python -m app.scripts.backfill_markups_productos --sin-web       # no toca el precio Web Transferencia

Con --sin-web el precio Web Transferencia nunca cambia; su markup sí se recalcula sobre ese precio guardado y el costo
de hoy, como todos los demás markups guardados.

Una transacción por producto: con --aplicar cada uno se confirma solo; en dry-run cada uno se deshace. Un producto
cuya fila está editando alguien espera a lo sumo 2 s (lock_timeout) y falla solo: se registra en el log y la corrida
sigue con los demás. Al final SIEMPRE imprime el resumen (ok / cambiados / fallidos con sus item_id), aunque la
corrida se corte. Para los fallidos, volver a correrlo (con --items): es idempotente y lo ya aplicado no aparece de
nuevo.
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
from app.services.markups_backfill import ResultadoBackfill, backfill


def _ids(ids: list[int]) -> str:
    return " ".join(str(i) for i in ids) or "-"


def imprimir_resumen(resultado: ResultadoBackfill, aplicar: bool) -> None:
    """The before → after table and the ok / changed / failed summary with their item ids."""
    print("item_id\tcolumna\tantes\tdespues")
    for d in resultado.diferencias:
        print(f"{d.item_id}\t{d.columna}\t{d.antes}\t{d.despues}")
    print(f"\nPor columna: {dict(Counter(d.columna for d in resultado.diferencias))}")
    print(
        f"{'APLICADO' if aplicar else '[DRY-RUN] nada escrito'}: ok {len(resultado.ok)}, "
        f"cambiados {len(resultado.cambiados)}, fallidos {len(resultado.fallidos)}"
    )
    print(f"  cambiados: {_ids(resultado.cambiados)}")
    print(f"  fallidos: {_ids(resultado.fallidos)}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--aplicar", action="store_true", help="Escribe los cambios (sin esto: dry-run)")
    parser.add_argument("--items", type=int, nargs="+", help="Solo estos item_id")
    parser.add_argument("--sin-web", action="store_true", help="No recalcula el precio Web Transferencia")
    args = parser.parse_args()

    resultado = ResultadoBackfill()
    db = SessionLocal()
    try:
        backfill(db, args.items, aplicar=args.aplicar, resultado=resultado, web=not args.sin_web)
    finally:
        db.close()
        imprimir_resumen(resultado, args.aplicar)  # even when the run was cut: what it did so far
    return 1 if resultado.fallidos else 0


if __name__ == "__main__":
    sys.exit(main())
