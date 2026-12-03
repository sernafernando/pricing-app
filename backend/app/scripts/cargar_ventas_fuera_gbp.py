"""Backfill of the live ventas por fuera (live-GBP study §10 slice 3, owner L0212-gbp-9 e: from October 2026).

DRY-RUN BY DEFAULT: reads the GBP mirror and the current operations in a read-only transaction and prints what the
load would leave per month and salesperson next to what the board shows today, the documents left out by a check,
the possible double invoices, the PDF operations it would retire and the manual fixes that follow their line.

    python app/scripts/cargar_ventas_fuera_gbp.py                       # dry-run, 2026-10-01 .. today
    python app/scripts/cargar_ventas_fuera_gbp.py --hasta 2026-11-30    # dry-run, a range
    python app/scripts/cargar_ventas_fuera_gbp.py --aplicar --backup-dir /srv/backups   # owner OK only
    python app/scripts/cargar_ventas_fuera_gbp.py --restaurar /srv/backups/ventas_fuera_pdf_<ts>.json  # rollback

`--aplicar` (prod only with the owner's OK): first writes a JSON backup of the PDF operations dated in the range
(with their lines), then loads the GBP documents (`operaciones.aplicar`) and retires the PDF operations of the range
that GBP did not take over (documents outside the por fuera scope: VENDEDOR TN, the ML series, owner a), all in one
transaction. The GBP mirror is never touched (L0212-gbp-8). Rollback: set VENTAS_FUERA_GBP_VIVO_ENABLED=false and
restart the worker, then `--restaurar <backup>` removes the GBP operations of the backup's range and puts the PDF ones
and their manual fixes back with their ids.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional

backend_dir = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_dir))

from sqlalchemy import Date, DateTime, Table, case, delete, func, insert, select, text, tuple_  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.models.venta_fuera_pdf import (  # noqa: E402
    VentaFueraLineaOverride,
    VentaFueraOperacion,
    VentaFueraOperacionLinea,
)
from app.services.ventas_fuera_gbp import operaciones  # noqa: E402
from app.services.ventas_fuera_gbp.vigencia import ORIGEN_GBP, ORIGEN_PDF, VIVO_DESDE  # noqa: E402
from app.services.ventas_fuera_pdf.ventas import COSTO_D_FACTOR  # noqa: E402

CERO = Decimal("0")
OP, LN, OV = VentaFueraOperacion.__table__, VentaFueraOperacionLinea.__table__, VentaFueraLineaOverride.__table__


@dataclass
class Cifras:
    documentos: int = 0
    unidades: Decimal = CERO
    venta_sin_iva: Decimal = CERO
    costo_d: Decimal = CERO
    total_gauss: Decimal = CERO  # the board's: lines with a cost only (S8)
    recargo: Decimal = CERO

    def sumar(self, unidades: Decimal, venta: Decimal, costo: Decimal, total_gauss: Optional[Decimal] = None) -> None:
        """`costo`: Costo D (0 = unknown); `total_gauss` defaults to venta - costo for a line with a cost."""
        self.unidades += unidades
        self.venta_sin_iva += venta
        self.costo_d += costo
        self.total_gauss += (venta - costo if costo else CERO) if total_gauss is None else total_gauss


@dataclass
class Comparacion:
    """What the board shows today (`tablero`) and what the load would leave (`vivo`), by month and salesperson."""

    tablero: dict[tuple[str, str], Cifras] = field(default_factory=lambda: defaultdict(Cifras))
    vivo: dict[tuple[str, str], Cifras] = field(default_factory=lambda: defaultdict(Cifras))


def _mes(fecha: date) -> str:
    return fecha.strftime("%Y-%m")


def comparar(db: Session, plan: operaciones.Plan, desde: date, hasta: date) -> Comparacion:
    """The board's por fuera figures (every stored operation of the range of the company GBP loads) against the
    plan's (Costo D on the cost)."""
    comparacion = Comparacion()
    for fecha, vendedor, op_id, recargo, unidades, venta, costo, total_gauss in db.execute(
        select(
            OP.c.fecha,
            OP.c.vendedor,
            OP.c.id,
            OP.c.recargo_financiero,
            func.coalesce(func.sum(LN.c.cantidad), 0),
            func.coalesce(func.sum(LN.c.precio), 0),
            func.coalesce(func.sum(LN.c.precio_costo), 0),
            func.coalesce(
                func.sum(case((LN.c.precio_costo != 0, LN.c.precio - LN.c.precio_costo * COSTO_D_FACTOR), else_=0)), 0
            ),
        )
        .select_from(OP.outerjoin(LN, LN.c.operacion_id == OP.c.id))
        .where(OP.c.empresa == operaciones.EMPRESA_GBP, OP.c.fecha.between(desde, hasta))
        .group_by(OP.c.fecha, OP.c.vendedor, OP.c.id, OP.c.recargo_financiero)
    ):
        cifras = comparacion.tablero[(_mes(fecha), vendedor)]
        cifras.documentos += 1
        cifras.recargo += Decimal(recargo)
        cifras.sumar(Decimal(unidades), Decimal(venta), Decimal(costo) * COSTO_D_FACTOR, Decimal(total_gauss))
    for doc in plan.ok:
        cifras = comparacion.vivo[(_mes(doc.fecha), doc.vendedor)]
        cifras.documentos += 1
        cifras.recargo += doc.recargo
        for ln in doc.lineas:
            cifras.sumar(ln.cantidad, ln.precio, (ln.costo or CERO) * COSTO_D_FACTOR)
    return comparacion


