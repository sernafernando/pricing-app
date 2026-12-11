"""Backfill of the live ventas por fuera (live-GBP study §10 slice 3, owner L0212-gbp-9 e: from October 2026).

Incident 11/12 (handoffs/incidente-vfg-1112.md), owner: "GBP = metrics; PDF = control report". A document's identity is
(tipo, letra, punto_venta, numero), never its empresa label; the PDF operations stay stored as a control. Metrics switch
to GBP atomically at `--aplicar` (its backup row is the marker, `vigencia.gbp_desde`): GBP from `--desde` on, PDF before;
`--restaurar` switches them back in the same transaction as the removal. A deploy alone changes nothing visible.

DRY-RUN BY DEFAULT: reads the GBP mirror and the current operations in a read-only transaction and prints, in Spanish,
plain-text tables:

- per month, per seller and per empresa: before (every stored operation of the range: what the board counted before
  this change) and after (the GBP operations the load would leave);
- the manual fixes of PDF lines carried to their GBP line, and the ones that cannot be, with the reason;
- the PDF documents GBP does not count, with the reason;
- the ML-series documents per month: counted in ML (by which link), not in ML (counted por fuera), no link;
- the document-by-document verification of GBP against the PDF operations (`control.comparar`): every mismatch with its
  reason, and per month the matched / mismatched / only-PDF / only-GBP counts.

    python app/scripts/cargar_ventas_fuera_gbp.py                       # dry-run, 2026-10-01 .. today
    python app/scripts/cargar_ventas_fuera_gbp.py --hasta 2026-11-30    # dry-run, a range
    python app/scripts/cargar_ventas_fuera_gbp.py --aplicar             # owner OK only, live load OFF
    python app/scripts/cargar_ventas_fuera_gbp.py --restaurar           # rollback of the last --aplicar

`--aplicar` (prod only with the owner's OK, with VENTAS_FUERA_GBP_VIVO_ENABLED off: it refuses otherwise, so it never
races the worker): stores a backup of the PDF operations dated in the range (their lines and the manual fixes of their
documents) as a row of `ventas_fuera_gbp_respaldos` and loads the GBP documents (`operaciones.aplicar`), carrying the
manual fixes to their GBP lines, in ONE transaction. It deletes NO PDF operation: they stay as the control. The GBP
mirror is never touched (L0212-gbp-8). That backup row is also THE marker: metrics count GBP from its `desde` (and the
worker loads) only while it is applied and not restored.

Rollback: set VENTAS_FUERA_GBP_VIVO_ENABLED=false and restart the worker, then `--restaurar` (the last applied backup,
or `--respaldo <id>`) removes every GBP operation from the backup's start date and puts the manual fixes back on their
PDF lines (a backup taken before the PDFs were kept also puts its PDF operations back). RUN IT BEFORE ANY DOWNGRADE of
`20261222_ventas_fuera_operaciones_gbp` or `20270125_ventas_fuera_doc_identidad`.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

backend_dir = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_dir))

from sqlalchemy import Date, DateTime, Table, and_, case, delete, func, insert, select, text, tuple_  # noqa: E402
from sqlalchemy.orm import Session, selectinload  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.models.venta_fuera_pdf import (  # noqa: E402
    VentaFueraGbpRespaldo,
    VentaFueraLineaOverride,
    VentaFueraOperacion,
    VentaFueraOperacionLinea,
)
from app.services.ventas_fuera_gbp import canales, control, operaciones  # noqa: E402
from app.services.ventas_fuera_gbp.vigencia import ORIGEN_GBP, ORIGEN_PDF, VIVO_DESDE  # noqa: E402
from app.services import costo_d  # noqa: E402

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

    def mas(self, otra: "Cifras") -> None:
        self.documentos += otra.documentos
        self.recargo += otra.recargo
        self.sumar(otra.unidades, otra.venta_sin_iva, otra.costo_d, otra.total_gauss)


@dataclass
class Fila:
    """One document's figures and the keys the report groups by."""

    mes: str
    vendedor: str
    empresa: str
    cifras: Cifras


