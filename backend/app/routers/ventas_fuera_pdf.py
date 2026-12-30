"""Ventas por fuera from GBP's PDF reports: upload and operations.

- `POST /ventas-fuera-pdf/cargas` (`ventas_fuera.subir_pdf`): the detailed report creates the operations of its
  company, salesperson and range, replacing what was loaded for them; the summary report, optional, is the control
  (cross-check warnings, cheque surcharge kept apart).
- `POST /ventas-fuera-pdf/cargas/preview` (`ventas_fuera.subir_pdf`): step 1 of the upload (owner L22), the
  salespeople the reports hold, nothing stored; `POST /cargas` with `vendedores` imports only the chosen ones.
- `GET /ventas-fuera-pdf/cargas` (either permission): the upload history.
- `GET /ventas-fuera-pdf/cargas/{id}/control` (either permission, like the history): the upload's PDF documents against
  GBP's: faltan / sobran / difieren (incident 11/12 B1, `ventas_fuera_gbp.control`).
- `GET /ventas-fuera-pdf/alcances` (either permission): each load scope and which of its two reports is missing.
- `GET /ventas-fuera-pdf/operaciones` (`ventas_fuera.ver_metricas_pdf`): the loaded operations with their lines and
  each line's product, brand, category and PM by code ("sin producto" when the code is not in productos_erp).
- `GET /ventas-fuera-pdf/operaciones/listado` (`ventas_fuera.ver_metricas_pdf`, vpf-operaciones S2): the operations
  list like Ventas ML's: filters, totals, Costo D / Costo, markup, flags, each document's lines with their stored
  product and manual fix. Cost, Total Gauss and markup each need their permission (`ventas_fuera.ver_costo`,
  `ver_ganancia`, `ver_markup`; null otherwise, metricas-vendedor-scope S3), on this list, `/operaciones` and the
  override answers alike.
- `GET /ventas-fuera-pdf/sin-producto/resumen` (`ventas_fuera.ver_metricas_pdf`): the lines without product by cause.
- `PUT|DELETE /ventas-fuera-pdf/lineas/{id}/override`, `POST .../override/confirmar` (`ventas_fuera.subir_pdf`,
  S3, S4-L2): the manual fix of a line (product and / or cost per unit), kept across re-uploads. A manual cost also
  needs `ventas.editar_costo` and `ventas_fuera.ver_costo` (`_exigir_costo`).

Whose documents (metricas-vendedor-scope S2, `_alcance`): without `ventas_fuera.ver_todos_vendedores` the list,
`/operaciones` and the "sin producto" summary hold only the user's own GBP seller's documents (403 without one); the
upload history and load scopes need uploading or seeing every salesperson (`_exigir_historial`).
"""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Optional, Union

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.deps import require_algun_permiso, require_permiso
from app.core.database import get_db
from app.core.exceptions import ErrorCode, api_error
from app.models.usuario import Usuario
from app.services import sale_operations
from app.services.ventas_fuera_gbp import control as control_svc
from app.services.ventas_fuera_pdf.carga import (
    CargaHistorial,
    CargaInvalida,
    EmpresaPorConfirmar,
    cargar,
    listar_alcances,
    listar_cargas,
    previsualizar,
    listar_operaciones,
    productos_por_codigo,
)
from app.services import ventas_costo_manual as costo_manual
from app.services.permisos_service import PermisosService
from app.services.ml_daily_metrics import visibilidad as vis
from app.services.ventas_fuera_pdf import envios_vinculados as envios_svc
from app.services.ventas_fuera_pdf import listado as listado_svc
from app.services.ventas_fuera_pdf import overrides as overrides_svc
from app.services.ventas_fuera_pdf.parser import ReporteInvalido, parse_detallada, parse_resumen
from app.services.ventas_fuera_pdf.ventas import DESCUENTOS_SIN_COSTO

PERMISO_SUBIR = "ventas_fuera.subir_pdf"
PERMISO_VER = "ventas_fuera.ver_metricas_pdf"
PERMISO_GANANCIA = "ventas_fuera.ver_ganancia"
MAX_BYTES = 20 * 1024 * 1024

router = APIRouter(prefix="/ventas-fuera-pdf", tags=["Ventas por fuera (PDF)"])


class FaltanteResponse(BaseModel):
    """A part of a scope no report of the other kind covers yet: `vendedor` None means every salesperson."""

    reporte: Literal["detallada", "resumen"]
    vendedor: Optional[str]
    desde: date
    hasta: date


class DocumentosPorTipo(BaseModel):
    tipo: str
    letra: str
    cantidad: int


class ArticuloSinProducto(BaseModel):
    articulo: str
    codigo: Optional[str]
    lineas: int
    monto: float


class SinProducto(BaseModel):
    """Imported lines whose code is not in productos_erp (or without code); `monto` is their `precio` (without VAT)."""

    lineas: int
    monto: float
    articulos: list[ArticuloSinProducto]


class Reemplazo(BaseModel):
    """Stored documents this upload replaced, and when the newest upload they came from was made; `nuevos`: its
    documents not stored before, `anulados`: the replaced ones no longer in the PDF (deleted)."""

    documentos: int
    carga_anterior_at: Optional[datetime]
    nuevos: int
    anulados: int


class Cheque(BaseModel):
    tipo: str
    letra: str
    punto_venta: int
    numero: int
    cliente: str
    recargo: float


