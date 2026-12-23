"""
Recalcula y APLICA todos los % guardados de productos_pricing (markup_calculado, rebate, oferta, PVP y cuotas PVP,
Web Transferencia) con el recálculo compartido `recalcular_tras_cambio_de_precio`, el mismo que usa cada edición de
precio. Es un atajo de `backfill_markups_productos --aplicar`: una transacción por producto, lock_timeout corto y
resumen final ok / cambiados / fallidos.

Ejecutar:
    python app/scripts/recalcular_markups_pricing.py
    python app/scripts/recalcular_markups_pricing.py --items 337 912
"""

import sys
from pathlib import Path

backend_path = Path(__file__).resolve().parent.parent.parent
sys.path.append(str(backend_path))

from dotenv import load_dotenv

load_dotenv(dotenv_path=backend_path / ".env")

import argparse

from app.core.database import SessionLocal
from app.scripts.backfill_markups_productos import imprimir_resumen
from app.services.markups_backfill import ResultadoBackfill, backfill


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--items", type=int, nargs="+", help="Solo estos item_id")
    args = parser.parse_args()

    resultado = ResultadoBackfill()
    db = SessionLocal()
    try:
        backfill(db, args.items, aplicar=True, resultado=resultado)
    finally:
        db.close()
        imprimir_resumen(resultado, aplicar=True)
    return 1 if resultado.fallidos else 0


if __name__ == "__main__":
    sys.exit(main())