@dataclass
class Comparacion:
    """Before (`antes`: every stored operation of the range, any origin and empresa: what the board counted before
    this change) and after (`despues`: the GBP operations the load would leave), one row per document."""

    antes: list[Fila] = field(default_factory=list)
    despues: list[Fila] = field(default_factory=list)

    def por(self, clave: Callable[[Fila], tuple]) -> dict[tuple, tuple[Cifras, Cifras]]:
        salida: dict[tuple, tuple[Cifras, Cifras]] = defaultdict(lambda: (Cifras(), Cifras()))
        for i, filas in enumerate((self.antes, self.despues)):
            for fila in filas:
                salida[clave(fila)][i].mas(fila.cifras)
        return dict(sorted(salida.items()))


def _mes(fecha: date) -> str:
    return fecha.strftime("%Y-%m")


def comparar(db: Session, plan: operaciones.Plan, desde: date, hasta: date) -> Comparacion:
    """Every stored operation of the range (all empresas, both origins: incident 11/12, the old dry-run filtered one
    empresa and hid a doubled month) against the plan's documents (Costo D on the cost)."""
    comparacion = Comparacion()
    factores = costo_d.Factores(db)
    for fecha, vendedor, empresa, _id, recargo, unidades, venta, costo, total_gauss in db.execute(
        select(
            OP.c.fecha,
            OP.c.vendedor,
            OP.c.empresa,
            OP.c.id,
            OP.c.recargo_financiero,
            func.coalesce(func.sum(LN.c.cantidad), 0),
            func.coalesce(func.sum(LN.c.precio), 0),
            func.coalesce(func.sum(LN.c.precio_costo), 0),
            func.coalesce(
                func.sum(
                    case(
                        (LN.c.precio_costo != 0, LN.c.precio - LN.c.precio_costo * costo_d.factor_sql(OP.c.fecha)),
                        else_=0,
                    )
                ),
                0,
            ),
        )
        .select_from(OP.outerjoin(LN, LN.c.operacion_id == OP.c.id))
        .where(OP.c.fecha.between(desde, hasta))
        .group_by(OP.c.fecha, OP.c.vendedor, OP.c.empresa, OP.c.id, OP.c.recargo_financiero)
    ):
        cifras = Cifras(documentos=1, recargo=Decimal(recargo))
        cifras.sumar(Decimal(unidades), Decimal(venta), Decimal(costo) * factores.factor(fecha), Decimal(total_gauss))
        comparacion.antes.append(Fila(_mes(fecha), vendedor, empresa, cifras))
    for doc in plan.ok:
        cifras = Cifras(documentos=1, recargo=doc.recargo)
        for ln in doc.lineas:
            cifras.sumar(ln.cantidad, ln.precio, (ln.costo or CERO) * factores.factor(doc.fecha))
        comparacion.despues.append(Fila(_mes(doc.fecha), doc.vendedor, operaciones.EMPRESA_GBP, cifras))
    return comparacion


@dataclass
class Overrides:
    """The manual fixes of PDF lines of the range: carried (`(override, GBP renglon)`) or not (`(override, reason)`)."""

    llevados: list[tuple[Any, int]] = field(default_factory=list)
    sin_llevar: list[tuple[Any, str]] = field(default_factory=list)


def _ops_pdf(db: Session, desde: date, hasta: date) -> list[VentaFueraOperacion]:
    return list(
        db.scalars(
            select(VentaFueraOperacion)
            .options(selectinload(VentaFueraOperacion.lineas))
            .where(VentaFueraOperacion.origen == ORIGEN_PDF, VentaFueraOperacion.fecha.between(desde, hasta))
        )
    )


