"""
Router raíz del módulo `administracion-compras` (design §9).

Prefijo común: `/api/administracion/compras`. Todos los endpoints
requieren autenticación JWT (`Depends(get_current_user)` a través de
`require_permiso`) + chequeo de permiso RBAC específico según el caso.

Organización (siguiendo design §9):
  §9.1 — Pedidos de compra:         /pedidos/*
  §9.2 — Órdenes de pago:           /ordenes-pago/*
  §9.3 — Imputaciones polimórficas: /imputaciones/*
  §9.4 — Cuenta corriente + reconciliación: /cc-proveedor/*, /reconciliacion/*
  §9.5 — Catálogo sale-documents:   /sale-documents/*

Contratos de error importantes:
  - 409 `POSIBLE_DUPLICADO_OP_ERP` (design §7.2 + §11) — payload
    estructurado con duplicados_detectados + flag_confirmacion.
  - 422 `OP_CAJA_MONEDA_MISMATCH` (design §3.2) — payload con codigo +
    mensaje explicando qué caja elegir.

Commits: cada endpoint que muta DB orquesta `try/except/commit/rollback`
explícitamente. NO se delega en `Depends(get_db)` porque los servicios
subyacentes (especialmente `ejecutar_pago`) hacen `flush` pero NO
`commit` — riesgo identificado en F4.

ponytail: this 5900+ line god-router predates the current GGA checklist.
GET /health is an intentional unauthenticated smoke/readiness probe
(COMPRAS-5.9, docstring on health_compras). Other pre-existing gaps
(naive datetime.now in listar_sd_ids_faltantes, missing response_model
on a few admin endpoints, per-row saldo queries, Body dict mutators,
hardcoded ERP curr_id 1=ARS/2=USD in listar_facturas SQL)
are out of scope for a format/label patch — do not expand this change
into a router rewrite. Tracked in docs/tech-debt-ledger.md.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Optional

from fastapi import APIRouter, BackgroundTasks, Body, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse, Response
from sqlalchemy import BigInteger, bindparam, exists, func as sa_func, or_
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Session, joinedload, selectinload

from app.api.deps import get_current_user, require_algun_permiso, require_permiso
from app.core.config import settings
from app.core.constants import VARIANZA_TC_THRESHOLD_ARS
from app.core.database import get_db
from app.core.logging import get_logger
from app.models.cc_proveedor_movimiento import ORIGENES_DIRECTOS_PEDIDO
from app.models.pedido_compra_factura import ct_docnumbers_by_id
from app.models.caja import CajaMovimiento
from app.models.compra_adjunto import CompraAdjunto
from app.models.oc_match_job import OcMatchJob
from app.models.compra_evento import CompraEvento
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.imputacion import Imputacion
from app.models.orden_pago import OrdenPago
from app.models.empresa import Empresa
from app.models.pedido_compra import PedidoCompra
from app.models.pedido_compra_oc import PedidoCompraOc
from app.models.pedido_factura_documento import PedidoFacturaDocumento
from app.models.proveedor import Proveedor
from app.models.purchase_order_detail import PurchaseOrderDetail
from app.models.tb_item import TBItem
from app.models.tb_sale_document import SaleDocument
from app.models.usuario import Usuario
from app.schemas.cc_proveedor import (  # noqa: I001
    AjusteCCManualRequest,
    PagoRapidoRequest,
    CCAgrupadoPorPedido,
    CCMovimientoResponse,
    CCProveedorDetalle,
    CCReconciliacionLogResponse,
    SaldoPorMoneda,
)
from app.schemas.compra_adjunto import CompraAdjuntoResponse
from app.schemas.oc_match import OcMatchJobDetalle, OcMatchJobPaginated, OcMatchJobResponse, OcMatchRetryRequest
from app.schemas.compra_evento import CompraEventoResponse
from app.schemas.compras_papelera import (
    PapeleraHardDeleteRequest,
    PapeleraItemDetalle,
    PapeleraItemResponse,
    PapeleraPaginated,
)
from app.schemas.dinero_a_cuenta import DineroACuentaResponse, SaldoAFavorBreakdown
from app.schemas.imputacion import (
    ImputacionDesimputar,
    ImputacionPaginated,
    ImputacionReimputar,
    ImputacionResponse,
)
from app.schemas.nota_credito_local import (
    AplicarNCRequest,
    NCDisponibleSummary,
    NCErpCandidataResponse,
    NotaCreditoLocalCreate,
    NotaCreditoLocalDetalle,
    NotaCreditoLocalPaginated,
    NotaCreditoLocalResponse,
    NotaCreditoLocalUpdate,
    VincularFacturaNCRequest,
)
from app.schemas.orden_pago import (
    ChequeEnOpResponse,
    AplicarNCDesdeOPRequest,
    AplicarNCDesdeOPResponse,
    CajaMovimientoResumen,
    OrdenPagoCancelarPendiente,
    OrdenPagoCreate,
    OrdenPagoCrearYPagar,
    OrdenPagoDetalle,
    OrdenPagoEditar,
    OrdenPagoEjecutarPago,
    OrdenPagoPaginated,
    OrdenPagoResponse,
    ReservarChequePropioRequest,
)
from app.schemas.oc_ingreso import (
    OCCandidataResponse,
    OrdenCompraDetalleResponse,
    SobranteResponse,
    SobranteUpdateRequest,
    SyncOcRequest,
    SyncOcResponse,
    SyncOcTripleResult,
    VincularOCRequest,
)
from app.schemas.recepcion import DespacharRetiroResponse
from app.schemas.pedido_compra import (
    CorreccionPedidoRequest,
    DocumentoERPImputado,
    FacturaCandidataResponse,
    PedidoCompraCreate,
    OrderSellInOut,
    PedidoCompraDetalle,
    PedidoCompraFacturaLink,
    PedidoCompraOcLink,
    PedidoCompraPaginated,
    PedidoCompraResponse,
    PedidoCompraUpdate,
    PedidoFacturaDocumentoCargadaUpdate,
    PedidoFacturaDocumentoCreate,
    PedidoFacturaDocumentoResponse,
    PedidoTipoCambioUpdate,
    VincularFacturaRequest,
)
from app.schemas.sale_document import SaleDocumentResponse, SaleDocumentsFaltantes
from app.schemas.wipe_compras import WipeComprasRequest, WipeComprasResponse
from app.services import (
    cc_proveedor_service,
    compras_adjuntos_service,
    compras_papelera_service,
    etiqueta_retiro_service,
    imputaciones_service,
    ncs_locales_service,
    oc_ingresos_service,
    oc_mirror_sync_service,
    oc_sobrantes_service,
    ordenes_pago_service,
    pedidos_service,
    recepcion_service,
)
from app.services.combos.componentes import CombosNoSincronizados
from app.services.oc_recibido import PERMISO_ACTUALIZAR_OC_CONTROLADA
from app.models.nota_credito_local import NotaCreditoLocal
from app.services.oc_match.enqueue import (
    enqueue_oc_match,
    process_oc_match_job,
    queue_retry,
    reclaim_stale_running,
)
from app.services.oc_match.refresh_doc_refs import refresh_doc_refs_job
from app.services.permisos_service import PermisosService
from app.services.sale_document_classifier import clasificar_documento_compra
from app.services.sell_in import order_sell_ins
from app.services.sell_in.pedidos_anulados import paused
from app.services.sell_in.aprobacion import es_deadlock
from app.services.wipe_compras_service import wipe_compras as _wipe_compras

logger = get_logger("routers.administracion_compras")

SELL_IN_PERMISOS = [
    "administracion.gestionar_ordenes_compra",
    "administracion.aprobar_ordenes_compra",
    "administracion.eliminar_compras_basura",
]
PAGO_OCUPADO = "Alguien está modificando un pedido de este pago. Reintentá en unos segundos."
SELL_IN_OCUPADO = "Alguien está modificando el sell in de este pedido. Reintentá en unos segundos."

router = APIRouter(
    prefix="/administracion/compras",
    tags=["Administración - Compras"],
)


# ==========================================================================
# Helpers internos
# ==========================================================================


def _commit_or_rollback(db: Session, *, operacion: str) -> None:
    """Commit explícito con rollback en caso de error.

    Los servicios de flujo (ejecutar_pago, crear, transicionar, etc.) hacen
    flush pero NO commit — por diseño, para que el router orqueste la
    transacción completa (cerrando eventos, imputaciones y OP en un solo
    go). Este helper se usa al final de cada endpoint que muta DB.

    Si `commit` falla, se levanta HTTP 500 con rollback previo. El caller
    ya se encargó de levantar 400/422/409 cuando corresponde — acá solo
    capturamos fallas de integridad de último momento (ej. constraint
    violation que emergió al flushear todo junto).
    """
    try:
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.exception("commit falló en operación '%s': %s", operacion, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al persistir la operación '{operacion}'. Reintenta o contactá soporte.",
        ) from exc


def _parse_optional_iso_date(value: Any, *, field: str) -> date | None:
    """Parse YYYY-MM-DD from a raw Body dict; invalid → 422 (never 500)."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"{field} debe ser una fecha ISO (YYYY-MM-DD).",
        )
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"{field} inválida: '{value}'. Usá YYYY-MM-DD.",
        ) from exc


def _paginate(
    db: Session,
    stmt_base,
    *,
    page: int,
    page_size: int,
) -> tuple[list, int]:
    """Ejecuta `stmt_base` paginado y retorna (items, total).

    El contador usa el mismo FROM+WHERE; el select de items agrega
    ORDER BY + OFFSET + LIMIT. `stmt_base` tiene que venir sin order/limit.
    """
    # Total: COUNT(*) sobre la subquery del stmt_base (seguro aunque tenga joins)
    count_stmt = select(sa_func.count()).select_from(stmt_base.subquery())
    total = int(db.execute(count_stmt).scalar_one() or 0)

    offset = (page - 1) * page_size
    stmt_items = stmt_base.offset(offset).limit(page_size)
    items = list(db.execute(stmt_items).scalars().all())
    return items, total


def _obtener_pedido_o_404(db: Session, pedido_id: int) -> PedidoCompra:
    pedido = db.get(PedidoCompra, pedido_id)
    if pedido is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Pedido id={pedido_id} no encontrado.",
        )
    return pedido


def _obtener_op_o_404(db: Session, op_id: int) -> OrdenPago:
    op = db.get(OrdenPago, op_id)
    if op is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"OrdenPago id={op_id} no encontrada.",
        )
    return op


def _obtener_proveedor_o_404(db: Session, proveedor_id: int) -> Proveedor:
    prov = db.get(Proveedor, proveedor_id)
    if prov is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Proveedor id={proveedor_id} no encontrado.",
        )
    return prov


def _ilike_contains(column: Any, raw: str) -> Any:
    """Case-insensitive contains. Empty callers are skipped before this runs."""
    escaped = raw.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return column.ilike(f"%{escaped}%", escape="\\")


def _producto_match_clause(q_producto: str) -> Any:
    """item_code (EAN/código ERP) or item_desc contains q (escaped ILIKE)."""
    return or_(
        _ilike_contains(TBItem.item_code, q_producto),
        _ilike_contains(TBItem.item_desc, q_producto),
    )


def _exists_producto_en_oc(q_producto: str) -> Any:
    """Pedido linked to an OC whose mirror detail has a matching item.

    Covers junction SoT (`pedido_compra_ocs`) and header first-link cache.
    Joins detail→item on (comp_id, item_id).
    """
    item_match = _producto_match_clause(q_producto)
    via_rel = exists().where(
        PedidoCompraOc.pedido_id == PedidoCompra.id,
        PurchaseOrderDetail.comp_id == PedidoCompraOc.oc_comp_id,
        PurchaseOrderDetail.bra_id == PedidoCompraOc.oc_bra_id,
        PurchaseOrderDetail.poh_id == PedidoCompraOc.oc_poh_id,
        TBItem.comp_id == PurchaseOrderDetail.comp_id,
        TBItem.item_id == PurchaseOrderDetail.item_id,
        item_match,
    )
    via_header = exists().where(
        PedidoCompra.oc_poh_id.is_not(None),
        PurchaseOrderDetail.comp_id == PedidoCompra.oc_comp_id,
        PurchaseOrderDetail.bra_id == PedidoCompra.oc_bra_id,
        PurchaseOrderDetail.poh_id == PedidoCompra.oc_poh_id,
        TBItem.comp_id == PurchaseOrderDetail.comp_id,
        TBItem.item_id == PurchaseOrderDetail.item_id,
        item_match,
    )
    return or_(via_rel, via_header)


_BIGINT_MAX = 2**63 - 1
_BIGINT_MAX_DIGITS = len(str(_BIGINT_MAX))


def _parse_q_oc(q_oc: str | None) -> int | None:
    """Validate ``q_oc`` as an ASCII-digit BIGINT (``oc_poh_id``); 422 otherwise.

    ``str.isdigit()`` alone accepts '²' or Arabic-Indic digits and lets values
    past BIGINT reach Postgres, which surfaced as a 500. The length check runs
    before ``int()``, which raises ValueError past 4300 digits.
    """
    if q_oc is None or not str(q_oc).strip():
        return None
    raw_oc = str(q_oc).strip()
    if not (raw_oc.isascii() and raw_oc.isdigit()) or len(raw_oc) > _BIGINT_MAX_DIGITS or int(raw_oc) > _BIGINT_MAX:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="q_oc debe ser el número de OC (solo dígitos, ej. poh_id).",
        )
    return int(raw_oc)


def _parse_q_producto(q_producto: str | None) -> str | None:
    """Validate ``q_producto`` (min 2 chars once stripped); 422 otherwise."""
    if q_producto is None or not str(q_producto).strip():
        return None
    raw_prod = str(q_producto).strip()
    if len(raw_prod) < 2:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="q_producto requiere al menos 2 caracteres.",
        )
    return raw_prod


def _apply_q_contains_filters(
    condiciones: list[Any],
    *,
    q_proveedor: str | None,
    q_numero: str | None,
    q_factura: str | None,
    q_empresa: str | None,
    q_oc: str | None = None,
    creado_por_id: int | None = None,
    q_producto: str | None = None,
) -> None:
    """AND-combine optional list filters (empty values ignored).

    ``q_oc`` is exact ``oc_poh_id`` (digits only) — never mixed into ``q_numero``.
    ``q_producto`` matches EAN/código or descripción on OC mirror lines.
    """
    if q_proveedor and q_proveedor.strip():
        condiciones.append(
            exists().where(
                Proveedor.id == PedidoCompra.proveedor_id,
                _ilike_contains(Proveedor.nombre, q_proveedor),
            )
        )
    if q_numero and q_numero.strip():
        condiciones.append(_ilike_contains(PedidoCompra.numero, q_numero))
    if q_factura and q_factura.strip():
        condiciones.append(
            or_(
                _ilike_contains(PedidoCompra.numero_factura, q_factura),
                exists().where(
                    PedidoFacturaDocumento.pedido_id == PedidoCompra.id,
                    _ilike_contains(PedidoFacturaDocumento.numero, q_factura),
                ),
            )
        )
    if q_empresa and q_empresa.strip():
        condiciones.append(
            exists().where(
                Empresa.id == PedidoCompra.empresa_id,
                _ilike_contains(Empresa.nombre, q_empresa),
            )
        )
    poh = _parse_q_oc(q_oc)
    if poh is not None:
        condiciones.append(
            or_(
                PedidoCompra.oc_poh_id == poh,
                exists().where(
                    PedidoCompraOc.pedido_id == PedidoCompra.id,
                    PedidoCompraOc.oc_poh_id == poh,
                ),
            )
        )
    if creado_por_id is not None:
        condiciones.append(PedidoCompra.creado_por_id == int(creado_por_id))
    raw_prod = _parse_q_producto(q_producto)
    if raw_prod is not None:
        condiciones.append(_exists_producto_en_oc(raw_prod))


def _ocs_payload(p: PedidoCompra) -> list[PedidoCompraOcLink]:
    """Serialize linked OC triples (relation SoT, else header first-link cache)."""
    rel = list(getattr(p, "ocs", None) or [])
    if rel:
        return [
            PedidoCompraOcLink(
                oc_comp_id=int(row.oc_comp_id),
                oc_bra_id=int(row.oc_bra_id),
                oc_poh_id=int(row.oc_poh_id),
            )
            for row in rel
        ]
    if getattr(p, "oc_poh_id", None) is not None:
        return [
            PedidoCompraOcLink(
                oc_comp_id=int(p.oc_comp_id),
                oc_bra_id=int(p.oc_bra_id),
                oc_poh_id=int(p.oc_poh_id),
            )
        ]
    return []


# Moved to the model module so services can reuse it (sell in varias facturas); same behavior.
_ct_docnumbers_by_id = ct_docnumbers_by_id


def _factura_ct_fecha_pairs(p: PedidoCompra) -> list[tuple[int, date | None]]:
    """Linked ERP CT ids + invoice dates (relation SoT, else header first-link)."""
    rel = list(getattr(p, "facturas", None) or [])
    if rel:
        return [(int(row.ct_transaction_id), row.fecha_factura) for row in rel]
    if getattr(p, "ct_transaction_id", None) is not None:
        return [(int(p.ct_transaction_id), getattr(p, "fecha_factura", None))]
    return []


def _ct_docnumbers_for_pedidos(session: Session | None, pedidos: list[PedidoCompra]) -> dict[int, str]:
    """One mirror lookup for every CT linked on a page of pedidos."""
    ids: list[int] = []
    seen: set[int] = set()
    for p in pedidos:
        for ct, _ in _factura_ct_fecha_pairs(p):
            if ct not in seen:
                seen.add(ct)
                ids.append(ct)
    return _ct_docnumbers_by_id(session, ids)


def _facturas_payload(
    p: PedidoCompra,
    *,
    ct_docnumbers: dict[int, str] | None = None,
) -> list[PedidoCompraFacturaLink]:
    """Serialize linked ERP CTs (relation SoT, else header first-link cache)."""
    from sqlalchemy.orm import object_session  # noqa: PLC0415

    raw = _factura_ct_fecha_pairs(p)
    if not raw:
        return []
    docs = (
        ct_docnumbers if ct_docnumbers is not None else _ct_docnumbers_by_id(object_session(p), [ct for ct, _ in raw])
    )
    return [
        PedidoCompraFacturaLink(
            ct_transaction_id=ct,
            fecha_factura=fecha,
            ct_docnumber=docs.get(ct),
        )
        for ct, fecha in raw
    ]


def _pedido_response(
    p: PedidoCompra,
    *,
    puede_eliminar: bool = False,
    saldo_pendiente: Optional[Decimal] = None,
    tipo_cambio_ponderado: Optional[Decimal] = None,
    # F2 — ND/NC variance circuit. None means "not computed" (list endpoints skip it
    # for performance; detail endpoint passes the computed value).
    varianza_tc_neta: Optional[Decimal] = None,
    # `oc_totales` = (lineas, unidades) que arma el caller vía
    # `pedidos_service.calcular_oc_totales_batch` (1 query agregada sin importar
    # N). None → el pedido no tiene OC vinculada; ambos campos quedan None.
    oc_totales: Optional[tuple[int, Decimal]] = None,
    factura_cargada: Optional[bool] = None,
    tiene_numero_factura: Optional[bool] = None,
    oc_match_status: Optional[str] = None,
    arribo_en_curso: bool = False,
    # Precomputed ct_transaction → ct_docnumber for list pages (1 query / page).
    # None → lookup for this pedido only (detail / single-item callers).
    ct_docnumbers: dict[int, str] | None = None,
) -> PedidoCompraResponse:
    """Serializa PedidoCompra incluyendo empresa_nombre / proveedor_nombre.

    `model_validate` en Pydantic v2 no soporta `update=`; usamos
    `model_copy(update=...)` post-validación, que es la API equivalente.
    Si la relación no está cargada (endpoint sin joinedload), `getattr`
    puede disparar lazy-load si la sesión sigue activa; si falla, cae en
    `None` y el frontend muestra fallback "#N".

    `puede_eliminar` lo calcula el caller vía
    `compras_papelera_service._calcular_puede_eliminar_pedidos_batch`
    (opción C — 3 queries fijas sin importar N).

    `saldo_pendiente` lo calcula el caller vía
    `pedidos_service.calcular_saldos_pendientes_batch` (1 query agregada
    sin importar N). Si no se pasa → queda None.

    `tipo_cambio_ponderado` lo calcula el caller vía
    `pedidos_service.calcular_tc_ponderado_pedido_batch` (1 query agregada
    sin importar N). None si el pedido no tiene imps cross-moneda.
    """
    emp = getattr(p, "empresa", None)
    prov = getattr(p, "proveedor", None)
    base = PedidoCompraResponse.model_validate(p)
    factura_flag = factura_cargada if factura_cargada is not None else bool(getattr(p, "factura_cargada", False))
    tiene_numero_flag = (
        tiene_numero_factura if tiene_numero_factura is not None else bool(getattr(p, "tiene_numero_factura", False))
    )
    return base.model_copy(
        update={
            "empresa_nombre": emp.nombre if emp is not None else None,
            "proveedor_nombre": prov.nombre if prov is not None else None,
            "puede_eliminar": puede_eliminar,
            "saldo_pendiente": saldo_pendiente,
            "tipo_cambio_ponderado": tipo_cambio_ponderado,
            "oc_lineas_total": oc_totales[0] if oc_totales else None,
            "oc_unidades_total": oc_totales[1] if oc_totales else None,
            "eje_procesal": pedidos_service.calcular_eje_procesal(
                getattr(p, "tipo", None),
                getattr(p, "estado", None),
                getattr(p, "faltantes_resuelto_en", None),
            ),
            "oc_vinculada": getattr(p, "oc_poh_id", None) is not None or bool(getattr(p, "ocs", None)),
            "ocs": _ocs_payload(p),
            "facturas": _facturas_payload(p, ct_docnumbers=ct_docnumbers),
            "factura_cargada": factura_flag,
            "tiene_numero_factura": tiene_numero_flag,
            "oc_match_status": oc_match_status,
            "arribo_en_curso": bool(arribo_en_curso),
            # F2 — varianza_tc_neta = None → fields stay at schema defaults (False/0).
            # Detail endpoint populates; list endpoints leave as defaults to avoid N+1.
            **(
                {
                    "varianza_tc_neta": varianza_tc_neta,
                    "varianza_tc_pendiente": abs(varianza_tc_neta) > VARIANZA_TC_THRESHOLD_ARS,
                }
                if varianza_tc_neta is not None
                else {}
            ),
        }
    )


def _op_response(
    op: OrdenPago,
    *,
    puede_eliminar: bool = False,
    pedidos_numeros: Optional[list[str]] = None,
    pedidos_sin_imputar: bool = False,
) -> OrdenPagoResponse:
    """Serializa OrdenPago incluyendo empresa_nombre / proveedor_nombre."""
    emp = getattr(op, "empresa", None)
    prov = getattr(op, "proveedor", None)
    base = OrdenPagoResponse.model_validate(op)
    return base.model_copy(
        update={
            "empresa_nombre": emp.nombre if emp is not None else None,
            "proveedor_nombre": prov.nombre if prov is not None else None,
            "puede_eliminar": puede_eliminar,
            "pedidos_numeros": list(pedidos_numeros or []),
            "pedidos_sin_imputar": bool(pedidos_sin_imputar),
        }
    )


def _op_pedidos_info(db: Session, op_id: int) -> pedidos_service.OpPedidosNumeros:
    """Single-OP lookup for pedidos_numeros (+ sin_imputar flag)."""
    return pedidos_service.pedidos_numeros_por_op_batch(db, [op_id]).get(
        op_id,
        pedidos_service.OpPedidosNumeros(numeros=[], sin_imputar=False),
    )


def _op_response_with_pedidos(db: Session, op: OrdenPago, *, puede_eliminar: bool = False) -> OrdenPagoResponse:
    """Serialize OP and fill pedidos_numeros from the shared batch helper."""
    info = _op_pedidos_info(db, op.id)
    return _op_response(
        op,
        puede_eliminar=puede_eliminar,
        pedidos_numeros=info.numeros,
        pedidos_sin_imputar=info.sin_imputar,
    )


def _op_ids_matching_q_factura(db: Session, q_factura: str) -> set[int]:
    """OP ids that reference a factura (items events and/or linked pedidos).

    Latest ``items_registrados`` / ``items_editados`` per OP is filtered in SQL
    (ILIKE on ``item->>'numero_factura'``, optional match on pedido ids in items).
    Imputations to pedidos whose factura matches are included as well.
    """
    term = (q_factura or "").strip()
    if not term:
        return set()

    ped_ids = {
        int(r[0])
        for r in db.execute(
            select(PedidoCompra.id).where(
                or_(
                    _ilike_contains(PedidoCompra.numero_factura, term),
                    exists().where(
                        PedidoFacturaDocumento.pedido_id == PedidoCompra.id,
                        _ilike_contains(PedidoFacturaDocumento.numero, term),
                    ),
                )
            )
        ).all()
    }

    op_ids: set[int] = set()
    if ped_ids:
        op_ids.update(
            int(r[0])
            for r in db.query(Imputacion.origen_id)
            .filter(
                Imputacion.origen_tipo == "orden_pago",
                Imputacion.destino_tipo == "pedido_compra",
                Imputacion.destino_id.in_(ped_ids),
                Imputacion.es_reversal.is_(False),
            )
            .all()
        )

    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    pattern = f"%{escaped}%"

    # DISTINCT ON latest items event per OP + lateral unnest of payload->items.
    # Factura match always; pedido-id match only when we already resolved ped_ids.
    if ped_ids:
        rows = db.execute(
            text(
                """
                WITH latest AS (
                    SELECT DISTINCT ON (entidad_id)
                        entidad_id AS op_id,
                        payload
                    FROM compras_eventos
                    WHERE entidad_tipo = 'orden_pago'
                      AND tipo IN ('items_registrados', 'items_editados')
                    ORDER BY entidad_id, id DESC
                )
                SELECT DISTINCT latest.op_id
                FROM latest
                CROSS JOIN LATERAL jsonb_array_elements(
                    COALESCE(latest.payload->'items', '[]'::jsonb)
                ) AS item
                WHERE item->>'numero_factura' ILIKE :pattern ESCAPE '\\'
                   OR (
                        item->>'tipo' = 'pedido_compra'
                        AND NULLIF(item->>'id', '')::bigint = ANY(:ped_ids)
                   )
                """
            ).bindparams(bindparam("ped_ids", type_=ARRAY(BigInteger))),
            {"pattern": pattern, "ped_ids": sorted(ped_ids)},
        ).all()
    else:
        rows = db.execute(
            text(
                """
                WITH latest AS (
                    SELECT DISTINCT ON (entidad_id)
                        entidad_id AS op_id,
                        payload
                    FROM compras_eventos
                    WHERE entidad_tipo = 'orden_pago'
                      AND tipo IN ('items_registrados', 'items_editados')
                    ORDER BY entidad_id, id DESC
                )
                SELECT DISTINCT latest.op_id
                FROM latest
                CROSS JOIN LATERAL jsonb_array_elements(
                    COALESCE(latest.payload->'items', '[]'::jsonb)
                ) AS item
                WHERE item->>'numero_factura' ILIKE :pattern ESCAPE '\\'
                """
            ),
            {"pattern": pattern},
        ).all()
    op_ids.update(int(r[0]) for r in rows)
    return op_ids


# ==========================================================================
# §9.1 — PEDIDOS
# ==========================================================================


_ESTADOS_DIFERENCIAL: tuple[str, ...] = ("pagado", "pagado_parcial")

# Estados that the Depósito tab works with — the only ones a warehouse-only user
# may list. Mirrors FILTER_TABS in frontend/src/components/compras/TabRecepcionDeposito.jsx.
_ESTADOS_VISIBLES_DEPOSITO: tuple[str, ...] = (
    "pagado",
    "en_cuenta_corriente",
    "recibido",
    "controlado",
    "con_faltantes",
)


