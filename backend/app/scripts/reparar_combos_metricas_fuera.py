"""One-off repair of the stored Ventas por fuera metrics (`ventas_fuera_ml_metricas`) of past documents, live-GBP study
§8 slice 1 (S7).

The old aggregator gave a $0 line outside any combo the sum of the document's priced lines (prod ct 810317: a
notebook plus a free mouse stored as two notebooks). The aggregator now writes a combo as ONE row at the combo price
and every other line at its own amount (`services/ventas_fuera_gbp/lineas.py`), but it only upserts the rows it
produces, and only inside its window. This script rewrites, from the same rule, every document of the period whose
stored rows differ from it in rows, amounts or combo items: rows the rule adds, whose amount changes, or combo rows
stored with another item (e.g. item NULL) are written (amount and item), rows it no longer produces are removed, and
the other rows are kept as stored, their cost included (prod ct 913697). A document whose only difference is the cost
is not touched.

Costs are written once (owner L0212-gbp-13/14): a rewritten row never changes a stored non-zero cost; only a stored
NULL or 0 (0 is the old bug: unknown) is filled, with costo SI at the sale date, and stays NULL ("sin costo") when that
is unknown, never 0. The only exception is the 6 documents the owner approved (L0212-gbp-19, `DOBLES_APROBADOS`), whose
cost the old aggregator counted twice: their rewritten rows take costo SI at the sale date and a note row's copied cost
becomes NULL. Only documents that still have eligible GBP lines are touched. The GBP copies (`tb_*`) are only read.

    python app/scripts/reparar_combos_metricas_fuera.py [--desde 2025-01-01] [--hasta <today>]
        dry-run (default): per document ct, doc, salesperson, before vs after (rows, Σ monto, Σ costo), each
        row whose cost it fills with costo SI at the sale date (old, written, why), each row it adds or removes, and
        totals that reconcile; read-only
        transaction, writes nothing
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
_CAMPOS_DE_COSTO = (
    "costo_unitario",
    "costo_total",
    "moneda_costo",
    "cotizacion_dolar",
)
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


def costo_a_escribir(nuevo: Optional[Decimal], guardado: Optional[Decimal]) -> Optional[Decimal]:
    """The cost a rewritten row gets. A sale's cost is a snapshot written once, never recomputed (owner L0212-gbp-13/14):
    a stored non-zero cost is kept as it is; only a stored NULL or 0 (0 is the old bug: unknown) is filled, with costo
    SI on the sale date (`nuevo`), and stays NULL ("sin costo") when that is unknown, never 0."""
    if guardado:
        return guardado
    return nuevo


def _motivo(guardado: Optional[Decimal], escrito: Optional[Decimal]) -> str:
    if escrito is None:
        return "0 es desconocido: sin costo"
    return "sin costo -> costo SI"


# Owner L0212-gbp-19: these documents' cost was counted twice by the old aggregator; the repair counts it once
# (rewritten rows take costo SI on the sale date, a note row's copied cost becomes NULL). Nothing else beyond 0/NULL.
DOBLES_APROBADOS = frozenset({659109, 679379, 931324, 937815, 938097, 958501})
MOTIVO_DOBLE = "doble conteo aprobado (L0212-gbp-19): costo contado una vez"


def costo_sin_doble(nuevo: Optional[Decimal], guardado: Optional[Decimal], item_id: Optional[int]) -> Optional[Decimal]:
    """The cost of a rewritten row of an approved double-counted document: costo SI on the sale date; a row without a
    product (its stored cost is a copy of another row's) is "sin costo"; otherwise, when costo SI is unknown, the
    stored non-zero cost is kept. Never 0."""
    if nuevo is not None:
        return nuevo
    if item_id is None:
        return None
    return guardado if guardado else None


MOTIVO_NOTA = "fila sin producto con costo guardado: puede ser copia del costo de otra fila"
MOTIVO_PLEGADA = "costo guardado conservado en una fila reescrita: puede cubrir lineas que ahora tienen fila propia"


@dataclass(frozen=True)
class PosibleDoble:
    """A rewritten row that keeps its stored non-zero cost although that cost may also be counted elsewhere in the
    document. Listed for the owner, never changed by the repair."""

    it_transaction: int
    costo: Decimal
    motivo: str


@dataclass(frozen=True)
class CambioCosto:
    """A rewritten row whose cost the repair changes (costo SI at the sale date): what it holds, what it gets, why."""

    it_transaction: int
    antes: Optional[Decimal]
    despues: Optional[Decimal]
    motivo: str


def _resumen(filas: dict[int, tuple]) -> Resumen:
    """`filas`: it_transaction -> (monto, costo, ...)."""
    return Resumen(
        len(filas),
        sum((f[0] or Decimal(0) for f in filas.values()), Decimal(0)),
        sum((f[1] or Decimal(0) for f in filas.values()), Decimal(0)),
    )


@dataclass
class DocumentoPlan:
    ct_transaction: int
    doc: str
    vendedor: Optional[str]
    antes: Resumen
    despues: Resumen
    filas: list  # the rule's rows it writes: new, or with another amount (`agregar_metricas_fuera_ml.filas_ventas_fuera_ml`)
    conserva: list[
        int
    ]  # it_transactions of the rows it keeps as stored (same amount; a combo, same item): every other row is removed
    esperado: Decimal  # Σ own qty x price of its eligible lines (post-write guard)
    costos: list[CambioCosto] = field(default_factory=list)
    dobles: list[PosibleDoble] = field(default_factory=list)  # listed for the owner, not changed
    corrige_doble: bool = False  # an approved double-counted document (DOBLES_APROBADOS)
    agregadas: Resumen = Resumen()  # rows the rule adds (no stored row)
    quitadas: Resumen = Resumen()  # stored rows the rule no longer produces
    reescritas: Resumen = Resumen()  # rows in both: rows rewritten and Σ change of amount and cost (after − before)
    lineas_filas: list = field(default_factory=list)  # (sign, it, monto, costo) of each added (+) or removed (−) row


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


def planificar(db: Session, desde: date, hasta: date, dobles_aprobados: frozenset[int] = DOBLES_APROBADOS) -> Plan:
    """The documents of the period whose stored rows differ from the rule in rows, amounts or combo items (a row added,
    removed, with another amount, or a combo row with another item), with what they hold now and what they will hold.
    Any other row is kept as stored, its cost included (a manual one, or costo SI the follow-ups maintain); a document
    whose only difference is the cost, or a plain row's item, is not touched."""
    lineas = cron.obtener_lineas_fuera_ml(db, f"{desde} 00:00:00", f"{hasta} 23:59:59")
    esperado = monto_por_documento(lineas)
    hoy = date.today()
    nuevas: dict[int, dict[int, tuple]] = {}
    for fila in cron.filas_ventas_fuera_ml(db, lineas):
        datos = cron.datos_fila(fila, hoy)
        nuevas.setdefault(fila.ct_transaction, {})[fila.it_transaction] = (
            _centavos(datos["monto_total"]),
            _centavos(datos["costo_total"]),
            fila,
        )
    guardadas: dict[int, dict[int, tuple]] = {}
    for ct, it, monto, costo, item in db.execute(
        text(
            f"SELECT ct_transaction, it_transaction, monto_total, costo_total, item_id FROM {TABLA}"
            " WHERE ct_transaction = ANY(:cts)"
        ),
        {"cts": sorted(nuevas)},
    ):
        guardadas.setdefault(ct, {})[it] = (monto, costo, item)
    plan = Plan(desde, hasta)
    for ct in sorted(nuevas):
        antes, reglas = guardadas.get(ct, {}), nuevas[ct]
        conserva = [
            it
            for it, (monto, _, fila) in reglas.items()
            if it in antes and antes[it][0] == monto and (not fila.es_combo or antes[it][2] == fila.item_id)
        ]
        if len(conserva) == len(reglas) == len(antes):
            continue
        despues = {it: antes[it] for it in conserva}
        costos = []
        conservadas = []
        corrige_doble = ct in dobles_aprobados
        for it, (monto, costo, fila) in reglas.items():
            if it in despues:
                continue
            guardado = antes[it][1] if it in antes else None
            if corrige_doble and guardado:
                escrito, motivo = costo_sin_doble(costo, guardado, fila.item_id), MOTIVO_DOBLE
            else:
                escrito = costo_a_escribir(costo, guardado)
                motivo = _motivo(guardado, escrito)
            despues[it] = (monto, escrito)
            if it in antes and escrito != guardado:
                costos.append(CambioCosto(it, guardado, escrito, motivo))
            elif guardado and not corrige_doble:
                conservadas.append((it, guardado, fila.item_id))
        nuevas_con_costo = any(it not in antes and despues[it][1] for it in reglas)
        dobles = [
            PosibleDoble(it, guardado, MOTIVO_NOTA if item_id is None else MOTIVO_PLEGADA)
            for it, guardado, item_id in conservadas
            if item_id is None or nuevas_con_costo
        ]
        agregadas = {it: despues[it] for it in despues if it not in antes}
        quitadas = {it: antes[it] for it in antes if it not in despues}
        comunes = [it for it in despues if it in antes and despues[it][:2] != antes[it][:2]]
        reescritas = Resumen(
            len(comunes),
            sum((_centavos(despues[it][0]) - _centavos(antes[it][0]) for it in comunes), Decimal(0)),
            sum(((despues[it][1] or Decimal(0)) - (antes[it][1] or Decimal(0)) for it in comunes), Decimal(0)),
        )
        lineas_filas = [("+", it, f[0], f[1]) for it, f in agregadas.items()]
        lineas_filas += [("-", it, f[0], f[1]) for it, f in quitadas.items()]
        primera = next(iter(reglas.values()))[2]
        plan.documentos.append(
            DocumentoPlan(
                ct_transaction=ct,
                doc=f"{primera.tipo_comprobante or ''} {primera.numero_comprobante or ''}".strip(),
                vendedor=primera.vendedor,
                antes=_resumen(antes),
                despues=_resumen(despues),
                filas=[fila for it, (_, _, fila) in reglas.items() if it not in conserva],
                conserva=conserva,
                esperado=esperado[ct],
                costos=costos,
                dobles=dobles,
                corrige_doble=corrige_doble,
                agregadas=_resumen(agregadas),
                quitadas=_resumen(quitadas),
                reescritas=reescritas,
                lineas_filas=lineas_filas,
            )
        )
    return plan


def _texto(r: Resumen) -> str:
    return f"{r.filas} filas ${r.monto:,.2f} (costo ${r.costo:,.2f})"


def _costo(valor: Optional[Decimal]) -> str:
    return "sin costo" if valor is None else f"${valor:,.2f}"


def imprimir_plan(plan: Plan, modo: str) -> None:
    print("=" * 60)
    print(f"REPARAR COMBOS MÉTRICAS POR FUERA - {modo}")
    print(f"Rango: {plan.desde} a {plan.hasta}")
    print("=" * 60)
    for d in plan.documentos:
        print(f"ct {d.ct_transaction} | {d.doc} | {d.vendedor or '-'}")
        print(f"    antes {_texto(d.antes)}")
        print(f"    después {_texto(d.despues)}")
        for c in d.costos:
            print(f"    costo it {c.it_transaction}: {_costo(c.antes)} -> {_costo(c.despues)} ({c.motivo})")
        for signo, it, monto, costo in d.lineas_filas:
            print(f"    fila {signo} it {it}: ${monto or 0:,.2f} (costo {_costo(costo)})")
        for p in d.dobles:
            print(f"    doble? it {p.it_transaction}: {_costo(p.costo)} ({p.motivo})")
    antes, despues = plan.total_antes, plan.total_despues
    print("-" * 60)
    print(f"Documentos que cambian: {len(plan.documentos)}")
    print(f"Filas con costo revisado: {sum(len(d.costos) for d in plan.documentos)}")
    print(f"Documentos con posible doble conteo (no se cambian): {sum(1 for d in plan.documentos if d.dobles)}")
    agregadas = sum((d.agregadas for d in plan.documentos), Resumen())
    quitadas = sum((d.quitadas for d in plan.documentos), Resumen())
    reescritas = sum((d.reescritas for d in plan.documentos), Resumen())
    print(f"Filas agregadas: {agregadas.filas} (monto ${agregadas.monto:,.2f}, costo ${agregadas.costo:,.2f})")
    print(f"Filas quitadas: {quitadas.filas} (monto ${quitadas.monto:,.2f}, costo ${quitadas.costo:,.2f})")
    print(
        f"Filas reescritas: monto ${reescritas.monto:,.2f}, costo ${reescritas.costo:,.2f} ({reescritas.filas} filas)"
    )
    corregidos = [d for d in plan.documentos if d.corrige_doble]
    print(f"Documentos con doble conteo corregido (L0212-gbp-19): {len(corregidos)}")
    for d in corregidos:
        print(f"    ct {d.ct_transaction}: costo ${d.antes.costo:,.2f} -> ${d.despues.costo:,.2f}")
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
                {
                    "cts": [d.ct_transaction for d in documentos],
                    "its": its + [it for d in documentos for it in d.conserva],
                },
            )
            existentes = {
                m.it_transaction: m
                for m in db.query(VentaFueraMLMetrica).filter(VentaFueraMLMetrica.it_transaction.in_(its)).all()
            }
            sin_doble = {d.ct_transaction for d in documentos if d.corrige_doble}
            for fila in filas:
                datos = cron.datos_fila(fila, hoy)
                existente = existentes.get(fila.it_transaction)
                conserva = existente is not None and bool(existente.costo_total)
                if conserva and fila.ct_transaction in sin_doble:
                    # approved double count: `costo_sin_doble` keeps the stored cost only when costo SI is unknown
                    # and the row has a product; a note row's copied cost becomes NULL
                    conserva = datos["costo_total"] is None and datos["item_id"] is not None
                if conserva:
                    for clave in _CAMPOS_DE_COSTO:  # a stored non-zero cost is a snapshot: never rewritten
                        datos.pop(clave)
                    # ganancia and markup follow the new amount with the kept cost
                    datos["ganancia"], datos["markup_porcentaje"] = cron.ganancia_y_markup(
                        float(datos["monto_total"]), float(existente.costo_total)
                    )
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
    if not _BACKUP.fullmatch(tabla):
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