class Control(BaseModel):
    """The summary cross-check: whether a summary controls the upload, whether every document is in both reports
    (null without summary), the summary's total, the lines' total and their difference, and the cheque documents
    with their 4% surcharge."""

    resumen: bool
    documentos_coinciden: Optional[bool]
    total_resumen: Optional[float]
    total_lineas: float
    diferencia: Optional[float]
    cheques: list[Cheque]


class CargaResponse(BaseModel):
    carga_id: int
    alcance_id: int
    empresa: str
    vendedor: Optional[str]
    desde: date
    hasta: date
    documentos: int
    lineas: int
    reemplazados: int
    total_lineas: Decimal
    recargo_financiero: Decimal
    falta_detallada: bool
    falta_resumen: bool
    faltantes: list[FaltanteResponse]
    avisos: list[str]
    created_at: datetime
    usuario: Optional[str]
    vendedores: list[str]
    unidades: float
    documentos_por_tipo: list[DocumentosPorTipo]
    sin_producto: SinProducto
    reemplazo: Reemplazo
    control: Control
    # vpf-operaciones L2: the manual fixes of this upload's lines applied again, and the ones flagged for review
    # because their line changed (kept, not applied).
    overrides_aplicados: int = 0
    overrides_revisar: int = 0


class VendedorPreview(BaseModel):
    vendedor: str
    documentos: int
    total_lineas: float
    excluido: bool


class PreviewResponse(BaseModel):
    """Step 1 of the upload: the salespeople found, most sold first. `vendedor_filtro` null = the PDF says "Todos";
    `excluido` = in the excluded salespeople list (they come unticked)."""

    empresa: str
    desde: date
    hasta: date
    vendedor_filtro: Optional[str]
    archivo_detallado: Optional[str]
    archivo_resumen: Optional[str]
    vendedores: list[VendedorPreview]
    # Upload guard (incident 11/12): the empresa that already owns the PDF's documents when the header names another
    # (or none), and the message to show; `POST /cargas` then needs `empresa` (default: this one).
    empresa_existente: Optional[str] = None
    aviso_empresa: Optional[str] = None


class CargaHistorialResponse(BaseModel):
    """An upload of the history. The per-upload figures are null for uploads made before they were recorded."""

    id: int
    created_at: datetime
    usuario: Optional[str]
    empresa: str
    vendedor: Optional[str]
    vendedores: Optional[list[str]]
    desde: date
    hasta: date
    documentos: int
    lineas: Optional[int]
    unidades: Optional[float]
    total_lineas: Optional[float]
    reemplazados: int
    sin_producto_lineas: Optional[int]
    sin_producto_monto: Optional[float]
    recargo_financiero: Optional[float]
    archivo_detallado: Optional[str]
    archivo_resumen: Optional[str]
    avisos: list[str]
    estado: Literal["vigente", "reemplazada"]
    control: Literal["ok", "avisos", "sin_resumen", "sin_detallada"]
    control_detalle: Optional[Control]
    documentos_por_tipo: Optional[list[DocumentosPorTipo]]
    carga_anterior_at: Optional[datetime]

    @classmethod
    def de(cls, item: CargaHistorial) -> "CargaHistorialResponse":
        c = item.carga
        return cls(
            id=c.id,
            created_at=c.created_at,
            usuario=item.usuario,
            empresa=c.empresa,
            vendedor=c.vendedor,
            vendedores=c.vendedores,
            desde=c.desde,
            hasta=c.hasta,
            documentos=c.documentos,
            lineas=c.lineas,
            unidades=c.unidades,
            total_lineas=c.total_lineas,
            reemplazados=c.reemplazados,
            sin_producto_lineas=item.sin_producto_lineas,
            sin_producto_monto=item.sin_producto_monto,
            recargo_financiero=c.recargo_financiero,
            archivo_detallado=c.archivo_detallado,
            archivo_resumen=c.archivo_resumen,
            avisos=list(c.avisos or []),
            estado="vigente" if item.vigente else "reemplazada",
            control=item.control,
            control_detalle=c.control,
            documentos_por_tipo=c.documentos_por_tipo,
            carga_anterior_at=c.carga_anterior_at,
        )