@router.get(
    "/pedidos",
    response_model=PedidoCompraPaginated,
    summary="Listar pedidos con filtros y paginación",
)
def listar_pedidos(
    estado: Optional[str] = Query(None, description="Estado del pedido"),
    excluir_estado: Optional[str] = Query(
        None,
        description="Comma-OR estados to exclude. Ignored when estado is set.",
    ),
    tipo: Optional[str] = Query(None, description="tipo mercaderia|servicio (comma-OR)"),
    eje_procesal: Optional[str] = Query(
        None,
        description="Eje procesal comma-OR (recibido,faltantes_con_res,faltantes_sin_res,controlado,por_recibir)",
    ),
    proveedor_id: Optional[int] = Query(None, ge=1),
    empresa_id: Optional[int] = Query(None, ge=1),
    q_proveedor: Optional[str] = Query(None, description="Contains filter on proveedor name"),
    q_numero: Optional[str] = Query(None, description="Contains filter on Pricing P-… / pedido numero"),
    q_factura: Optional[str] = Query(None, description="Contains filter on factura number"),
    q_empresa: Optional[str] = Query(None, description="Contains filter on empresa name"),
    q_oc: Optional[str] = Query(
        None,
        description="Exact ERP OC number (poh_id digits only). Separate from q_numero.",
    ),
    creado_por_id: Optional[int] = Query(None, ge=1, description="Filter by pedido creator user id"),
    q_producto: Optional[str] = Query(
        None,
        description="Contains filter on OC line item_code (EAN) or item_desc (min 2 chars)",
    ),
    desde: Optional[date] = Query(None, description="created_at >= desde"),
    hasta: Optional[date] = Query(None, description="created_at <= hasta"),
    diferencial_cambio_pendiente: Optional[bool] = Query(
        None, description="Filtrar pedidos con diferencia de cambio pendiente (Caso-B, abs > 1 ARS)"
    ),
    pendiente_vinculo_erp: Optional[bool] = Query(
        None,
        description=(
            "Pedidos with at least one cargada constancia whose auto-vínculo "
            "failed (sin_match|ambiguo|sin_mapeo). Not a workflow estado."
        ),
    ),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    # Warehouse users need this listing to find the pedidos they must receive:
    # the Depósito tab is built on top of it. The per-pedido recepción endpoints
    # keep requiring deposito.recibir_mercaderia on their own.
    _user: Usuario = Depends(
        require_algun_permiso(["administracion.ver_ordenes_compra", recepcion_service.PERMISO_RECEPCION])
    ),
) -> PedidoCompraPaginated:
    """
    Lista paginada de pedidos. REQ-PED-001, REQ-FX-002, REQ-FX-003, design §9.1.

    Cuando diferencial_cambio_pendiente=True: two-stage filter (design §4.2).
      Stage 1 — SQL candidate-id query (USD pedidos in pagado/pagado_parcial with >=1
                 Caso-B imputacion). Bounded by the Caso-B subset, not the whole table.
      Stage 2 — calcular_varianza_tc_batch over candidates; keep abs(neta) > threshold.
                 total = len(survivors); paginate the id list, load only the page.
    Correct pagination: total reflects the full filtered set, not the current page.
    """
    # Validate user-typed filters before any early return, so an invalid value is
    # a 422 on every branch (the FX branch used to return 200 empty first).
    _parse_q_oc(q_oc)
    _parse_q_producto(q_producto)
    # Warehouse-only access is scoped to the estados they actually receive.
    # Without this, deposito.recibir_mercaderia would grant read access to the
    # whole purchasing ledger — saldos and FX variance of every pedido.
    solo_deposito = not PermisosService(db).tiene_algun_permiso(_user, ["administracion.ver_ordenes_compra"])
    if solo_deposito:
        estados_pedidos = [e.strip() for e in estado.split(",") if e.strip()] if estado else []
        permitidos = [e for e in estados_pedidos if e in _ESTADOS_VISIBLES_DEPOSITO] or (
            [] if estados_pedidos else list(_ESTADOS_VISIBLES_DEPOSITO)
        )
        if not permitidos:
            return PedidoCompraPaginated(items=[], total=0, page=page, page_size=page_size)
        estado = ",".join(permitidos)
        # Depósito listing never includes servicio (Por recibir / eje tabs).
        tipo = "mercaderia"
        # The FX-variance query is a financial report, not reception data.
        diferencial_cambio_pendiente = None

    if diferencial_cambio_pendiente:
        # ── Two-stage filter (design §4.2 / AD-D2) ──────────────────────────
        # Stage 1: SQL candidate narrowing (cheap, indexed).
        # Intersect with ESTADOS_DIFERENCIAL; ignore explicit `estado` param
        # if it conflicts (design locked: only pagado/pagado_parcial can have FX diff).
        if estado is not None and estado not in _ESTADOS_DIFERENCIAL:
            # Explicit estado outside differential scope → empty result.
            return PedidoCompraPaginated(items=[], total=0, page=page, page_size=page_size)

        candidatos = pedidos_service.listar_pedido_ids_con_caso_b(
            db,
            estados=_ESTADOS_DIFERENCIAL,
            proveedor_id=proveedor_id,
            empresa_id=empresa_id,
            desde=desde,
            hasta=hasta,
        )
        if not candidatos:
            return PedidoCompraPaginated(items=[], total=0, page=page, page_size=page_size)

        # Stage 2: F2 batch over candidates, keep survivors.
        varianza_map = pedidos_service.calcular_varianza_tc_batch(db, candidatos)
        survivors = [pid for pid in candidatos if abs(varianza_map[pid]) > VARIANZA_TC_THRESHOLD_ARS]

        if not survivors:
            return PedidoCompraPaginated(items=[], total=0, page=page, page_size=page_size)

        # Same text/identity filters as the standard list path (FX branch used to ignore them).
        q_condiciones: list[Any] = []
        _apply_q_contains_filters(
            q_condiciones,
            q_proveedor=q_proveedor,
            q_numero=q_numero,
            q_factura=q_factura,
            q_empresa=q_empresa,
            q_oc=q_oc,
            creado_por_id=creado_por_id,
            q_producto=q_producto,
        )
        if q_condiciones:
            kept = set(db.scalars(select(PedidoCompra.id).where(PedidoCompra.id.in_(survivors), *q_condiciones)).all())
            survivors = [pid for pid in survivors if pid in kept]
            if not survivors:
                return PedidoCompraPaginated(items=[], total=0, page=page, page_size=page_size)

        # Stable order matching the default list (created_at desc, id desc).
        # Load created_at for the survivors to sort in memory (one query).
        order_rows = db.execute(
            select(PedidoCompra.id, PedidoCompra.created_at).where(PedidoCompra.id.in_(survivors))
        ).all()
        id_to_created = {int(row[0]): row[1] for row in order_rows}
        survivors.sort(key=lambda pid: (id_to_created.get(pid), pid), reverse=True)

        total = len(survivors)
        offset = (page - 1) * page_size
        page_ids = survivors[offset : offset + page_size]

        if not page_ids:
            return PedidoCompraPaginated(items=[], total=total, page=page, page_size=page_size)

        # Load the page with joinedloads, preserving order.
        page_pedidos_unordered = (
            db.execute(
                select(PedidoCompra)
                .options(
                    joinedload(PedidoCompra.empresa),
                    joinedload(PedidoCompra.proveedor),
                    selectinload(PedidoCompra.ocs),
                    selectinload(PedidoCompra.facturas),
                )
                .where(PedidoCompra.id.in_(page_ids))
            )
            .scalars()
            .unique()
            .all()
        )
        # Restore the sorted order.
        pedido_by_id = {p.id: p for p in page_pedidos_unordered}
        items_page = [pedido_by_id[pid] for pid in page_ids if pid in pedido_by_id]

        puede_map = compras_papelera_service._calcular_puede_eliminar_pedidos_batch(db, items_page)
        saldo_imp_map = pedidos_service.calcular_saldos_pendientes_batch(db, page_ids)
        tc_pond_map = pedidos_service.calcular_tc_ponderado_pedido_batch(db, page_ids)
        # D4 — `PedidoCompraResponse` is one contract: populated on one branch of
        # listar_pedidos and None on the other (selected by an unrelated query
        # param) is the same drift class D2 exists to kill. `solo_deposito` never
        # reaches this branch (checked above), so this is a consistency call.
        oc_totales_map = pedidos_service.calcular_oc_totales_batch(
            db,
            {p.id: (p.oc_comp_id, p.oc_bra_id, p.oc_poh_id) for p in items_page if p.oc_poh_id is not None},
        )
        chips_map = pedidos_service.chips_visibilidad_batch(db, page_ids)
        arribo_curso_ids = recepcion_service.pedidos_con_arribo_en_curso(db, page_ids)
        ct_docs_map = _ct_docnumbers_for_pedidos(db, items_page)

        return PedidoCompraPaginated(
            items=[
                _pedido_response(
                    p,
                    puede_eliminar=puede_map.get(p.id, False),
                    saldo_pendiente=Decimal(p.monto) - saldo_imp_map.get(p.id, Decimal(0)),
                    tipo_cambio_ponderado=tc_pond_map.get(p.id),
                    varianza_tc_neta=varianza_map.get(p.id),
                    oc_totales=oc_totales_map.get(p.id),
                    factura_cargada=chips_map.get(p.id, {}).get("factura_cargada"),
                    tiene_numero_factura=chips_map.get(p.id, {}).get("tiene_numero_factura"),
                    oc_match_status=chips_map.get(p.id, {}).get("oc_match_status"),
                    arribo_en_curso=p.id in arribo_curso_ids and p.estado in recepcion_service.ESTADOS_ARRIBO,
                    ct_docnumbers=ct_docs_map,
                )
                for p in items_page
            ],
            total=total,
            page=page,
            page_size=page_size,
        )

    # ── Standard path (unchanged) ────────────────────────────────────────────
    condiciones = []
    if estado is not None:
        # Soporta uno o varios estados separados por coma (e.g. la pestaña
        # Recepción de depósito pide "pagado,con_faltantes"). Antes comparaba
        # con igualdad exacta y un multi-valor no matcheaba nada.
        estados = [e.strip() for e in estado.split(",") if e.strip()]
        if len(estados) == 1:
            condiciones.append(PedidoCompra.estado == estados[0])
        elif estados:
            condiciones.append(PedidoCompra.estado.in_(estados))
    elif excluir_estado is not None:
        excluidos = [e.strip() for e in excluir_estado.split(",") if e.strip()]
        if excluidos:
            condiciones.append(~PedidoCompra.estado.in_(excluidos))
    pedidos_service.aplicar_filtro_tipo(condiciones, tipo)
    pedidos_service.aplicar_filtro_eje_procesal(condiciones, eje_procesal)
    if proveedor_id is not None:
        condiciones.append(PedidoCompra.proveedor_id == proveedor_id)
    if empresa_id is not None:
        condiciones.append(PedidoCompra.empresa_id == empresa_id)
    if desde is not None:
        condiciones.append(PedidoCompra.created_at >= datetime.combine(desde, datetime.min.time()))
    if hasta is not None:
        condiciones.append(PedidoCompra.created_at <= datetime.combine(hasta, datetime.max.time()))
    _apply_q_contains_filters(
        condiciones,
        q_proveedor=q_proveedor,
        q_numero=q_numero,
        q_factura=q_factura,
        q_empresa=q_empresa,
        q_oc=q_oc,
        creado_por_id=creado_por_id,
        q_producto=q_producto,
    )
    if pendiente_vinculo_erp:
        from app.services.erp_matching_service import AUTO_VINCULO_PENDIENTES  # noqa: PLC0415

        condiciones.append(
            exists().where(
                PedidoFacturaDocumento.pedido_id == PedidoCompra.id,
                PedidoFacturaDocumento.cargada.is_(True),
                PedidoFacturaDocumento.auto_vinculo_estado.in_(sorted(AUTO_VINCULO_PENDIENTES)),
            )
        )

    stmt = select(PedidoCompra).options(
        joinedload(PedidoCompra.empresa),
        joinedload(PedidoCompra.proveedor),
        selectinload(PedidoCompra.ocs),
        selectinload(PedidoCompra.facturas),
    )
    if condiciones:
        stmt = stmt.where(*condiciones)
    stmt = stmt.order_by(PedidoCompra.created_at.desc(), PedidoCompra.id.desc())

    items, total = _paginate(db, stmt, page=page, page_size=page_size)
    puede_map = compras_papelera_service._calcular_puede_eliminar_pedidos_batch(db, items)
    pedido_ids = [p.id for p in items]
    # Item composition is NOT the money trail the solo_deposito branch withholds.
    # It is precisely what a warehouse-only operator needs to tell two pedidos
    # from the same proveedor apart, so it is computed UNCONDITIONALLY. Folding
    # this into the branch below would hide the feature from its own audience.
    oc_totales_map = pedidos_service.calcular_oc_totales_batch(
        db,
        {p.id: (p.oc_comp_id, p.oc_bra_id, p.oc_poh_id) for p in items if p.oc_poh_id is not None},
    )
    chips_map = pedidos_service.chips_visibilidad_batch(db, pedido_ids)
    arribo_curso_ids = recepcion_service.pedidos_con_arribo_en_curso(db, pedido_ids)
    ct_docs_map = _ct_docnumbers_for_pedidos(db, items)
    # These three aggregates feed the accounting fields only, so a warehouse-only
    # listing skips them entirely instead of computing and discarding them.
    if solo_deposito:
        saldo_imp_map: dict[int, Decimal] = {}
        tc_pond_map: dict[int, Decimal] = {}
        varianza_map: dict[int, Decimal] = {}
    else:
        # Saldo pendiente batch (1 query agregada — sin N+1).
        saldo_imp_map = pedidos_service.calcular_saldos_pendientes_batch(db, pedido_ids)
        # TC ponderado batch (1 query agregada — sin N+1, NFR-001).
        tc_pond_map = pedidos_service.calcular_tc_ponderado_pedido_batch(db, pedido_ids)
        # F2 — varianza TC batch (REQ-FX-002): populate varianza fields for all page items.
        varianza_map = pedidos_service.calcular_varianza_tc_batch(db, pedido_ids)
    # Reception work needs numero, proveedor and estado — not the money trail.
    # `monto` stays: it is required by the response schema and is the pedido's
    # own face value, not the derived accounting position.
    return PedidoCompraPaginated(
        items=[
            _pedido_response(
                p,
                puede_eliminar=puede_map.get(p.id, False),
                saldo_pendiente=(None if solo_deposito else Decimal(p.monto) - saldo_imp_map.get(p.id, Decimal(0))),
                tipo_cambio_ponderado=None if solo_deposito else tc_pond_map.get(p.id),
                varianza_tc_neta=None if solo_deposito else varianza_map.get(p.id),
                oc_totales=oc_totales_map.get(p.id),
                factura_cargada=chips_map.get(p.id, {}).get("factura_cargada"),
                tiene_numero_factura=chips_map.get(p.id, {}).get("tiene_numero_factura"),
                oc_match_status=chips_map.get(p.id, {}).get("oc_match_status"),
                arribo_en_curso=p.id in arribo_curso_ids and p.estado in recepcion_service.ESTADOS_ARRIBO,
                ct_docnumbers=ct_docs_map,
            )
            for p in items
        ],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/pedidos/pendientes-pago",
    response_model=list[PedidoCompraResponse],
    summary="Pedidos aprobados o con pago parcial esperando imputación",
)
def listar_pedidos_pendientes_pago(
    proveedor_id: Optional[int] = Query(None, ge=1),
    empresa_id: Optional[int] = Query(None, ge=1),
    moneda: Optional[str] = Query(None, pattern="^(ARS|USD)$"),
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.ver_ordenes_compra")),
) -> list[PedidoCompraResponse]:
    """
    Lista pedidos en estado 'aprobado' o 'pagado_parcial' con saldo pendiente.

    Usado por:
      - Sección "Pedidos aprobados esperando pago" en TabOrdenesPago.
      - Pre-carga desde ModalOrdenPagoNueva (flujo Batch C).

    Cada pedido incluye `saldo_pendiente` = monto - imputaciones efectivas
    (calculado vía `pedidos_service.calcular_saldo_pendiente_pedido`, que
    considera reversals — append-only compliant, design D3).

    Orden: fecha_pago_estimada ASC (NULL al final, urgentes primero),
    luego created_at ASC como desempate estable.

    Filtros:
      - proveedor_id: único proveedor.
      - empresa_id: única empresa.
      - moneda: ARS o USD.

    NOTA: No paginado — se asume N pequeño (pedidos pendientes reales de
    una PyME típicamente < 50). Si crece, agregar paginación.
    """
    stmt = (
        select(PedidoCompra)
        .options(
            joinedload(PedidoCompra.empresa),
            joinedload(PedidoCompra.proveedor),
            selectinload(PedidoCompra.ocs),
            selectinload(PedidoCompra.facturas),
        )
        .where(PedidoCompra.estado.in_(["aprobado", "pagado_parcial"]))
    )
    if proveedor_id is not None:
        stmt = stmt.where(PedidoCompra.proveedor_id == proveedor_id)
    if empresa_id is not None:
        stmt = stmt.where(PedidoCompra.empresa_id == empresa_id)
    if moneda is not None:
        stmt = stmt.where(PedidoCompra.moneda == moneda)
    stmt = stmt.order_by(
        PedidoCompra.fecha_pago_estimada.asc().nulls_last(),
        PedidoCompra.created_at.asc(),
    )

    pedidos = list(db.execute(stmt).scalars().all())

    # Enriquecer con saldo_pendiente. calcular_saldo_pendiente_pedido hace
    # dos SUM queries por pedido (no-reversal + reversal); no hay N+1 de
    # relaciones porque ya las traímos con joinedload, pero sí N queries
    # de agregación. Aceptable para el N pequeño descrito arriba.
    ct_docs_map = _ct_docnumbers_for_pedidos(db, pedidos)
    respuestas: list[PedidoCompraResponse] = []
    for p in pedidos:
        saldo = pedidos_service.calcular_saldo_pendiente_pedido(db, p.id)
        resp = _pedido_response(p, ct_docnumbers=ct_docs_map)
        respuestas.append(resp.model_copy(update={"saldo_pendiente": saldo}))
    return respuestas


@router.get(
    "/pedidos/{pedido_id}",
    response_model=PedidoCompraDetalle,
    summary="Detalle de pedido con eventos e imputaciones",
)
def obtener_pedido(
    pedido_id: int,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.ver_ordenes_compra")),
) -> PedidoCompraDetalle:
    """Detalle completo del pedido. REQ-PED-001, design §9.1."""
    # joinedload para poblar empresa_nombre/proveedor_nombre sin N+1.
    pedido = db.execute(
        select(PedidoCompra)
        .options(
            joinedload(PedidoCompra.empresa),
            joinedload(PedidoCompra.proveedor),
            selectinload(PedidoCompra.ocs),
            selectinload(PedidoCompra.facturas),
            selectinload(PedidoCompra.factura_documentos),
        )
        .where(PedidoCompra.id == pedido_id)
    ).scalar_one_or_none()
    if pedido is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Pedido id={pedido_id} no encontrado.",
        )

    eventos = list(
        db.execute(
            select(CompraEvento)
            .where(
                CompraEvento.entidad_tipo == CompraEvento.ENTIDAD_TIPO_PEDIDO,
                CompraEvento.entidad_id == pedido.id,
            )
            .order_by(CompraEvento.created_at.desc(), CompraEvento.id.desc())
        )
        .scalars()
        .all()
    )

    imputaciones = list(
        db.execute(
            select(Imputacion)
            .where(
                Imputacion.destino_tipo == "pedido_compra",
                Imputacion.destino_id == pedido.id,
            )
            .order_by(Imputacion.created_at.asc(), Imputacion.id.asc())
        )
        .scalars()
        .all()
    )

    emp = getattr(pedido, "empresa", None)
    prov = getattr(pedido, "proveedor", None)
    saldo = pedidos_service.calcular_saldo_pendiente_pedido(db, pedido.id)
    tc_ponderado = pedidos_service.calcular_tc_ponderado_pedido(db, pedido.id)
    # F2 — compute TC variance for the detail view only (no N+1 in listings).
    varianza_tc = pedidos_service.calcular_varianza_tc(db, pedido)
    chips = pedidos_service.chips_visibilidad_batch(db, [pedido.id]).get(pedido.id, {})
    detalle = PedidoCompraDetalle.model_validate(pedido)
    detalle = detalle.model_copy(
        update={
            "empresa_nombre": emp.nombre if emp is not None else None,
            "proveedor_nombre": prov.nombre if prov is not None else None,
            "saldo_pendiente": saldo,
            "tipo_cambio_ponderado": tc_ponderado,
            "varianza_tc_neta": varianza_tc,
            "varianza_tc_pendiente": abs(varianza_tc) > VARIANZA_TC_THRESHOLD_ARS,
            "eje_procesal": pedidos_service.calcular_eje_procesal(
                getattr(pedido, "tipo", None),
                getattr(pedido, "estado", None),
                getattr(pedido, "faltantes_resuelto_en", None),
            ),
            "oc_vinculada": getattr(pedido, "oc_poh_id", None) is not None or bool(getattr(pedido, "ocs", None)),
            "factura_cargada": bool(chips.get("factura_cargada")),
            "tiene_numero_factura": bool(chips.get("tiene_numero_factura")),
            "oc_match_status": chips.get("oc_match_status"),
            "arribo_en_curso": (
                pedido.id in recepcion_service.pedidos_con_arribo_en_curso(db, [pedido.id])
                and pedido.estado in recepcion_service.ESTADOS_ARRIBO
            ),
            "factura_documentos": [
                PedidoFacturaDocumentoResponse.model_validate(row)
                for row in pedidos_service.listar_factura_documentos(db, pedido.id)
            ],
        }
    )
    detalle.eventos = [CompraEventoResponse.model_validate(e) for e in eventos]
    detalle.imputaciones = _enriquecer_imputaciones(db, list(imputaciones))
    # Only who can cancel, reject or delete it: its sell in is commercial data the order's readers do not get.
    if PermisosService(db).tiene_algun_permiso(user, SELL_IN_PERMISOS):
        en_correccion = bool(paused(db, [pedido.id]))
        try:
            sell_ins = (
                order_sell_ins.preview(db, pedido, user.id)
                if en_correccion
                else order_sell_ins.to_review(db, pedido.id)
            )
        except Exception as exc:
            db.rollback()
            if es_deadlock(exc):
                raise HTTPException(status_code=409, detail=SELL_IN_OCUPADO) from exc
            raise
        if en_correccion:
            detalle.sell_ins_read = order_sell_ins.fingerprint(sell_ins)
        detalle.sell_ins = [OrderSellInOut.model_validate(s) for s in sell_ins]
    return detalle


