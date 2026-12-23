"""One-off repair of the stored GBP metrics rows of Servicios lines (handoffs/descuento-tn-costo-negativo.md, owner
decision 2).

A GBP Servicios item (`tb_item.cat_id = 67`: Tienda Nube discounts and shipping, prod 2954, 2956, 4708 ...) has no
product cost (`costo_si.lote.sql_es_servicio`). Before that rule the reader gave it GBP's placeholder list cost (USD
0.50), so a discount line (qty -1) was stored with a negative cost (prod: 579 rows, -$445,412.39). The crons now store
a service line with cost and markup NULL and ganancia = monto (Tienda Nube: monto - commission,
`ventas_gbp_costo_si.ganancia_servicio`), but only inside their window. This script rewrites, in
`ventas_tienda_nube_metricas` and `ventas_fuera_ml_metricas`, every service row that differs from that rule: a cost
that is not NULL (negative, zero or positive), a markup that is not NULL, or another ganancia. Nothing else is
touched (amounts, commission, other rows).

    python app/scripts/reparar_costo_servicios_metricas.py [--desde YYYY-MM-DD] [--hasta YYYY-MM-DD]
        dry-run (default, all history): per table and item, rows, Σ costo and Σ ganancia before -> after, a few sample
        rows, totals, and the table's count of costo_total <= 0 before -> after; read-only transaction, writes nothing
    ... --apply
        first copies every row it changes into <table>_backup_servicios_<YYYYMMDDHHMM> (one per table), then
        rewrites them in one transaction per table, with the post-write guard (no service row of the range keeps a
        cost or another ganancia, or the table's transaction is rolled back and the script raises)
    python app/scripts/reparar_costo_servicios_metricas.py --rollback <table>_backup_servicios_<YYYYMMDDHHMM>
        puts the backed-up columns (cost, ganancia, markup) of those rows back

A second dry-run after an apply finds 0 rows. Run in prod only with the owner's OK.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Callable, Iterable, Optional, Sequence

backend_dir = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_dir))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.services import ventas_gbp_costo_si as costo_si_gbp  # noqa: E402

FUERA, TN = "ventas_fuera_ml_metricas", "ventas_tienda_nube_metricas"
TABLAS = (TN, FUERA)
_CON_COMISION = {TN: True, FUERA: False}
INFIJO_BACKUP = "_backup_servicios_"
_BACKUP = re.compile(rf"^({TN}|{FUERA}){INFIJO_BACKUP}\d{{12}}$")
# The columns the repair rewrites (and the rollback puts back)
COLUMNAS = ("costo_unitario", "costo_total", "ganancia", "markup_porcentaje")
MUESTRAS = 5
_CERO = Decimal(0)


def _ganancia(tabla: str) -> str:
    return costo_si_gbp.sql_ganancia_servicio("m", con_comision=_CON_COMISION[tabla])


def _fuera_de_regla(tabla: str) -> str:
    """SQL over the row `m`: a service row that differs from the rule (cost, markup or ganancia)."""
    return (
        f"{costo_si_gbp.es_servicio('m.item_id')}"
        " AND (m.costo_unitario IS NOT NULL OR m.costo_total IS NOT NULL OR m.markup_porcentaje IS NOT NULL"
        f" OR m.ganancia IS DISTINCT FROM {_ganancia(tabla)})"
    )


def _rango(desde: Optional[date], hasta: Optional[date]) -> tuple[str, dict]:
    sql, params = "", {}
    if desde is not None:
        sql += " AND m.fecha_venta >= :desde"
        params["desde"] = datetime.combine(desde, datetime.min.time())
    if hasta is not None:
        sql += " AND m.fecha_venta < :hasta"
        params["hasta"] = datetime.combine(hasta + timedelta(days=1), datetime.min.time())
    return sql, params


@dataclass(frozen=True)
class FilaPlan:
    id: int
    it_transaction: int
    item_id: int
    fecha_venta: datetime
    cantidad: Decimal
    monto_total: Decimal
    costo_antes: Optional[Decimal]
    ganancia_antes: Optional[Decimal]
    ganancia_despues: Decimal


@dataclass(frozen=True)
class ResumenItem:
    filas: int
    costo_antes: Decimal
    ganancia_antes: Decimal
    ganancia_despues: Decimal


def _suma(valores: Iterable[Optional[Decimal]]) -> Decimal:
    return sum((v for v in valores if v is not None), _CERO)


@dataclass
class PlanTabla:
    tabla: str
    filas: list[FilaPlan] = field(default_factory=list)
    costo_cero_o_menos_antes: int = 0  # the whole table's rows with costo_total <= 0

    @property
    def costo_antes(self) -> Decimal:
        return _suma(f.costo_antes for f in self.filas)

    @property
    def costo_despues(self) -> Decimal:
        return _CERO  # every planned row ends without cost

    @property
    def ganancia_antes(self) -> Decimal:
        return _suma(f.ganancia_antes for f in self.filas)

    @property
    def ganancia_despues(self) -> Decimal:
        return _suma(f.ganancia_despues for f in self.filas)

    @property
    def costo_cero_o_menos_despues(self) -> int:
        return self.costo_cero_o_menos_antes - sum(
            1 for f in self.filas if f.costo_antes is not None and f.costo_antes <= 0
        )

    def por_item(self) -> dict[int, ResumenItem]:
        items: dict[int, list[FilaPlan]] = {}
        for f in self.filas:
            items.setdefault(f.item_id, []).append(f)
        return {
            item: ResumenItem(
                len(filas),
                _suma(f.costo_antes for f in filas),
                _suma(f.ganancia_antes for f in filas),
                _suma(f.ganancia_despues for f in filas),
            )
            for item, filas in sorted(items.items())
        }


def _planificar_tabla(db: Session, tabla: str, desde: Optional[date], hasta: Optional[date]) -> PlanTabla:
    rango, params = _rango(desde, hasta)
    filas = db.execute(
        text(
            f"SELECT m.id, m.it_transaction, m.item_id, m.fecha_venta, m.cantidad, m.monto_total, m.costo_total,"
            f" m.ganancia, {_ganancia(tabla)} AS ganancia_despues FROM {tabla} m"
            f" WHERE {_fuera_de_regla(tabla)}{rango} ORDER BY m.fecha_venta, m.id"
        ),
        params,
    )
    plan = PlanTabla(tabla, [FilaPlan(*fila) for fila in filas])
    plan.costo_cero_o_menos_antes = db.execute(
        text(f"SELECT count(*) FROM {tabla} WHERE costo_total <= 0")
    ).scalar_one()
    return plan


def planificar(db: Session, desde: Optional[date] = None, hasta: Optional[date] = None) -> dict[str, PlanTabla]:
    """Per table, the service rows of the range (None = all history) that differ from the rule, with what they hold
    and what they will hold."""
    return {tabla: _planificar_tabla(db, tabla, desde, hasta) for tabla in TABLAS}


def _dinero(valor: Optional[Decimal]) -> str:
    return "sin costo" if valor is None else f"${valor:,.2f}"


def imprimir_plan(plan: dict[str, PlanTabla], modo: str, desde: Optional[date], hasta: Optional[date]) -> None:
    print("=" * 60)
    print(f"REPARAR COSTO DE SERVICIOS EN MÉTRICAS - {modo}")
    print(f"Rango: {desde or 'inicio'} a {hasta or 'hoy'}")
    print("=" * 60)
    total_filas, total_costo, total_antes, total_despues = 0, _CERO, _CERO, _CERO
    for tabla, p in plan.items():
        print(f"{tabla}: {len(p.filas)} filas")
        for item, r in p.por_item().items():
            print(
                f"    item {item}: {r.filas} filas | costo {_dinero(r.costo_antes)} -> sin costo"
                f" | ganancia {_dinero(r.ganancia_antes)} -> {_dinero(r.ganancia_despues)}"
            )
        for f in p.filas[:MUESTRAS]:
            print(
                f"    it {f.it_transaction} | {f.fecha_venta:%Y-%m-%d} | cant {f.cantidad:g} | monto {_dinero(f.monto_total)}"
                f" | costo {_dinero(f.costo_antes)} | ganancia {_dinero(f.ganancia_antes)} -> {_dinero(f.ganancia_despues)}"
            )
        print(
            f"    total: costo {_dinero(p.costo_antes)} -> {_dinero(p.costo_despues)}"
            f" | ganancia {_dinero(p.ganancia_antes)} -> {_dinero(p.ganancia_despues)}"
            f" (diferencia {_dinero(p.ganancia_despues - p.ganancia_antes)})"
        )
        print(
            f"    filas de la tabla con costo_total <= 0: {p.costo_cero_o_menos_antes} -> {p.costo_cero_o_menos_despues}"
        )
        total_filas += len(p.filas)
        total_costo += p.costo_antes
        total_antes += p.ganancia_antes
        total_despues += p.ganancia_despues
    print("-" * 60)
    print(f"Total: {total_filas} filas | costo {_dinero(total_costo)} -> sin costo")
    print(f"Total ganancia: {_dinero(total_antes)} -> {_dinero(total_despues)}")


def _corregir(db: Session, tabla: str, ids: list[int]) -> None:
    """The rule on the rows `ids`: cost and markup NULL, ganancia = monto (Tienda Nube: minus the commission)."""
    db.execute(
        text(
            f"UPDATE {tabla} m SET costo_unitario = NULL, costo_total = NULL, markup_porcentaje = NULL,"
            f" ganancia = {_ganancia(tabla)} WHERE m.id = ANY(:ids)"
        ),
        {"ids": ids},
    )


def _guardia(db: Session, tabla: str, desde: Optional[date], hasta: Optional[date]) -> None:
    """Post-write guard: no service row of the range keeps a cost (costo_total <= 0 included), a markup or another
    ganancia. Raises inside the table's transaction (the caller rolls it back)."""
    rango, params = _rango(desde, hasta)
    quedan = db.execute(
        text(f"SELECT count(*) FROM {tabla} m WHERE {_fuera_de_regla(tabla)}{rango}"), params
    ).scalar_one()
    if quedan:
        raise RuntimeError(f"post-write guard: {tabla} still has {quedan} service rows off the rule; rolled back")


