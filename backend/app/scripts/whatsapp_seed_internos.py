"""Seed the WhatsApp internal numbers from a local file kept outside git (WAHA stage 1 PR3, owner L18).

    python -m app.scripts.whatsapp_seed_internos --file <path>

One number per line, optionally `number,label` (default label "Interno"); blank lines and `#` comments are skipped.
Idempotent: a number already active is left as it is, a removed one is reactivated. Prints counts only, never a
number or a label. The labels are edited later from the Pricing screen."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Dict, List, Optional

from sqlalchemy.orm import Session

from app.services import whatsapp_internos
from app.services.cliente_contacto import ContactoError


def cargar(db: Session, archivo: Path) -> Dict[str, int]:
    conteo = {"agregados": 0, "existentes": 0, "invalidos": 0}
    for linea in archivo.read_text(encoding="utf-8").splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("#"):
            continue
        valor, _, etiqueta = linea.partition(",")
        try:
            digitos = whatsapp_internos.telefono(valor)
        except ContactoError:
            conteo["invalidos"] += 1
            continue
        fila = whatsapp_internos.alta(
            db, digitos, etiqueta.strip()[:100] or whatsapp_internos.ETIQUETA_POR_DEFECTO, None
        )
        conteo["agregados" if fila is not None else "existentes"] += 1
    db.commit()
    return conteo


def main(argv: Optional[List[str]] = None, session: Optional[Session] = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--file", required=True, type=Path, help="Local file with one number per line")
    args = parser.parse_args(argv)
    if session is None:
        from app.core.database import SessionLocal

        with SessionLocal() as db:
            conteo = cargar(db, args.file)
    else:
        conteo = cargar(session, args.file)
    print(" ".join(f"{k}={v}" for k, v in conteo.items()))


if __name__ == "__main__":
    main()