@router.post(
    "/pedidos",
    response_model=PedidoCompraResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Crear pedido en estado borrador",
)
def crear_pedido(
    data: PedidoCompraCreate,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> PedidoCompraResponse:
    """Crea un pedido en estado `borrador`. REQ-PED-001."""
    try:
        pedido = pedidos_service.crear_pedido(
            db,
            empresa_id=data.empresa_id,
            proveedor_id=data.proveedor_id,
            moneda=data.moneda,  # type: ignore[arg-type]
            monto=data.monto,
            creado_por_id=user.id,
            tipo_cambio=data.tipo_cambio,
            fecha_pago_texto=data.fecha_pago_texto,
            fecha_pago_estimada=data.fecha_pago_estimada,
            requiere_envio=data.requiere_envio,
            numero_factura=data.numero_factura,
            facturas_documento=data.facturas_documento,
            pedidos_documento=data.pedidos_documento,
            tipo=data.tipo,
            responsable_id=data.responsable_id,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        logger.exception("crear_pedido falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al crear el pedido.") from exc

    _commit_or_rollback(db, operacion="crear_pedido")
    db.refresh(pedido)
    return _pedido_response(pedido)


@router.patch(
    "/pedidos/{pedido_id}",
    response_model=PedidoCompraResponse,
    summary="Editar pedido (PATCH — mismas reglas que PUT; tipo post-create solo admin)",
)
@router.put(
    "/pedidos/{pedido_id}",
    response_model=PedidoCompraResponse,
    summary="Editar pedido (borrador=campos de setup; aprobado/pagado*=factura, fecha pago estimada, observaciones)",
)
def editar_pedido(
    pedido_id: int,
    data: PedidoCompraUpdate,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> PedidoCompraResponse:
    """Edita un pedido aplicando reglas por estado. REQ-PED-006.

    After create, `tipo` is admin-only (D-PERMS). `responsable_id` is
    editable by the creator or an admin.
    """
    campos = data.model_dump(exclude_unset=True, exclude_none=True)
    try:
        pedido = pedidos_service.editar_pedido(
            db,
            pedido_id=pedido_id,
            user_id=user.id,
            actor=user,
            **campos,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=SELL_IN_OCUPADO) from exc
        logger.exception("editar_pedido falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al editar el pedido.") from exc

    _commit_or_rollback(db, operacion="editar_pedido")
    db.refresh(pedido)
    return _pedido_response(pedido)


@router.post(
    "/pedidos/{pedido_id}/factura-documentos",
    response_model=PedidoFacturaDocumentoResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Cargar una factura documental (fila normalizada, option A)",
)
def agregar_factura_documento(
    pedido_id: int,
    data: PedidoFacturaDocumentoCreate,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> PedidoFacturaDocumentoResponse:
    """Add a nonempty invoice number as constancia. Does not mark cargada or notify."""
    try:
        row = pedidos_service.agregar_factura_documento(
            db,
            pedido_id=pedido_id,
            numero=data.numero,
            user_id=user.id,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        logger.exception("agregar_factura_documento falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al cargar la factura.") from exc

    _commit_or_rollback(db, operacion="agregar_factura_documento")
    db.refresh(row)
    return PedidoFacturaDocumentoResponse.model_validate(row)


@router.delete(
    "/pedidos/{pedido_id}/factura-documentos/{row_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Deshacer carga de factura (ventana de 5 minutos)",
)
def deshacer_factura_documento(
    pedido_id: int,
    row_id: int,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> None:
    """Undo a just-added factura row. After 5 minutes → 409. Retracts factura alerts."""
    try:
        pedidos_service.deshacer_factura_documento(
            db,
            pedido_id=pedido_id,
            row_id=row_id,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        logger.exception("deshacer_factura_documento falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al deshacer la factura.") from exc

    _commit_or_rollback(db, operacion="deshacer_factura_documento")


@router.patch(
    "/pedidos/{pedido_id}/factura-documentos/{row_id}",
    response_model=PedidoFacturaDocumentoResponse,
    summary="Marcar o desmarcar factura cargada en ERP",
)
def marcar_factura_documento_cargada(
    pedido_id: int,
    row_id: int,
    data: PedidoFacturaDocumentoCargadaUpdate,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> PedidoFacturaDocumentoResponse:
    """Toggle the Administración ERP check. Starts or cancels the 5-min pending alert."""
    try:
        row = pedidos_service.marcar_factura_cargada(
            db,
            pedido_id=pedido_id,
            row_id=row_id,
            cargada=data.cargada,
            user_id=user.id,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        logger.exception("marcar_factura_documento_cargada falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al marcar la factura.") from exc

    _commit_or_rollback(db, operacion="marcar_factura_documento_cargada")
    db.refresh(row)
    return PedidoFacturaDocumentoResponse.model_validate(row)


# ──────────────────────────────────────────────────────────────────────────
# Pedidos — transiciones (design §6 + §9.1)
# ──────────────────────────────────────────────────────────────────────────


def _transicionar_y_commit(
    db: Session,
    *,
    pedido_id: int,
    accion: str,
    user_id: int,
    operacion: str,
    motivo: Optional[str] = None,
    fecha_pago_estimada: Optional[date] = None,
    sell_ins_read: Optional[str] = None,
) -> PedidoCompra:
    """Wrapper común para transiciones: delega al service + commit/rollback."""
    try:
        pedido = pedidos_service.transicionar(
            db,
            pedido_id=pedido_id,
            accion=accion,
            user_id=user_id,
            motivo=motivo,
            fecha_pago_estimada=fecha_pago_estimada,
            sell_ins_read=sell_ins_read,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=SELL_IN_OCUPADO) from exc
        logger.exception("%s falló: %s", operacion, exc)
        raise HTTPException(status_code=500, detail=f"Error en transición {accion}.") from exc

    _commit_or_rollback(db, operacion=operacion)
    db.refresh(pedido)
    return pedido


@router.post(
    "/pedidos/{pedido_id}/enviar-aprobacion",
    response_model=PedidoCompraResponse,
    summary="Enviar pedido a aprobación (borrador → pendiente_aprobacion)",
)
def enviar_pedido_a_aprobacion(
    pedido_id: int,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> PedidoCompraResponse:
    """Transición borrador → pendiente_aprobacion. REQ-PED-002."""
    pedido = _transicionar_y_commit(
        db,
        pedido_id=pedido_id,
        accion="enviar_aprobacion",
        user_id=user.id,
        operacion="enviar_aprobacion",
    )
    return _pedido_response(pedido)


@router.post(
    "/pedidos/{pedido_id}/aprobar",
    response_model=PedidoCompraResponse,
    summary="Aprobar pedido (crítico: registra DEBE en CC proveedor)",
)
def aprobar_pedido(
    pedido_id: int,
    payload: dict[str, Any] = Body(default_factory=dict),
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.aprobar_ordenes_compra")),
) -> PedidoCompraResponse:
    """Aprobación de pedido — permiso crítico. REQ-PED-003.

    Un pedido que se devolvió para corregir manda `sell_ins_read` del detalle que se leyó: si lo que pasaría con su
    sell in ya no es eso, o falta, responde 409 y no aprueba.
    """
    fecha_pago_estimada = _parse_optional_iso_date(
        (payload or {}).get("fecha_pago_estimada"),
        field="fecha_pago_estimada",
    )

    pedido = _transicionar_y_commit(
        db,
        pedido_id=pedido_id,
        accion="aprobar",
        user_id=user.id,
        operacion="aprobar_pedido",
        fecha_pago_estimada=fecha_pago_estimada,
        sell_ins_read=(payload or {}).get("sell_ins_read"),
    )
    return _pedido_response(pedido)


@router.post(
    "/pedidos/{pedido_id}/rechazar",
    response_model=PedidoCompraResponse,
    summary="Rechazar pedido (accion: devolver_a_borrador | cancelar_definitivo)",
)
def rechazar_pedido(
    pedido_id: int,
    payload: dict[str, Any] = Body(...),
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.aprobar_ordenes_compra")),
) -> PedidoCompraResponse:
    """Rechazo desde pendiente_aprobacion. Body: {accion, motivo}.

    - `accion='devolver_a_borrador'` → `rechazar_devolver` (vuelve a borrador).
    - `accion='cancelar_definitivo'` → `rechazar_cancelar` (pasa a cancelado).
    """
    accion_raw = (payload or {}).get("accion")
    motivo = (payload or {}).get("motivo")

    if accion_raw not in {"devolver_a_borrador", "cancelar_definitivo"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=("Campo 'accion' requerido. Valores válidos: 'devolver_a_borrador' | 'cancelar_definitivo'."),
        )
    if not motivo or not str(motivo).strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Campo 'motivo' requerido (texto no vacío).",
        )

    accion_interna = "rechazar_devolver" if accion_raw == "devolver_a_borrador" else "rechazar_cancelar"

    pedido = _transicionar_y_commit(
        db,
        pedido_id=pedido_id,
        accion=accion_interna,
        user_id=user.id,
        operacion="rechazar_pedido",
        motivo=str(motivo),
    )
    return _pedido_response(pedido)


@router.post(
    "/pedidos/{pedido_id}/reabrir",
    response_model=PedidoCompraResponse,
    summary="Reabrir pedido rechazado (rechazado → borrador)",
)
def reabrir_pedido(
    pedido_id: int,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> PedidoCompraResponse:
    """Transición rechazado → borrador."""
    pedido = _transicionar_y_commit(
        db,
        pedido_id=pedido_id,
        accion="reabrir",
        user_id=user.id,
        operacion="reabrir_pedido",
    )
    return _pedido_response(pedido)


@router.post(
    "/pedidos/{pedido_id}/cancelar",
    response_model=PedidoCompraResponse,
    summary="Cancelar pedido (borrador → cancelado o aprobado → cancelado_aprobado)",
)
def cancelar_pedido(
    pedido_id: int,
    payload: dict[str, Any] = Body(default_factory=dict),
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> PedidoCompraResponse:
    """Cancelación — la acción concreta depende del estado actual del pedido."""
    motivo = (payload or {}).get("motivo")
    # Elegir la acción correcta según el estado actual (borrador vs aprobado)
    pedido = _obtener_pedido_o_404(db, pedido_id)
    if pedido.estado == "aprobado":
        accion = "cancelar_aprobado"
        if not motivo or not str(motivo).strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Campo 'motivo' requerido al cancelar un pedido aprobado.",
            )
    else:
        accion = "cancelar"

    pedido = _transicionar_y_commit(
        db,
        pedido_id=pedido_id,
        accion=accion,
        user_id=user.id,
        operacion="cancelar_pedido",
        motivo=str(motivo) if motivo else None,
    )
    return _pedido_response(pedido)


@router.post(
    "/pedidos/{pedido_id}/cuenta-corriente",
    response_model=PedidoCompraResponse,
    summary="Marcar pedido como 'cuenta corriente' (aprobado → en_cuenta_corriente)",
)
def marcar_cuenta_corriente_endpoint(
    pedido_id: int,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> PedidoCompraResponse:
    """Crea una OP `pendiente` por el saldo total y transiciona el pedido a
    `en_cuenta_corriente`, habilitándolo para recepción/depósito antes de
    liquidar el pago.

    Restringido a pedidos en estado `aprobado`.
    Permiso requerido: `administracion.gestionar_ordenes_compra`.
    """
    try:
        pedido = pedidos_service.marcar_cuenta_corriente(db, pedido_id=pedido_id, user_id=user.id)
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=SELL_IN_OCUPADO) from exc
        logger.exception("marcar_cuenta_corriente falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al marcar 'cuenta corriente'.") from exc
    _commit_or_rollback(db, operacion="marcar_cuenta_corriente")
    db.refresh(pedido)
    return _pedido_response(pedido)


@router.post(
    "/pedidos/{pedido_id}/cuenta-corriente/revertir",
    response_model=PedidoCompraResponse,
    summary="Revertir 'cuenta corriente' (en_cuenta_corriente → aprobado)",
)
def revertir_cuenta_corriente_endpoint(
    pedido_id: int,
    payload: dict[str, Any] = Body(default_factory=dict),
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> PedidoCompraResponse:
    """Cancela la OP de cuenta corriente (aún `pendiente`) y restaura el
    pedido a `aprobado`.

    Fail-closed: rechazado si la OP ya fue pagada o si el pedido ya tiene
    mercadería recibida (`PedidoCompraIngreso`).
    Permiso requerido: `administracion.gestionar_ordenes_compra`.
    """
    motivo = (payload or {}).get("motivo")
    if not motivo or not str(motivo).strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Campo 'motivo' requerido al revertir 'cuenta corriente'.",
        )
    try:
        pedido = pedidos_service.revertir_cuenta_corriente(db, pedido_id=pedido_id, motivo=str(motivo), user_id=user.id)
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=SELL_IN_OCUPADO) from exc
        logger.exception("revertir_cuenta_corriente falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al revertir 'cuenta corriente'.") from exc
    _commit_or_rollback(db, operacion="revertir_cuenta_corriente")
    db.refresh(pedido)
    return _pedido_response(pedido)


@router.post(
    "/pedidos/{pedido_id}/corregir",
    response_model=PedidoCompraResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Corregir pedido aprobado/pagado creando un clon (feature D)",
)
def corregir_pedido_endpoint(
    pedido_id: int,
    body: CorreccionPedidoRequest,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> PedidoCompraResponse:
    """Crea un clon del pedido aplicando los `cambios` del body y cancela el
    original. Clonación append-only bidireccional (feature D).

    El clon nace en:
      - `aprobado` si los cambios son cosméticos (factura, fechas, envío,
        observaciones) → transferencia inmediata de imputaciones.
      - `pendiente_aprobacion` si cambia `monto` → imputaciones quedan
        congeladas en el original hasta que se apruebe el clon (opción Z).
        Nota F5: `tipo_cambio` ya no es un campo corregible vía esta ruta
        (usar PUT /pedidos/{id}/tipo-cambio para ajustes de TC con auditoría CC).

    La moneda es inmutable al corregir. Para cambiarla hay que cancelar y
    crear un pedido nuevo.

    Permisos: `administracion.gestionar_ordenes_compra` (quien puede
    gestionar pedidos puede corregirlos).
    """
    cambios = body.model_dump(
        exclude_unset=True,
        exclude={"motivo_correccion"},
    )
    try:
        clon = pedidos_service.corregir_pedido(
            db,
            pedido_original_id=pedido_id,
            cambios=cambios,
            motivo_correccion=body.motivo_correccion,
            user_id=user.id,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=SELL_IN_OCUPADO) from exc
        logger.exception("corregir_pedido falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al corregir el pedido.") from exc
    _commit_or_rollback(db, operacion="corregir_pedido")
    db.refresh(clon)
    return _pedido_response(clon)


@router.post(
    "/pedidos/{pedido_id}/resolver-varianza-tc",
    response_model=NotaCreditoLocalResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Resolver varianza de TC creando y aplicando una ND o NC (F2)",
)
def resolver_varianza_tc_endpoint(
    pedido_id: int,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> NotaCreditoLocalResponse:
    """Resolver varianza de tipo de cambio para un pedido USD con pagos Caso-B.

    Cuando TC efectivo > TC original → crea y aplica una Nota de Débito (ND).
    Cuando TC efectivo < TC original → crea y aplica una Nota de Crédito (NC).
    Si abs(varianza) <= 1.00 ARS → 409 Conflict (mismo umbral que varianza_tc_pendiente).

    La ND/NC generada se crea, envía a aprobación y aprueba automáticamente
    (es un comprobante derivado del sistema, no ingresado manualmente).

    Requiere permiso `administracion.gestionar_ordenes_compra`.
    """
    try:
        nc_id = ncs_locales_service.resolver_varianza_tc(db, pedido_id=pedido_id, user_id=user.id)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=SELL_IN_OCUPADO) from exc
        logger.exception("resolver_varianza_tc falló para pedido_id=%s: %s", pedido_id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al resolver la varianza TC. Reintentá o contactá soporte.",
        ) from exc
    _commit_or_rollback(db, operacion="resolver_varianza_tc")
    nc = db.get(NotaCreditoLocal, nc_id)
    return _nc_local_response(nc)


# ──────────────────────────────────────────────────────────────────────────
# F5 — Manual TC override on the pedido
# ──────────────────────────────────────────────────────────────────────────


@router.put(
    "/pedidos/{pedido_id}/tipo-cambio",
    response_model=PedidoCompraResponse,
    status_code=status.HTTP_200_OK,
    summary="Establecer o limpiar override manual de TC en un pedido (F5)",
)
def actualizar_tipo_cambio_manual_endpoint(
    pedido_id: int,
    data: PedidoTipoCambioUpdate,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.ajustar_cc_proveedor_manual")),
) -> PedidoCompraResponse:
    """Aplica un override manual de tipo de cambio a un pedido USD.

    - `tipo_cambio` no-nulo → fija el TC manual (autoritativo, AD-2).
      Emite un movimiento CC de ajuste append-only por la diferencia ARS.
    - `tipo_cambio: null` → limpia el override; el TC efectivo vuelve a
      derivarse del promedio ponderado Caso-A o de tipo_cambio_original.

    No cancela ni clona el pedido (in-place, AD-9).
    Requiere permiso `administracion.ajustar_cc_proveedor_manual`.
    """
    try:
        pedidos_service.actualizar_tipo_cambio_manual(
            db,
            pedido_id=pedido_id,
            tipo_cambio=data.tipo_cambio,
            motivo=data.motivo,
            user_id=user.id,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=SELL_IN_OCUPADO) from exc
        logger.exception("actualizar_tipo_cambio_manual falló para pedido_id=%s: %s", pedido_id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al actualizar el tipo de cambio. Reintentá o contactá soporte.",
        ) from exc

    _commit_or_rollback(db, operacion="actualizar_tipo_cambio_manual")
    pedido = db.get(PedidoCompra, pedido_id)
    varianza = pedidos_service.calcular_varianza_tc(db, pedido)
    return _pedido_response(pedido, varianza_tc_neta=varianza)


# ──────────────────────────────────────────────────────────────────────────
# Pedidos — etiqueta de retiro + eventos
# ──────────────────────────────────────────────────────────────────────────


def _despachar_retiro_response(
    db: Session,
    *,
    pedido_id: int,
    payload: dict[str, Any],
    user_id: int,
    operacion: str,
) -> dict[str, Any]:
    """Shared helper: call generar_etiqueta_retiro and return the compact dict.

    Used by both generar_etiqueta_envio (administracion.gestionar_ordenes_compra)
    and despachar_retiro (deposito.despachar_retiro) so business logic lives in
    one place while each endpoint keeps its own permission gate.
    """
    proveedor_direccion_id = (payload or {}).get("proveedor_direccion_id")
    if proveedor_direccion_id is not None and not isinstance(proveedor_direccion_id, int):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="proveedor_direccion_id debe ser entero.",
        )

    try:
        etiqueta: EtiquetaEnvio = etiqueta_retiro_service.generar_etiqueta_retiro(
            db,
            pedido_id=pedido_id,
            proveedor_direccion_id=proveedor_direccion_id,
            user_id=user_id,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        logger.exception("%s falló: %s", operacion, exc)
        raise HTTPException(status_code=500, detail="Error al generar la etiqueta.") from exc

    _commit_or_rollback(db, operacion=operacion)

    # No hay schema Pydantic en el proyecto para EtiquetaEnvio, se responde
    # con un dict compacto — el frontend F6 consumirá estos campos.
    return {
        "id": etiqueta.id,
        "shipping_id": etiqueta.shipping_id,
        "tipo_envio": etiqueta.tipo_envio,
        "pedido_compra_id": etiqueta.pedido_compra_id,
        "proveedor_id": etiqueta.proveedor_id,
        "proveedor_direccion_id": etiqueta.proveedor_direccion_id,
        "fecha_envio": etiqueta.fecha_envio.isoformat() if etiqueta.fecha_envio else None,
        "manual_receiver_name": etiqueta.manual_receiver_name,
        "manual_street_name": etiqueta.manual_street_name,
        "manual_zip_code": etiqueta.manual_zip_code,
        "manual_city_name": etiqueta.manual_city_name,
        "manual_phone": etiqueta.manual_phone,
    }


@router.post(
    "/pedidos/{pedido_id}/generar-etiqueta-envio",
    response_model=DespacharRetiroResponse,
    summary="Generar etiqueta de retiro para un pedido (requiere_envio=True)",
)
def generar_etiqueta_envio(
    pedido_id: int,
    payload: dict[str, Any] = Body(default_factory=dict),
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> DespacharRetiroResponse:
    """Genera `etiquetas_envio` tipo=retiro_proveedor. REQ-LOG-002, design §9.1."""
    return DespacharRetiroResponse.model_validate(
        _despachar_retiro_response(
            db, pedido_id=pedido_id, payload=payload, user_id=user.id, operacion="generar_etiqueta_envio"
        )
    )


@router.post(
    "/pedidos/{pedido_id}/recepcion/despachar-retiro",
    response_model=DespacharRetiroResponse,
    summary="Despachar retiro de proveedor desde depósito (requiere_envio=True)",
)
def despachar_retiro(
    pedido_id: int,
    payload: dict[str, Any] = Body(default_factory=dict),
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("deposito.despachar_retiro")),
) -> DespacharRetiroResponse:
    """Genera `etiquetas_envio` tipo=retiro_proveedor desde el flujo de depósito.

    REQ-LOG-002, design §9.1. Gated by deposito.despachar_retiro — allows
    warehouse operators to dispatch supplier pickups from the reception tab
    without requiring administracion.gestionar_ordenes_compra.
    """
    return DespacharRetiroResponse.model_validate(
        _despachar_retiro_response(
            db, pedido_id=pedido_id, payload=payload, user_id=user.id, operacion="despachar_retiro"
        )
    )


@router.get(
    "/pedidos/{pedido_id}/eventos",
    response_model=list[CompraEventoResponse],
    summary="Listar eventos de auditoría del pedido",
)
def listar_eventos_pedido(
    pedido_id: int,
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.ver_ordenes_compra")),
) -> list[CompraEventoResponse]:
    """Eventos append-only del pedido. REQ-PED-004, design §9.1."""
    _obtener_pedido_o_404(db, pedido_id)

    eventos = list(
        db.execute(
            select(CompraEvento)
            .where(
                CompraEvento.entidad_tipo == CompraEvento.ENTIDAD_TIPO_PEDIDO,
                CompraEvento.entidad_id == pedido_id,
            )
            .order_by(CompraEvento.created_at.desc(), CompraEvento.id.desc())
        )
        .scalars()
        .all()
    )
    return [CompraEventoResponse.model_validate(e) for e in eventos]


@router.get(
    "/pedidos/{pedido_id}/documentos-erp-imputados",
    response_model=list[DocumentoERPImputado],
    summary="Lista de documentos (facturas ERP, NCs) imputados al pedido",
)
def listar_documentos_erp_imputados(
    pedido_id: int,
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.ver_ordenes_compra")),
) -> list[DocumentoERPImputado]:
    """Lista los documentos ERP/locales imputados al pedido (sub-batch 3.1).

    Fuente de verdad: tabla `imputaciones`. Filtra por
    `destino_tipo='pedido_compra' AND destino_id=pedido_id AND es_reversal=False`.

    Enriquece con datos del documento origen:
      - `origen_tipo='orden_pago'` → numero de OP + fecha pago + estado.
      - `origen_tipo='nota_credito_local'` → numero NC + fecha emisión + estado.
      - `origen_tipo='factura_erp'` o si hay ct_transaction en el origen
        → ct_docnumber + ct_date + ct_total.
    """
    from app.models.commercial_transaction import CommercialTransaction  # noqa: PLC0415

    _obtener_pedido_o_404(db, pedido_id)

    # Imputaciones vivas al pedido.
    imps = list(
        db.execute(
            select(Imputacion)
            .where(
                Imputacion.destino_tipo == "pedido_compra",
                Imputacion.destino_id == pedido_id,
                Imputacion.es_reversal.is_(False),
            )
            .order_by(Imputacion.created_at.asc(), Imputacion.id.asc())
        )
        .scalars()
        .all()
    )

    # Resolver en batch por tipo de origen para evitar N+1.
    op_ids = {int(i.origen_id) for i in imps if i.origen_tipo == "orden_pago"}
    nc_ids = {int(i.origen_id) for i in imps if i.origen_tipo == "nota_credito_local"}
    ct_ids: set[int] = set()
    for imp in imps:
        if imp.origen_tipo in ("factura_erp", "nota_credito_erp") and imp.origen_id is not None:
            ct_ids.add(int(imp.origen_id))

    ops_map: dict[int, OrdenPago] = {}
    if op_ids:
        for row in db.execute(select(OrdenPago).where(OrdenPago.id.in_(op_ids))).scalars().all():
            ops_map[int(row.id)] = row

    ncs_map: dict[int, NotaCreditoLocal] = {}
    if nc_ids:
        for row in db.execute(select(NotaCreditoLocal).where(NotaCreditoLocal.id.in_(nc_ids))).scalars().all():
            ncs_map[int(row.id)] = row

    cts_map: dict[int, CommercialTransaction] = {}
    if ct_ids:
        try:
            for row in (
                db.execute(select(CommercialTransaction).where(CommercialTransaction.ct_transaction.in_(ct_ids)))
                .scalars()
                .all()
            ):
                cts_map[int(row.ct_transaction)] = row
        except Exception as exc:  # noqa: BLE001
            # Tabla ERP puede no existir en tests: degradamos gracefully.
            logger.debug("listar_documentos_erp_imputados: query ERP falló: %s", exc)

    resultado: list[DocumentoERPImputado] = []
    for imp in imps:
        numero: Optional[str] = None
        fecha: Optional[datetime] = None
        estado: Optional[str] = None
        descripcion: Optional[str] = None
        origen_id_int = int(imp.origen_id) if imp.origen_id is not None else 0

        if imp.origen_tipo == "orden_pago":
            op = ops_map.get(origen_id_int)
            if op is not None:
                numero = op.numero
                if op.fecha_pago_real:
                    fecha = datetime.combine(op.fecha_pago_real, datetime.min.time())
                estado = op.estado
                descripcion = f"OP {op.numero}"
        elif imp.origen_tipo == "nota_credito_local":
            nc = ncs_map.get(origen_id_int)
            if nc is not None:
                numero = nc.numero
                if nc.fecha_emision:
                    fecha = datetime.combine(nc.fecha_emision, datetime.min.time())
                estado = nc.estado
                descripcion = f"NC local {nc.numero}"
        elif imp.origen_tipo in ("factura_erp", "nota_credito_erp"):
            ct = cts_map.get(origen_id_int)
            if ct is not None:
                numero = ct.ct_docNumber
                fecha = ct.ct_date
                descripcion = (
                    f"Factura ERP {ct.ct_docNumber}"
                    if imp.origen_tipo == "factura_erp"
                    else f"NC ERP {ct.ct_docNumber}"
                )
            else:
                numero = f"#{origen_id_int}"
                descripcion = f"{imp.origen_tipo} id={origen_id_int}"

        resultado.append(
            DocumentoERPImputado(
                origen_tipo=imp.origen_tipo,
                origen_id=origen_id_int,
                numero=numero,
                fecha=fecha,
                monto_imputado=Decimal(imp.monto_imputado),
                moneda_imputada=str(imp.moneda_imputada),
                estado=estado,
                descripcion=descripcion,
            )
        )

    return resultado


# ==========================================================================
# §9.2 — ÓRDENES DE PAGO
# ==========================================================================


@router.get(
    "/ordenes-pago",
    response_model=OrdenPagoPaginated,
    summary="Listar órdenes de pago con filtros y paginación",
)
def listar_ordenes_pago(
    estado: Optional[str] = Query(None),
    proveedor_id: Optional[int] = Query(None, ge=1),
    empresa_id: Optional[int] = Query(None, ge=1),
    desde: Optional[date] = Query(None),
    hasta: Optional[date] = Query(None),
    q_factura: Optional[str] = Query(None, description="Contains filter on factura in OP items / linked pedidos"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.ver_ordenes_compra")),
) -> OrdenPagoPaginated:
    """Listado paginado de OPs. REQ-OP-001."""
    condiciones = []
    if estado is not None:
        condiciones.append(OrdenPago.estado == estado)
    if proveedor_id is not None:
        condiciones.append(OrdenPago.proveedor_id == proveedor_id)
    if empresa_id is not None:
        condiciones.append(OrdenPago.empresa_id == empresa_id)
    if desde is not None:
        condiciones.append(OrdenPago.created_at >= datetime.combine(desde, datetime.min.time()))
    if hasta is not None:
        condiciones.append(OrdenPago.created_at <= datetime.combine(hasta, datetime.max.time()))
    if q_factura and q_factura.strip():
        matching_op_ids = _op_ids_matching_q_factura(db, q_factura)
        # Empty set → no rows (do not drop the filter).
        condiciones.append(OrdenPago.id.in_(matching_op_ids or [-1]))

    stmt = select(OrdenPago).options(
        joinedload(OrdenPago.empresa),
        joinedload(OrdenPago.proveedor),
    )
    if condiciones:
        stmt = stmt.where(*condiciones)
    stmt = stmt.order_by(OrdenPago.created_at.desc(), OrdenPago.id.desc())

    items, total = _paginate(db, stmt, page=page, page_size=page_size)
    puede_map = compras_papelera_service._calcular_puede_eliminar_ops_batch(db, items)
    numeros_map = pedidos_service.pedidos_numeros_por_op_batch(db, [op.id for op in items])
    empty_info = pedidos_service.OpPedidosNumeros(numeros=[], sin_imputar=False)
    return OrdenPagoPaginated(
        items=[
            _op_response(
                op,
                puede_eliminar=puede_map.get(op.id, False),
                pedidos_numeros=numeros_map.get(op.id, empty_info).numeros,
                pedidos_sin_imputar=numeros_map.get(op.id, empty_info).sin_imputar,
            )
            for op in items
        ],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/ordenes-pago/{op_id}",
    response_model=OrdenPagoDetalle,
    summary="Detalle de OP con imputaciones y eventos",
)
def obtener_orden_pago(
    op_id: int,
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.ver_ordenes_compra")),
) -> OrdenPagoDetalle:
    """Detalle completo de una OP.

    Incluye: datos base + nombres derivados + imputaciones + eventos y,
    si la OP está pagada, un `caja_movimiento_resumen` con caja+monto+fecha
    para que tesorería vea el pago sin otro round-trip.
    """
    # joinedload para poblar empresa_nombre/proveedor_nombre + caja_movimiento.caja
    # + banco (cuando la OP fue pagada con banco) sin N+1. Cada joinedload es
    # no-op cuando la FK correspondiente es NULL.
    op = db.execute(
        select(OrdenPago)
        .options(
            joinedload(OrdenPago.empresa),
            joinedload(OrdenPago.proveedor),
            joinedload(OrdenPago.caja_movimiento).joinedload(CajaMovimiento.caja),
            joinedload(OrdenPago.banco),
        )
        .where(OrdenPago.id == op_id)
    ).scalar_one_or_none()
    if op is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"OrdenPago id={op_id} no encontrada.",
        )

    imputaciones = list(
        db.execute(
            select(Imputacion)
            .where(
                Imputacion.origen_tipo == "orden_pago",
                Imputacion.origen_id == op.id,
            )
            .order_by(Imputacion.created_at.asc(), Imputacion.id.asc())
        )
        .scalars()
        .all()
    )
    eventos = list(
        db.execute(
            select(CompraEvento)
            .where(
                CompraEvento.entidad_tipo == CompraEvento.ENTIDAD_TIPO_ORDEN_PAGO,
                CompraEvento.entidad_id == op.id,
            )
            .order_by(CompraEvento.created_at.desc(), CompraEvento.id.desc())
        )
        .scalars()
        .all()
    )

    emp = getattr(op, "empresa", None)
    prov = getattr(op, "proveedor", None)
    banco = getattr(op, "banco", None)
    pedidos_info = _op_pedidos_info(db, op.id)
    detalle = OrdenPagoDetalle.model_validate(op)
    detalle = detalle.model_copy(
        update={
            "empresa_nombre": emp.nombre if emp is not None else None,
            "proveedor_nombre": prov.nombre if prov is not None else None,
            "banco_nombre": banco.banco if banco is not None else None,
            "pedidos_numeros": pedidos_info.numeros,
            "pedidos_sin_imputar": pedidos_info.sin_imputar,
        }
    )
    detalle.imputaciones = _enriquecer_imputaciones(db, list(imputaciones))
    detalle.eventos = [CompraEventoResponse.model_validate(e) for e in eventos]

    # Resumen del movimiento de caja (solo si está pagada).
    mov = getattr(op, "caja_movimiento", None)
    if mov is not None:
        caja = getattr(mov, "caja", None)
        detalle.caja_movimiento_resumen = CajaMovimientoResumen(
            id=mov.id,
            caja_id=mov.caja_id,
            caja_nombre=caja.nombre if caja is not None else None,
            fecha=mov.fecha,
            monto=mov.monto,
            tipo=mov.tipo,
        )

    return detalle


@router.post(
    "/ordenes-pago/crear-y-pagar",
    response_model=OrdenPagoResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Crear y pagar OP en un solo paso (F3 — atómico)",
    dependencies=[Depends(require_permiso("administracion.gestionar_ordenes_compra"))],
)
def crear_y_pagar_orden_pago(
    data: OrdenPagoCrearYPagar,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.ejecutar_pagos")),
) -> OrdenPagoResponse:
    """Crear y ejecutar el pago de una OP en una única transacción (F3, design AD-10).

    Requiere AMBOS permisos — se verifica en el decorador vía `dependencies`:
      - `administracion.gestionar_ordenes_compra` (creación de OP).
      - `administracion.ejecutar_pagos` (ejecución del pago — `user` inyectado).

    Si el paso de pago falla (fuente inválida, moneda mismatch, etc.),
    la OP creada también se revierte — cero registros escritos.

    Puede levantar:
      - 400: OP o pago con datos inválidos.
      - 404: caja o banco inexistente.
      - 409 POSIBLE_DUPLICADO_OP_ERP: duplicado ERP sin confirmar.
      - 422 OP_CAJA_MONEDA_MISMATCH: fuente.moneda != op.moneda sin TC.
      - 409: fuente.empresa_id != op.empresa_id (caja o banco).
      - 422: banco inactivo o sin empresa asignada.
    """
    items_norm = [
        {
            "tipo": it.tipo,
            "id": it.id,
            "monto": it.monto,
            "numero_factura": it.numero_factura,
        }
        for it in data.items
    ]
    try:
        op = ordenes_pago_service.crear_y_pagar(
            db,
            proveedor_id=data.proveedor_id,
            empresa_id=data.empresa_id,
            moneda=data.moneda,  # type: ignore[arg-type]
            monto_total=data.monto_total,
            modo_imputacion=data.modo_imputacion,  # type: ignore[arg-type]
            items=items_norm,
            observaciones=data.observaciones,
            creado_por_id=user.id,
            confirmar_duplicado=data.confirmar_duplicado,
            tipo_cambio=data.tipo_cambio,
            fecha_pago_estimada=data.fecha_pago_estimada,
            actualizar_tc_pedido=data.actualizar_tc_pedido,
            caja_id=data.caja_id,
            banco_id=data.banco_id,
            fecha_pago_real=data.fecha_pago_real,
            tipo_cambio_override=data.tipo_cambio_override,
            # F7 — NCs a imputar después del pago (AD-3 / FR1.4).
            ncs_aplicadas=[nc.model_dump() for nc in data.ncs_aplicadas],
            # S1 — cheques a emitir/endosar durante el pago (payload wiring).
            cheques=[ch.model_dump() for ch in data.cheques],
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=PAGO_OCUPADO) from exc
        logger.exception("crear_y_pagar_orden_pago falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al crear y pagar la OP.") from exc

    _commit_or_rollback(db, operacion="crear_y_pagar_orden_pago")
    db.refresh(op)
    return _op_response_with_pedidos(db, op)


@router.post(
    "/ordenes-pago/{op_id}/aplicar-nc",
    response_model=AplicarNCDesdeOPResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Aplicar NC local directamente desde el detalle de la OP (F4)",
)
def aplicar_nc_desde_op(
    op_id: int,
    body: AplicarNCDesdeOPRequest,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> AplicarNCDesdeOPResponse:
    """F4 — Imputa una NC local aprobada desde el detalle de la OP.

    Resuelve el pedido destino a partir de las imputaciones activas de la OP:
      - Si la OP tiene un único pedido destino, se infiere automáticamente.
      - Si la OP imputa múltiples pedidos, `pedido_id` en el body es requerido.

    Delega a `ordenes_pago_service.aplicar_nc_desde_op` que orquesta:
      1. Validaciones: proveedor match (403), NC estado (409/422), saldo NC (422).
      2. `imputaciones_service.crear_imputacion` (NC → pedido_compra).
      3. `cc_proveedor_service.aplicar_imputacion` (HABER en CC).
      4. `pedidos_service.aplicar_imputacion_a_pedido` (recálculo estado pedido).

    Errores:
      - 404: OP o NC no encontrada.
      - 403: NC de distinto proveedor.
      - 409: NC en estado `aplicada` (totalmente consumida).
      - 422: NC en estado no aplicable, monto > saldo, OP multi-pedido sin pedido_id.

    Permiso requerido: `administracion.gestionar_ordenes_compra`.
    """
    try:
        result = ordenes_pago_service.aplicar_nc_desde_op(
            db,
            op_id=op_id,
            nc_id=body.nc_id,
            monto=body.monto,
            pedido_id=body.pedido_id,
            creado_por_id=user.id,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=PAGO_OCUPADO) from exc
        logger.exception("aplicar_nc_desde_op falló op_id=%s: %s", op_id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al aplicar la NC desde la OP.",
        ) from exc

    _commit_or_rollback(db, operacion="aplicar_nc_desde_op")
    return result


@router.post(
    "/ordenes-pago",
    response_model=OrdenPagoResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Crear OP con items (puede retornar 409 POSIBLE_DUPLICADO_OP_ERP)",
)
def crear_orden_pago(
    data: OrdenPagoCreate,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> OrdenPagoResponse:
    """Crear OP. REQ-OP-001 + REQ-OP-002 + REQ-OP-005, design §9.2 + §7.2.

    El service `ordenes_pago_service.crear` puede levantar:
      - 400: validaciones de monto/modo/items.
      - 409 POSIBLE_DUPLICADO_OP_ERP con payload estructurado.
    """
    items_norm = [
        {
            "tipo": it.tipo,
            "id": it.id,
            "monto": it.monto,
            "numero_factura": it.numero_factura,
        }
        for it in data.items
    ]
    try:
        op = ordenes_pago_service.crear(
            db,
            proveedor_id=data.proveedor_id,
            empresa_id=data.empresa_id,
            moneda=data.moneda,  # type: ignore[arg-type]
            monto_total=data.monto_total,
            modo_imputacion=data.modo_imputacion,  # type: ignore[arg-type]
            items=items_norm,
            observaciones=data.observaciones,
            creado_por_id=user.id,
            confirmar_duplicado=data.confirmar_duplicado,
            tipo_cambio=data.tipo_cambio,
            fecha_pago_estimada=data.fecha_pago_estimada,
            # F1 — Caso A/B flag set at OP creation (FR1.1).
            actualizar_tc_pedido=data.actualizar_tc_pedido,
            # F7 — NCs a imputar en la misma transacción.
            ncs_aplicadas=[nc.model_dump() for nc in data.ncs_aplicadas],
        )
        # S5 — ADR-2: crear() stays free of cheque logic; the router
        # orchestrates crear() followed by N x reservar_cheque_propio_en_op
        # in the SAME transaction (rollback covers OP + reservations alike).
        #
        # Only a PRE-EXISTING propio cheque (cheque_id set, tipo=='propio')
        # is reservable on this create-without-pay path:
        #   - cheque_id is None (new propio to be emitted) -> nothing exists
        #     yet to reserve; there is no (propio, emitido, entregar)
        #     transition outside ejecutar_pago.
        #   - cheque_id set but tipo=='tercero' -> endorsement happens at
        #     payment time, not at creation.
        # Both are rejected explicitly (422) instead of being silently
        # dropped, which was the exact bug S1 fixed on the crear-y-pagar
        # path. tipo=='tercero' rejection is delegated to the shared
        # `_validar_propio_aplicable` guard inside
        # `reservar_cheque_propio_en_op` — no duplicated validation logic.
        for ch in data.cheques:
            if ch.cheque_id is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(
                        "No se puede emitir un cheque propio nuevo al crear una OP sin "
                        "pagarla en el momento. Marcá 'Pagar ahora' para emitirlo, o creá "
                        "la OP y aplicalo/reservalo después desde la solapa de Cheques."
                    ),
                )
            ordenes_pago_service.reservar_cheque_propio_en_op(
                db,
                orden_pago_id=op.id,
                cheque_id=ch.cheque_id,
                monto=ch.monto,
                moneda=ch.moneda,
                pedido_id=ch.pedido_id,
                user_id=user.id,
            )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=PAGO_OCUPADO) from exc
        logger.exception("crear_orden_pago falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al crear la OP.") from exc

    _commit_or_rollback(db, operacion="crear_orden_pago")
    db.refresh(op)
    return _op_response_with_pedidos(db, op)


@router.put(
    "/ordenes-pago/{op_id}",
    response_model=OrdenPagoResponse,
    summary="Editar OP en estado 'pendiente' (409 si ya fue pagada/anulada/cancelada)",
)
def editar_orden_pago(
    op_id: int,
    data: OrdenPagoEditar,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> OrdenPagoResponse:
    """Editar OP pendiente — sub-batch 1.1.

    Reglas:
      - 409 si OP no está en estado 'pendiente'.
      - Body idéntico a create pero todo opcional.
      - Items se revalidan contra whitelist + modo + suma.
      - Registra evento 'op_editada' con diff y, si cambian items,
        evento 'items_editados' (append-only).
    """
    items_norm: Optional[list[dict]]
    if data.items is None:
        items_norm = None
    else:
        items_norm = [
            {
                "tipo": it.tipo,
                "id": it.id,
                "monto": it.monto,
                "numero_factura": it.numero_factura,
            }
            for it in data.items
        ]

    try:
        op = ordenes_pago_service.editar(
            db,
            op_id=op_id,
            monto_total=data.monto_total,
            moneda=data.moneda,  # type: ignore[arg-type]
            modo_imputacion=data.modo_imputacion,  # type: ignore[arg-type]
            items=items_norm,
            observaciones=data.observaciones,
            tipo_cambio=data.tipo_cambio,
            fecha_pago_estimada=data.fecha_pago_estimada,
            user_id=user.id,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        logger.exception("editar_orden_pago falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al editar la OP.") from exc

    _commit_or_rollback(db, operacion="editar_orden_pago")
    db.refresh(op)
    return _op_response_with_pedidos(db, op)


@router.post(
    "/ordenes-pago/{op_id}/cancelar-pendiente",
    response_model=OrdenPagoResponse,
    summary="Cancelar OP pendiente (estado terminal; libera lo que se había distribuido)",
)
def cancelar_orden_pago_pendiente(
    op_id: int,
    data: OrdenPagoCancelarPendiente,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> OrdenPagoResponse:
    """Cancelar OP pendiente — sub-batch 1.2.

    Transición `pendiente → cancelado`: no hubo caja ni banco. Si se había
    distribuido, libera esas imputaciones en la misma transacción.

    Raises:
        409 si OP no está en estado 'pendiente'.
        404 si OP inexistente.
        400 si motivo vacío.
    """
    try:
        op = ordenes_pago_service.cancelar_pendiente(
            db,
            op_id=op_id,
            motivo=data.motivo,
            user_id=user.id,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=PAGO_OCUPADO) from exc
        logger.exception("cancelar_orden_pago_pendiente falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al cancelar la OP.") from exc

    _commit_or_rollback(db, operacion="cancelar_orden_pago_pendiente")
    db.refresh(op)
    return _op_response_with_pedidos(db, op)


@router.post(
    "/ordenes-pago/{op_id}/cheques",
    response_model=ChequeEnOpResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Reservar un cheque propio preexistente contra una OP pendiente (S3b)",
)
def reservar_cheque_en_op(
    op_id: int,
    data: ReservarChequePropioRequest,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> ChequeEnOpResponse:
    """Reserva un cheque propio preexistente contra una OP `pendiente` (S3b).

    NO mueve dinero — solo persiste el link `OrdenPagoCheque` de inmediato
    (invariante R). La imputación real ocurre recién cuando la OP se paga.
    Por eso el permiso requerido es `gestionar_ordenes_compra` (igual que
    crear/editar), NO `ejecutar_pagos`.

    Raises:
        404: OP o cheque inexistente.
        409: OP no está 'pendiente', o el cheque ya está reservado/aplicado
            en otra OP.
        422: cheque no es 'propio', estado inválido, beneficiario mismatch,
            o monto/moneda no coinciden con el cheque.
    """
    try:
        cheque = ordenes_pago_service.reservar_cheque_propio_en_op(
            db,
            orden_pago_id=op_id,
            cheque_id=data.cheque_id,
            monto=data.monto,
            moneda=data.moneda,
            pedido_id=data.pedido_id,
            user_id=user.id,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        logger.exception("reservar_cheque_en_op falló op_id=%s: %s", op_id, exc)
        raise HTTPException(status_code=500, detail="Error al reservar el cheque en la OP.") from exc

    _commit_or_rollback(db, operacion="reservar_cheque_en_op")
    return ChequeEnOpResponse(cheque_id=cheque.id, orden_pago_id=op_id)


@router.delete(
    "/ordenes-pago/{op_id}/cheques/{cheque_id}",
    response_model=ChequeEnOpResponse,
    status_code=status.HTTP_200_OK,
    summary="Liberar (des-reservar) un cheque propio de una OP pendiente (S3b)",
)
def liberar_cheque_de_op(
    op_id: int,
    cheque_id: int,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> ChequeEnOpResponse:
    """Libera un cheque reservado en una OP `pendiente` (S3b). NO toca CC —
    a `pendiente` nunca hubo movimiento de CC que revertir.

    Raises:
        404: OP o cheque inexistente.
        409: OP no está 'pendiente', o el cheque no está linkeado a esta OP.
    """
    try:
        ordenes_pago_service.liberar_cheque_de_op(
            db,
            orden_pago_id=op_id,
            cheque_id=cheque_id,
            user_id=user.id,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        logger.exception("liberar_cheque_de_op falló op_id=%s cheque_id=%s: %s", op_id, cheque_id, exc)
        raise HTTPException(status_code=500, detail="Error al liberar el cheque de la OP.") from exc

    _commit_or_rollback(db, operacion="liberar_cheque_de_op")
    return ChequeEnOpResponse(cheque_id=cheque_id, orden_pago_id=op_id)


@router.post(
    "/ordenes-pago/{op_id}/pagar",
    response_model=OrdenPagoResponse,
    summary="Ejecutar pago de OP (crítico — 9 pasos atómicos caja+CC+imputaciones)",
)
def pagar_orden_pago(
    op_id: int,
    data: OrdenPagoEjecutarPago,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.ejecutar_pagos")),
) -> OrdenPagoResponse:
    """Ejecutar pago — permiso crítico `ejecutar_pagos`.

    Acepta caja_id O banco_id como fuente de fondos (mutuamente excluyentes).
    El service hace flush pero NO commit; orquestamos acá el commit/rollback.

    Puede levantar:
      - 400: OP en estado distinto a 'pendiente'.
      - 404: OP, caja o banco inexistente.
      - 409: fuente.empresa_id != op.empresa_id (caja o banco).
      - 422 OP_CAJA_MONEDA_MISMATCH: fuente.moneda != op.moneda sin TC.
      - 422: banco inactivo o sin empresa asignada.
    """
    try:
        op = ordenes_pago_service.ejecutar_pago(
            db,
            orden_pago_id=op_id,
            caja_id=data.caja_id,
            banco_id=data.banco_id,
            fecha_pago_real=data.fecha_pago_real,
            user_id=user.id,
            tipo_cambio_override=data.tipo_cambio_override,
            # S1 — cheques a emitir/endosar durante el pago (payload wiring).
            cheques=[ch.model_dump() for ch in data.cheques],
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=PAGO_OCUPADO) from exc
        logger.exception("pagar_orden_pago falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al ejecutar el pago.") from exc

    _commit_or_rollback(db, operacion="pagar_orden_pago")
    db.refresh(op)
    return _op_response_with_pedidos(db, op)


@router.post(
    "/ordenes-pago/{op_id}/anular",
    response_model=OrdenPagoResponse,
    summary="Anular OP pagada (reverso completo caja + CC + imputaciones + pedidos)",
)
def anular_orden_pago(
    op_id: int,
    payload: dict[str, Any] = Body(...),
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.ejecutar_pagos")),
) -> OrdenPagoResponse:
    """Anular OP. REQ-OP-006 + REQ-CAJ-005."""
    motivo = (payload or {}).get("motivo")
    if not motivo or not str(motivo).strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Campo 'motivo' requerido para anular una OP.",
        )

    try:
        op = ordenes_pago_service.anular(
            db,
            orden_pago_id=op_id,
            motivo=str(motivo),
            user_id=user.id,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=PAGO_OCUPADO) from exc
        logger.exception("anular_orden_pago falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al anular la OP.") from exc

    _commit_or_rollback(db, operacion="anular_orden_pago")
    db.refresh(op)
    return _op_response_with_pedidos(db, op)


@router.post(
    "/ordenes-pago/{op_id}/distribuir-automatico",
    response_model=list[ImputacionResponse],
    summary="Distribuir OP 'a_cuenta' en FIFO sobre deudas pendientes",
)
def distribuir_automatico(
    op_id: int,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> list[ImputacionResponse]:
    """Distribución FIFO. REQ-IMP-004 + REQ-OP-004, design §2.2."""
    _obtener_op_o_404(db, op_id)

    try:
        imputaciones_creadas = imputaciones_service.distribuir_fifo(
            db,
            orden_pago_id=op_id,
            user_id=user.id,
        )
    except HTTPException:
        db.rollback()
        raise
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=PAGO_OCUPADO) from exc
        logger.exception("distribuir_automatico falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al distribuir la OP.") from exc

    _commit_or_rollback(db, operacion="distribuir_automatico")
    for imp in imputaciones_creadas:
        db.refresh(imp)
    return [ImputacionResponse.model_validate(i) for i in imputaciones_creadas]


# ──────────────────────────────────────────────────────────────────────────
# Hard-delete (papelera auditable) — DELETE /pedidos/{id} y /ordenes-pago/{id}
# + GET /papelera
# ──────────────────────────────────────────────────────────────────────────


@router.delete(
    "/pedidos/{pedido_id}",
    response_model=PapeleraItemResponse,
    summary="Hard-delete de pedido basura (borrador/cancelado sin movimiento)",
)
def hard_delete_pedido(
    pedido_id: int,
    data: PapeleraHardDeleteRequest,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.eliminar_compras_basura")),
) -> PapeleraItemResponse:
    """Elimina físicamente un pedido y deja snapshot auditable en papelera.

    Reglas (validadas por `compras_papelera_service.eliminar_pedido`):
      - Estado ∈ {borrador, cancelado}.
      - NUNCA fue aprobado (no existe evento tipo='aprobado').
      - NO tiene imputaciones asociadas.
      - Si cancelado: updated_at <= cutoff (retención 30 días por default).

    Los eventos de `compras_eventos` de la entidad se copian al snapshot
    JSON antes de borrarse (opción B — historia preservada). La fila de
    papelera es inmutable (append-only, NO se expone restore).
    """
    try:
        papelera_row = compras_papelera_service.eliminar_pedido(
            db,
            pedido_id=pedido_id,
            user_id=user.id,
            motivo=data.motivo,
            challenge_palabra_usada=data.challenge_palabra_usada,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=SELL_IN_OCUPADO) from exc
        logger.exception("hard_delete_pedido falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al eliminar el pedido.") from exc

    _commit_or_rollback(db, operacion="hard_delete_pedido")
    db.refresh(papelera_row)
    nombres = compras_papelera_service.enriquecer_nombres_papelera(db, [papelera_row])
    extras = nombres.get(papelera_row.id, {})
    base = PapeleraItemResponse.model_validate(papelera_row)
    return base.model_copy(update=extras)


@router.delete(
    "/ordenes-pago/{op_id}",
    response_model=PapeleraItemResponse,
    summary="Hard-delete de OP anulada sin imputaciones vivas",
)
def hard_delete_op(
    op_id: int,
    data: PapeleraHardDeleteRequest,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.eliminar_compras_basura")),
) -> PapeleraItemResponse:
    """Elimina físicamente una OP y deja snapshot auditable en papelera.

    Reglas (validadas por `compras_papelera_service.eliminar_op`):
      - Estado == 'anulado'.
      - Sin imputaciones netas vivas (no-reversal <= reversal).
      - caja_movimiento_id IS NULL (el anulado revirtió la caja).
      - updated_at <= cutoff (retención 30 días por default).
    """
    try:
        papelera_row = compras_papelera_service.eliminar_op(
            db,
            op_id=op_id,
            user_id=user.id,
            motivo=data.motivo,
            challenge_palabra_usada=data.challenge_palabra_usada,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        logger.exception("hard_delete_op falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al eliminar la OP.") from exc

    _commit_or_rollback(db, operacion="hard_delete_op")
    db.refresh(papelera_row)
    nombres = compras_papelera_service.enriquecer_nombres_papelera(db, [papelera_row])
    extras = nombres.get(papelera_row.id, {})
    base = PapeleraItemResponse.model_validate(papelera_row)
    return base.model_copy(update=extras)


@router.get(
    "/papelera",
    response_model=PapeleraPaginated,
    summary="Listar papelera auditable (snapshots de entidades hard-deleted)",
)
def listar_papelera(
    entidad_tipo: Optional[str] = Query(None, description="'pedido_compra' | 'orden_pago'"),
    proveedor_id: Optional[int] = Query(None, ge=1),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.eliminar_compras_basura")),
) -> PapeleraPaginated:
    """Listado paginado de la papelera con nombres derivados (empresa/proveedor/usuario)."""
    if entidad_tipo is not None and entidad_tipo not in ("pedido_compra", "orden_pago"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="entidad_tipo debe ser 'pedido_compra' o 'orden_pago'.",
        )

    items, total = compras_papelera_service.listar_papelera(
        db,
        entidad_tipo=entidad_tipo,
        proveedor_id=proveedor_id,
        page=page,
        page_size=page_size,
    )
    nombres = compras_papelera_service.enriquecer_nombres_papelera(db, items)

    responses: list[PapeleraItemResponse] = []
    for it in items:
        base = PapeleraItemResponse.model_validate(it)
        extras = nombres.get(it.id, {})
        responses.append(base.model_copy(update=extras))

    return PapeleraPaginated(
        items=responses,
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/papelera/{papelera_id}",
    response_model=PapeleraItemDetalle,
    summary="Detalle de item de papelera con snapshot JSON completo",
)
def obtener_papelera_item(
    papelera_id: int,
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.eliminar_compras_basura")),
) -> PapeleraItemDetalle:
    """Retorna el snapshot JSONB completo + eventos copiados."""
    item = compras_papelera_service.obtener_papelera_item(db, papelera_id)
    nombres = compras_papelera_service.enriquecer_nombres_papelera(db, [item])
    extras = nombres.get(item.id, {})
    base = PapeleraItemDetalle.model_validate(item)
    return base.model_copy(update=extras)


# ==========================================================================
# §9.3 — IMPUTACIONES
# ==========================================================================


def _enriquecer_imputaciones(db: Session, imps: list[Imputacion]) -> list[ImputacionResponse]:
    """Enriquece imputaciones con nombres + descripciones legibles (batch, NO N+1).

    Carga en 4-6 queries agrupadas todos los proveedores, empresas, pedidos,
    OPs y NCs locales referenciados por el conjunto de imputaciones. Si una
    referencia es huérfana (origen/destino apuntando a un recurso
    inexistente), se cae al ID crudo como fallback.

    Para empresas, la imputación NO tiene FK directa — resolvemos via:
      - destino pedido_compra → pedido.empresa_id
      - origen orden_pago → op.empresa_id
      - origen nota_credito_local → nc.empresa_id
      - destino factura_erp → (comp_id, bra_id) del ct_transaction mapeado
        vía `compras_empresa_erp_map.bra_a_empresa_o_ignorar`.
    """
    if not imps:
        return []

    from app.core.compras_empresa_erp_map import bra_a_empresa_o_ignorar  # noqa: PLC0415
    from app.models.commercial_transaction import CommercialTransaction  # noqa: PLC0415
    from app.models.empresa import Empresa  # noqa: PLC0415
    from app.models.nota_credito_local import NotaCreditoLocal  # noqa: PLC0415

    # ── 1. Proveedores ──────────────────────────────────────────────────
    proveedor_ids = {imp.proveedor_id for imp in imps if imp.proveedor_id is not None}
    proveedores: dict[int, str] = {}
    if proveedor_ids:
        rows = db.execute(select(Proveedor.id, Proveedor.nombre).where(Proveedor.id.in_(proveedor_ids))).all()
        proveedores = {int(r[0]): str(r[1]) for r in rows}

    # ── 2. Pedidos (para destino=pedido_compra y resolver empresa) ──────
    pedido_ids = {
        int(imp.destino_id) for imp in imps if imp.destino_tipo == "pedido_compra" and imp.destino_id is not None
    }
    pedidos: dict[int, tuple[str, int]] = {}  # {id: (numero, empresa_id)}
    if pedido_ids:
        rows = db.execute(
            select(PedidoCompra.id, PedidoCompra.numero, PedidoCompra.empresa_id).where(PedidoCompra.id.in_(pedido_ids))
        ).all()
        pedidos = {int(r[0]): (str(r[1]), int(r[2])) for r in rows}

    # ── 3. OPs (para origen=orden_pago y resolver empresa) ──────────────
    op_ids = {int(imp.origen_id) for imp in imps if imp.origen_tipo == "orden_pago" and imp.origen_id is not None}
    ops: dict[int, tuple[str, int]] = {}  # {id: (numero, empresa_id)}
    if op_ids:
        rows = db.execute(
            select(OrdenPago.id, OrdenPago.numero, OrdenPago.empresa_id).where(OrdenPago.id.in_(op_ids))
        ).all()
        ops = {int(r[0]): (str(r[1]), int(r[2])) for r in rows}

    # ── 4. NCs locales (para origen=nota_credito_local y resolver empresa)
    nc_local_ids = {
        int(imp.origen_id) for imp in imps if imp.origen_tipo == "nota_credito_local" and imp.origen_id is not None
    }
    ncs_locales: dict[int, tuple[str, int]] = {}  # {id: (numero, empresa_id)}
    if nc_local_ids:
        rows = db.execute(
            select(NotaCreditoLocal.id, NotaCreditoLocal.numero, NotaCreditoLocal.empresa_id).where(
                NotaCreditoLocal.id.in_(nc_local_ids)
            )
        ).all()
        ncs_locales = {int(r[0]): (str(r[1]), int(r[2])) for r in rows}

    # ── 5. CommercialTransaction (factura_erp como destino, nota_credito_erp
    #      como origen) — para numero y empresa_id via (comp_id, bra_id).
    ct_ids: set[int] = set()
    for imp in imps:
        if imp.destino_tipo == "factura_erp" and imp.destino_id is not None:
            ct_ids.add(int(imp.destino_id))
        if imp.origen_tipo == "nota_credito_erp" and imp.origen_id is not None:
            ct_ids.add(int(imp.origen_id))
    cts: dict[int, tuple[str | None, int | None, int | None]] = {}  # {ct: (doc, comp, bra)}
    if ct_ids:
        try:
            rows = db.execute(
                select(
                    CommercialTransaction.ct_transaction,
                    CommercialTransaction.ct_docNumber,
                    CommercialTransaction.comp_id,
                    CommercialTransaction.bra_id,
                ).where(CommercialTransaction.ct_transaction.in_(ct_ids))
            ).all()
            cts = {
                int(r[0]): (
                    str(r[1]) if r[1] is not None else None,
                    int(r[2]) if r[2] is not None else None,
                    int(r[3]) if r[3] is not None else None,
                )
                for r in rows
            }
        except Exception:  # noqa: BLE001 — ERP no disponible (SQLite tests / tabla faltante)
            # Fallback silencioso: sin metadata ERP. Se caerá al ID crudo.
            cts = {}

    # ── 6. Empresas (nombres, resolvemos IDs abajo vía los dicts de arriba)
    empresa_ids_a_cargar: set[int] = set()
    for imp in imps:
        # Prioridad idéntica a `_resolver_empresa_id_para_imputacion`:
        if imp.destino_tipo == "pedido_compra" and imp.destino_id is not None:
            ped = pedidos.get(int(imp.destino_id))
            if ped is not None:
                empresa_ids_a_cargar.add(ped[1])
                continue
        if imp.origen_tipo == "orden_pago" and imp.origen_id is not None:
            op_tuple = ops.get(int(imp.origen_id))
            if op_tuple is not None:
                empresa_ids_a_cargar.add(op_tuple[1])
                continue
        if imp.origen_tipo == "nota_credito_local" and imp.origen_id is not None:
            nc_tuple = ncs_locales.get(int(imp.origen_id))
            if nc_tuple is not None:
                empresa_ids_a_cargar.add(nc_tuple[1])
                continue
        if imp.destino_tipo == "factura_erp" and imp.destino_id is not None:
            ct_tuple = cts.get(int(imp.destino_id))
            if ct_tuple is not None and ct_tuple[1] is not None and ct_tuple[2] is not None:
                emp = bra_a_empresa_o_ignorar(ct_tuple[1], ct_tuple[2])
                if emp is not None:
                    empresa_ids_a_cargar.add(emp)

    empresas_nombres: dict[int, str] = {}
    if empresa_ids_a_cargar:
        rows = db.execute(select(Empresa.id, Empresa.nombre).where(Empresa.id.in_(empresa_ids_a_cargar))).all()
        empresas_nombres = {int(r[0]): str(r[1]) for r in rows}

    # ── 7. Construcción de respuestas enriquecidas ──────────────────────
    def _resolver_empresa_id(imp: Imputacion) -> int | None:
        if imp.destino_tipo == "pedido_compra" and imp.destino_id is not None:
            ped = pedidos.get(int(imp.destino_id))
            if ped is not None:
                return ped[1]
        if imp.origen_tipo == "orden_pago" and imp.origen_id is not None:
            op_tuple = ops.get(int(imp.origen_id))
            if op_tuple is not None:
                return op_tuple[1]
        if imp.origen_tipo == "nota_credito_local" and imp.origen_id is not None:
            nc_tuple = ncs_locales.get(int(imp.origen_id))
            if nc_tuple is not None:
                return nc_tuple[1]
        if imp.destino_tipo == "factura_erp" and imp.destino_id is not None:
            ct_tuple = cts.get(int(imp.destino_id))
            if ct_tuple is not None and ct_tuple[1] is not None and ct_tuple[2] is not None:
                return bra_a_empresa_o_ignorar(ct_tuple[1], ct_tuple[2])
        return None

    def _descripcion_origen(imp: Imputacion) -> str:
        if imp.origen_tipo == "orden_pago" and imp.origen_id is not None:
            tup = ops.get(int(imp.origen_id))
            if tup is not None:
                return f"OP {tup[0]}"
            return f"OP #{imp.origen_id}"
        if imp.origen_tipo == "nota_credito_local" and imp.origen_id is not None:
            tup = ncs_locales.get(int(imp.origen_id))
            if tup is not None:
                return f"NC {tup[0]}"
            return f"NC #{imp.origen_id}"
        if imp.origen_tipo == "nota_credito_erp" and imp.origen_id is not None:
            ct_tuple = cts.get(int(imp.origen_id))
            if ct_tuple is not None and ct_tuple[0]:
                return f"NC ERP {ct_tuple[0]}"
            return f"NC ERP {imp.origen_id}"
        return f"{imp.origen_tipo} #{imp.origen_id}"

    def _descripcion_destino(imp: Imputacion) -> str:
        if imp.destino_tipo == "saldo":
            return "Saldo a cuenta"
        if imp.destino_tipo == "pedido_compra" and imp.destino_id is not None:
            tup = pedidos.get(int(imp.destino_id))
            if tup is not None:
                return f"Pedido {tup[0]}"
            return f"Pedido #{imp.destino_id}"
        if imp.destino_tipo == "factura_erp" and imp.destino_id is not None:
            ct_tuple = cts.get(int(imp.destino_id))
            if ct_tuple is not None and ct_tuple[0]:
                return f"Factura {ct_tuple[0]}"
            return f"Factura {imp.destino_id}"
        if imp.destino_tipo == "dinero_a_cuenta":
            return f"Dinero a cuenta #{imp.destino_id}"
        return f"{imp.destino_tipo} #{imp.destino_id}"

    resultado: list[ImputacionResponse] = []
    for imp in imps:
        emp_id = _resolver_empresa_id(imp)
        resp = ImputacionResponse.model_validate(imp)
        resp.proveedor_nombre = proveedores.get(int(imp.proveedor_id)) if imp.proveedor_id else None
        resp.empresa_nombre = empresas_nombres.get(emp_id) if emp_id is not None else None
        resp.origen_descripcion = _descripcion_origen(imp)
        resp.destino_descripcion = _descripcion_destino(imp)
        resultado.append(resp)
    return resultado


@router.get(
    "/imputaciones",
    response_model=ImputacionPaginated,
    summary="Listar imputaciones con filtros",
)
def listar_imputaciones(
    proveedor_id: Optional[int] = Query(None, ge=1),
    origen_tipo: Optional[str] = Query(None),
    destino_tipo: Optional[str] = Query(None),
    desde: Optional[date] = Query(None),
    hasta: Optional[date] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.ver_ordenes_compra")),
) -> ImputacionPaginated:
    """Imputaciones paginadas, con nombres derivados + descripciones legibles."""
    condiciones = []
    if proveedor_id is not None:
        condiciones.append(Imputacion.proveedor_id == proveedor_id)
    if origen_tipo is not None:
        condiciones.append(Imputacion.origen_tipo == origen_tipo)
    if destino_tipo is not None:
        condiciones.append(Imputacion.destino_tipo == destino_tipo)
    if desde is not None:
        condiciones.append(Imputacion.created_at >= datetime.combine(desde, datetime.min.time()))
    if hasta is not None:
        condiciones.append(Imputacion.created_at <= datetime.combine(hasta, datetime.max.time()))

    stmt = select(Imputacion)
    if condiciones:
        stmt = stmt.where(*condiciones)
    stmt = stmt.order_by(Imputacion.created_at.desc(), Imputacion.id.desc())

    items, total = _paginate(db, stmt, page=page, page_size=page_size)
    enriquecidos = _enriquecer_imputaciones(db, list(items))
    return ImputacionPaginated(
        items=enriquecidos,
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/imputaciones/{imp_id}/desimputar",
    response_model=ImputacionResponse,
    summary="Desimputar (inserta reversal append-only, D9)",
)
def desimputar_imputacion(
    imp_id: int,
    data: ImputacionDesimputar,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> ImputacionResponse:
    """Desimputación. REQ-IMP-005, design §9.3."""
    try:
        reversal = imputaciones_service.desimputar(
            db,
            imputacion_id=imp_id,
            user_id=user.id,
            motivo=data.motivo,
        )
    except HTTPException:
        db.rollback()
        raise
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=PAGO_OCUPADO) from exc
        logger.exception("desimputar falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al desimputar.") from exc

    _commit_or_rollback(db, operacion="desimputar")
    db.refresh(reversal)
    return ImputacionResponse.model_validate(reversal)


@router.post(
    "/imputaciones/{imp_id}/reimputar",
    response_model=list[ImputacionResponse],
    summary="Reimputar (inserta 2 filas: reversal + nueva, D9+D13)",
)
def reimputar_imputacion(
    imp_id: int,
    data: ImputacionReimputar,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> list[ImputacionResponse]:
    """Reimputación append-only. REQ-IMP-005, design §9.3."""
    try:
        reversal, nueva = imputaciones_service.reimputar(
            db,
            imputacion_id=imp_id,
            nuevo_destino_tipo=data.destino_tipo,
            nuevo_destino_id=data.destino_id,
            user_id=user.id,
        )
    except HTTPException:
        db.rollback()
        raise
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=PAGO_OCUPADO) from exc
        logger.exception("reimputar falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al reimputar.") from exc

    _commit_or_rollback(db, operacion="reimputar")
    db.refresh(reversal)
    db.refresh(nueva)
    return [
        ImputacionResponse.model_validate(reversal),
        ImputacionResponse.model_validate(nueva),
    ]


# ==========================================================================
# §9.4 — CC PROVEEDOR + RECONCILIACIÓN
# ==========================================================================


def _resolver_pedido_id_para_mov(m: Any, imps_resueltos_destino: dict[int, int | None]) -> int | None:
    """
    F6 — Resolve the pedido_compra_id linked to a CC movement for ARS projection.

    Returns the pedido_id if resolvable, else None.
    Sources:
      - origen_tipo in ORIGENES_DIRECTOS_PEDIDO: origen_id IS the pedido directly.
      - origen_tipo in ('imputacion','reimputacion'): lookup via imps_resueltos_destino.
    """
    otipo = getattr(m, "origen_tipo", None)
    oid = getattr(m, "origen_id", None)
    if oid is None:
        return None
    if otipo in ORIGENES_DIRECTOS_PEDIDO:
        return int(oid)
    if otipo in ("imputacion", "reimputacion"):
        return imps_resueltos_destino.get(int(oid))
    return None


def _enriquecer_movimientos_cc(
    db: Session,
    movs: list[Any],
    tc_efectivo_externo: dict[int, Decimal | None] | None = None,
) -> list[CCMovimientoResponse]:
    """Enriquece movimientos de CC proveedor con `origen_descripcion` legible.

    Batch (0 N+1): hace 4-5 queries agrupadas por origen_tipo y resuelve los
    nombres/numeros de documento en memoria. Mapping:

      - orden_pago          → "OP {numero}"
      - nota_credito_local  → "NC {numero}"
      - ajuste_pedido       → "Ajuste pedido {numero}"    (origen_id = pedido)
      - ajuste_manual       → "Ajuste manual"
      - nota_credito_erp    → "NC ERP {ct_docnumber}"
      - pedido_compra       → "Pedido {numero}"           (legacy, si aplica)

    Fallback: `"{origen_tipo} #{id}"` si la FK está huérfana o el tipo es
    desconocido (p.ej. tipos nuevos todavía no mapeados acá).
    """
    if not movs:
        return []

    from app.models.commercial_transaction import CommercialTransaction  # noqa: PLC0415
    from app.models.nota_credito_local import NotaCreditoLocal  # noqa: PLC0415

    # ── Recolectar IDs por origen_tipo ───────────────────────────────────
    # IMPORTANTE: los movimientos "haber" generados por `aplicar_imputacion`
    # llegan con `origen_tipo='imputacion'` y `origen_id=imputacion.id`. Para
    # resolver a "OP {numero}" / "NC {numero}" hay que hacer un hop: buscar
    # la imputacion y usar su `origen_tipo`/`origen_id` como referencia
    # real. Los reversales (tipo='debe', origen_tipo='reimputacion') siguen
    # el mismo patrón.
    op_ids: set[int] = set()
    nc_local_ids: set[int] = set()
    pedido_ids: set[int] = set()  # ajuste_pedido + pedido_compra (legacy)
    ct_ids: set[int] = set()  # nota_credito_erp + facturas
    imp_ids: set[int] = set()  # imputacion / reimputacion — hop al origen real

    for m in movs:
        oid = getattr(m, "origen_id", None)
        if oid is None:
            continue
        otipo = getattr(m, "origen_tipo", None)
        if otipo == "orden_pago":
            op_ids.add(int(oid))
        elif otipo == "nota_credito_local":
            nc_local_ids.add(int(oid))
        elif otipo in ("ajuste_pedido", "pedido_compra"):
            pedido_ids.add(int(oid))
        elif otipo == "nota_credito_erp":
            ct_ids.add(int(oid))
        elif otipo in ("imputacion", "reimputacion"):
            imp_ids.add(int(oid))

    # ── Hop: cargar imputaciones referenciadas y propagar sus origenes ───
    # Una imputacion puede tener origen orden_pago, nota_credito_local o
    # nota_credito_erp. Recolectamos esos IDs secundarios para batch fetch.
    imps_resueltos: dict[int, tuple[str, int]] = {}  # imp_id → (origen_tipo, origen_id)
    # F6: also track the pedido_compra destino of each imputacion for ARS projection.
    imps_destino_pedido: dict[int, int | None] = {}  # imp_id → pedido_id or None
    # ADR-2 fix: also track imp.tipo_cambio per imp_id (liquidation TC — priority 1).
    imps_tc_map: dict[int, Decimal | None] = {}  # imp_id → tipo_cambio of the imputacion
    if imp_ids:
        rows = db.execute(
            select(
                Imputacion.id,
                Imputacion.origen_tipo,
                Imputacion.origen_id,
                Imputacion.destino_tipo,
                Imputacion.destino_id,
                Imputacion.tipo_cambio,  # ADR-2: liquidation TC per imputacion
            ).where(Imputacion.id.in_(imp_ids))
        ).all()
        for r in rows:
            imps_resueltos[int(r[0])] = (str(r[1]), int(r[2]))
            otipo2, oid2 = str(r[1]), int(r[2])
            if otipo2 == "orden_pago":
                op_ids.add(oid2)
            elif otipo2 == "nota_credito_local":
                nc_local_ids.add(oid2)
            elif otipo2 == "nota_credito_erp":
                ct_ids.add(oid2)
            # F6: capture destino pedido_compra for ARS projection.
            destino_tipo2 = str(r[3]) if r[3] is not None else None
            destino_id2 = int(r[4]) if r[4] is not None else None
            imps_destino_pedido[int(r[0])] = destino_id2 if destino_tipo2 == "pedido_compra" else None
            # ADR-2: capture tipo_cambio of the imputacion itself.
            imps_tc_map[int(r[0])] = Decimal(str(r[5])) if r[5] is not None else None

    # ADR-2: batch-load tc_snapshot (tipo_cambio_original) for pedidos linked via imputaciones.
    # Needed to compute varianza_tc_ars = (tc_op - tc_snapshot) * usd_imputado.
    pedido_tc_snapshot_map: dict[int, Decimal | None] = {}  # pedido_id → tc_snapshot
    pedidos_para_varianza = {pid for pid in imps_destino_pedido.values() if pid is not None}
    if pedidos_para_varianza:
        snap_rows = db.execute(
            select(PedidoCompra.id, PedidoCompra.tipo_cambio_original).where(PedidoCompra.id.in_(pedidos_para_varianza))
        ).all()
        for sr in snap_rows:
            pedido_tc_snapshot_map[int(sr[0])] = Decimal(str(sr[1])) if sr[1] is not None else None

    # ── Batch fetch: numeros por ID ──────────────────────────────────────
    ops_numeros: dict[int, str] = {}
    if op_ids:
        rows = db.execute(select(OrdenPago.id, OrdenPago.numero).where(OrdenPago.id.in_(op_ids))).all()
        ops_numeros = {int(r[0]): str(r[1]) for r in rows}

    ncs_numeros: dict[int, str] = {}
    if nc_local_ids:
        rows = db.execute(
            select(NotaCreditoLocal.id, NotaCreditoLocal.numero).where(NotaCreditoLocal.id.in_(nc_local_ids))
        ).all()
        ncs_numeros = {int(r[0]): str(r[1]) for r in rows}

    pedidos_numeros: dict[int, str] = {}
    if pedido_ids:
        rows = db.execute(select(PedidoCompra.id, PedidoCompra.numero).where(PedidoCompra.id.in_(pedido_ids))).all()
        pedidos_numeros = {int(r[0]): str(r[1]) for r in rows}

    ct_docnumbers: dict[int, str | None] = {}
    if ct_ids:
        try:
            rows = db.execute(
                select(CommercialTransaction.ct_transaction, CommercialTransaction.ct_docNumber).where(
                    CommercialTransaction.ct_transaction.in_(ct_ids)
                )
            ).all()
            ct_docnumbers = {int(r[0]): (str(r[1]) if r[1] is not None else None) for r in rows}
        except Exception:  # noqa: BLE001 — ERP no disponible (SQLite tests)
            ct_docnumbers = {}

    # ── Resolver descripción por movimiento ─────────────────────────────
    def _describir_ref(otipo: str, oid: int) -> str:
        """Resuelve un par (tipo, id) a texto humano — sin hop de imputacion."""
        if otipo == "orden_pago":
            num = ops_numeros.get(oid)
            return f"OP {num}" if num else f"OP #{oid}"
        if otipo == "nota_credito_local":
            num = ncs_numeros.get(oid)
            return f"NC {num}" if num else f"NC #{oid}"
        if otipo == "ajuste_pedido":
            num = pedidos_numeros.get(oid)
            return f"Ajuste pedido {num}" if num else f"Ajuste pedido #{oid}"
        if otipo == "pedido_compra":
            num = pedidos_numeros.get(oid)
            return f"Pedido {num}" if num else f"Pedido #{oid}"
        if otipo == "nota_credito_erp":
            doc = ct_docnumbers.get(oid)
            return f"NC ERP {doc}" if doc else f"NC ERP #{oid}"
        if otipo == "factura_erp":
            doc = ct_docnumbers.get(oid)
            return f"Factura {doc}" if doc else f"Factura #{oid}"
        return f"{otipo} #{oid}"

    def _descripcion(m: Any) -> str:
        otipo = getattr(m, "origen_tipo", None)
        oid = getattr(m, "origen_id", None)
        if otipo == "ajuste_manual":
            return "Ajuste manual"
        # Hop: imputacion/reimputacion → usar origen real de la imputacion.
        if otipo in ("imputacion", "reimputacion") and oid is not None:
            ref = imps_resueltos.get(int(oid))
            if ref is not None:
                prefijo = "Reversal " if otipo == "reimputacion" else ""
                return prefijo + _describir_ref(ref[0], ref[1])
            return f"{otipo} #{oid}"
        if oid is not None and otipo:
            return _describir_ref(otipo, int(oid))
        # Fallback: tipo desconocido o sin origen_id
        return f"{otipo} #{oid}" if oid is not None else (otipo or "—")

    # ── F6: ARS projection — batch TC resolution (§7.2, §7.4, AD-11) ──────
    # Pre-resolve pedido_id per movement once (reused below for TC lookup).
    # Avoids calling _resolver_pedido_id_para_mov twice per movement.
    mov_pedido_ids: list[int | None] = [_resolver_pedido_id_para_mov(m, imps_destino_pedido) for m in movs]

    # Use the caller-supplied TC map when available (avoids N+1 for grouped paths
    # like obtener_cc_por_pedido that already resolved TC across all pedidos).
    # Fall back to a local batch query for self-contained callers.
    if tc_efectivo_externo is not None:
        tc_efectivo_por_pedido: dict[int, Decimal | None] = tc_efectivo_externo
    else:
        f6_pedido_ids_set: set[int] = {pid for pid in mov_pedido_ids if pid is not None}
        tc_efectivo_por_pedido = (
            pedidos_service.resolver_tc_efectivo_pedido_batch(db, list(f6_pedido_ids_set)) if f6_pedido_ids_set else {}
        )

    from app.services.fx_service import derivar_varianza_visible, q_ars  # noqa: PLC0415

    resultado: list[CCMovimientoResponse] = []
    for m, pid in zip(movs, mov_pedido_ids):
        resp = CCMovimientoResponse.model_validate(m)
        resp.origen_descripcion = _descripcion(m)
        resp.varianza_tc_ars = None  # default; set below for settled USD movements

        # F6 ARS fields.
        # Priority for USD→ARS conversion (ADR-2 / design §6.2):
        #   0. imp.tipo_cambio when the movement originates from an imputacion
        #      (HABER of payment) — this is the liquidation TC of that specific
        #      payment leg. Most accurate: it reflects exactly which TC was used
        #      to settle that portion of the debt. This was the bug #1 fix: the
        #      previous code used tc_efectivo_pedido (weighted avg), which mixes
        #      TCs from different OPs and incorrectly projects the HABER.
        #   1. Linked pedido TC (tc_efectivo_pedido — weighted avg or manual).
        #      Used for DEBE movements (unpaid debt) or imputacion without TC.
        #   2. Persisted tipo_cambio_a_ars on the movement itself (ajustes, NC habers,
        #      pagos-a-cuenta with no linked pedido but a recorded TC at entry time).
        #   3. No TC available → monto_ars = None. The saldo_ars accumulator will
        #      skip this movement.
        moneda = getattr(m, "moneda", "ARS")
        monto = Decimal(str(getattr(m, "monto", 0)))
        if moneda == "ARS":
            resp.monto_ars = monto
            resp.tc_aplicado = None
        else:
            # USD movement: resolve TC per ADR-2 priority chain.
            tc: Decimal | None = None
            imp_tc: Decimal | None = None

            # Priority 0: imputacion-sourced HABER → use the imputacion's own TC.
            oid = getattr(m, "origen_id", None)
            otipo = getattr(m, "origen_tipo", None)
            if otipo in ("imputacion", "reimputacion") and oid is not None:
                imp_tc = imps_tc_map.get(int(oid))
                if imp_tc is not None:
                    tc = imp_tc

            # Priority 1: pedido TC (weighted or original) — fallback for DEBE or
            # imputaciones without explicit TC (e.g. pre-AD-7 data).
            if tc is None and pid is not None:
                tc = tc_efectivo_por_pedido.get(pid)

            # Priority 2: persisted tipo_cambio_a_ars.
            if tc is None:
                raw_tc = getattr(m, "tipo_cambio_a_ars", None)
                if raw_tc is not None:
                    tc = Decimal(str(raw_tc))

            if tc is not None:
                resp.monto_ars = q_ars(monto * tc)
                resp.tc_aplicado = tc

                # Compute varianza_tc_ars for settled movements (priority 0 path).
                # Formula: (tc_op - tc_pedido_snapshot) * usd_imputado  (design §4.1).
                if imp_tc is not None and pid is not None:
                    tc_snapshot = pedido_tc_snapshot_map.get(pid)
                    resp.varianza_tc_ars = derivar_varianza_visible(
                        tc_op=imp_tc,
                        tc_snapshot=tc_snapshot,
                        usd_imputado=monto,
                    )
            else:
                # No TC resolvable — movement will be excluded from saldo_ars.
                logger.warning(
                    "_enriquecer_movimientos_cc: movimiento USD id=%s sin TC resolvable "
                    "(pid=%s, tipo_cambio_a_ars=None) → excluido de saldo_ars",
                    getattr(m, "id", "?"),
                    pid,
                )
                resp.monto_ars = None
                resp.tc_aplicado = None

        resultado.append(resp)
    return resultado


@router.get(
    "/cc-proveedor/{proveedor_id}",
    response_model=CCProveedorDetalle,
    summary="CC proveedor: saldos por moneda + movimientos",
)
def obtener_cc_proveedor(
    proveedor_id: int,
    empresa_id: Optional[int] = Query(None, ge=1),
    hasta_fecha: Optional[date] = Query(None),
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.ver_cuentas_corrientes")),
) -> CCProveedorDetalle:
    """CC detalle. REQ-CC-002 + REQ-CC-003, design §9.4."""
    proveedor = _obtener_proveedor_o_404(db, proveedor_id)

    saldos_dict = cc_proveedor_service.calcular_saldo_por_moneda(
        db,
        proveedor_id=proveedor_id,
        empresa_id=empresa_id,
        hasta_fecha=hasta_fecha,
    )
    movimientos = cc_proveedor_service.listar_movimientos(
        db,
        proveedor_id=proveedor_id,
        empresa_id=empresa_id,
        hasta=hasta_fecha,
    )

    # Conteo de movimientos por moneda (para SaldoPorMoneda.movimientos_count)
    counts_por_moneda: dict[str, int] = {}
    for m in movimientos:
        counts_por_moneda[m.moneda] = counts_por_moneda.get(m.moneda, 0) + 1

    saldos_list = [
        SaldoPorMoneda(
            moneda=moneda,
            saldo=saldo,
            movimientos_count=counts_por_moneda.get(moneda, 0),
        )
        for moneda, saldo in saldos_dict.items()
    ]

    nombre_prov = (
        getattr(proveedor, "nombre", None) or getattr(proveedor, "razon_social", None) or f"Proveedor #{proveedor_id}"
    )

    movimientos_enriquecidos = _enriquecer_movimientos_cc(db, list(movimientos))

    # F6 — compute saldo_ars: cumulative ARS sum of all movements (§7.3).
    # Sign convention: debe positive, haber negative, ajuste per signo_ajuste.
    # CCMovimientoResponse already exposes tipo and signo_ajuste — no need
    # to zip with raw movimientos.
    saldo_ars: Decimal = Decimal("0")
    for mov_resp in movimientos_enriquecidos:
        if mov_resp.monto_ars is None:
            continue
        if mov_resp.tipo == "debe":
            saldo_ars += mov_resp.monto_ars
        elif mov_resp.tipo == "haber":
            saldo_ars -= mov_resp.monto_ars
        elif mov_resp.tipo == "ajuste" and mov_resp.signo_ajuste is not None:
            saldo_ars += int(mov_resp.signo_ajuste) * mov_resp.monto_ars

    return CCProveedorDetalle(
        proveedor_id=proveedor_id,
        nombre_proveedor=str(nombre_prov),
        saldos=saldos_list,
        movimientos=movimientos_enriquecidos,
        saldo_ars=saldo_ars,
    )


@router.get(
    "/cc-proveedor/{proveedor_id}/por-pedido",
    response_model=list[CCAgrupadoPorPedido],
    summary="CC agrupada por pedido (drill-down UX)",
)
def obtener_cc_por_pedido(
    proveedor_id: int,
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.ver_cuentas_corrientes")),
) -> list[CCAgrupadoPorPedido]:
    """CC agrupada por pedido — TODOS los movimientos vinculados a cada pedido.

    Resuelve el `pedido_compra_id` desde múltiples fuentes para no perder movs:
      - Directo por `origen_id`, cuando `origen_tipo` ∈
        `{pedido_compra, cancelacion_pedido, ajuste_pedido,
        cancelacion_pedido_por_correccion}` (DEBE inicial / re-aprobación clon,
        cancelaciones, ajustes por factura ERP, cancelación por corrección).
      - Vía imputación, cuando `origen_tipo` ∈ `{imputacion, reimputacion}`:
        se carga la `Imputacion` por `origen_id` y se agrupa por su
        `destino_id` si `destino_tipo='pedido_compra'` (HABER de pagos/NCs y
        DEBE de reversals).

    Quedan fuera por diseño los movimientos sin vínculo a pedido (ej.
    `ajuste_manual` con `origen_id=None`).
    """
    _obtener_proveedor_o_404(db, proveedor_id)

    movimientos = cc_proveedor_service.listar_movimientos(
        db,
        proveedor_id=proveedor_id,
    )

    # origen_tipo cuyo origen_id apunta DIRECTAMENTE al pedido_compra.

    # Resolver imputaciones referenciadas en un solo query (batch).
    imp_ids = {
        int(m.origen_id)
        for m in movimientos
        if m.origen_tipo in ("imputacion", "reimputacion") and m.origen_id is not None
    }
    imps_por_id: dict[int, Imputacion] = {}
    if imp_ids:
        imps_por_id = {
            i.id: i for i in db.execute(select(Imputacion).where(Imputacion.id.in_(imp_ids))).scalars().all()
        }

    # Agrupar por pedido_compra_id resuelto desde origen directo o vía imputación.
    grupos: dict[int, list] = {}
    for m in movimientos:
        pedido_id: Optional[int] = None
        if m.origen_tipo in ORIGENES_DIRECTOS_PEDIDO and m.origen_id is not None:
            pedido_id = int(m.origen_id)
        elif m.origen_tipo in ("imputacion", "reimputacion") and m.origen_id is not None:
            imp = imps_por_id.get(int(m.origen_id))
            if imp is not None and imp.destino_tipo == "pedido_compra" and imp.destino_id is not None:
                pedido_id = int(imp.destino_id)

        if pedido_id is not None:
            grupos.setdefault(pedido_id, []).append(m)

    if not grupos:
        return []

    # Traer los pedidos en un solo query
    pedido_ids = list(grupos.keys())
    pedidos = {p.id: p for p in db.execute(select(PedidoCompra).where(PedidoCompra.id.in_(pedido_ids))).scalars().all()}

    # Saldos pendientes batch (1 query agregada — sin N+1).
    saldo_imp_map = pedidos_service.calcular_saldos_pendientes_batch(db, pedido_ids)
    # TC ponderado batch (1 query agregada — sin N+1, NFR-001).
    tc_pond_map = pedidos_service.calcular_tc_ponderado_pedido_batch(db, pedido_ids)
    # F6 — effective TC for ARS projection: resolve once across all pedido groups
    # (prevents N+1 when _enriquecer_movimientos_cc is called per group below).
    tc_efectivo_map = pedidos_service.resolver_tc_efectivo_pedido_batch(db, pedido_ids)
    # REQ-FX-CC-001 — varianza TC neta batch (reusa maquinaria existente, sin N+1).
    varianza_map = pedidos_service.calcular_varianza_tc_batch(db, pedido_ids)

    resultado: list[CCAgrupadoPorPedido] = []
    for pid, movs in grupos.items():
        pedido = pedidos.get(pid)
        if pedido is None:
            continue  # pedido fue borrado: skip
        saldo_pendiente = Decimal(pedido.monto) - saldo_imp_map.get(pid, Decimal(0))
        varianza_tc_neta = varianza_map.get(pid, Decimal("0"))
        resultado.append(
            CCAgrupadoPorPedido(
                pedido_compra_id=pid,
                pedido_numero=pedido.numero,
                pedido_estado=pedido.estado,
                pedido_monto=Decimal(pedido.monto),
                pedido_moneda=pedido.moneda,
                pedido_tipo_cambio=Decimal(pedido.tipo_cambio) if pedido.tipo_cambio is not None else None,
                pedido_saldo_pendiente=saldo_pendiente,
                tc_ponderado=tc_pond_map.get(pid),
                varianza_tc_neta=varianza_tc_neta,
                varianza_tc_pendiente=abs(varianza_tc_neta) > VARIANZA_TC_THRESHOLD_ARS,
                movimientos=_enriquecer_movimientos_cc(db, list(movs), tc_efectivo_externo=tc_efectivo_map),
            )
        )
    # Orden: por fecha desc del primer movimiento de cada grupo
    resultado.sort(
        key=lambda g: g.movimientos[0].fecha_movimiento if g.movimientos else date.min,
        reverse=True,
    )
    return resultado


@router.get(
    "/cc-proveedor/{proveedor_id}/facturas-erp-vigentes",
    response_model=list[FacturaCandidataResponse],
    summary="Facturas ERP vigentes del proveedor (para aplicar NC local a factura_erp)",
)
def listar_facturas_erp_vigentes_proveedor(
    proveedor_id: int,
    moneda: Optional[str] = Query(None, pattern="^(ARS|USD)$"),
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> list[FacturaCandidataResponse]:
    """Lista facturas del ERP vigentes del proveedor (v_facturas_compra_vigentes),
    sin filtrar por pedido.

    Uso: el modal `ModalAplicarNC` necesita mostrar facturas ERP del proveedor
    cuando el usuario elige destino `factura_erp` (sub-batch 3). La vista ya
    excluye contrapartes/anuladas. Filtra por `supp_id` del proveedor y,
    opcionalmente, por moneda (vía `curr_id_transaction`: 1=ARS, 2=USD por
    convención ERP).

    Si el proveedor no tiene `supp_id` ERP → lista vacía + log WARNING.
    En SQLite (tests sin vista ERP) → lista vacía silenciosa.
    """
    _obtener_proveedor_o_404(db, proveedor_id)
    supp_id = db.execute(
        text("SELECT supp_id FROM proveedores WHERE id = :pid"),
        {"pid": proveedor_id},
    ).scalar_one_or_none()
    if supp_id is None:
        logger.warning(
            "facturas-erp-vigentes: proveedor_id=%s sin supp_id ERP → lista vacía",
            proveedor_id,
        )
        return []

    params: dict[str, Any] = {"supp_id": int(supp_id)}
    # Filtro opcional por moneda — convención: curr_id=1 ARS, curr_id=2 USD
    # (es el mapping de tb_currency en el ERP). Si no matchea, simplemente no
    # aplica el where y la UI muestra todas.
    moneda_where = ""
    if moneda == "ARS":
        moneda_where = "AND v.curr_id_transaction = 1"
    elif moneda == "USD":
        moneda_where = "AND v.curr_id_transaction = 2"

    stmt = text(
        f"""
        SELECT v.ct_transaction,
               v.ct_docnumber,
               v.ct_date,
               v.ct_total,
               v.curr_id_transaction
        FROM v_facturas_compra_vigentes v
        WHERE v.supp_id = :supp_id
          {moneda_where}
        ORDER BY v.ct_date DESC NULLS LAST, v.ct_transaction DESC
        LIMIT 200
        """
    )
    try:
        filas = db.execute(stmt, params).all()
    except Exception as exc:  # noqa: BLE001 — vista ERP ausente (SQLite tests)
        logger.warning(
            "facturas-erp-vigentes: vista ERP no disponible (probablemente tests): %s",
            exc,
        )
        return []

    return [
        FacturaCandidataResponse(
            ct_transaction=int(row[0]),
            ct_docnumber=str(row[1] or ""),
            ct_date=row[2],
            ct_total=Decimal(str(row[3] or 0)),
            curr_id_transaction=int(row[4]) if row[4] is not None else None,
        )
        for row in filas
    ]


@router.post(
    "/cc-proveedor/{proveedor_id}/ajuste-manual",
    response_model=CCMovimientoResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Ajuste manual de CC del proveedor (sub-batch 5.H — permiso crítico)",
)
def crear_ajuste_cc_manual(
    proveedor_id: int,
    data: AjusteCCManualRequest,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.ajustar_cc_proveedor_manual")),
) -> CCMovimientoResponse:
    """Inserta un movimiento de ajuste manual en la CC del proveedor.

    Append-only: NO modifica movimientos existentes. Genera un movimiento
    `tipo='ajuste'` con `origen_tipo='ajuste_manual'`, `origen_id=None` y
    `descripcion` con el motivo + metadata de usuario para auditoría.

    Valida signo_ajuste ∈ {+1, -1}.
    """
    _obtener_proveedor_o_404(db, proveedor_id)
    if data.signo_ajuste not in (1, -1):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="signo_ajuste debe ser +1 (debe) o -1 (haber).",
        )
    try:
        mov = cc_proveedor_service.insertar_mov(
            db,
            proveedor_id=proveedor_id,
            empresa_id=data.empresa_id,
            fecha_movimiento=data.fecha_movimiento,
            tipo="ajuste",
            signo_ajuste=data.signo_ajuste,
            monto=data.monto,
            moneda=data.moneda,  # type: ignore[arg-type]
            origen_tipo="ajuste_manual",
            origen_id=None,
            descripcion=f"[AJUSTE MANUAL user_id={user.id}] {data.motivo.strip()}",
            creado_por_id=user.id,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        logger.exception("crear_ajuste_cc_manual falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al crear el ajuste manual.") from exc

    _commit_or_rollback(db, operacion="crear_ajuste_cc_manual")
    db.refresh(mov)
    # Enriquecer con origen_descripcion (batch de 1) para consistencia con el
    # listado cronológico — la UI puede renderizar sin re-fetchear.
    enriquecidos = _enriquecer_movimientos_cc(db, [mov])
    return enriquecidos[0]


@router.post(
    "/cc-proveedor/{proveedor_id}/pago-rapido",
    response_model=OrdenPagoResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Pago rápido: crea OP a_cuenta + ejecuta pago en un solo request (sub-batch 5.G)",
)
def pago_rapido_cc_proveedor(
    proveedor_id: int,
    data: PagoRapidoRequest,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.ejecutar_pagos")),
) -> OrdenPagoResponse:
    """Pago rápido desde el tab CC Proveedores.

    Atomic: crea OP modo `a_cuenta` + ejecuta pago en la misma transacción.
    Si cualquier paso falla, rollbackea todo. Deja trazabilidad completa
    (número OP, evento, caja_movimiento, imputación a saldo).
    """
    _obtener_proveedor_o_404(db, proveedor_id)

    try:
        # Step 1: crear OP especifica con pago_a_cuenta cubriendo el total
        # (PR3 — invariante no-diferencia: items deben cubrir monto_total al confirmar)
        op = ordenes_pago_service.crear(
            db,
            proveedor_id=proveedor_id,
            empresa_id=data.empresa_id,
            moneda=data.moneda,  # type: ignore[arg-type]
            monto_total=data.monto,
            modo_imputacion="especifica",
            items=[{"tipo": "pago_a_cuenta", "id": None, "monto": str(data.monto)}],
            observaciones=(f"[PAGO RÁPIDO user_id={user.id}] {data.observaciones or ''}".strip()),
            creado_por_id=user.id,
            confirmar_duplicado=True,  # flow rápido, no bloqueamos por ERP duplicate check
        )
        # Setear TC si vino (se persiste por ejecutar_pago como tipo_cambio_override)
        # Step 2: ejecutar pago
        op = ordenes_pago_service.ejecutar_pago(
            db,
            orden_pago_id=op.id,
            caja_id=data.caja_id,
            fecha_pago_real=data.fecha_pago_real,
            user_id=user.id,
            tipo_cambio_override=data.tipo_cambio,
        )

        # Evento extra para distinguir este flow en auditoría
        ordenes_pago_service.registrar_evento_auditoria(
            db,
            op_id=op.id,
            tipo="op_creada_y_pagada_rapido",
            usuario_id=user.id,
            payload={
                "motivo": "Pago rápido sin pedido específico desde tab CC Proveedores.",
                "monto": str(data.monto),
                "moneda": data.moneda,
            },
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        logger.exception("pago_rapido_cc_proveedor falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al ejecutar el pago rápido.") from exc

    _commit_or_rollback(db, operacion="pago_rapido_cc_proveedor")
    db.refresh(op)
    return _op_response_with_pedidos(db, op)


# ──────────────────────────────────────────────────────────────────────────
# Reconciliación
# ──────────────────────────────────────────────────────────────────────────


@router.get(
    "/reconciliacion",
    response_model=list[CCReconciliacionLogResponse],
    summary="Listar corridas de reconciliación CC",
)
def listar_reconciliaciones(
    fecha_desde: Optional[date] = Query(None),
    fecha_hasta: Optional[date] = Query(None),
    estado: Optional[str] = Query(None, description="ok | divergencia"),
    limit: int = Query(200, ge=1, le=1000),
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.ver_cuentas_corrientes")),
) -> list[CCReconciliacionLogResponse]:
    """Logs de reconciliación. REQ-CC-004 + REQ-CC-005."""
    from app.models.cc_reconciliacion_log import CCReconciliacionLog

    condiciones = []
    if fecha_desde is not None:
        condiciones.append(CCReconciliacionLog.fecha_corrida >= fecha_desde)
    if fecha_hasta is not None:
        condiciones.append(CCReconciliacionLog.fecha_corrida <= fecha_hasta)
    if estado is not None:
        if estado not in ("ok", "divergencia"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="estado debe ser 'ok' o 'divergencia'.",
            )
        condiciones.append(CCReconciliacionLog.estado == estado)

    stmt = select(CCReconciliacionLog)
    if condiciones:
        stmt = stmt.where(*condiciones)
    stmt = stmt.order_by(
        CCReconciliacionLog.fecha_corrida.desc(),
        CCReconciliacionLog.id.desc(),
    ).limit(limit)

    logs = list(db.execute(stmt).scalars().all())

    # Batch-enriquecer con proveedor_nombre (1 query WHERE IN).
    proveedor_ids = {int(log.proveedor_id) for log in logs if log.proveedor_id is not None}
    nombres: dict[int, str] = {}
    if proveedor_ids:
        rows = db.execute(select(Proveedor.id, Proveedor.nombre).where(Proveedor.id.in_(proveedor_ids))).all()
        nombres = {int(r[0]): str(r[1]) for r in rows}

    resultado: list[CCReconciliacionLogResponse] = []
    for log in logs:
        resp = CCReconciliacionLogResponse.model_validate(log)
        resp.proveedor_nombre = nombres.get(int(log.proveedor_id)) if log.proveedor_id else None
        resultado.append(resp)
    return resultado


@router.post(
    "/reconciliacion/forzar",
    summary="Forzar corrida manual de reconciliación CC",
)
def forzar_reconciliacion(
    payload: dict[str, Any] = Body(default_factory=dict),
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.gestionar_cuentas_corrientes")),
) -> dict[str, Any]:
    """Corrida manual. REQ-CC-004. Lee tolerancias desde `configuracion`."""
    fecha_corrida = _parse_optional_iso_date((payload or {}).get("fecha"), field="fecha") or date.today()

    # Tolerancias por moneda (COMPRAS-1.15 seed). Fallback 100 ARS / 1 USD.
    from app.schemas.configuracion_compras import leer_configuracion

    tol_ars = leer_configuracion(
        db,
        "compras.cc_reconciliacion_tolerancia_ars",
        default=Decimal("100"),
    )
    tol_usd = leer_configuracion(
        db,
        "compras.cc_reconciliacion_tolerancia_usd",
        default=Decimal("1"),
    )

    try:
        resultado = cc_proveedor_service.reconciliar_diario(
            db,
            fecha_corrida=fecha_corrida,
            tolerancias={"ARS": tol_ars, "USD": tol_usd},
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        db.rollback()
        logger.exception("forzar_reconciliacion falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al reconciliar.") from exc

    _commit_or_rollback(db, operacion="forzar_reconciliacion")
    return resultado


@router.get(
    "/reconciliacion/metricas",
    summary="Métricas de deprecación snapshot CC (R2)",
)
def metricas_reconciliacion(
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.ver_cuentas_corrientes")),
) -> dict[str, Any]:
    """Métricas para evaluar si se cumplen los criterios de deprecación del snapshot ERP.

    Criterios (design §8.2 + proposal R2):
      - `dias_consecutivos_sin_divergencia`: cantidad de días consecutivos
        (desde la última corrida hacia atrás) en los que NO hubo divergencia.
      - `cobertura_porcentaje`: proveedores comparados / proveedores con mov
        en ventana 90 días (ambos derivados de los logs).
      - `criterio_deprecacion`: dict con los 3 flags booleanos del proposal.
    """
    from app.models.cc_reconciliacion_log import CCReconciliacionLog

    # Días consecutivos sin divergencia (desde hoy hacia atrás).
    # One grouped query for the 60-day window — no per-day N+1.
    dias_consecutivos = 0
    hoy = date.today()
    desde_ventana = hoy - timedelta(days=59)
    agg_rows = db.execute(
        select(
            CCReconciliacionLog.fecha_corrida,
            CCReconciliacionLog.estado,
            sa_func.count(),
        )
        .where(CCReconciliacionLog.fecha_corrida >= desde_ventana)
        .group_by(CCReconciliacionLog.fecha_corrida, CCReconciliacionLog.estado)
    ).all()
    por_fecha: dict[date, dict[str, int]] = {}
    for fecha_row, estado_row, cnt in agg_rows:
        bucket = por_fecha.setdefault(fecha_row, {"total": 0, "div": 0})
        n = int(cnt or 0)
        bucket["total"] += n
        if estado_row == CCReconciliacionLog.ESTADO_DIVERGENCIA:
            bucket["div"] += n
    for offset in range(0, 60):
        fecha_check = hoy - timedelta(days=offset)
        bucket = por_fecha.get(fecha_check)
        if not bucket or bucket["total"] == 0:
            break  # dejamos de contar al llegar a un día sin corrida
        if bucket["div"] > 0:
            break
        dias_consecutivos += 1

    # Cobertura: proveedores comparados en últimos 30 días / total con mov
    desde_30 = hoy - timedelta(days=30)
    proveedores_reconciliados = int(
        db.execute(
            select(sa_func.count(sa_func.distinct(CCReconciliacionLog.proveedor_id))).where(
                CCReconciliacionLog.fecha_corrida >= desde_30
            )
        ).scalar_one()
        or 0
    )
    proveedores_activos = len(
        cc_proveedor_service._proveedores_con_movimientos_recientes(
            db,
            ventana_dias=90,
            hasta_fecha=hoy,
        )
    )
    cobertura = (proveedores_reconciliados / proveedores_activos * 100.0) if proveedores_activos > 0 else 0.0

    criterio = {
        "dias_30_sin_divergencia": dias_consecutivos >= 30,
        "cobertura_80_porciento": cobertura >= 80.0,
        "aprobacion_usuarios_clave": False,  # manual — set via admin panel en F6
    }

    return {
        "dias_consecutivos_sin_divergencia": dias_consecutivos,
        "cobertura_porcentaje": round(cobertura, 2),
        "proveedores_reconciliados_30d": proveedores_reconciliados,
        "proveedores_activos_90d": proveedores_activos,
        "criterio_deprecacion": criterio,
    }


# ==========================================================================
# §9.5 — SALE DOCUMENT CATALOG
# ==========================================================================


@router.get(
    "/sale-documents",
    dependencies=[Depends(require_permiso("administracion.ver_ordenes_compra"))],
    response_model=list[SaleDocumentResponse],
    summary="Listar catálogo tb_sale_document con clasificación derivada",
)
def listar_sale_documents(
    db: Session = Depends(get_db),
    _user: Usuario = Depends(get_current_user),
) -> list[SaleDocumentResponse]:
    """Listado completo del catálogo (seed estático, ~67 filas).

    Pide `administracion.ver_ordenes_compra`, el permiso de la solapa Catálogo SD de Compras (su única pantalla).
    """
    sds = list(db.execute(select(SaleDocument).order_by(SaleDocument.sd_id.asc())).scalars().all())
    out: list[SaleDocumentResponse] = []
    for sd in sds:
        try:
            clasificacion = clasificar_documento_compra(sd).value
        except Exception as exc:  # noqa: BLE001
            logger.warning("clasificacion falló para sd_id=%s: %s", sd.sd_id, exc)
            clasificacion = None
        sd_out = SaleDocumentResponse.model_validate(sd)
        sd_out.clasificacion = clasificacion
        out.append(sd_out)
    return out


# El endpoint /sale-documents/faltantes se define ABAJO (preservado de F3).


# ==========================================================================
# Health / smoke gate (COMPRAS-5.9)
# ==========================================================================


@router.get(
    "/health",
    summary="Smoke gate del módulo compras (F5): catálogos poblados + servicios OK",
)
def health_compras(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Verifica quickly que las tablas semilla del módulo están pobladas.

    No requiere auth: pensado como smoke gate antes de arrancar F6 y para
    readiness probes. Retorna counts por catálogo.
    """
    sd_count = int(db.execute(select(sa_func.count()).select_from(SaleDocument)).scalar_one() or 0)

    return {
        "status": "ok" if sd_count > 0 else "warning",
        "module": "compras",
        "services": {
            "pedidos_service": "ok",
            "ordenes_pago_service": "ok",
            "imputaciones_service": "ok",
            "cc_proveedor_service": "ok",
            "etiqueta_retiro_service": "ok",
        },
        "catalogos": {
            "tb_sale_document": sd_count,
        },
    }


# ==========================================================================
# §9.5 — /sale-documents/faltantes (preservado de F3)
# ==========================================================================


@router.get(
    "/sale-documents/faltantes",
    response_model=list[SaleDocumentsFaltantes],
    dependencies=[Depends(require_permiso("administracion.gestionar_ordenes_compra"))],
    summary="Listar sd_id observados en ERP sin entrada en el catálogo local",
)
def listar_sd_ids_faltantes(
    dias: int = Query(
        30,
        ge=1,
        le=365,
        description="Ventana (en días) para buscar sd_id recientes en tb_commercial_transactions.",
    ),
    db: Session = Depends(get_db),
) -> list[SaleDocumentsFaltantes]:
    """
    Retorna `sd_id` que aparecen en `tb_commercial_transactions` en los
    últimos `dias` días pero NO están en `tb_sale_document`.

    Si la lista viene con filas → hay que crear una migration Alembic que
    agregue esos sd_id al seed de `tb_sale_document`, sino el clasificador
    no podrá categorizarlos y afectará el matching ERP (REQ-SDC-007 +
    design §9.5).
    """
    desde = datetime.now() - timedelta(days=dias)

    stmt = text(
        """
        SELECT
            ct.sd_id               AS sd_id,
            COUNT(*)               AS cnt,
            MIN(ct.ct_date)        AS primera_aparicion
        FROM tb_commercial_transactions ct
        WHERE ct.sd_id IS NOT NULL
          AND ct.ct_date >= :desde
          AND ct.sd_id NOT IN (SELECT sd_id FROM tb_sale_document)
        GROUP BY ct.sd_id
        ORDER BY cnt DESC, ct.sd_id ASC
        """
    )
    filas = db.execute(stmt, {"desde": desde}).all()

    if filas:
        logger.warning(
            "sale-documents/faltantes: %d sd_id huérfanos detectados en últimos %d días "
            "(actualizar seed tb_sale_document con una nueva migration)",
            len(filas),
            dias,
        )

    return [
        SaleDocumentsFaltantes(
            sd_id=int(row[0]),
            count=int(row[1]),
            primera_aparicion=row[2],
        )
        for row in filas
    ]


# ==========================================================================
# Batch H — Adjuntos polimórficos (pedidos + OPs)
# ==========================================================================
#
# Layout de endpoints:
#   POST   /pedidos/{id}/adjuntos          ← multipart upload
#   GET    /pedidos/{id}/adjuntos          ← listar
#   POST   /ordenes-pago/{id}/adjuntos     ← multipart upload (OP)
#   GET    /ordenes-pago/{id}/adjuntos     ← listar (OP)
#   GET    /adjuntos/{id}/descargar        ← stream archivo
#   DELETE /adjuntos/{id}                  ← hard-delete
#
# Validaciones: magic bytes (whitelist PDF/JPG/PNG/WebP/DOC(X)/XLS(X)),
# tamaño máximo por archivo definido en settings.COMPRAS_MAX_FILE_SIZE_MB.
# Permisos: ver=ver_ordenes_compra; subir/borrar=gestionar_ordenes_compra.


def _adjunto_response(adj: CompraAdjunto) -> CompraAdjuntoResponse:
    """Serializa un CompraAdjunto incluyendo `subido_por_nombre` sin N+1."""
    subio = getattr(adj, "subido_por", None)
    base = CompraAdjuntoResponse.model_validate(adj)
    return base.model_copy(update={"subido_por_nombre": subio.nombre if subio is not None else None})


@router.post(
    "/pedidos/{pedido_id}/adjuntos",
    response_model=CompraAdjuntoResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Subir adjunto a un pedido (factura/presupuesto/comprobante)",
)
async def subir_adjunto_pedido(
    pedido_id: int,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    tipo: Optional[str] = Form(
        default=None,
        pattern="^(factura|presupuesto|comprobante|otro)$",
    ),
    descripcion: Optional[str] = Form(default=None, max_length=500),
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> CompraAdjuntoResponse:
    """Adjunta un archivo al pedido. Batch H."""
    _obtener_pedido_o_404(db, pedido_id)
    try:
        adj = await compras_adjuntos_service.subir_adjunto(
            db,
            entidad_tipo="pedido_compra",
            entidad_id=pedido_id,
            file=file,
            tipo=tipo,  # type: ignore[arg-type]
            descripcion=descripcion,
            user_id=user.id,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:  # noqa: BLE001 — log + 500 limpio
        db.rollback()
        logger.exception("subir_adjunto_pedido falló: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al subir el adjunto.",
        ) from exc

    _commit_or_rollback(db, operacion="subir_adjunto_pedido")
    db.refresh(adj)
    try:
        _maybe_enqueue_oc_match(db, adj, background_tasks)
    except Exception:
        logger.exception("oc-match hook failed after subir_adjunto_pedido adj_id=%s", adj.id)
        db.rollback()
    return _adjunto_response(adj)


@router.get(
    "/pedidos/{pedido_id}/adjuntos",
    response_model=list[CompraAdjuntoResponse],
    summary="Listar adjuntos de un pedido",
)
def listar_adjuntos_pedido(
    pedido_id: int,
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.ver_ordenes_compra")),
) -> list[CompraAdjuntoResponse]:
    """Lista de adjuntos ordenada por `created_at DESC`. Batch H."""
    _obtener_pedido_o_404(db, pedido_id)
    items = compras_adjuntos_service.listar_adjuntos(db, entidad_tipo="pedido_compra", entidad_id=pedido_id)
    return [_adjunto_response(a) for a in items]


@router.post(
    "/ordenes-pago/{op_id}/adjuntos",
    response_model=CompraAdjuntoResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Subir adjunto a una orden de pago",
)
async def subir_adjunto_op(
    op_id: int,
    file: UploadFile = File(...),
    tipo: Optional[str] = Form(
        default=None,
        pattern="^(factura|presupuesto|comprobante|otro)$",
    ),
    descripcion: Optional[str] = Form(default=None, max_length=500),
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> CompraAdjuntoResponse:
    """Adjunta un archivo a la OP. Batch H."""
    _obtener_op_o_404(db, op_id)
    try:
        adj = await compras_adjuntos_service.subir_adjunto(
            db,
            entidad_tipo="orden_pago",
            entidad_id=op_id,
            file=file,
            tipo=tipo,  # type: ignore[arg-type]
            descripcion=descripcion,
            user_id=user.id,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.exception("subir_adjunto_op falló: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al subir el adjunto.",
        ) from exc

    _commit_or_rollback(db, operacion="subir_adjunto_op")
    db.refresh(adj)
    return _adjunto_response(adj)


@router.get(
    "/ordenes-pago/{op_id}/adjuntos",
    response_model=list[CompraAdjuntoResponse],
    summary="Listar adjuntos de una OP",
)
def listar_adjuntos_op(
    op_id: int,
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.ver_ordenes_compra")),
) -> list[CompraAdjuntoResponse]:
    """Lista de adjuntos ordenada por `created_at DESC`. Batch H."""
    _obtener_op_o_404(db, op_id)
    items = compras_adjuntos_service.listar_adjuntos(db, entidad_tipo="orden_pago", entidad_id=op_id)
    return [_adjunto_response(a) for a in items]


@router.get(
    "/adjuntos/{adjunto_id}/descargar",
    summary="Descargar (o previsualizar inline) un archivo adjunto (auth-gated, no StaticFiles)",
)
def descargar_adjunto(
    adjunto_id: int,
    inline: bool = Query(
        default=False, description="Si true, usa Content-Disposition: inline para vista previa en navegador"
    ),
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.ver_ordenes_compra")),
) -> FileResponse:
    """Devuelve el archivo físico via FileResponse.

    Con ``inline=false`` (default) fuerza descarga (attachment).
    Con ``inline=true`` el navegador puede renderizar el PDF en una pestaña.
    """
    adj = compras_adjuntos_service.obtener_adjunto(db, adjunto_id)
    import os as _os  # noqa: PLC0415

    full_path = _os.path.join(settings.COMPRAS_UPLOADS_DIR, adj.path_archivo)
    if not _os.path.exists(full_path):
        logger.warning(
            "descargar_adjunto: archivo físico ausente id=%s path=%s",
            adj.id,
            full_path,
        )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Archivo no encontrado en disco.",
        )
    disposition = "inline" if inline else "attachment"
    headers = {
        "Content-Disposition": f'{disposition}; filename="{adj.nombre_archivo}"',
    }
    return FileResponse(
        path=full_path,
        media_type=adj.mime_type or "application/octet-stream",
        headers=headers,
    )


@router.delete(
    "/adjuntos/{adjunto_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Eliminar un adjunto (hard-delete, borra archivo físico)",
)
def eliminar_adjunto(
    adjunto_id: int,
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> Response:
    """Hard-delete del adjunto (archivo + registro). Batch H."""
    try:
        compras_adjuntos_service.eliminar_adjunto(db, adjunto_id=adjunto_id)
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.exception("eliminar_adjunto falló: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al eliminar el adjunto.",
        ) from exc

    _commit_or_rollback(db, operacion="eliminar_adjunto")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ==========================================================================
# OC-match jobs (pedido adjunto trigger — Phase 2)
# ==========================================================================
#
# GET  /oc-match/jobs
# GET  /oc-match/jobs/{id}
# POST /oc-match/jobs/{id}/retry
# POST /oc-match/jobs/{id}/refresh-doc-refs
# GET  /oc-match/jobs/{id}/excel
# Permisos: ver=ver_ordenes_compra; retry/refresh-doc-refs=gestionar_ordenes_compra.
# Sin rama deposito.

_OC_MATCH_STATUSES = frozenset({"queued", "running", "done", "error", "skipped"})
_OC_MATCH_LIST_DEFAULT = ("queued", "running", "done", "error")


def _oc_match_pedido_numero(job: OcMatchJob) -> Optional[str]:
    return getattr(getattr(job, "pedido", None), "numero", None)


def _oc_match_job_response(job: OcMatchJob) -> OcMatchJobResponse:
    base = OcMatchJobResponse.model_validate(job)
    return base.model_copy(
        update={
            "retryable": job.status == OcMatchJob.STATUS_ERROR,
            "pedido_numero": _oc_match_pedido_numero(job),
        }
    )


def _oc_match_job_detalle(job: OcMatchJob) -> OcMatchJobDetalle:
    base = OcMatchJobDetalle.model_validate(job)
    return base.model_copy(
        update={
            "retryable": job.status == OcMatchJob.STATUS_ERROR,
            "pedido_numero": _oc_match_pedido_numero(job),
        }
    )


def _maybe_enqueue_oc_match(
    db: Session,
    adj: CompraAdjunto,
    background_tasks: BackgroundTasks,
) -> None:
    """MIME-gate + persist job after adjunto commit. Never fails the 201."""
    if not settings.COMPRAS_OC_MATCH_ENABLED:
        return
    import os as _os  # noqa: PLC0415

    full_path = _os.path.join(settings.COMPRAS_UPLOADS_DIR, adj.path_archivo)
    try:
        with open(full_path, "rb") as fh:
            content = fh.read()
    except OSError:
        logger.warning("oc-match hook: cannot read adjunto id=%s path=%s", adj.id, full_path)
        return
    result = enqueue_oc_match(
        db,
        pedido_id=int(adj.entidad_id),
        attachment_id=int(adj.id),
        filename=adj.nombre_archivo,
        content=content,
        content_type=adj.mime_type,
    )
    db.commit()
    if result.scheduled:
        background_tasks.add_task(process_oc_match_job, result.job.id)


def _parse_oc_match_statuses(raw: Optional[str]) -> tuple[str, ...]:
    if raw is None or not raw.strip():
        return _OC_MATCH_LIST_DEFAULT
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    invalid = [p for p in parts if p not in _OC_MATCH_STATUSES]
    if invalid:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"status inválido: {', '.join(invalid)}",
        )
    return tuple(parts)


def _obtener_oc_match_job_o_404(
    db: Session,
    job_id: int,
    *,
    empresa_id: Optional[int] = None,
) -> OcMatchJob:
    stmt = (
        select(OcMatchJob)
        .options(joinedload(OcMatchJob.renglones), joinedload(OcMatchJob.pedido))
        .where(OcMatchJob.id == job_id)
    )
    if empresa_id is not None:
        stmt = stmt.join(PedidoCompra, OcMatchJob.pedido_id == PedidoCompra.id).where(
            PedidoCompra.empresa_id == empresa_id
        )
    job = db.execute(stmt).unique().scalar_one_or_none()
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"OC-match job id={job_id} no encontrado.",
        )
    return job


@router.get(
    "/oc-match/jobs",
    response_model=OcMatchJobPaginated,
    summary="Listar jobs de OC-match",
)
def listar_oc_match_jobs(
    status: Optional[str] = Query(None, description="queued|running|done|error|skipped (coma)"),
    empresa_id: Optional[int] = Query(None, ge=1, description="Filtro opcional por empresa del pedido"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.ver_ordenes_compra")),
) -> OcMatchJobPaginated:
    """
    Lista todos los jobs (mismo alcance que listar pedidos con el permiso).

    ``empresa_id`` es un filtro opcional (join a ``pedidos_compra``), no ACL
    por usuario. Reclaim de jobs ``running`` > 45 min en ``started_at``
    antes de serializar.
    """
    reclaim_stale_running(db)
    db.commit()
    statuses = _parse_oc_match_statuses(status)
    stmt = select(OcMatchJob).options(joinedload(OcMatchJob.pedido)).where(OcMatchJob.status.in_(statuses))
    if empresa_id is not None:
        stmt = stmt.join(PedidoCompra, OcMatchJob.pedido_id == PedidoCompra.id).where(
            PedidoCompra.empresa_id == empresa_id
        )
    stmt = stmt.order_by(OcMatchJob.created_at.desc(), OcMatchJob.id.desc())
    items, total = _paginate(db, stmt, page=page, page_size=page_size)
    return OcMatchJobPaginated(
        items=[_oc_match_job_response(job) for job in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/oc-match/jobs/{job_id}",
    response_model=OcMatchJobDetalle,
    summary="Detalle de un job de OC-match",
)
def obtener_oc_match_job(
    job_id: int,
    empresa_id: Optional[int] = Query(None, ge=1, description="Si se pasa, 404 si el pedido no es de esa empresa"),
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.ver_ordenes_compra")),
) -> OcMatchJobDetalle:
    """Detalle + renglones. Reclaim 45 min en ``started_at`` antes de serializar."""
    reclaim_stale_running(db)
    db.commit()
    job = _obtener_oc_match_job_o_404(db, job_id, empresa_id=empresa_id)
    return _oc_match_job_detalle(job)


@router.post(
    "/oc-match/jobs/{job_id}/retry",
    response_model=OcMatchJobResponse,
    summary="Reencolar un job OC-match en error",
)
def reintentar_oc_match_job(
    job_id: int,
    background_tasks: BackgroundTasks,
    payload: OcMatchRetryRequest = Body(default_factory=OcMatchRetryRequest),
    empresa_id: Optional[int] = Query(None, ge=1, description="Si se pasa, 404 si el pedido no es de esa empresa"),
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> OcMatchJobResponse:
    """Solo status error (tras reclaim). 409 si no es reintentable. Empty POST = no refresh."""
    reclaim_stale_running(db)
    db.commit()
    job = _obtener_oc_match_job_o_404(db, job_id, empresa_id=empresa_id)
    try:
        job = queue_retry(db, job, refrescar_doc_refs=payload.refrescar_doc_refs)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="El job no es reintentable.",
        ) from None
    _commit_or_rollback(db, operacion="reintentar_oc_match_job")
    background_tasks.add_task(process_oc_match_job, job.id)
    return _oc_match_job_response(job)


@router.post(
    "/oc-match/jobs/{job_id}/refresh-doc-refs",
    response_model=OcMatchJobResponse,
    summary="Re-extraer Factura/s y Pedido/s sin rematch",
)
def refrescar_oc_match_doc_refs(
    job_id: int,
    background_tasks: BackgroundTasks,
    empresa_id: Optional[int] = Query(None, ge=1, description="Si se pasa, 404 si el pedido no es de esa empresa"),
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> OcMatchJobResponse:
    """Extract-only refresh. Empty body. 409 unless status is done|error after reclaim.

    Never calls queue_retry. Does not rematch, regenerate Excel, or mutate
    job status / renglones / acta. HTTP returns immediately.
    """
    reclaim_stale_running(db)
    db.commit()
    job = _obtener_oc_match_job_o_404(db, job_id, empresa_id=empresa_id)
    if job.status not in (OcMatchJob.STATUS_DONE, OcMatchJob.STATUS_ERROR):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="El job no admite actualizar Factura/s y Pedido/s.",
        )
    background_tasks.add_task(refresh_doc_refs_job, job.id)
    return _oc_match_job_response(job)


@router.get(
    "/oc-match/jobs/{job_id}/excel",
    summary="Descargar Excel carga-masiva de un job OC-match",
)
def descargar_oc_match_excel(
    job_id: int,
    empresa_id: Optional[int] = Query(None, ge=1, description="Si se pasa, 404 si el pedido no es de esa empresa"),
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.ver_ordenes_compra")),
) -> FileResponse:
    """FileResponse of the persisted GBP xlsx. Requires ver_ordenes_compra."""
    import os as _os  # noqa: PLC0415

    job = _obtener_oc_match_job_o_404(db, job_id, empresa_id=empresa_id)
    rel = (job.excel_rel_path or "").strip()
    if not rel:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="El job no tiene Excel generado.",
        )
    full_path = _os.path.join(settings.COMPRAS_OC_MATCH_DIR, rel)
    if not _os.path.exists(full_path):
        logger.warning(
            "oc-match excel ausente job_id=%s path=%s",
            job.id,
            full_path,
        )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Archivo Excel no encontrado en disco.",
        )
    filename = _os.path.basename(rel)
    return FileResponse(
        path=full_path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ==========================================================================
# Batch I — Vincular factura del ERP al pedido (manual) + ajuste monto
# ==========================================================================
#
# Flujo:
#   GET  /pedidos/{id}/facturas-candidatas  → lista facturas vigentes del proveedor
#                                             sin vincular a otros pedidos.
#   POST /pedidos/{id}/vincular-factura     → vincula (opcionalmente ajusta monto).
#   POST /pedidos/{id}/desvincular-factura  → limpia ct_transaction_id.


@router.get(
    "/pedidos/{pedido_id}/facturas-candidatas",
    response_model=list[FacturaCandidataResponse],
    summary="Listar facturas del ERP candidatas a vincular al pedido",
)
def listar_facturas_candidatas(
    pedido_id: int,
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> list[FacturaCandidataResponse]:
    """
    Devuelve facturas vigentes del ERP (v_facturas_compra_vigentes) para el
    `supp_id` del proveedor del pedido, excluyendo solo las ya vinculadas a
    ESTE pedido (M:N: CTs de otros pedidos siguen siendo candidatas).

    Si el proveedor no tiene `supp_id` ERP → lista vacía (y log WARNING).

    Batch I.2.
    """
    pedido = _obtener_pedido_o_404(db, pedido_id)
    supp_id = db.execute(
        text("SELECT supp_id FROM proveedores WHERE id = :pid"),
        {"pid": pedido.proveedor_id},
    ).scalar_one_or_none()
    if supp_id is None:
        logger.warning(
            "facturas-candidatas: proveedor_id=%s sin supp_id ERP → lista vacía",
            pedido.proveedor_id,
        )
        return []

    stmt = text(
        """
        SELECT v.ct_transaction,
               v.ct_docnumber,
               v.ct_date,
               v.ct_total,
               v.curr_id_transaction
        FROM v_facturas_compra_vigentes v
        WHERE v.supp_id = :supp_id
          AND v.ct_transaction NOT IN (
              SELECT f.ct_transaction_id
              FROM pedido_compra_facturas f
              WHERE f.pedido_id = :pedido_id
              UNION
              SELECT p.ct_transaction_id
              FROM pedidos_compra p
              WHERE p.id = :pedido_id
                AND p.ct_transaction_id IS NOT NULL
          )
        ORDER BY v.ct_date DESC NULLS LAST, v.ct_transaction DESC
        LIMIT 100
        """
    )
    filas = db.execute(stmt, {"supp_id": int(supp_id), "pedido_id": pedido.id}).all()
    return [
        FacturaCandidataResponse(
            ct_transaction=int(row[0]),
            ct_docnumber=str(row[1] or ""),
            ct_date=row[2],
            ct_total=Decimal(str(row[3] or 0)),
            curr_id_transaction=int(row[4]) if row[4] is not None else None,
        )
        for row in filas
    ]


@router.post(
    "/pedidos/{pedido_id}/vincular-factura",
    response_model=PedidoCompraResponse,
    summary="Vincular factura ERP al pedido (opcional: ajustar monto)",
)
def vincular_factura_pedido(
    pedido_id: int,
    body: VincularFacturaRequest,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> PedidoCompraResponse:
    """
    Vincula manualmente un pedido a una ct del ERP.

    Si `body.ajustar_monto=True`:
      - Requiere permiso adicional `administracion.ajustar_monto_pedido`.
      - Requiere `body.nuevo_monto` y `body.motivo_ajuste`.
      - Crea un movimiento `ajuste` en CC por la diferencia.

    Si `body.ajustar_monto=False`: solo setea `ct_transaction_id`.

    Batch I.3.
    """
    try:
        if body.ajustar_monto:
            # Permiso adicional — import inline para evitar duplicar import arriba.
            from app.services.permisos_service import PermisosService  # noqa: PLC0415

            if not PermisosService(db).tiene_permiso(user, "administracion.ajustar_monto_pedido"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=(
                        "Sin permiso: administracion.ajustar_monto_pedido "
                        "(requerido para ajustar el monto del pedido al vincular factura)."
                    ),
                )
            if body.nuevo_monto is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="ajustar_monto=true requiere 'nuevo_monto'.",
                )
            if not body.motivo_ajuste:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="ajustar_monto=true requiere 'motivo_ajuste' no vacío.",
                )
            pedido = pedidos_service.ajustar_monto_con_factura(
                db,
                pedido_id=pedido_id,
                ct_transaction=body.ct_transaction,
                nuevo_monto=body.nuevo_monto,
                motivo=body.motivo_ajuste,
                user_id=user.id,
            )
        else:
            pedido = pedidos_service.vincular_factura(
                db,
                pedido_id=pedido_id,
                ct_transaction=body.ct_transaction,
                user_id=user.id,
            )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=SELL_IN_OCUPADO) from exc
        logger.exception("vincular_factura_pedido falló: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al vincular la factura.",
        ) from exc

    _commit_or_rollback(db, operacion="vincular_factura_pedido")
    db.refresh(pedido)
    return _pedido_response(pedido)


@router.post(
    "/pedidos/{pedido_id}/desvincular-factura",
    response_model=PedidoCompraResponse,
    summary="Desvincular factura ERP del pedido (no revierte ajustes previos)",
)
def desvincular_factura_pedido(
    pedido_id: int,
    ct_transaction: Optional[int] = Query(
        None,
        description="CT to unlink; required when the pedido has more than one factura",
    ),
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> PedidoCompraResponse:
    """Remove one ERP invoice link (M:N). CC adjustments are NOT reverted. Batch I.4."""
    try:
        pedido = pedidos_service.desvincular_factura(
            db,
            pedido_id=pedido_id,
            user_id=user.id,
            ct_transaction=ct_transaction,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=SELL_IN_OCUPADO) from exc
        logger.exception("desvincular_factura_pedido falló: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al desvincular la factura.",
        ) from exc

    _commit_or_rollback(db, operacion="desvincular_factura_pedido")
    db.refresh(pedido)
    return _pedido_response(pedido)


# ==========================================================================
# Batch J — Vincular OC del ERP al pedido (Slice 1)
# ==========================================================================
#
# Flujo Slice 1:
#   GET    /pedidos/{id}/oc-candidatas       → lista OCs pendientes del proveedor
#   POST   /pedidos/{id}/vincular-oc         → INSERT relation + first-link cache
#   DELETE /pedidos/{id}/desvincular-oc      → limpia relation + las 3 cols oc_*
#   GET    /pedidos/{id}/orden-compra/detalle → desglose por depósito (read-only)
#
# Todos requieren `administracion.gestionar_ordenes_compra`.
# ERP tables are READ-ONLY throughout.


@router.get(
    "/pedidos/{pedido_id}/oc-candidatas",
    response_model=list[OCCandidataResponse],
    summary="Listar OCs del ERP candidatas a vincular al pedido",
)
def listar_oc_candidatas(
    pedido_id: int,
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> list[OCCandidataResponse]:
    """
    Returns pending OC candidates from the ERP for the pedido's supplier.

    CRITERION-PENDIENTE: OC has at least one unprocessed line
    (bool_and(COALESCE(pod_isprocessed, FALSE)) = FALSE).
    Excludes OCs already linked to other pedidos.

    Returns empty list if the proveedor has no supp_id ERP mapping.

    Batch J.1.
    """
    return oc_ingresos_service.get_oc_candidatas(db, pedido_id=pedido_id)


@router.post(
    "/pedidos/{pedido_id}/vincular-oc",
    response_model=PedidoCompraResponse,
    summary="Vincular OC del ERP al pedido",
)
def vincular_oc_pedido(
    pedido_id: int,
    body: VincularOCRequest,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> PedidoCompraResponse:
    """
    Links the specified ERP OC (oc_comp_id, oc_bra_id, oc_poh_id) to the pedido.

    Validates:
      - Pedido exists (404).
      - Pedido tipo=servicio (409). Duplicate triple (409).
      - OC exists in tb_purchase_order_header (404).
      - OC supp_id matches pedido proveedor supp_id (409 supplier mismatch).
      - OC satisfies CRITERION-PENDIENTE (409 if all lines processed).

    Returns the updated pedido summary.

    Batch J.2.
    """
    try:
        pedido = pedidos_service.vincular_oc(
            db,
            pedido_id=pedido_id,
            oc_comp_id=body.oc_comp_id,
            oc_bra_id=body.oc_bra_id,
            oc_poh_id=body.oc_poh_id,
            user_id=user.id,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=SELL_IN_OCUPADO) from exc
        logger.exception("vincular_oc_pedido falló: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al vincular la OC.",
        ) from exc

    _commit_or_rollback(db, operacion="vincular_oc_pedido")
    db.refresh(pedido)
    return _pedido_response(pedido)


@router.delete(
    "/pedidos/{pedido_id}/desvincular-oc",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Desvincular OC del pedido",
)
def desvincular_oc_pedido(
    pedido_id: int,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> Response:
    """
    Clears the three oc_* columns on the pedido.

    Blocked if confirmed ingresos exist (Slice 2 table pedido_compra_ingresos).
    Returns HTTP 204 No Content on success.

    Batch J.3.
    """
    try:
        pedidos_service.desvincular_oc(db, pedido_id=pedido_id, user_id=user.id)
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=SELL_IN_OCUPADO) from exc
        logger.exception("desvincular_oc_pedido falló: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al desvincular la OC.",
        ) from exc

    _commit_or_rollback(db, operacion="desvincular_oc_pedido")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/pedidos/{pedido_id}/orden-compra/detalle",
    response_model=OrdenCompraDetalleResponse,
    summary="Desglose por depósito de la OC vinculada al pedido",
)
def orden_compra_detalle(
    pedido_id: int,
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> OrdenCompraDetalleResponse:
    """
    Returns the per-depot line breakdown of the OC linked to the pedido.

    Reads live from tb_purchase_order_detail JOIN tb_storage (read-only).
    Requires the pedido to have a linked OC (409 otherwise).

    Batch J.4.
    """
    return oc_ingresos_service.get_orden_compra_detalle(db, pedido_id=pedido_id)


@router.post(
    "/pedidos/{pedido_id}/ocs/sync",
    response_model=SyncOcResponse,
    summary="Sincronizar OC(s) vinculadas al espejo GBP",
)
def sync_ocs_pedido(
    pedido_id: int,
    body: SyncOcRequest | None = None,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> SyncOcResponse:
    """Pull linked OC header/detail from gbp-parser into tb_purchase_order_*, in any pedido state.

    Body optional: omit to sync every linked OC; pass a triple to sync one.
    Requires gestionar_ordenes_compra; a controlled pedido (controlado / con_faltantes) also needs
    actualizar_oc_controlada (403 otherwise). Only lines that changed in GBP are written. Recepciones are never touched
    (append-only): raised quantities become pending (a controlado pedido goes back to receiving); a quantity lowered
    below what was received, or a deleted line with receipts, leaves the excess as sobrante. Returns the changed lines
    per OC and audits them in compras_eventos.
    """
    payload = body or SyncOcRequest()
    try:
        synced = oc_mirror_sync_service.sync_ocs_for_pedido(
            db,
            pedido_id=pedido_id,
            usuario=user,
            oc_comp_id=payload.oc_comp_id,
            oc_bra_id=payload.oc_bra_id,
            oc_poh_id=payload.oc_poh_id,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.exception("sync_ocs_pedido falló: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al sincronizar la OC.",
        ) from exc

    _commit_or_rollback(db, operacion="sync_ocs_pedido")
    return SyncOcResponse(synced=[SyncOcTripleResult.model_validate(row) for row in synced])


@router.patch(
    "/pedidos/{pedido_id}/sobrantes/{sobrante_id}",
    response_model=SobranteResponse,
    summary="Corregir el sobrante de una línea de OC",
)
def editar_sobrante(
    pedido_id: int,
    sobrante_id: int,
    body: SobranteUpdateRequest,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso(PERMISO_ACTUALIZAR_OC_CONTROLADA)),
) -> SobranteResponse:
    """Set the sobrante of an OC line (units received above a quantity GBP lowered). Depósito cannot (owner, 15/12):
    requires actualizar_oc_controlada. Audited in compras_eventos (sobrante_modificado)."""
    try:
        fila = oc_sobrantes_service.fijar_sobrante_de_pedido(
            db, pedido_id=pedido_id, sobrante_id=sobrante_id, cantidad=body.cantidad, usuario=user
        )
        respuesta = SobranteResponse.model_validate(fila)
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.exception("editar_sobrante falló: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Error al corregir el sobrante."
        ) from exc
    _commit_or_rollback(db, operacion="editar_sobrante")
    return respuesta


@router.delete(
    "/pedidos/{pedido_id}/sobrantes/{sobrante_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    summary="Quitar el sobrante de una línea de OC",
)
def borrar_sobrante(
    pedido_id: int,
    sobrante_id: int,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso(PERMISO_ACTUALIZAR_OC_CONTROLADA)),
) -> None:
    """Delete the sobrante of an OC line. Depósito cannot (owner, 15/12): requires actualizar_oc_controlada.
    Audited in compras_eventos (sobrante_modificado)."""
    try:
        oc_sobrantes_service.fijar_sobrante_de_pedido(
            db, pedido_id=pedido_id, sobrante_id=sobrante_id, cantidad=Decimal("0"), usuario=user
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.exception("borrar_sobrante falló: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Error al quitar el sobrante."
        ) from exc
    _commit_or_rollback(db, operacion="borrar_sobrante")


# ==========================================================================
# Compras v2 — NCs locales
# ==========================================================================
#
# Layout:
#   GET    /ncs-locales                                 → paginado + filtros
#   GET    /ncs-locales/{id}                            → detalle (eventos + imps)
#   POST   /ncs-locales                                 → crear (gestionar)
#   PUT    /ncs-locales/{id}                            → editar (solo borrador)
#   POST   /ncs-locales/{id}/enviar-aprobacion          → transición
#   POST   /ncs-locales/{id}/aprobar                    → permiso aprobar_ncs_locales
#   POST   /ncs-locales/{id}/rechazar                   → body {accion, motivo}
#   POST   /ncs-locales/{id}/reabrir                    → desde rechazado
#   POST   /ncs-locales/{id}/cancelar                   → con motivo si aprobado
#   GET    /ncs-locales/{id}/eventos                    → log de auditoría
#   GET    /ncs-locales/{id}/candidatas-erp             → NCs ERP del proveedor
#   POST   /ncs-locales/{id}/vincular-factura           → vincular ± ajuste
#   POST   /ncs-locales/{id}/desvincular-factura        → limpiar ct_transaction_id
#   POST   /ncs-locales/{id}/aplicar                    → imputar a pedido/factura/saldo
#   POST   /ncs-locales/{id}/adjuntos                   → upload (gestionar)
#   GET    /ncs-locales/{id}/adjuntos                   → listar


def _obtener_nc_o_404(db: Session, nc_id: int) -> NotaCreditoLocal:
    nc = db.get(NotaCreditoLocal, nc_id)
    if nc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"NC local id={nc_id} no encontrada.",
        )
    return nc


def _nc_local_response(
    nc: NotaCreditoLocal,
    *,
    saldo_pendiente: Optional[Decimal] = None,
) -> NotaCreditoLocalResponse:
    """Serializa NC local con nombres derivados + saldo opcional."""
    emp = getattr(nc, "empresa", None)
    prov = getattr(nc, "proveedor", None)
    base = NotaCreditoLocalResponse.model_validate(nc)
    return base.model_copy(
        update={
            "empresa_nombre": emp.nombre if emp is not None else None,
            "proveedor_nombre": prov.nombre if prov is not None else None,
            "saldo_pendiente": saldo_pendiente,
        }
    )


@router.get(
    "/ncs-locales",
    response_model=NotaCreditoLocalPaginated,
    summary="Listar NCs locales con filtros y paginación",
)
def listar_ncs_locales(
    estado: Optional[str] = Query(None),
    proveedor_id: Optional[int] = Query(None, ge=1),
    empresa_id: Optional[int] = Query(None, ge=1),
    desde: Optional[date] = Query(None),
    hasta: Optional[date] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.ver_ordenes_compra")),
) -> NotaCreditoLocalPaginated:
    """Lista paginada de NCs locales (compras v2)."""
    condiciones = []
    if estado is not None:
        condiciones.append(NotaCreditoLocal.estado == estado)
    if proveedor_id is not None:
        condiciones.append(NotaCreditoLocal.proveedor_id == proveedor_id)
    if empresa_id is not None:
        condiciones.append(NotaCreditoLocal.empresa_id == empresa_id)
    if desde is not None:
        condiciones.append(NotaCreditoLocal.created_at >= datetime.combine(desde, datetime.min.time()))
    if hasta is not None:
        condiciones.append(NotaCreditoLocal.created_at <= datetime.combine(hasta, datetime.max.time()))

    stmt = select(NotaCreditoLocal).options(
        joinedload(NotaCreditoLocal.empresa),
        joinedload(NotaCreditoLocal.proveedor),
    )
    if condiciones:
        stmt = stmt.where(*condiciones)
    stmt = stmt.order_by(NotaCreditoLocal.created_at.desc(), NotaCreditoLocal.id.desc())

    items, total = _paginate(db, stmt, page=page, page_size=page_size)

    # Calcular saldo pendiente solo para NCs en estados aplicables
    # (aprobado / aplicada_parcial). Para listados rápidos: 1 query agregada
    # por NC en esos estados (típicamente N pequeño en una página).
    responses: list[NotaCreditoLocalResponse] = []
    for nc in items:
        saldo: Optional[Decimal] = None
        if nc.estado in {"aprobado", "aplicada_parcial", "aplicada"}:
            saldo = ncs_locales_service.calcular_saldo_pendiente(db, nc.id)
        responses.append(_nc_local_response(nc, saldo_pendiente=saldo))

    return NotaCreditoLocalPaginated(
        items=responses,
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/ncs-locales/disponibles",
    response_model=list[NCDisponibleSummary],
    summary="NCs locales con saldo disponible para imputar (por proveedor)",
)
def listar_ncs_disponibles(
    proveedor_id: int = Query(..., ge=1, description="ID del proveedor"),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.ver_ordenes_compra")),
) -> list[NCDisponibleSummary]:
    """NCs locales del proveedor en estados `aprobado` / `aplicada_parcial`
    con saldo pendiente > 0 (FR-007).

    El saldo NO está persistido en `NotaCreditoLocal` — se calcula como
    `monto - (imps no-reversal - imps reversal)`. Para evitar N+1, se hace
    UN batch query agregada sobre `imputaciones` con `GROUP BY origen_id`.

    Orden: `created_at DESC, id DESC` (NFR-002 — recientes primero).

    Como el `saldo > 0` se aplica POST-fetch (no en SQL — requiere agregación
    derivada), la página devuelta puede tener menos de `limit` filas si hay
    NCs con saldo=0 en el rango. Aceptable v1 (proveedores típicos < 50 NCs).

    Filtros aplicados:
      - `proveedor_id` (requerido, 422 si falta).
      - `estado IN ('aprobado','aplicada_parcial')`.
      - `saldo_pendiente > 0` (post-filter).
    """
    _obtener_proveedor_o_404(db, proveedor_id)

    candidatas = list(
        db.execute(
            select(NotaCreditoLocal)
            .where(
                NotaCreditoLocal.proveedor_id == proveedor_id,
                NotaCreditoLocal.estado.in_(("aprobado", "aplicada_parcial")),
            )
            .order_by(NotaCreditoLocal.created_at.desc(), NotaCreditoLocal.id.desc())
            .offset(offset)
            .limit(limit)
        )
        .scalars()
        .all()
    )
    if not candidatas:
        return []

    # Batch: saldo neto por NC = SUM(no-reversal) - SUM(reversal). Una sola
    # query agregada con case() (mismo patrón que calcular_saldos_pendientes_batch).
    #
    # Lectura ORIGIN-SIDE (compras_038): se agrega la pata ORIGEN, igual que
    # `ncs_locales_service.calcular_saldo_pendiente`. Este panel es justamente
    # el que mostraría saldos inflados si sumara la pata destino en cross-moneda.
    from sqlalchemy import case  # noqa: PLC0415

    from app.services.imputaciones_service import monto_origen_efectivo  # noqa: PLC0415

    nc_ids = [nc.id for nc in candidatas]
    consumido = monto_origen_efectivo()
    signed_sum = sa_func.sum(
        case(
            (Imputacion.es_reversal.is_(True), -consumido),
            else_=consumido,
        )
    )
    rows = db.execute(
        select(Imputacion.origen_id, signed_sum)
        .where(
            Imputacion.origen_tipo == "nota_credito_local",
            Imputacion.origen_id.in_(nc_ids),
        )
        .group_by(Imputacion.origen_id)
    ).all()
    imputado_por_nc: dict[int, Decimal] = {int(oid): Decimal(total or 0) for oid, total in rows}

    resultado: list[NCDisponibleSummary] = []
    for nc in candidatas:
        saldo = Decimal(nc.monto) - imputado_por_nc.get(int(nc.id), Decimal(0))
        if saldo <= 0:
            continue
        resultado.append(
            NCDisponibleSummary(
                id=int(nc.id),
                numero=nc.numero,
                fecha=nc.created_at.date() if nc.created_at is not None else nc.fecha_emision,
                importe=Decimal(nc.monto),
                moneda=nc.moneda,
                tipo_cambio=nc.tipo_cambio,
                saldo_pendiente=saldo,
                estado=nc.estado,
            )
        )
    return resultado


@router.get(
    "/ncs-locales/{nc_id}",
    response_model=NotaCreditoLocalDetalle,
    summary="Detalle de NC local con eventos + imputaciones + saldo",
)
def obtener_nc_local(
    nc_id: int,
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.ver_ordenes_compra")),
) -> NotaCreditoLocalDetalle:
    """Detalle completo de una NC local."""
    nc = db.execute(
        select(NotaCreditoLocal)
        .options(
            joinedload(NotaCreditoLocal.empresa),
            joinedload(NotaCreditoLocal.proveedor),
        )
        .where(NotaCreditoLocal.id == nc_id)
    ).scalar_one_or_none()
    if nc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"NC local id={nc_id} no encontrada.",
        )

    eventos = list(
        db.execute(
            select(CompraEvento)
            .where(
                CompraEvento.entidad_tipo == CompraEvento.ENTIDAD_TIPO_NC_LOCAL,
                CompraEvento.entidad_id == nc.id,
            )
            .order_by(CompraEvento.created_at.desc(), CompraEvento.id.desc())
        )
        .scalars()
        .all()
    )
    imputaciones = list(
        db.execute(
            select(Imputacion)
            .where(
                Imputacion.origen_tipo == "nota_credito_local",
                Imputacion.origen_id == nc.id,
            )
            .order_by(Imputacion.created_at.asc(), Imputacion.id.asc())
        )
        .scalars()
        .all()
    )

    saldo = ncs_locales_service.calcular_saldo_pendiente(db, nc.id)

    emp = getattr(nc, "empresa", None)
    prov = getattr(nc, "proveedor", None)
    detalle = NotaCreditoLocalDetalle.model_validate(nc)
    detalle = detalle.model_copy(
        update={
            "empresa_nombre": emp.nombre if emp is not None else None,
            "proveedor_nombre": prov.nombre if prov is not None else None,
            "saldo_pendiente": saldo,
        }
    )
    detalle.eventos = [CompraEventoResponse.model_validate(e) for e in eventos]
    detalle.imputaciones = _enriquecer_imputaciones(db, list(imputaciones))
    return detalle


@router.post(
    "/ncs-locales",
    response_model=NotaCreditoLocalResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Crear NC local en estado borrador",
)
def crear_nc_local(
    data: NotaCreditoLocalCreate,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> NotaCreditoLocalResponse:
    """Crea NC local en `borrador`."""
    try:
        nc = ncs_locales_service.crear(
            db,
            empresa_id=data.empresa_id,
            proveedor_id=data.proveedor_id,
            tipo=data.tipo,  # F2 — ND ('debito') or NC ('credito')
            moneda=data.moneda,  # type: ignore[arg-type]
            monto=data.monto,
            tipo_cambio=data.tipo_cambio,
            fecha_emision=data.fecha_emision,
            numero_nc_proveedor=data.numero_nc_proveedor,
            motivo=data.motivo,
            observaciones=data.observaciones,
            creado_por_id=user.id,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        logger.exception("crear_nc_local falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al crear la NC local.") from exc

    _commit_or_rollback(db, operacion="crear_nc_local")
    db.refresh(nc)
    return _nc_local_response(nc)


@router.put(
    "/ncs-locales/{nc_id}",
    response_model=NotaCreditoLocalResponse,
    summary="Editar NC local (solo en estado borrador)",
)
def editar_nc_local(
    nc_id: int,
    data: NotaCreditoLocalUpdate,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> NotaCreditoLocalResponse:
    """Edita NC local. Solo borrador admite cambios."""
    campos = data.model_dump(exclude_unset=True, exclude_none=True)
    try:
        nc = ncs_locales_service.editar(db, nc_id=nc_id, user_id=user.id, **campos)
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        logger.exception("editar_nc_local falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al editar la NC local.") from exc

    _commit_or_rollback(db, operacion="editar_nc_local")
    db.refresh(nc)
    return _nc_local_response(nc)


def _transicionar_nc_y_commit(
    db: Session,
    *,
    nc_id: int,
    accion: str,
    user_id: int,
    operacion: str,
    motivo: Optional[str] = None,
) -> NotaCreditoLocal:
    """Wrapper común para transiciones de NC: delega + commit/rollback."""
    try:
        nc = ncs_locales_service.transicionar(
            db,
            nc_id=nc_id,
            accion=accion,
            user_id=user_id,
            motivo=motivo,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=PAGO_OCUPADO) from exc
        logger.exception("%s falló: %s", operacion, exc)
        raise HTTPException(status_code=500, detail=f"Error en transición {accion}.") from exc

    _commit_or_rollback(db, operacion=operacion)
    db.refresh(nc)
    return nc


@router.post(
    "/ncs-locales/{nc_id}/enviar-aprobacion",
    response_model=NotaCreditoLocalResponse,
    summary="Enviar NC a aprobación (borrador → pendiente_aprobacion)",
)
def enviar_nc_a_aprobacion(
    nc_id: int,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> NotaCreditoLocalResponse:
    """Transición borrador → pendiente_aprobacion."""
    nc = _transicionar_nc_y_commit(
        db,
        nc_id=nc_id,
        accion="enviar_aprobacion",
        user_id=user.id,
        operacion="enviar_nc_aprobacion",
    )
    return _nc_local_response(nc)


@router.post(
    "/ncs-locales/{nc_id}/aprobar",
    response_model=NotaCreditoLocalResponse,
    summary="Aprobar NC local — permiso crítico aprobar_ncs_locales",
)
def aprobar_nc_local(
    nc_id: int,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.aprobar_ncs_locales")),
) -> NotaCreditoLocalResponse:
    """Aprobación — permiso separado de pedidos (separación de funciones).

    NO impacta CC al aprobar (decisión T.6 — la NC es crédito disponible).
    """
    nc = _transicionar_nc_y_commit(
        db,
        nc_id=nc_id,
        accion="aprobar",
        user_id=user.id,
        operacion="aprobar_nc_local",
    )
    return _nc_local_response(nc)


@router.post(
    "/ncs-locales/{nc_id}/rechazar",
    response_model=NotaCreditoLocalResponse,
    summary="Rechazar NC local (accion: devolver_a_borrador | cancelar_definitivo)",
)
def rechazar_nc_local(
    nc_id: int,
    payload: dict[str, Any] = Body(...),
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.aprobar_ncs_locales")),
) -> NotaCreditoLocalResponse:
    """Rechazo desde pendiente_aprobacion. Body: {accion, motivo}."""
    accion_raw = (payload or {}).get("accion")
    motivo = (payload or {}).get("motivo")

    if accion_raw not in {"devolver_a_borrador", "cancelar_definitivo"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Campo 'accion' requerido. Valores: 'devolver_a_borrador' | 'cancelar_definitivo'.",
        )
    if not motivo or not str(motivo).strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Campo 'motivo' requerido.",
        )

    accion_interna = "rechazar_devolver" if accion_raw == "devolver_a_borrador" else "rechazar_cancelar"
    nc = _transicionar_nc_y_commit(
        db,
        nc_id=nc_id,
        accion=accion_interna,
        user_id=user.id,
        operacion="rechazar_nc_local",
        motivo=str(motivo),
    )
    return _nc_local_response(nc)


@router.post(
    "/ncs-locales/{nc_id}/reabrir",
    response_model=NotaCreditoLocalResponse,
    summary="Reabrir NC rechazada (rechazado → borrador)",
)
def reabrir_nc_local(
    nc_id: int,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> NotaCreditoLocalResponse:
    """Transición rechazado → borrador."""
    nc = _transicionar_nc_y_commit(
        db,
        nc_id=nc_id,
        accion="reabrir",
        user_id=user.id,
        operacion="reabrir_nc_local",
    )
    return _nc_local_response(nc)


@router.post(
    "/ncs-locales/{nc_id}/cancelar",
    response_model=NotaCreditoLocalResponse,
    summary="Cancelar NC local (con motivo si aprobada — revierte imputaciones)",
)
def cancelar_nc_local(
    nc_id: int,
    payload: dict[str, Any] = Body(default_factory=dict),
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> NotaCreditoLocalResponse:
    """Cancelación — la acción concreta depende del estado actual."""
    motivo = (payload or {}).get("motivo")
    nc = _obtener_nc_o_404(db, nc_id)

    if nc.estado in {"aprobado", "aplicada_parcial"}:
        accion = "cancelar_aprobado"
        if not motivo or not str(motivo).strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Campo 'motivo' requerido al cancelar una NC aprobada o aplicada parcialmente.",
            )
    else:
        accion = "cancelar"

    nc = _transicionar_nc_y_commit(
        db,
        nc_id=nc_id,
        accion=accion,
        user_id=user.id,
        operacion="cancelar_nc_local",
        motivo=str(motivo) if motivo else None,
    )
    return _nc_local_response(nc)


@router.get(
    "/ncs-locales/{nc_id}/eventos",
    response_model=list[CompraEventoResponse],
    summary="Listar eventos de auditoría de la NC local",
)
def listar_eventos_nc_local(
    nc_id: int,
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.ver_ordenes_compra")),
) -> list[CompraEventoResponse]:
    """Eventos append-only de la NC local."""
    _obtener_nc_o_404(db, nc_id)
    eventos = list(
        db.execute(
            select(CompraEvento)
            .where(
                CompraEvento.entidad_tipo == CompraEvento.ENTIDAD_TIPO_NC_LOCAL,
                CompraEvento.entidad_id == nc_id,
            )
            .order_by(CompraEvento.created_at.desc(), CompraEvento.id.desc())
        )
        .scalars()
        .all()
    )
    return [CompraEventoResponse.model_validate(e) for e in eventos]


@router.get(
    "/ncs-locales/{nc_id}/candidatas-erp",
    response_model=list[NCErpCandidataResponse],
    summary="Listar NCs del ERP candidatas a vincular a la NC local",
)
def listar_ncs_erp_candidatas(
    nc_id: int,
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> list[NCErpCandidataResponse]:
    """
    Devuelve NCs vigentes del ERP (sd_iscreditnote=true AND sd_ispurchase=true)
    para el `supp_id` del proveedor de la NC local, excluyendo las que ya
    están vinculadas a OTRA NC local.

    Si el proveedor no tiene `supp_id` ERP → lista vacía.
    """
    nc = _obtener_nc_o_404(db, nc_id)
    supp_id = db.execute(
        text("SELECT supp_id FROM proveedores WHERE id = :pid"),
        {"pid": nc.proveedor_id},
    ).scalar_one_or_none()
    if supp_id is None:
        logger.warning(
            "ncs-locales/candidatas-erp: proveedor_id=%s sin supp_id ERP → lista vacía",
            nc.proveedor_id,
        )
        return []

    stmt = text(
        """
        SELECT ct.ct_transaction,
               ct.ct_docnumber,
               ct.ct_date,
               ct.ct_total,
               ct.curr_id_transaction
        FROM tb_commercial_transactions ct
        JOIN tb_sale_document sd ON sd.sd_id = ct.sd_id
        WHERE ct.supp_id = :supp_id
          AND sd.sd_iscreditnote = TRUE
          AND sd.sd_ispurchase = TRUE
          AND COALESCE(ct.ct_iscancelled, FALSE) = FALSE
          AND ct.ct_transaction NOT IN (
              SELECT ct_transaction_id
              FROM notas_credito_local
              WHERE ct_transaction_id IS NOT NULL
                AND id <> :nc_id
          )
        ORDER BY ct.ct_date DESC NULLS LAST, ct.ct_transaction DESC
        LIMIT 100
        """
    )
    try:
        filas = db.execute(stmt, {"supp_id": int(supp_id), "nc_id": nc.id}).all()
    except Exception as exc:  # noqa: BLE001 — fallback en tests sin tabla ERP
        logger.debug("ncs-locales/candidatas-erp query falló: %s", exc)
        return []

    return [
        NCErpCandidataResponse(
            ct_transaction=int(row[0]),
            ct_docnumber=str(row[1] or ""),
            ct_date=row[2],
            ct_total=Decimal(str(row[3] or 0)),
            curr_id_transaction=int(row[4]) if row[4] is not None else None,
        )
        for row in filas
    ]


@router.post(
    "/ncs-locales/{nc_id}/vincular-factura",
    response_model=NotaCreditoLocalResponse,
    summary="Vincular NC local con NC del ERP (opcional: ajustar monto)",
)
def vincular_nc_factura(
    nc_id: int,
    body: VincularFacturaNCRequest,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> NotaCreditoLocalResponse:
    """
    Vincula la NC local con una NC del ERP. Si `ajustar_monto=True`, requiere
    permiso adicional `administracion.ajustar_monto_pedido` (reusamos el mismo
    permiso para NCs por política de seguridad).
    """
    try:
        if body.ajustar_monto:
            from app.services.permisos_service import PermisosService  # noqa: PLC0415

            if not PermisosService(db).tiene_permiso(user, "administracion.ajustar_monto_pedido"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=(
                        "Sin permiso: administracion.ajustar_monto_pedido "
                        "(requerido para ajustar monto de NC al vincular ERP)."
                    ),
                )
        nc = ncs_locales_service.vincular_factura_erp(
            db,
            nc_local_id=nc_id,
            ct_transaction=body.ct_transaction,
            user_id=user.id,
            ajustar_monto=body.ajustar_monto,
            nuevo_monto=body.nuevo_monto,
            motivo_ajuste=body.motivo_ajuste,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        logger.exception("vincular_nc_factura falló: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al vincular la NC con el ERP.",
        ) from exc

    _commit_or_rollback(db, operacion="vincular_nc_factura")
    db.refresh(nc)
    return _nc_local_response(nc)


@router.post(
    "/ncs-locales/{nc_id}/desvincular-factura",
    response_model=NotaCreditoLocalResponse,
    summary="Desvincular NC del ERP (no revierte ajustes previos)",
)
def desvincular_nc_factura(
    nc_id: int,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> NotaCreditoLocalResponse:
    """Limpia `ct_transaction_id`. Los ajustes de monto NO se revierten."""
    try:
        nc = ncs_locales_service.desvincular_factura_erp(
            db,
            nc_local_id=nc_id,
            user_id=user.id,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        logger.exception("desvincular_nc_factura falló: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al desvincular la factura ERP.",
        ) from exc

    _commit_or_rollback(db, operacion="desvincular_nc_factura")
    db.refresh(nc)
    return _nc_local_response(nc)


@router.post(
    "/ncs-locales/{nc_id}/aplicar",
    response_model=NotaCreditoLocalResponse,
    summary="Imputar NC local a pedido/factura/saldo (crea imputación + dispara CC)",
)
def aplicar_nc_local(
    nc_id: int,
    body: AplicarNCRequest,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> NotaCreditoLocalResponse:
    """
    Imputa (total o parcial) el crédito de una NC local aprobada contra:
      - `pedido_compra`: reduce saldo pendiente del pedido (auto-transición
        aprobado → pagado_parcial → pagado).
      - `factura_erp`: aplica a una factura vigente del ERP (origen NC local,
        destino factura ERP por ct_transaction).
      - `saldo`: crédito a favor del proveedor (cuenta corriente).

    Orquestación (análogo al step 6-7 de `ejecutar_pago`):
      1) Validaciones (estado NC, existencia/moneda/proveedor destino, saldo).
      2) `imputaciones_service.crear_imputacion` — valida whitelist, inserta
         imputación, dispara auto-transición de la NC (aplicada_parcial/aplicada).
      3) `cc_proveedor_service.aplicar_imputacion` — inserta movimiento HABER
         en CC proveedor.
      4) Si destino es pedido: `pedidos_service.aplicar_imputacion_a_pedido`
         recalcula estado (pagado_parcial / pagado).

    Errores:
      - 404: NC inexistente, pedido destino inexistente.
      - 409: NC en estado no aplicable (delegado al service).
      - 400: monto > saldo pendiente, moneda inconsistente, proveedor distinto,
        combinación destino/id inválida.
    """
    nc = _obtener_nc_o_404(db, nc_id)

    # Estado aplicable (defensivo — el service también lo valida).
    if nc.estado not in {"aprobado", "aplicada_parcial"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"NC local id={nc_id} en estado '{nc.estado}' no puede aplicarse. "
                f"Estados válidos: 'aprobado', 'aplicada_parcial'."
            ),
        )

    # Validar coherencia destino_tipo / destino_id.
    if body.destino_tipo == "saldo":
        if body.destino_id is not None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Con destino_tipo='saldo', destino_id debe ser NULL.",
            )
    else:
        if body.destino_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Con destino_tipo='{body.destino_tipo}', destino_id es requerido.",
            )

    # Validaciones específicas por tipo de destino (pre-chequeos de integridad
    # de negocio que el service de imputaciones no hace por ser polimórfico).
    if body.destino_tipo == "pedido_compra":
        try:
            pedidos_service.take_payment_turn(db, [body.destino_id])
        except Exception as exc:
            db.rollback()
            if es_deadlock(exc):
                raise HTTPException(status_code=409, detail=PAGO_OCUPADO) from exc
            raise
        pedido = db.get(PedidoCompra, body.destino_id)
        if pedido is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Pedido destino id={body.destino_id} no encontrado.",
            )
        if pedido.proveedor_id != nc.proveedor_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Proveedor del pedido destino ({pedido.proveedor_id}) no coincide "
                    f"con el de la NC ({nc.proveedor_id})."
                ),
            )
        if pedido.moneda != nc.moneda:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(f"Cross-moneda no soportado en v1. NC: {nc.moneda}, pedido: {pedido.moneda}."),
            )
        if pedido.estado not in {"aprobado", "pagado_parcial"}:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Pedido id={pedido.id} en estado '{pedido.estado}' no admite "
                    f"imputación. Estados válidos: 'aprobado', 'pagado_parcial'."
                ),
            )

    # factura_erp: validación liviana — el service valida que el monto no exceda
    # el saldo de la NC. Chequear que ct_transaction exista y pertenezca al
    # proveedor queda para un refinamiento futuro (el sync ERP es del sistema,
    # el frontend solo ofrece candidatas ya filtradas del mismo proveedor).

    try:
        imp = imputaciones_service.crear_imputacion(
            db,
            origen_tipo="nota_credito_local",
            origen_id=nc.id,
            destino_tipo=body.destino_tipo,
            destino_id=body.destino_id,
            monto_imputado=body.monto_imputado,
            moneda_imputada=nc.moneda,  # type: ignore[arg-type]
            # Cross-moneda NC↔pedido está rechazado arriba, así que las dos
            # patas comparten moneda e importe.
            monto_origen=body.monto_imputado,
            moneda_origen=nc.moneda,  # type: ignore[arg-type]
            proveedor_id=nc.proveedor_id,
            creado_por_id=user.id,
        )
        # HABER en CC proveedor (requerido — el service base no lo dispara).
        cc_proveedor_service.aplicar_imputacion(db, imputacion_id=imp.id)

        # Recalcular estado del pedido destino (si corresponde).
        if body.destino_tipo == "pedido_compra" and body.destino_id is not None:
            pedidos_service.aplicar_imputacion_a_pedido(
                db,
                pedido_id=body.destino_id,
                monto_imputado=body.monto_imputado,
            )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=PAGO_OCUPADO) from exc
        logger.exception("aplicar_nc_local falló: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al aplicar la NC local.",
        ) from exc

    _commit_or_rollback(db, operacion="aplicar_nc_local")
    db.refresh(nc)
    saldo = ncs_locales_service.calcular_saldo_pendiente(db, nc.id)
    return _nc_local_response(nc, saldo_pendiente=saldo)


@router.post(
    "/ncs-locales/{nc_id}/adjuntos",
    response_model=CompraAdjuntoResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Subir adjunto a una NC local",
)
async def subir_adjunto_nc_local(
    nc_id: int,
    file: UploadFile = File(...),
    tipo: Optional[str] = Form(
        default=None,
        pattern="^(factura|presupuesto|comprobante|otro)$",
    ),
    descripcion: Optional[str] = Form(default=None, max_length=500),
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso("administracion.gestionar_ordenes_compra")),
) -> CompraAdjuntoResponse:
    """Adjunta un archivo (PDF de la NC del proveedor, etc.)."""
    _obtener_nc_o_404(db, nc_id)
    try:
        adj = await compras_adjuntos_service.subir_adjunto(
            db,
            entidad_tipo="nota_credito_local",
            entidad_id=nc_id,
            file=file,
            tipo=tipo,  # type: ignore[arg-type]
            descripcion=descripcion,
            user_id=user.id,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.exception("subir_adjunto_nc_local falló: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al subir el adjunto.",
        ) from exc

    _commit_or_rollback(db, operacion="subir_adjunto_nc_local")
    db.refresh(adj)
    return _adjunto_response(adj)


@router.get(
    "/ncs-locales/{nc_id}/adjuntos",
    response_model=list[CompraAdjuntoResponse],
    summary="Listar adjuntos de una NC local",
)
def listar_adjuntos_nc_local(
    nc_id: int,
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.ver_ordenes_compra")),
) -> list[CompraAdjuntoResponse]:
    """Lista de adjuntos ordenada por created_at DESC."""
    _obtener_nc_o_404(db, nc_id)
    items = compras_adjuntos_service.listar_adjuntos(db, entidad_tipo="nota_credito_local", entidad_id=nc_id)
    return [_adjunto_response(a) for a in items]


# ──────────────────────────────────────────────────────────────────────────────
# §testing — Wipe compras (herramienta de testing, permiso dedicado)
# ──────────────────────────────────────────────────────────────────────────────


# Reachable in every environment, production included, while the compras module is
# under development: production is the only environment where it can be tested today
# (decision 2026-06-10; audit finding A-5 accepted as a conscious risk). The dedicated
# `administracion.wipe_compras_testing` permission is the guard, not ENVIRONMENT.
# Removed outright once the module is complete.
@router.post(
    "/testing/wipe-compras",
    response_model=WipeComprasResponse,
    summary="[TESTING] Limpiar todas las tablas del módulo compras",
    tags=["Testing"],
)
def wipe_compras_endpoint(
    body: WipeComprasRequest,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(require_permiso("administracion.wipe_compras_testing")),
) -> WipeComprasResponse:
    """
    Elimina TODOS los datos del módulo compras.

    PELIGRO: acción irreversible.
    Requiere permiso `administracion.wipe_compras_testing` y confirmación textual.

    El campo `confirmacion` debe valer exactamente 'WIPE'.

    La acción queda registrada en el log con la identidad del ejecutor: es la
    mitigación que acompaña al permiso dedicado (decisión 2026-06-10), y el único
    rastro de quién disparó un wipe irreversible en producción.
    """
    # Logged BEFORE the wipe runs: if it dies half-way the attempt is still attributed.
    # id + username identify the actor; no email/PII — attribution needs neither.
    logger.warning(
        "wipe-compras solicitado por usuario_id=%s username=%s (incluir_caja_banco=%s, env=%s)",
        current_user.id,
        current_user.username,
        body.incluir_caja_banco,
        settings.ENVIRONMENT,
    )

    try:
        tablas = _wipe_compras(db, incluir_caja_banco=body.incluir_caja_banco)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.exception(
            "wipe-compras FALLÓ para usuario_id=%s username=%s: %s",
            current_user.id,
            current_user.username,
            exc,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al limpiar las tablas de compras.",
        ) from exc

    logger.warning(
        "wipe-compras COMPLETADO por usuario_id=%s username=%s: %s filas eliminadas en %s tablas",
        current_user.id,
        current_user.username,
        sum(tablas.values()),
        len(tablas),
    )

    return WipeComprasResponse(
        confirmado=True,
        tablas_limpiadas=tablas,
        mensaje="Tablas del módulo compras limpiadas exitosamente.",
    )


# ──────────────────────────────────────────────────────────────────────────────
# §dinero-a-cuenta — PR2 (design §2.1, §2.2)
# ──────────────────────────────────────────────────────────────────────────────


@router.get(
    "/proveedores/{proveedor_id}/dinero-a-cuenta",
    response_model=list[DineroACuentaResponse],
    summary="Lista de dinero a cuenta disponible de un proveedor",
    tags=["CC Proveedores"],
)
def listar_dinero_a_cuenta(
    proveedor_id: int,
    moneda: Optional[str] = Query(None, pattern="^(ARS|USD)$", description="Filtrar por moneda: ARS | USD"),
    estado: Optional[str] = Query(
        None,
        pattern="^(disponible|consumido_parcial|consumido)$",
        description="Filtrar por estado: disponible | consumido_parcial | consumido",
    ),
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.ver_cuentas_corrientes")),
) -> list[DineroACuentaResponse]:
    """
    Lista las filas de dinero a cuenta del proveedor (real-money overpay trackeable).

    Permiso requerido: `administracion.ver_cuentas_corrientes`.
    Filtros opcionales por moneda y estado.

    Devuelve saldo_disponible derivado de imputaciones (AD-3) por cada fila.
    """
    from app.services import dinero_a_cuenta_service  # noqa: PLC0415

    _obtener_proveedor_o_404(db, proveedor_id)

    filas = dinero_a_cuenta_service.listar_por_proveedor(
        db,
        proveedor_id=proveedor_id,
        moneda=moneda,
        estado=estado,
    )
    if not filas:
        return []

    dac_ids = [f.id for f in filas]
    dac_montos = {f.id: Decimal(f.monto) for f in filas}
    op_ids = {f.origen_op_id for f in filas if f.origen_op_id}

    # Delegate batch saldo computation to the service (single source of truth).
    saldos = dinero_a_cuenta_service.calcular_saldos_disponibles_batch(db, dac_ids, dac_montos)

    # Batch: numero de OP por origen_op_id en 1 query via ORM.
    op_numeros: dict[int, Optional[str]] = {}
    if op_ids:
        for row in db.execute(select(OrdenPago.id, OrdenPago.numero).where(OrdenPago.id.in_(op_ids))).all():
            op_numeros[row.id] = row.numero

    resultado = []
    for fila in filas:
        saldo = saldos[fila.id]

        resultado.append(
            DineroACuentaResponse(
                id=fila.id,
                proveedor_id=fila.proveedor_id,
                empresa_id=fila.empresa_id,
                monto=fila.monto,
                moneda=fila.moneda,
                saldo_disponible=saldo,
                estado=fila.estado,
                origen_op_id=fila.origen_op_id,
                origen_op_numero=op_numeros.get(fila.origen_op_id) if fila.origen_op_id else None,
                created_at=fila.created_at,
            )
        )

    return resultado


@router.get(
    "/proveedores/{proveedor_id}/saldo-a-favor-breakdown",
    response_model=SaldoAFavorBreakdown,
    summary="Breakdown del saldo a favor de un proveedor (DAC vs NC)",
    tags=["CC Proveedores"],
)
def obtener_saldo_a_favor_breakdown(
    proveedor_id: int,
    empresa_id: Optional[int] = Query(None, ge=1),
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso("administracion.ver_cuentas_corrientes")),
) -> SaldoAFavorBreakdown:
    """
    Devuelve el breakdown del saldo a favor del CC del proveedor (AD-8).

    Clasifica el saldo a favor en:
      - componente_dinero_a_cuenta: real-money overpay disponible.
      - componente_nc: crédito documental (NCs pendientes).

    Permiso requerido: `administracion.ver_cuentas_corrientes`.
    """
    _obtener_proveedor_o_404(db, proveedor_id)

    data = cc_proveedor_service.calcular_saldo_a_favor_breakdown(
        db,
        proveedor_id=proveedor_id,
        empresa_id=empresa_id,
    )
    return SaldoAFavorBreakdown(**data)


# ──────────────────────────────────────────────────────────────────────────
# Batch K — Recepción de mercadería por depósito
# Todos los endpoints requieren deposito.recibir_mercaderia (D2 LOCKED).
# ──────────────────────────────────────────────────────────────────────────

from app.schemas.recepcion import (  # noqa: E402
    ConfirmarPedidoRequest,
    ArriboProgresoResponse,
    ConfirmarPedidoResponse,
    DeshacerRecibidoResponse,
    EventosRecepcionResponse,
    RegistrarArriboProgresoRequest,
    RegistrarArriboProgresoResponse,
    RegistrarIngresosRequest,
    RegistrarIngresosResponse,
    ResolverFaltantesRequest,
    ResolverFaltantesResponse,
    RevertirControlResponse,
    UndoWithSerialsRequest,
    SaldosResponse,
    UsuarioResponsableFaltantesItem,
)


def _obtener_pedido_recepcion_o_404(db: Session, pedido_id: int) -> PedidoCompra:
    """Return PedidoCompra or raise HTTP 404. Used by all Batch K endpoints."""
    pedido = db.get(PedidoCompra, pedido_id)
    if pedido is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Pedido not found",
        )
    return pedido


@router.get(
    "/usuarios-responsable-faltantes",
    response_model=list[UsuarioResponsableFaltantesItem],
    summary="Usuarios elegibles como responsable al marcar faltantes",
)
def get_usuarios_responsable_faltantes(
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso(recepcion_service.PERMISO_RECEPCION)),
) -> list[UsuarioResponsableFaltantesItem]:
    """Pool = active holders of administracion.gestionar_ordenes_compra.

    Permission required: deposito.recibir_mercaderia.
    """
    from app.services.notificacion_service import resolver_usuarios_con_algun_permiso

    usuarios = resolver_usuarios_con_algun_permiso(
        db,
        permisos_requeridos=[recepcion_service.PERMISO_GESTIONAR_OC],
    )
    return [
        UsuarioResponsableFaltantesItem(
            id=int(u.id),
            nombre=u.nombre or getattr(u, "email", None) or str(u.id),
        )
        for u in usuarios
    ]


@router.get(
    "/usuarios-filtro-creado-por",
    response_model=list[UsuarioResponsableFaltantesItem],
    summary="Usuarios que crearon pedidos (filtro Creado por)",
)
def get_usuarios_filtro_creado_por(
    db: Session = Depends(get_db),
    _user: Usuario = Depends(
        require_algun_permiso(["administracion.ver_ordenes_compra", recepcion_service.PERMISO_RECEPCION])
    ),
) -> list[UsuarioResponsableFaltantesItem]:
    """Distinct creators of pedidos_compra still present in usuarios.

    Same read gate as GET /pedidos. Ordered by display name.
    """
    rows = db.execute(
        select(Usuario.id, Usuario.nombre, Usuario.username)
        .where(
            Usuario.id.in_(select(PedidoCompra.creado_por_id).where(PedidoCompra.creado_por_id.is_not(None))),
        )
        .order_by(Usuario.nombre.asc(), Usuario.username.asc())
    ).all()
    out: list[UsuarioResponsableFaltantesItem] = []
    for uid, nombre, username in rows:
        label = (nombre or "").strip() or (username or "").strip() or str(uid)
        if username and nombre and username.strip() and username.strip().lower() not in label.lower():
            label = f"{label} ({username.strip()})"
        out.append(UsuarioResponsableFaltantesItem(id=int(uid), nombre=label))
    return out


@router.get(
    "/pedidos/{pedido_id}/recepcion/saldos",
    response_model=SaldosResponse,
    summary="Saldos de recepción por línea OC para un pedido",
)
def get_recepcion_saldos(
    pedido_id: int,
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso(recepcion_service.PERMISO_RECEPCION)),
) -> SaldosResponse:
    """Returns per-line balance for goods reception.

    Permission required: deposito.recibir_mercaderia (D2 LOCKED — single permiso).
    Returns 404 if pedido not found, 409 if pedido not in a receivable state.
    ERP tables are read-only throughout.
    """
    pedido = _obtener_pedido_recepcion_o_404(db, pedido_id)
    # Guard: receptive states + controlado for audit access (REQ-EC-009).
    # controlado is terminal but saldos are still queryable for audit/traceability.
    # Derived from `recepcion_service.ESTADOS_CONSULTA_SALDOS` — single authority,
    # see that constant's docstring for why this must never be a local literal.
    if pedido.estado not in recepcion_service.ESTADOS_CONSULTA_SALDOS:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Pedido not in a receivable state",
        )
    return recepcion_service.saldos_with_serials(db, pedido)


@router.post(
    "/pedidos/{pedido_id}/recepcion/ingresos",
    response_model=RegistrarIngresosResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Registrar tanda de recepción de mercadería (CON OC)",
)
def post_recepcion_ingresos(
    pedido_id: int,
    request: RegistrarIngresosRequest,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso(recepcion_service.PERMISO_RECEPCION)),
) -> RegistrarIngresosResponse:
    """Register a multi-line receipt batch for a pedido WITH a linked OC.

    Atomic: all lines succeed or none is inserted (over-receipt → 409 + rollback).
    Updates pedido estado and emits a compras_evento.

    Permission required: deposito.recibir_mercaderia (D2 LOCKED).
    """
    pedido = _obtener_pedido_recepcion_o_404(db, pedido_id)
    try:
        result = recepcion_service.registrar_ingresos(db, pedido, user, request)
    except (HTTPException, CombosNoSincronizados):
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=SELL_IN_OCUPADO) from exc
        logger.exception("registrar_ingresos falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al registrar ingresos.") from exc

    _commit_or_rollback(db, operacion="registrar_ingresos")
    return result


@router.post(
    "/pedidos/{pedido_id}/recepcion/confirmar-pedido",
    response_model=ConfirmarPedidoResponse,
    status_code=status.HTTP_200_OK,
    summary="Confirmar recepción a nivel pedido",
)
def post_confirmar_pedido_recepcion(
    pedido_id: int,
    request: ConfirmarPedidoRequest,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso(recepcion_service.PERMISO_RECEPCION)),
) -> ConfirmarPedidoResponse:
    """Confirm reception at pedido level (D-SINOC / D-CONOC router).

    Routes by estado + oc_poh_id:
      - CON-OC + estado in recepcion_service.ESTADOS_ARRIBO → arrival (state-only,
        no ingresos lines)
      - SIN-OC → D-SINOC truth table (arrival if estado in ESTADOS_ARRIBO, i.e.
        pagado/en_cuenta_corriente; control if recibido/con_faltantes)
      - controlado → 409 (terminal)

    Permission required: deposito.recibir_mercaderia.
    """
    pedido = _obtener_pedido_recepcion_o_404(db, pedido_id)
    try:
        # CON-OC arrival path: ESTADOS_ARRIBO → recibido (state-only, no line counting)
        if pedido.oc_poh_id is not None and pedido.estado in recepcion_service.ESTADOS_ARRIBO:
            result = recepcion_service.confirmar_arribo_con_oc(db, pedido, user)
        else:
            result = recepcion_service.confirmar_pedido_sin_oc(db, pedido, user, request)
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=SELL_IN_OCUPADO) from exc
        logger.exception("confirmar_pedido falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al confirmar pedido.") from exc

    _commit_or_rollback(db, operacion="confirmar_pedido")
    return result


@router.get(
    "/pedidos/{pedido_id}/recepcion/arribo-progreso",
    response_model=ArriboProgresoResponse,
    summary="Progreso de arribo/retiro pre-control por línea OC",
)
def get_arribo_progreso(
    pedido_id: int,
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso(recepcion_service.PERMISO_RECEPCION)),
) -> ArriboProgresoResponse:
    """Per-line arribo/retiro progress (separate from control tandas)."""
    pedido = _obtener_pedido_recepcion_o_404(db, pedido_id)
    return recepcion_service.get_arribo_progreso(db, pedido)


@router.post(
    "/pedidos/{pedido_id}/recepcion/arribo-progreso",
    response_model=RegistrarArriboProgresoResponse,
    status_code=status.HTTP_200_OK,
    summary="Registrar tanda de arribo/retiro parcial (CON OC)",
)
def post_arribo_progreso(
    pedido_id: int,
    request: RegistrarArriboProgresoRequest,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso(recepcion_service.PERMISO_RECEPCION)),
) -> RegistrarArriboProgresoResponse:
    """Append arribo/retiro qty; never auto-closes — mark-complete is separate."""
    pedido = _obtener_pedido_recepcion_o_404(db, pedido_id)
    try:
        result = recepcion_service.registrar_arribo_progreso(db, pedido, user, request)
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=SELL_IN_OCUPADO) from exc
        logger.exception("registrar_arribo_progreso falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al registrar arribo/retiro.") from exc

    _commit_or_rollback(db, operacion="registrar_arribo_progreso")
    return result


@router.post(
    "/pedidos/{pedido_id}/recepcion/deshacer-recibido",
    response_model=DeshacerRecibidoResponse,
    status_code=status.HTTP_200_OK,
    summary="Deshacer recibido → pagado o cuenta corriente",
)
def post_deshacer_recibido(
    pedido_id: int,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso(recepcion_service.PERMISO_RECEPCION)),
) -> DeshacerRecibidoResponse:
    """Undo recibido. Permission: deposito.recibir_mercaderia. controlado → 409."""
    pedido = _obtener_pedido_recepcion_o_404(db, pedido_id)
    try:
        result = recepcion_service.deshacer_recibido(db, pedido, user)
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=SELL_IN_OCUPADO) from exc
        logger.exception("deshacer_recibido falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al deshacer recibido.") from exc

    _commit_or_rollback(db, operacion="deshacer_recibido")
    return result


@router.post(
    "/pedidos/{pedido_id}/recepcion/revertir-control",
    response_model=RevertirControlResponse,
    status_code=status.HTTP_200_OK,
    summary="Revertir control de depósito → recibido",
)
def post_revertir_control(
    pedido_id: int,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso(recepcion_service.PERMISO_RECEPCION)),
) -> RevertirControlResponse:
    """Undo controlado/con_faltantes back to recibido. Permission: deposito.recibir_mercaderia."""
    pedido = _obtener_pedido_recepcion_o_404(db, pedido_id)
    try:
        result = recepcion_service.revertir_control(db, pedido, user)
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=SELL_IN_OCUPADO) from exc
        logger.exception("revertir_control falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al revertir el control.") from exc

    _commit_or_rollback(db, operacion="revertir_control")
    return result


@router.post(
    "/pedidos/{pedido_id}/recepcion/undo-control-with-serials",
    response_model=RevertirControlResponse,
    summary="Deshacer el control de una compra y sacar todas sus series",
)
def post_undo_control_with_serials(
    pedido_id: int,
    request: UndoWithSerialsRequest,
    db: Session = Depends(get_db),
    user: Usuario = Depends(require_permiso(recepcion_service.PERMISSION_UNDO_WITH_SERIALS)),
) -> RevertirControlResponse:
    """All or nothing. Permission: deposito.undo_control_with_serials."""
    pedido = _obtener_pedido_recepcion_o_404(db, pedido_id)
    try:
        result = recepcion_service.undo_control_with_serials(db, pedido, user, request.serials)
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        if es_deadlock(exc):
            raise HTTPException(status_code=409, detail=SELL_IN_OCUPADO) from exc
        logger.exception("undo_control_with_serials falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al deshacer el control.") from exc

    _commit_or_rollback(db, operacion="undo_control_with_serials")
    return result


@router.post(
    "/pedidos/{pedido_id}/faltantes/resolver",
    response_model=ResolverFaltantesResponse,
    status_code=status.HTTP_200_OK,
    summary="Resolver faltantes (G31 in-app a depósito)",
)
def post_resolver_faltantes(
    pedido_id: int,
    request: ResolverFaltantesRequest,
    db: Session = Depends(get_db),
    user: Usuario = Depends(get_current_user),
) -> ResolverFaltantesResponse:
    """Stamp faltantes resolved. Writer = responsable or gestionar_ordenes_compra."""
    pedido = _obtener_pedido_recepcion_o_404(db, pedido_id)
    try:
        result = recepcion_service.resolver_faltantes(
            db,
            pedido,
            user,
            texto=request.texto,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        logger.exception("resolver_faltantes falló: %s", exc)
        raise HTTPException(status_code=500, detail="Error al resolver faltantes.") from exc

    _commit_or_rollback(db, operacion="resolver_faltantes")
    return result


@router.get(
    "/pedidos/{pedido_id}/recepcion/eventos",
    response_model=EventosRecepcionResponse,
    summary="Listar eventos de recepción para un pedido",
)
def get_recepcion_eventos(
    pedido_id: int,
    db: Session = Depends(get_db),
    _user: Usuario = Depends(require_permiso(recepcion_service.PERMISO_RECEPCION)),
) -> EventosRecepcionResponse:
    """Return all reception events for a pedido, newest first.

    Filters compras_eventos by tipo in recepcion_registrada / recepcion_con_faltantes.
    Returns 404 if pedido not found.

    Permission required: deposito.recibir_mercaderia.
    """
    _obtener_pedido_recepcion_o_404(db, pedido_id)
    return recepcion_service.get_eventos_recepcion(db, pedido_id)


__all__ = ["router"]