def pdf_a_retirar(db: Session, plan: operaciones.Plan, desde: date, hasta: date) -> list[VentaFueraOperacion]:
    """The PDF operations of the range whose document is not in the GBP por fuera scope (VENDEDOR TN, the ML series:
    owner a). A document GBP holds in the scope keeps its PDF operation whatever its check said (fail closed: a sale a
    check left out does not vanish from the board); the load takes it over only when it passes."""
    tomadas = {(operaciones.EMPRESA_GBP, *d.clave) for d in plan.documentos}
    pdf = db.scalars(
        select(VentaFueraOperacion).where(
            VentaFueraOperacion.empresa == operaciones.EMPRESA_GBP,
            VentaFueraOperacion.origen == ORIGEN_PDF,
            VentaFueraOperacion.fecha.between(max(desde, VIVO_DESDE), hasta),
        )
    ).all()
    return [op for op in pdf if (op.empresa, op.tipo, op.letra, op.punto_venta, op.numero) not in tomadas]


def overrides_en_juego(db: Session, plan: operaciones.Plan) -> int:
    """Manual fixes on documents the load takes over from a PDF operation (they follow their line, `operaciones`)."""
    claves = [d.clave for d in plan.ok]
    if not claves:
        return 0
    return db.scalar(
        select(func.count()).where(
            OV.c.empresa == operaciones.EMPRESA_GBP,
            tuple_(OV.c.tipo, OV.c.letra, OV.c.punto_venta, OV.c.numero).in_(claves),
        )
    )


def _fila(cifras: Cifras) -> str:
    return (
        f"{cifras.documentos:>6} {cifras.unidades:>10.0f} {cifras.venta_sin_iva:>18,.2f} {cifras.costo_d:>18,.2f}"
        f" {cifras.total_gauss:>18,.2f} {cifras.recargo:>14,.2f}"
    )


