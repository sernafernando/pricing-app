"""PDF vs GBP, document by document (incident 11/12, owner: "VERIFY the GBP ops against the PDF-loaded ops document by
document: same docs set (by tipo+letra+pto+número), and per doc: date, client, seller, line count, units, net amount and
total (tolerance only for documented rounding / cheque surcharge)").

ONE comparison (`comparar`) serves the backfill's dry-run (`app/scripts/cargar_ventas_fuera_gbp.py`, GBP side = the
plan) and the control report of each PDF upload (`control_de_carga`, GBP side = the stored GBP operations): a document
is `coincide`, `difiere` (with each field's difference and why), `solo_pdf` (with why GBP does not count it, the
"sobran" of an upload) or `solo_gbp` (the "faltan" of an upload).

Tolerances, the only ones (documented):
- net amount (the lines without VAT) and total: rounding, max($1, 0.005 x lines) as the loader's own check
  (`operaciones.TOLERANCIA_MINIMA`, `TOLERANCIA_POR_LINEA`);
- a "CHEQUE 30 D" document: GBP takes the financing surcharge off the lines (`recargo_financiero`) while the PDF's lines
  may carry it, so its net also matches as GBP's net + surcharge, and its total within the surcharge with VAT;
- client: the PDF cuts long names, so one name may start the other (case and spaces aside);
- seller: the PDF prints 12 characters (`LARGO_VENDEDOR_IMPRESO`), compared on them.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Iterable, Optional

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models.venta_fuera_pdf import VentaFueraOperacion, VentaFueraOperacionLinea, VentaFueraPdfCarga
from app.scripts import agregar_metricas_fuera_ml as cron_fuera
from app.services.ventas_fuera_gbp import canales
from app.services.ventas_fuera_gbp.vigencia import ORIGEN_GBP, ORIGEN_PDF

LARGO_VENDEDOR = 12
TOLERANCIA_MINIMA = Decimal("1")
TOLERANCIA_POR_LINEA = Decimal("0.005")
IVA = Decimal("1.21")
CERO = Decimal("0")
COINCIDE, DIFIERE, SOLO_PDF, SOLO_GBP = "coincide", "difiere", "solo_pdf", "solo_gbp"
ESTADOS = (COINCIDE, DIFIERE, SOLO_PDF, SOLO_GBP)
_TIPO = re.compile(r"(Fc|Nc|Nd)(?=\s)")


@dataclass
class DocControl:
    """One document as one source tells it."""

    clave: tuple
    fecha: date
    cliente: str
    vendedor: str
    lineas: int
    unidades: Decimal
    neto: Decimal
    total: Decimal
    recargo: Decimal = CERO
    condicion: Optional[str] = None
    empresa: Optional[str] = None

    @property
    def cheque(self) -> bool:
        return (self.condicion or "").upper().startswith("CHEQUE")


@dataclass
class Diferencia:
    campo: str
    pdf: str
    gbp: str
    motivo: str


@dataclass
class DocComparado:
    clave: tuple
    pdf: Optional[DocControl]
    gbp: Optional[DocControl]
    diferencias: list[Diferencia] = field(default_factory=list)
    # SOLO_PDF: why GBP does not count it (`motivos_fuera_de_gbp`)
    motivo: Optional[str] = None

    @property
    def estado(self) -> str:
        if self.gbp is None:
            return SOLO_PDF
        if self.pdf is None:
            return SOLO_GBP
        return DIFIERE if self.diferencias else COINCIDE

    @property
    def fecha(self) -> date:
        return (self.pdf or self.gbp).fecha

    @property
    def mes(self) -> str:
        return self.fecha.strftime("%Y-%m")

    @property
    def documento(self) -> str:
        return documento_texto(self.clave)


@dataclass
class Verificacion:
    documentos: list[DocComparado]

    def de(self, estado: str) -> list[DocComparado]:
        return [d for d in self.documentos if d.estado == estado]

    def conteos_por_mes(self) -> dict[str, Counter]:
        salida: dict[str, Counter] = defaultdict(Counter)
        for d in self.documentos:
            salida[d.mes][d.estado] += 1
        return dict(sorted(salida.items()))


def documento_texto(clave: tuple) -> str:
    tipo, letra, pv, numero = clave
    return f"{tipo} {letra} {int(pv):04d}-{int(numero):08d}"


def _norm(texto: Optional[str]) -> str:
    return " ".join((texto or "").upper().split())


def _tolerancia(*lineas: int) -> Decimal:
    return max(TOLERANCIA_MINIMA, TOLERANCIA_POR_LINEA * max(lineas or (0,)))


def _unidades(valor: Decimal) -> str:
    return f"{Decimal(valor).normalize():f}"


def _dinero(valor: Decimal) -> str:
    return f"{valor:,.2f}"


def diferencias(pdf: DocControl, gbp: DocControl) -> list[Diferencia]:
    """Every field where the PDF's document and GBP's differ beyond the documented tolerances (module docstring)."""
    salida = []
    if pdf.fecha != gbp.fecha:
        salida.append(Diferencia("fecha", str(pdf.fecha), str(gbp.fecha), "fecha distinta"))
    cp, cg = _norm(pdf.cliente), _norm(gbp.cliente)
    if not cp or not cg or not (cp.startswith(cg) or cg.startswith(cp)):
        salida.append(Diferencia("cliente", pdf.cliente, gbp.cliente, "cliente distinto"))
    if _norm(pdf.vendedor)[:LARGO_VENDEDOR] != _norm(gbp.vendedor)[:LARGO_VENDEDOR]:
        salida.append(Diferencia("vendedor", pdf.vendedor, gbp.vendedor, "vendedor distinto (primeros 12 caracteres)"))
    if pdf.lineas != gbp.lineas:
        salida.append(Diferencia("lineas", str(pdf.lineas), str(gbp.lineas), "cantidad de líneas distinta"))
    if pdf.unidades != gbp.unidades:
        salida.append(Diferencia("unidades", _unidades(pdf.unidades), _unidades(gbp.unidades), "unidades distintas"))
    tolerancia = _tolerancia(pdf.lineas, gbp.lineas)
    cheque = pdf.cheque or gbp.cheque
    neto_ok = abs(pdf.neto - gbp.neto) <= tolerancia or (
        cheque and abs(pdf.neto - (gbp.neto + gbp.recargo)) <= tolerancia
    )
    if not neto_ok:
        salida.append(
            Diferencia(
                "neto",
                _dinero(pdf.neto),
                _dinero(gbp.neto),
                "neto distinto (fuera del redondeo" + (" y del recargo por cheque)" if cheque else ")"),
            )
        )
    margen = tolerancia + (abs(gbp.recargo) * IVA if cheque else CERO)
    if abs(pdf.total - gbp.total) > margen:
        salida.append(
            Diferencia(
                "total",
                _dinero(pdf.total),
                _dinero(gbp.total),
                "total distinto (fuera del redondeo" + (" y del recargo por cheque)" if cheque else ")"),
            )
        )
    return salida


def comparar(
    pdf: Iterable[DocControl], gbp: Iterable[DocControl], motivos: Optional[dict[tuple, str]] = None
) -> Verificacion:
    """THE comparison: both sides matched by document identity (no empresa). `motivos`: why GBP does not count a
    document only the PDF has."""
    por_pdf = {d.clave: d for d in pdf}
    por_gbp = {d.clave: d for d in gbp}
    salida = []
    for clave in sorted(set(por_pdf) | set(por_gbp), key=lambda c: tuple(str(x) for x in c)):
        p, g = por_pdf.get(clave), por_gbp.get(clave)
        doc = DocComparado(clave, p, g)
        if p is not None and g is not None:
            doc.diferencias = diferencias(p, g)
        elif g is None:
            doc.motivo = (motivos or {}).get(clave, "no está en GBP")
        salida.append(doc)
    salida.sort(key=lambda d: (d.fecha, d.documento))
    return Verificacion(salida)


def docs_de_operaciones(db: Session, *condiciones: Any) -> list[DocControl]:
    """The stored operations matching `condiciones`, with their lines' count, units and net amount."""
    OP, LN = VentaFueraOperacion, VentaFueraOperacionLinea
    filas = db.execute(
        select(
            OP,
            func.count(LN.id),
            func.coalesce(func.sum(LN.cantidad), 0),
            func.coalesce(func.sum(LN.precio), 0),
        )
        .outerjoin(LN, LN.operacion_id == OP.id)
        .where(*condiciones)
        .group_by(OP.id)
    ).all()
    return [
        DocControl(
            clave=(op.tipo, op.letra, op.punto_venta, op.numero),
            fecha=op.fecha,
            cliente=op.cliente,
            vendedor=op.vendedor,
            lineas=int(n),
            unidades=Decimal(unidades),
            neto=Decimal(neto),
            total=Decimal(op.importe),
            recargo=Decimal(op.recargo_financiero or 0),
            condicion=op.condicion_venta,
            empresa=op.empresa,
        )
        for op, n, unidades, neto in filas
    ]


