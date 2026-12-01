"""
Recalcula precio_web_transferencia de los productos que participan y siguen a Clásica, con la misma regla que los
disparadores automáticos (`app.services.web_transferencia.recalcular_precios_web`): markup Clásica en vivo + n,
piso y redondeo de Setup Markups. Cada precio que cambia queda en `web_transferencia_cambios`.

Ejecutar:
    python -m app.scripts.recalcular_precios_web_transferencia

Opciones:
    --dry-run    Calcula y muestra cambios sin escribir en DB
    --quiet      No imprime por producto, solo resumen final
"""

import sys
from pathlib import Path

backend_dir = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_dir))

from dotenv import load_dotenv

env_path = backend_dir / ".env"
load_dotenv(dotenv_path=env_path)

import argparse
from collections import Counter

from app.core.database import SessionLocal
from app.models.web_transferencia import WebTransferenciaCambio
from app.services.web_transferencia import MOTIVO_SCRIPT, recalcular_precios_web


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="No persiste cambios")
    parser.add_argument("--quiet", action="store_true", help="Solo imprime resumen final")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        resumen = recalcular_precios_web(db, None, MOTIVO_SCRIPT)
        if not args.quiet:
            for cambio in db.query(WebTransferenciaCambio).filter(WebTransferenciaCambio.lote_id == resumen.lote_id):
                print(
                    f"item_id={cambio.item_id}  {cambio.precio_anterior} -> {cambio.precio_nuevo}  "
                    f"markup_real={cambio.markup_web_nuevo}%"
                )
        if args.dry_run:
            db.rollback()
            print("\n[DRY-RUN] No se persisten cambios")
        else:
            db.commit()

        print("\nResumen:")
        print(f"  Lote:            {resumen.lote_id}")
        print(f"  Actualizados:    {len(resumen.cambiados)}")
        print(f"  Sin cambios:     {resumen.sin_cambio}")
        print(f"  Omitidos:        {dict(Counter(motivo for _, motivo in resumen.omitidos))}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