def imprimir(db: Session, plan: operaciones.Plan, desde: date, hasta: date) -> None:
    comparacion = comparar(db, plan, desde, hasta)
    cabecera = f"{'mes':<8} {'vendedor':<26} {'origen':<8} {'docs':>6} {'unidades':>10} {'venta sin IVA':>18} {'costo D':>18} {'total Gauss':>18} {'recargo':>14}"
    print(cabecera)
    for mes, vendedor in sorted(set(comparacion.tablero) | set(comparacion.vivo)):
        for origen, tabla in (("tablero", comparacion.tablero), ("vivo", comparacion.vivo)):
            if (mes, vendedor) in tabla:
                print(f"{mes:<8} {vendedor[:26]:<26} {origen:<8} {_fila(tabla[(mes, vendedor)])}")
    for mes in sorted({m for m, _ in comparacion.tablero} | {m for m, _ in comparacion.vivo}):
        for origen, tabla in (("tablero", comparacion.tablero), ("vivo", comparacion.vivo)):
            total = Cifras()
            for (m, _), c in tabla.items():
                if m == mes:
                    total.documentos += c.documentos
                    total.recargo += c.recargo
                    total.sumar(c.unidades, c.venta_sin_iva, c.costo_d, c.total_gauss)
            print(f"{mes:<8} {'TOTAL':<26} {origen:<8} {_fila(total)}")
    estados: dict[str, list[operaciones.DocumentoGbp]] = defaultdict(list)
    for d in plan.excluidos:
        estados[d.estado].append(d)
    print(f"\nExcluded by a check: {sum(len(v) for v in estados.values())}")
    for estado, docs in sorted(estados.items()):
        print(f"  {estado}: {len(docs)} (ct {', '.join(str(d.ct_transaction) for d in docs[:20])})")
    print(f"Possible double invoices (counted, warning only): {len(plan.posibles_dobles)} {plan.posibles_dobles[:20]}")
    retirar = pdf_a_retirar(db, plan, desde, hasta)
    print(
        f"PDF operations to retire (outside the por fuera scope): {len(retirar)},"
        f" {sum((op.total_lineas for op in retirar), CERO):,.2f} sin IVA"
    )
    print(f"Manual fixes on documents taken over from a PDF operation: {overrides_en_juego(db, plan)}")


def _respaldo(db: Session, desde: date, hasta: date) -> dict[str, Any]:
    """The PDF operations of the range, their lines and the manual fixes of their documents (the load may move a fix
    onto its GBP line, `operaciones._llevar_overrides`)."""
    ops = (
        db.execute(
            select(OP).where(
                OP.c.empresa == operaciones.EMPRESA_GBP, OP.c.origen == ORIGEN_PDF, OP.c.fecha.between(desde, hasta)
            )
        )
        .mappings()
        .all()
    )
    ids = [op["id"] for op in ops]
    lineas = db.execute(select(LN).where(LN.c.operacion_id.in_(ids))).mappings().all() if ids else []
    claves = {(op["empresa"], op["tipo"], op["letra"], op["punto_venta"], op["numero"]) for op in ops}
    overrides = (
        db.execute(
            select(OV).where(tuple_(OV.c.empresa, OV.c.tipo, OV.c.letra, OV.c.punto_venta, OV.c.numero).in_(claves))
        )
        .mappings()
        .all()
        if claves
        else []
    )
    return {
        "desde": desde.isoformat(),
        "hasta": hasta.isoformat(),
        "operaciones": [dict(op) for op in ops],
        "lineas": [dict(ln) for ln in lineas],
        "overrides": [dict(o) for o in overrides],
    }


def _json(valor: Any) -> Any:
    if isinstance(valor, (date, datetime)):
        return valor.isoformat()
    if isinstance(valor, Decimal):
        return str(valor)
    raise TypeError(type(valor))


def aplicar(db: Session, desde: date, hasta: date, backup_dir: Path) -> Path:
    """Backup, load and retire in one transaction (committed here). Returns the backup file."""
    plan = operaciones.planificar(db, desde, hasta)
    sin_clave = [d.ct_transaction for d in plan.documentos if d.estado == operaciones.SIN_CLAVE]
    if sin_clave:  # fail closed: its PDF operation cannot be matched and would be retired as out of scope
        raise SystemExit(f"{len(sin_clave)} document(s) SIN_CLAVE (ct {sin_clave[:20]}): fix them in GBP first.")
    backup_dir.mkdir(parents=True, exist_ok=True)
    archivo = backup_dir / f"ventas_fuera_pdf_{datetime.now():%Y%m%d_%H%M%S}.json"
    archivo.write_text(json.dumps(_respaldo(db, desde, hasta), default=_json))
    retirar = pdf_a_retirar(db, plan, desde, hasta)
    resultado = operaciones.aplicar(db, plan, desde, hasta)
    for op in retirar:
        db.delete(op)
    db.commit()
    print(f"Backup: {archivo}")
    print(f"GBP operations: {resultado}; PDF operations retired: {len(retirar)}; excluded: {len(plan.excluidos)}")
    return archivo