def aplicar(
    db: Session,
    plan: dict[str, PlanTabla],
    ahora: datetime,
    desde: Optional[date] = None,
    hasta: Optional[date] = None,
) -> dict[str, str]:
    """Back up every planned row of each table, then rewrite them in one transaction per table, with the post-write
    guard. Returns table -> its backup table (only tables with rows to change)."""
    backups: dict[str, str] = {}
    for tabla, p in plan.items():
        if not p.filas:
            continue
        ids = [f.id for f in p.filas]
        backup = f"{tabla}{INFIJO_BACKUP}{ahora:%Y%m%d%H%M}"
        db.rollback()
        db.execute(text(f"CREATE TABLE {backup} AS SELECT * FROM {tabla} WHERE id = ANY(:ids)"), {"ids": ids})
        db.commit()
        backups[tabla] = backup
        try:
            _corregir(db, tabla, ids)
            _guardia(db, tabla, desde, hasta)
            db.commit()
        except Exception:
            db.rollback()
            raise
    return backups


def revertir(db: Session, backup: str) -> int:
    """Put the backed-up columns (`COLUMNAS`) of the backup's rows back, in one transaction. Returns how many rows."""
    coincide = _BACKUP.fullmatch(backup)
    if not coincide:
        raise ValueError(f"{backup} is not a backup of this script (<table>{INFIJO_BACKUP}<YYYYMMDDHHMM>)")
    tabla = coincide.group(1)
    db.rollback()
    existe = db.execute(
        text("SELECT 1 FROM information_schema.tables WHERE table_schema = current_schema() AND table_name = :backup"),
        {"backup": backup},
    ).first()
    if not existe:
        raise ValueError(f"{backup} is not a backup of this script (no such table)")
    asignar = ", ".join(f"{c} = b.{c}" for c in COLUMNAS)
    try:
        filas = db.execute(text(f"UPDATE {tabla} m SET {asignar} FROM {backup} b WHERE m.id = b.id")).rowcount
        db.commit()
    except Exception:
        db.rollback()
        raise
    return filas


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--desde", type=date.fromisoformat, default=None, help="YYYY-MM-DD (default: all history)")
    parser.add_argument("--hasta", type=date.fromisoformat, default=None, help="YYYY-MM-DD (default: all history)")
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
            print(f"Filas restauradas: {revertir(db, args.rollback)} (desde {args.rollback})")
        elif args.apply:
            plan = planificar(db, args.desde, args.hasta)
            imprimir_plan(plan, "APPLY", args.desde, args.hasta)
            backups = aplicar(db, plan, datetime.now(), args.desde, args.hasta)
            for tabla, backup in backups.items():
                print(f"Backup {tabla}: {backup}")
            if not backups:
                print("Nada que cambiar")
        else:
            db.rollback()
            db.execute(text("SET TRANSACTION READ ONLY"))
            try:
                imprimir_plan(
                    planificar(db, args.desde, args.hasta), "DRY-RUN (no escribe nada)", args.desde, args.hasta
                )
            finally:
                db.rollback()
    finally:
        db.close()


if __name__ == "__main__":
    main()
