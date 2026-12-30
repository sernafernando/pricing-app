"""The live loader of ventas por fuera (live-GBP study §10 slice 3): GBP documents -> `ventas_fuera_operaciones` /
`ventas_fuera_operacion_lineas` with origen 'gbp', the tables Métricas, Clientes, offsets and sell in / sell out read.

`planificar` reads the GBP mirror and decides, with no writes (the dry-run of the backfill prints it); `aplicar` writes
it. The worker handler `ventas_fuera.gbp_vivo` runs both every few minutes; `app/scripts/cargar_ventas_fuera_gbp.py`
backfills a range.

Rules (owner, handoffs/vpf-pdf-metricas-tarea.md L0212-gbp):

- Scope: the documents and lines of the old por fuera filter (`agregar_metricas_fuera_ml.obtener_lineas_fuera_ml`: df,
  sd, customers, excluded salespeople, excluded items and "envío" lines), which already leaves out VENDEDOR TN and the
  TN series (owner a), plus the ML series (`canales.DF_SERIES_ML`). A document already counted in another channel
  (`canales.contado_en_otro_canal`: TN metrics, or an ML order in ML metrics) is left out as EN_OTRO_CANAL. A
  document flagged as gone from GBP (`borrado_en_gbp_at`, #2447) is never read.
- Identity (incident 11/12): a document is `(tipo, letra, punto_venta, numero)`, never its empresa label. Its GBP
  operation coexists with the PDF one of any label (the PDF is a control, `vigencia`): the load never deletes a PDF
  operation. With `tomar_pdf` the manual fixes of the PDF lines move to the GBP line of the same item (`_destino`).
- Lines: the shared rule `lineas.filas_de_documento` (slice 1): a combo is ONE line at the combo price, its cost the
  sum of its components (owner f).
- Cheque surcharge (owner c, "No es venta"): a line sells at its price without the surcharge (`it_priceWithOutOthers`
  when lower than `it_price`); the difference and an item-less "RECARGO ..." line go to `recargo_financiero`.
- Cost: the costo SI of the sale date (`costo_erp.costos_unitarios`, the PDF lines' reader; Costo D is applied by the
  readers), 0 when unknown. A stored cost is never rewritten by the loader (L0212-gbp-18); only an unknown one (0) is
  filled. Dated costo SI changes re-cost through `costo_si` follow-ups, manual fixes (`overrides`) always win.
- Checks, study §8.4: present in GBP; one document per fiscal key; GBP lines vs header (`Σ qty·it_price` vs
  `ct_subtotal − ct_discount`, tolerance max($1, 0.005 × lines), §11.1); the written lines vs the eligible ones
  (`guardia.descuadres`); a possible double invoice (§7.4) is a warning only. A document that fails is not written
  (its GBP operation, if any, is removed: it is derived data; the mirror is never touched) and is listed.
- Sale condition from `st_id` (§12), never blank.
- Signs as the PDF operations: a credit note's amounts, quantities and costs are negative.
"""

from __future__ import annotations

import logging
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from types import SimpleNamespace
from typing import Any, Optional

from sqlalchemy import and_, func, or_, select, text, tuple_
from sqlalchemy.orm import Session, selectinload

from app.models.commercial_transaction import CommercialTransaction
from app.models.venta_fuera_pdf import (
    VentaFueraGbpRespaldo,
    VentaFueraLineaOverride,
    VentaFueraOperacion,
    VentaFueraOperacionLinea,
)
from app.scripts import agregar_metricas_fuera_ml as cron_fuera
from app.services.ventas_fuera_gbp import ml_reinvoices
from app.services.ventas_fuera_gbp.borrado_en_gbp import documento_presente
from app.services.ventas_fuera_gbp.guardia import descuadres
from app.services.ventas_fuera_gbp.lineas import filas_de_documento
from app.services.ventas_fuera_gbp.canales import DF_SERIES_ML, contado_en_otro_canal
from app.services.ventas_fuera_gbp.vigencia import EMPRESA_GBP, ORIGEN_GBP, ORIGEN_PDF, clave_documento
from app.services.ventas_fuera_pdf.costo_erp import costos_unitarios
from app.services.ventas_fuera_pdf.overrides import APLICADO, aplicar_en_carga
from app.services.ventas_fuera_pdf.resolucion import ORIGEN_CODIGO, resolver

logger = logging.getLogger(__name__)

# The company of GBP comp_id 1, as the PDF operations store it.
# GBP `st_id` -> the PDF's "Cond. venta" (study §12: one-to-one over the 336 November PDF operations). Names as the PDF
# prints them (cut at 12 characters) until the owner confirms the full ones.
CONDICIONES_VENTA = {1: "01-Contado", 19: "02-Contado C", 22: "04-Mercado P", 26: "06-Tienda Nu", 27: "CHEQUE 30 D"}
# Only a cheque document carries a surcharge inside its line price (measured in prod: from October 2026 only these
# lines have it_pricewithoothers below it_price, by 1-4 %; older Contado lines differ by 21-33 %, no surcharge).
ST_CHEQUE = 27

