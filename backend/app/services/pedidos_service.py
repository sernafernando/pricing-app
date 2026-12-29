"""
pedidos_service — flujo de pedidos de compra (state machine + eventos).

Este servicio implementa el ciclo de vida de `pedidos_compra` (design §6)
cubriendo:
  - Creación en estado `borrador` con numeración correlativa.
  - Edición con reglas por estado (borrador vs aprobado/pagado_parcial).
  - Matriz de transiciones manuales (enviar_aprobacion, aprobar, rechazar,
    reabrir, cancelar, cancelar_aprobado).
  - Transiciones automáticas desde imputaciones (aprobado → pagado_parcial
    → pagado, y sus reversos al anular OP).
  - Eventos en `compras_eventos` (append-only, polimórfico, D2).
  - Integración con CC proveedor: al aprobar inserta `debe`; al cancelar
    un pedido aprobado inserta `ajuste` con signo_ajuste=-1 para reversar.
  - Auto-match forward con el ERP cuando se edita `numero_factura`.

Responsabilidad del caller:
  - Ejecutar dentro de una transacción (`session.commit()` / `rollback()`).
  - Validar permisos (dependency FastAPI antes de llamar al servicio).

Referencias:
  - design.md §6 (state machine + matriz de permisos)
  - tasks.md COMPRAS-4.1, COMPRAS-4.8, COMPRAS-4.9
  - Engram #117 (design), #123 (F3 apply)
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from dataclasses import dataclass
from collections.abc import Iterable
from typing import Any, Final, Literal, Optional

from fastapi import HTTPException, status
from sqlalchemy import and_, false, func, or_
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models.compra_evento import CompraEvento
from app.models.imputacion import Imputacion
from app.models.oc_match_job import OcMatchJob
from app.models.pedido_compra import PedidoCompra
from app.models.pedido_compra_oc import PedidoCompraOc
from app.models.pedido_factura_documento import PedidoFacturaDocumento
from app.models.usuario import RolUsuario, Usuario
from app.services import (
    cc_proveedor_service,
    erp_matching_service,
    numeracion_service,
)
from app.services.sell_in import order_sell_ins
from app.services.sell_in.pedidos_anulados import hold, paused

logger = get_logger("services.pedidos_service")


# ──────────────────────────────────────────────────────────────────────────
# Tipos y constantes
# ──────────────────────────────────────────────────────────────────────────


EstadoPedido = Literal[
    "borrador",
    "pendiente_aprobacion",
    "aprobado",
    "rechazado",
    "cancelado",
    "pagado_parcial",
    "pagado",
    "recibido",
    "con_faltantes",
    "controlado",
    "en_cuenta_corriente",
]

# Axis split (compras-cuenta-corriente Slice 1): `pagado_en` (timestamp) is
# the canonical "fully settled" signal, orthogonal to `estado`. PAYMENT_AXIS
# pedidos still transition estado on settle (legacy behavior, preserved).
# LOGISTICS_AXIS pedidos (already advanced past en_cuenta_corriente, or in
# en_cuenta_corriente itself) record settlement via `pagado_en` WITHOUT
# mutating `estado` — settling later must never silently no-op.
PAYMENT_AXIS: Final[frozenset[str]] = frozenset({"aprobado", "pagado_parcial", "pagado"})
LOGISTICS_AXIS: Final[frozenset[str]] = frozenset({"en_cuenta_corriente", "recibido", "con_faltantes", "controlado"})

# Estados terminales (no permiten transiciones manuales salvo las explícitas)
ESTADOS_TERMINALES: Final[frozenset[str]] = frozenset({"pagado", "cancelado"})

# Campos editables según estado (REQ-PED-006)
CAMPOS_EDITABLES_BORRADOR: Final[frozenset[str]] = frozenset(
    {
        "empresa_id",
        "proveedor_id",
        "moneda",
        "monto",
        "tipo_cambio",
        "fecha_pago_texto",
        "fecha_pago_estimada",
        "requiere_envio",
        "numero_factura",
        # A draft has no CC movements or imputations yet, so free-text notes
        # (and even empresa/proveedor) can still be corrected here.
        "observaciones",
        "facturas_documento",
        "pedidos_documento",
    }
)
TIPOS_PEDIDO: Final[frozenset[str]] = frozenset({"mercaderia", "servicio"})
TIPO_PEDIDO_DEFAULT: Final[str] = "mercaderia"
ROLES_ADMIN_TIPO: Final[frozenset[str]] = frozenset({RolUsuario.ADMIN.value, RolUsuario.SUPERADMIN.value})
FACTURA_UNDO_WINDOW: Final[timedelta] = timedelta(minutes=5)
FACTURA_CARGADA_ALERT_DELAY: Final[timedelta] = timedelta(minutes=5)
FACTURA_NUMERO_MAX_LEN: Final[int] = 100
EJES_PROCESAL: Final[frozenset[str]] = frozenset(
    {
        "n_a_servicio",
        "por_recibir",
        "recibido",
        "faltantes_sin_res",
        "faltantes_con_res",
        "controlado",
    }
)

CAMPOS_EDITABLES_APROBADO: Final[frozenset[str]] = frozenset(
    {
        "numero_factura",
        # Ops/tesorería (Órdenes de pago) sort and surface this date; Administración
        # must be able to set or defer it after approval without cloning the pedido.
        "fecha_pago_estimada",
        # F5: tipo_cambio removed — TC corrections now go exclusively through
        # PUT /pedidos/{id}/tipo-cambio (actualizar_tipo_cambio_manual).
        # Attempting to pass tipo_cambio here returns HTTP 422.
        # Comentarios editables post-aprobación sin afectar CC/imputaciones
        "observaciones",
        "facturas_documento",
        "pedidos_documento",
    }
)


# Matriz de transiciones manuales (design §6):
#   clave: (estado_origen, accion) → estado_destino
TRANSICIONES_VALIDAS: Final[dict[tuple[str, str], str]] = {
    ("borrador", "enviar_aprobacion"): "pendiente_aprobacion",
    ("borrador", "cancelar"): "cancelado",
    ("pendiente_aprobacion", "aprobar"): "aprobado",
    # rechazar puede devolver a borrador o cancelar definitivamente (body.accion)
    ("pendiente_aprobacion", "rechazar_devolver"): "rechazado",
    ("pendiente_aprobacion", "rechazar_cancelar"): "cancelado",
    ("rechazado", "reabrir"): "borrador",
    ("rechazado", "cancelar_definitivo"): "cancelado",
    ("aprobado", "cancelar_aprobado"): "cancelado",
}


# Tipos de evento whitelisteados (compras_eventos.tipo)
class TiposEvento:
    CREADO: Final[str] = "creado"
    EDITADO: Final[str] = "editado"
    ENVIADO_APROBACION: Final[str] = "enviado_aprobacion"
    APROBADO: Final[str] = "aprobado"
    RECHAZADO: Final[str] = "rechazado"
    REABIERTO: Final[str] = "reabierto"
    CANCELADO: Final[str] = "cancelado"
    PAGO_PARCIAL_APLICADO: Final[str] = "pago_parcial_aplicado"
    PAGO_COMPLETADO: Final[str] = "pago_completado"
    REVERSO_CANCELACION: Final[str] = "reverso_cancelacion"
    MATCHEADO_CON_ERP: Final[str] = "matcheado_con_erp"
    CUENTA_CORRIENTE_MARCADA: Final[str] = "cuenta_corriente_marcada"
    CUENTA_CORRIENTE_REVERTIDA: Final[str] = "cuenta_corriente_revertida"
    # Batch I — vinculación manual factura ERP + ajuste de monto controlado
    FACTURA_VINCULADA: Final[str] = "factura_vinculada"
    FACTURA_DESVINCULADA: Final[str] = "factura_desvinculada"
    MONTO_AJUSTADO_POR_FACTURA: Final[str] = "monto_ajustado_por_factura"
    MONTO_DIFIERE_AL_MATCHEAR: Final[str] = "monto_difiere_al_matchear"
    # Sub-batch 4 — UPDATE directo del monto sin generar ajuste en CC
    # cuando el pedido no tiene imputaciones vigentes.
    MONTO_ACTUALIZADO_SIN_IMPUTACIONES: Final[str] = "monto_actualizado_sin_imputaciones"
    # Feature D — corrección de pedido (clon append-only bidireccional).
    # `creado_por_correccion_de`: evento en el clon, apunta al original.
    # `cancelado_por_correccion`: evento en el original, apunta al clon.
    # `imputaciones_reaplicadas_por_correccion`: evento post-aprobación del
    #   clon cuando se re-aplican las imputaciones del original (reversals +
    #   nuevas).
    CREADO_POR_CORRECCION_DE: Final[str] = "creado_por_correccion_de"
    CANCELADO_POR_CORRECCION: Final[str] = "cancelado_por_correccion"
    IMPUTACIONES_REAPLICADAS_POR_CORRECCION: Final[str] = "imputaciones_reaplicadas_por_correccion"
    # F5 — manual TC override
    TC_MANUAL_ACTUALIZADO: Final[str] = "tc_manual_actualizado"
    # Batch J — OC link
    OC_VINCULADA: Final[str] = "oc_vinculada"
    OC_DESVINCULADA: Final[str] = "oc_desvinculada"


# ──────────────────────────────────────────────────────────────────────────
# Helpers internos
# ──────────────────────────────────────────────────────────────────────────


def _registrar_evento(
    session: Session,
    *,
    pedido: PedidoCompra,
    tipo: str,
    usuario_id: int,
    payload: Optional[dict[str, Any]] = None,
) -> CompraEvento:
    """Inserta un evento en `compras_eventos` para el pedido dado."""
    evento = CompraEvento(
        entidad_tipo=CompraEvento.ENTIDAD_TIPO_PEDIDO,
        entidad_id=pedido.id,
        tipo=tipo,
        usuario_id=usuario_id,
        payload=payload,
    )
    session.add(evento)
    session.flush()
    return evento


def _actor_es_admin(actor: Optional[Usuario]) -> bool:
    """True when the actor may edit tipo after create (D-PERMS)."""
    if actor is None:
        return False
    return actor.rol_codigo in ROLES_ADMIN_TIPO


def _puede_editar_responsable(actor: Optional[Usuario], pedido: PedidoCompra) -> bool:
    """Admin or the pedido creator may change responsable_id."""
    if actor is None:
        return False
    if _actor_es_admin(actor):
        return True
    return actor.id == pedido.creado_por_id


def split_facturas_documento_tokens(raw: Optional[str]) -> list[str]:
    """Split `facturas_documento` on `;`, trim, drop empties."""
    if not raw:
        return []
    return [part.strip() for part in raw.split(";") if part.strip()]


def _ahora_utc(ahora: Optional[datetime] = None) -> datetime:
    value = ahora if ahora is not None else datetime.now(timezone.utc)
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _as_aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _obtener_pedido_o_404(session: Session, pedido_id: int) -> PedidoCompra:
    pedido = session.get(PedidoCompra, pedido_id)
    if pedido is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"PedidoCompra id={pedido_id} no encontrado.",
        )
    return pedido


def _resolver_tipo_cambio_para_pedido(
    session: Session,
    *,
    moneda: str,
    tipo_cambio: Optional[Decimal],
) -> Optional[Decimal]:
    """
    Valida coherencia `moneda` ↔ `tipo_cambio` y autollena el TC del día
    cuando corresponde (Batch B del plan UX compras).

    Reglas:
      - moneda='ARS' + tipo_cambio!=None  → HTTP 400 (no aplica).
      - moneda='ARS' + tipo_cambio=None   → return None.
      - moneda='USD' + tipo_cambio>0      → return tipo_cambio.
      - moneda='USD' + tipo_cambio<=0     → HTTP 400.
      - moneda='USD' + tipo_cambio=None   → intenta leer el TC del día
        desde `tipo_cambio` (moneda='USD', fecha=hoy). Usa `venta` (es el
        que el usuario paga). Si no existe, devuelve None con log WARNING
        (el frontend puede ofrecer editarlo luego).
    """
    if moneda == "ARS":
        if tipo_cambio is not None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="tipo_cambio solo aplica a moneda='USD'.",
            )
        return None

    if moneda == "USD":
        if tipo_cambio is not None:
            if tipo_cambio <= 0:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"tipo_cambio debe ser > 0 (recibido: {tipo_cambio}).",
                )
            return Decimal(str(tipo_cambio))

        # Autollenar desde `tipo_cambio` (tabla del sync BNA). Best-effort.
        from app.models.tipo_cambio import TipoCambio  # noqa: PLC0415

        hoy = date.today()
        tc_row = (
            session.query(TipoCambio)
            .filter(TipoCambio.moneda == "USD", TipoCambio.fecha == hoy)
            .order_by(TipoCambio.id.desc())
            .first()
        )
        if tc_row is None or tc_row.venta in (None, 0):
            logger.warning(
                "pedidos_service: TC del día no disponible para USD (fecha=%s). "
                "Pedido se creará con tipo_cambio=NULL — el usuario deberá editarlo.",
                hoy,
            )
            return None
        return Decimal(str(tc_row.venta))

    # Defensivo: moneda con patrón validado en Pydantic, no debería llegar otra.
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=f"moneda inválida: '{moneda}' (esperado ARS|USD).",
    )


# ──────────────────────────────────────────────────────────────────────────
# Alta (creación)
# ──────────────────────────────────────────────────────────────────────────


def crear_pedido(
    session: Session,
    *,
    empresa_id: int,
    proveedor_id: int,
    moneda: Literal["ARS", "USD"],
    monto: Decimal,
    creado_por_id: int,
    tipo_cambio: Optional[Decimal] = None,
    fecha_pago_texto: Optional[str] = None,
    fecha_pago_estimada: Optional[date] = None,
    requiere_envio: bool = False,
    numero_factura: Optional[str] = None,
    facturas_documento: Optional[str] = None,
    pedidos_documento: Optional[str] = None,
    tipo: Optional[str] = None,
    responsable_id: Optional[int] = None,
) -> PedidoCompra:
    """
    Crea un pedido en estado `borrador` con número correlativo.

    - Genera número via `numeracion_service.generar_siguiente_numero`
      (tipo='pedido', empresa_id=empresa_id).
    - Inserta evento `creado` en `compras_eventos`.
    - Resuelve `tipo_cambio` vía `_resolver_tipo_cambio_para_pedido`
      (autollena con TC del día cuando corresponde).

    Args:
        session: tx activa.
        empresa_id: FK a empresas.
        proveedor_id: FK a proveedores.
        moneda: 'ARS' o 'USD'.
        monto: monto > 0.
        creado_por_id: FK a usuarios.
        tipo_cambio: cotización ARS/USD. Solo aplica a moneda='USD'.
            Si es None y moneda='USD', el servicio intenta leer el TC del
            día desde la tabla `tipo_cambio`.
        fecha_pago_texto, fecha_pago_estimada, requiere_envio, numero_factura:
            campos opcionales del pedido.

    Returns:
        El `PedidoCompra` recién creado con `id` asignado.

    Raises:
        HTTPException 400 si `monto <= 0`.
        HTTPException 400 si `tipo_cambio` es incoherente con `moneda`.
    """
    if monto <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"monto debe ser > 0 (recibido: {monto}).",
        )

    tipo_resuelto = (tipo or TIPO_PEDIDO_DEFAULT).strip()
    if tipo_resuelto not in TIPOS_PEDIDO:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"tipo debe ser uno de {sorted(TIPOS_PEDIDO)}.",
        )
    responsable_resuelto = responsable_id if responsable_id is not None else creado_por_id

    tipo_cambio_resuelto = _resolver_tipo_cambio_para_pedido(
        session,
        moneda=moneda,
        tipo_cambio=tipo_cambio,
    )

    numero, _ = numeracion_service.generar_siguiente_numero(
        session,
        tipo="pedido",
        empresa_id=empresa_id,
    )

    pedido = PedidoCompra(
        numero=numero,
        empresa_id=empresa_id,
        proveedor_id=proveedor_id,
        moneda=moneda,
        monto=monto,
        tipo_cambio=tipo_cambio_resuelto,
        fecha_pago_texto=fecha_pago_texto,
        fecha_pago_estimada=fecha_pago_estimada,
        requiere_envio=requiere_envio,
        numero_factura=numero_factura,
        facturas_documento=facturas_documento,
        pedidos_documento=pedidos_documento,
        estado="borrador",
        tipo=tipo_resuelto,
        responsable_id=responsable_resuelto,
        creado_por_id=creado_por_id,
    )
    session.add(pedido)
    session.flush()

    _registrar_evento(
        session,
        pedido=pedido,
        tipo=TiposEvento.CREADO,
        usuario_id=creado_por_id,
        payload={
            "numero": numero,
            "proveedor_id": proveedor_id,
            "empresa_id": empresa_id,
            "moneda": moneda,
            "monto": str(monto),
            "tipo_cambio": str(tipo_cambio_resuelto) if tipo_cambio_resuelto is not None else None,
        },
    )

    logger.info(
        "pedido_creado id=%s numero=%s proveedor_id=%s empresa_id=%s monto=%s %s",
        pedido.id,
        numero,
        proveedor_id,
        empresa_id,
        monto,
        moneda,
    )
    return pedido


# ──────────────────────────────────────────────────────────────────────────
# Factura documentos (option A — PR1, no alert fan-out)
# ──────────────────────────────────────────────────────────────────────────


def calcular_eje_procesal(
    tipo: str | None,
    estado: str | None,
    faltantes_resuelto_en: datetime | None = None,
) -> str | None:
    """Derive logistic/procesal axis. Financial `estado` is never rewritten.

    Mapping (design): servicio→n_a_servicio; pagado/en_cuenta_corriente→
    por_recibir; recibido→recibido; con_faltantes + null stamp→faltantes_sin_res;
    stamp set→faltantes_con_res; controlado→controlado. Other financial states
    (incl. aprobado) return None so the aprobado badge is not renamed.
    """
    if (tipo or "").strip() == "servicio":
        return "n_a_servicio"
    if estado in ("pagado", "en_cuenta_corriente"):
        return "por_recibir"
    if estado == "recibido":
        return "recibido"
    if estado == "con_faltantes":
        if faltantes_resuelto_en is None:
            return "faltantes_sin_res"
        return "faltantes_con_res"
    if estado == "controlado":
        return "controlado"
    return None


_EJE_FILTROS: Final[dict[str, Any]] = {
    "faltantes_sin_res": and_(
        PedidoCompra.tipo != "servicio",
        PedidoCompra.estado == "con_faltantes",
        PedidoCompra.faltantes_resuelto_en.is_(None),
    ),
    "faltantes_con_res": and_(
        PedidoCompra.tipo != "servicio",
        PedidoCompra.estado == "con_faltantes",
        PedidoCompra.faltantes_resuelto_en.isnot(None),
    ),
    "recibido": and_(PedidoCompra.tipo != "servicio", PedidoCompra.estado == "recibido"),
    "controlado": and_(PedidoCompra.tipo != "servicio", PedidoCompra.estado == "controlado"),
    "por_recibir": and_(
        PedidoCompra.tipo != "servicio",
        PedidoCompra.estado.in_(("pagado", "en_cuenta_corriente")),
    ),
    "n_a_servicio": PedidoCompra.tipo == "servicio",
}


def aplicar_filtro_tipo(condiciones: list[Any], tipo: str | None) -> None:
    """Append comma-OR tipo filter to a listar_pedidos condition list."""
    if tipo is None:
        return
    tipos = [t.strip() for t in tipo.split(",") if t.strip()]
    if not tipos:
        return
    if len(tipos) == 1:
        condiciones.append(PedidoCompra.tipo == tipos[0])
    else:
        condiciones.append(PedidoCompra.tipo.in_(tipos))


def aplicar_filtro_eje_procesal(condiciones: list[Any], eje_procesal: str | None) -> None:
    """Append comma-OR eje_procesal filter matching calcular_eje_procesal."""
    if eje_procesal is None:
        return
    ejes = [e.strip() for e in eje_procesal.split(",") if e.strip()]
    if not ejes:
        return
    clauses = [_EJE_FILTROS[eje] for eje in ejes if eje in _EJE_FILTROS]
    if not clauses:
        condiciones.append(false())
        return
    if len(clauses) == 1:
        condiciones.append(clauses[0])
        return
    condiciones.append(or_(*clauses))


def es_factura_cargada(session: Session, pedido_id: int) -> bool:
    """Cargada ⇔ ≥1 row with ERP check. Row presence is constancia only."""
    count = (
        session.query(PedidoFacturaDocumento)
        .filter(
            PedidoFacturaDocumento.pedido_id == pedido_id,
            PedidoFacturaDocumento.cargada.is_(True),
        )
        .count()
    )
    return count > 0


def tiene_numero_factura(session: Session, pedido_id: int) -> bool:
    """Constancia ⇔ ≥1 normalized factura row, whether or not cargada."""
    count = session.query(PedidoFacturaDocumento).filter(PedidoFacturaDocumento.pedido_id == pedido_id).count()
    return count > 0


def chips_visibilidad_batch(session: Session, pedido_ids: list[int]) -> dict[int, dict[str, Any]]:
    """Batch factura flags + latest OC-match status for list/detail chips.

    Returns `{pedido_id: {factura_cargada, tiene_numero_factura, oc_match_status}}`.
    `factura_cargada` follows ERP checks, not mere row presence.
    """
    out: dict[int, dict[str, Any]] = {
        int(pid): {"factura_cargada": False, "tiene_numero_factura": False, "oc_match_status": None}
        for pid in pedido_ids
    }
    if not pedido_ids:
        return out

    factura_rows = (
        session.query(PedidoFacturaDocumento.pedido_id, func.count(PedidoFacturaDocumento.id))
        .filter(PedidoFacturaDocumento.pedido_id.in_(pedido_ids))
        .group_by(PedidoFacturaDocumento.pedido_id)
        .all()
    )
    for pid, cnt in factura_rows:
        if int(cnt) >= 1:
            out[int(pid)]["tiene_numero_factura"] = True

    cargada_rows = (
        session.query(PedidoFacturaDocumento.pedido_id, func.count(PedidoFacturaDocumento.id))
        .filter(
            PedidoFacturaDocumento.pedido_id.in_(pedido_ids),
            PedidoFacturaDocumento.cargada.is_(True),
        )
        .group_by(PedidoFacturaDocumento.pedido_id)
        .all()
    )
    for pid, cnt in cargada_rows:
        if int(cnt) >= 1:
            out[int(pid)]["factura_cargada"] = True

    latest_ids = (
        session.query(OcMatchJob.pedido_id, func.max(OcMatchJob.id).label("max_id"))
        .filter(OcMatchJob.pedido_id.in_(pedido_ids))
        .group_by(OcMatchJob.pedido_id)
        .all()
    )
    max_by_pedido = {int(pid): int(max_id) for pid, max_id in latest_ids if max_id is not None}
    if max_by_pedido:
        job_rows = (
            session.query(OcMatchJob.id, OcMatchJob.pedido_id, OcMatchJob.status)
            .filter(OcMatchJob.id.in_(list(max_by_pedido.values())))
            .all()
        )
        for _jid, pid, match_status in job_rows:
            out[int(pid)]["oc_match_status"] = match_status
    return out


@dataclass(frozen=True)
class OpPedidosNumeros:
    """Pricing `P-…` numbers for an OP list/detail cell.

    `sin_imputar` is True when numbers come only from `items_registrados` /
    `items_editados` (OP still pending pay) — UI shows muted + "sin imputar".
    After `ejecutar_pago`, imputations win and `sin_imputar` is False.
    """

    numeros: list[str]
    sin_imputar: bool = False


def pedidos_numeros_por_op_batch(session: Session, op_ids: list[int]) -> dict[int, OpPedidosNumeros]:
    """Pricing `P-…` numbers linked to each OP.

    Prefer pedido imputations (post-pay). When an OP has none yet, fall back to
    `pedido_compra` ids in the latest `items_registrados` / `items_editados`
    event so the Pedidos column is visible from create.

    Reversals are ignored so anulado/reimputado links do not leak stale numbers.
    `a_cuenta` with no pedido destinos yields an empty list (no placeholder).
    """
    normalized_ids = [int(oid) for oid in op_ids]
    out: dict[int, OpPedidosNumeros] = {oid: OpPedidosNumeros(numeros=[], sin_imputar=False) for oid in normalized_ids}
    if not normalized_ids:
        return out

    rows = (
        session.query(Imputacion.origen_id, PedidoCompra.numero)
        .join(PedidoCompra, PedidoCompra.id == Imputacion.destino_id)
        .filter(
            Imputacion.origen_tipo == "orden_pago",
            Imputacion.origen_id.in_(normalized_ids),
            Imputacion.destino_tipo == "pedido_compra",
            Imputacion.es_reversal.is_(False),
        )
        .order_by(PedidoCompra.numero.asc())
        .all()
    )
    seen: dict[int, set[str]] = {oid: set() for oid in normalized_ids}
    numeros_imp: dict[int, list[str]] = {oid: [] for oid in normalized_ids}
    for origen_id, numero in rows:
        oid = int(origen_id)
        num = str(numero) if numero is not None else ""
        if not num or num in seen[oid]:
            continue
        seen[oid].add(num)
        numeros_imp[oid].append(num)

    for oid, nums in numeros_imp.items():
        if nums:
            out[oid] = OpPedidosNumeros(numeros=nums, sin_imputar=False)

    missing = [oid for oid in normalized_ids if not out[oid].numeros]
    if not missing:
        return out

    events = (
        session.query(CompraEvento)
        .filter(
            CompraEvento.entidad_tipo == CompraEvento.ENTIDAD_TIPO_ORDEN_PAGO,
            CompraEvento.entidad_id.in_(missing),
            CompraEvento.tipo.in_(("items_registrados", "items_editados")),
        )
        .order_by(CompraEvento.entidad_id.asc(), CompraEvento.id.desc())
        .all()
    )
    latest_by_op: dict[int, CompraEvento] = {}
    for ev in events:
        oid = int(ev.entidad_id)
        if oid not in latest_by_op:
            latest_by_op[oid] = ev

    pedido_ids_by_op: dict[int, list[int]] = {}
    all_pedido_ids: set[int] = set()
    for oid, ev in latest_by_op.items():
        items = (ev.payload or {}).get("items") or []
        pids: list[int] = []
        for it in items:
            if it.get("tipo") != "pedido_compra" or it.get("id") is None:
                continue
            try:
                pid = int(it["id"])
            except (TypeError, ValueError):
                continue
            if pid not in pids:
                pids.append(pid)
        if pids:
            pedido_ids_by_op[oid] = pids
            all_pedido_ids.update(pids)

    if not all_pedido_ids:
        return out

    numero_by_id = {
        int(pid): str(numero)
        for pid, numero in (
            session.query(PedidoCompra.id, PedidoCompra.numero).filter(PedidoCompra.id.in_(all_pedido_ids)).all()
        )
        if numero is not None
    }
    for oid, pids in pedido_ids_by_op.items():
        nums = [numero_by_id[pid] for pid in pids if pid in numero_by_id]
        # Stable display order like the imputation path.
        nums_sorted = sorted(nums)
        if nums_sorted:
            out[oid] = OpPedidosNumeros(numeros=nums_sorted, sin_imputar=True)
    return out


def persist_factura_documento(
    session: Session,
    *,
    pedido: PedidoCompra,
    numero: str,
    created_by_id: int,
) -> Optional[PedidoFacturaDocumento]:
    """Insert a constancia factura row or skip overflow / casefold-duplicate.

    Shared alta path for manual POST and OC Match writeback. Tokens longer than
    100 characters are logged and skipped. Casefold duplicates keep first-seen
    casing and do not change `cargada`. Does not notify. Returns the existing
    row on skip-dupe, None on overflow/empty.
    """
    numero_norm = (numero or "").strip()
    if not numero_norm:
        return None
    if len(numero_norm) > FACTURA_NUMERO_MAX_LEN:
        logger.warning(
            "skip factura numero overflow pedido_id=%s len=%s",
            pedido.id,
            len(numero_norm),
        )
        return None
    existing = (
        session.query(PedidoFacturaDocumento)
        .filter(PedidoFacturaDocumento.pedido_id == pedido.id)
        .order_by(PedidoFacturaDocumento.id)
        .all()
    )
    for row in existing:
        if row.numero.casefold() == numero_norm.casefold():
            return row
    row = PedidoFacturaDocumento(
        pedido_id=pedido.id,
        numero=numero_norm,
        created_by_id=created_by_id,
        cargada=False,
    )
    session.add(row)
    session.flush()
    return row


def seed_factura_documentos(session: Session, pedido: PedidoCompra) -> list[PedidoFacturaDocumento]:
    """Backfill rows from `facturas_documento` tokens. Explicit only — never chips/GET.

    Skips tokens longer than 100 characters (logged). Casefold-dedupes per
    pedido and keeps first-seen casing. Does not re-seed when rows exist.
    Leaves the raw `facturas_documento` field unchanged.
    """
    existing = (
        session.query(PedidoFacturaDocumento)
        .filter(PedidoFacturaDocumento.pedido_id == pedido.id)
        .order_by(PedidoFacturaDocumento.id)
        .all()
    )
    if existing:
        return existing

    rows: list[PedidoFacturaDocumento] = []
    seen: set[str] = set()
    for numero in split_facturas_documento_tokens(pedido.facturas_documento):
        if len(numero) > FACTURA_NUMERO_MAX_LEN:
            logger.warning(
                "skip factura seed overflow pedido_id=%s len=%s",
                pedido.id,
                len(numero),
            )
            continue
        key = numero.casefold()
        if key in seen:
            continue
        seen.add(key)
        row = PedidoFacturaDocumento(
            pedido_id=pedido.id,
            numero=numero,
            created_by_id=pedido.creado_por_id,
            cargada=False,
        )
        session.add(row)
        rows.append(row)
    if rows:
        session.flush()
    return rows


def agregar_factura_documento(
    session: Session,
    *,
    pedido_id: int,
    numero: str,
    user_id: int,
) -> PedidoFacturaDocumento:
    """Persist a constancia factura row via the shared alta path. Empty number → 422. Does not notify."""
    pedido = _obtener_pedido_o_404(session, pedido_id)
    numero_norm = (numero or "").strip()
    if not numero_norm:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="numero de factura no puede estar vacío.",
        )
    row = persist_factura_documento(
        session,
        pedido=pedido,
        numero=numero_norm,
        created_by_id=user_id,
    )
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="numero de factura no puede superar 100 caracteres.",
        )
    return row


def deshacer_factura_documento(
    session: Session,
    *,
    pedido_id: int,
    row_id: int,
    ahora: Optional[datetime] = None,
) -> None:
    """Remove a just-added row within the 5-minute undo window. After that → 409.

    Also marks the fan-out `compras.factura_cargada` notifications DESCARTADA.
    """
    _obtener_pedido_o_404(session, pedido_id)
    row = session.get(PedidoFacturaDocumento, row_id)
    if row is None or row.pedido_id != pedido_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Factura documento id={row_id} no encontrado en pedido {pedido_id}.",
        )
    created_at = _as_aware_utc(row.created_at)
    if _ahora_utc(ahora) - created_at > FACTURA_UNDO_WINDOW:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="La ventana de 5 minutos para deshacer la carga de factura ya expiró.",
        )
    from app.services import compras_alertas_service

    compras_alertas_service.retractar_factura_cargada(
        session,
        pedido_id=pedido_id,
        factura_row_id=row_id,
        ahora=_ahora_utc(ahora),
    )
    session.delete(row)
    session.flush()


def marcar_factura_cargada(
    session: Session,
    *,
    pedido_id: int,
    row_id: int,
    cargada: bool,
    user_id: int,
    ahora: Optional[datetime] = None,
) -> PedidoFacturaDocumento:
    """Toggle the Administración ERP check on one factura row.

    Check starts `FACTURA_CARGADA_ALERT_DELAY` from `cargada_marked_at`.
    Re-check while already cargada is a no-op (timer stays). Uncheck
    cancels a pending alert without deleting the row. Re-check after
    uncheck starts a new window and clears `alerta_disparada_at`.
    """
    _obtener_pedido_o_404(session, pedido_id)
    row = session.get(PedidoFacturaDocumento, row_id)
    if row is None or row.pedido_id != pedido_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Factura documento id={row_id} no encontrado en pedido {pedido_id}.",
        )
    stamp = _ahora_utc(ahora)
    if cargada:
        if row.cargada:
            return row
        row.cargada = True
        row.cargada_marked_at = stamp
        row.cargada_marked_by_id = user_id
        row.alerta_pendiente_hasta = stamp + FACTURA_CARGADA_ALERT_DELAY
        row.alerta_disparada_at = None
    else:
        if not row.cargada:
            return row
        row.cargada = False
        row.cargada_marked_at = None
        row.cargada_marked_by_id = None
        row.alerta_pendiente_hasta = None
    session.flush()
    return row


def listar_factura_documentos(session: Session, pedido_id: int) -> list[PedidoFacturaDocumento]:
    """Constancia rows for detalle, ordered by insert."""
    return (
        session.query(PedidoFacturaDocumento)
        .filter(PedidoFacturaDocumento.pedido_id == pedido_id)
        .order_by(PedidoFacturaDocumento.id)
        .all()
    )


# ──────────────────────────────────────────────────────────────────────────
# Edición
# ──────────────────────────────────────────────────────────────────────────


def editar_pedido(
    session: Session,
    *,
    pedido_id: int,
    user_id: int,
    actor: Optional[Usuario] = None,
    **campos: Any,
) -> PedidoCompra:
    """
    Edita un pedido aplicando reglas por estado (REQ-PED-006).

    Estados y campos editables:
      - `borrador`: todos los campos de `CAMPOS_EDITABLES_BORRADOR`.
      - `aprobado` / `pagado_parcial` / `pagado`: solo campos de
        `CAMPOS_EDITABLES_APROBADO` (numero_factura, tipo_cambio, observaciones).
        Estos campos son metadata y no disparan recalculos en CC/imputaciones.
      - Cualquier otro estado → HTTP 409.

    Side effects:
      - Inserta evento `editado` con payload `{campos_cambiados}`.
      - Si se editó `numero_factura` → invoca
        `erp_matching_service.match_forward(session, pedido_compra_id=...)`
        en la misma transacción (auto-match).

    Args:
        session: tx activa.
        pedido_id: PK del pedido.
        user_id: usuario que edita (auditoría).
        **campos: campos a actualizar. Se ignoran claves desconocidas.

    Returns:
        El `PedidoCompra` actualizado.

    Raises:
        HTTPException 404: si no existe.
        HTTPException 409: si el estado no permite editar el conjunto de
            campos solicitado.
        HTTPException 400: si un campo es inválido (moneda/monto).
    """
    pedido = _obtener_pedido_o_404(session, pedido_id)
    order_sell_ins.take_turn(session, pedido)

    tipo_en_payload = "tipo" in campos
    responsable_en_payload = "responsable_id" in campos
    tipo_solicitado = campos.pop("tipo", None)
    responsable_solicitado = campos.pop("responsable_id", None)

    # Track tipo/responsable in the same `diff` + `editado` event as other fields
    # (GGA: must not mutate silently outside the audit payload).
    meta_diff: dict[str, dict[str, Any]] = {}

    if tipo_en_payload and tipo_solicitado is not None and tipo_solicitado != pedido.tipo:
        if not _actor_es_admin(actor):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Solo un admin puede cambiar el tipo del pedido luego de crearlo.",
            )
        tipo_norm = str(tipo_solicitado).strip()
        if tipo_norm not in TIPOS_PEDIDO:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"tipo debe ser uno de {sorted(TIPOS_PEDIDO)}.",
            )
        meta_diff["tipo"] = {
            "antes": _serializar_valor(pedido.tipo),
            "despues": _serializar_valor(tipo_norm),
        }
        pedido.tipo = tipo_norm

    if responsable_en_payload and responsable_solicitado is not None:
        nuevo_responsable = int(responsable_solicitado)
        if nuevo_responsable != pedido.responsable_id:
            if not _puede_editar_responsable(actor, pedido):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Solo el creador o un admin pueden cambiar el responsable.",
                )
            meta_diff["responsable_id"] = {
                "antes": _serializar_valor(pedido.responsable_id),
                "despues": _serializar_valor(nuevo_responsable),
            }
            pedido.responsable_id = nuevo_responsable

    if pedido.estado == "borrador":
        editables = CAMPOS_EDITABLES_BORRADOR
    elif pedido.estado in {"aprobado", "pagado_parcial", "pagado"}:
        editables = CAMPOS_EDITABLES_APROBADO
    else:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"No se puede editar un pedido en estado '{pedido.estado}'. "
                f"Estados editables: borrador, aprobado, pagado_parcial, pagado."
            ),
        )

    # F5 — tipo_cambio is no longer editable via this endpoint in non-borrador states (FR5.9, AC5.6).
    # In 'borrador', tipo_cambio is still a valid setup field (CAMPOS_EDITABLES_BORRADOR).
    # In 'aprobado' / 'pagado_parcial' / 'pagado', TC corrections go through PUT /tipo-cambio.
    # Specific 422 before the generic rejection path for a more actionable error message.
    if pedido.estado != "borrador" and "tipo_cambio" in campos and campos.get("tipo_cambio") is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                "tipo_cambio ya no es editable por esta vía. "
                "Usá PUT /pedidos/{id}/tipo-cambio para ajustar el TC del pedido."
            ),
        )

    # Filtrar y validar campos
    campos_aplicables = {k: v for k, v in campos.items() if k in editables and v is not None}
    campos_rechazados = {k: v for k, v in campos.items() if k not in editables and v is not None}
    if campos_rechazados:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Los siguientes campos no son editables en estado '{pedido.estado}': "
                f"{sorted(campos_rechazados.keys())}. Editables: {sorted(editables)}."
            ),
        )

    # Validaciones de negocio puntuales
    if "monto" in campos_aplicables:
        nuevo_monto = Decimal(str(campos_aplicables["monto"]))
        if nuevo_monto <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"monto debe ser > 0 (recibido: {nuevo_monto}).",
            )
        campos_aplicables["monto"] = nuevo_monto
    if "moneda" in campos_aplicables:
        if campos_aplicables["moneda"] not in {"ARS", "USD"}:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"moneda inválida: '{campos_aplicables['moneda']}'.",
            )

    # tipo_cambio: validar coherencia con moneda FINAL (la que queda tras
    # aplicar los cambios). Si el usuario no tocó `moneda` se usa la actual.
    if "tipo_cambio" in campos_aplicables or "moneda" in campos_aplicables:
        moneda_final = campos_aplicables.get("moneda", pedido.moneda)
        tc_final = campos_aplicables.get(
            "tipo_cambio",
            pedido.tipo_cambio if "tipo_cambio" not in campos_aplicables else None,
        )
        # Solo re-resolvemos si el usuario mandó tipo_cambio explícito o cambió moneda.
        # Cuando solo cambia moneda ARS→USD y no mandó TC, intentamos autollenar.
        if "tipo_cambio" in campos_aplicables:
            campos_aplicables["tipo_cambio"] = _resolver_tipo_cambio_para_pedido(
                session, moneda=moneda_final, tipo_cambio=tc_final
            )
        elif "moneda" in campos_aplicables and moneda_final == "ARS" and pedido.tipo_cambio is not None:
            # Si pasa de USD→ARS, el TC previo queda inválido → forzar a None.
            campos_aplicables["tipo_cambio"] = None
        elif "moneda" in campos_aplicables and moneda_final == "USD" and pedido.tipo_cambio is None:
            # ARS→USD sin TC explícito → autollenar best-effort.
            campos_aplicables["tipo_cambio"] = _resolver_tipo_cambio_para_pedido(
                session, moneda="USD", tipo_cambio=None
            )

    # ERP links (ct_transaction_id, oc_*) are validated against the proveedor's
    # supp_id when they are created, and nothing re-validates them afterwards.
    # Swapping the proveedor would silently leave them pointing at another
    # supplier's invoice/PO, so require an explicit unlink first.
    if "proveedor_id" in campos_aplicables and campos_aplicables["proveedor_id"] != pedido.proveedor_id:
        if pedido.ct_transaction_id is not None or pedido.oc_poh_id is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "No se puede cambiar el proveedor de un pedido con factura u orden "
                    "de compra del ERP vinculada. Desvinculá el documento primero."
                ),
            )

    # `numero` embeds empresa_id (P-{empresa_id:02d}-{anio}-{correlativo}) and each
    # company owns its own sequence, so moving a draft to another company must
    # re-issue the number from that company's counter, in this same transaction.
    # Only reachable in 'borrador': empresa_id is not editable in later states.
    if "empresa_id" in campos_aplicables and campos_aplicables["empresa_id"] != pedido.empresa_id:
        nuevo_numero, _ = numeracion_service.generar_siguiente_numero(
            session,
            tipo="pedido",
            empresa_id=campos_aplicables["empresa_id"],
        )
        campos_aplicables["numero"] = nuevo_numero

    diff: dict[str, dict[str, Any]] = dict(meta_diff)
    numero_factura_cambio = False
    for campo, nuevo_valor in campos_aplicables.items():
        valor_anterior = getattr(pedido, campo)
        if valor_anterior != nuevo_valor:
            diff[campo] = {"antes": _serializar_valor(valor_anterior), "despues": _serializar_valor(nuevo_valor)}
            setattr(pedido, campo, nuevo_valor)
            if campo == "numero_factura":
                numero_factura_cambio = True

    if not diff:
        return pedido  # nada que cambiar

    session.flush()

    _registrar_evento(
        session,
        pedido=pedido,
        tipo=TiposEvento.EDITADO,
        usuario_id=user_id,
        payload={"campos_cambiados": diff},
    )

    if numero_factura_cambio and pedido.numero_factura:
        # Auto-match forward — best-effort, no bloqueante
        try:
            erp_matching_service.match_forward(
                session,
                pedido_compra_id=pedido.id,
                usuario_id=user_id,
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception(
                "editar_pedido: match_forward falló para pedido_id=%s: %s",
                pedido.id,
                exc,
            )

    logger.info(
        "pedido_editado id=%s estado=%s campos=%s",
        pedido.id,
        pedido.estado,
        sorted(diff.keys()),
    )
    return pedido


def _serializar_valor(valor: Any) -> Any:
    """Convierte valores no-JSON-serializables (date, Decimal) a string."""
    if isinstance(valor, (date, datetime)):
        return valor.isoformat()
    if isinstance(valor, Decimal):
        return str(valor)
    return valor


# ──────────────────────────────────────────────────────────────────────────
# Transiciones (state machine)
# ──────────────────────────────────────────────────────────────────────────


def transicionar(
    session: Session,
    *,
    pedido_id: int,
    accion: str,
    user_id: int,
    motivo: Optional[str] = None,
    fecha_pago_estimada: Optional[date] = None,
    sell_ins_read: Optional[str] = None,
) -> PedidoCompra:
    """
    Aplica una transición manual según la matriz `TRANSICIONES_VALIDAS`.

    Acciones soportadas (design §6):
      - `enviar_aprobacion`, `cancelar` (desde borrador)
      - `aprobar`, `rechazar_devolver`, `rechazar_cancelar` (desde pendiente_aprobacion)
      - `reabrir`, `cancelar_definitivo` (desde rechazado)
      - `cancelar_aprobado` (desde aprobado — con reverso en CC)

    Side effects por acción:
      - `aprobar`: set `aprobado_por_id` y `fecha_pago_estimada` (si se pasa).
        Inserta movimiento `debe` en `cc_proveedor_movimientos` por el monto
        del pedido (design §6 nota).
      - `cancelar_aprobado`: inserta `ajuste` con `signo_ajuste=-1` en CC
        para compensar el debe previo (reverso contable).
      - Su sell in, en la misma tx (`order_sell_ins`): cancelar lo anula, devolver a borrador lo
        pausa y aprobar un pedido devuelto lo actualiza y revisa. El evento guarda qué pasó con cada uno.
      - Todas: insertan evento en `compras_eventos`.

    Args:
        session: tx activa.
        pedido_id: PK del pedido.
        accion: clave de la matriz.
        user_id: usuario ejecutando (auditoría + aprobador).
        motivo: texto libre — obligatorio para `rechazar_*`, `cancelar_*`.
        fecha_pago_estimada: se aplica solo en `aprobar`.
        sell_ins_read: en `aprobar` un pedido devuelto, `order_sell_ins.fingerprint` de lo que leyó el aprobador.

    Returns:
        El pedido con el nuevo estado.

    Raises:
        HTTPException 409: lo que pasaría con su sell in no es lo que se leyó (cambió su factura, por ejemplo).
        HTTPException 404: pedido inexistente.
        HTTPException 400: transición inválida (combo estado+accion no existe).
    """
    pedido = _obtener_pedido_o_404(session, pedido_id)
    order_sell_ins.take_turn(session, pedido)

    clave = (pedido.estado, accion)
    if clave not in TRANSICIONES_VALIDAS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Transición no permitida: estado='{pedido.estado}' accion='{accion}'. "
                f"Combos válidos: {sorted(TRANSICIONES_VALIDAS.keys())}."
            ),
        )

    nuevo_estado = TRANSICIONES_VALIDAS[clave]
    estado_previo = pedido.estado
    payload: dict[str, Any] = {"estado_previo": estado_previo, "estado_nuevo": nuevo_estado}
    if motivo:
        payload["motivo"] = motivo

    # Side effects específicos por acción
    if accion == "aprobar":
        pedido.aprobado_por_id = user_id
        if fecha_pago_estimada is not None:
            pedido.fecha_pago_estimada = fecha_pago_estimada
            payload["fecha_pago_estimada"] = fecha_pago_estimada.isoformat()
        # F1 — Capture tipo_cambio_original at approval time (immutable after this).
        # Only set if not already populated (idempotent: won't overwrite on re-approval).
        if pedido.tipo_cambio_original is None and pedido.tipo_cambio is not None:
            pedido.tipo_cambio_original = pedido.tipo_cambio
        # Inserta DEBE en CC por el monto total del pedido
        cc_proveedor_service.insertar_mov(
            session,
            proveedor_id=pedido.proveedor_id,
            empresa_id=pedido.empresa_id,
            fecha_movimiento=date.today(),
            tipo="debe",
            monto=Decimal(pedido.monto),
            moneda=pedido.moneda,  # type: ignore[arg-type]
            origen_tipo="pedido_compra",
            origen_id=pedido.id,
            descripcion=f"Aprobación pedido {pedido.numero}",
            creado_por_id=user_id,
        )
    elif accion == "cancelar_aprobado":
        # Reverso en CC: ajuste con signo -1 por el monto del pedido
        cc_proveedor_service.insertar_mov(
            session,
            proveedor_id=pedido.proveedor_id,
            empresa_id=pedido.empresa_id,
            fecha_movimiento=date.today(),
            tipo="ajuste",
            monto=Decimal(pedido.monto),
            moneda=pedido.moneda,  # type: ignore[arg-type]
            origen_tipo="cancelacion_pedido",
            origen_id=pedido.id,
            descripcion=f"Cancelación pedido aprobado {pedido.numero}",
            creado_por_id=user_id,
            signo_ajuste=-1,
        )

    revisa_sell_in = accion == "aprobar" and bool(paused(session, [pedido.id]))
    pedido.estado = nuevo_estado
    session.flush()
    sell_in = {}
    if nuevo_estado == "cancelado":
        sell_in = order_sell_ins.void_for_order(session, pedido, user_id, motivo)
    elif nuevo_estado == "rechazado":  # vuelve para corregirse: no lo pierde
        sell_in = order_sell_ins.pause(session, pedido, user_id, motivo)
    elif revisa_sell_in:
        filas, sell_in = order_sell_ins.recheck(session, pedido, user_id)
        if filas and order_sell_ins.fingerprint(filas) != sell_ins_read:
            # Sin lo leído, la pestaña es de antes de que se pidiera: releer no alcanza, hay que recargarla.
            detalle = (
                "El sell in de este pedido cambió desde que lo leíste. Revisalo y volvé a aprobar."
                if sell_ins_read is not None
                else "Recargá la página para ver qué pasa con el sell in de este pedido y volvé a aprobar."
            )
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detalle)
    if sell_in:
        payload["sell_in"] = sell_in

    # Evento contextualizado
    tipo_evento = _tipo_evento_para_accion(accion)
    _registrar_evento(
        session,
        pedido=pedido,
        tipo=tipo_evento,
        usuario_id=user_id,
        payload=payload,
    )

    logger.info(
        "pedido_transicion id=%s %s --(%s)--> %s user_id=%s",
        pedido.id,
        estado_previo,
        accion,
        nuevo_estado,
        user_id,
    )

    # Feature D — al aprobar un clon que nació `pendiente_aprobacion` por
    # cambios financieros, disparar la transferencia de imputaciones
    # congeladas en el original (opción Z). Si la aprobación viene sobre un
    # pedido NO-clon, es no-op.
    if accion == "aprobar" and pedido.corregido_desde_id is not None:
        take_payment_turn(session, [pedido.corregido_desde_id])  # nadie le desimputa un pago mientras se transfiere
        _aplicar_transferencia_correccion_al_aprobar(session, clon=pedido, user_id=user_id)

    return pedido


def _tipo_evento_para_accion(accion: str) -> str:
    """Mapea una acción de transición a su `tipo` en `compras_eventos`."""
    mapping = {
        "enviar_aprobacion": TiposEvento.ENVIADO_APROBACION,
        "aprobar": TiposEvento.APROBADO,
        "rechazar_devolver": TiposEvento.RECHAZADO,
        "rechazar_cancelar": TiposEvento.CANCELADO,
        "reabrir": TiposEvento.REABIERTO,
        "cancelar_definitivo": TiposEvento.CANCELADO,
        "cancelar": TiposEvento.CANCELADO,
        "cancelar_aprobado": TiposEvento.CANCELADO,
    }
    return mapping.get(accion, accion)


# ──────────────────────────────────────────────────────────────────────────
# Transiciones automáticas (disparadas por imputaciones)
# ──────────────────────────────────────────────────────────────────────────


def calcular_saldos_pendientes_batch(session: Session, pedido_ids: list[int]) -> dict[int, Decimal]:
    """
    Calcula saldo pendiente de múltiples pedidos en una sola query (sin N+1).

    Usa la misma fórmula que `calcular_saldo_pendiente_pedido` pero agregada
    por pedido. Cuando un pedido no tiene imputaciones, no aparece en el
    GROUP BY pero el saldo es igual al monto del pedido — el caller debe
    fallbackear a `pedido.monto` si la key no está en el dict.

    IMPORTANTE: filtra por `moneda_imputada == pedido.moneda`. Si una imp
    se grabó en moneda distinta al pedido (caso edge de cross-moneda mal
    cargada), NO descuenta — el saldo se mantiene en la moneda nativa
    del pedido. Sin este filtro, un pedido USD con imp ARS sumaba el
    monto ARS como si fuera USD y daba saldos negativos absurdos.

    Returns:
        dict {pedido_id: imputado_efectivo} en la moneda de cada pedido.
        El caller hace `pedido.monto - dict.get(pedido_id, 0)`.
    """
    from sqlalchemy import case, func as sa_func  # noqa: PLC0415
    from sqlalchemy import select  # noqa: PLC0415

    from app.models.imputacion import Imputacion  # noqa: PLC0415
    from app.models.pedido_compra import PedidoCompra  # noqa: PLC0415

    if not pedido_ids:
        return {}

    # Sumamos cada imputación con su signo: no-reversal suma, reversal resta.
    # JOIN con pedido para filtrar imps en la moneda nativa del pedido.
    signed_sum = sa_func.sum(
        case(
            (Imputacion.es_reversal.is_(True), -Imputacion.monto_imputado),
            else_=Imputacion.monto_imputado,
        )
    )
    rows = session.execute(
        select(Imputacion.destino_id, signed_sum)
        .join(PedidoCompra, PedidoCompra.id == Imputacion.destino_id)
        .where(
            Imputacion.destino_tipo == "pedido_compra",
            Imputacion.destino_id.in_(pedido_ids),
            Imputacion.moneda_imputada == PedidoCompra.moneda,
        )
        .group_by(Imputacion.destino_id)
    ).all()
    return {int(pid): Decimal(total or 0) for pid, total in rows}


def calcular_oc_totales_batch(
    session: Session,
    oc_keys_por_pedido: dict[int, tuple[int, int, int]],
) -> dict[int, tuple[int, Decimal]]:
    """Composición de la OC vinculada, en batch (1 query fija sin importar N).

    Args:
        oc_keys_por_pedido: {pedido_id: (oc_comp_id, oc_bra_id, oc_poh_id)}.
            El caller lo arma con los PedidoCompra YA en memoria (0 queries
            extra) y omite los pedidos sin OC. Vacío → {}.

    Returns:
        {pedido_id: (lineas, unidades)} — `lineas` = COUNT(DISTINCT pod_id),
        `unidades` = SUM(pod_qty). Un pedido AUSENTE del dict significa "la OC
        no tiene líneas en el ERP" → el caller deja ambos campos en None.

    ERP read-only: solo SELECT.
    """
    from sqlalchemy import func as sa_func, select, tuple_  # noqa: PLC0415

    from app.models.purchase_order_detail import PurchaseOrderDetail  # noqa: PLC0415

    if not oc_keys_por_pedido:
        return {}

    triples = sorted(set(oc_keys_por_pedido.values()))
    rows = session.execute(
        select(
            PurchaseOrderDetail.comp_id,
            PurchaseOrderDetail.bra_id,
            PurchaseOrderDetail.poh_id,
            sa_func.count(sa_func.distinct(PurchaseOrderDetail.pod_id)).label("lineas"),
            sa_func.coalesce(sa_func.sum(PurchaseOrderDetail.pod_qty), 0).label("unidades"),
        )
        .where(
            tuple_(
                PurchaseOrderDetail.comp_id,
                PurchaseOrderDetail.bra_id,
                PurchaseOrderDetail.poh_id,
            ).in_(triples)
        )
        .group_by(
            PurchaseOrderDetail.comp_id,
            PurchaseOrderDetail.bra_id,
            PurchaseOrderDetail.poh_id,
        )
    ).all()

    por_triple = {(int(c), int(b), int(p)): (int(n), Decimal(q or 0)) for c, b, p, n, q in rows}
    return {pid: por_triple[k] for pid, k in oc_keys_por_pedido.items() if k in por_triple}


def calcular_saldo_pendiente_pedido(session: Session, pedido_id: int) -> Decimal:
    """
    Saldo pendiente efectivo de un pedido.

    Fórmula:
        saldo = monto - (imputado_no_reversal - imputado_reversal)

    Donde:
        - `imputado_no_reversal`: suma de imputaciones con `es_reversal=False`
          cuyo destino es este pedido.
        - `imputado_reversal`: suma de imputaciones con `es_reversal=True`
          cuyo destino es este pedido (compensan la imputación original).

    Cuando una imputación se reimputa a OTRO destino, se inserta el
    reversal al destino original → el reversal descuenta correctamente
    este pedido.
    """
    from sqlalchemy import func as sa_func  # noqa: PLC0415
    from sqlalchemy import select  # noqa: PLC0415

    from app.models.imputacion import Imputacion  # noqa: PLC0415

    pedido = _obtener_pedido_o_404(session, pedido_id)

    # No-reversal
    imputado_no_reversal = session.execute(
        select(sa_func.coalesce(sa_func.sum(Imputacion.monto_imputado), 0)).where(
            Imputacion.destino_tipo == "pedido_compra",
            Imputacion.destino_id == pedido.id,
            Imputacion.moneda_imputada == pedido.moneda,
            Imputacion.es_reversal.is_(False),
        )
    ).scalar_one()

    # Reversal
    imputado_reversal = session.execute(
        select(sa_func.coalesce(sa_func.sum(Imputacion.monto_imputado), 0)).where(
            Imputacion.destino_tipo == "pedido_compra",
            Imputacion.destino_id == pedido.id,
            Imputacion.moneda_imputada == pedido.moneda,
            Imputacion.es_reversal.is_(True),
        )
    ).scalar_one()

    imputado_efectivo = Decimal(imputado_no_reversal) - Decimal(imputado_reversal)
    return Decimal(pedido.monto) - imputado_efectivo


# ──────────────────────────────────────────────────────────────────────────
# TC ponderado por pedido (cross-moneda, FR-005 / FR-008)
# ──────────────────────────────────────────────────────────────────────────


def calcular_tc_ponderado_pedido(session: Session, pedido_id: int) -> Optional[Decimal]:
    """
    TC ponderado por aporte de imputaciones cross-moneda sobre un pedido.

    Fórmula:
        tc_pond = SUM(imp.tipo_cambio * imp.monto_imputado)
                  / SUM(imp.monto_imputado)
        WHERE imp.destino_tipo = 'pedido_compra'
          AND imp.destino_id = pedido.id
          AND imp.moneda_imputada = pedido.moneda
          AND imp.tipo_cambio IS NOT NULL
          AND imp.es_reversal = FALSE

    Interpretación: numerador = total en moneda OP origen aportado, denominador
    = total en moneda destino imputado. Cociente = unidades de moneda origen
    por unidad de moneda destino, ponderado por aporte.

    Reversals excluidos (append-only: imp original sigue contando si la
    reversal aún no fue compensada por una nueva imp). El TC ponderado
    describe el costo histórico declarado de las imps activas; los reversals
    se descuentan correctamente en `calcular_saldos_pendientes_batch`.

    Args:
        session: tx activa.
        pedido_id: id del pedido.

    Returns:
        Decimal cuantizado a 4 decimales (ROUND_HALF_UP) o None si no hay
        imps cross-moneda (denominador = 0).

    Raises:
        HTTPException 404: si el pedido no existe.
    """
    from sqlalchemy import func as sa_func  # noqa: PLC0415
    from sqlalchemy import select  # noqa: PLC0415

    from app.models.imputacion import Imputacion  # noqa: PLC0415

    pedido = _obtener_pedido_o_404(session, pedido_id)
    row = session.execute(
        select(
            sa_func.coalesce(
                sa_func.sum(Imputacion.tipo_cambio * Imputacion.monto_imputado),
                0,
            ).label("numerador"),
            sa_func.coalesce(sa_func.sum(Imputacion.monto_imputado), 0).label("denominador"),
        ).where(
            Imputacion.destino_tipo == "pedido_compra",
            Imputacion.destino_id == pedido.id,
            Imputacion.moneda_imputada == pedido.moneda,
            Imputacion.tipo_cambio.is_not(None),
            Imputacion.es_reversal.is_(False),
        )
    ).one()
    numerador = Decimal(row.numerador or 0)
    denominador = Decimal(row.denominador or 0)
    if denominador == 0:
        return None
    return (numerador / denominador).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def calcular_tc_ponderado_pedido_batch(
    session: Session,
    pedido_ids: list[int],
) -> dict[int, Optional[Decimal]]:
    """
    TC ponderado batch para múltiples pedidos en una sola query (NFR-001).

    Mismo cálculo que `calcular_tc_ponderado_pedido` pero agregado por
    `destino_id`. JOIN con `pedidos_compra` para filtrar
    `moneda_imputada == pedido.moneda` por cada pedido (cada uno puede
    tener una moneda distinta).

    Pedido ausente del result → None en el dict (no tiene imps cross-moneda,
    o todas las imps fueron same-moneda / con TC NULL).

    Args:
        session: tx activa.
        pedido_ids: lista de ids de pedidos. Si está vacía, devuelve {}.

    Returns:
        dict {pedido_id: Decimal | None}. Todos los `pedido_ids` están
        presentes en el dict (los ausentes del result = None).
    """
    from sqlalchemy import func as sa_func  # noqa: PLC0415
    from sqlalchemy import select  # noqa: PLC0415

    from app.models.imputacion import Imputacion  # noqa: PLC0415
    from app.models.pedido_compra import PedidoCompra  # noqa: PLC0415

    if not pedido_ids:
        return {}

    rows = session.execute(
        select(
            Imputacion.destino_id,
            sa_func.sum(Imputacion.tipo_cambio * Imputacion.monto_imputado).label("num"),
            sa_func.sum(Imputacion.monto_imputado).label("den"),
        )
        .join(PedidoCompra, PedidoCompra.id == Imputacion.destino_id)
        .where(
            Imputacion.destino_tipo == "pedido_compra",
            Imputacion.destino_id.in_(pedido_ids),
            Imputacion.moneda_imputada == PedidoCompra.moneda,
            Imputacion.tipo_cambio.is_not(None),
            Imputacion.es_reversal.is_(False),
        )
        .group_by(Imputacion.destino_id)
    ).all()

    result: dict[int, Optional[Decimal]] = {pid: None for pid in pedido_ids}
    for pid, num, den in rows:
        if den is None:
            continue
        den_dec = Decimal(den)
        if den_dec == 0:
            continue
        num_dec = Decimal(num or 0)
        result[int(pid)] = (num_dec / den_dec).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    return result


# ──────────────────────────────────────────────────────────────────────────
# F1 — TC ponderado Caso A (compras-op-rework PR #1)
# ──────────────────────────────────────────────────────────────────────────


def calcular_tc_ponderado_caso_a(session: Session, pedido_id: int) -> Optional[Decimal]:
    """
    TC ponderado de las imputaciones Caso A (actualizar_tc_pedido=TRUE) sobre
    un pedido.

    Caso A: OPs con `actualizar_tc_pedido=True`. Solo estas contribuyen al
    promedio ponderado. Caso B (tilde OFF) es ignorado.

    Fórmula (igual a `calcular_tc_ponderado_pedido`):
        tc_caso_a = SUM(imp.tipo_cambio * imp.monto_imputado)
                    / SUM(imp.monto_imputado)
        WHERE imp.origen_tipo='orden_pago'
          AND ordenes_pago.actualizar_tc_pedido = TRUE
          AND imp.destino_tipo='pedido_compra'
          AND imp.destino_id = pedido_id
          AND imp.tipo_cambio IS NOT NULL
          AND imp.es_reversal = FALSE

    Per AD-6 (design): la distinción Caso A/B se deriva via JOIN a
    `ordenes_pago`; no se almacena en `imputaciones`.

    Args:
        session: tx activa.
        pedido_id: id del pedido.

    Returns:
        Decimal cuantizado a 4 decimales o None si no hay Caso-A imputaciones
        (denominador = 0).
    """
    from sqlalchemy import func as sa_func  # noqa: PLC0415
    from sqlalchemy import select  # noqa: PLC0415

    from app.models.imputacion import Imputacion  # noqa: PLC0415
    from app.models.orden_pago import OrdenPago  # noqa: PLC0415

    row = session.execute(
        select(
            sa_func.coalesce(
                sa_func.sum(Imputacion.tipo_cambio * Imputacion.monto_imputado),
                0,
            ).label("numerador"),
            sa_func.coalesce(sa_func.sum(Imputacion.monto_imputado), 0).label("denominador"),
        )
        .join(OrdenPago, OrdenPago.id == Imputacion.origen_id)
        .join(PedidoCompra, PedidoCompra.id == Imputacion.destino_id)
        .where(
            Imputacion.origen_tipo == "orden_pago",
            Imputacion.destino_tipo == "pedido_compra",
            Imputacion.destino_id == pedido_id,
            # W1 — solo imputaciones en la moneda del propio pedido alimentan
            # el promedio ponderado (igual que calcular_tc_ponderado_pedido).
            Imputacion.moneda_imputada == PedidoCompra.moneda,
            Imputacion.tipo_cambio.is_not(None),
            Imputacion.es_reversal.is_(False),
            OrdenPago.actualizar_tc_pedido.is_(True),
        )
    ).one()

    numerador = Decimal(row.numerador or 0)
    denominador = Decimal(row.denominador or 0)
    if denominador == 0:
        return None
    return (numerador / denominador).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def calcular_tc_ponderado_caso_a_batch(
    session: Session,
    pedido_ids: list[int],
) -> dict[int, Optional[Decimal]]:
    """
    Batch variant of `calcular_tc_ponderado_caso_a` for N pedidos in one query.

    Returns dict {pedido_id: Decimal | None}. All pedido_ids are present in
    the result dict; missing ones (no Caso-A imputaciones) map to None.

    Args:
        session: tx activa.
        pedido_ids: list of pedido PKs. Empty list → returns {}.
    """
    from sqlalchemy import func as sa_func  # noqa: PLC0415
    from sqlalchemy import select  # noqa: PLC0415

    from app.models.imputacion import Imputacion  # noqa: PLC0415
    from app.models.orden_pago import OrdenPago  # noqa: PLC0415

    if not pedido_ids:
        return {}

    rows = session.execute(
        select(
            Imputacion.destino_id,
            sa_func.sum(Imputacion.tipo_cambio * Imputacion.monto_imputado).label("num"),
            sa_func.sum(Imputacion.monto_imputado).label("den"),
        )
        .join(OrdenPago, OrdenPago.id == Imputacion.origen_id)
        .join(PedidoCompra, PedidoCompra.id == Imputacion.destino_id)
        .where(
            Imputacion.origen_tipo == "orden_pago",
            Imputacion.destino_tipo == "pedido_compra",
            Imputacion.destino_id.in_(pedido_ids),
            # W1 — solo imputaciones en la moneda del propio pedido alimentan
            # el promedio ponderado (igual que calcular_tc_ponderado_pedido).
            Imputacion.moneda_imputada == PedidoCompra.moneda,
            Imputacion.tipo_cambio.is_not(None),
            Imputacion.es_reversal.is_(False),
            OrdenPago.actualizar_tc_pedido.is_(True),
        )
        .group_by(Imputacion.destino_id)
    ).all()

    result: dict[int, Optional[Decimal]] = {pid: None for pid in pedido_ids}
    for pid, num, den in rows:
        if den is None:
            continue
        den_dec = Decimal(den)
        if den_dec == 0:
            continue
        num_dec = Decimal(num or 0)
        result[int(pid)] = (num_dec / den_dec).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    return result


def resolver_tc_efectivo_pedido(
    session: Session,
    pedido: PedidoCompra,
) -> Optional[Decimal]:
    """
    Resolves the effective TC for a pedido following the AD-2 precedence ladder.

    Precedence (top wins):
      1. `tipo_cambio_manual` is not None → manual override is authoritative.
      2. Caso-A payments exist → weighted average of Caso-A imputaciones.
      3. Fallback → `tipo_cambio_original` (approval snapshot).

    Called by every mutator that changes imputaciones or TC state (AD-1
    consistency invariant). The result is written back to `pedido.tipo_cambio`
    by the caller — this function is a PURE READER.

    Args:
        session: tx activa.
        pedido: the PedidoCompra ORM instance (with `tipo_cambio_manual`,
            `tipo_cambio_original` already loaded).

    Returns:
        Effective TC as Decimal, or None for ARS pedidos with no TC.
    """
    # Mode 1: manual override is authoritative (AD-4).
    tipo_cambio_manual = getattr(pedido, "tipo_cambio_manual", None)
    if tipo_cambio_manual is not None:
        return Decimal(tipo_cambio_manual)

    # Mode 2: weighted average of Caso-A imputaciones.
    tc_caso_a = calcular_tc_ponderado_caso_a(session, pedido.id)
    if tc_caso_a is not None:
        return tc_caso_a

    # Mode 3: approval snapshot.
    if pedido.tipo_cambio_original is not None:
        return Decimal(pedido.tipo_cambio_original)

    return None


def resolver_tc_efectivo_pedido_batch(
    session: Session,
    pedido_ids: list[int],
) -> dict[int, Optional[Decimal]]:
    """
    F6 — Batch variant of resolver_tc_efectivo_pedido (§7.4, AD-11, AC6.4).

    Resolves the effective TC for N pedidos in O(1) DB queries — no N+1.

    Precedence per AD-2 (top wins, applied in memory after batch loads):
      1. tipo_cambio_manual IS NOT NULL → authoritative override.
      2. Caso-A payments exist → weighted average (via calcular_tc_ponderado_caso_a_batch).
      3. Fallback → tipo_cambio_original (approval snapshot).

    For ARS pedidos (no TC column) the result is None — the caller treats
    None as "pass-through factor 1" (monto_ars = monto).

    Args:
        session: active DB session.
        pedido_ids: list of PedidoCompra PKs. Empty list → returns {}.

    Returns:
        dict {pedido_id: Decimal | None}. All input ids are present in the result.
    """
    if not pedido_ids:
        return {}

    from sqlalchemy import select  # noqa: PLC0415

    # Single query: load tipo_cambio_manual and tipo_cambio_original for all pedidos.
    rows = session.execute(
        select(
            PedidoCompra.id,
            PedidoCompra.tipo_cambio_manual,
            PedidoCompra.tipo_cambio_original,
        ).where(PedidoCompra.id.in_(pedido_ids))
    ).all()

    # Build lookup maps from the single query.
    manual_map: dict[int, Optional[Decimal]] = {}
    original_map: dict[int, Optional[Decimal]] = {}
    for row in rows:
        pid = int(row[0])
        manual_map[pid] = Decimal(row[1]) if row[1] is not None else None
        original_map[pid] = Decimal(row[2]) if row[2] is not None else None

    # Identify pedidos that need Caso-A resolution (mode 2): no manual override.
    needs_caso_a = [pid for pid in pedido_ids if manual_map.get(pid) is None]

    # Single batch query for all Caso-A weighted TCs.
    caso_a_map: dict[int, Optional[Decimal]] = {}
    if needs_caso_a:
        caso_a_map = calcular_tc_ponderado_caso_a_batch(session, needs_caso_a)

    # Apply precedence in memory.
    result: dict[int, Optional[Decimal]] = {}
    for pid in pedido_ids:
        # Mode 1: manual override is authoritative.
        if manual_map.get(pid) is not None:
            result[pid] = manual_map[pid]
            continue
        # Mode 2: weighted Caso-A average.
        tc_caso_a = caso_a_map.get(pid)
        if tc_caso_a is not None:
            result[pid] = tc_caso_a
            continue
        # Mode 3: approval snapshot (may be None for ARS pedidos).
        result[pid] = original_map.get(pid)

    return result


def calcular_varianza_tc(session: Session, pedido: PedidoCompra) -> Decimal:
    """
    F2 — Compute the ARS variance not yet compensated by ND/NC imputaciones.

    Per spec §3.3 and AD-8: this is a PURE DERIVATION — never stored.

    Formula:
        varianza_bruta = (TC_efectivo - TC_original) * SUM(monto_USD_Caso_B)
        where:
            TC_efectivo  = resolver_tc_efectivo_pedido(session, pedido)
            TC_original  = pedido.tipo_cambio_original (TC at PO creation)
            Caso-B payments = ARS OPs with actualizar_tc_pedido=False

    For ARS pedidos (no TC) or pedidos with no Caso-B imputaciones:
        varianza_bruta = 0.

    varianza_compensada = SUM of NC-local → pedido_compra imputaciones (non-reversal)
        signed by NC tipo: 'debito' → positive contribution (increases ND balance),
        'credito' → negative contribution (reduces variance).

    varianza_tc_neta = varianza_bruta - varianza_compensada.

    Sign convention (matches spec §3.3):
        positive → TC rose → buyer underpaid → ND needed.
        negative → TC fell → buyer overpaid → NC needed.

    Args:
        session: active tx.
        pedido: the PedidoCompra ORM instance.

    Returns:
        Decimal varianza_tc_neta. Zero for ARS pedidos or no Caso-B payments.
    """
    from sqlalchemy import func as sa_func  # noqa: PLC0415
    from sqlalchemy import select  # noqa: PLC0415

    from app.models.imputacion import Imputacion  # noqa: PLC0415
    from app.models.nota_credito_local import NotaCreditoLocal  # noqa: PLC0415
    from app.models.orden_pago import OrdenPago  # noqa: PLC0415

    # ARS pedidos have no TC variance.
    if pedido.moneda != "USD":
        return Decimal("0")

    tc_efectivo = resolver_tc_efectivo_pedido(session, pedido)
    if tc_efectivo is None:
        return Decimal("0")

    # --- Caso-B imputaciones -----------------------------------------------
    # Caso-B: ARS OP paying a USD pedido without actualizar_tc_pedido=True.
    # moneda_imputada='USD', tipo_cambio IS NOT NULL (set by ejecutar_pago).
    # Formula per spec §3.3: varianza_bruta = (TC_ef - TC_orig) * sum(monto_USD_caso_b).
    # Append-only invariant: cancelled OPs insert reversal rows (es_reversal=True).
    # We net non-reversals minus reversals so cancelled OPs don't over-count.
    caso_b_non_rev = session.execute(
        select(sa_func.sum(Imputacion.monto_imputado).label("total_usd"))
        .join(OrdenPago, OrdenPago.id == Imputacion.origen_id)
        .where(
            Imputacion.origen_tipo == "orden_pago",
            Imputacion.destino_tipo == "pedido_compra",
            Imputacion.destino_id == pedido.id,
            Imputacion.moneda_imputada == "USD",
            Imputacion.tipo_cambio.is_not(None),
            Imputacion.es_reversal.is_(False),
            OrdenPago.actualizar_tc_pedido.is_(False),
        )
    ).one()
    caso_b_rev = session.execute(
        select(sa_func.sum(Imputacion.monto_imputado).label("total_usd"))
        .join(OrdenPago, OrdenPago.id == Imputacion.origen_id)
        .where(
            Imputacion.origen_tipo == "orden_pago",
            Imputacion.destino_tipo == "pedido_compra",
            Imputacion.destino_id == pedido.id,
            Imputacion.moneda_imputada == "USD",
            Imputacion.tipo_cambio.is_not(None),
            Imputacion.es_reversal.is_(True),
            OrdenPago.actualizar_tc_pedido.is_(False),
        )
    ).one()

    total_usd_caso_b = Decimal(caso_b_non_rev.total_usd or 0) - Decimal(caso_b_rev.total_usd or 0)
    tc_original = Decimal(pedido.tipo_cambio_original) if pedido.tipo_cambio_original is not None else tc_efectivo
    varianza_bruta = (tc_efectivo - tc_original) * total_usd_caso_b

    # --- Compensación via NC-local → pedido_compra imputaciones -------------
    # Signed by NC tipo: 'debito' → +ARS (ND covers positive varianza),
    # 'credito' → -ARS (NC covers negative varianza).
    # Append-only: cancelled NDs/NCs insert reversal imputaciones.
    # We net non-reversals minus reversals so cancelled NDs don't over-compensate.
    nc_rows_non_rev = session.execute(
        select(
            Imputacion.monto_imputado,
            NotaCreditoLocal.tipo.label("nc_tipo"),
        )
        .join(NotaCreditoLocal, NotaCreditoLocal.id == Imputacion.origen_id)
        .where(
            Imputacion.origen_tipo == "nota_credito_local",
            Imputacion.destino_tipo == "pedido_compra",
            Imputacion.destino_id == pedido.id,
            Imputacion.moneda_imputada == "ARS",
            Imputacion.es_reversal.is_(False),
        )
    ).all()
    nc_rows_rev = session.execute(
        select(
            Imputacion.monto_imputado,
            NotaCreditoLocal.tipo.label("nc_tipo"),
        )
        .join(NotaCreditoLocal, NotaCreditoLocal.id == Imputacion.origen_id)
        .where(
            Imputacion.origen_tipo == "nota_credito_local",
            Imputacion.destino_tipo == "pedido_compra",
            Imputacion.destino_id == pedido.id,
            Imputacion.moneda_imputada == "ARS",
            Imputacion.es_reversal.is_(True),
        )
    ).all()

    varianza_compensada = Decimal("0")
    for monto_ars, nc_tipo in nc_rows_non_rev:
        signo = Decimal("1") if nc_tipo == "debito" else Decimal("-1")
        varianza_compensada += signo * Decimal(monto_ars)
    for monto_ars, nc_tipo in nc_rows_rev:
        # Reversal cancels the original: subtract the original's contribution.
        signo = Decimal("1") if nc_tipo == "debito" else Decimal("-1")
        varianza_compensada -= signo * Decimal(monto_ars)

    return (varianza_bruta - varianza_compensada).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def calcular_varianza_tc_batch(
    session: Session,
    pedido_ids: list[int],
) -> dict[int, Decimal]:
    """
    F2 batch — varianza_tc_neta for N pedidos with a bounded query count (no N+1).

    Mirrors calcular_varianza_tc (single-order) exactly so list/detail parity holds.
    Returns {pedido_id: Decimal}. Every input id is present; non-USD / no-Caso-B → Decimal('0').

    Query budget: 4-5 queries regardless of N (resolver_tc_efectivo_pedido_batch
    issues 1-2, plus 1 Caso-B grouped, 1 NC-local grouped).

    REQ-FX-001, REQ-FX-EDGE-001, REQ-FX-EDGE-002.
    """
    from sqlalchemy import case, func as sa_func  # noqa: PLC0415
    from sqlalchemy import select  # noqa: PLC0415

    from app.models.imputacion import Imputacion  # noqa: PLC0415
    from app.models.nota_credito_local import NotaCreditoLocal  # noqa: PLC0415
    from app.models.orden_pago import OrdenPago  # noqa: PLC0415

    if not pedido_ids:
        return {}

    result: dict[int, Decimal] = {pid: Decimal("0") for pid in pedido_ids}

    # ── Query 1-2: TC efectivo per pedido (resolver_tc_efectivo_pedido_batch, 1-2 queries) ──
    tc_efectivo_map = resolver_tc_efectivo_pedido_batch(session, pedido_ids)

    # ── Query 3: moneda + tipo_cambio_original per pedido (can reuse data from resolver,
    # but resolver doesn't expose moneda; issue one explicit query) ──
    moneda_rows = session.execute(
        select(PedidoCompra.id, PedidoCompra.moneda, PedidoCompra.tipo_cambio_original).where(
            PedidoCompra.id.in_(pedido_ids)
        )
    ).all()
    moneda_map: dict[int, str] = {}
    tc_original_map: dict[int, Optional[Decimal]] = {}
    for row in moneda_rows:
        pid = int(row[0])
        moneda_map[pid] = row[1]
        tc_original_map[pid] = Decimal(row[2]) if row[2] is not None else None

    # ── Query 4: Caso-B signed USD sum per pedido (non-reversal minus reversal) ──
    caso_b_rows = session.execute(
        select(
            Imputacion.destino_id,
            sa_func.sum(
                case(
                    (Imputacion.es_reversal.is_(True), -Imputacion.monto_imputado),
                    else_=Imputacion.monto_imputado,
                )
            ).label("signed_usd"),
        )
        .join(OrdenPago, OrdenPago.id == Imputacion.origen_id)
        .where(
            Imputacion.origen_tipo == "orden_pago",
            Imputacion.destino_tipo == "pedido_compra",
            Imputacion.destino_id.in_(pedido_ids),
            Imputacion.moneda_imputada == "USD",
            Imputacion.tipo_cambio.is_not(None),
            OrdenPago.actualizar_tc_pedido.is_(False),
        )
        .group_by(Imputacion.destino_id)
    ).all()
    caso_b_map: dict[int, Decimal] = {}
    for pid, signed in caso_b_rows:
        caso_b_map[int(pid)] = Decimal(signed or 0)

    # ── Query 5: NC-local signed ARS sum per pedido ──
    # signo: debito → +1, credito → -1; folded with es_reversal
    signo_nc = case((NotaCreditoLocal.tipo == "debito", 1), else_=-1)
    nc_rows = session.execute(
        select(
            Imputacion.destino_id,
            sa_func.sum(
                case(
                    (Imputacion.es_reversal.is_(True), -signo_nc * Imputacion.monto_imputado),
                    else_=signo_nc * Imputacion.monto_imputado,
                )
            ).label("signed_ars"),
        )
        .join(NotaCreditoLocal, NotaCreditoLocal.id == Imputacion.origen_id)
        .where(
            Imputacion.origen_tipo == "nota_credito_local",
            Imputacion.destino_tipo == "pedido_compra",
            Imputacion.destino_id.in_(pedido_ids),
            Imputacion.moneda_imputada == "ARS",
        )
        .group_by(Imputacion.destino_id)
    ).all()
    nc_map: dict[int, Decimal] = {}
    for pid, signed in nc_rows:
        nc_map[int(pid)] = Decimal(signed or 0)

    # ── In-memory arithmetic — same formula as single-order calcular_varianza_tc ──
    for pid in pedido_ids:
        moneda = moneda_map.get(pid, "ARS")
        if moneda != "USD":
            result[pid] = Decimal("0")
            continue

        tc_ef = tc_efectivo_map.get(pid)
        if tc_ef is None:
            result[pid] = Decimal("0")
            continue

        # tipo_cambio_original NULL → fall back to tc_efectivo (bruta = 0) mirroring single-order :1232
        tc_orig = tc_original_map.get(pid)
        if tc_orig is None:
            tc_orig = tc_ef

        caso_b_usd = caso_b_map.get(pid, Decimal("0"))
        varianza_bruta = (tc_ef - tc_orig) * caso_b_usd
        varianza_compensada = nc_map.get(pid, Decimal("0"))
        result[pid] = (varianza_bruta - varianza_compensada).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    return result


def listar_pedido_ids_con_caso_b(
    session: Session,
    *,
    estados: tuple[str, ...],
    proveedor_id: Optional[int] = None,
    empresa_id: Optional[int] = None,
    desde: Optional[object] = None,
    hasta: Optional[object] = None,
) -> list[int]:
    """
    Stage-1 SQL candidate query for the ?diferencial_cambio_pendiente=true filter.

    Returns DISTINCT pedido_compra.id for:
      - USD pedidos in the given estados
      - with at least one Caso-B USD imputacion (actualizar_tc_pedido=False)
      - matching optional base filters (proveedor_id, empresa_id, desde, hasta)

    This is a cheap, indexed id-only query that narrows the universe
    before running calcular_varianza_tc_batch over the candidates.
    Does NOT compute variance — callers must run the batch over these ids
    and filter by threshold themselves (AD-D2, design §4.2).

    REQ-FX-003.
    """
    from sqlalchemy import distinct  # noqa: PLC0415
    from sqlalchemy import select  # noqa: PLC0415

    from app.models.imputacion import Imputacion  # noqa: PLC0415
    from app.models.orden_pago import OrdenPago  # noqa: PLC0415

    from datetime import datetime  # noqa: PLC0415

    conds = [
        PedidoCompra.moneda == "USD",
        PedidoCompra.estado.in_(list(estados)),
        Imputacion.origen_tipo == "orden_pago",
        Imputacion.destino_tipo == "pedido_compra",
        Imputacion.moneda_imputada == "USD",
        Imputacion.tipo_cambio.is_not(None),
        OrdenPago.actualizar_tc_pedido.is_(False),
    ]
    if proveedor_id is not None:
        conds.append(PedidoCompra.proveedor_id == proveedor_id)
    if empresa_id is not None:
        conds.append(PedidoCompra.empresa_id == empresa_id)
    if desde is not None:
        conds.append(PedidoCompra.created_at >= datetime.combine(desde, datetime.min.time()))
    if hasta is not None:
        conds.append(PedidoCompra.created_at <= datetime.combine(hasta, datetime.max.time()))

    rows = session.execute(
        select(distinct(PedidoCompra.id))
        .join(Imputacion, Imputacion.destino_id == PedidoCompra.id)
        .join(OrdenPago, OrdenPago.id == Imputacion.origen_id)
        .where(*conds)
    ).all()
    return [int(row[0]) for row in rows]


def take_payment_turn(session: Session, order_ids: Iterable[Optional[int]]) -> None:
    """
    Before money is put on these orders or taken off them: waits for whoever is taking a step on one (cancel, correct,
    mark...) and reads them again. Taken by id and BEFORE the payment order's row, as `revertir_cuenta_corriente` does:
    the other way round they would deadlock.
    """
    ids = sorted({int(i) for i in order_ids if i is not None})
    if not ids:
        return
    session.flush()  # what this transaction already changed is not lost by reading again
    hold(session, ids, exclusive=True)
    session.query(PedidoCompra).populate_existing().filter(PedidoCompra.id.in_(ids)).all()


def refuse_cancelled(session: Session, order_ids: Iterable[Optional[int]]) -> None:
    """No money is put on a cancelled order: it owes nothing, and nobody would see that payment again."""
    ids = {int(i) for i in order_ids if i is not None}
    cancelled = session.query(PedidoCompra.numero).filter(PedidoCompra.id.in_(ids), PedidoCompra.estado == "cancelado")
    numero = cancelled.order_by(PedidoCompra.id).limit(1).scalar()
    if numero is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"El pedido {numero} está cancelado: no se le puede imputar un pago. Si se corrigió, usá el nuevo.",
        )


def aplicar_imputacion_a_pedido(
    session: Session,
    *,
    pedido_id: int,
    monto_imputado: Decimal,  # noqa: ARG001 — compatibilidad con llamadas
) -> PedidoCompra:
    """
    Transición automática: al crear/aplicar una imputación con destino
    `pedido_compra`, recalcula el saldo pendiente y ajusta el estado.

    Matriz:
      - `aprobado` + saldo > 0 → `pagado_parcial`
      - `aprobado` + saldo == 0 → `pagado`
      - `pagado_parcial` + saldo == 0 → `pagado`
      - Cualquier otro estado → no-op (se ignora).

    NO toca CC (el `haber` ya lo generó `cc_proveedor_service.aplicar_imputacion`).

    Si `monto_imputado > saldo_anterior` (overpay) → se queda en `pagado`
    pero el excedente debería haberse dirigido a `saldo` por el FIFO del
    caller — este servicio no valida overpay (responsabilidad del caller).

    Args:
        session: tx activa.
        pedido_id: PK del pedido.
        monto_imputado: monto de la imputación (informativo; el cálculo
            real usa `calcular_saldo_pendiente_pedido`).

    Returns:
        El pedido con el estado potencialmente actualizado.
    """
    pedido = _obtener_pedido_o_404(session, pedido_id)

    if pedido.estado not in PAYMENT_AXIS and pedido.estado not in LOGISTICS_AXIS:
        # Estados donde no aplica la lógica automática (borrador, pend_aprob,
        # cancelado, rechazado).
        return pedido

    saldo = calcular_saldo_pendiente_pedido(session, pedido.id)

    if pedido.estado in LOGISTICS_AXIS:
        return _registrar_pagado_en(session, pedido=pedido, saldo=saldo)

    estado_previo = pedido.estado

    if saldo <= Decimal("0"):
        nuevo_estado = "pagado"
        tipo_evento = TiposEvento.PAGO_COMPLETADO
    else:
        # Aún hay saldo pendiente. Si era 'pagado' (por un reversal que
        # reabre deuda) → vuelve a 'pagado_parcial'. Si era 'aprobado' →
        # 'pagado_parcial'.
        if pedido.estado == "aprobado":
            nuevo_estado = "pagado_parcial"
            tipo_evento = TiposEvento.PAGO_PARCIAL_APLICADO
        elif pedido.estado == "pagado":
            nuevo_estado = "pagado_parcial"
            tipo_evento = TiposEvento.REVERSO_CANCELACION
        else:
            # pagado_parcial con saldo > 0 → sigue pagado_parcial (no-op)
            return pedido

    if nuevo_estado != estado_previo:
        pedido.estado = nuevo_estado  # type: ignore[assignment]
        session.flush()

        _registrar_evento(
            session,
            pedido=pedido,
            tipo=tipo_evento,
            usuario_id=pedido.creado_por_id,  # auto-transición: sin user explícito
            payload={
                "estado_previo": estado_previo,
                "estado_nuevo": nuevo_estado,
                "saldo_pendiente": str(saldo),
            },
        )
        logger.info(
            "pedido_auto_transicion id=%s %s -> %s (saldo=%s)",
            pedido.id,
            estado_previo,
            nuevo_estado,
            saldo,
        )

    _sincronizar_pagado_en(session, pedido=pedido, saldo=saldo)
    return pedido


def _registrar_pagado_en(session: Session, *, pedido: PedidoCompra, saldo: Decimal) -> PedidoCompra:
    """LOGISTICS_AXIS: registra/limpia `pagado_en` SIN mutar `estado`.

    Un pedido ya avanzado a un estado logístico (en_cuenta_corriente,
    recibido, con_faltantes, controlado) jamás debe verse forzado de vuelta
    a 'pagado' — eso clobberearía la información de recepción. En su lugar,
    la señal de "saldado" vive por completo en `pagado_en`.
    """
    if saldo <= Decimal("0") and pedido.pagado_en is None:
        pedido.pagado_en = datetime.now(timezone.utc)  # type: ignore[assignment]
        session.flush()
        _registrar_evento(
            session,
            pedido=pedido,
            tipo=TiposEvento.PAGO_COMPLETADO,
            usuario_id=pedido.creado_por_id,
            payload={"estado": pedido.estado, "saldo_pendiente": str(saldo), "axis": "logistica"},
        )
        logger.info("pedido_pagado_en_registrado id=%s estado=%s (saldo=%s)", pedido.id, pedido.estado, saldo)
    elif saldo > Decimal("0") and pedido.pagado_en is not None:
        # Reversal reabrió deuda mientras el pedido seguía en el axis logístico.
        pedido.pagado_en = None  # type: ignore[assignment]
        session.flush()
        _registrar_evento(
            session,
            pedido=pedido,
            tipo=TiposEvento.REVERSO_CANCELACION,
            usuario_id=pedido.creado_por_id,
            payload={"estado": pedido.estado, "saldo_pendiente": str(saldo), "axis": "logistica"},
        )
        logger.info("pedido_pagado_en_limpiado id=%s estado=%s (saldo=%s)", pedido.id, pedido.estado, saldo)
    return pedido


def _sincronizar_pagado_en(session: Session, *, pedido: PedidoCompra, saldo: Decimal) -> None:
    """PAYMENT_AXIS: mantiene `pagado_en` consistente con el estado 'pagado'.

    Se setea cuando el pedido llega a 'pagado' y se limpia si se reabre
    (pagado -> pagado_parcial/aprobado). No registra evento propio — el
    evento de la transición de estado ya documenta el cambio.
    """
    if pedido.estado == "pagado" and saldo <= Decimal("0"):
        if pedido.pagado_en is None:
            pedido.pagado_en = datetime.now(timezone.utc)  # type: ignore[assignment]
            session.flush()
    elif pedido.pagado_en is not None:
        pedido.pagado_en = None  # type: ignore[assignment]
        session.flush()


def recalcular_estado_por_imputaciones(
    session: Session,
    *,
    pedido_id: int,
) -> Optional[PedidoCompra]:
    """
    Recalcula el estado del pedido según el saldo pendiente tras las
    imputaciones actuales (excluyendo reversals). Transiciones:
      - Si saldo_pendiente == monto → pedido vuelve a `aprobado`
        (no queda ninguna imputación viva — ej. tras desimputar la única).
      - Si 0 < saldo_pendiente < monto → `pagado_parcial`.
      - Si saldo_pendiente == 0 → `pagado`.

    Matriz simétrica a `aplicar_imputacion_a_pedido` / `ncs_locales_service.
    recalcular_estado_por_imputaciones`. Solo aplica si el pedido está en
    `{aprobado, pagado_parcial, pagado}`; otros estados son no-op.

    Invocado por `imputaciones_service.desimputar` cuando la imputación
    revertida tenía destino `pedido_compra`. Garantiza consistencia entre
    el saldo contable y el estado del pedido en flujos de desimputación
    aislada (fuera del flujo `anular OP` o `cancelar NC aprobada`).

    Tolerante a imputaciones huérfanas: `destino_id` no tiene FK a
    `pedidos_compra` (la polimorfía lo impide). Si el pedido no existe
    (p. ej. purgado de la DB, o en tests aislados que usan IDs sintéticos),
    se loggea WARNING y la función retorna `None` sin propagar 404 —
    evitar que una imputación huérfana bloquee el flujo de desimputación.

    NO registra evento `reverso_cancelacion`: la desimputación aislada no
    implica anulación. Si cambia de estado, registra un evento neutro
    (`pago_parcial_aplicado` o `pago_completado` vía el branch "reverso
    reabre deuda" de `aplicar_imputacion_a_pedido` si corresponde).

    Args:
        session: tx activa.
        pedido_id: PK.

    Returns:
        El pedido con el estado potencialmente actualizado. No-op si el
        estado actual coincide con el estado recalculado. `None` si el
        pedido no existe.
    """
    pedido = session.get(PedidoCompra, pedido_id)
    if pedido is None:
        logger.warning(
            "recalcular_estado_por_imputaciones: pedido_id=%s no encontrado; "
            "imputación destino pedido_compra huérfana — skip.",
            pedido_id,
        )
        return None
    if pedido.estado not in PAYMENT_AXIS and pedido.estado not in LOGISTICS_AXIS:
        return pedido

    saldo = calcular_saldo_pendiente_pedido(session, pedido.id)

    if pedido.estado in LOGISTICS_AXIS:
        return _registrar_pagado_en(session, pedido=pedido, saldo=saldo)

    estado_previo = pedido.estado

    if saldo <= Decimal("0"):
        nuevo_estado = "pagado"
        tipo_evento = TiposEvento.PAGO_COMPLETADO
    elif saldo >= Decimal(pedido.monto):
        # Saldo pendiente == monto → no hay imputaciones vivas → vuelve a aprobado.
        nuevo_estado = "aprobado"
        tipo_evento = TiposEvento.REVERSO_CANCELACION
    else:
        # 0 < saldo < monto → pagado_parcial.
        nuevo_estado = "pagado_parcial"
        # Si veníamos de 'pagado' (reversal que reabrió deuda) → REVERSO_CANCELACION.
        # Si veníamos de 'aprobado' → PAGO_PARCIAL_APLICADO.
        tipo_evento = (
            TiposEvento.REVERSO_CANCELACION if estado_previo == "pagado" else TiposEvento.PAGO_PARCIAL_APLICADO
        )

    if nuevo_estado != estado_previo:
        pedido.estado = nuevo_estado  # type: ignore[assignment]
        session.flush()

        _registrar_evento(
            session,
            pedido=pedido,
            tipo=tipo_evento,
            usuario_id=pedido.creado_por_id,  # auto-transición sin user explícito
            payload={
                "estado_previo": estado_previo,
                "estado_nuevo": nuevo_estado,
                "saldo_pendiente": str(saldo),
                "motivo": "desimputacion",
            },
        )
        logger.info(
            "pedido_recalculo_por_imputaciones id=%s %s -> %s (saldo=%s)",
            pedido.id,
            estado_previo,
            nuevo_estado,
            saldo,
        )

    _sincronizar_pagado_en(session, pedido=pedido, saldo=saldo)
    return pedido


def revertir_transicion_por_anulacion_op(
    session: Session,
    *,
    pedido_id: int,
    user_id: int,
) -> PedidoCompra:
    """
    Al anular una OP, los pedidos que habían quedado `pagado`/`pagado_parcial`
    por esa OP deben recalcularse. Invocado por `ordenes_pago_service.anular`.

    Idéntico a `aplicar_imputacion_a_pedido`, pero explicita la intención
    y registra un evento `reverso_cancelacion` si aplica.
    """
    pedido = _obtener_pedido_o_404(session, pedido_id)
    saldo = calcular_saldo_pendiente_pedido(session, pedido.id)

    if pedido.estado in LOGISTICS_AXIS:
        # El pedido ya avanzó a un estado logístico: la anulación de la OP
        # solo debe limpiar/registrar `pagado_en`, jamás forzar el estado
        # de vuelta a aprobado/pagado_parcial (clobbearía la recepción).
        return _registrar_pagado_en(session, pedido=pedido, saldo=saldo)

    if pedido.estado not in PAYMENT_AXIS:
        return pedido  # cancelado (su corrección espera aprobación): no revive

    estado_previo = pedido.estado

    if saldo <= Decimal("0"):
        # Todavía cubierto por otras imputaciones → no cambia.
        return pedido

    # Saldo pendiente > 0 → vuelve a aprobado (si no hay otras imputaciones)
    # o a pagado_parcial (si las hay).
    imputado_efectivo = Decimal(pedido.monto) - saldo
    nuevo_estado = "aprobado" if imputado_efectivo <= Decimal("0") else "pagado_parcial"

    if nuevo_estado == estado_previo:
        return pedido

    pedido.estado = nuevo_estado  # type: ignore[assignment]
    if pedido.pagado_en is not None:
        pedido.pagado_en = None  # type: ignore[assignment]
    session.flush()

    _registrar_evento(
        session,
        pedido=pedido,
        tipo=TiposEvento.REVERSO_CANCELACION,
        usuario_id=user_id,
        payload={
            "estado_previo": estado_previo,
            "estado_nuevo": nuevo_estado,
            "saldo_pendiente": str(saldo),
            "motivo": "anulacion_op",
        },
    )
    logger.info(
        "pedido_revertir_por_anulacion_op id=%s %s -> %s",
        pedido.id,
        estado_previo,
        nuevo_estado,
    )
    return pedido


# ──────────────────────────────────────────────────────────────────────────
# Cuenta corriente en compras (Slice 2 — mark + reversal, money-path)
# ──────────────────────────────────────────────────────────────────────────


def marcar_cuenta_corriente(
    session: Session,
    *,
    pedido_id: int,
    user_id: int,
) -> PedidoCompra:
    """
    Marca un pedido `aprobado` como "cuenta corriente": crea una única OP
    `pendiente` por el saldo total y transiciona el pedido a
    `en_cuenta_corriente`, habilitándolo para recepción/depósito antes de
    que su pago se liquide.

    Restringido a estado `aprobado` (AD-5 — saldo completo garantizado, no
    hay `estado_previo` a persistir porque la reversión siempre restaura
    `aprobado`).

    Args:
        session: tx activa.
        pedido_id: PK del pedido.
        user_id: usuario que ejecuta la acción (permiso validado por el caller).

    Returns:
        El pedido en estado `en_cuenta_corriente` con `op_cuenta_corriente_id` seteado.

    Raises:
        HTTPException 409: pedido no está en estado `aprobado`.
    """
    from app.services import ordenes_pago_service  # noqa: PLC0415 (evita import circular)

    pedido = _obtener_pedido_o_404(session, pedido_id)
    order_sell_ins.take_turn(session, pedido)

    if pedido.estado != "aprobado":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Pedido {pedido.numero} en estado '{pedido.estado}' — solo se puede "
                "marcar 'cuenta corriente' desde 'aprobado'."
            ),
        )

    saldo = calcular_saldo_pendiente_pedido(session, pedido.id)

    op = ordenes_pago_service.crear(
        session,
        proveedor_id=pedido.proveedor_id,
        empresa_id=pedido.empresa_id,
        moneda=pedido.moneda,
        monto_total=saldo,
        modo_imputacion="especifica",
        items=[{"tipo": "pedido_compra", "id": pedido.id, "monto": saldo}],
        creado_por_id=user_id,
    )

    pedido.op_cuenta_corriente_id = op.id
    pedido.estado = "en_cuenta_corriente"  # type: ignore[assignment]
    session.flush()

    _registrar_evento(
        session,
        pedido=pedido,
        tipo=TiposEvento.CUENTA_CORRIENTE_MARCADA,
        usuario_id=user_id,
        payload={
            "op_id": op.id,
            "op_numero": op.numero,
            "saldo": str(saldo),
        },
    )
    logger.info(
        "pedido_cuenta_corriente_marcada id=%s op_id=%s saldo=%s",
        pedido.id,
        op.id,
        saldo,
    )
    return pedido


def revertir_cuenta_corriente(
    session: Session,
    *,
    pedido_id: int,
    motivo: str,
    user_id: int,
) -> PedidoCompra:
    """
    Revierte la marca "cuenta corriente" de un pedido, restaurándolo a
    `aprobado` y cancelando la OP `pendiente` creada al marcar.

    Fail-closed — solo permitido cuando:
      - `pedido.estado == 'en_cuenta_corriente'`.
      - La OP linkeada (`op_cuenta_corriente_id`) sigue `pendiente` (nunca
        se pagó).
      - No existen registros de `PedidoCompraIngreso` para el pedido
        (incluye el sentinel de arribo — la mercadería ya se recibió
        físicamente, no se puede deshacer por esta vía), ni progreso de
        arribo/retiro parcial (`PedidoCompraArriboProgreso`).

    Args:
        session: tx activa.
        pedido_id: PK del pedido.
        motivo: texto obligatorio (motivo de reversión).
        user_id: usuario que ejecuta la acción.

    Returns:
        El pedido restaurado a `aprobado`, con `op_cuenta_corriente_id` en None.

    Raises:
        HTTPException 400: motivo vacío.
        HTTPException 409: estado != 'en_cuenta_corriente', OP inexistente/no
            pendiente, o existen ingresos registrados.
    """
    from app.models.pedido_compra_arribo_progreso import PedidoCompraArriboProgreso  # noqa: PLC0415
    from app.models.pedido_compra_ingresos import PedidoCompraIngreso  # noqa: PLC0415
    from app.services import ordenes_pago_service  # noqa: PLC0415 (evita import circular)

    if not motivo or not motivo.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="motivo es requerido para revertir 'cuenta corriente'.",
        )

    pedido = _obtener_pedido_o_404(session, pedido_id)
    order_sell_ins.take_turn(session, pedido)

    if pedido.estado != "en_cuenta_corriente":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Pedido {pedido.numero} en estado '{pedido.estado}' — solo se puede "
                "revertir 'cuenta corriente' desde 'en_cuenta_corriente'."
            ),
        )

    if pedido.op_cuenta_corriente_id is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Pedido {pedido.numero} no tiene una OP de cuenta corriente vinculada.",
        )

    # Bloqueada y releída: si la están pagando, se espera y se ve pagada.
    op = session.get(
        ordenes_pago_service.OrdenPago, pedido.op_cuenta_corriente_id, with_for_update=True, populate_existing=True
    )
    if op is None or op.estado != "pendiente":
        estado_op = op.estado if op is not None else "inexistente"
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"La OP de cuenta corriente del pedido {pedido.numero} está en estado "
                f"'{estado_op}' — solo se puede revertir mientras la OP sigue 'pendiente'."
            ),
        )

    tiene_ingreso = (
        session.query(PedidoCompraIngreso).filter(PedidoCompraIngreso.pedido_id == pedido.id).first() is not None
    )
    # Partial arrival progress (pre-control) is physical goods too.
    tiene_arribo_parcial = (
        session.query(PedidoCompraArriboProgreso).filter(PedidoCompraArriboProgreso.pedido_id == pedido.id).first()
        is not None
    )
    if tiene_ingreso or tiene_arribo_parcial:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"El pedido {pedido.numero} ya tiene mercadería recibida — no se puede revertir 'cuenta corriente'."
            ),
        )

    ordenes_pago_service.cancelar_pendiente(
        session,
        op_id=op.id,
        motivo=motivo.strip(),
        user_id=user_id,
    )

    pedido.estado = "aprobado"  # type: ignore[assignment]
    pedido.op_cuenta_corriente_id = None
    session.flush()

    _registrar_evento(
        session,
        pedido=pedido,
        tipo=TiposEvento.CUENTA_CORRIENTE_REVERTIDA,
        usuario_id=user_id,
        payload={
            "op_id": op.id,
            "motivo": motivo.strip(),
        },
    )
    logger.info(
        "pedido_cuenta_corriente_revertida id=%s op_id=%s",
        pedido.id,
        op.id,
    )
    return pedido


# ──────────────────────────────────────────────────────────────────────────
# Batch I — vinculación manual factura ERP + ajuste controlado
# ──────────────────────────────────────────────────────────────────────────


def _buscar_ct_vigente_para_proveedor(
    session: Session,
    *,
    ct_transaction: int,
    supp_id: int,
) -> Optional[tuple[str, Decimal, int]]:
    """
    Busca en `v_facturas_compra_vigentes` la ct cuya llave sea la dada Y
    que pertenezca al `supp_id` recibido.

    Returns:
        tupla `(ct_docnumber, ct_total, curr_id_transaction)` si existe;
        None si no hay match en la vista.
    """
    from sqlalchemy import text  # noqa: PLC0415

    stmt = text(
        """
        SELECT ct_docnumber, ct_total, curr_id_transaction
        FROM v_facturas_compra_vigentes
        WHERE ct_transaction = :ct
          AND supp_id = :supp_id
        LIMIT 1
        """
    )
    fila = session.execute(
        stmt,
        {"ct": ct_transaction, "supp_id": supp_id},
    ).first()
    if fila is None:
        return None
    ct_docnumber, ct_total, curr_id = fila
    return str(ct_docnumber or ""), Decimal(str(ct_total or 0)), int(curr_id or 0)


def _curr_id_a_moneda(curr_id: int) -> Optional[str]:
    """Mapea `curr_id_transaction` del ERP a la moneda usada por el módulo
    compras. Convención ERP: 1=ARS, 2=USD. Si no matchea, retorna None
    (caller decide cómo manejar).
    """
    if curr_id == 1:
        return "ARS"
    if curr_id == 2:
        return "USD"
    return None


def _validar_curr_id_factura_mapeable(*, ct_transaction: int, ct_docnumber: str, curr_id: int) -> str:
    """Verifica que el `curr_id` de la factura ERP mapee a una moneda conocida
    (ARS/USD) y la devuelve. NO exige que coincida con el pedido: un pedido
    puede estar en USD y la factura en ARS (y viceversa) — caso válido.
    """
    moneda_factura = _curr_id_a_moneda(curr_id)
    if moneda_factura is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Factura ct={ct_transaction} ({ct_docnumber}) tiene curr_id={curr_id} "
                f"que no mapea a ARS ni USD. No se puede vincular."
            ),
        )
    return moneda_factura


def _validar_moneda_factura_coincide(
    *, pedido: PedidoCompra, ct_transaction: int, ct_docnumber: str, curr_id: int
) -> None:
    """Verifica que la moneda de la factura ERP coincida con la del pedido.

    Se usa SOLO en `ajustar_monto_con_factura`: ese flujo reescribe
    `pedido.monto`, así que un cross-moneda sin conversión por TC produciría
    datos incoherentes (un pedido USD con monto en pesos). Caso real: pedido
    P-02-2026-00001 quedó con monto 46M USD por ajustar contra una factura ARS.

    `vincular_factura` NO usa esta función: vincular es solo una referencia y
    no toca el monto, por lo que el cross-moneda es válido (la diferencia de
    cambio la captura el diferencial de TC en la CC).
    """
    moneda_factura = _validar_curr_id_factura_mapeable(
        ct_transaction=ct_transaction, ct_docnumber=ct_docnumber, curr_id=curr_id
    )
    if moneda_factura != pedido.moneda:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Moneda de la factura ({moneda_factura}) no coincide con la del "
                f"pedido ({pedido.moneda}). ct={ct_transaction} ({ct_docnumber}). "
                f"Si el pedido tiene la moneda mal, corregilo primero; si la factura "
                f"es la correcta, vinculá una factura del proveedor en {pedido.moneda}."
            ),
        )


def vincular_factura(
    session: Session,
    *,
    pedido_id: int,
    ct_transaction: int,
    user_id: int,
) -> PedidoCompra:
    """
    Vincula manualmente una factura del ERP al pedido (sin ajustar monto).

    Precondiciones:
      - El pedido existe.
      - Esta CT aún no está en el pedido (409 si ya está).
      - El proveedor del pedido tiene `supp_id` ERP.
      - La ct aparece en `v_facturas_compra_vigentes` para ese `supp_id`.

    M:N: puede coexistir con otras CTs del mismo pedido u otros pedidos.
    NO ajusta `pedido.monto`. Registra evento `factura_vinculada`. NO commit.

    Raises:
        HTTPException 404 — pedido inexistente.
        HTTPException 409 — esta CT ya está vinculada a este pedido.
        HTTPException 400 — proveedor sin supp_id o ct no vigente para ese proveedor.
    """
    from sqlalchemy import text  # noqa: PLC0415

    from app.models.pedido_compra_factura import cts_for_pedido  # noqa: PLC0415

    pedido = _obtener_pedido_o_404(session, pedido_id)
    order_sell_ins.take_turn(session, pedido)
    linked = {ct for ct, _fecha in cts_for_pedido(session, pedido)}
    if int(ct_transaction) in linked:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(f"Pedido id={pedido.id} ya está vinculado a ct_transaction={ct_transaction}."),
        )

    supp_id = session.execute(
        text("SELECT supp_id FROM proveedores WHERE id = :pid"),
        {"pid": pedido.proveedor_id},
    ).scalar_one_or_none()
    if supp_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(f"Proveedor id={pedido.proveedor_id} no tiene supp_id ERP — no se puede vincular factura."),
        )

    match = _buscar_ct_vigente_para_proveedor(session, ct_transaction=ct_transaction, supp_id=int(supp_id))
    if match is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"ct_transaction={ct_transaction} no existe en la vista de facturas vigentes "
                f"para el proveedor id={pedido.proveedor_id} (supp_id={supp_id})."
            ),
        )
    ct_docnumber, ct_total, curr_id = match
    # Vincular es solo una referencia y NO toca el monto del pedido, así que el
    # cross-moneda es válido (pedido USD + factura ARS y viceversa). Solo exigimos
    # que la moneda de la factura sea mapeable (ARS/USD).
    _validar_curr_id_factura_mapeable(ct_transaction=ct_transaction, ct_docnumber=ct_docnumber, curr_id=curr_id)

    erp_matching_service.asignar_factura_erp(session, pedido, ct_transaction)
    session.flush()

    _registrar_evento(
        session,
        pedido=pedido,
        tipo=TiposEvento.FACTURA_VINCULADA,
        usuario_id=user_id,
        payload={
            "ct_transaction": int(ct_transaction),
            "ct_docnumber": ct_docnumber,
            "ct_total": str(ct_total),
            "monto_pedido": str(pedido.monto),
            "modo": "manual",
        },
    )
    logger.info(
        "pedido_vincular_factura id=%s ct=%s docnumber=%s (manual)",
        pedido.id,
        ct_transaction,
        ct_docnumber,
    )
    return pedido


def desvincular_factura(
    session: Session,
    *,
    pedido_id: int,
    user_id: int,
    ct_transaction: int | None = None,
) -> PedidoCompra:
    """
    Desvincula una factura del ERP del pedido (M:N).

    Si `ct_transaction` is omitted and the pedido has exactly one link, that
    CT is removed. With multiple links, `ct_transaction` is required (400).

    Si hubo un ajuste de monto asociado, NO se revierte.

    Raises:
        HTTPException 404 — pedido inexistente.
        HTTPException 400 — sin links, CT ausente, o falta CT con multi-link.
    """
    from app.models.pedido_compra_factura import cts_for_pedido  # noqa: PLC0415

    pedido = _obtener_pedido_o_404(session, pedido_id)
    order_sell_ins.take_turn(session, pedido)
    links = cts_for_pedido(session, pedido)
    if not links:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Pedido id={pedido.id} no tiene factura vinculada.",
        )

    if ct_transaction is None:
        if len(links) > 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Pedido id={pedido.id} tiene {len(links)} facturas vinculadas; "
                    "pasá ct_transaction para desvincular una."
                ),
            )
        ct_anterior = int(links[0][0])
    else:
        ct_anterior = int(ct_transaction)
        if ct_anterior not in {ct for ct, _ in links}:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(f"Pedido id={pedido.id} no está vinculado a ct_transaction={ct_anterior}."),
            )

    erp_matching_service.quitar_factura_erp(session, pedido, ct_anterior)
    session.flush()

    _registrar_evento(
        session,
        pedido=pedido,
        tipo=TiposEvento.FACTURA_DESVINCULADA,
        usuario_id=user_id,
        payload={"ct_transaction_anterior": ct_anterior},
    )
    logger.info(
        "pedido_desvincular_factura id=%s ct_anterior=%s",
        pedido.id,
        ct_anterior,
    )
    return pedido


def vincular_oc(
    session: Session,
    *,
    pedido_id: int,
    oc_comp_id: int,
    oc_bra_id: int,
    oc_poh_id: int,
    user_id: int,
) -> PedidoCompra:
    """
    Links a purchase order (OC) from the ERP mirror to this pedido.

    Preconditions:
      - Pedido exists (404 otherwise).
      - Pedido tipo is mercaderia (409 for servicio).
      - Triple is complete (422 if any of the three ids is missing).
      - Duplicate of an already-linked triple is 409 (add-not-replace).
      - (comp_id, bra_id, poh_id) exists in tb_purchase_order_header (404 otherwise).
      - The OC's supp_id matches the pedido's proveedor supp_id (409 otherwise).
      - The OC satisfies CRITERION-PENDIENTE: at least one unprocessed line
        (bool_and(COALESCE(pod_isprocessed, FALSE)) = FALSE) — 409 otherwise.

    Writers persist BOTH the relation row (`pedido_compra_ocs`) and the header
    first-link cache (`pedidos_compra.oc_*` on the first link only).

    Registers event OC_VINCULADA. Does NOT commit (router commits).

    Raises:
        HTTPException 404 — pedido or OC not found.
        HTTPException 409 — servicio, duplicate, supplier mismatch, or OC not pending.
        HTTPException 422 — partial triple.
    """
    from sqlalchemy import text  # noqa: PLC0415
    from sqlalchemy.exc import IntegrityError  # noqa: PLC0415

    if oc_comp_id is None or oc_bra_id is None or oc_poh_id is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="oc_comp_id, oc_bra_id, and oc_poh_id must all be provided",
        )

    pedido = _obtener_pedido_o_404(session, pedido_id)
    order_sell_ins.take_turn(session, pedido)
    if getattr(pedido, "tipo", None) == "servicio":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Pedido de servicio no admite vinculación de OC.",
        )

    already = (
        session.query(PedidoCompraOc)
        .filter(
            PedidoCompraOc.pedido_id == pedido.id,
            PedidoCompraOc.oc_comp_id == oc_comp_id,
            PedidoCompraOc.oc_bra_id == oc_bra_id,
            PedidoCompraOc.oc_poh_id == oc_poh_id,
        )
        .first()
    )
    if already is None and (
        pedido.oc_comp_id == oc_comp_id and pedido.oc_bra_id == oc_bra_id and pedido.oc_poh_id == oc_poh_id
    ):
        already = True
    if already:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(f"Pedido id={pedido.id} already linked to OC (poh_id={oc_poh_id})."),
        )

    # Verify OC exists in ERP
    oc_row = session.execute(
        text(
            "SELECT h.supp_id FROM tb_purchase_order_header h "
            "WHERE h.comp_id = :comp AND h.bra_id = :bra AND h.poh_id = :poh"
        ),
        {"comp": oc_comp_id, "bra": oc_bra_id, "poh": oc_poh_id},
    ).first()
    if oc_row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"OC not found: (comp_id={oc_comp_id}, bra_id={oc_bra_id}, poh_id={oc_poh_id}).",
        )

    # Verify supplier match
    pedido_supp_id = session.execute(
        text("SELECT supp_id FROM proveedores WHERE id = :pid"),
        {"pid": pedido.proveedor_id},
    ).scalar_one_or_none()
    if pedido_supp_id is None or int(oc_row[0] or -1) != int(pedido_supp_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(f"supplier mismatch: OC supp_id={oc_row[0]}, pedido proveedor supp_id={pedido_supp_id}."),
        )

    # Verify CRITERION-PENDIENTE: at least one unprocessed line
    has_unprocessed = session.execute(
        text(
            "SELECT COUNT(*) FROM tb_purchase_order_detail d "
            "WHERE d.comp_id = :comp AND d.bra_id = :bra AND d.poh_id = :poh "
            # pod_isprocessed es BOOLEAN en PostgreSQL: COALESCE(boolean, 0) tira
            # DatatypeMismatch. Usar literales booleanos (SQLite lo tolera igual).
            "AND COALESCE(d.pod_isprocessed, FALSE) = FALSE"
        ),
        {"comp": oc_comp_id, "bra": oc_bra_id, "poh": oc_poh_id},
    ).scalar()
    if not has_unprocessed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(f"OC poh_id={oc_poh_id} does not satisfy CRITERION-PENDIENTE: no unprocessed lines found."),
        )

    if pedido.oc_poh_id is not None and not (
        pedido.oc_comp_id == oc_comp_id and pedido.oc_bra_id == oc_bra_id and pedido.oc_poh_id == oc_poh_id
    ):
        header_row = (
            session.query(PedidoCompraOc)
            .filter(
                PedidoCompraOc.pedido_id == pedido.id,
                PedidoCompraOc.oc_comp_id == pedido.oc_comp_id,
                PedidoCompraOc.oc_bra_id == pedido.oc_bra_id,
                PedidoCompraOc.oc_poh_id == pedido.oc_poh_id,
            )
            .first()
        )
        if header_row is None:
            session.add(
                PedidoCompraOc(
                    pedido_id=pedido.id,
                    oc_comp_id=pedido.oc_comp_id,
                    oc_bra_id=pedido.oc_bra_id,
                    oc_poh_id=pedido.oc_poh_id,
                )
            )

    link = PedidoCompraOc(
        pedido_id=pedido.id,
        oc_comp_id=oc_comp_id,
        oc_bra_id=oc_bra_id,
        oc_poh_id=oc_poh_id,
    )
    session.add(link)
    if pedido.oc_poh_id is None:
        pedido.oc_comp_id = oc_comp_id
        pedido.oc_bra_id = oc_bra_id
        pedido.oc_poh_id = oc_poh_id
    try:
        session.flush()
    except IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(f"Pedido id={pedido.id} already linked to OC (poh_id={oc_poh_id})."),
        ) from exc

    _registrar_evento(
        session,
        pedido=pedido,
        tipo=TiposEvento.OC_VINCULADA,
        usuario_id=user_id,
        payload={"oc_comp_id": oc_comp_id, "oc_bra_id": oc_bra_id, "oc_poh_id": oc_poh_id},
    )
    logger.info(
        "pedido_vincular_oc id=%s poh_id=%s",
        pedido.id,
        oc_poh_id,
    )
    return pedido


def desvincular_oc(
    session: Session,
    *,
    pedido_id: int,
    user_id: int,
) -> None:
    """
    Unlinks the OC from the pedido (clears the 3 oc_* columns).

    Raises:
        HTTPException 404 — pedido not found.
        HTTPException 409 — no OC linked, active ingresos exist, or partial arribo/retiro progress exists.
    """
    from app.models.pedido_compra_ingresos import PedidoCompraIngreso  # noqa: PLC0415

    pedido = _obtener_pedido_o_404(session, pedido_id)
    order_sell_ins.take_turn(session, pedido)
    if pedido.oc_poh_id is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Pedido id={pedido.id} has no linked OC.",
        )

    # Confirmed ingresos are keyed to the linked OC's lines: unlinking would orphan them.
    ingresos_count = (
        session.query(func.count(PedidoCompraIngreso.id)).filter(PedidoCompraIngreso.pedido_id == pedido_id).scalar()
    )

    if ingresos_count > 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=("Cannot unlink OC: confirmed ingresos exist. Anular ingresos first."),
        )

    # Partial arrival progress is keyed to the linked OC's lines: unlinking would orphan it.
    from app.models.pedido_compra_arribo_progreso import PedidoCompraArriboProgreso  # noqa: PLC0415

    tiene_arribo_parcial = (
        session.query(PedidoCompraArriboProgreso.id).filter(PedidoCompraArriboProgreso.pedido_id == pedido_id).first()
        is not None
    )
    if tiene_arribo_parcial:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot unlink OC: partial arribo/retiro progress exists for its lines.",
        )

    oc_anterior = {
        "oc_comp_id": pedido.oc_comp_id,
        "oc_bra_id": pedido.oc_bra_id,
        "oc_poh_id": pedido.oc_poh_id,
    }
    session.query(PedidoCompraOc).filter(PedidoCompraOc.pedido_id == pedido.id).delete(synchronize_session=False)
    pedido.oc_comp_id = None
    pedido.oc_bra_id = None
    pedido.oc_poh_id = None
    session.flush()

    _registrar_evento(
        session,
        pedido=pedido,
        tipo=TiposEvento.OC_DESVINCULADA,
        usuario_id=user_id,
        payload={**oc_anterior, "ingresos_count": 0},
    )
    logger.info("pedido_desvincular_oc id=%s oc_anterior=%s", pedido.id, oc_anterior)


def ajustar_monto_con_factura(
    session: Session,
    *,
    pedido_id: int,
    ct_transaction: int,
    nuevo_monto: Decimal,
    motivo: str,
    user_id: int,
) -> PedidoCompra:
    """
    Ajusta `pedido.monto` al valor de la factura Y lo vincula en una sola
    operación atómica.

    Estrategia (sub-batch 4):
      - Si el pedido NO tiene imputaciones vigentes (es_reversal=False):
        UPDATE directo del monto SIN generar movimiento de ajuste en CC.
        El pedido recién va a impactar en CC cuando se ejecute una OP.
        Se registra evento `monto_actualizado_sin_imputaciones` en lugar
        del ajuste compensatorio.
      - Si SÍ tiene imputaciones vigentes: comportamiento previo —
        movimiento de ajuste append-only en CC por la diferencia, porque
        la CC ya tiene movimientos asociados al monto viejo y no podemos
        cambiar silenciosamente (decisión del usuario: "los pedidos
        cuando le cargás una factura no tiene que generar un ajuste sino
        modificar el monto precisamente", pero ese UPDATE directo SOLO
        es válido sin imputaciones vigentes).

    Genera:
      1) Si hay imputaciones vigentes y `diferencia != 0`: movimiento en
         `cc_proveedor_movimientos` por la diferencia (`tipo='ajuste'`,
         `signo_ajuste=+1/-1`, `origen_tipo='ajuste_pedido'`).
      2) UPDATE `pedido.monto`, `pedido.ct_transaction_id`.
      3) Evento `monto_ajustado_por_factura` (con imputaciones) o
         `monto_actualizado_sin_imputaciones` (sin imputaciones).

    IMPORTANTE — append-only: las imputaciones y movimientos CC previos NO
    se tocan en NINGÚN caso. El ajuste en CC es un movimiento NUEVO.

    Precondiciones:
      - Pedido existe.
      - Pedido NO está vinculado a OTRA factura distinta (si ya tiene
        otras CTs en junction/header y `ct_transaction` no está entre ellas
        → 409; si ya está vinculada la misma CT sigue, porque puede ser un
        reajuste).
      - `nuevo_monto > 0`.
      - `motivo` no vacío.
      - La ct existe en `v_facturas_compra_vigentes` para el proveedor del pedido.

    Permiso: el caller (router) debe chequear `administracion.ajustar_monto_pedido`.

    NO commit.

    Raises:
        HTTPException 404/409/400 según corresponda.
    """
    from sqlalchemy import text  # noqa: PLC0415

    if nuevo_monto is None or nuevo_monto <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"nuevo_monto debe ser > 0 (recibido: {nuevo_monto}).",
        )
    motivo_normalizado = (motivo or "").strip()
    if not motivo_normalizado:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="motivo es obligatorio para ajustar el monto de un pedido.",
        )

    pedido = _obtener_pedido_o_404(session, pedido_id)
    order_sell_ins.take_turn(session, pedido)

    from app.models.pedido_compra_factura import cts_for_pedido  # noqa: PLC0415

    linked_cts = {ct for ct, _fecha in cts_for_pedido(session, pedido)}
    if linked_cts and int(ct_transaction) not in linked_cts:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Pedido id={pedido.id} ya está vinculado a "
                f"ct_transaction={sorted(linked_cts)} (distinta a la solicitada "
                f"{ct_transaction}). Desvinculá primero."
            ),
        )

    supp_id = session.execute(
        text("SELECT supp_id FROM proveedores WHERE id = :pid"),
        {"pid": pedido.proveedor_id},
    ).scalar_one_or_none()
    if supp_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Proveedor id={pedido.proveedor_id} no tiene supp_id ERP — no se puede ajustar contra la factura."
            ),
        )

    match = _buscar_ct_vigente_para_proveedor(session, ct_transaction=ct_transaction, supp_id=int(supp_id))
    if match is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"ct_transaction={ct_transaction} no existe en la vista de facturas vigentes "
                f"para el proveedor id={pedido.proveedor_id}."
            ),
        )
    ct_docnumber, _ct_total, curr_id = match
    _validar_moneda_factura_coincide(
        pedido=pedido, ct_transaction=ct_transaction, ct_docnumber=ct_docnumber, curr_id=curr_id
    )

    monto_anterior = Decimal(pedido.monto)
    nuevo_monto_dec = Decimal(str(nuevo_monto))
    diferencia = nuevo_monto_dec - monto_anterior

    # Sub-batch 4: si no hay imputaciones vigentes al pedido → UPDATE directo
    # sin mover CC. Solo genera evento auditado.
    from sqlalchemy import func, select  # noqa: PLC0415

    from app.models.imputacion import Imputacion  # noqa: PLC0415

    tiene_imputaciones_vivas = (
        session.execute(
            select(func.count())
            .select_from(Imputacion)
            .where(
                Imputacion.destino_tipo == "pedido_compra",
                Imputacion.destino_id == pedido.id,
                Imputacion.es_reversal.is_(False),
            )
        ).scalar_one()
        or 0
    ) > 0

    if tiene_imputaciones_vivas and diferencia != Decimal("0"):
        # Comportamiento previo: ajuste compensatorio append-only.
        signo = 1 if diferencia > 0 else -1
        cc_proveedor_service.insertar_mov(
            session,
            proveedor_id=pedido.proveedor_id,
            empresa_id=pedido.empresa_id,
            fecha_movimiento=date.today(),
            tipo="ajuste",
            signo_ajuste=signo,
            monto=abs(diferencia),
            moneda=pedido.moneda,  # type: ignore[arg-type]
            origen_tipo="ajuste_pedido",
            origen_id=pedido.id,
            descripcion=(
                f"Ajuste monto pedido {pedido.numero} por factura ct={ct_transaction} "
                f"({ct_docnumber}): {monto_normalizar(monto_anterior)} → "
                f"{monto_normalizar(nuevo_monto_dec)}. Motivo: {motivo_normalizado[:200]}"
            ),
            creado_por_id=user_id,
        )

    pedido.monto = nuevo_monto_dec  # type: ignore[assignment]
    erp_matching_service.asignar_factura_erp(session, pedido, ct_transaction)
    session.flush()

    evento_tipo = (
        TiposEvento.MONTO_AJUSTADO_POR_FACTURA
        if tiene_imputaciones_vivas
        else TiposEvento.MONTO_ACTUALIZADO_SIN_IMPUTACIONES
    )
    _registrar_evento(
        session,
        pedido=pedido,
        tipo=evento_tipo,
        usuario_id=user_id,
        payload={
            "monto_anterior": str(monto_anterior),
            "monto_nuevo": str(nuevo_monto_dec),
            "diferencia": str(diferencia),
            "ct_transaction": int(ct_transaction),
            "ct_docnumber": ct_docnumber,
            "motivo": motivo_normalizado,
            "tenia_imputaciones_vivas": tiene_imputaciones_vivas,
        },
    )
    logger.info(
        "pedido_ajustar_monto id=%s %s → %s (dif=%s) ct=%s user=%s imp_vivas=%s",
        pedido.id,
        monto_anterior,
        nuevo_monto_dec,
        diferencia,
        ct_transaction,
        user_id,
        tiene_imputaciones_vivas,
    )
    return pedido


def monto_normalizar(valor: Decimal) -> str:
    """Representa un Decimal con 2 decimales para descripciones legibles."""
    return f"{Decimal(valor):.2f}"


# ──────────────────────────────────────────────────────────────────────────
# Feature D — Corregir pedido (clonación append-only bidireccional)
# ──────────────────────────────────────────────────────────────────────────


# Estados desde los que se permite corregir un pedido (design feature D.3).
# NO se permite desde borrador/pendiente_aprobacion/rechazado/cancelado:
#   - borrador/pendiente: editar directo o usar flujo normal.
#   - rechazado/cancelado: flujo terminal, no hay qué corregir (o se reabre).
ESTADOS_CORREGIBLES: Final[frozenset[str]] = frozenset({"aprobado", "pagado_parcial", "pagado"})


# Campos que, si cambian respecto al original, fuerzan al clon a nacer en
# `pendiente_aprobacion` (requieren re-aprobación). Cualquier otro cambio
# es cosmético y el clon hereda `aprobado`.
CAMPOS_FINANCIEROS_CORRECCION: Final[frozenset[str]] = frozenset(
    {
        "monto",
        # F5: tipo_cambio removed from corregir_pedido — TC corrections go through
        # PUT /pedidos/{id}/tipo-cambio (in-place, append-only, no clone).
    }
)


def _imputaciones_vigentes_sobre_pedido(session: Session, pedido_id: int) -> list[Any]:
    """Devuelve imputaciones activas (no-reversal sin reversal posterior) con
    destino_tipo='pedido_compra' y destino_id=pedido_id."""
    from sqlalchemy import select

    from app.models.imputacion import Imputacion  # noqa: PLC0415

    # Trae todas las no-reversal; filtra en Python las que ya tienen reversal
    # emitido (otra fila con reimputada_desde_id = esta.id).
    no_reversal = (
        session.execute(
            select(Imputacion).where(
                Imputacion.destino_tipo == "pedido_compra",
                Imputacion.destino_id == pedido_id,
                Imputacion.es_reversal.is_(False),
            )
        )
        .scalars()
        .all()
    )
    if not no_reversal:
        return []

    ids = [imp.id for imp in no_reversal]
    ids_con_reversal = set(
        session.execute(
            select(Imputacion.reimputada_desde_id).where(
                Imputacion.es_reversal.is_(True),
                Imputacion.reimputada_desde_id.in_(ids),
            )
        )
        .scalars()
        .all()
    )
    return [imp for imp in no_reversal if imp.id not in ids_con_reversal]


def _clonar_adjuntos_de_pedido(
    session: Session,
    *,
    pedido_original_id: int,
    pedido_clon_id: int,
    user_id: int,
) -> int:
    """Clona las filas de `compras_adjuntos` apuntando al clon.

    Los archivos físicos NO se duplican: `path_archivo` se reusa (el
    almacenamiento es inmutable — el mismo archivo puede ser referenciado
    por ambos pedidos). El `subido_por_id` se atribuye al usuario que
    corrige (auditoría del clon).

    Returns el número de adjuntos clonados.
    """
    from sqlalchemy import select

    from app.models.compra_adjunto import CompraAdjunto  # noqa: PLC0415

    adjuntos_orig = (
        session.execute(
            select(CompraAdjunto).where(
                CompraAdjunto.entidad_tipo == CompraAdjunto.ENTIDAD_TIPO_PEDIDO,
                CompraAdjunto.entidad_id == pedido_original_id,
            )
        )
        .scalars()
        .all()
    )
    for adj in adjuntos_orig:
        clon_adj = CompraAdjunto(
            entidad_tipo=CompraAdjunto.ENTIDAD_TIPO_PEDIDO,
            entidad_id=pedido_clon_id,
            nombre_archivo=adj.nombre_archivo,
            path_archivo=adj.path_archivo,  # MISMO archivo físico
            mime_type=adj.mime_type,
            tamano_bytes=adj.tamano_bytes,
            tipo=adj.tipo,
            descripcion=adj.descripcion,
            subido_por_id=user_id,
        )
        session.add(clon_adj)
    return len(adjuntos_orig)


def _construir_diff_correccion(original: PedidoCompra, cambios: dict[str, Any]) -> dict[str, dict[str, str]]:
    """Serializa los cambios aplicados al clon en formato {campo: {de, a}}."""
    diff: dict[str, dict[str, str]] = {}
    for campo, nuevo in cambios.items():
        previo = getattr(original, campo, None)
        if previo != nuevo:
            diff[campo] = {
                "de": _serializar_valor(previo),
                "a": _serializar_valor(nuevo),
            }
    return diff


def corregir_pedido(
    session: Session,
    *,
    pedido_original_id: int,
    cambios: dict[str, Any],
    motivo_correccion: str,
    user_id: int,
) -> PedidoCompra:
    """Clona un pedido aprobado/pagado_parcial/pagado aplicando cambios,
    cancelando el original (Feature D — corrección append-only).

    Reglas:
      - Original debe estar en `ESTADOS_CORREGIBLES`.
      - No se puede cambiar `moneda` (si aparece en cambios con valor
        distinto al original → HTTP 400).
      - Si cambia `monto` o `tipo_cambio` respecto al original → clon nace
        en `pendiente_aprobacion`. Las imputaciones quedan "congeladas" en
        el original; se re-aplican cuando el clon se apruebe (opción Z).
      - Solo cambios cosméticos → clon nace en `aprobado`. Las imputaciones
        se transfieren inmediatamente (reversals en original + nuevas en
        clon) dentro de la misma transacción.

    Side effects:
      - Inserta clon en `pedidos_compra` con `corregido_desde_id=original.id`.
      - Setea `original.estado = 'cancelado'` y `original.corregido_a_id = clon.id`.
      - Transfiere `ct_transaction_id` del original al clon (el original
        queda con NULL para no violar unicidad lógica de factura ERP↔pedido).
      - Clona filas de `compras_adjuntos` (archivos físicos NO se duplican).
      - Inserta eventos `creado_por_correccion_de` (clon) y
        `cancelado_por_correccion` (original) en `compras_eventos`.
      - Si clon nace `aprobado`: inserta DEBE en CC del clon + HABER de
        cancelación en CC del original + reversals de imputaciones + nuevas
        imputaciones al clon. Todo append-only.
      - Si clon nace `pendiente_aprobacion`: NO toca CC ni imputaciones.
        El DEBE original queda vivo; la transferencia se dispara cuando se
        aprueba el clon (ver `_aplicar_transferencia_correccion_al_aprobar`).

    NO commitea — responsabilidad del caller.

    Args:
        session: tx activa.
        pedido_original_id: PK del pedido a corregir.
        cambios: dict `{campo: valor_nuevo}`. Solo se consideran `monto`,
            `fecha_pago_texto`, `fecha_pago_estimada`, `requiere_envio`,
            `numero_factura` y `observaciones`. El resto se ignora
            silenciosamente — en particular `empresa_id` y `proveedor_id`,
            que el clon siempre hereda del original.
        motivo_correccion: texto libre ≥5 chars. Persistido en los payloads
            de ambos eventos (clon y original).
        user_id: quien ejecuta la corrección (auditoría del clon).

    Returns:
        El pedido clon recién creado (puede estar en `aprobado` o
        `pendiente_aprobacion` según los cambios).

    Raises:
        HTTPException 404: si el original no existe.
        HTTPException 409: si el estado del original no es corregible.
        HTTPException 400: si se intenta cambiar `moneda`.
    """
    # Import diferido para evitar ciclos (imputaciones_service importa
    # helpers de CC, que a su vez pueden importar utilidades genéricas).
    from sqlalchemy import select  # noqa: PLC0415

    from app.models.imputacion import Imputacion  # noqa: PLC0415
    from app.services import imputaciones_service  # noqa: PLC0415

    # 1. Validar original existe y está en estado corregible
    original = _obtener_pedido_o_404(session, pedido_original_id)
    order_sell_ins.take_turn(session, original)
    if original.estado not in ESTADOS_CORREGIBLES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"No se puede corregir un pedido en estado '{original.estado}'. "
                f"Solo se permite desde: {sorted(ESTADOS_CORREGIBLES)}."
            ),
        )

    # 2. Validar que no se intenta cambiar moneda
    moneda_propuesta = cambios.get("moneda")
    if moneda_propuesta is not None and moneda_propuesta != original.moneda:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=("No se puede cambiar la moneda al corregir un pedido. Cancelá el pedido y creá uno nuevo."),
        )

    # 3. Rechazar tipo_cambio explícito en /corregir — F5 impone que las
    # correcciones de TC vayan exclusivamente por PUT /tipo-cambio (in-place,
    # append-only, con ajuste CC auditado). Aceptar tipo_cambio aquí haría que
    # el clon herede el valor sin emitir el movimiento de revaluación.
    if "tipo_cambio" in cambios and cambios["tipo_cambio"] is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                "tipo_cambio no es corregible por esta vía. "
                "Usá PUT /pedidos/{id}/tipo-cambio para ajustar el TC con auditoría de CC."
            ),
        )

    # 3b. Normalizar `monto` si vino (para la comparación Decimal con el
    # original, que está en Numeric). Garantiza que `==` funcione como
    # esperamos.
    if "monto" in cambios and cambios["monto"] is not None:
        cambios["monto"] = Decimal(str(cambios["monto"]))

    # 4. Determinar estado del clon según cambios financieros reales
    cambios_financieros_reales = any(
        campo in cambios and cambios[campo] is not None and cambios[campo] != getattr(original, campo)
        for campo in CAMPOS_FINANCIEROS_CORRECCION
    )
    estado_clon = "pendiente_aprobacion" if cambios_financieros_reales else "aprobado"

    # 5. Snapshot de imputaciones vigentes del original (antes de mutar nada)
    imputaciones_vigentes = _imputaciones_vigentes_sobre_pedido(session, pedido_id=original.id)
    ids_imputaciones_vigentes = [int(imp.id) for imp in imputaciones_vigentes]

    # 6. Construir clon heredando lo del original + cambios aplicados
    nuevo_numero, _ = numeracion_service.generar_siguiente_numero(
        session,
        tipo="pedido",
        empresa_id=original.empresa_id,
    )
    clon = PedidoCompra(
        numero=nuevo_numero,
        empresa_id=original.empresa_id,
        proveedor_id=original.proveedor_id,
        moneda=original.moneda,  # inmutable por diseño
        monto=cambios.get("monto") if cambios.get("monto") is not None else original.monto,
        tipo_cambio=original.tipo_cambio,  # TC immutable via /corregir — use PUT /tipo-cambio (F5)
        # F5: tipo_cambio_manual intentionally NOT cloned. The manual override is bound
        # to the original pedido's CC history (it was applied in-place with an audit movement).
        # The clone starts with no override; any TC adjustment on the clone must go through
        # PUT /tipo-cambio on the clone explicitly (fresh audit trail required).
        fecha_pago_texto=cambios.get("fecha_pago_texto", original.fecha_pago_texto),
        fecha_pago_estimada=cambios.get("fecha_pago_estimada", original.fecha_pago_estimada),
        requiere_envio=cambios.get("requiere_envio")
        if cambios.get("requiere_envio") is not None
        else original.requiere_envio,
        numero_factura=cambios.get("numero_factura", original.numero_factura),
        observaciones=cambios.get("observaciones", original.observaciones),
        facturas_documento=cambios.get("facturas_documento", original.facturas_documento),
        pedidos_documento=cambios.get("pedidos_documento", original.pedidos_documento),
        tipo=original.tipo,
        responsable_id=original.responsable_id,
        # Invoice links move via junction copy below; header stays first-link cache.
        ct_transaction_id=None,
        fecha_factura=None,
        corregido_desde_id=original.id,
        estado=estado_clon,
        creado_por_id=user_id,
        aprobado_por_id=(original.aprobado_por_id if estado_clon == "aprobado" else None),
    )
    session.add(clon)
    session.flush()  # → obtenemos clon.id

    # 7. Transferir facturas M:N + sell-in lines; marcar original cancelado + ref cruzada
    original_estado_anterior = original.estado
    erp_matching_service.copiar_lineas_facturadas(session, origen_id=original.id, destino_id=clon.id)
    erp_matching_service.copiar_facturas_erp(session, origen_id=original.id, destino_id=clon.id)
    erp_matching_service.asignar_factura_erp(session, original, None)
    # Lines already moved by copiar_lineas_facturadas; clearing the original restores
    # CT exclusivity on the clone without a reconcile (SQLite unit tests have no ERP view).
    original.estado = "cancelado"
    original.corregido_a_id = clon.id
    session.flush()
    sell_in_movido = order_sell_ins.move_to_order(session, original, clon, user_id, motivo_correccion)

    # 8. Clonar adjuntos (archivos físicos reutilizados)
    n_adjuntos = _clonar_adjuntos_de_pedido(
        session,
        pedido_original_id=original.id,
        pedido_clon_id=clon.id,
        user_id=user_id,
    )

    # 9. Construir diff para el evento del clon
    cambios_persistidos = {
        k: v
        for k, v in cambios.items()
        if k
        in {
            "monto",
            # tipo_cambio removed — F5 rejects it with 422 before reaching here
            "fecha_pago_texto",
            "fecha_pago_estimada",
            "requiere_envio",
            "numero_factura",
            "observaciones",
            "facturas_documento",
            "pedidos_documento",
        }
        and v is not None
    }
    diff = _construir_diff_correccion(original, cambios_persistidos)

    # 10. Evento en el original (cancelado_por_correccion)
    _registrar_evento(
        session,
        pedido=original,
        tipo=TiposEvento.CANCELADO_POR_CORRECCION,
        usuario_id=user_id,
        payload={
            "clon_id": clon.id,
            "clon_numero": clon.numero,
            "motivo": motivo_correccion,
            "estado_anterior": original_estado_anterior,
            "ct_transaction_transferida": clon.ct_transaction_id,
            "imputaciones_pendientes_reaplicar": (ids_imputaciones_vigentes if cambios_financieros_reales else []),
            "adjuntos_clonados": n_adjuntos,
            **({"sell_in_movido": sell_in_movido} if sell_in_movido else {}),
        },
    )

    # 11. Evento en el clon (creado_por_correccion_de)
    evento_clon = _registrar_evento(
        session,
        pedido=clon,
        tipo=TiposEvento.CREADO_POR_CORRECCION_DE,
        usuario_id=user_id,
        payload={
            "original_id": original.id,
            "original_numero": original.numero,
            "cambios": diff,
            "motivo": motivo_correccion,
            "estado_clon": estado_clon,
            "imputaciones_pendientes_reaplicar": (ids_imputaciones_vigentes if cambios_financieros_reales else []),
        },
    )

    # 11b. Su sell in: sin aprobar, no cuenta hasta que lo aprueben; aprobado, se actualiza y se revisa ahora. No anula
    # nada: nadie llegó a ver el motivo.
    if estado_clon == "aprobado":
        _, sell_in_clon = order_sell_ins.recheck(session, clon, user_id, void=False)
    else:
        sell_in_clon = order_sell_ins.pause(session, clon, user_id, motivo_correccion)
    if sell_in_clon:
        evento_clon.payload = {**evento_clon.payload, "sell_in": sell_in_clon}
        session.flush()

    # 12. Side effects CC según estado del clon
    if estado_clon == "aprobado":
        # Cosméticos: transferencia inmediata.
        # (a) HABER de cancelación en CC del original (compensa DEBE original).
        cc_proveedor_service.insertar_mov(
            session,
            proveedor_id=original.proveedor_id,
            empresa_id=original.empresa_id,
            fecha_movimiento=date.today(),
            tipo="ajuste",
            monto=Decimal(original.monto),
            moneda=original.moneda,  # type: ignore[arg-type]
            origen_tipo="cancelacion_pedido_por_correccion",
            origen_id=original.id,
            descripcion=f"Cancelación por corrección {original.numero} → {clon.numero}",
            creado_por_id=user_id,
            signo_ajuste=-1,
        )
        # (b) DEBE del clon (igual que flujo normal de aprobación).
        cc_proveedor_service.insertar_mov(
            session,
            proveedor_id=clon.proveedor_id,
            empresa_id=clon.empresa_id,
            fecha_movimiento=date.today(),
            tipo="debe",
            monto=Decimal(clon.monto),
            moneda=clon.moneda,  # type: ignore[arg-type]
            origen_tipo="pedido_compra",
            origen_id=clon.id,
            descripcion=f"Aprobación por corrección pedido {clon.numero}",
            creado_por_id=user_id,
        )
        # (c) Reversals de imputaciones vigentes del original (append-only).
        # (d) Re-crear las imputaciones apuntando al clon.
        for imp in imputaciones_vigentes:
            imputaciones_service.desimputar(
                session,
                imputacion_id=int(imp.id),
                user_id=user_id,
                motivo=f"Transferencia por corrección a {clon.numero}",
            )
            # La transferencia al clon arrastra LAS DOS patas: el origen
            # consumió lo mismo, sólo cambia el pedido destino.
            monto_origen_imp, moneda_origen_imp = imputaciones_service.pata_origen_de(imp)
            imputaciones_service.crear_imputacion(
                session,
                origen_tipo=imp.origen_tipo,
                origen_id=int(imp.origen_id),
                destino_tipo="pedido_compra",
                destino_id=clon.id,
                monto_imputado=imp.monto_imputado,
                moneda_imputada=imp.moneda_imputada,
                monto_origen=monto_origen_imp,
                moneda_origen=moneda_origen_imp,  # type: ignore[arg-type]
                proveedor_id=int(imp.proveedor_id),
                creado_por_id=user_id,
                tipo_cambio=imp.tipo_cambio,
            )
            # Aplicar la nueva imputación en CC del clon (haber compensando
            # el DEBE recién creado).
            from app.services import cc_proveedor_service as _cc  # noqa: PLC0415

            # La imputación más reciente del proveedor con destino clon es la
            # que acabamos de crear — la aplicamos.
            nueva = session.execute(
                select(Imputacion)
                .where(
                    Imputacion.destino_tipo == "pedido_compra",
                    Imputacion.destino_id == clon.id,
                    Imputacion.es_reversal.is_(False),
                )
                .order_by(Imputacion.id.desc())
                .limit(1)
            ).scalar_one()
            _cc.aplicar_imputacion(session, imputacion_id=nueva.id)

        # (e) Recalcular estado del clon por las imputaciones transferidas
        if imputaciones_vigentes:
            recalcular_estado_por_imputaciones(session, pedido_id=clon.id)

    logger.info(
        "pedido_corregido original_id=%s(%s) clon_id=%s(%s) estado_clon=%s "
        "financiero=%s imputaciones=%d adjuntos=%d user_id=%s",
        original.id,
        original.numero,
        clon.id,
        clon.numero,
        estado_clon,
        cambios_financieros_reales,
        len(imputaciones_vigentes),
        n_adjuntos,
        user_id,
    )
    return clon


def _aplicar_transferencia_correccion_al_aprobar(
    session: Session,
    *,
    clon: PedidoCompra,
    user_id: int,
) -> None:
    """Completa la transferencia de imputaciones cuando un clon con
    `corregido_desde_id` se aprueba desde `pendiente_aprobacion`.

    Flujo (disparado post-aprobación normal, en la misma transacción):
      1. Inserta HABER de cancelación en CC del original (compensa el DEBE
         original que hasta ahora seguía "vivo"), aunque no haya pagos.
      2. Recupera las imputaciones "pendientes_reaplicar" del evento
         `creado_por_correccion_de` del clon; sin ninguna, termina acá.
      3. Para cada una: desimputa (reversal en original) + re-crea en clon
         + aplica la nueva imputación en CC.
      4. Recalcula el estado del clon por imputaciones (puede quedar
         `pagado_parcial`/`pagado`).
      5. Inserta evento `imputaciones_reaplicadas_por_correccion` en el
         clon con snapshot de IDs transferidos.

    NO se dispara si el clon no tiene `corregido_desde_id` (no es un clon).

    Args:
        session: tx activa (misma que llamó a `transicionar(..., 'aprobar')`).
        clon: pedido clon recién aprobado.
        user_id: quien aprobó.
    """
    if clon.corregido_desde_id is None:
        return

    from sqlalchemy import select  # noqa: PLC0415

    from app.models.imputacion import Imputacion  # noqa: PLC0415
    from app.services import imputaciones_service  # noqa: PLC0415

    original = session.get(PedidoCompra, clon.corregido_desde_id)
    if original is None:
        logger.warning(
            "aplicar_transferencia_correccion: clon id=%s sin original válido",
            clon.id,
        )
        return

    # HABER de cancelación en CC del original (diferido desde el corregir), haya o no
    # pagos para transferir: sin él, el proveedor queda con la deuda vieja y la nueva.
    cc_proveedor_service.insertar_mov(
        session,
        proveedor_id=original.proveedor_id,
        empresa_id=original.empresa_id,
        fecha_movimiento=date.today(),
        tipo="ajuste",
        monto=Decimal(original.monto),
        moneda=original.moneda,  # type: ignore[arg-type]
        origen_tipo="cancelacion_pedido_por_correccion",
        origen_id=original.id,
        descripcion=f"Cancelación por corrección {original.numero} → {clon.numero}",
        creado_por_id=user_id,
        signo_ajuste=-1,
    )

    # Leer el evento de creación del clon para recuperar los IDs de
    # imputaciones que quedaron congeladas en el original.
    evento = session.execute(
        select(CompraEvento)
        .where(
            CompraEvento.entidad_tipo == CompraEvento.ENTIDAD_TIPO_PEDIDO,
            CompraEvento.entidad_id == clon.id,
            CompraEvento.tipo == TiposEvento.CREADO_POR_CORRECCION_DE,
        )
        .order_by(CompraEvento.created_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    payload = (evento.payload or {}) if evento else {}
    ids_pendientes = list(payload.get("imputaciones_pendientes_reaplicar", []) or [])
    if not ids_pendientes:
        return  # no había nada que transferir

    # Filtrar: solo las que siguen vigentes (podría haber cambiado el estado
    # entre corregir y aprobar — ej. se desimputaron manualmente). Además,
    # excluir las ya transferidas por una aprobación previa (idempotencia).
    imputaciones_a_transferir = (
        session.execute(
            select(Imputacion).where(
                Imputacion.id.in_(ids_pendientes),
                Imputacion.es_reversal.is_(False),
            )
        )
        .scalars()
        .all()
    )
    ids_ya_revertidas = set(
        session.execute(
            select(Imputacion.reimputada_desde_id).where(
                Imputacion.es_reversal.is_(True),
                Imputacion.reimputada_desde_id.in_([imp.id for imp in imputaciones_a_transferir]),
            )
        )
        .scalars()
        .all()
    )
    imputaciones_a_transferir = [imp for imp in imputaciones_a_transferir if imp.id not in ids_ya_revertidas]

    # Transferencia imputación por imputación (append-only).
    transferidas_ids: list[int] = []
    for imp in imputaciones_a_transferir:
        imputaciones_service.desimputar(
            session,
            imputacion_id=int(imp.id),
            user_id=user_id,
            motivo=f"Transferencia por corrección a {clon.numero}",
        )
        # Arrastra LAS DOS patas (ídem `corregir`): el origen consumió lo
        # mismo, sólo cambia el pedido destino.
        monto_origen_imp, moneda_origen_imp = imputaciones_service.pata_origen_de(imp)
        imputaciones_service.crear_imputacion(
            session,
            origen_tipo=imp.origen_tipo,
            origen_id=int(imp.origen_id),
            destino_tipo="pedido_compra",
            destino_id=clon.id,
            monto_imputado=imp.monto_imputado,
            moneda_imputada=imp.moneda_imputada,
            monto_origen=monto_origen_imp,
            moneda_origen=moneda_origen_imp,  # type: ignore[arg-type]
            proveedor_id=int(imp.proveedor_id),
            creado_por_id=user_id,
            tipo_cambio=imp.tipo_cambio,
        )
        nueva = session.execute(
            select(Imputacion)
            .where(
                Imputacion.destino_tipo == "pedido_compra",
                Imputacion.destino_id == clon.id,
                Imputacion.es_reversal.is_(False),
            )
            .order_by(Imputacion.id.desc())
            .limit(1)
        ).scalar_one()
        cc_proveedor_service.aplicar_imputacion(session, imputacion_id=nueva.id)
        transferidas_ids.append(int(imp.id))

    if imputaciones_a_transferir:
        recalcular_estado_por_imputaciones(session, pedido_id=clon.id)

    _registrar_evento(
        session,
        pedido=clon,
        tipo=TiposEvento.IMPUTACIONES_REAPLICADAS_POR_CORRECCION,
        usuario_id=user_id,
        payload={
            "original_id": original.id,
            "imputaciones_origen_transferidas": transferidas_ids,
            "cantidad": len(transferidas_ids),
        },
    )
    logger.info(
        "transferencia_correccion_aplicada clon_id=%s original_id=%s transferidas=%d",
        clon.id,
        original.id,
        len(transferidas_ids),
    )


def actualizar_tipo_cambio_manual(
    session: Session,
    *,
    pedido_id: int,
    tipo_cambio: Optional[Decimal],
    motivo: str,
    user_id: int,
) -> "PedidoCompra":
    """
    F5 — Set or clear a manual TC override on a pedido (§3.8, AD-2, AD-3, AD-5).

    Precedence (AD-2):
      1. tipo_cambio_manual is not None → authoritative.
      2. Caso-A weighted average.
      3. tipo_cambio_original.

    Operations:
      - `tipo_cambio` non-null → set/replace override.
        * Stores value in `pedido.tipo_cambio_manual`.
        * Re-derives effective TC via `resolver_tc_efectivo_pedido`.
        * Writes the new effective TC to the materialized cache (AD-1).
      - `tipo_cambio` null → CLEAR override.
        * Sets `pedido.tipo_cambio_manual = None`.
        * Re-derives effective TC (falls back to Caso-A weighted or tipo_cambio_original).
        * Writes the new effective TC to the materialized cache (AD-1).

    Does NOT emit any CC movement — TC updates are for costing only.
    This is IN-PLACE re-valuation — never cancels+clones the pedido (AD-9).
    `pedido.monto` is NEVER changed.

    Args:
        session: active tx.
        pedido_id: PK of the pedido.
        tipo_cambio: new manual TC (non-null) or None (clear override).
        motivo: reason for audit trail.
        user_id: user performing the change.

    Returns:
        Updated PedidoCompra instance.

    Raises:
        HTTPException 400: motivo is blank.
        HTTPException 400: pedido moneda is not 'USD' (ARS pedidos have no TC).
        HTTPException 404: pedido not found.
        HTTPException 409: pedido state is not in {aprobado, pagado_parcial, pagado}.
    """
    # Validate motivo — must be non-empty after stripping whitespace.
    motivo_limpio = (motivo or "").strip()
    if not motivo_limpio:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="motivo no puede estar vacío.",
        )
    motivo = motivo_limpio

    pedido = _obtener_pedido_o_404(session, pedido_id)
    order_sell_ins.take_turn(session, pedido)

    # F5 — TC override only applies to USD pedidos (ARS has no TC concept).
    if pedido.moneda != "USD":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El ajuste de TC manual solo aplica a pedidos en USD.",
        )

    # F5 — TC override is only allowed on financially-active states.
    # ESTADOS_CORREGIBLES = {aprobado, pagado_parcial, pagado}.
    # 'pagado' is included because variance revaluation on a fully-paid USD pedido
    # is a valid operation (e.g. post-close TC audit adjustment).
    # 'cancelado' and 'rechazado' are excluded — no open financial obligation.
    if pedido.estado not in ESTADOS_CORREGIBLES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"No se puede ajustar el TC de un pedido en estado '{pedido.estado}'. "
                f"Estados permitidos: {sorted(ESTADOS_CORREGIBLES)}."
            ),
        )

    # Capture old effective TC before any change.
    tc_anterior = resolver_tc_efectivo_pedido(session, pedido)

    # Apply the change.
    pedido.tipo_cambio_manual = tipo_cambio  # None or Decimal

    # Re-derive effective TC with the new override state.
    tc_nuevo = resolver_tc_efectivo_pedido(session, pedido)

    # Write the materialized cache (AD-1).
    # Edge case: if tc_nuevo is None (no Caso-A payments, no tipo_cambio_original —
    # a USD pedido approved when daily TC wasn't available), the cache is left as-is.
    # This is intentional: the stale cache will be overwritten the next time any TC
    # event (Caso-A payment, manual override) resolves a non-None value. A None cache
    # on a USD pedido is already a pre-existing condition, not introduced by F5.
    if tc_nuevo is not None:
        pedido.tipo_cambio = tc_nuevo

    _registrar_evento(
        session,
        pedido=pedido,
        tipo=TiposEvento.TC_MANUAL_ACTUALIZADO,
        usuario_id=user_id,
        payload={
            "tc_anterior": str(tc_anterior) if tc_anterior is not None else None,
            "tc_nuevo": str(tc_nuevo) if tc_nuevo is not None else None,
            "motivo": motivo,
        },
    )

    session.flush()

    logger.info(
        "actualizar_tipo_cambio_manual pedido_id=%s tc_anterior=%s tc_nuevo=%s motivo=%r user_id=%s",
        pedido.id,
        tc_anterior,
        tc_nuevo,
        motivo,
        user_id,
    )

    return pedido


__all__ = [
    "CAMPOS_EDITABLES_APROBADO",
    "CAMPOS_EDITABLES_BORRADOR",
    "CAMPOS_FINANCIEROS_CORRECCION",
    "ESTADOS_CORREGIBLES",
    "ESTADOS_TERMINALES",
    "EstadoPedido",
    "TRANSICIONES_VALIDAS",
    "TiposEvento",
    # F5 — Manual TC override
    "actualizar_tipo_cambio_manual",
    "ajustar_monto_con_factura",
    "aplicar_imputacion_a_pedido",
    "calcular_saldo_pendiente_pedido",
    "calcular_saldos_pendientes_batch",
    # F2 — ND/NC variance circuit
    "calcular_varianza_tc",
    # F1 — TC re-valuation
    "calcular_tc_ponderado_caso_a",
    "calcular_tc_ponderado_caso_a_batch",
    "calcular_tc_ponderado_pedido",
    "calcular_tc_ponderado_pedido_batch",
    "resolver_tc_efectivo_pedido",
    # F6 — CC ARS display batch resolver
    "resolver_tc_efectivo_pedido_batch",
    "corregir_pedido",
    "crear_pedido",
    "desvincular_factura",
    "editar_pedido",
    "recalcular_estado_por_imputaciones",
    "revertir_transicion_por_anulacion_op",
    "transicionar",
    "vincular_factura",
]