def overrides_plan(db: Session, plan: operaciones.Plan, desde: date, hasta: date) -> Overrides:
    """What the load would do with each manual fix of a PDF line of the range (by document identity, any empresa):
    `operaciones._destino` on the plan's lines, or `SIN_DOC_GBP` when the plan does not load the document."""
    pdf = _ops_pdf(db, desde, hasta)
    plan_ok = {d.clave: d for d in plan.ok}
    claves = sorted({(op.tipo, op.letra, op.punto_venta, op.numero) for op in pdf} | set(plan_ok))
    salida = Overrides()
    if not claves:
        return salida
    fuentes = {
        (op.empresa, op.tipo, op.letra, op.punto_venta, op.numero, ln.renglon): ln for op in pdf for ln in op.lineas
    }
    todos = list(
        db.scalars(
            select(VentaFueraLineaOverride)
            .where(
                tuple_(
                    VentaFueraLineaOverride.tipo,
                    VentaFueraLineaOverride.letra,
                    VentaFueraLineaOverride.punto_venta,
                    VentaFueraLineaOverride.numero,
                ).in_(claves)
            )
            .order_by(VentaFueraLineaOverride.id)
        )
    )
    usados: dict[tuple, set[int]] = defaultdict(set)
    for o in todos:
        if o.origen == ORIGEN_GBP:
            usados[(o.tipo, o.letra, o.punto_venta, o.numero)].add(o.renglon)
    for o in todos:
        if o.origen != ORIGEN_PDF:
            continue
        clave = (o.tipo, o.letra, o.punto_venta, o.numero)
        doc = plan_ok.get(clave)
        if doc is None:
            salida.sin_llevar.append((o, operaciones.SIN_DOC_GBP))
            continue
        destino, motivo = operaciones._destino(
            o, fuentes.get((o.empresa, *clave, o.renglon)), doc.lineas, usados[clave]
        )
        if destino is None:
            salida.sin_llevar.append((o, motivo))
        else:
            usados[clave].add(destino.renglon)
            salida.llevados.append((o, destino.renglon))
    return salida


def verificar(db: Session, plan: operaciones.Plan, desde: date, hasta: date) -> control.Verificacion:
    """S11: the GBP documents the load would write against the PDF operations of the range, document by document; a PDF
    document GBP does not count gets its reason (a check of the plan, another channel, or `control.motivos_fuera_de_gbp`)."""
    pdf = control.docs_de_operaciones(
        db, VentaFueraOperacion.origen == ORIGEN_PDF, VentaFueraOperacion.fecha.between(desde, hasta)
    )
    gbp = control.docs_de_plan(plan.ok)
    en_gbp = {d.clave for d in gbp}
    en_plan = {d.clave: d for d in plan.documentos if d.estado != operaciones.OK and None not in d.clave}
    motivos: dict[tuple, str] = {}
    resto = []
    for d in pdf:
        if d.clave in en_gbp:
            continue
        doc = en_plan.get(d.clave)
        if doc is None:
            resto.append(d)
        elif doc.estado == operaciones.EN_OTRO_CANAL:
            motivos[d.clave] = f"ya cuenta en {'Tienda Nube' if doc.canal == canales.TN else 'MercadoLibre'}"
        elif doc.estado == operaciones.SIN_VENTA:
            motivos[d.clave] = "sin líneas de venta en GBP (envíos, recargos o ítems excluidos)"
        else:
            motivos[d.clave] = f"excluido por un control del plan ({doc.estado})"
    motivos.update(control.motivos_fuera_de_gbp(db, resto))
    return control.comparar(pdf, gbp, motivos)


SERIE_EN_ML = {
    canales.VIA_ORDEN: "en ML (orden de la factura)",
    canales.VIA_NOTA: "en ML (Orden# en las líneas)",
    canales.VIA_PEDIDO: "en ML (pedido de venta)",
}
SERIE_NO_EN_ML = "no está en ML: cuenta por fuera"
SERIE_SIN_VINCULO = "sin vínculo con ML: cuenta por fuera"


