"""Rebuild the sell in / sell out report sheet (Ale's layout, `app.services.siso_sheet`) from the tacticals.

    python -m app.scripts.siso_sheet_generar --dry-run          # print the layout, write nothing
    python -m app.scripts.siso_sheet_generar <TARGET_SHEET_ID>  # drop every tab of the target and rebuild it

Reads Pricing inside a READ ONLY transaction. The target must be shared as Editor with the service account
(`GOOGLE_SERVICE_ACCOUNT_FILE`). It refuses Ale's own report sheet: that one is only read, to copy its layout.
Never prints credentials.
"""

from __future__ import annotations

import argparse
from datetime import datetime
from zoneinfo import ZoneInfo

from app.core.database import SessionLocal
from app.services import siso_sheet as S

BUENOS_AIRES = ZoneInfo("America/Argentina/Buenos_Aires")


def _imprimir(libro: dict) -> None:
    for titulo, tab in [(S.RESUMEN, libro["resumen"]), (S.RODO, libro["rodo"])] + list(libro["marcas"].items()):
        print(f"\n=== {titulo}")
        for fila in tab["filas"]:
            print(" | ".join(str(x) for x in fila))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("destino", nargs="?", default="", help="target sheet id")
    parser.add_argument("--dry-run", action="store_true", help="print the layout, write nothing")
    args = parser.parse_args(argv)
    if not args.dry_run and not args.destino:
        parser.error("give a target sheet id or --dry-run")
    if S.ORIGINAL in args.destino:
        raise SystemExit("refused: that is Ale's report sheet; it is only read, never rebuilt")
    corte = datetime.now(BUENOS_AIRES)
    db = SessionLocal()
    try:
        campanas = S.cargar(db, corte.date())
    finally:
        db.close()
    libro = S.armar(campanas, corte)
    if args.dry_run:
        verificados = sum(c["verificado"] for c in campanas)
        print(f"{len(campanas)} campañas · {len(libro['marcas'])} marcas: {', '.join(libro['marcas'])}")
        print(f"pagos verificados (en verde): {verificados}")
        _imprimir(libro)
        return 0

    import gspread
    from google.oauth2.service_account import Credentials

    from app.core.config import settings

    creds = Credentials.from_service_account_file(
        settings.GOOGLE_SERVICE_ACCOUNT_FILE, scopes=["https://www.googleapis.com/auth/spreadsheets"]
    )
    sh = gspread.authorize(creds).open_by_key(args.destino)
    S.escribir(sh, libro)
    print(f"OK: {sh.title} · {len(campanas)} campañas · {len(libro['marcas'])} marcas")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