OK = "ok"
SIN_CLAVE = "sin_clave"  # no Fc/Nc/Nd type or number to key it by
CLAVE_DUPLICADA = "clave_duplicada"
SIN_LINEAS = "sin_lineas"
NO_CUADRA = "no_cuadra"
SIN_VENTA = "sin_venta"  # every line is a non-sale (envío, surcharge, excluded item)
NO_CUADRA_AGREGADO = "no_cuadra_agregado"
# A PDF operation holds its key and no completed backfill allows taking it over (`tomar_pdf`): the PDF one stays.
EN_PDF = "en_pdf"  # kept for old logs; no longer set (the PDF operation coexists as a control)
# Already counted in TN or ML (`canales.contado_en_otro_canal`): not por fuera.
EN_OTRO_CANAL = "en_otro_canal"
# Owner, 14/12: "Si una venta se factura dos veces tiene que tener una nc sino son 2 facturas por más que sean iguales."
# One of two equal invoices whose cancelling NC is outside the por fuera documents (another series or seller).
ANULADA_POR_NC = "anulada_por_nc"
# Why a manual fix of a PDF line could not follow the document's GBP line (dry-run and `aplicar` report them).
SIN_DOC_GBP = "sin documento GBP"
ITEM_AUSENTE = "el producto no está en el documento GBP"
ITEM_AMBIGUO = "el producto está en varias líneas del documento GBP"
LINEA_OCUPADA = "la línea GBP ya tiene un ajuste manual"

# The series the loader reads: the por fuera ones and the ML ones (`canales`), each document then asked whether another
# channel already counts it.
DF_LEIDOS = [*cron_fuera.DF_PERMITIDOS, *DF_SERIES_ML]

TOLERANCIA_MINIMA = Decimal("1")
TOLERANCIA_POR_LINEA = Decimal("0.005")
CERO = Decimal("0")
CENTAVO = Decimal("0.01")
_TIPO = re.compile(r"(Fc|Nc|Nd)(?=\s)")
_RECARGO = re.compile(r"^\s*recargo", re.IGNORECASE)


@dataclass
class LineaGbp:
    """One line to write: its GBP line (the combo's own line for a combo), amounts signed like the PDF's."""

    it_transaction: int
    renglon: int
    codigo: Optional[str]
    item_id: Optional[int]
    articulo: str
    cantidad: Decimal
    precio: Decimal
    precio_eligible: Decimal  # Σ own amount of the GBP lines it folds (the post-write guard compares with it)
    costo: Optional[Decimal] = None  # signed Precio Costo (no Costo D); None = unknown
    item_origen: Optional[str] = None
    es_combo: bool = False  # a combo with its components: costed by them, never resolved


@dataclass
class DocumentoGbp:
    ct_transaction: int
    tipo: Optional[str]
    letra: Optional[str]
    punto_venta: Optional[int]
    numero: Optional[int]
    fecha: date
    vendedor: str
    sm_id: Optional[int]
    df_id: Optional[int]
    cliente: str
    cliente_codigo: Optional[str]
    condicion_venta: str
    importe: Decimal
    saldo: Decimal
    recargo: Decimal
    lineas: list[LineaGbp] = field(default_factory=list)
    estado: str = OK
    diferencia: Optional[Decimal] = None  # GBP lines minus header, when they do not add up
    canal: Optional[str] = None  # EN_OTRO_CANAL: the channel that counts it (`canales.TN` / `canales.ML`)

    @property
    def clave(self) -> tuple:
        return (self.tipo, self.letra, self.punto_venta, self.numero)

    @property
    def total_lineas(self) -> Decimal:
        return sum((ln.precio for ln in self.lineas), CERO)


@dataclass
class Plan:
    documentos: list[DocumentoGbp]
    posibles_dobles: list[tuple[int, int]] = field(default_factory=list)

    @property
    def ok(self) -> list[DocumentoGbp]:
        return [d for d in self.documentos if d.estado == OK]

    @property
    def excluidos(self) -> list[DocumentoGbp]:
        return [d for d in self.documentos if d.estado not in (OK, SIN_VENTA, EN_OTRO_CANAL)]

    @property
    def en_otro_canal(self) -> list[DocumentoGbp]:
        return [d for d in self.documentos if d.estado == EN_OTRO_CANAL]


@dataclass
class Resultado:
    creadas: int = 0
    actualizadas: int = 0
    sin_cambios: int = 0
    quitadas: int = 0
    overrides_llevados: int = 0
    # The manual fixes of PDF lines that could not follow their GBP line: (override, reason).
    overrides_sin_llevar: list = field(default_factory=list)


def condicion_venta(st_id: Optional[int]) -> str:
    """The sale condition of a GBP `st_id`; an id with no name yet is stored as `st_id <n>` (never blank)."""
    if st_id is None:
        return "st_id ?"
    return CONDICIONES_VENTA.get(st_id, f"st_id {st_id}")


def _dinero(valor: Any) -> Decimal:
    return CERO if valor is None else Decimal(valor)


def _centavos(valor: Decimal) -> Decimal:
    return valor.quantize(CENTAVO, rounding=ROUND_HALF_UP)


def _numero(docnumber: Optional[str]) -> Optional[int]:
    digitos = re.sub(r"\D", "", docnumber or "")
    return int(digitos) if digitos else None