def series_ml(db: Session, plan: operaciones.Plan) -> dict[tuple[str, str], tuple[int, Decimal]]:
    """A8: the ML-series documents (`canales.DF_SERIES_ML`) the load reads, per month and channel answer: counted in ML
    (by which link), not in ML or with no link (both counted por fuera). `(documentos, venta sin IVA)`."""
    docs = [d for d in plan.documentos if d.df_id in canales.DF_SERIES_ML]
    info = canales.canales(db, [d.ct_transaction for d in docs])
    salida: dict[tuple[str, str], list] = defaultdict(lambda: [0, CERO])
    for d in docs:
        canal = info.get(d.ct_transaction, canales.Canal())
        if canal.en_tn:
            clase = "en Tienda Nube"
        elif canal.en_ml is not None:
            clase = SERIE_EN_ML[canal.en_ml]
        elif canal.ordenes:
            clase = SERIE_NO_EN_ML
        else:
            clase = SERIE_SIN_VINCULO
        fila = salida[(_mes(d.fecha), clase)]
        fila[0] += 1
        fila[1] += d.total_lineas
    return {k: (v[0], v[1]) for k, v in sorted(salida.items())}


def _tabla(titulo: str, cabeceras: list[str], filas: Iterable[Iterable[Any]]) -> None:
    filas = [[str(c) for c in f] for f in filas]
    anchos = [max(len(c) for c in col) for col in zip(cabeceras, *filas)] if filas else [len(c) for c in cabeceras]
    print(f"\n{titulo}")
    print("  ".join(c.ljust(a) for c, a in zip(cabeceras, anchos)))
    print("  ".join("-" * a for a in anchos))
    for f in filas:
        print("  ".join(c.ljust(a) for c, a in zip(f, anchos)))
    if not filas:
        print("(ninguno)")


def _n(valor: Decimal) -> str:
    return f"{valor:,.2f}"


def _antes_despues(titulo: str, claves: list[str], grupos: dict[tuple, tuple[Cifras, Cifras]]) -> None:
    filas = []
    for clave, (antes, despues) in grupos.items():
        for nombre, c in (("antes", antes), ("después", despues)):
            filas.append(
                [
                    *clave,
                    nombre,
                    c.documentos,
                    f"{c.unidades:,.0f}",
                    _n(c.venta_sin_iva),
                    _n(c.costo_d),
                    _n(c.total_gauss),
                    _n(c.recargo),
                ]
            )
    _tabla(titulo, [*claves, "", "docs", "unidades", "venta sin IVA", "costo D", "total Gauss", "recargo"], filas)


