"""Web Transferencia always congruent with Clásica (web-transf-congruente).

Owner rule (L1): "si gano 5% y pongo +15% tengo que ganar 20% en web transferencia, siempre congruente." The web
price is solved for a target markup = the LIVE Clásica markup (the stored Clásica price over today's costo SI at
today's dollar) + the product's n (`porcentaje_markup_web`), raised to the Setup Markups floor when one is set, and
rounded to the Setup Markups step. A product without a Clásica price targets n alone over its cost (L2 Q7). The
"preservar %" flag keeps n from the bulk tool; the price still follows (L2 Q6).

`recalcular_precios_web` is the ONE writer every trigger calls (Clásica edits, costo SI, the dollar, n, the bulk
tool). It is idempotent: a product whose price comes out equal is not written. Every price it changes leaves a
`web_transferencia_cambios` row (old and new price, the inputs, why, which batch) — the backup. A product whose price
cannot be computed (no cost in pesos, no VAT, no n, no Clásica commission) keeps its price and is reported, never
priced from a made-up cost (D4). It flushes; the caller commits.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from dataclasses import dataclass, field, replace
from typing import Dict, Iterable, List, Optional, Tuple

from sqlalchemy import or_, text
from sqlalchemy.orm import Session

from app.models.markup_tienda import TiendaConfig
from app.models.producto import ProductoERP, ProductoPricing
from app.models.producto_precio_origen import ProductoPrecioOrigen
from app.models.web_transferencia import WebTransferenciaCambio, WebTransferenciaEstado
from app.services.envio_real_service import resolver_costos_envio_batch
from app.services.pricing_calculator import (
    ContextoPricing,
    calcular_precio_web_transferencia,
    obtener_constantes_pricing,
    obtener_grupo_subcategoria,
    obtener_tipo_cambio_actual,
    porcentaje_tienda,
)

logger = logging.getLogger(__name__)

# Setup Markups keys (`tienda_config`). Missing = today's behaviour: $10 rounding, no floor.
CLAVE_REDONDEO = "web_transf_redondeo"
CLAVE_PISO_ACTIVO = "web_transf_piso_activo"
CLAVE_PISO = "web_transf_piso"
CLAVES_AJUSTES = (CLAVE_REDONDEO, CLAVE_PISO_ACTIVO, CLAVE_PISO)
REDONDEOS = (1, 10, 100, 1000)
REDONDEO_DEFAULT = 10
PISO_MIN, PISO_MAX = -100.0, 1000.0

# Why a price changed (`web_transferencia_cambios.motivo`).
MOTIVO_CLASICA = "clasica"
MOTIVO_COSTO_SI = "costo_si"
MOTIVO_TC = "tipo_cambio"
MOTIVO_N = "porcentaje_web"
MOTIVO_MASIVO = "masivo"
MOTIVO_SCRIPT = "script"
MOTIVO_PROMO = "promo"

# A product whose Web Transferencia was ordered under the Setup Markups floor through the MCP (owner 23/12): its row in
# `producto_precio_origen` keeps every recompute from lifting it back. Any other save of that price ends it.
COLUMNA_WEB = "precio_web_transferencia"
ORIGEN_BAJO_PISO = "mcp_bajo_piso"

# The worker channel and the state row of the full recompute (`web_transferencia_estado`).
CANAL = "web_transf_recalc"
ESTADO_TODOS = "todos"

SIN_COSTO = "sin_costo"
SIN_IVA = "sin_iva"
SIN_PORCENTAJE = "sin_porcentaje"
SIN_COMISION = "sin_comision_clasica"
# `precio_web_previsto` of an item that is not a product (never reached by the recompute, which joins it).
SIN_PRODUCTO = "sin_producto"
# The solver did not reach the target or gave a price <= 0 (e.g. a Clásica markup far below -100 %): never written.
SIN_PRECIO_VALIDO = "sin_precio_valido"
# The computation of that one product raised: rolled back alone, logged with its traceback.
ERROR_CALCULO = "error_calculo"


@dataclass(frozen=True)
class AjustesWeb:
    """Setup Markups settings: rounding step in pesos and the minimum web markup (%, None = no floor)."""

    redondeo: int = REDONDEO_DEFAULT
    piso: Optional[float] = None


@dataclass(frozen=True)
class PrecioWeb:
    """One computed Web Transferencia price (`_precio_web`): the price, its real markup (%) and the inputs it used."""

    precio: float
    markup_real: float
    markup_clasica: Optional[float]
    costo_ars: float


@dataclass
class Resumen:
    lote_id: str
    cambiados: List[int] = field(default_factory=list)
    sin_cambio: int = 0
    omitidos: List[Tuple[int, str]] = field(default_factory=list)


def leer_ajustes(db: Session) -> AjustesWeb:
    """The rounding and floor saved in Setup Markups, each one on its own: an unknown rounding is $10, a floor that is not
    active or out of range is no floor."""
    valores: Dict[str, float] = {
        c.clave: float(c.valor)
        for c in db.query(TiendaConfig).filter(TiendaConfig.clave.in_(CLAVES_AJUSTES)).all()
        if c.valor is not None
    }
    redondeo = int(valores.get(CLAVE_REDONDEO, REDONDEO_DEFAULT))
    if redondeo not in REDONDEOS:
        redondeo = REDONDEO_DEFAULT
    piso = valores.get(CLAVE_PISO, 0.0) if valores.get(CLAVE_PISO_ACTIVO, 0.0) == 1.0 else None
    if piso is not None and not PISO_MIN <= piso <= PISO_MAX:
        # Each setting degrades on its own: a bad stored floor is "no floor", the rounding still applies.
        logger.warning("web transferencia: stored floor %s out of range, ignored", piso)
        piso = None
    return AjustesWeb(redondeo=redondeo, piso=piso)


def con_orden_bajo_piso(db: Session, item_ids: Iterable[int]) -> set[int]:
    """Which of `item_ids` were explicitly ordered under the floor: the floor does not apply to them."""
    return {
        item_id
        for (item_id,) in db.query(ProductoPrecioOrigen.item_id).filter(
            ProductoPrecioOrigen.item_id.in_(list(item_ids)),
            ProductoPrecioOrigen.column_key == COLUMNA_WEB,
            ProductoPrecioOrigen.origen == ORIGEN_BAJO_PISO,
        )
    }


def guardar_orden_bajo_piso(db: Session, item_ids: Iterable[int], bajo_piso: bool) -> None:
    """Start (True) or end (False) the floor exception of `item_ids`, before their recompute. The caller commits."""
    ids = set(item_ids)
    if not bajo_piso:
        db.query(ProductoPrecioOrigen).filter(
            ProductoPrecioOrigen.item_id.in_(ids),
            ProductoPrecioOrigen.column_key == COLUMNA_WEB,
            ProductoPrecioOrigen.origen == ORIGEN_BAJO_PISO,
        ).delete(synchronize_session=False)
        return
    for item_id in sorted(ids - con_orden_bajo_piso(db, ids)):
        db.add(ProductoPrecioOrigen(item_id=item_id, column_key=COLUMNA_WEB, origen=ORIGEN_BAJO_PISO))
    db.flush()


def markup_objetivo(markup_clasica: Optional[float], porcentaje_web: float, piso: Optional[float]) -> float:
    """Target web markup in %: Clásica markup (None = no Clásica price → 0) + n, never under the floor."""
    objetivo = (markup_clasica or 0.0) + porcentaje_web
    return max(objetivo, piso) if piso is not None else objetivo


def _num(valor) -> Optional[float]:
    return float(valor) if valor is not None else None


def _precio_web(
    db: Session,
    pricing: ProductoPricing,
    producto: ProductoERP,
    porcentaje_web: float,
    costo,
    envio: Optional[float],
    constantes: dict,
    ajustes: AjustesWeb,
    grupo_de,
    del_lote: tuple = (),
) -> "PrecioWeb | str":
    """THE Web Transferencia price of one product for n = `porcentaje_web`, read-only: the live Clásica markup + n
    (Setup Markups floor and rounding) over today's costo SI. A reason (SIN_COSTO, SIN_IVA, SIN_COMISION,
    SIN_PRECIO_VALIDO) when it cannot be computed. `recalcular_precios_web` writes it; `precio_web_previsto` previews it."""
    from app.services.recalcular_markups_service import markup_clasica_vivo

    item_id = pricing.item_id
    if costo is None or not costo.costo_ars or float(costo.costo_ars) <= 0:
        return SIN_COSTO
    if producto.iva is None:
        return SIN_IVA
    costo_ars = float(costo.costo_ars)

    markup_clasica: Optional[float] = None
    if pricing.precio_lista_ml is not None and float(pricing.precio_lista_ml) > 0:
        envio = float(producto.envio or 0) if envio is None else envio
        markup_clasica = markup_clasica_vivo(
            db, pricing, producto, costo_ars, envio, grupo_de(producto.subcategoria_id), *del_lote
        )
        if markup_clasica is None:
            return SIN_COMISION

    objetivo = markup_objetivo(markup_clasica, porcentaje_web, ajustes.piso)
    resultado = calcular_precio_web_transferencia(
        costo_ars=costo_ars,
        iva=producto.iva,
        markup_objetivo=objetivo / 100,
        comision_web=constantes["comision_tienda_nube"],
        iibb=porcentaje_tienda(constantes),  # Costo D % (owner 21/12), same IIBB-on-price formula
        redondeo=ajustes.redondeo,
        piso=ajustes.piso / 100 if ajustes.piso is not None else None,
    )
    precio_nuevo = round(float(resultado["precio"]), 2)
    if not resultado["convergio"] or precio_nuevo <= 0:
        logger.warning(
            "web transferencia: item %s target %.2f%% gives no valid price (%s, converged=%s)",
            item_id,
            objetivo,
            precio_nuevo,
            resultado["convergio"],
        )
        return SIN_PRECIO_VALIDO
    return PrecioWeb(precio_nuevo, resultado["markup_real"], markup_clasica, costo_ars)


def precio_web_previsto(
    db: Session,
    item_id: int,
    porcentaje_web: float,
    *,
    precio_clasica: Optional[float] = None,
    bajo_piso: Optional[bool] = None,
) -> "PrecioWeb | str":
    """The price `recalcular_precios_web` would write for `item_id` with n = `porcentaje_web` (what the Tienda screen's
    Web Transf. save computes), without locking or writing anything. A product with no `productos_pricing` row yet is
    priced like the row that save creates. `precio_clasica`: as if the Clásica price were that one (the preview of a
    Clásica change). `bajo_piso`: True ignores the floor (an order under it), False applies it, None does what the
    product's stored exception says. A reason string when it cannot be computed."""
    from app.services.costo_si import lote

    fila = (
        db.query(ProductoPricing, ProductoERP)
        .select_from(ProductoERP)
        .outerjoin(ProductoPricing, ProductoPricing.item_id == ProductoERP.item_id)
        .filter(ProductoERP.item_id == item_id)
        .first()
    )
    if fila is None:
        return SIN_PRODUCTO
    pricing, producto = fila
    if pricing is None:
        pricing = ProductoPricing(item_id=item_id)  # never added to the session
    if precio_clasica is not None:
        # A detached stand-in: the stored row is never touched. Its Clásica price is the only thing the price reads.
        pricing = ProductoPricing(item_id=item_id, precio_lista_ml=precio_clasica)
    tipo_cambio = obtener_tipo_cambio_actual(db, "USD")
    costos = lote.actuales(db, [item_id], tipo_cambio=tipo_cambio)
    envios = resolver_costos_envio_batch(db, [item_id])
    ajustes = leer_ajustes(db)
    if bajo_piso is None:
        bajo_piso = bool(con_orden_bajo_piso(db, [item_id]))
    if bajo_piso:
        ajustes = replace(ajustes, piso=None)
    return _precio_web(
        db,
        pricing,
        producto,
        float(porcentaje_web),
        costos.get(item_id),
        envios.get(item_id),
        obtener_constantes_pricing(db),
        ajustes,
        lambda subcategoria_id: obtener_grupo_subcategoria(db, subcategoria_id),
    )


