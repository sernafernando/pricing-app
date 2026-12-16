"""Review of stored punches after the work-day fix (2026-12-16). Read-only unless --aplicar.

1. Hikvision types: the device sends no entry/exit; the sync stored most exits as "entrada". Lists every Hikvision
   punch whose stored type differs from the work-day rule (first entrada, last salida, in between "entrada"; a
   00:00-03:00 punch closes the previous day's open entrada). --aplicar rewrites only those types, in batches of
   LOTE rows, one transaction each, waiting at most LOCK_TIMEOUT for a locked row; a failed batch is logged and the
   run goes on. The screens no longer read the stored type, so this only aligns the column.
2. Manual punches: the form's time was stored as UTC wall time, so people typed it 3h ahead. Stored instants do not
   move with the deploy: a punch typed with the workaround shows right before and after; one typed without it shows
   3h early before and after. Lists them all (id, employee, typed, stored, shown, after the fix) for RRHH to point
   out the wrong ones. Never rewritten here.
3. Punches the owner keeps as they are (MANTENER, 2026-12-16: "dejalas como están, o sea que digan la misma hora que
   dicen hoy, no las cambies"): checks that each one shows the same time after the fix as today, and compares the
   hours of its day today (UTC day, stored types paired) and after the fix, flagging a change those punches cause.

--desde is a Buenos Aires day: punches from that day on are reviewed; the day before is read as context only, so
the first day's early punches and the 00:00-03:00 rule group as they do on screen.

Usage: python -m app.scripts.rrhh_fichadas_revision [--desde YYYY-MM-DD] [--aplicar]
"""

from __future__ import annotations

import argparse
import logging
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.models.rrhh_fichada import RRHHFichada
from app.services.rrhh_jornada import SALIDA, TZ, dias_locales, hora_local, jornadas, jornadas_por_empleado
from app.services.sell_out.queue import lock_timeout

logger = logging.getLogger(__name__)

LOTE = 500
LOCK_TIMEOUT = "5s"
# Manual punches the owner keeps untouched (2026-12-16); see section 3.
MANTENER = (6919, 7077, 7078, 7293)


def _clave(f: Any) -> Any:
    return f.empleado_id or f"hik-{f.hikvision_employee_no}"


def cargar_fichadas(db: Session, desde: date) -> list[RRHHFichada]:
    """Punches from the local day before `desde` on: that day is context for the first reviewed day."""
    inicio, _ = dias_locales(desde - timedelta(days=1), desde)
    return db.query(RRHHFichada).filter(RRHHFichada.timestamp >= inicio).all()


def _revisada(f: Any, desde: date | None) -> bool:
    return desde is None or hora_local(f.timestamp).date() >= desde


def tipos_a_corregir(fichadas: list, desde: date | None = None) -> list[tuple]:
    """(fichada, tipo nuevo) for every Hikvision punch from local day `desde` on whose stored type breaks the
    work-day rule. Earlier punches are context: they shape the work days, they are never changed."""
    cambios = []
    for dias in jornadas_por_empleado(fichadas, _clave).values():
        for jornada in dias:
            for f in jornada.fichadas:
                nuevo = "salida" if jornada.rol(f) == SALIDA else "entrada"
                if f.origen == "hikvision" and f.tipo != nuevo and _revisada(f, desde):
                    cambios.append((f, nuevo))
    return cambios


def _escribir_lote(db: Session, lote: list[tuple]) -> None:
    with lock_timeout(db, LOCK_TIMEOUT):
        for nuevo in ("entrada", "salida"):
            ids = [f.id for f, n in lote if n == nuevo]
            if ids:
                db.query(RRHHFichada).filter(RRHHFichada.id.in_(ids)).update(
                    {RRHHFichada.tipo: nuevo}, synchronize_session=False
                )