_CABECERAS = f"""
SELECT ct.ct_transaction, ct.ct_date, ct.sd_id, ct.st_id, ct.cust_id, ct.sm_id, ct.df_id, ct.ct_kindof, ct.ct_pointofsale,
       ct.ct_docnumber, ct.ct_total, ct.ct_subtotal, ct.ct_discount, ct.ct_abalance,
       tdf.df_desc, tsm.sm_name, tc.cust_name,
       COALESCE(it.n, 0) AS n_lineas, COALESCE(it.suma, 0) AS suma_lineas
FROM tb_commercial_transactions ct
LEFT JOIN tb_document_file tdf ON tdf.comp_id = ct.comp_id AND tdf.bra_id = ct.bra_id AND tdf.df_id = ct.df_id
LEFT JOIN tb_salesman tsm ON tsm.sm_id = ct.sm_id
LEFT JOIN tb_customer tc ON tc.comp_id = ct.comp_id AND tc.cust_id = ct.cust_id
LEFT JOIN LATERAL (
    SELECT count(*) AS n, sum(l.it_qty * l.it_price) AS suma FROM tb_item_transactions l
    WHERE l.comp_id = ct.comp_id AND l.ct_transaction = ct.ct_transaction
) it ON true
WHERE ct.comp_id = 1 AND ct.ct_date BETWEEN :desde AND :hasta
  AND ct.df_id = ANY(:df_ids) AND ct.sd_id = ANY(:sd_ids)
  AND ct.cust_id != ALL(:clientes_excluidos) AND ct.sm_id != ALL(:vendedores_excluidos)
  AND {documento_presente("ct")}
ORDER BY ct.ct_date, ct.ct_transaction
"""


def _rango(desde: date, hasta: date) -> tuple[datetime, datetime]:
    return datetime.combine(desde, time.min), datetime.combine(hasta, time.max)


def _documento(cab: Any) -> DocumentoGbp:
    signo = Decimal(-1) if cab.sd_id in cron_fuera.SD_DEVOLUCIONES else Decimal(1)
    tipo = _TIPO.search(f"{cab.df_desc or ''} ")
    doc = DocumentoGbp(
        ct_transaction=cab.ct_transaction,
        tipo=tipo.group(1) if tipo else None,
        letra=(cab.ct_kindof or "").strip()[:1] or None,
        punto_venta=cab.ct_pointofsale,
        numero=_numero(cab.ct_docnumber),
        fecha=cab.ct_date.date() if isinstance(cab.ct_date, datetime) else cab.ct_date,
        vendedor=(cab.sm_name or "")[:100],
        sm_id=cab.sm_id,
        df_id=cab.df_id,
        cliente=(cab.cust_name or "")[:255],
        cliente_codigo=None if cab.cust_id is None else str(cab.cust_id),
        condicion_venta=condicion_venta(cab.st_id),
        importe=signo * _dinero(cab.ct_total),
        saldo=signo * _dinero(cab.ct_abalance),
        recargo=CERO,
    )
    if None in doc.clave:
        doc.estado = SIN_CLAVE
    elif cab.n_lineas == 0:
        doc.estado = SIN_LINEAS
    else:
        diferencia = _dinero(cab.suma_lineas) - (_dinero(cab.ct_subtotal) - _dinero(cab.ct_discount))
        if abs(diferencia) > max(TOLERANCIA_MINIMA, TOLERANCIA_POR_LINEA * cab.n_lineas):
            doc.estado, doc.diferencia = NO_CUADRA, diferencia
    return doc


def _armar_lineas(doc: DocumentoGbp, lineas: list[Any], costos: dict) -> None:
    """The document's lines to write (shared combo rule), with the surcharge split off and the costo SI cost."""
    signo = Decimal(-1) if lineas[0].signo < 0 else Decimal(1)
    recargo = CERO
    ventas = []
    es_cheque = doc.condicion_venta == CONDICIONES_VENTA[ST_CHEQUE]
    for ln in lineas:
        cantidad, precio = _dinero(ln.cantidad), _dinero(ln.it_price)
        if ln.item_id is None and _RECARGO.match(ln.descripcion or ""):
            recargo += cantidad * precio
            continue
        sin_recargo = precio if ln.precio_sin_recargo is None else Decimal(ln.precio_sin_recargo)
        unitario = sin_recargo if es_cheque and CERO < sin_recargo < precio else precio
        recargo += cantidad * (precio - unitario)
        costo_u = None if ln.item_id is None else costos.get((ln.item_id, doc.fecha))
        ventas.append(
            SimpleNamespace(
                **{
                    **ln._mapping,
                    "monto_unitario": unitario,
                    "monto_total": cantidad * unitario,
                    "costo_unitario": costo_u,
                    "costo_total": None if costo_u is None else costo_u * cantidad,
                }
            )
        )
    doc.recargo = _centavos(signo * recargo)
    for renglon, fila in enumerate(filas_de_documento(ventas), start=1):
        linea = fila.linea
        doc.lineas.append(
            LineaGbp(
                it_transaction=linea.it_transaction,
                renglon=renglon,
                codigo=linea.codigo,
                item_id=linea.item_id,
                articulo=(linea.descripcion or linea.codigo or "Sin descripción")[:255],
                cantidad=signo * _dinero(linea.cantidad),
                precio=_centavos(signo * fila.monto_total),
                precio_eligible=signo * fila.monto_total,
                costo=None if fila.costo_total is None else _centavos(signo * Decimal(fila.costo_total)),
                item_origen=None if linea.item_id is None else ORIGEN_CODIGO,
                es_combo=bool(fila.componentes),
            )
        )
    if not doc.lineas:
        doc.estado = SIN_VENTA