def _filas(tabla: Table, filas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Backup rows back to column values: the dates and timestamps the JSON stored as text."""
    tipos = {c.name: c.type for c in tabla.c}

    def valor(columna: str, v: Any) -> Any:
        if isinstance(v, str) and isinstance(tipos[columna], DateTime):
            return datetime.fromisoformat(v)
        if isinstance(v, str) and isinstance(tipos[columna], Date):
            return date.fromisoformat(v[:10])
        return v

    return [{k: valor(k, v) for k, v in fila.items()} for fila in filas]


def restaurar(db: Session, archivo: Path) -> None:
    """Rollback of `aplicar`: the GBP operations of the backup's range go, the backed-up PDF ones and the manual fixes
    of their documents come back as they were. Refused while the live load is on: its next run (5 minutes) would load
    the GBP operations again. Set VENTAS_FUERA_GBP_VIVO_ENABLED=false and restart the worker first."""
    if settings.VENTAS_FUERA_GBP_VIVO_ENABLED:
        raise SystemExit(
            "The live load is on: set VENTAS_FUERA_GBP_VIVO_ENABLED=false and restart the worker before restoring."
        )
    datos = json.loads(archivo.read_text())
    desde, hasta = date.fromisoformat(datos["desde"]), date.fromisoformat(datos["hasta"])
    db.execute(delete(OP).where(OP.c.origen == ORIGEN_GBP, OP.c.fecha.between(desde, hasta)))
    ids = [op["id"] for op in datos["operaciones"]]
    db.execute(delete(OP).where(OP.c.id.in_(ids)))
    overrides = datos.get("overrides", [])
    db.execute(delete(OV).where(OV.c.id.in_([o["id"] for o in overrides])))
    for tabla, filas in ((OP, datos["operaciones"]), (LN, datos["lineas"]), (OV, overrides)):
        if filas:
            db.execute(insert(tabla), _filas(tabla, filas))
        db.execute(
            text(f"SELECT setval(pg_get_serial_sequence('{tabla.name}', 'id'), (SELECT max(id) FROM {tabla.name}))")
        )
    db.commit()
    print(
        f"Restored {len(ids)} PDF operations and {len(overrides)} manual fixes of {desde}..{hasta};"
        " GBP operations of that range removed."
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Backfill of ventas por fuera from GBP (dry-run by default)")
    parser.add_argument("--desde", type=date.fromisoformat, default=VIVO_DESDE)
    parser.add_argument("--hasta", type=date.fromisoformat, default=date.today())
    parser.add_argument("--aplicar", action="store_true", help="write (owner OK only); default is a dry-run")
    parser.add_argument("--backup-dir", type=Path, default=Path("backups"))
    parser.add_argument("--restaurar", type=Path, default=None, help="rollback from a backup file")
    args = parser.parse_args()
    desde = max(args.desde, VIVO_DESDE)

    from dotenv import load_dotenv

    load_dotenv(dotenv_path=backend_dir / ".env")
    from app.core.database import SessionLocal

    db = SessionLocal()
    try:
        if args.restaurar:
            restaurar(db, args.restaurar)
        elif args.aplicar:
            aplicar(db, desde, args.hasta, args.backup_dir)
        else:
            db.execute(text("SET TRANSACTION READ ONLY"))
            print(f"DRY-RUN ventas por fuera from GBP, {desde} .. {args.hasta} (nothing is written)\n")
            imprimir(db, operaciones.planificar(db, desde, args.hasta), desde, args.hasta)
            db.rollback()
    finally:
        db.close()


if __name__ == "__main__":
    main()