class AlcanceResponse(BaseModel):
    """A load scope and which of its two reports is missing."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    empresa: str
    vendedor: Optional[str]
    desde: date
    hasta: date
    falta_detallada: bool
    falta_resumen: bool
    faltantes: list[FaltanteResponse]
    avisos: list[str]
    updated_at: datetime


class LineaResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    renglon: int
    codigo: Optional[str]
    articulo: str
    cantidad: Decimal
    moneda: str
    precio: Decimal
    # Null without `ventas_fuera.ver_costo` (metricas-vendedor-scope S3).
    precio_costo: Optional[Decimal]
    precio_costo_pp: Optional[Decimal]
    item_id: Optional[int] = None
    marca: Optional[str] = None
    categoria: Optional[str] = None
    pm_usuario_id: Optional[int] = None
    pm_nombre: Optional[str] = None
    sin_producto: bool = True


class OperacionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    empresa: str
    vendedor: str
    cliente: str
    cliente_codigo: Optional[str]
    tipo: str
    letra: str
    punto_venta: int
    numero: int
    fecha: date
    fecha_vencimiento: Optional[date]
    condicion_venta: Optional[str]
    importe: Decimal
    saldo: Decimal
    total_lineas: Decimal
    importe_resumen: Optional[Decimal]
    recargo_financiero: Decimal
    lineas: list[LineaResponse]


def _leer(archivo: UploadFile) -> bytes:
    contenido = archivo.file.read(MAX_BYTES + 1)
    if len(contenido) > MAX_BYTES:
        raise api_error(413, ErrorCode.VALIDATION_ERROR, f"{archivo.filename}: el PDF supera los 20 MB")
    return contenido


def _vendedores(raw: Optional[str]) -> Optional[list[str]]:
    """The `vendedores` field: a JSON array of names, or absent (every salesperson)."""
    if raw is None:
        return None
    try:
        valor = json.loads(raw)
    except ValueError as exc:
        raise CargaInvalida("vendedores tiene que ser una lista JSON de nombres") from exc
    if not isinstance(valor, list) or not all(isinstance(v, str) for v in valor):
        raise CargaInvalida("vendedores tiene que ser una lista JSON de nombres")
    return valor


@router.post("/cargas/preview", response_model=PreviewResponse)
def previsualizar_pdfs(
    detallada: Optional[UploadFile] = File(None, description="Reporte de Ventas Detalladas de GBP"),
    resumen: Optional[UploadFile] = File(None, description="Reporte de Ventas de GBP (control)"),
    _: Usuario = Depends(require_permiso(PERMISO_SUBIR)),
    db: Session = Depends(get_db),
) -> PreviewResponse:
    """Step 1 of the upload (owner L22: "Al cargar el pdf leerlo y seleccionar que vendedores se van a importar"):
    reads the reports and lists the salespeople they hold, with their documents and amount (the lines' sum without
    VAT; the summary's Importe when only the summary is sent), most sold first. Salespeople in the excluded list come
    marked `excluido`. Nothing is stored. Same checks and 422s as `POST /cargas`."""
    try:
        reporte = parse_detallada(_leer(detallada)) if detallada is not None else None
        control = parse_resumen(_leer(resumen)) if resumen is not None else None
        vista = previsualizar(db, reporte, control)
    except (ReporteInvalido, CargaInvalida) as exc:
        raise api_error(422, ErrorCode.VALIDATION_ERROR, str(exc)) from exc
    return PreviewResponse(
        empresa=vista.empresa,
        desde=vista.desde,
        hasta=vista.hasta,
        vendedor_filtro=vista.vendedor_filtro,
        archivo_detallado=(detallada.filename or "detallada.pdf") if detallada is not None else None,
        archivo_resumen=(resumen.filename or "resumen.pdf") if resumen is not None else None,
        vendedores=[VendedorPreview(**v.__dict__) for v in vista.vendedores],
        empresa_existente=vista.empresa_existente,
        aviso_empresa=vista.aviso_empresa,
    )


@router.post("/cargas", response_model=CargaResponse)
def subir_pdfs(
    detallada: Optional[UploadFile] = File(None, description="Reporte de Ventas Detalladas de GBP"),
    resumen: Optional[UploadFile] = File(None, description="Reporte de Ventas de GBP (control)"),
    vendedores: Optional[str] = Form(
        None,
        description="Lista JSON de los vendedores a importar, como los lista /cargas/preview; sin el campo se "
        "importan todos",
    ),
    empresa: Optional[str] = Form(
        None,
        description="La empresa confirmada cuando el PDF dice otra que la dueña de sus facturas (o ninguna): la del "
        "PDF o la existente",
    ),
    usuario: Usuario = Depends(require_permiso(PERMISO_SUBIR)),
    db: Session = Depends(get_db),
) -> CargaResponse:
    """Load one or both GBP reports of a scope. The detailed report becomes the operations of its company, salesperson
    and range ("el último PDF manda en su vendedor y rango"); the summary is the scope's control (cross-check, cheque
    surcharge) and creates no operations. Either one pairs with the other report uploaded before for the same scope;
    the response says which one is still missing. A file that is not the expected GBP report, a pair that does not
    match, or no file at all is refused with 422 and nothing changes.

    `vendedores` (owner L22): only those salespeople's documents are stored, and the replace covers the company, the
    chosen salespeople and the range. Without it every salesperson is imported, as before; an empty list or a name
    the PDF does not hold is 422.

    Upload guard (incident 11/12): when the header's empresa differs from the empresa that already owns those document
    numbers (or the header has none), nothing is stored and the answer is 409 with `Este PDF dice <empresa> pero sus
    facturas ya son de <empresa>`, `empresa_pdf`, `empresa_existente` and `opciones`; sending again with `empresa`
    (one of `opciones`) stores that empresa."""
    try:
        elegidos = _vendedores(vendedores)
        reporte = parse_detallada(_leer(detallada)) if detallada is not None else None
        control = parse_resumen(_leer(resumen)) if resumen is not None else None
        resultado = cargar(
            db,
            reporte,
            control,
            (detallada.filename or "detallada.pdf") if detallada is not None else None,
            (resumen.filename or "resumen.pdf") if resumen is not None else None,
            usuario.id,
            elegidos,
            empresa=empresa,
        )
    except EmpresaPorConfirmar as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail={
                "code": ErrorCode.CONFLICT,
                "message": str(exc),
                "empresa_pdf": exc.empresa_pdf,
                "empresa_existente": exc.empresa_existente,
                "opciones": exc.opciones,
            },
        ) from exc
    except (ReporteInvalido, CargaInvalida) as exc:
        db.rollback()
        raise api_error(422, ErrorCode.VALIDATION_ERROR, str(exc)) from exc
    return CargaResponse(**resultado.__dict__)


@router.get("/cargas", response_model=list[CargaHistorialResponse])
def historial_cargas(
    empresa: Optional[str] = Query(None),
    vendedor: Optional[str] = Query(None, description="Filtro de vendedor del PDF o uno de los vendedores importados"),
    dias: int = Query(90, ge=1, le=3660),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    usuario: Usuario = Depends(require_algun_permiso([PERMISO_SUBIR, PERMISO_VER])),
    db: Session = Depends(get_db),
) -> list[CargaHistorialResponse]:
    """The uploads of the last `dias` days, newest first: who uploaded what, the salespeople imported, the figures,
    whether the upload still holds ("vigente") or later uploads replaced all of it ("reemplazada"), and its summary
    cross-check status. Uploads made before the per-upload figures existed come with them null."""
    _exigir_historial(db, usuario)
    return [
        CargaHistorialResponse.de(item)
        for item in listar_cargas(db, empresa, vendedor, dias, limite=page_size, desplazamiento=(page - 1) * page_size)
    ]


class DiferenciaControl(BaseModel):
    campo: str
    pdf: str
    gbp: str
    motivo: str


class DocumentoControl(BaseModel):
    """A document of the control report: `documento` as printed ("Fc A 0003-00012345"), the side(s) that have it."""

    documento: str
    fecha: date
    cliente: str
    vendedor: str
    neto: Decimal
    total: Decimal
    # sobran: why GBP does not count it; difieren: each field's difference
    motivo: Optional[str] = None
    diferencias: list[DiferenciaControl] = Field(default_factory=list)


class ConteoControl(BaseModel):
    mes: str
    coinciden: int
    difieren: int
    sobran: int
    faltan: int


class ControlCargaResponse(BaseModel):
    """B1: an upload's PDF documents against GBP's of its range, by document identity (no empresa): `faltan` (in GBP,
    not in the PDF), `sobran` (in the PDF, not in GBP, with why), `difieren` (per-field mismatches beyond the
    documented tolerances: rounding, cheque surcharge)."""

    carga_id: int
    empresa: str
    desde: date
    hasta: date
    coinciden: int
    faltan: list[DocumentoControl]
    sobran: list[DocumentoControl]
    difieren: list[DocumentoControl]
    por_mes: list[ConteoControl]


def _documento_control(doc: control_svc.DocComparado) -> DocumentoControl:
    lado = doc.pdf if doc.pdf is not None else doc.gbp
    return DocumentoControl(
        documento=doc.documento,
        fecha=doc.fecha,
        cliente=lado.cliente,
        vendedor=lado.vendedor,
        neto=lado.neto,
        total=lado.total,
        motivo=doc.motivo,
        diferencias=[DiferenciaControl(**d.__dict__) for d in doc.diferencias],
    )


@router.get("/cargas/{carga_id}/control", response_model=ControlCargaResponse)
def control_carga(
    carga_id: int,
    usuario: Usuario = Depends(require_algun_permiso([PERMISO_SUBIR, PERMISO_VER])),
    db: Session = Depends(get_db),
) -> ControlCargaResponse:
    """The control report of one upload (owner: "every PDF upload is compared against GBP to show missing/extra
    operations (and per-doc mismatches)"): its PDF operations against the GBP operations of its range (and of its
    salespeople when it imported some), by `control.comparar`, the same comparison as the backfill's dry-run. Same
    access as the upload history. 404 without the upload."""
    _exigir_historial(db, usuario)
    resultado = control_svc.control_de_carga(db, carga_id)
    if resultado is None:
        raise api_error(404, ErrorCode.NOT_FOUND, f"No existe la carga {carga_id}")
    v = resultado.verificacion
    return ControlCargaResponse(
        carga_id=resultado.carga.id,
        empresa=resultado.carga.empresa,
        desde=resultado.carga.desde,
        hasta=resultado.carga.hasta,
        coinciden=len(v.de(control_svc.COINCIDE)),
        faltan=[_documento_control(d) for d in v.de(control_svc.SOLO_GBP)],
        sobran=[_documento_control(d) for d in v.de(control_svc.SOLO_PDF)],
        difieren=[_documento_control(d) for d in v.de(control_svc.DIFIERE)],
        por_mes=[
            ConteoControl(
                mes=mes,
                coinciden=c[control_svc.COINCIDE],
                difieren=c[control_svc.DIFIERE],
                sobran=c[control_svc.SOLO_PDF],
                faltan=c[control_svc.SOLO_GBP],
            )
            for mes, c in v.conteos_por_mes().items()
        ],
    )


@router.get("/alcances", response_model=list[AlcanceResponse])
def alcances(
    empresa: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    usuario: Usuario = Depends(require_algun_permiso([PERMISO_SUBIR, PERMISO_VER])),
    db: Session = Depends(get_db),
) -> list[AlcanceResponse]:
    """Every load scope (company + salesperson + range) with "falta el detallado" / "falta el resumen" and the
    salespeople and dates no report of the other kind covers yet (reports of other scopes cover it by parts)."""
    _exigir_historial(db, usuario)
    return [
        AlcanceResponse.model_validate(alcance)
        for alcance in listar_alcances(db, empresa, limite=page_size, desplazamiento=(page - 1) * page_size)
    ]


@router.get("/operaciones", response_model=list[OperacionResponse])
def operaciones(
    desde: date = Query(...),
    hasta: date = Query(...),
    empresa: Optional[str] = Query(None),
    vendedor: Optional[str] = Query(None, description="Nombre completo o como lo imprime GBP en el comprobante"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    usuario: Usuario = Depends(require_permiso(PERMISO_VER)),
    db: Session = Depends(get_db),
) -> Union[list[OperacionResponse], JSONResponse]:
    """Operations loaded from the PDFs in a date range, a page at a time, with each line's product by code. Lines whose code is not in
    productos_erp (or manual lines without code) come with `sin_producto` true and are never dropped."""
    if desde > hasta:
        raise api_error(422, ErrorCode.VALIDATION_ERROR, "La fecha desde no puede ser posterior a la fecha hasta")
    ops = listar_operaciones(
        db,
        empresa,
        desde,
        hasta,
        vendedor,
        limite=page_size,
        desplazamiento=(page - 1) * page_size,
        alcance=_alcance(db, usuario),
    )
    productos = productos_por_codigo(db, {ln.codigo for op in ops for ln in op.lineas if ln.codigo})
    respuesta = []
    for op in ops:
        item = OperacionResponse.model_validate(op)
        for guardada, linea in zip(op.lineas, item.lineas):
            # A Tienda Nube discount (payment or coupon) has no cost, whatever it stores (owner 09/12: "no tiene costo
            # técnicamente, lo que hace es bajar el valor de la factura"; `ventas_fuera_pdf.ventas.es_descuento`).
            if guardada.item_id in DESCUENTOS_SIN_COSTO:
                linea.precio_costo = linea.precio_costo_pp = None
            producto = productos.get(linea.codigo) if linea.codigo else None
            if producto is not None:
                linea.item_id, linea.marca, linea.categoria = producto.item_id, producto.marca, producto.categoria
                linea.pm_usuario_id, linea.pm_nombre = producto.pm_usuario_id, producto.pm_nombre
                linea.sin_producto = False
        respuesta.append(item)
    ocultas = _ocultas(db, usuario)
    if not ocultas:
        return respuesta
    # The cost (`precio_costo`, `precio_costo_pp`) only with `ventas_fuera.ver_costo` (S3; the MCP's ventas_por_fuera).
    return JSONResponse(vis.ocultar([item.model_dump(mode="json") for item in respuesta], ocultas))


# ── The operations list and the manual fixes (vpf-operaciones S2, S3, S4-L2)


class OverrideResponse(BaseModel):
    estado: Literal["aplicado", "revisar"]
    costo_unitario: Optional[float]
    item_id: Optional[int]
    usuario: Optional[str]
    updated_at: Optional[datetime]


class SellOutListado(BaseModel):
    """The sell out of a line, a document or the totals (`listado` module docstring): ARS (null while a USD row has
    no rate), the USD campaigns' part, estimated while an `al_cobro` rate is not set, and Total / markup c/ SO as
    Métricas computes them. All null without `ventas_fuera.ver_ganancia` or when nothing applies."""

    sell_out_ars: Optional[float] = None
    sell_out_usd: Optional[float] = None
    sell_out_estimado: Optional[bool] = None
    total_gauss_sell: Optional[float] = None
    markup_sell: Optional[float] = None


class EnvioVinculado(BaseModel):
    """The shipment behind a "Gastos de envío" row; `via`: tied by its order number, by customer and
    confirmed, or loaded from the sale in Pricing (`sale_operations`, several of them in one row)."""

    shipping_id: str
    fecha_envio: date
    via: Literal["pedido", "cliente", "venta"]


class LineaListadoResponse(SellOutListado):
    """A line: `costo` on the chosen basis; `total_gauss` / `markup` (%) null when the line is not ARS or has no cost,
    or without `ventas_fuera.ver_ganancia`; `precio_costo` the ERP cost list's (or a manual cost),
    `precio_costo_pdf` the PDF's "Precio Costo", only as a reference (vpf-costo-d-erp)."""

    id: int
    renglon: Optional[int]
    codigo: Optional[str]
    articulo: str
    cantidad: float
    moneda: str
    precio: float
    precio_costo: Optional[float]
    precio_costo_pdf: Optional[float]
    costo: Optional[float]
    # A shipping line, of the catalogue or typed by hand: its cost never takes Costo D, in the cost window either.
    sin_costo_d: bool = False
    total_gauss: Optional[float]
    markup: Optional[float]
    item_id: Optional[int]
    item_origen: Optional[Literal["codigo", "prefijo", "mapeo", "manual"]]
    producto: Optional[str]
    marca: Optional[str]
    categoria: Optional[str]
    sin_producto: bool
    sin_producto_causa: Optional[Literal["sin_codigo_manual", "sin_codigo", "codigo_no_encontrado"]]
    override: Optional[OverrideResponse]
    # A percentage campaign skips the line while its base (cost) is unknown: its sell out is pending, never 0.
    sell_out_pendiente: bool = False
    # The TN shipping line carrying its document's shipment: where its cost comes from (`envios.fuentes`), for the
    # order chip and the tooltip; None on any other line.
    fuente_costo_envio: Optional[
        Literal[
            "real_flex",
            "real_enviopack",
            "real_manual",
            "estimado_cp",
            "estimado_cordon",
            "estimado_localidad",
            "pendiente",
            "desconocido",
            "manual",
        ]
    ] = None
    # The shipments whose real cost a shipping line takes in place of its $ 0 or $ 1.
    envios_reales: list[EnvioVinculado] = []
    # The row of a shipment the document does not charge (`envios_vinculados`): no stored line, nothing to correct.
    envio_vinculado: Optional[EnvioVinculado] = None