def _resolver_productos(db: Session, documentos: list[DocumentoGbp]) -> None:
    """A GBP line typed by hand (no item) gets its product as a PDF line does (`resolucion.resolver`: remembered
    mapping, then the article's first word as a code) and then its costo SI. A combo with its components keeps its
    rule (costed by them)."""
    sueltas = [(d, ln) for d in documentos for ln in d.lineas if ln.item_id is None and not ln.es_combo]
    if not sueltas:
        return
    productos = resolver(db, [(ln.codigo, ln.articulo) for _, ln in sueltas])
    resueltas = [(d, ln, r) for d, ln in sueltas if (r := productos.get((ln.codigo, ln.articulo))) is not None]
    costos = costos_unitarios(db, {(r.item_id, d.fecha) for d, _, r in resueltas})
    for d, ln, r in resueltas:
        ln.item_id, ln.item_origen = r.item_id, r.origen
        unitario = costos.get((r.item_id, d.fecha))
        ln.costo = None if unitario is None else _centavos(unitario * ln.cantidad)


_NC_DEL_CLIENTE = f"""
SELECT ct.ct_transaction, ct.cust_id, CAST(ct.ct_date AS date) AS dia, ct.ct_total
FROM tb_commercial_transactions ct
JOIN tb_document_file tdf ON tdf.comp_id = ct.comp_id AND tdf.bra_id = ct.bra_id AND tdf.df_id = ct.df_id
WHERE ct.comp_id = 1 AND ct.cust_id = ANY(:clientes) AND ct.ct_date >= :desde AND ct.ct_date < :hasta
  AND CAST(ct.ct_date AS date) = ANY(:dias)
  AND tdf.df_desc ~ 'Nc\\s' AND NOT (ct.ct_transaction = ANY(:leidos)) AND {documento_presente("ct")}
ORDER BY ct.ct_transaction
"""


def _anular_dobles_con_nc_de_otra_serie(db: Session, documentos: list[DocumentoGbp]) -> None:
    """Owner rule (14/12): equal invoices (same customer, day and amount, as ``_posibles_dobles``) are cancelled by an
    NC of that customer, day and amount from ANY series or seller. An NC among the por fuera documents already counts
    (negative); one outside them (another series or seller) is not loaded, so it cancels one invoice instead: the
    later one (by ct_transaction) leaves the load as ``ANULADA_POR_NC``. Each NC cancels one invoice."""
    grupos: dict[tuple, list[DocumentoGbp]] = defaultdict(list)
    for d in documentos:
        if d.tipo == "Fc" and d.estado == OK and d.cliente_codigo is not None:
            grupos[(d.cliente_codigo, d.fecha, d.total_lineas, abs(d.importe))].append(d)
    dobles = {clave: docs for clave, docs in grupos.items() if len(docs) > 1}
    if not dobles:
        return
    notas = db.execute(
        text(_NC_DEL_CLIENTE),
        {
            "clientes": sorted({int(c) for c, _, _, _ in dobles}),
            "dias": sorted({f for _, f, _, _ in dobles}),
            "desde": min(f for _, f, _, _ in dobles),
            "hasta": max(f for _, f, _, _ in dobles) + timedelta(days=1),
            # An NC counted already (here or in another channel) nets the sale; one read but left out can cancel.
            "leidos": [d.ct_transaction for d in documentos if d.estado in (OK, EN_OTRO_CANAL)] or [0],
        },
    ).all()
    disponibles: dict[tuple, int] = Counter(
        (str(n.cust_id), n.dia, abs(_dinero(n.ct_total))) for n in notas if n.ct_total is not None
    )
    for (cliente, fecha, _, importe), docs in dobles.items():
        docs = sorted(docs, key=lambda d: d.ct_transaction)
        clave_nc = (cliente, fecha, importe)
        for d in docs[1:]:
            if disponibles[clave_nc] <= 0:
                break
            disponibles[clave_nc] -= 1
            d.estado = ANULADA_POR_NC  # logged and reported with the other left-out documents


def _posibles_dobles(documentos: list[DocumentoGbp]) -> list[tuple[int, int]]:
    """Study §7.4: two invoices of the same customer, day and amount, not offset by a credit note of that customer and
    day for the same amount. A warning only."""
    notas = Counter((d.cliente_codigo, d.fecha, -d.total_lineas) for d in documentos if d.tipo == "Nc")
    grupos: dict[tuple, list[int]] = defaultdict(list)
    for d in documentos:
        if d.tipo == "Fc" and d.estado == OK:
            grupos[(d.cliente_codigo, d.fecha, d.total_lineas)].append(d.ct_transaction)
    salida = []
    for clave, cts in grupos.items():
        if len(cts) > 1 and notas[clave] < len(cts) - 1:
            salida.extend((cts[0], otro) for otro in cts[1:])
    return salida