def imprimir(db: Session, plan: operaciones.Plan, desde: date, hasta: date) -> None:
    """The dry-run report (module docstring), in Spanish."""
    comparacion = comparar(db, plan, desde, hasta)
    print("Antes = todas las operaciones guardadas del rango (lo que contaban las métricas hasta este cambio).")
    print(
        f"Después = las operaciones GBP que deja la carga: al --aplicar, las métricas pasan a contar solo GBP desde {desde}"
        " (antes de --aplicar no cambia nada; --restaurar vuelve al PDF)."
    )
    _antes_despues("POR MES", ["mes"], comparacion.por(lambda f: (f.mes,)))
    _antes_despues("POR MES Y VENDEDOR", ["mes", "vendedor"], comparacion.por(lambda f: (f.mes, f.vendedor)))
    _antes_despues("POR MES Y EMPRESA", ["mes", "empresa"], comparacion.por(lambda f: (f.mes, f.empresa)))

    estados: dict[str, list[operaciones.DocumentoGbp]] = defaultdict(list)
    for d in plan.excluidos:
        estados[d.estado].append(d)
    _tabla(
        "DOCUMENTOS GBP EXCLUIDOS POR UN CONTROL",
        ["control", "docs", "ct (primeros 20)"],
        [[e, len(docs), ", ".join(str(d.ct_transaction) for d in docs[:20])] for e, docs in sorted(estados.items())],
    )
    _tabla(
        "POSIBLES FACTURAS DOBLES (cuentan; solo aviso)",
        ["ct", "ct"],
        [[a, b] for a, b in plan.posibles_dobles],
    )

    ajustes = overrides_plan(db, plan, desde, hasta)
    _tabla(
        f"AJUSTES MANUALES QUE PASAN A LA LÍNEA GBP: {len(ajustes.llevados)}",
        ["documento", "empresa PDF", "renglón PDF", "renglón GBP"],
        [
            [control.documento_texto((o.tipo, o.letra, o.punto_venta, o.numero)), o.empresa, o.renglon, r]
            for o, r in ajustes.llevados
        ],
    )
    _tabla(
        f"AJUSTES MANUALES QUE NO SE PUEDEN PASAR: {len(ajustes.sin_llevar)}",
        ["documento", "empresa PDF", "renglón PDF", "artículo", "motivo"],
        [
            [control.documento_texto((o.tipo, o.letra, o.punto_venta, o.numero)), o.empresa, o.renglon, o.articulo, m]
            for o, m in ajustes.sin_llevar
        ],
    )

    verificacion = verificar(db, plan, desde, hasta)
    solo_pdf = verificacion.de(control.SOLO_PDF)
    _tabla(
        f"DOCUMENTOS DEL PDF QUE GBP NO CUENTA: {len(solo_pdf)}",
        ["mes", "documento", "empresa PDF", "vendedor", "neto", "motivo"],
        [[d.mes, d.documento, d.pdf.empresa, d.pdf.vendedor, _n(d.pdf.neto), d.motivo] for d in solo_pdf],
    )
    motivos = Counter(d.motivo.split(" (")[0] for d in solo_pdf)
    _tabla("  por motivo", ["motivo", "docs"], sorted(motivos.items(), key=lambda m: -m[1]))

    _tabla(
        "SERIES DE MERCADOLIBRE (df 129-132) POR MES",
        ["mes", "resultado", "docs", "venta sin IVA"],
        [[mes, clase, n, _n(venta)] for (mes, clase), (n, venta) in series_ml(db, plan).items()],
    )

    _tabla(
        "VERIFICACIÓN GBP vs PDF: DIFERENCIAS POR DOCUMENTO",
        ["mes", "documento", "campo", "PDF", "GBP", "motivo"],
        [
            [d.mes, d.documento, x.campo, x.pdf, x.gbp, x.motivo]
            for d in verificacion.de(control.DIFIERE)
            for x in d.diferencias
        ],
    )
    _tabla(
        "VERIFICACIÓN GBP vs PDF: SOLO EN GBP",
        ["mes", "documento", "vendedor", "neto"],
        [[d.mes, d.documento, d.gbp.vendedor, _n(d.gbp.neto)] for d in verificacion.de(control.SOLO_GBP)],
    )
    _tabla(
        "VERIFICACIÓN GBP vs PDF: CONTEOS POR MES",
        ["mes", "coinciden", "difieren", "solo PDF", "solo GBP"],
        [
            [mes, c[control.COINCIDE], c[control.DIFIERE], c[control.SOLO_PDF], c[control.SOLO_GBP]]
            for mes, c in verificacion.conteos_por_mes().items()
        ],
    )