class EnvioPorConfirmar(BaseModel):
    """A shipment that may be the sale's (same customer, near date), waiting for an answer; `costo` null: not known."""

    id: int
    shipping_id: str
    fecha_envio: date
    costo: Optional[float]


class EnvioRespondido(BaseModel):
    id: int
    estado: Literal["confirmado", "rechazado"]


class MlReinvoice(BaseModel):
    """The Mercado Libre sale this invoice repeats (`ventas_fuera_gbp.ml_reinvoices`)."""

    orders: list[str]
    # That sale counts in Mercado Libre: this invoice adds to no figure.
    counted_in_ml: bool
    # Why it is not sure (it adds until a person decides), or null.
    doubt: Optional[Literal["other_customer", "other_total", "several_candidates", "own_order", "late"]]


class OperacionListadoResponse(SellOutListado):
    id: int
    fecha: date
    # 1 + the Costo D % valid at `fecha` (app/services/costo_d.py): the manual cost window shows Costo D with it.
    costo_d_factor: float
    empresa: str
    vendedor: str
    cliente: str
    tipo: str
    letra: str
    punto_venta: int
    numero: int
    condicion_venta: Optional[str]
    cheque: bool
    recargo_financiero: float
    importe: float
    venta: float
    costo: Optional[float]
    total_gauss: Optional[float]
    markup: Optional[float]
    sin_producto_lineas: int
    revisar_lineas: int
    sell_out_pendientes: int = 0
    envio_por_confirmar: Optional[EnvioPorConfirmar] = None
    # The sale of Pricing that it is a document of, for who may open it, and the document it may be a double of
    # (`sale_operations.annotate`).
    sale_id: Optional[int] = None
    possible_double: Optional[str] = None
    ml_reinvoice: Optional[MlReinvoice] = None
    lineas: list[LineaListadoResponse]