def bloquear_filas(db: Session, item_ids: Iterable[int]) -> Dict[int, ProductoPricing]:
    """Lock the `productos_pricing` rows of `item_ids` in item order (the order every recompute locks in) and re-read
    them. A caller that changes several rows before recomputing takes these locks FIRST, so it never holds a row a
    worker chunk waits for while waiting for one that chunk holds (#2420 B2). A no-op lock off Postgres."""
    ids = sorted({int(i) for i in item_ids if i is not None})
    if not ids:
        return {}
    filas = (
        db.query(ProductoPricing)
        .filter(ProductoPricing.item_id.in_(ids))
        .order_by(ProductoPricing.item_id)
        .with_for_update()
        .populate_existing()
        .all()
    )
    return {fila.item_id: fila for fila in filas}


def recalcular_precios_web(
    db: Session,
    item_ids: Optional[Iterable[int]],
    motivo: str,
    *,
    forzar: bool = False,
    usuario_id: Optional[int] = None,
    lote_id: Optional[str] = None,
    contexto: Optional[ContextoPricing] = None,
) -> Resumen:
    """Recompute the Web Transferencia price of `item_ids` (None = every participating product).

    Only products that participate. Without `forzar` (the automatic triggers) only those whose switch
    `web_transf_sigue_clasica` is on; `forzar` (an explicit n edit or the bulk tool) recomputes regardless of it.
    The constants and groups are read once per call; a caller's batch `contexto` (`recalcular_tras_cambio_de_precio`)
    also shares them, and the Clásica commission, across its whole batch.
    """
    from app.services.costo_si import lote

    resumen = Resumen(lote_id=lote_id or str(uuid.uuid4()))
    db.flush()  # sessions here are autoflush=False: the caller's just-written Clásica price / n must be visible
    query = (
        db.query(ProductoPricing, ProductoERP)
        .join(ProductoERP, ProductoERP.item_id == ProductoPricing.item_id)
        .filter(ProductoPricing.participa_web_transferencia.is_(True))
    )
    if item_ids is not None:
        ids = sorted({int(i) for i in item_ids if i is not None})
        if not ids:
            return resumen
        query = query.filter(ProductoPricing.item_id.in_(ids))
    if not forzar:
        query = query.filter(ProductoPricing.web_transf_sigue_clasica.is_(True))
    # Lock the rows to rewrite, in item order (no deadlock between two recomputes), and re-read them: a concurrent
    # Clásica edit / costo SI drain on the same product is waited for, and the price is computed from ITS result,
    # never written from the Clásica read before it committed. A no-op off Postgres.
    filas = query.order_by(ProductoPricing.item_id).with_for_update(of=ProductoPricing).populate_existing().all()
    if not filas:
        return resumen

    tipo_cambio = obtener_tipo_cambio_actual(db, "USD")
    costos = lote.actuales(db, [p.item_id for p, _ in filas], tipo_cambio=tipo_cambio)
    envios = resolver_costos_envio_batch(db, [p.item_id for p, _ in filas])
    constantes = contexto.constantes if contexto is not None else obtener_constantes_pricing(db)
    ajustes_piso = leer_ajustes(db)
    ajustes_sin_piso = replace(ajustes_piso, piso=None)
    sin_piso = con_orden_bajo_piso(db, [p.item_id for p, _ in filas])  # read under the row locks taken above
    grupos: Dict[Optional[int], int] = {}
    del_lote = (contexto,) if contexto is not None else ()  # the batch memo, when the caller has one

    def grupo_de(subcategoria_id: Optional[int]) -> int:
        if contexto is not None:
            return contexto.grupo(subcategoria_id)
        if subcategoria_id not in grupos:
            grupos[subcategoria_id] = obtener_grupo_subcategoria(db, subcategoria_id)
        return grupos[subcategoria_id]

    def omitir(item_id: int, motivo_omision: str) -> None:
        logger.warning("web transferencia: item %s price not recomputed: %s", item_id, motivo_omision)
        resumen.omitidos.append((item_id, motivo_omision))

    def calcular_uno(pricing: ProductoPricing, producto: ProductoERP) -> None:
        item_id = pricing.item_id
        if pricing.porcentaje_markup_web is None:
            omitir(item_id, SIN_PORCENTAJE)
            return
        porcentaje_web = float(pricing.porcentaje_markup_web)
        ajustes = ajustes_sin_piso if item_id in sin_piso else ajustes_piso
        calculo = _precio_web(
            db,
            pricing,
            producto,
            porcentaje_web,
            costos.get(item_id),
            envios.get(item_id),
            constantes,
            ajustes,
            grupo_de,
            del_lote,
        )
        if isinstance(calculo, str):
            omitir(item_id, calculo)
            return
        precio_nuevo = calculo.precio
        precio_anterior = _num(pricing.precio_web_transferencia)
        markup_anterior = _num(pricing.markup_web_real)
        pricing.markup_web_real = calculo.markup_real
        if precio_anterior is not None and round(precio_anterior, 2) == precio_nuevo:
            resumen.sin_cambio += 1
            return

        pricing.precio_web_transferencia = precio_nuevo
        db.add(
            WebTransferenciaCambio(
                item_id=item_id,
                lote_id=resumen.lote_id,
                motivo=motivo,
                precio_anterior=precio_anterior,
                precio_nuevo=precio_nuevo,
                markup_web_anterior=markup_anterior,
                markup_web_nuevo=calculo.markup_real,
                markup_clasica=calculo.markup_clasica,
                porcentaje_markup_web=porcentaje_web,
                piso=ajustes.piso,
                redondeo=ajustes.redondeo,
                costo_ars=round(calculo.costo_ars, 2),
                tipo_cambio=tipo_cambio,
                usuario_id=usuario_id,
            )
        )
        resumen.cambiados.append(item_id)

    for pricing, producto in filas:
        item_id = pricing.item_id
        try:
            # One savepoint per product: a product whose computation fails (even a database error that aborts the
            # transaction) is rolled back alone and reported; the others are still priced (#2420 review).
            with db.begin_nested():
                calcular_uno(pricing, producto)
        except Exception:  # noqa: BLE001 -- isolated, logged with its traceback and reported in the summary
            logger.exception("web transferencia: item %s price not recomputed: unexpected error", item_id)
            if resumen.cambiados and resumen.cambiados[-1] == item_id:
                resumen.cambiados.pop()
            resumen.omitidos.append((item_id, ERROR_CALCULO))

    db.flush()
    # The TN price reads the web price: the items it moved go to the TN push outbox in this transaction, never
    # blocking the write. This is the one writer of the web price, so every path (the dollar change included) is covered.
    from app.services.tn_vinculaciones.encolar import MOTIVO_PRECIO, encolar_tn_sin_frenar

    encolar_tn_sin_frenar(db, resumen.cambiados, MOTIVO_PRECIO)
    if resumen.cambiados or resumen.omitidos:
        logger.info(
            "web transferencia %s (%s): %s changed, %s unchanged, %s skipped",
            resumen.lote_id,
            motivo,
            len(resumen.cambiados),
            resumen.sin_cambio,
            len(resumen.omitidos),
        )
    return resumen