def planificar(db: Session, desde: date, hasta: date) -> Plan:
    """What the live loader would write for the por fuera documents dated `desde`..`hasta` (no writes)."""
    inicio, fin = _rango(desde, hasta)
    df_ids = DF_LEIDOS
    params = {
        "desde": inicio,
        "hasta": fin,
        "df_ids": df_ids,
        "sd_ids": cron_fuera.SD_TODOS,
        "clientes_excluidos": cron_fuera.CLIENTES_EXCLUIDOS,
        "vendedores_excluidos": [int(x) for x in cron_fuera.get_vendedores_excluidos_str(db).split(",")],
    }
    documentos = [_documento(cab) for cab in db.execute(text(_CABECERAS), params)]
    claves = Counter(d.clave for d in documentos if d.estado != SIN_CLAVE)
    for d in documentos:
        if d.estado != SIN_CLAVE and claves[d.clave] > 1:
            d.estado = CLAVE_DUPLICADA
    otro_canal = contado_en_otro_canal(db, [d.ct_transaction for d in documentos])
    for d in documentos:
        if d.ct_transaction in otro_canal:
            d.estado, d.canal = EN_OTRO_CANAL, otro_canal[d.ct_transaction]
    por_ct: dict[int, list] = defaultdict(list)
    for ln in cron_fuera.obtener_lineas_fuera_ml(db, inicio, fin, df_ids=df_ids, incluir_envios=True):
        por_ct[ln.ct_transaction].append(ln)
    a_armar = [d for d in documentos if d.estado == OK]
    costos = costos_unitarios(
        db, {(ln.item_id, d.fecha) for d in a_armar for ln in por_ct[d.ct_transaction] if ln.item_id is not None}
    )
    for d in a_armar:
        if por_ct[d.ct_transaction]:
            _armar_lineas(d, por_ct[d.ct_transaction], costos)
        else:
            d.estado = SIN_VENTA
    _resolver_productos(db, [d for d in a_armar if d.estado == OK])
    _anular_dobles_con_nc_de_otra_serie(db, documentos)
    plan = Plan(documentos)
    plan.posibles_dobles = _posibles_dobles(documentos)
    for d in plan.excluidos:
        logger.warning(
            "ventas_fuera.gbp_vivo: ct %s left out (%s, difference %s)", d.ct_transaction, d.estado, d.diferencia
        )
    for a, b in plan.posibles_dobles:
        logger.warning("ventas_fuera.gbp_vivo: possible double invoice ct %s / ct %s (both counted)", a, b)
    return plan


def _cabecera(op: VentaFueraOperacion, doc: DocumentoGbp) -> bool:
    """Write the document's header on `op`; True when something changed."""
    valores = {
        "empresa": EMPRESA_GBP,
        "vendedor": doc.vendedor,
        "sm_id": doc.sm_id,
        "cliente": doc.cliente,
        "cliente_codigo": doc.cliente_codigo,
        "tipo": doc.tipo,
        "letra": doc.letra,
        "punto_venta": doc.punto_venta,
        "numero": doc.numero,
        "fecha": doc.fecha,
        "condicion_venta": doc.condicion_venta,
        "importe": doc.importe,
        "saldo": doc.saldo,
        "total_lineas": doc.total_lineas,
        "recargo_financiero": doc.recargo,
    }
    cambio = False
    for campo, valor in valores.items():
        if getattr(op, campo) != valor:
            setattr(op, campo, valor)
            cambio = True
    return cambio


def _nueva_linea(ln: LineaGbp) -> VentaFueraOperacionLinea:
    return VentaFueraOperacionLinea(
        it_transaction=ln.it_transaction,
        renglon=ln.renglon,
        codigo=ln.codigo,
        item_id=ln.item_id,
        item_origen=ln.item_origen,
        articulo=ln.articulo,
        cantidad=ln.cantidad,
        moneda="ARS",
        precio=ln.precio,
        precio_costo=CERO if ln.costo is None else ln.costo,
        precio_costo_pp=CERO,
    )


def _sincronizar_lineas(op: VentaFueraOperacion, doc: DocumentoGbp) -> bool:
    """Update `op`'s lines from the document's, keeping each GBP line's row; True when a line changed. A stored cost
    stays (L0212-gbp-18) unless the line's product or quantity changed or it was unknown (0); a line with a manual
    fix keeps its product and cost while the GBP line is the same."""
    guardadas = {ln.it_transaction: ln for ln in op.lineas}
    cambio = False
    nuevas = []
    for ln in doc.lineas:
        actual = guardadas.pop(ln.it_transaction, None)
        if actual is None:
            nuevas.append(_nueva_linea(ln))
            cambio = True
            continue
        misma = (actual.cantidad, actual.precio, actual.codigo, actual.articulo, actual.renglon) == (
            ln.cantidad,
            ln.precio,
            ln.codigo,
            ln.articulo,
            ln.renglon,
        )
        if misma and actual.override_estado == APLICADO:
            nuevas.append(actual)
            continue
        if actual.item_origen != "manual" and actual.item_id != ln.item_id:
            actual.item_id, actual.item_origen = ln.item_id, ln.item_origen
            actual.precio_costo = CERO if ln.costo is None else ln.costo
            cambio = True
        elif actual.cantidad != ln.cantidad or (actual.precio_costo == 0 and ln.costo):
            actual.precio_costo = CERO if ln.costo is None else ln.costo
            cambio = True
        if not misma:
            actual.cantidad, actual.precio, actual.codigo = ln.cantidad, ln.precio, ln.codigo
            actual.articulo, actual.renglon = ln.articulo, ln.renglon
            cambio = True
        nuevas.append(actual)
    if guardadas:
        cambio = True
    if cambio:
        op.lineas = nuevas
    return cambio


