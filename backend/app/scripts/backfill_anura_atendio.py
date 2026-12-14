"""One-off backfill: who answered the incoming calls of the last days (`anura_llamadas.cuenta_atendio_id`).

The `anura.llamadas` handler only resolves who answered the calls of its recent window; this script does the same for
the calls already stored from the last `--dias` days (30 by default), slowly: small batches (`--lote`), a pause before
each Anura read (`--pausa`) and between batches (`--pausa-lote`), at most `--max-lotes` batches per run.

Anura is only read (GET extra-info of each call, and the accounts list once per batch). The database only gets
`cuenta_atendio_id` and `atendio_leido_at` on answered incoming calls routed through a group or the IVR, and only where
`atendio_leido_at` is still empty, so it never overwrites the handler's work and a stopped run resumes where it left
off: just run it again. A call whose read fails is tried once per run and never blocks the others; three batches in a
row that read nothing (a rate limit, Anura failing) end the run with exit code 1.

    python -m app.scripts.backfill_anura_atendio --dry-run   # how many calls are left, writes nothing
    python -m app.scripts.backfill_anura_atendio             # 30 days, 20 calls per batch, 2 s between reads
"""

from __future__ import annotations

import argparse
import time
from datetime import UTC, datetime, timedelta
from typing import Callable, Optional, Sequence

from app.core.config import settings
from app.core.database import SessionLocal
from app.services.anura import acceso
from app.services.anura.client import AnuraClient
from app.services.anura.llamadas import Client, SessionFactory, atribuir_atendio, sin_atender

ORIGEN = "backfill_anura_atendio"
SIN_TOPE = 3600.0  # seconds: each read still waits at most EXTRA_INFO_TIMEOUT_SEG
SIN_AVANCE = 3  # batches in a row that read nothing end the run


def backfill(
    session_factory: SessionFactory,
    client: Client,
    *,
    ahora: datetime,
    dias: int,
    lote: int,
    max_lotes: int,
    pausa: float,
    pausa_lote: float,
    dormir: Callable[[float], None] = time.sleep,
    informar: Callable[[str], None] = print,
) -> int:
    """Read who answered the pending calls of the last `dias` days in batches, each call at most once per run (one
    that fails is left for the next run and never blocks the others). 0 when nothing is left or the batch cap was
    reached; 1 when calls are still pending after failing, or after SIN_AVANCE batches in a row read nothing (a rate
    limit or Anura failing): run it again later, it resumes where it stopped."""
    desde = ahora - timedelta(days=dias)
    intentadas: set[int] = set()
    sin_avance = 0
    for numero in range(1, max_lotes + 1):
        pendientes = [i for i in sin_atender(session_factory, desde, None) if i not in intentadas]
        if not pendientes:
            fallidas = len(intentadas & set(sin_atender(session_factory, desde, None)))
            if fallidas:
                informar(f"Quedan {fallidas} que fallaron: volvé a correrlo más tarde.")
                return 1
            informar("Listo: no queda nada pendiente.")
            return 0
        tanda = pendientes[:lote]
        intentadas.update(tanda)
        atribuidas = atribuir_atendio(
            session_factory,
            client,
            desde=desde,
            should_stop=lambda: False,
            tiempo_restante=lambda: SIN_TOPE,
            pausa=lambda: dormir(pausa),
            pendientes=tanda,
        )
        leidas = len(set(tanda) - set(sin_atender(session_factory, desde, None)))
        informar(f"Lote {numero}: {leidas} leídas, {atribuidas} atribuidas, {len(pendientes) - leidas} pendientes.")
        sin_avance = 0 if leidas else sin_avance + 1
        if sin_avance >= SIN_AVANCE:
            informar("Sin avance (límite de Anura o error): volvé a correrlo más tarde.")
            return 1
        dormir(pausa_lote)
    informar(f"Tope de {max_lotes} lotes: volvé a correrlo para seguir.")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Backfill who answered Anura incoming calls (one-off; only reads Anura)"
    )
    parser.add_argument("--dias", type=int, default=30, help="Días hacia atrás (default 30)")
    parser.add_argument("--lote", type=int, default=20, help="Llamadas por lote (default 20)")
    parser.add_argument("--max-lotes", type=int, default=100, help="Lotes por corrida (default 100)")
    parser.add_argument("--pausa", type=float, default=2.0, help="Segundos entre lecturas a Anura (default 2)")
    parser.add_argument("--pausa-lote", type=float, default=30.0, help="Segundos entre lotes (default 30)")
    parser.add_argument("--dry-run", action="store_true", help="Solo cuenta las pendientes; no lee Anura ni escribe")
    args = parser.parse_args(argv)
    ahora = datetime.now(UTC)
    if args.dry_run:
        print(f"Pendientes: {len(sin_atender(SessionLocal, ahora - timedelta(days=args.dias), None))}")
        return 0
    if not (settings.ANURA_CLIENT_ID and settings.ANURA_CLIENT_PASSWORD and settings.ANURA_REFRESH_TOKEN):
        print("Anura no está configurado (ANURA_CLIENT_ID / ANURA_CLIENT_PASSWORD / ANURA_REFRESH_TOKEN).")
        return 2
    tokens = acceso.construir_tokens(SessionLocal, origen=ORIGEN, config=settings)
    client = AnuraClient(settings.ANURA_API_URL, tokens)
    try:
        return backfill(
            SessionLocal,
            client,
            ahora=ahora,
            dias=args.dias,
            lote=args.lote,
            max_lotes=args.max_lotes,
            pausa=args.pausa,
            pausa_lote=args.pausa_lote,
        )
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
