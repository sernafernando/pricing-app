"""One-off repair of the stored Ventas por fuera metrics (`ventas_fuera_ml_metricas`) of past documents, live-GBP study
§8 slice 1 (S7).

The old aggregator gave a $0 line outside any combo the sum of the document's priced lines (prod ct 810317: a
notebook plus a free mouse stored as two notebooks). The aggregator now writes a combo as ONE row at the combo price
and every other line at its own amount (`services/ventas_fuera_gbp/lineas.py`), but it only upserts the rows it
produces, and only inside its window. This script rewrites, from the same rule, every document of the period whose
stored rows differ from it: rows the rule produces are upserted, and rows it no longer produces are removed. Only
documents that still have eligible GBP lines are touched. The GBP copies (`tb_*`) are only read.

    python app/scripts/reparar_combos_metricas_fuera.py [--desde 2025-01-01] [--hasta <today>]
        dry-run (default): per document ct, doc, salesperson, before vs after (rows, Σ monto, Σ costo) and totals;
        read-only transaction, writes nothing
    ... --apply
        first copies every row of those documents (each one it changes or removes) into
        ventas_fuera_ml_metricas_backup_combos_<YYYYMMDDHHMM>, then rewrites them in one transaction per batch,
        with the post-write guard
    python app/scripts/reparar_combos_metricas_fuera.py --rollback ventas_fuera_ml_metricas_backup_combos_<...>
        puts the backed-up rows back: the documents' current rows are replaced by the backup's

Run in prod only with the owner's OK.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Callable, Optional, Sequence

backend_dir = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_dir))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.models.venta_fuera_ml_metrica import VentaFueraMLMetrica  # noqa: E402
from app.scripts import agregar_metricas_fuera_ml as cron  # noqa: E402
from app.services.ventas_fuera_gbp.guardia import verificar_documentos  # noqa: E402
from app.services.ventas_fuera_gbp.lineas import monto_por_documento  # noqa: E402

TABLA = "ventas_fuera_ml_metricas"
PREFIJO_BACKUP = f"{TABLA}_backup_combos_"
_BACKUP = re.compile(rf"^{PREFIJO_BACKUP}\d{{12}}$")
DESDE_DEFAULT = date(2025, 1, 1)
LOTE = 200
_CENT = Decimal("0.01")


def _centavos(valor) -> Optional[Decimal]:
    """As the NUMERIC(18, 2) column stores it (Postgres rounds half away from zero)."""
    return None if valor is None else Decimal(valor).quantize(_CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Resumen:
    filas: int = 0
    monto: Decimal = Decimal(0)
    costo: Decimal = Decimal(0)  # known costs only

    def __add__(self, otro: "Resumen") -> "Resumen":
        return Resumen(self.filas + otro.filas, self.monto + otro.monto, self.costo + otro.costo)


def _resumen(filas: dict[int, tuple[Optional[Decimal], Optional[Decimal]]]) -> Resumen:
    return Resumen(
        len(filas),
        sum((m or Decimal(0) for m, _ in filas.values()), Decimal(0)),
        sum((c or Decimal(0) for _, c in filas.values()), Decimal(0)),
    )


@dataclass
class DocumentoPlan:
    ct_transaction: int
    doc: str
    vendedor: Optional[str]
    antes: Resumen
    despues: Resumen
    filas: list  # the rows the rule produces (`agregar_metricas_fuera_ml.filas_ventas_fuera_ml`)
    esperado: Decimal  # Σ own qty x price of its eligible lines (post-write guard)


@dataclass
class Plan:
    desde: date
    hasta: date
    documentos: list[DocumentoPlan] = field(default_factory=list)

    @property
    def total_antes(self) -> Resumen:
        return sum((d.antes for d in self.documentos), Resumen())

    @property
    def total_despues(self) -> Resumen:
        return sum((d.despues for d in self.documentos), Resumen())


def planificar(db: Session, desde: date, hasta: date) -> Plan:
    """The documents of the period whose stored rows differ from the rule (a row added, removed, or with another
    amount or cost), with what they hold now and what the rule writes."""
    lineas = cron.obtener_lineas_fuera_ml(db, f"{desde} 00:00:00", f"{hasta} 23:59:59")
    filas = cron.filas_ventas_fuera_ml(db, lineas)
    esperado = monto_por_documento(lineas)
    hoy = date.today()
    nuevas: dict[int, dict[int, tuple]] = {}
    por_ct: dict[int, list] = {}
    for fila in filas:
        datos = cron.datos_fila(fila, hoy)
        nuevas.setdefault(fila.ct_transaction, {})[fila.it_transaction] = (
            _centavos(datos["monto_total"]),
            _centavos(datos["costo_total"]),
        )
        por_ct.setdefault(fila.ct_transaction, []).append(fila)
    guardadas: dict[int, dict[int, tuple]] = {}
    for ct, it, monto, costo in db.execute(
        text(
            f"SELECT ct_transaction, it_transaction, monto_total, costo_total FROM {TABLA} WHERE ct_transaction = ANY(:cts)"
        ),
        {"cts": sorted(nuevas)},
    ):
        guardadas.setdefault(ct, {})[it] = (monto, costo)
    plan = Plan(desde, hasta)
    for ct in sorted(nuevas):
        antes, despues = guardadas.get(ct, {}), nuevas[ct]
        if antes == despues:
            continue
        primera = por_ct[ct][0]
        plan.documentos.append(
            DocumentoPlan(
                ct_transaction=ct,
                doc=f"{primera.tipo_comprobante or ''} {primera.numero_comprobante or ''}".strip(),
                vendedor=primera.vendedor,
                antes=_resumen(antes),
                despues=_resumen(despues),
                filas=por_ct[ct],
                esperado=esperado[ct],
            )
        )
    return plan


def _texto(r: Resumen) -> str:
    return f"{r.filas} filas ${r.monto:,.2f} (costo ${r.costo:,.2f})"


def imprimir_plan(plan: Plan, modo: str) -> None:
    print("=" * 60)
    print(f"REPARAR COMBOS MÉTRICAS POR FUERA - {modo}")
    print(f"Rango: {plan.desde} a {plan.hasta}")
    print("=" * 60)
    for d in plan.documentos:
        print(f"ct {d.ct_transaction} | {d.doc} | {d.vendedor or '-'}")
        print(f"    antes {_texto(d.antes)}")
        print(f"    después {_texto(d.despues)}")
    antes, despues = plan.total_antes, plan.total_despues
    print("-" * 60)
    print(f"Documentos que cambian: {len(plan.documentos)}")
    print(f"Total antes:   {_texto(antes)}")
    print(f"Total después: {_texto(despues)}")
    print(f"Diferencia: monto ${despues.monto - antes.monto:,.2f}, costo ${despues.costo - antes.costo:,.2f}")


def aplicar(db: Session, plan: Plan, ahora: datetime, lote: int = LOTE) -> Optional[str]:
    """Back up every row of the plan's documents, then rewrite them batch by batch (one transaction each), with the
    post-write guard. Returns the backup table, None when there is nothing to change."""
    if not plan.documentos:
        return None
    tabla = f"{PREFIJO_BACKUP}{ahora:%Y%m%d%H%M}"
    db.rollback()
    db.execute(
        text(f"CREATE TABLE {tabla} AS SELECT * FROM {TABLA} WHERE ct_transaction = ANY(:cts)"),
        {"cts": [d.ct_transaction for d in plan.documentos]},
    )
    db.commit()
    hoy = ahora.date()
    for i in range(0, len(plan.documentos), lote):
        documentos = plan.documentos[i : i + lote]
        try:
            filas = [f for d in documentos for f in d.filas]
            its = [f.it_transaction for f in filas]
            db.execute(
                text(f"DELETE FROM {TABLA} WHERE ct_transaction = ANY(:cts) AND NOT (it_transaction = ANY(:its))"),
                {"cts": [d.ct_transaction for d in documentos], "its": its},
            )
            existentes = {
                m.it_transaction: m
                for m in db.query(VentaFueraMLMetrica).filter(VentaFueraMLMetrica.it_transaction.in_(its)).all()
            }
            for fila in filas:
                datos = cron.datos_fila(fila, hoy)
                existente = existentes.get(fila.it_transaction)
                if existente is None:
                    db.add(VentaFueraMLMetrica(**datos))
                else:
                    for clave, valor in datos.items():
                        setattr(existente, clave, valor)
            db.flush()
            verificar_documentos(db, {d.ct_transaction: d.esperado for d in documentos})
            db.commit()
        except Exception:
            db.rollback()
            raise
    return tabla


def revertir(db: Session, tabla: str) -> int:
    """Replace the current rows of the backed-up documents by the backup's rows, in one transaction. Returns how many
    documents were restored."""
    if not _BACKUP.match(tabla):
        raise ValueError(f"{tabla} is not a backup of this script ({PREFIJO_BACKUP}<YYYYMMDDHHMM>)")
    db.rollback()
    columnas = [
        r[0]
        for r in db.execute(
            text(
                "SELECT b.column_name FROM information_schema.columns b JOIN information_schema.columns t"
                " ON t.table_schema = b.table_schema AND t.table_name = :tabla AND t.column_name = b.column_name"
                " WHERE b.table_schema = current_schema() AND b.table_name = :backup ORDER BY b.ordinal_position"
            ),
            {"tabla": TABLA, "backup": tabla},
        )
    ]
    if not columnas:
        raise ValueError(f"{tabla} is not a backup of this script (no such table)")
    lista = ", ".join(columnas)
    try:
        cts = [r[0] for r in db.execute(text(f"SELECT DISTINCT ct_transaction FROM {tabla}"))]
        db.execute(text(f"DELETE FROM {TABLA} WHERE ct_transaction = ANY(:cts)"), {"cts": cts})
        db.execute(text(f"INSERT INTO {TABLA} ({lista}) SELECT {lista} FROM {tabla}"))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return len(cts)


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--desde", type=date.fromisoformat, default=DESDE_DEFAULT, help="YYYY-MM-DD (2025-01-01)")
    parser.add_argument("--hasta", type=date.fromisoformat, default=date.today(), help="YYYY-MM-DD (today)")
    parser.add_argument("--apply", action="store_true", help="write (backup first); default is a dry-run")
    parser.add_argument("--rollback", metavar="TABLE", default=None, help="restore the rows of this backup table")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None, sesion: Optional[Callable[[], Session]] = None) -> None:
    args = parse_args(argv)
    if sesion is None:
        from dotenv import load_dotenv

        load_dotenv(dotenv_path=backend_dir / ".env")
        from app.core.database import SessionLocal

        sesion = SessionLocal
    db = sesion()
    try:
        if args.rollback:
            print(f"Documentos restaurados: {revertir(db, args.rollback)} (desde {args.rollback})")
        elif args.apply:
            plan = planificar(db, args.desde, args.hasta)
            imprimir_plan(plan, "APPLY")
            tabla = aplicar(db, plan, datetime.now())
            print(f"Backup: {tabla}" if tabla else "Nada que cambiar")
        else:
            db.rollback()
            db.execute(text("SET TRANSACTION READ ONLY"))
            try:
                imprimir_plan(planificar(db, args.desde, args.hasta), "DRY-RUN (no escribe nada)")
            finally:
                db.rollback()
    finally:
        db.close()


if __name__ == "__main__":
    main()