def _llevar_overrides(
    existentes: "_Existentes", clave: tuple, lineas: list[VentaFueraOperacionLinea]
) -> tuple[int, list[tuple[VentaFueraLineaOverride, str]]]:
    """The manual fixes of the PDF lines of document `clave` (any empresa label: the identity has none) follow their
    line onto the GBP operation (L0212-gbp-12, incident 11/12 A5): each one is re-keyed to the GBP line `_destino`
    finds (origen 'gbp', the GBP empresa and renglon) and takes that line as its snapshot, so the list and the board
    read it there and `aplicar_en_carga` applies it. Returns how many moved and the ones that could not, with why."""
    del_doc = existentes.overrides.get(clave, [])
    pendientes = [o for o in del_doc if o.origen == ORIGEN_PDF]
    if not pendientes:
        return 0, []
    usados = {o.renglon for o in del_doc if o.origen == ORIGEN_GBP}
    fuentes = {(op.empresa, ln.renglon): ln for op in existentes.pdf.get(clave, []) for ln in op.lineas}
    llevados, sin_llevar = 0, []
    for override in pendientes:
        destino, motivo = _destino(override, fuentes.get((override.empresa, override.renglon)), lineas, usados)
        if destino is None:
            sin_llevar.append((override, motivo))
            continue
        usados.add(destino.renglon)
        override.origen, override.empresa, override.renglon = ORIGEN_GBP, EMPRESA_GBP, destino.renglon
        override.codigo, override.articulo = destino.codigo, destino.articulo
        override.cantidad, override.precio = destino.cantidad, destino.precio
        llevados += 1
    return llevados, sin_llevar


def _destino(override: Any, fuente: Any, lineas: list, usados: set[int]) -> tuple[Any, Optional[str]]:
    """The GBP line a PDF line's fix goes to (A5): the line of the same item (the fix's product, else the PDF line's);
    with that item on several lines, the one of the fix's renglon. A PDF line with no item: the GBP line of the same
    sold thing (`_linea_gbp_de`). `(None, reason)` when there is none (`ITEM_AUSENTE`, `ITEM_AMBIGUO`) or that line
    already holds a fix (`LINEA_OCUPADA`). `lineas`: the GBP lines (written or planned, `LineaGbp`)."""
    item = override.item_id if override.item_id is not None else getattr(fuente, "item_id", None)
    if item is not None:
        candidatas = [ln for ln in lineas if ln.item_id == item]
        if not candidatas:
            return None, ITEM_AUSENTE
        if len(candidatas) > 1:
            candidatas = [ln for ln in candidatas if ln.renglon == override.renglon]
            if len(candidatas) != 1:
                return None, ITEM_AMBIGUO
        destino = candidatas[0]
    else:
        destino = _linea_gbp_de(fuente, lineas) if fuente is not None else None
        if destino is None:
            return None, ITEM_AUSENTE
    if destino.renglon in usados:
        return None, LINEA_OCUPADA
    return destino, None


def _articulo(texto: Optional[str]) -> str:
    """An article as both sources print it: case, spaces and the PDF's "(Manual)" mark aside."""
    return " ".join(re.sub(r"\(manual\)", " ", texto or "", flags=re.IGNORECASE).split()).upper()


def _linea_gbp_de(
    pdf: VentaFueraOperacionLinea, lineas: list[VentaFueraOperacionLinea]
) -> Optional[VentaFueraOperacionLinea]:
    """The GBP line of the same sold thing as a PDF line: same quantity and, in this order, the first rule that leaves
    exactly ONE line: same product; same code; same article (the PDF cuts long names, so one may start the other); for
    a PDF line with no code, the only GBP line typed by hand. None when no rule is unique."""
    misma_cantidad = [ln for ln in lineas if ln.cantidad == pdf.cantidad]
    articulo = _articulo(pdf.articulo)
    reglas = (
        lambda ln: pdf.item_id is not None and ln.item_id == pdf.item_id,
        lambda ln: bool(pdf.codigo) and ln.codigo == pdf.codigo,
        lambda ln: (
            bool(articulo)
            and (_articulo(ln.articulo).startswith(articulo) or articulo.startswith(_articulo(ln.articulo)))
        ),
        lambda ln: not pdf.codigo and ln.codigo is None and ln.item_origen != ORIGEN_CODIGO,
    )
    for regla in reglas:
        candidatas = [ln for ln in misma_cantidad if regla(ln)]
        if len(candidatas) == 1:
            return candidatas[0]
    return None


@dataclass
class _Existentes:
    """What `aplicar` reads before its loop (no query per document): the GBP operations of the plan's documents (by
    `ct_transaction`) and of the plan's identities (by identity), the PDF operations of those identities (any empresa
    label) and the manual fixes of those identities (both origins, any label)."""

    por_ct: dict[int, VentaFueraOperacion]
    por_clave: dict[tuple, VentaFueraOperacion]
    pdf: dict[tuple, list[VentaFueraOperacion]]
    overrides: dict[tuple, list[VentaFueraLineaOverride]]


