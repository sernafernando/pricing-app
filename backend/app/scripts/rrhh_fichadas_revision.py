"""Review of stored punches after the work-day fix (2026-12-16). Read-only unless --aplicar.

1. Hikvision types: the device sends no entry/exit; the sync stored most exits as "entrada". Lists every Hikvision
   punch whose stored type differs from the work-day rule (first entrada, last salida, in between "entrada"; a
   00:00-03:00 punch closes the previous day). --aplicar rewrites only those types, in one transaction. The screens
   no longer read the stored type, so this only aligns the column.
2. Manual punches: the form's time was stored as UTC wall time, so people typed it 3h ahead. Stored instants do not
   move with the deploy: a punch typed with the workaround shows right before and after; one typed without it shows
   3h early before and after. Lists them all (id, employee, typed, stored, shown, after the fix) for RRHH to point
   out the wrong ones. Never rewritten here.

Usage: python -m app.scripts.rrhh_fichadas_revision [--desde YYYY-MM-DD] [--aplicar]
"""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime, timezone

from app.core.database import SessionLocal
from app.models.rrhh_fichada import RRHHFichada
from app.services.rrhh_jornada import SALIDA, hora_local, jornadas_por_empleado


def tipos_a_corregir(fichadas: list) -> list[tuple]:
    """(fichada, tipo nuevo) for every Hikvision punch whose stored type breaks the work-day rule."""
    cambios = []
    clave = lambda f: f.empleado_id or f"hik-{f.hikvision_employee_no}"  # noqa: E731
    for dias in jornadas_por_empleado(fichadas, clave).values():
        for jornada in dias:
            for f in jornada.fichadas:
                nuevo = "salida" if jornada.rol(f) == SALIDA else "entrada"
                if f.origen == "hikvision" and f.tipo != nuevo:
                    cambios.append((f, nuevo))
    return cambios


def _utc(ts: datetime) -> datetime:
    return ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts.astimezone(timezone.utc)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--desde", type=date.fromisoformat, default=date(2026, 1, 1))
    parser.add_argument("--aplicar", action="store_true", help="rewrite the Hikvision types listed")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        fichadas = db.query(RRHHFichada).filter(RRHHFichada.timestamp >= args.desde).all()
        cambios = tipos_a_corregir(fichadas)
        por_mes = Counter((hora_local(f.timestamp).strftime("%Y-%m"), nuevo) for f, nuevo in cambios)
        print(f"1. Hikvision types to fix: {len(cambios)} of {sum(f.origen == 'hikvision' for f in fichadas)}")
        for (mes, nuevo), n in sorted(por_mes.items()):
            print(f"   {mes} -> {nuevo}: {n}")
        for f, nuevo in sorted(cambios, key=lambda c: c[0].timestamp)[-10:]:
            print(f"   e.g. id={f.id} emp={f.empleado_id} {hora_local(f.timestamp):%Y-%m-%d %H:%M} {f.tipo} -> {nuevo}")

        manuales = sorted((f for f in fichadas if f.origen == "manual"), key=lambda f: f.timestamp)
        print(f"2. Manual punches: {len(manuales)} (typed = UTC wall time stored; shown = Buenos Aires)")
        print("   id | emp | typed | stored UTC | shown before | shown after | motivo")
        for f in manuales:
            utc = _utc(f.timestamp)
            local = hora_local(utc)
            motivo = (f.motivo_manual or "")[:40].replace("\n", " ")
            print(
                f"   {f.id} | {f.empleado_id} | {utc:%Y-%m-%d %H:%M} | {utc:%Y-%m-%d %H:%M}Z | "
                f"{local:%Y-%m-%d %H:%M} | {local:%Y-%m-%d %H:%M} | {motivo}"
            )

        if args.aplicar:
            for f, nuevo in cambios:
                f.tipo = nuevo
            db.commit()
            print(f"Applied: {len(cambios)} Hikvision types rewritten.")
        else:
            db.rollback()
            print("Dry run: nothing written. Re-run with --aplicar to rewrite the Hikvision types of section 1.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