def aplicar(db: Session, cambios: list[tuple], lote: int = LOTE) -> dict[str, int]:
    """Rewrites the types in batches of `lote`, one commit each. A batch that fails (a lock not taken in time, any
    database error) is rolled back and counted as failed; the next batch still runs."""
    resultado = {"changed": 0, "failed": 0}
    for i in range(0, len(cambios), lote):
        parte = cambios[i : i + lote]
        try:
            _escribir_lote(db, parte)
            db.commit()
            resultado["changed"] += len(parte)
            logger.info("Batch %d: %d types rewritten", i // lote + 1, len(parte))
        except SQLAlchemyError as exc:
            db.rollback()
            resultado["failed"] += len(parte)
            logger.error("Batch %d failed, %d rows left as they were: %s", i // lote + 1, len(parte), exc)
    return resultado


def _utc(ts: datetime) -> datetime:
    return ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts.astimezone(timezone.utc)


def _minutos_hoy(fichadas: Iterable[Any]) -> int:
    """Hours of a day as the screen computed them before the fix: i-th stored entrada paired with i-th salida."""
    orden = sorted(fichadas, key=lambda f: _utc(f.timestamp))
    entradas = [f for f in orden if f.tipo == "entrada"]
    salidas = [f for f in orden if f.tipo == "salida"]
    segundos = sum(max((_utc(s.timestamp) - _utc(e.timestamp)).total_seconds(), 0) for e, s in zip(entradas, salidas))
    return int(segundos // 60)


def _minutos_despues(fichadas: list, f: Any) -> int | None:
    for jornada in jornadas(fichadas):
        if any(x is f for x in jornada.fichadas):
            return jornada.minutos
    return None


def mantenidas(fichadas: list, ids: Iterable[int] = MANTENER) -> list[dict]:
    """For each kept punch: the time it shows today and after the fix, and its day's hours today and after.
    `por_estas` says whether those hours change because of the kept punches (same day without them changes by a
    different amount)."""
    ids = set(ids)
    filas = []
    for f in sorted((x for x in fichadas if x.id in ids), key=lambda x: x.id):
        propias = [x for x in fichadas if _clave(x) == _clave(f)]
        dia_utc = [x for x in propias if _utc(x.timestamp).date() == _utc(f.timestamp).date()]
        hoy, despues = _minutos_hoy(dia_utc), _minutos_despues(propias, f)
        sin = [x for x in propias if x.id not in ids]
        ancla = min(  # the kept punch's day, rebuilt without the kept punches, from a punch of that same day
            (x for x in sin if hora_local(x.timestamp).date() == hora_local(f.timestamp).date()),
            key=lambda x: x.timestamp,
            default=None,
        )
        hoy_sin = _minutos_hoy([x for x in dia_utc if x.id not in ids])
        despues_sin = _minutos_despues(sin, ancla) if ancla is not None else None
        filas.append(
            {
                "id": f.id,
                "empleado_id": f.empleado_id,
                "hora_hoy": _utc(f.timestamp).astimezone(TZ).strftime("%Y-%m-%d %H:%M"),  # the old screen: browser time
                "hora_despues": hora_local(f.timestamp).strftime("%Y-%m-%d %H:%M"),
                "minutos_hoy": hoy,
                "minutos_despues": despues,
                "por_estas": (despues or 0) - (despues_sin or 0) != hoy - hoy_sin,
            }
        )
    return filas


def _hm(minutos: int | None) -> str:
    return "-" if minutos is None else f"{minutos // 60}h{minutos % 60:02d}m"


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--desde", type=date.fromisoformat, default=date(2026, 1, 1), help="Buenos Aires day")
    parser.add_argument("--aplicar", action="store_true", help="rewrite the Hikvision types listed")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        fichadas = cargar_fichadas(db, args.desde)
        revisadas = [f for f in fichadas if _revisada(f, args.desde)]
        cambios = tipos_a_corregir(fichadas, args.desde)
        hikvision = sum(f.origen == "hikvision" for f in revisadas)
        por_mes = Counter((hora_local(f.timestamp).strftime("%Y-%m"), nuevo) for f, nuevo in cambios)
        logger.info("1. Hikvision types to fix: %d of %d", len(cambios), hikvision)
        for (mes, nuevo), n in sorted(por_mes.items()):
            logger.info("   %s -> %s: %d", mes, nuevo, n)
        for f, nuevo in sorted(cambios, key=lambda c: c[0].timestamp)[-10:]:
            logger.info(
                "   e.g. id=%s emp=%s %s %s -> %s",
                f.id,
                f.empleado_id,
                f"{hora_local(f.timestamp):%Y-%m-%d %H:%M}",
                f.tipo,
                nuevo,
            )

        manuales = sorted((f for f in revisadas if f.origen == "manual"), key=lambda f: f.timestamp)
        logger.info("2. Manual punches: %d (typed = UTC wall time stored; shown = Buenos Aires)", len(manuales))
        logger.info("   id | emp | typed | stored UTC | shown before | shown after | motivo")
        for f in manuales:
            utc = _utc(f.timestamp)
            local = hora_local(utc)
            motivo = (f.motivo_manual or "")[:40].replace("\n", " ")
            logger.info(
                "   %s | %s | %s | %sZ | %s | %s | %s",
                f.id,
                f.empleado_id,
                f"{utc:%Y-%m-%d %H:%M}",
                f"{utc:%Y-%m-%d %H:%M}",
                f"{local:%Y-%m-%d %H:%M}",
                f"{local:%Y-%m-%d %H:%M}",
                motivo,
            )

        filas = mantenidas(fichadas)
        logger.info("3. Kept as they are (owner 2026-12-16): %d", len(filas))
        logger.info("   id | emp | shown today | shown after | day hours today | after | changed by these")
        for r in filas:
            logger.info(
                "   %s | %s | %s | %s | %s | %s | %s",
                r["id"],
                r["empleado_id"],
                r["hora_hoy"],
                r["hora_despues"],
                _hm(r["minutos_hoy"]),
                _hm(r["minutos_despues"]),
                "YES" if r["por_estas"] else "no",
            )
        movidas = [r["id"] for r in filas if r["hora_hoy"] != r["hora_despues"]]
        if movidas:
            raise SystemExit(f"Kept punches would show another time after the fix: {movidas}. Nothing written.")

        resultado = {"changed": 0, "failed": 0}
        if args.aplicar:
            resultado = aplicar(db, cambios)
        else:
            db.rollback()
            logger.info("Dry run: nothing written. Re-run with --aplicar to rewrite the Hikvision types of section 1.")
        logger.info(
            "Summary: ok=%d changed=%d failed=%d (of %d Hikvision punches reviewed)",
            hikvision - len(cambios),
            resultado["changed"],
            resultado["failed"],
            hikvision,
        )
    finally:
        db.close()


if __name__ == "__main__":
    main()