def recalcular_tras_cambio_de_precio(
    db: Session,
    item_ids: Iterable[int],
    motivo: str,
    *,
    usuario_id: Optional[int] = None,
    web: bool = True,
    limpiar: bool = True,
    contexto: Optional[ContextoPricing] = None,
) -> None:
    """THE recompute every writer of a product's prices (Clásica, cuotas, PVP) calls after writing them, in its own
    transaction (owner: "tiene que ser inmediato se actualice un producto"); no writer stores a markup itself.

    1. Every stored % (`markup_calculado`, rebate, oferta, PVP and web) is rewritten over today's costo SI by
       `recalcular_markups_guardados`, the one formula. A markup that cannot be computed for its NEW price (unknown
       cost or VAT, no commission, the price was cleared) is set to None, never left as the old price's figure; the
       web markup of an unknown cost is kept with its unchanged web price (D4).
    2. The Web Transferencia price follows (`recalcular_precios_web`, automatic: only products whose switch
       `web_transf_sigue_clasica` is on), in its own savepoint: if it fails it is rolled back alone and queued for the
       worker, never blocking the price write. `web=False` only for a writer that removes the web price on purpose;
    `limpiar=False` (the backfill, which writes no price) keeps a markup it cannot compute, as the costo SI pass does.

    Flushes first (sessions are autoflush=False and the row lock re-reads the rows) and locks them in item order
    (#2420). A caller looping over products passes one `contexto` (`ContextoPricing`) so the constants, groups and
    commissions are read once for the whole batch. The caller commits."""
    from app.services.recalcular_markups_service import (
        MARKUPS_GUARDADOS,
        SIN_TIPO_CAMBIO,
        recalcular_markups_guardados,
    )

    ids = sorted({int(i) for i in item_ids if i is not None})
    if not ids:
        return
    db.flush()
    filas = bloquear_filas(db, ids)
    contexto = contexto if contexto is not None else ContextoPricing(db)
    for item_id, campo, motivo_omision in recalcular_markups_guardados(db, ids, contexto=contexto):
        fila = filas.get(item_id)
        if fila is None or not limpiar:
            continue
        razon = "sin costo en pesos" if motivo_omision in (SIN_COSTO, SIN_TIPO_CAMBIO) else motivo_omision
        logger.info("price write: item %s markup %s cleared: %s", item_id, campo, razon)
        columnas = [m for _, m in MARKUPS_GUARDADOS if m != "markup_web_real"] if campo == "todos" else [campo]
        for columna in columnas:
            setattr(fila, columna, None)
    db.flush()
    # The TN price reads these prices: the TN push outbox, in this transaction, never blocking the write.
    from app.services.tn_vinculaciones.encolar import MOTIVO_PRECIO, encolar_tn_sin_frenar

    encolar_tn_sin_frenar(db, ids, MOTIVO_PRECIO)
    if not web:
        return
    try:
        with db.begin_nested():
            recalcular_precios_web(db, ids, motivo, usuario_id=usuario_id, contexto=contexto)
    except Exception:  # noqa: BLE001 -- logged with its traceback and requeued
        logger.exception("web transferencia: items %s not recomputed after a price write; queued for the worker", ids)
        invalidar_firma(db)


