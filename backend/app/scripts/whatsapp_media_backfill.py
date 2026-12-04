"""One-time backfill (WAHA bandeja B3c): bring into the media cache the photos, documents and audio of the last days,
before WhatsApp drops them. The worker (`whatsapp.media_prefetch`) keeps the last 24 h from then on.

Same rules as the worker (`whatsapp_media.prefetch`): GET only on WAHA, never the test session, cache bounded by
WHATSAPP_MEDIA_CACHE_MB (LRU), files over WHATSAPP_MEDIA_MAX_MB marked and not kept. Dry-run by default (prints
pending count, scope and estimated MB without calling WAHA or writing to disk); pass `--aplicar` to fetch in chunks
of `--lote` WAHA requests, `--pausa` seconds apart, capped at `--max` total requests. Each file is tried once.

Run it on the server only with the owner's OK, from the backend directory, as the user that runs the API (the cache
files must be theirs), limited:

    # 1) Preview (default dry-run: no WAHA calls, no disk writes)
    ./venv/bin/python -m app.scripts.whatsapp_media_backfill --dias 7

    # 2) Apply with explicit limits
    sudo systemd-run --scope -p MemoryMax=1G -p CPUQuota=50% --uid="$(id -un)" --gid="$(id -gn)" \\
        nice -n 10 ./venv/bin/python -m app.scripts.whatsapp_media_backfill --dias 7 --max 400 --aplicar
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
DIAS_MIN = 1
DIAS_MAX = 30
PAUSA_MIN = 0.5
MAX_DEFECTO = 400


def _validar(dias: int, lote: int, pausa: float, maximo: int) -> None:
    if not (DIAS_MIN <= dias <= DIAS_MAX):
        raise ValueError(f"--dias debe estar entre {DIAS_MIN} y {DIAS_MAX}")
    if lote <= 0:
        raise ValueError("--lote debe ser mayor a 0")
    if pausa < PAUSA_MIN:
        raise ValueError(f"--pausa debe ser al menos {PAUSA_MIN} s")
    if maximo <= 0:
        raise ValueError("--max debe ser mayor a 0")


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dias", type=int, default=7, help=f"days back ({DIAS_MIN}..{DIAS_MAX}, default 7)")
    parser.add_argument("--lote", type=int, default=25, help="WAHA requests per chunk (>0, default 25)")
    parser.add_argument("--pausa", type=float, default=1.0, help=f"seconds between requests (>={PAUSA_MIN}, default 1)")
    parser.add_argument(
        "--max", type=int, default=MAX_DEFECTO, help=f"hard cap on total requests (default {MAX_DEFECTO})"
    )
    parser.add_argument("--aplicar", action="store_true", help="actually fetch from WAHA (default is dry-run)")
    args = parser.parse_args(argv)
    try:
        _validar(args.dias, args.lote, args.pausa, args.max)
    except ValueError as exc:
        parser.error(str(exc))
    return args


def backfill(
    session_factory: Callable,
    *,
    dias: int = 7,
    lote: int = 25,
    pausa: float = 1.0,
    maximo: int = MAX_DEFECTO,
    aplicar: bool = False,
    dormir: Callable[[float], None] = time.sleep,
    ahora: Optional[datetime] = None,
) -> dict[str, int | float]:
    """Dry-run by default (no WAHA calls, no disk writes); with `aplicar=True`, fetches in chunks of `lote` up to
    `maximo` total WAHA requests."""
    _validar(dias, lote, pausa, maximo)
    desde = (ahora or datetime.now(UTC)) - timedelta(days=dias)
    if not aplicar:
        plan = whatsapp_media.planificar_prefetch(session_factory, desde)
        a_pedir = min(plan["pendientes"], maximo)
        estimado_mb = round(plan["bytes_estimados"] / whatsapp_media.MB, 2)
        print(
            f"DRY-RUN (sin cambios; pasar --aplicar para descargar): dias={dias} desde={desde:%Y-%m-%d %H:%M}Z"
            f" max={maximo} lote={lote} pausa={pausa}s",
            flush=True,
        )
        print(
            f"pendientes={plan['pendientes']} a_pedir={a_pedir} estimado_mb={estimado_mb:.2f}"
            f" ya_estaban={plan['ya_estaban']} vencidos={plan['vencidos']} grandes={plan['grandes']}",
            flush=True,
        )
        return {**plan, "a_pedir": a_pedir, "estimado_mb": estimado_mb}

    probados: set[str] = set()
    total = dict.fromkeys(("pedidos", "traidos", "vencidos", "grandes", "errores"), 0)
    numero = 0
    while total["pedidos"] < maximo:
        pedir = min(lote, maximo - total["pedidos"])
        r = whatsapp_media.prefetch(session_factory, desde, limite=pedir, pausa=pausa, dormir=dormir, saltar=probados)
        if not r["pedidos"]:
            break
        numero += 1
        for clave in total:
            total[clave] += r[clave]
        print(f"lote {numero}: " + " ".join(f"{c}={r[c]}" for c in CLAVES), flush=True)
        if total["pedidos"] < maximo:
            dormir(pausa)
    print("total: " + " ".join(f"{c}={v}" for c, v in total.items()), flush=True)
    return total


def main(argv: Optional[list[str]] = None) -> None:
    args = parse_args(argv)
    backfill(
        database.get_background_db,
        dias=args.dias,
        lote=args.lote,
        pausa=args.pausa,
        maximo=args.max,
        aplicar=args.aplicar,
    )


if __name__ == "__main__":
    main()