def _clave(op: Any) -> tuple:
    return clave_documento(op)


def _documento_en(modelo: Any, claves: list[tuple]) -> Any:
    return tuple_(modelo.tipo, modelo.letra, modelo.punto_venta, modelo.numero).in_(claves)


def _existentes(db: Session, plan: Plan, desde: date, hasta: date) -> _Existentes:
    cts = [d.ct_transaction for d in plan.ok]
    claves = [d.clave for d in plan.ok]
    ops = db.scalars(
        select(VentaFueraOperacion)
        .options(selectinload(VentaFueraOperacion.lineas))
        .where(
            or_(
                and_(VentaFueraOperacion.origen == ORIGEN_GBP, VentaFueraOperacion.fecha.between(desde, hasta)),
                VentaFueraOperacion.ct_transaction.in_(cts),
                _documento_en(VentaFueraOperacion, claves),
            )
        )
    ).all()
    overrides: dict[tuple, list[VentaFueraLineaOverride]] = defaultdict(list)
    if claves:
        for o in db.scalars(select(VentaFueraLineaOverride).where(_documento_en(VentaFueraLineaOverride, claves))):
            overrides[_clave(o)].append(o)
    pdf: dict[tuple, list[VentaFueraOperacion]] = defaultdict(list)
    for op in ops:
        if op.origen == ORIGEN_PDF:
            pdf[_clave(op)].append(op)
    return _Existentes(
        por_ct={op.ct_transaction: op for op in ops if op.ct_transaction is not None},
        por_clave={_clave(op): op for op in ops if op.origen == ORIGEN_GBP},
        pdf=pdf,
        overrides=overrides,
    )


def tomar_pdf_habilitado(db: Session) -> bool:
    """Whether the live load may carry the manual fixes of PDF lines to their GBP lines (`_llevar_overrides`): only
    once the backfill `--aplicar` has stored its backup (`ventas_fuera_gbp_respaldos`, which `--restaurar` puts back)
    and nobody restored it. A PDF operation is never deleted by the load (it stays as a control)."""
    return db.scalar(
        select(
            select(VentaFueraGbpRespaldo.id)
            .where(VentaFueraGbpRespaldo.aplicado_at.isnot(None), VentaFueraGbpRespaldo.restaurado_at.is_(None))
            .exists()
        )
    )


def bloquear(db: Session) -> None:
    """The lock a PDF upload takes (`ventas_fuera_pdf.carga`): the live load, the backfill and an upload never write
    the same documents at once. Held until the transaction ends."""
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:clave))"), {"clave": f"ventas_fuera_pdf:{EMPRESA_GBP}"})


def aplicar(db: Session, plan: Plan, desde: date, hasta: date, *, tomar_pdf: bool = False) -> Resultado:
    """Write `plan` (documents dated `desde`..`hasta`): create, update or remove the GBP operations. Not committed.

    A document's GBP operation coexists with its PDF one of any empresa label (incident 11/12: the PDF is a control,
    `vigencia.cuenta_en_metricas` counts one of them); the load never deletes a PDF operation. With `tomar_pdf` (the
    backfill, or the worker after a completed backfill: `tomar_pdf_habilitado`) the manual fixes of the PDF lines
    follow their GBP line (`_llevar_overrides`); the ones that cannot are listed in `Resultado.overrides_sin_llevar`.
    A key another GBP operation holds (a GBP document the run does not see) leaves the document out as CLAVE_DUPLICADA
    and both operations as they are. Any document a check leaves out keeps the operation it had (its last good
    version); one counted in another channel (EN_OTRO_CANAL) or cancelled by an NC of the customer (ANULADA_POR_NC)
    loses it.

    The write runs in a savepoint and is checked (study §8.3, `_descuadrados`) before it stays: when a written document
    does not add up, the savepoint is rolled back, the document is left out as NO_CUADRA_AGREGADO (keeping what it had)
    and the plan is written again. Last, the invoices that repeat a Mercado Libre sale are marked (`ml_reinvoices`),
    in a savepoint of its own: a failure there keeps the previous marks and never stops the load."""
    bloquear(db)
    for _ in range(len(plan.ok) + 1):
        punto = db.begin_nested()
        resultado, vigentes = _escribir(db, plan, desde, hasta, tomar_pdf)
        malos = _descuadrados(db, plan, vigentes)
        if not malos:
            punto.commit()
            break
        punto.rollback()
        for doc in malos:
            doc.estado = NO_CUADRA_AGREGADO
    resultado.quitadas += _quitar_borradas(db)
    try:
        with db.begin_nested():
            ml_reinvoices.sync(db, desde, hasta)
    except Exception:
        logger.exception("ventas_fuera_gbp: the re-invoiced Mercado Libre sales could not be marked")
    return resultado