class TotalesListado(SellOutListado):
    documentos: int
    lineas: int
    unidades: float
    venta: float
    costo: Optional[float]
    total_gauss: Optional[float]
    markup: Optional[float]
    sin_producto_lineas: int
    sin_producto_venta: float
    revisar_lineas: int
    sell_out_pendientes: int = 0


class FacetsListado(BaseModel):
    empresas: list[str]
    vendedores: list[str]


class ListadoResponse(BaseModel):
    total: int
    page: int
    page_size: int
    totales: TotalesListado
    facets: FacetsListado
    operaciones: list[OperacionListadoResponse]


class SinProductoCausa(BaseModel):
    causa: Literal["sin_codigo_manual", "sin_codigo", "codigo_no_encontrado"]
    lineas: int
    venta: float


class OverrideRequest(BaseModel):
    """Only the fields sent change; null clears one. `costo_unitario`: ARS per unit as ModalEditarCosto sends it."""

    costo_unitario: Optional[float] = Field(None, allow_inf_nan=False)
    item_id: Optional[int] = None
    recordar_mapeo: bool = Field(False, description="Recordar el producto para las próximas cargas de ese código")
    motivo: Optional[str] = Field(
        None, max_length=costo_manual.MOTIVO_MAX, description="Motivo opcional del costo manual (auditoría)"
    )