def docs_de_plan(documentos: Iterable[Any]) -> list[DocControl]:
    """The documents of a GBP plan (`operaciones.DocumentoGbp`) as the load would write them."""
    return [
        DocControl(
            clave=d.clave,
            fecha=d.fecha,
            cliente=d.cliente,
            vendedor=d.vendedor,
            lineas=len(d.lineas),
            unidades=sum((ln.cantidad for ln in d.lineas), CERO),
            neto=d.total_lineas,
            total=d.importe,
            recargo=d.recargo,
            condicion=d.condicion_venta,
        )
        for d in documentos
    ]


def motivos_fuera_de_gbp(db: Session, docs: Iterable[DocControl]) -> dict[tuple, str]:
    """Why GBP does not count each of `docs` (PDF documents with no GBP operation): it is not in the GBP mirror, it is
    gone from GBP, outside the por fuera scope (series, document type, customer, seller), already counted in another
    channel, or GBP holds it in scope and the load has not written it (yet, or a check left it out)."""
    docs = list(docs)
    if not docs:
        return {}
    fechas = [d.fecha for d in docs]
    filas = db.execute(
        text(
            "SELECT ct.ct_transaction, ct.df_id, tdf.df_desc, ct.sd_id, ct.sm_id, ct.cust_id, ct.ct_kindof,"
            " ct.ct_pointofsale, ct.ct_docnumber, ct.borrado_en_gbp_at FROM tb_commercial_transactions ct"
            " LEFT JOIN tb_document_file tdf ON tdf.comp_id = ct.comp_id AND tdf.bra_id = ct.bra_id"
            " AND tdf.df_id = ct.df_id"
            " WHERE ct.comp_id = 1 AND ct.ct_date >= :desde AND ct.ct_date < :hasta"
            " AND ct.ct_pointofsale = ANY(:pvs)"
        ),
        {
            "desde": min(fechas) - timedelta(days=1),
            "hasta": max(fechas) + timedelta(days=2),
            "pvs": sorted({int(d.clave[2]) for d in docs}),
        },
    ).all()
    por_clave: dict[tuple, Any] = {}
    for f in filas:
        tipo = _TIPO.search(f"{f.df_desc or ''} ")
        digitos = re.sub(r"\D", "", f.ct_docnumber or "")
        if tipo and digitos:
            por_clave[(tipo.group(1), (f.ct_kindof or "").strip()[:1], f.ct_pointofsale, int(digitos))] = f
    vendedores = {int(x) for x in cron_fuera.get_vendedores_excluidos_str(db).split(",")}
    leidos = set(cron_fuera.DF_PERMITIDOS) | set(canales.DF_SERIES_ML)
    en_alcance = {
        clave: f
        for clave, f in por_clave.items()
        if f.borrado_en_gbp_at is None
        and f.df_id in leidos
        and f.sd_id in cron_fuera.SD_TODOS
        and f.cust_id not in cron_fuera.CLIENTES_EXCLUIDOS
        and f.sm_id not in vendedores
    }
    otro = canales.contado_en_otro_canal(db, [f.ct_transaction for f in en_alcance.values()])
    salida = {}
    for d in docs:
        f = por_clave.get(d.clave)
        if f is None:
            salida[d.clave] = "no está en GBP"
        elif f.borrado_en_gbp_at is not None:
            salida[d.clave] = "borrado en GBP"
        elif f.df_id not in leidos:
            salida[d.clave] = f"serie fuera del alcance por fuera (df {f.df_id} {(f.df_desc or '').strip()})"
        elif f.sd_id not in cron_fuera.SD_TODOS:
            salida[d.clave] = f"tipo de documento GBP fuera del alcance (sd {f.sd_id})"
        elif f.cust_id in cron_fuera.CLIENTES_EXCLUIDOS:
            salida[d.clave] = f"cliente excluido (cust {f.cust_id})"
        elif f.sm_id in vendedores:
            salida[d.clave] = f"vendedor excluido (sm {f.sm_id})"
        elif f.ct_transaction in otro:
            salida[d.clave] = (
                f"ya cuenta en {'Tienda Nube' if otro[f.ct_transaction] == canales.TN else 'MercadoLibre'}"
            )
        else:
            salida[d.clave] = f"GBP lo tiene en alcance pero no está cargado (ct {f.ct_transaction})"
    return salida


