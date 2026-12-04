"""One-time backfill (WAHA bandeja B3c): bring into the media cache the photos, documents and audio of the last days,
before WhatsApp drops them. The worker (`whatsapp.media_prefetch`) keeps the last 24 h from then on.

Same rules as the worker (`whatsapp_media.prefetch`): GET only on WAHA, never the test session, cache bounded by
WHATSAPP_MEDIA_CACHE_MB (LRU), files over WHATSAPP_MEDIA_MAX_MB marked and not kept. It works in chunks of `--lote`
WAHA requests, `--pausa` seconds apart, and prints a line per chunk (counts only). Each file is tried once.

Run it on the server only with the owner's OK, from the backend directory, as the user that runs the API (the cache
files must be theirs), limited:

    sudo systemd-run --scope -p MemoryMax=1G -p CPUQuota=50% --uid="$(id -un)" --gid="$(id -gn)" \\
        nice -n 10 ./venv/bin/python -m app.scripts.whatsapp_media_backfill --dias 7
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import UTC, datetime, timedelta
from typing import Callable, Optional

if __name__ == "__main__":
    backend_path = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if backend_path not in sys.path:
        sys.path.insert(0, backend_path)

from app.core import database  # noqa: E402
from app.services import whatsapp_media  # noqa: E402

CLAVES = ("pedidos", "traidos", "ya_estaban", "vencidos", "grandes", "errores")


def backfill(
    session_factory: Callable,
    *,
    dias: int,
    lote: int,
    pausa: float,
    dormir: Callable[[float], None] = time.sleep,
    ahora: Optional[datetime] = None,
) -> dict[str, int]:
    """Chunks of `lote` requests until no file of the last `dias` days is left to try; the totals."""
    desde = (ahora or datetime.now(UTC)) - timedelta(days=dias)
    probados: set[str] = set()
    total = dict.fromkeys(("pedidos", "traidos", "vencidos", "grandes", "errores"), 0)
    numero = 0
    while True:
        r = whatsapp_media.prefetch(session_factory, desde, limite=lote, pausa=pausa, dormir=dormir, saltar=probados)
        if not r["pedidos"]:
            break
        numero += 1
        for clave in total:
            total[clave] += r[clave]
        print(f"lote {numero}: " + " ".join(f"{c}={r[c]}" for c in CLAVES), flush=True)
        dormir(pausa)
    print("total: " + " ".join(f"{c}={v}" for c, v in total.items()), flush=True)
    return total


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dias", type=int, default=7, help="days back (default 7)")
    parser.add_argument("--lote", type=int, default=25, help="WAHA requests per chunk (default 25)")
    parser.add_argument("--pausa", type=float, default=1.0, help="seconds between requests (default 1)")
    args = parser.parse_args(argv)
    backfill(database.get_background_db, dias=args.dias, lote=args.lote, pausa=args.pausa)


if __name__ == "__main__":
    main()