def _respaldo(db: Session, desde: date, hasta: date) -> dict[str, Any]:
    """The PDF operations of the range (every empresa label), their lines and the manual fixes of their documents (by
    identity, both origins: the load moves a fix onto its GBP line, `operaciones._llevar_overrides`). `conserva_pdf`:
    the apply keeps the PDF operations, so `restaurar` does not put them back."""
    ops = db.execute(select(OP).where(OP.c.origen == ORIGEN_PDF, OP.c.fecha.between(desde, hasta))).mappings().all()
    ids = [op["id"] for op in ops]
    lineas = db.execute(select(LN).where(LN.c.operacion_id.in_(ids))).mappings().all() if ids else []
    claves = {(op["tipo"], op["letra"], op["punto_venta"], op["numero"]) for op in ops}
    overrides = (
        db.execute(select(OV).where(tuple_(OV.c.tipo, OV.c.letra, OV.c.punto_venta, OV.c.numero).in_(claves)))
        .mappings()
        .all()
        if claves
        else []
    )
    return {
        "desde": desde.isoformat(),
        "hasta": hasta.isoformat(),
        "conserva_pdf": True,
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


def _vivo_apagado(accion: str) -> None:
    if settings.VENTAS_FUERA_GBP_VIVO_ENABLED:
        raise SystemExit(
            f"The live load is on: set VENTAS_FUERA_GBP_VIVO_ENABLED=false and restart the worker before {accion}."
        )


def aplicar(db: Session, desde: date, hasta: date) -> int:
    """Backup (a `ventas_fuera_gbp_respaldos` row) and load in one transaction (committed here). No PDF operation is
    deleted: they stay as the control. The backup row is also the metrics marker (`vigencia.gbp_desde`): committed with the
    load, metrics switch to GBP from `desde` at that instant, never before (owner: the switch is atomic). Refused
    while another apply is not restored (verifier #2626: a second backup would hold the GBP state) and while the live
    load is on: the worker would write the same documents. Returns the backup's id."""
    _vivo_apagado("applying")
    operaciones.bloquear(db)
    abierto = db.scalars(
        select(VentaFueraGbpRespaldo).where(
            VentaFueraGbpRespaldo.aplicado_at.isnot(None), VentaFueraGbpRespaldo.restaurado_at.is_(None)
        )
    ).first()
    if abierto is not None:  # its backup would hold the GBP state and the marker would outlive one restore
        raise SystemExit(
            f"Ventas por fuera from GBP is already applied (backup {abierto.id}, {abierto.desde}..{abierto.hasta}):"
            " the live load keeps it current; run --restaurar first to apply again."
        )
    plan = operaciones.planificar(db, desde, hasta)
    sin_clave = [d.ct_transaction for d in plan.documentos if d.estado == operaciones.SIN_CLAVE]
    if sin_clave:  # fail closed: its PDF operation could not be matched by identity
        raise SystemExit(f"{len(sin_clave)} document(s) SIN_CLAVE (ct {sin_clave[:20]}): fix them in GBP first.")
    respaldo = VentaFueraGbpRespaldo(
        desde=desde,
        hasta=hasta,
        datos=json.loads(json.dumps(_respaldo(db, desde, hasta), default=_json)),
        aplicado_at=datetime.now(UTC),
    )
    db.add(respaldo)
    db.flush()
    resultado = operaciones.aplicar(db, plan, desde, hasta, tomar_pdf=True)
    db.commit()
    print(f"Respaldo: ventas_fuera_gbp_respaldos id {respaldo.id}")
    print(
        f"Operaciones GBP: {resultado.creadas} creadas, {resultado.actualizadas} actualizadas,"
        f" {resultado.sin_cambios} sin cambios, {resultado.quitadas} quitadas; excluidas por control:"
        f" {len(plan.excluidos)}; ya en otro canal: {len(plan.en_otro_canal)}. Operaciones PDF: se conservan."
    )
    print(f"Ajustes manuales pasados a la línea GBP: {resultado.overrides_llevados}")
    for o, motivo in resultado.overrides_sin_llevar:
        print(
            f"  sin pasar: {control.documento_texto((o.tipo, o.letra, o.punto_venta, o.numero))} renglón {o.renglon}: {motivo}"
        )
    return respaldo.id


def _filas(tabla: Table, filas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Backup rows back to column values: the dates and timestamps the JSON stored as text."""
    tipos = {c.name: c.type for c in tabla.c}

    def valor(columna: str, v: Any) -> Any:
        if isinstance(v, str) and isinstance(tipos[columna], DateTime):
            return datetime.fromisoformat(v)
        if isinstance(v, str) and isinstance(tipos[columna], Date):
            return date.fromisoformat(v[:10])
        return v

    return [{k: valor(k, v) for k, v in fila.items() if k in tipos} for fila in filas]


# What a manual edit changes on a fix; the load's carry changes the others (`operaciones._llevar_overrides`).
# Not `estado`: the load writes it itself (`overrides.aplicar_en_carga` re-applies a matching 'revisar' fix or flags
# one 'revisar'), so it changes with no edit (verifier A1); the restore puts the backed-up estado back anyway.
_EDITABLES = ("item_id", "costo_unitario", "usuario_id")


def _igual(columna: str, respaldado: Any, actual: Any) -> bool:
    if columna == "costo_unitario" and respaldado is not None and actual is not None:
        return Decimal(str(respaldado)) == Decimal(str(actual))
    return respaldado == actual


def _cambiados_despues(
    db: Session, overrides: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The backed-up fixes changed after the apply (verifier #2626): the carry keeps a fix's row and id, so an edit on
    the GBP line updates that row and a restore would silently put the old value back. Returns the current rows whose
    editable values differ from the backup, and the backed-up fixes deleted since."""
    if not overrides:
        return [], []
    actuales = {o["id"]: o for o in db.execute(select(OV).where(OV.c.id.in_([o["id"] for o in overrides]))).mappings()}
    editados = [
        dict(actuales[o["id"]])
        for o in overrides
        if o["id"] in actuales and not all(_igual(c, o.get(c), actuales[o["id"]][c]) for c in _EDITABLES)
    ]
    return editados, [o for o in overrides if o["id"] not in actuales]


def _texto_ajuste(o: Any) -> str:
    return f"{control.documento_texto((o['tipo'], o['letra'], o['punto_venta'], o['numero']))} renglón {o['renglon']} (id {o['id']})"


def restaurar(db: Session, respaldo_id: Optional[int] = None, descartar_ajustes_gbp: bool = False) -> None:
    """Rollback of `aplicar` from its backup row (the last applied one unless `respaldo_id`): every GBP operation from
    the backup's start date goes (also the ones the worker loaded after it) with the manual fixes made on them, the
    backed-up manual fixes come back on their PDF lines as they were, and the backup is marked restored (the worker no
    longer carries fixes). A backup taken before the PDFs were kept (no `conserva_pdf`) also puts its PDF operations
    back. Refused while the live load is on: its next run (5 minutes) would load the GBP operations again.

    Marking the backup restored clears the metrics marker (`vigencia.gbp_desde`) in the same transaction as the
    removal: metrics count the PDF operations again at once.

    A manual fix made by hand on a GBP line after the apply, a backed-up fix edited after it (the carry keeps its row)
    or deleted since, would be lost silently: the restore lists them and refuses, unless `descartar_ajustes_gbp`, which
    saves them in the backup row (`datos["ajustes_gbp_descartados"]`, `datos["ajustes_gbp_borrados"]`) and then puts
    every backed-up fix back as it was before the apply. `aplicar` refuses while a backup is open, so restoring the
    last one restores the state before the apply and clears the marker."""
    _vivo_apagado("restoring")
    operaciones.bloquear(db)
    consulta = select(VentaFueraGbpRespaldo).where(
        VentaFueraGbpRespaldo.aplicado_at.isnot(None), VentaFueraGbpRespaldo.restaurado_at.is_(None)
    )
    if respaldo_id is not None:
        consulta = consulta.where(VentaFueraGbpRespaldo.id == respaldo_id)
    respaldo = db.scalars(consulta.order_by(VentaFueraGbpRespaldo.id.desc()).limit(1)).first()
    if respaldo is None:
        raise SystemExit("There is no applied backup to restore (ventas_fuera_gbp_respaldos).")
    datos = respaldo.datos
    desde, hasta = respaldo.desde, respaldo.hasta
    conserva_pdf = bool(datos.get("conserva_pdf"))
    gbp = db.execute(
        select(OP.c.tipo, OP.c.letra, OP.c.punto_venta, OP.c.numero).where(
            OP.c.origen == ORIGEN_GBP, OP.c.fecha >= desde
        )
    ).all()
    overrides = datos.get("overrides", [])
    respaldados = [o["id"] for o in overrides]
    a_mano = (
        db.execute(
            select(OV).where(
                OV.c.origen == ORIGEN_GBP,
                OV.c.id.notin_(respaldados),
                tuple_(OV.c.tipo, OV.c.letra, OV.c.punto_venta, OV.c.numero).in_([tuple(c) for c in gbp]),
            )
        )
        .mappings()
        .all()
        if gbp
        else []
    )
    editados, borrados = _cambiados_despues(db, overrides)
    if (a_mano or editados or borrados) and not descartar_ajustes_gbp:
        for titulo, filas in (("ajuste hecho en la línea GBP", a_mano), ("editado después de aplicar", editados)):
            for o in filas:
                print(f"  {titulo}: {_texto_ajuste(o)}")
        for o in borrados:
            print(f"  borrado después de aplicar: {_texto_ajuste(o)}")
        raise SystemExit(
            f"{len(a_mano) + len(editados) + len(borrados)} manual fix(es) changed after the apply (made, edited or"
            " deleted on GBP lines) would be lost: re-run with --descartar-ajustes-gbp to save them in the backup row"
            " and put the fixes back as they were before the apply."
        )
    if a_mano or editados or borrados:
        respaldo.datos = {
            **datos,
            "ajustes_gbp_descartados": json.loads(json.dumps([dict(o) for o in [*a_mano, *editados]], default=_json)),
            "ajustes_gbp_borrados": [o["id"] for o in borrados],
        }
    db.execute(delete(OP).where(OP.c.origen == ORIGEN_GBP, OP.c.fecha >= desde))
    db.execute(delete(OV).where(OV.c.id.in_(respaldados)))
    if gbp:  # the fixes made on the GBP operations just removed
        db.execute(
            delete(OV).where(
                and_(
                    OV.c.origen == ORIGEN_GBP,
                    tuple_(OV.c.tipo, OV.c.letra, OV.c.punto_venta, OV.c.numero).in_([tuple(c) for c in gbp]),
                )
            )
        )
    tablas = [(OV, overrides)]
    ids: list[int] = []
    if not conserva_pdf:
        ids = [op["id"] for op in datos["operaciones"]]
        db.execute(delete(OP).where(OP.c.id.in_(ids)))
        tablas = [(OP, datos["operaciones"]), (LN, datos["lineas"]), (OV, overrides)]
    for tabla, filas in tablas:
        if filas:
            db.execute(insert(tabla), _filas(tabla, filas))
        db.execute(
            text(f"SELECT setval(pg_get_serial_sequence('{tabla.name}', 'id'), (SELECT max(id) FROM {tabla.name}))")
        )
    respaldo.restaurado_at = datetime.now(UTC)
    db.commit()
    print(
        f"Restaurados {len(overrides)} ajustes manuales"
        + (f" y {len(ids)} operaciones PDF" if not conserva_pdf else " (las operaciones PDF se conservaron)")
        + f" de {desde}..{hasta}; operaciones GBP desde {desde} quitadas; respaldo {respaldo.id} marcado restaurado."
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Backfill of ventas por fuera from GBP (dry-run by default)")
    parser.add_argument("--desde", type=date.fromisoformat, default=VIVO_DESDE)
    parser.add_argument("--hasta", type=date.fromisoformat, default=date.today())
    parser.add_argument("--aplicar", action="store_true", help="write (owner OK only); default is a dry-run")
    parser.add_argument("--restaurar", action="store_true", help="rollback of the last --aplicar (its backup row)")
    parser.add_argument("--respaldo", type=int, default=None, help="with --restaurar: that backup id, not the last")
    parser.add_argument(
        "--descartar-ajustes-gbp",
        action="store_true",
        help="with --restaurar: save the manual fixes made, edited or deleted on GBP lines after the apply in the backup"
        " row, then put the fixes back as they were before the apply",
    )
    args = parser.parse_args()
    desde = max(args.desde, VIVO_DESDE)

    from dotenv import load_dotenv

    load_dotenv(dotenv_path=backend_dir / ".env")
    from app.core.database import SessionLocal

    db = SessionLocal()
    try:
        if args.restaurar:
            restaurar(db, args.respaldo, descartar_ajustes_gbp=args.descartar_ajustes_gbp)
        elif args.aplicar:
            aplicar(db, desde, args.hasta)
        else:
            db.execute(text("SET TRANSACTION READ ONLY"))
            print(f"DRY-RUN ventas por fuera desde GBP, {desde} .. {args.hasta} (no se escribe nada)")
            imprimir(db, operaciones.planificar(db, desde, args.hasta), desde, args.hasta)
            db.rollback()
    finally:
        db.close()


if __name__ == "__main__":
    main()