def firma_global(db: Session) -> str:
    """The inputs every web price shares: today's dollar, the rounding, the floor and the TN/varios/Costo D constants
    (the IIBB is the Costo D %, `porcentaje_tienda`; varios stays as it was).
    When it differs from the last full recompute's, every price must be recomputed (L2 Q1: "cada vez que cambia")."""
    constantes = obtener_constantes_pricing(db)
    ajustes = leer_ajustes(db)
    partes = (
        obtener_tipo_cambio_actual(db, "USD"),
        ajustes.redondeo,
        ajustes.piso,
        constantes["comision_tienda_nube"],
        constantes["varios"],
        porcentaje_tienda(constantes),
    )
    return hashlib.sha256(repr(partes).encode()).hexdigest()


def firma_aplicada(db: Session) -> Optional[str]:
    estado = db.get(WebTransferenciaEstado, ESTADO_TODOS)
    return estado.firma if estado else None


def invalidar_firma(db: Session) -> None:
    """Queue a full recompute: the worker's next pass sees no applied signature and redoes every following product
    (only changed prices are written). Used when a recompute could not run inside another transaction."""
    estado = db.get(WebTransferenciaEstado, ESTADO_TODOS)
    if estado:
        db.delete(estado)
        db.flush()
    notificar(db)