def _escribir(db: Session, plan: Plan, desde: date, hasta: date, tomar_pdf: bool) -> tuple[Resultado, set[int]]:
    """One write of the plan's OK documents (see `aplicar`); flushed, not checked."""
    resultado = Resultado()
    existentes = _existentes(db, plan, desde, hasta)
    guardadas = {
        ct: op for ct, op in existentes.por_ct.items() if op.origen == ORIGEN_GBP and desde <= op.fecha <= hasta
    }
    escritas: dict[tuple, list[VentaFueraOperacionLinea]] = {}
    # Fail closed: an operation whose document a check left out (a key clash, it does not add up, also on a retry)
    # keeps its last good version; only a document gone from the scope, from GBP, counted in another channel or
    # cancelled by an NC of the customer (ANULADA_POR_NC, owner 14/12) loses it.
    vigentes: set[int] = {
        d.ct_transaction
        for d in plan.documentos
        if d.estado not in (OK, EN_OTRO_CANAL, ANULADA_POR_NC) and d.ct_transaction in guardadas
    }
    for doc in plan.ok:
        op = existentes.por_ct.get(doc.ct_transaction)
        ocupada = existentes.por_clave.get(doc.clave)
        if ocupada is not None and ocupada is not op:
            doc.estado = CLAVE_DUPLICADA
            logger.warning(
                "ventas_fuera.gbp_vivo: ct %s has the key of ct %s: left out",
                doc.ct_transaction,
                ocupada.ct_transaction,
            )
            if op is not None:
                vigentes.add(doc.ct_transaction)
            continue
        if op is None:
            op = VentaFueraOperacion(origen=ORIGEN_GBP, ct_transaction=doc.ct_transaction, carga_id=None)
            op.lineas = [_nueva_linea(ln) for ln in doc.lineas]
            nueva = True
        else:
            nueva = False
            lineas_cambiaron = _sincronizar_lineas(op, doc)
        if not nueva and existentes.por_clave.get(_clave(op)) is op:  # GBP may have renumbered it
            existentes.por_clave.pop(_clave(op))
        cambio_cabecera = _cabecera(op, doc)
        existentes.por_clave[doc.clave] = op
        if nueva:
            db.add(op)
            escritas[doc.clave] = op.lineas
            resultado.creadas += 1
        else:
            if lineas_cambiaron:
                escritas[doc.clave] = op.lineas
        if tomar_pdf:
            llevados, sin_llevar = _llevar_overrides(existentes, doc.clave, op.lineas)
            if llevados:
                escritas[doc.clave] = op.lineas  # the fixes it brought are applied now, not when a line changes
            resultado.overrides_llevados += llevados
            resultado.overrides_sin_llevar.extend(sin_llevar)
        if not nueva:
            if cambio_cabecera or doc.clave in escritas:
                resultado.actualizadas += 1
            else:
                resultado.sin_cambios += 1
        vigentes.add(doc.ct_transaction)
    db.flush()  # the fixes re-keyed by `_llevar_overrides` are read back by `aplicar_en_carga`
    aplicar_en_carga(db, EMPRESA_GBP, escritas, origen=ORIGEN_GBP)
    resultado.quitadas += _quitar(db, [op for ct, op in guardadas.items() if ct not in vigentes])
    db.flush()
    return resultado, vigentes


def _quitar(db: Session, operaciones: list[VentaFueraOperacion]) -> int:
    for op in operaciones:
        db.delete(op)
    return len(operaciones)


def _descuadrados(db: Session, plan: Plan, cts: set[int]) -> list[DocumentoGbp]:
    """Study §8.3: each written operation must add up to its eligible GBP lines; the documents whose operation does
    not (logged)."""
    docs = {d.ct_transaction: d for d in plan.ok if d.ct_transaction in cts}
    if not docs:
        return []
    escrito: dict[int, Decimal] = {}
    filas: dict[int, int] = {}
    for ct, suma, n in db.execute(
        select(
            VentaFueraOperacion.ct_transaction,
            func.coalesce(func.sum(VentaFueraOperacionLinea.precio), 0),
            func.count(VentaFueraOperacionLinea.id),
        )
        .join(VentaFueraOperacionLinea, VentaFueraOperacionLinea.operacion_id == VentaFueraOperacion.id)
        .where(VentaFueraOperacion.ct_transaction.in_(list(docs)))
        .group_by(VentaFueraOperacion.ct_transaction)
    ):
        escrito[ct], filas[ct] = Decimal(suma), n
    esperado = {ct: sum((ln.precio_eligible for ln in d.lineas), CERO) for ct, d in docs.items()}
    malos = descuadres(esperado, escrito, filas)
    for malo in malos:
        logger.warning(
            "ventas_fuera.gbp_vivo: ct %s written %s, expected %s: left out",
            malo.ct_transaction,
            malo.escrito,
            malo.esperado,
        )
    return [docs[malo.ct_transaction] for malo in malos]


def _quitar_borradas(db: Session) -> int:
    """Any GBP operation whose document was flagged as gone from GBP after it was loaded (whatever its date)."""
    borradas = db.scalars(
        select(VentaFueraOperacion).where(
            VentaFueraOperacion.origen == ORIGEN_GBP,
            VentaFueraOperacion.ct_transaction.in_(
                select(CommercialTransaction.ct_transaction).where(CommercialTransaction.borrado_en_gbp_at.isnot(None))
            ),
        )
    ).all()
    return _quitar(db, list(borradas))