def _ver_ganancia(db: Session, usuario: Usuario) -> bool:
    """Whether the profit figures are computed: any of the fuera figure permissions (S3); `_ocultas` blanks the ones
    of a permission the user lacks."""
    permisos = PermisosService(db)
    return any(permisos.tiene_permiso(usuario, codigo) for codigo in vis.FIGURAS)


def _ocultas(db: Session, usuario: Usuario) -> frozenset[str]:
    """The answer keys of the fuera figures the user cannot see (cost, ganancia, markup: `visibilidad.CLAVES`)."""
    permisos = PermisosService(db)
    return vis.claves(vis.faltantes(lambda codigo: permisos.tiene_permiso(usuario, codigo)))


@router.get("/operaciones/listado", response_model=ListadoResponse)
def listado_operaciones(
    desde: date = Query(...),
    hasta: date = Query(...),
    empresas: list[str] = Query([]),
    vendedores: list[str] = Query([], description="Nombre completo o como lo imprime GBP en el comprobante"),
    q: Optional[str] = Query(None, description="Cliente, artículo, código o número de comprobante"),
    tipo: Optional[Literal["Fc", "Nc", "Nd"]] = Query(None),
    sin_producto: bool = Query(False),
    revisar: bool = Query(False),
    envio_por_confirmar: bool = Query(False, description="Solo los que tienen un envío por confirmar"),
    ml_reinvoice_doubt: bool = Query(False, description="Solo los que pueden repetir una venta de Mercado Libre"),
    costo: Literal["costo_d", "costo"] = Query("costo_d"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    sort: Literal["fecha_desc", "fecha_asc", "importe_desc", "markup_asc"] = Query("fecha_desc"),
    usuario: Usuario = Depends(require_permiso(PERMISO_VER)),
    db: Session = Depends(get_db),
) -> JSONResponse:
    """The PDF operations list (S2: "like the Ventas ML operations screen"): a page of documents with their lines,
    the totals of every filtered document and the empresa / vendedor options. Money as the Métricas board: Costo D
    (precio_costo x the Costo D factor at the date) or Costo, Total Gauss and markup only on ARS lines with a cost; credit notes negative.
    Cost, Total Gauss and markup each come null without its permission (`ventas_fuera.ver_costo`, `ver_ganancia`,
    `ver_markup`; S3), and sorting by markup needs `ver_markup`."""
    if desde > hasta:
        raise api_error(422, ErrorCode.VALIDATION_ERROR, "La fecha desde no puede ser posterior a la fecha hasta")
    if sort == "markup_asc" and not PermisosService(db).tiene_permiso(usuario, vis.PERMISO_MARKUP):
        # Sorting by a hidden figure would show it (S3).
        raise api_error(403, ErrorCode.INSUFFICIENT_PERMISSIONS, f"Falta el permiso {vis.PERMISO_MARKUP}")
    filtros = listado_svc.Filtros(
        desde=desde,
        hasta=hasta,
        empresas=tuple(empresas),
        vendedores=tuple(vendedores),
        q=q,
        tipo=tipo,
        sin_producto=sin_producto,
        revisar=revisar,
        envio_por_confirmar=envio_por_confirmar,
        ml_reinvoice_doubt=ml_reinvoice_doubt,
        costo=costo,
        page=page,
        page_size=page_size,
        sort=sort,
        alcance=_alcance(db, usuario),
    )
    resultado = listado_svc.listar(db, filtros, _ver_ganancia(db, usuario))
    sale_operations.annotate(db, usuario, resultado.operaciones, filtros.alcance)
    body = ListadoResponse(**resultado.__dict__).model_dump(mode="json")
    return JSONResponse(vis.ocultar(body, _ocultas(db, usuario)))


@router.get("/sin-producto/resumen", response_model=list[SinProductoCausa])
def resumen_sin_producto(
    desde: Optional[date] = Query(None),
    hasta: Optional[date] = Query(None),
    usuario: Usuario = Depends(require_permiso(PERMISO_VER)),
    db: Session = Depends(get_db),
) -> list[SinProductoCausa]:
    """Why lines have no product (S3: "explain why they exist with counts by cause"): a GBP manual line ("(Manual)"),
    a line without code no prefix resolves, or a code no product has; with their lines and sale (precio, without
    VAT), most sold first."""
    filas = listado_svc.resumen_sin_producto(db, desde, hasta, _alcance(db, usuario))
    return [SinProductoCausa(**fila) for fila in filas]


def _alcance(db: Session, usuario: Usuario) -> Optional[tuple[str, ...]]:
    """The stored seller names the user may see (S2, `visibilidad.alcance_vendedor`; None: every seller); 403 for a
    user who may see only their own and has no GBP seller linked."""
    permisos = PermisosService(db)
    try:
        return vis.alcance_vendedor(db, usuario, lambda codigo: permisos.tiene_permiso(usuario, codigo))
    except vis.SinVendedor as exc:
        raise api_error(403, ErrorCode.INSUFFICIENT_PERMISSIONS, str(exc)) from exc


def _exigir_historial(db: Session, usuario: Usuario) -> None:
    """The upload history names every salesperson: an uploader's view, or one that sees every salesperson (S2)."""
    permisos = PermisosService(db)
    if not (
        permisos.tiene_permiso(usuario, PERMISO_SUBIR) or permisos.tiene_permiso(usuario, vis.PERMISO_TODOS_VENDEDORES)
    ):
        raise api_error(403, ErrorCode.INSUFFICIENT_PERMISSIONS, f"Falta el permiso {vis.PERMISO_TODOS_VENDEDORES}")


def _respuesta_linea(db: Session, usuario: Usuario, linea) -> JSONResponse:
    """A fixed line as the list shows it, the figures the user cannot see blanked (S3)."""
    body = LineaListadoResponse(**listado_svc.linea_listado(db, linea, _ver_ganancia(db, usuario))).model_dump(
        mode="json"
    )
    return JSONResponse(vis.ocultar(body, _ocultas(db, usuario)))


@router.put("/lineas/{linea_id}/override", response_model=LineaListadoResponse)
def guardar_override(
    linea_id: int,
    body: OverrideRequest,
    usuario: Usuario = Depends(require_permiso(PERMISO_SUBIR)),
    db: Session = Depends(get_db),
) -> JSONResponse:
    """Fix a line by hand (S3: "assign the real product ... and/or set the cost by hand, como hacíamos
    antiguamente"): the product (`item_id`, from productos_erp or tb_item) and / or the cost per unit typed in
    ModalEditarCosto (the line's Costo D becomes exactly that cost x cantidad). The fix is stored apart and survives
    re-uploads of the PDF (L2). `recordar_mapeo` remembers the product for the line's code (or article text) and
    gives it to the other lines of that key without product and to the next uploads. Offsets and sell in / sell out
    of the line are recomputed (queued by the line's trigger). A cost (typed or cleared), or any change of a fix that
    already holds a manual cost (saving re-applies that cost, like confirmar), also needs `ventas.editar_costo` and is
    audited with the optional `motivo`."""
    cambios = body.model_dump(include=body.model_fields_set - {"recordar_mapeo", "motivo"})
    try:
        # Always read (and lock) the fix's row first: the old cost the audit records is the one replaced.
        costo_guardado = overrides_svc.costo_manual_de(db, linea_id)
        if "costo_unitario" in cambios or costo_guardado is not None:
            _exigir_costo(db, usuario)
        linea = overrides_svc.guardar(db, linea_id, cambios, body.recordar_mapeo, usuario.id, body.motivo)
    except overrides_svc.LineaNoEncontrada as exc:
        raise api_error(404, ErrorCode.NOT_FOUND, "La línea no existe") from exc
    except overrides_svc.OverrideInvalido as exc:
        db.rollback()
        raise api_error(422, ErrorCode.VALIDATION_ERROR, str(exc)) from exc
    return _respuesta_linea(db, usuario, linea)


def _exigir_costo(db: Session, usuario: Usuario) -> None:
    """A manual cost: `ventas.editar_costo`, and seeing the cost (`ventas_fuera.ver_costo`, S3): the cost modal starts
    from it, so without it saving unchanged would store a cost of 0."""
    costo_manual.exigir_permiso(db, usuario)
    if not PermisosService(db).tiene_permiso(usuario, vis.PERMISO_COSTO):
        raise api_error(403, ErrorCode.INSUFFICIENT_PERMISSIONS, f"Falta el permiso {vis.PERMISO_COSTO}")


def _exigir_si_costo_manual(db: Session, usuario: Usuario, linea_id: int) -> None:
    """Changing, removing or re-applying a fix that holds a manual cost changes the sale's cost (`_exigir_costo`).
    The fix's row stays locked until the write commits, so the cost checked is the one changed."""
    if overrides_svc.costo_manual_de(db, linea_id) is not None:
        _exigir_costo(db, usuario)


@router.delete("/lineas/{linea_id}/override", response_model=LineaListadoResponse)
def quitar_override(
    linea_id: int,
    motivo: Optional[str] = Query(None, max_length=costo_manual.MOTIVO_MAX),
    usuario: Usuario = Depends(require_permiso(PERMISO_SUBIR)),
    db: Session = Depends(get_db),
) -> JSONResponse:
    """Remove the fix: the line goes back to its automatic product and that product's ERP cost. A fix holding a manual
    cost also needs `ventas.editar_costo` and its removal is audited."""
    try:
        _exigir_si_costo_manual(db, usuario, linea_id)
        linea = overrides_svc.quitar(db, linea_id, usuario.id, motivo)
    except overrides_svc.LineaNoEncontrada as exc:
        raise api_error(404, ErrorCode.NOT_FOUND, "La línea no existe") from exc
    except overrides_svc.OverrideNoEncontrado as exc:
        raise api_error(404, ErrorCode.NOT_FOUND, "La línea no tiene corrección") from exc
    return _respuesta_linea(db, usuario, linea)


@router.post("/lineas/{linea_id}/override/confirmar", response_model=LineaListadoResponse)
def confirmar_override(
    linea_id: int,
    motivo: Optional[str] = Query(None, max_length=costo_manual.MOTIVO_MAX),
    usuario: Usuario = Depends(require_permiso(PERMISO_SUBIR)),
    db: Session = Depends(get_db),
) -> JSONResponse:
    """A fix flagged 'revisar' (the PDF line changed on a re-upload): keep it for the line as it is now and apply
    it. A fix holding a manual cost also needs `ventas.editar_costo` and is audited."""
    try:
        _exigir_si_costo_manual(db, usuario, linea_id)
        linea = overrides_svc.confirmar(db, linea_id, usuario.id, motivo)
    except overrides_svc.LineaNoEncontrada as exc:
        raise api_error(404, ErrorCode.NOT_FOUND, "La línea no existe") from exc
    except overrides_svc.OverrideNoEncontrado as exc:
        raise api_error(404, ErrorCode.NOT_FOUND, "La línea no tiene corrección") from exc
    return _respuesta_linea(db, usuario, linea)


@router.post("/envios/{envio_id}/confirmar", response_model=EnvioRespondido)
def confirmar_envio(
    envio_id: int,
    usuario: Usuario = Depends(require_permiso(PERMISO_SUBIR)),
    db: Session = Depends(get_db),
) -> EnvioRespondido:
    """The probable shipment is this sale's: its real cost counts from now on. Audited; it changes the sale's cost, so
    it needs what a manual cost needs (`_exigir_costo`)."""
    return _responder_envio(db, usuario, envio_id, True)


@router.post("/envios/{envio_id}/rechazar", response_model=EnvioRespondido)
def rechazar_envio(
    envio_id: int,
    usuario: Usuario = Depends(require_permiso(PERMISO_SUBIR)),
    db: Session = Depends(get_db),
) -> EnvioRespondido:
    """The probable shipment is not this sale's: it is not asked again. Same permissions as confirming."""
    return _responder_envio(db, usuario, envio_id, False)


def _responder_envio(db: Session, usuario: Usuario, envio_id: int, es_de_esta_venta: bool) -> EnvioRespondido:
    _exigir_costo(db, usuario)
    try:
        estado = envios_svc.responder(
            db, envio_id, es_de_esta_venta=es_de_esta_venta, usuario_id=usuario.id, alcance=_alcance(db, usuario)
        )
    except envios_svc.EnvioNoEncontrado as exc:
        raise api_error(404, ErrorCode.NOT_FOUND, "El envío no existe") from exc
    except envios_svc.EnvioYaRespondido as exc:
        raise api_error(409, ErrorCode.CONFLICT, "Ese envío ya no está por confirmar: actualizá la lista") from exc
    return EnvioRespondido(id=envio_id, estado=estado)