@dataclass
class ControlCarga:
    carga: VentaFueraPdfCarga
    verificacion: Verificacion


def _del_vendedor(vendedor: str, nombres: list[str]) -> bool:
    clave = _norm(vendedor)[:LARGO_VENDEDOR]
    return any(_norm(n)[:LARGO_VENDEDOR] == clave for n in nombres)


def control_de_carga(db: Session, carga_id: int) -> Optional[ControlCarga]:
    """B1: the PDF operations an upload holds against the GBP operations of its range (and of its salespeople when it
    imported some): faltan (`SOLO_GBP`), sobran (`SOLO_PDF`, with why), difieren (`DIFIERE`). None without the
    upload."""
    carga = db.get(VentaFueraPdfCarga, carga_id)
    if carga is None:
        return None
    pdf = docs_de_operaciones(db, VentaFueraOperacion.carga_id == carga_id, VentaFueraOperacion.origen == ORIGEN_PDF)
    gbp = docs_de_operaciones(
        db,
        VentaFueraOperacion.origen == ORIGEN_GBP,
        VentaFueraOperacion.fecha.between(carga.desde, carga.hasta),
    )
    nombres = [n for n in (carga.vendedores or ([carga.vendedor] if carga.vendedor else [])) if n]
    if nombres:
        en_pdf = {d.clave for d in pdf}
        gbp = [d for d in gbp if d.clave in en_pdf or _del_vendedor(d.vendedor, nombres)]
    claves_gbp = {d.clave for d in gbp}
    motivos = motivos_fuera_de_gbp(db, [d for d in pdf if d.clave not in claves_gbp])
    return ControlCarga(carga, comparar(pdf, gbp, motivos))