def guardar_firma(db: Session, firma: str) -> None:
    estado = db.get(WebTransferenciaEstado, ESTADO_TODOS)
    if estado:
        estado.firma = firma
    else:
        db.add(WebTransferenciaEstado(clave=ESTADO_TODOS, firma=firma))
    db.flush()


TAMANO_LOTE = 200


def recalcular_si_cambio_global(db: Session, tamano_lote: int = TAMANO_LOTE) -> Optional[Resumen]:
    """The worker's pass: recompute every following product when the shared inputs changed since the last full
    recompute, then every stored markup of the priced products (`_recalcular_markups_guardados`); None when nothing
    changed. COMMITS: one transaction per chunk of `tamano_lote` products, so rows are
    locked a chunk at a time (a user edit waits a moment, never the whole pass); the signature is saved only after the
    last chunk, so a failed pass keeps the chunks done and the next pass retries (unchanged prices are not rewritten).
    If an input changes again mid-pass, the stored signature is the one read at the start and the next pass redoes it."""
    firma = firma_global(db)
    if firma == firma_aplicada(db):
        return None
    ids = [
        item_id
        for (item_id,) in db.query(ProductoPricing.item_id)
        .filter(
            ProductoPricing.participa_web_transferencia.is_(True),
            ProductoPricing.web_transf_sigue_clasica.is_(True),
        )
        .order_by(ProductoPricing.item_id)
        .all()
    ]
    total = Resumen(lote_id=str(uuid.uuid4()))
    for inicio in range(0, len(ids), tamano_lote):
        _limitar_espera(db)
        parte = recalcular_precios_web(db, ids[inicio : inicio + tamano_lote], MOTIVO_TC, lote_id=total.lote_id)
        db.commit()
        total.cambiados.extend(parte.cambiados)
        total.sin_cambio += parte.sin_cambio
        total.omitidos.extend(parte.omitidos)
    _recalcular_markups_guardados(db, tamano_lote)
    guardar_firma(db, firma)
    db.commit()
    return total


def _limitar_espera(db: Session) -> None:
    """A row held by a long request fails this chunk (retried next pass) instead of stalling the worker."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SET LOCAL lock_timeout = '30s'"))


def _recalcular_markups_guardados(db: Session, tamano_lote: int) -> None:
    """The dollar pass's second half (owner: "si se recalculaba el dólar se tienen que recalcular las métricas"):
    every stored markup follows today's dollar, as the Productos screen computes them live.

    It takes every priced product, not only those whose ERP currency reads "USD": the cost is the one `lote`
    resolves (costo SI currency, combo components, a currency spelled "usd "), so any of them can move with the
    dollar; the recompute is idempotent, so the others keep their figures. Same chunks, lock order, lock timeout and
    commit per chunk as the web prices; one `ContextoPricing` for the whole pass. Writes no price
    (`recalcular_markups_guardados`) and never clears a markup it cannot compute (unknown cost or no commission
    keeps the stored figure)."""
    from app.services.recalcular_markups_service import MARKUPS_GUARDADOS, recalcular_markups_guardados

    precios = dict.fromkeys(precio for precio, _ in MARKUPS_GUARDADOS)
    ids = [
        item_id
        for (item_id,) in db.query(ProductoPricing.item_id)
        .join(ProductoERP, ProductoERP.item_id == ProductoPricing.item_id)
        .filter(or_(*[getattr(ProductoPricing, precio).isnot(None) for precio in precios]))
        .order_by(ProductoPricing.item_id)
        .all()
    ]
    if not ids:
        return
    contexto = ContextoPricing(db)
    omitidos = 0
    for inicio in range(0, len(ids), tamano_lote):
        _limitar_espera(db)
        parte = ids[inicio : inicio + tamano_lote]
        bloquear_filas(db, parte)
        omitidos += len({item_id for item_id, _, _ in recalcular_markups_guardados(db, parte, contexto=contexto)})
        db.commit()
    logger.info(
        "web transferencia: dollar pass recomputed the stored markups of %s products (%s with skipped markups)",
        len(ids),
        omitidos,
    )


def notificar(db: Session) -> None:
    """Wake the worker (`web_transf.recalc`) on commit; a no-op off Postgres (tests on SQLite)."""
    if db.get_bind().dialect.name != "postgresql":
        return
    db.execute(text("SELECT pg_notify(:canal, '')"), {"canal": CANAL})
