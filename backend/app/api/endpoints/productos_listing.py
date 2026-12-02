import re
from functools import partial

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from sqlalchemy import or_, func, and_, select, tuple_
from sqlalchemy import false as sa_false
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.sql.selectable import Subquery
from typing import Annotated, Optional
from app.core.database import get_db
from app.models.equipo import Equipo
from app.models.producto import ProductoERP, ProductoPricing
from app.models.publicacion_ml import PublicacionML
from app.models.usuario import Usuario
from datetime import UTC, date
from app.api.deps import get_current_user, require_algun_permiso
from app.api.endpoints.pricing import PERMISOS_EDITAR_PRODUCTOS_O_TIENDA
from app.services.envio_real_service import resolver_costos_envio_batch
from app.services.productos_sell_in_out import MarkupCompanions, parse_contextos_query, resolver_sell_in_out_batch
from app.services.costo_si import columna as costo_si_columna, lote as costo_si_lote
from app.services.tienda_web_transf import markup_web_vivo_sql, unir_costos_si
from app.services.tienda_sell_in_out import (
    CLAVE_GREMIO,
    CLAVE_SUGERIDO,
    CLAVE_WEB_TRANSF,
    PrecioTienda,
    limpio_lista,
    resolver_tienda_batches,
    sell_in_out_tienda,
)
from app.services.costo_ppp_service import (
    resolver_ppp_batch,
    PppMarkups,
    PPP_KEY_MEJOR_OFERTA,
    PPP_KEY_REBATE,
    PPP_KEY_CLASICA,
    PPP_KEY_PVP_CLASICA,
    ppp_key_cuota_clasica,
    ppp_key_pvp_cuota,
)
from app.services.ml_promotions_service import (
    KNOWN_PROMOTION_TYPES,
    fetch_mlas_by_promo_name,
    fetch_mlas_with_active_promo_type,
    fetch_mlas_with_candidate_only,
    fetch_mlas_with_candidate_only_for_types,
    fetch_mlas_with_started,
)
from app.services.ml_pxq_tiers_read_service import (
    fetch_mlas_with_pxq_tiers,
    fetch_pxq_tiers_by_mla,
    resumen_por_producto,
)
from app.services.promo_filter_resolver import PromoResolverFns, select_promo_resolver
from app.services.pricing_columns import (
    CUOTAS_BY_PRICELIST,
    PRICELIST_IDS_CLASICA_Y_CUOTAS,
    PVP_PRICELIST_TO_CAMPO,
    PVP_TO_WEB_PRICELIST,
    ml_cuota_prices,
)
from app.services.pricing_context import PricingContext, build_pricing_context, resolve_envio
from app.services.productos_pricing_view import (
    PORCENTAJE_REBATE_DEFAULT,
    MejorOferta,
    Rebate,
    calcular_mejor_oferta,
    calcular_rebate,
    cargar_ofertas_vigentes,
    mejor_oferta_out_of_cards,
)
from app.services.pvp_precios_ml import fetch_pvp_precios_ml, pvp_precios_mostrados
import logging

from app.api.endpoints.productos_shared import (  # noqa: F401
    ProductoResponse,
    ProductoListResponse,
    ProductoTiendaResponse,
    ProductoTiendaListResponse,
    computar_precio_sugerido,
    batch_colores,
    color_slot,
    filtro_colores,
    join_color_layer,
    resolver_layer_activo,
    get_global_equipo_id,
    parsear_tiendas_oficiales_mla,
    build_filtro_tiendas_oficiales_mla,
)

logger = logging.getLogger(__name__)

router = APIRouter()


def _resolve_and_fold_mlas(
    query,
    db: Session,
    resolver,
    log_context: str,
    detail: str = "Filtro de promociones no disponible temporalmente",
):
    """Resolves a set of MLAs (cross-DB, mlwebhook) via `resolver` and folds
    it into `query` against PublicacionML/ProductoERP.

    Collapses the repeated try/except->503 + empty-set->sa_false() + fold
    shape shared by promo_tipos, promo:, con_promo_aplicada and
    con_promo_sin_aplicar (I5) so the empty-set fail-closed guard can't be
    forgotten at a new call site.

    Args:
        query: the SQLAlchemy query to filter.
        db: session used to build the local PublicacionML fold subquery.
        resolver: zero-arg callable returning Set[str] of mla (may raise).
        log_context: short label used in the warning log on failure.
        detail: user-facing 503 message. Defaults to the promo wording the
            original four call sites shipped with; a caller filtering on
            something else MUST pass its own, or it tells the user a feature
            they never touched is down.

    Returns:
        The filtered query.

    Raises:
        HTTPException: 503 if `resolver()` raises (mlwebhook unavailable).
    """
    try:
        mlas = resolver()
    except (RuntimeError, SQLAlchemyError) as exc:
        # Scope to what the resolvers document raising (RuntimeError when
        # ML_WEBHOOK_DB_URL is unset; SQLAlchemyError on a DB/connection fault)
        # so a programming error (TypeError/AttributeError) surfaces as a 500,
        # not a misleading "webhook unavailable" 503.
        logger.warning("%s no disponible: %s", log_context, exc)
        raise HTTPException(status_code=503, detail=detail) from exc

    if not mlas:
        # EMPTY-SET GUARD: resolver found zero matching MLAs => zero
        # products, NOT "skip the filter" (would leak the full catalog).
        return query.filter(sa_false())

    items_subquery = db.query(PublicacionML.item_id).filter(PublicacionML.mla.in_(mlas)).distinct().scalar_subquery()
    return query.filter(ProductoERP.item_id.in_(items_subquery))


MAX_LISTING_ITEM_IDS = 500


def parse_listing_item_ids(value: Optional[str]) -> Optional[list[int]]:
    """`item_ids` of `GET /productos`: a csv of product ids, or None (no filter).

    Another screen (Publicaciones ML) asks the listing for the products of the page it shows, so their prices and
    markups are exactly Productos'. Anything but a non-empty list of at most MAX_LISTING_ITEM_IDS ids is a 422.
    """
    if value is None:
        return None
    parts = [part.strip() for part in value.split(",")]
    # ASCII digits only: str.isdigit() also takes '²' (int() then raises) and other scripts' digits.
    if any(not (part.isascii() and part.isdigit()) for part in parts):
        raise HTTPException(status_code=422, detail="item_ids inválido: debe ser una lista de ids separados por coma")
    if len(parts) > MAX_LISTING_ITEM_IDS:
        raise HTTPException(status_code=422, detail=f"item_ids: como máximo {MAX_LISTING_ITEM_IDS} ids")
    return [int(part) for part in parts]


def construir_orden_precios_derivados(
    varios_porcentaje: float, tipo_cambio_usd: Optional[float], costos: Optional[Subquery] = None
):
    """Build the LEFT JOIN plan and the ORDER BY expressions that reproduce, in
    SQL, the `precio_gremio_sin_iva` / `precio_sugerido_sin_iva` values that
    `listar_productos_tienda` computes per row in Python.

    Both columns render `*_sin_iva` as their primary value (see
    `frontend/src/pages/Tienda.jsx`), so IVA — the only genuinely per-row
    factor of the `_con_iva` variants — never enters the sort key.

    Every input is a plain DB column, a REQUEST-LEVEL SCALAR or the cost:

    - `varios_porcentaje` comes from `obtener_constantes_pricing(db)`: one row
      for the whole request, identical for every product.
    - `tipo_cambio_usd` comes from `obtener_tipo_cambio_actual(db, "USD")`:
      also one scalar for the whole request, bound as a literal.
    - the cost is costo SI in pesos (owner L20), the reader's own SQL
      (`costo_si_columna.costos_ars_conjunto`, one set-based read joined on
      item_id): the same number `lote.actuales` gives the Python path, so they
      cannot disagree.

    Therefore no step needs Python: the whole thing is expressible over the
    already-filtered query, and the endpoint can keep paginating in SQL
    instead of materialising the catalog like `orden_requiere_calculo` does in
    `listar_productos`.

    ── Row-multiplication safety (the real risk of this change) ─────────────
    An ORDER BY that silently duplicates or drops rows is far worse than a
    missing sort, so every join target below is provably at most ONE row per
    join key:

    1. `markups_tienda_producto` — `ix_markups_tienda_producto_item_id` is
       UNIQUE on `item_id` (migration 20251215_101438). Filtering by `activo`
       can only shrink that.
    2. `precio_gremio_override` — `item_id` is declared UNIQUE on the model.
    3. the brand subquery — built with GROUP BY, so it is unique on `marca`
       by construction, then joined back to `markups_tienda_brand` on its
       PRIMARY KEY.
    4. the costo SI subquery — one row per DISTINCT `item_id` of
       `productos_erp` (`lote.sql_actual_conjunto`; combos aggregated per
       combo).

    ── Tie-break, and why it matches the Python path exactly ───────────────
    `markups_tienda_brand` is unique on (comp_id, brand_id), NOT on brand_id
    alone, and `tb_brand`'s PK is (comp_id, brand_id) so the same
    `brand_desc` can map to several `brand_id`s. The Python path resolves
    both collisions with a dict comprehension, i.e. "last row wins". The
    prefetch queries in `listar_productos_tienda` are ordered so that "last"
    means "greatest id", which is exactly what the MAX() picks below
    reproduce. Keep the two in sync: if one side's tie-break changes, the
    displayed value and the sort key drift apart on collision.

    `markup_sugerido` is picked independently of `markup_porcentaje` because
    the Python path builds two separate dicts, and the sugerido one skips
    NULL values — so a brand can legitimately take `markup_porcentaje` from
    one row and `markup_sugerido` from another.

    Args:
        varios_porcentaje: Operating-cost percentage for this request (e.g. 6.5).
        tipo_cambio_usd: USD→ARS rate for this request (the one the page's
            `lote.actuales` read uses), or None: then the reader's latest rate,
            and a USD cost without any rate has no pesos (NULL, no price).
        costos: the costo SI subquery when the caller already joined it
            (`tienda_web_transf.unir_costos_si`, shared with the Web Transf.
            sort and filter): it is reused, never joined twice.

    Returns:
        Tuple `(joins, expresiones)` where `joins` is a list of
        `(target, onclause)` pairs to feed to `query.outerjoin(...)` and
        `expresiones` maps the frontend sort key to its SQL expression.
    """
    from sqlalchemy import case
    from sqlalchemy.orm import aliased

    from app.models.markup_tienda import MarkupTiendaBrand, MarkupTiendaProducto
    from app.models.precio_gremio_override import PrecioGremioOverride
    from app.models.tb_brand import TBBrand

    # brand_desc → a single brand_id (greatest wins, see docstring).
    marca_a_brand = (
        select(
            TBBrand.brand_desc.label("brand_desc"),
            func.max(TBBrand.brand_id).label("brand_id"),
        )
        .group_by(TBBrand.brand_desc)
        .subquery()
    )

    # brand_id → the active markup row that wins `markup_porcentaje`.
    pick_markup = (
        select(
            MarkupTiendaBrand.brand_id.label("brand_id"),
            func.max(MarkupTiendaBrand.id).label("markup_id"),
        )
        .where(MarkupTiendaBrand.activo.is_(True))
        .group_by(MarkupTiendaBrand.brand_id)
        .subquery()
    )

    # brand_id → the active markup row that wins `markup_sugerido`. NULLs are
    # excluded here exactly like `markups_sugerido_marca_dict` excludes them.
    pick_sugerido = (
        select(
            MarkupTiendaBrand.brand_id.label("brand_id"),
            func.max(MarkupTiendaBrand.id).label("markup_id"),
        )
        .where(MarkupTiendaBrand.activo.is_(True), MarkupTiendaBrand.markup_sugerido.isnot(None))
        .group_by(MarkupTiendaBrand.brand_id)
        .subquery()
    )

    mb_markup = aliased(MarkupTiendaBrand)
    mb_sugerido = aliased(MarkupTiendaBrand)
    marca_markups = (
        select(
            marca_a_brand.c.brand_desc.label("marca"),
            mb_markup.markup_porcentaje.label("markup_porcentaje"),
            mb_sugerido.markup_sugerido.label("markup_sugerido"),
        )
        .select_from(marca_a_brand)
        .outerjoin(pick_markup, pick_markup.c.brand_id == marca_a_brand.c.brand_id)
        .outerjoin(mb_markup, mb_markup.id == pick_markup.c.markup_id)
        .outerjoin(pick_sugerido, pick_sugerido.c.brand_id == marca_a_brand.c.brand_id)
        .outerjoin(mb_sugerido, mb_sugerido.id == pick_sugerido.c.markup_id)
        .subquery()
    )

    markup_producto = aliased(MarkupTiendaProducto)
    override_gremio = aliased(PrecioGremioOverride)

    joins = [
        (markup_producto, and_(markup_producto.item_id == ProductoERP.item_id, markup_producto.activo.is_(True))),
        (override_gremio, override_gremio.item_id == ProductoERP.item_id),
        (marca_markups, marca_markups.c.marca == ProductoERP.marca),
    ]

    # The price base: costo SI in pesos at the request's rate (owner L20), the very number `lote.actuales` gives the
    # Python path; NULL when unknown, so the row has no price and sorts like one without it (§7). One set-based read
    # of the reader joined on item_id (at most one row per item_id), not a correlated subquery per row and per use.
    if costos is None:
        costos = costo_si_columna.costos_ars_conjunto(tipo_cambio_usd)
        joins.append((costos, costos.c.item_id == ProductoERP.item_id))
    costo_ars = costos.c.costo_si_ars

    factor_varios = 1.0 + varios_porcentaje / 100.0

    # Gremio: product markup overrides brand markup. `markup_porcentaje` is
    # NOT NULL in both tables, so "the Python dict has this key" and "the
    # COALESCE argument is not NULL" are the same condition.
    markup_gremio = func.coalesce(markup_producto.markup_porcentaje, marca_markups.c.markup_porcentaje)
    gremio_calculado = case(
        (
            and_(markup_gremio.isnot(None), costo_ars > 0),
            costo_ars * factor_varios * (1.0 + markup_gremio / 100.0),
        )
    )
    # A manual override wins outright, cost and markup irrelevant. The column
    # is NOT NULL, so COALESCE is exactly "an override row exists".
    expr_gremio = func.coalesce(override_gremio.precio_gremio_sin_iva_manual, gremio_calculado)

    # Sugerido: `computar_precio_sugerido` returns None unless markup_clasica
    # is set AND costo_ars > 0; the extra sugerido markup defaults to 0.
    markup_sugerido = func.coalesce(markup_producto.markup_sugerido, marca_markups.c.markup_sugerido, 0.0)
    expr_sugerido = case(
        (
            and_(ProductoPricing.markup_calculado.isnot(None), costo_ars > 0),
            costo_ars * factor_varios * (1.0 + (ProductoPricing.markup_calculado + markup_sugerido) / 100.0),
        )
    )

    return joins, {"precio_gremio": expr_gremio, "precio_sugerido": expr_sugerido}


@router.get("/productos", response_model=ProductoListResponse)
def listar_productos(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=10000),
    search: Optional[str] = None,
    categoria: Optional[str] = None,
    marcas: Optional[str] = None,
    subcategorias: Optional[str] = None,
    con_stock: Optional[bool] = None,
    con_precio: Optional[bool] = None,
    orden_campos: Optional[str] = None,
    orden_direcciones: Optional[str] = None,
    audit_usuarios: Optional[str] = None,
    audit_tipos_accion: Optional[str] = None,
    audit_fecha_desde: Optional[str] = None,
    audit_fecha_hasta: Optional[str] = None,
    con_rebate: Optional[bool] = None,
    con_oferta: Optional[bool] = None,
    con_web_transf: Optional[bool] = None,
    tn_con_descuento: Optional[bool] = None,
    tn_sin_descuento: Optional[bool] = None,
    tn_no_publicado: Optional[bool] = None,
    markup_clasica_positivo: Optional[bool] = None,
    markup_rebate_positivo: Optional[bool] = None,
    markup_oferta_positivo: Optional[bool] = None,
    markup_web_transf_positivo: Optional[bool] = None,
    out_of_cards: Optional[bool] = None,
    colores: Optional[str] = None,
    pms: Optional[str] = None,
    con_mla: Optional[bool] = None,
    estado_mla: Optional[str] = None,
    nuevos_ultimos_7_dias: Optional[bool] = None,
    tienda_oficial: Optional[str] = None,
    # Annotated so a direct call (tests call the function) still defaults to None, not to the Query marker.
    markup_contextos: Annotated[
        Optional[str],
        Query(description="CSV of sell-in/out companion contexts: ml:<store_id>, fuera, tn. Omit/todas = global."),
    ] = None,
    promo_tipos: Optional[str] = None,
    promo_estado: Optional[str] = None,
    con_promo_aplicada: Optional[bool] = None,
    con_promo_sin_aplicar: Optional[bool] = None,
    con_pxq: Optional[bool] = None,
    equipo_id: Optional[int] = None,
    # Annotated so a direct call (tests call the function) still defaults to None, not to the Query marker.
    item_ids: Annotated[
        Optional[str],
        Query(description=f"csv of product item_ids (at most {MAX_LISTING_ITEM_IDS}): only those products"),
    ] = None,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    only_item_ids = parse_listing_item_ids(item_ids)
    if promo_estado is not None and promo_estado not in ("disponible", "aplicada", "sin_aplicar"):
        raise HTTPException(
            status_code=422,
            detail="promo_estado inválido: debe ser 'disponible', 'aplicada' o 'sin_aplicar'",
        )

    global_layer_id = get_global_equipo_id(db)
    layer_activo = resolver_layer_activo(equipo_id, current_user, db, global_layer_id)

    query = db.query(ProductoERP, ProductoPricing).outerjoin(
        ProductoPricing, ProductoERP.item_id == ProductoPricing.item_id
    )
    # Joined unconditionally rather than only when a `colores` filter is present:
    # `filtro_colores` (below) consumes this join, and gating it on filter presence
    # isn't worth the branch. The active-layer color and `color_hint_global` come
    # from `batch_colores` (further down), not from this join.
    query = join_color_layer(query, layer_activo)
    if only_item_ids is not None:
        query = query.filter(ProductoERP.item_id.in_(only_item_ids))

    # EXCLUIR PRODUCTOS BANEADOS
    from app.models.producto_banlist import ProductoBanlist

    # Obtener productos baneados por item_id
    productos_baneados_item_ids = (
        db.query(ProductoBanlist.item_id)
        .filter(ProductoBanlist.activo == True, ProductoBanlist.item_id.isnot(None))
        .all()
    )

    # Obtener productos baneados por EAN
    productos_baneados_eans = (
        db.query(ProductoBanlist.ean).filter(ProductoBanlist.activo == True, ProductoBanlist.ean.isnot(None)).all()
    )

    # Aplicar filtros de exclusión
    filtros_ban = []

    if productos_baneados_item_ids:
        banned_ids = [pid[0] for pid in productos_baneados_item_ids]
        filtros_ban.append(ProductoERP.item_id.in_(banned_ids))

    if productos_baneados_eans:
        banned_eans = [ean[0] for ean in productos_baneados_eans]
        # Solo excluir por EAN si el EAN coincide Y no está vacío/null
        filtros_ban.append(and_(ProductoERP.ean.in_(banned_eans), ProductoERP.ean.isnot(None), ProductoERP.ean != ""))

    if filtros_ban:
        query = query.filter(~or_(*filtros_ban))

    # FILTRADO POR AUDITORÍA
    if audit_usuarios or audit_tipos_accion or audit_fecha_desde or audit_fecha_hasta:
        from app.models.auditoria import Auditoria
        from datetime import datetime
        from sqlalchemy.sql import exists

        # Construir filtros de auditoría base
        filtros_audit = [Auditoria.item_id.isnot(None)]

        if audit_usuarios:
            usuarios_ids = [int(u) for u in audit_usuarios.split(",")]
            filtros_audit.append(Auditoria.usuario_id.in_(usuarios_ids))

        if audit_tipos_accion:
            tipos_list = audit_tipos_accion.split(",")
            filtros_audit.append(Auditoria.tipo_accion.in_(tipos_list))

        fecha_desde_dt = None
        if audit_fecha_desde:
            try:
                # Intentar con segundos
                fecha_desde_dt = datetime.strptime(audit_fecha_desde, "%Y-%m-%d %H:%M:%S")
            except ValueError:
                try:
                    # Intentar sin segundos (formato datetime-local de HTML5)
                    fecha_desde_dt = datetime.strptime(audit_fecha_desde, "%Y-%m-%d %H:%M")
                except ValueError:
                    try:
                        # Intentar solo fecha (poner hora en 00:00:00)
                        fecha_desde_dt = datetime.strptime(audit_fecha_desde, "%Y-%m-%d")
                    except ValueError:
                        # Si falla todo, usar fecha de hoy
                        from datetime import date

                        fecha_desde_dt = datetime.combine(date.today(), datetime.min.time())

            # Convertir de hora local (ART = UTC-3) a UTC sumando 3 horas
            from datetime import timedelta

            fecha_desde_dt = fecha_desde_dt + timedelta(hours=3)

            filtros_audit.append(Auditoria.fecha >= fecha_desde_dt)

        fecha_hasta_dt = None
        if audit_fecha_hasta:
            try:
                # Intentar con segundos
                fecha_hasta_dt = datetime.strptime(audit_fecha_hasta, "%Y-%m-%d %H:%M:%S")
            except ValueError:
                try:
                    # Intentar sin segundos (formato datetime-local de HTML5)
                    fecha_hasta_dt = datetime.strptime(audit_fecha_hasta, "%Y-%m-%d %H:%M")
                except ValueError:
                    try:
                        # Solo fecha: poner hora al final del día
                        fecha_hasta_dt = datetime.strptime(audit_fecha_hasta, "%Y-%m-%d")
                        fecha_hasta_dt = fecha_hasta_dt.replace(hour=23, minute=59, second=59)
                    except ValueError:
                        from datetime import date

                        fecha_hasta_dt = datetime.combine(date.today(), datetime.max.time())

            # Convertir de hora local (ART = UTC-3) a UTC sumando 3 horas
            from datetime import timedelta

            fecha_hasta_dt = fecha_hasta_dt + timedelta(hours=3)

            filtros_audit.append(Auditoria.fecha <= fecha_hasta_dt)

        # Obtener productos que tienen auditorías cumpliendo los criterios
        audit_query = db.query(Auditoria.item_id).filter(and_(*filtros_audit))
        audit_item_ids = [item_id for (item_id,) in audit_query.distinct().all()]

        if audit_item_ids:
            query = query.filter(ProductoERP.item_id.in_(audit_item_ids))
        else:
            return ProductoListResponse(total=0, page=page, page_size=page_size, productos=[])

    mla_search_value: Optional[str] = None
    promo_search_value: Optional[str] = None

    if search:
        # Parsear operadores de búsqueda
        search_filter = None
        logger.debug(f"Búsqueda recibida: '{search}'")

        # Autodetectar MLA pegado sin operador (ej: "MLA123456789"), máxima
        # precedencia porque no tiene ":" y de lo contrario caería en
        # búsqueda de texto normal (feature productos-search-mla-promo-operators).
        if re.match(r"^MLA\d+$", search.strip(), re.IGNORECASE):
            mla_search_value = search.strip().upper()

        # Detectar búsquedas literales: campo:valor
        elif ":" in search and not search.startswith("*") and not search.endswith("*"):
            parts = search.split(":", 1)
            if len(parts) == 2:
                field, value = parts[0].strip().lower(), parts[1].strip()

                if field == "ean":
                    # EAN no está disponible en ProductoERP, buscar por código
                    logger.debug(f"Buscando EAN '{value}' en campo código")
                    search_filter = and_(
                        ProductoERP.codigo.isnot(None),
                        ProductoERP.codigo != "",
                        func.upper(ProductoERP.codigo) == value.upper(),
                    )
                elif field == "codigo":
                    # Búsqueda exacta por código (case insensitive)
                    search_filter = and_(
                        ProductoERP.codigo.isnot(None),
                        ProductoERP.codigo != "",
                        func.upper(ProductoERP.codigo) == value.upper(),
                    )
                elif field == "marca":
                    # Búsqueda exacta por marca (case insensitive)
                    search_filter = and_(
                        ProductoERP.marca.isnot(None),
                        ProductoERP.marca != "",
                        func.upper(ProductoERP.marca) == value.upper(),
                    )
                elif field == "desc" or field == "descripcion":
                    # Búsqueda por descripción (contiene)
                    value_normalized = value.replace("-", "").replace(" ", "").upper()
                    search_filter = and_(
                        ProductoERP.descripcion.isnot(None),
                        func.replace(func.replace(func.upper(ProductoERP.descripcion), "-", ""), " ", "").like(
                            f"%{value_normalized}%"
                        ),
                    )
                elif field == "mla":
                    # Operador explícito mla: (feature productos-search-mla-promo-operators).
                    # Extracción pura, el fold local ocurre más abajo.
                    mla_search_value = value.strip().upper()
                elif field == "promo":
                    # Operador explícito promo: (feature productos-search-mla-promo-operators).
                    # Extracción pura, SIN I/O: el resolve cross-DB (tipo vs
                    # nombre) ocurre en un bloque separado más abajo, junto
                    # al filtro promo_tipos existente.
                    promo_search_value = value.strip()
                else:
                    # Si el campo no es reconocido, hacer búsqueda normal con el texto completo
                    search_normalized = search.replace("-", "").replace(" ", "").upper()
                    search_filter = or_(
                        func.replace(func.replace(func.upper(ProductoERP.descripcion), "-", ""), " ", "").like(
                            f"%{search_normalized}%"
                        ),
                        func.replace(func.replace(func.upper(ProductoERP.marca), "-", ""), " ", "").like(
                            f"%{search_normalized}%"
                        ),
                        func.replace(func.upper(ProductoERP.codigo), "-", "").like(f"%{search_normalized}%"),
                    )

        # Detectar wildcards: *valor (termina en) o valor* (comienza con)
        elif search.startswith("*") and not search.endswith("*"):
            # Termina en
            value = search[1:].upper()
            logger.debug(f"Filtrando por TERMINA EN: '{value}'")
            search_filter = or_(
                and_(ProductoERP.descripcion.isnot(None), func.upper(ProductoERP.descripcion).like(f"%{value}")),
                and_(ProductoERP.marca.isnot(None), func.upper(ProductoERP.marca).like(f"%{value}")),
                and_(ProductoERP.codigo.isnot(None), func.upper(ProductoERP.codigo).like(f"%{value}")),
            )
        elif search.endswith("*") and not search.startswith("*"):
            # Comienza con
            value = search[:-1].upper()
            search_filter = or_(
                and_(ProductoERP.descripcion.isnot(None), func.upper(ProductoERP.descripcion).like(f"{value}%")),
                and_(ProductoERP.marca.isnot(None), func.upper(ProductoERP.marca).like(f"{value}%")),
                and_(ProductoERP.codigo.isnot(None), func.upper(ProductoERP.codigo).like(f"{value}%")),
            )
        else:
            # Búsqueda normal (contiene)
            search_normalized = search.replace("-", "").replace(" ", "").upper()
            search_filter = or_(
                func.replace(func.replace(func.upper(ProductoERP.descripcion), "-", ""), " ", "").like(
                    f"%{search_normalized}%"
                ),
                func.replace(func.replace(func.upper(ProductoERP.marca), "-", ""), " ", "").like(
                    f"%{search_normalized}%"
                ),
                func.replace(func.upper(ProductoERP.codigo), "-", "").like(f"%{search_normalized}%"),
            )

        # Aplicar filtro de búsqueda
        if search_filter is not None:
            logger.debug("Aplicando filtro de búsqueda")
            query = query.filter(search_filter)
        elif mla_search_value is None and promo_search_value is None:
            # Only a genuine no-op (search text matched no operator/branch) warns.
            # A pure `mla:`/`promo:` search sets no search_filter but IS applied
            # via its own fold/resolve block below, so it must not warn.
            logger.warning("⚠️ search_filter quedó en None! No se aplicó ningún filtro")

        # Fold local de mla: (feature productos-search-mla-promo-operators):
        # join same-DB via PublicacionML.mla, ZERO cross-DB I/O, nunca 503 por
        # caída del webhook. Un MLA desconocido produce IN(<vacío>) -> cero
        # resultados de forma natural (sin necesitar sa_false() explícito).
        # `mla_search_value is not None` (vs truthy) distingue "operador mla:
        # ausente" de "operador mla: presente con valor vacío" (B1): este
        # último debe fallar CERRADO (sa_false), nunca devolver el catálogo
        # completo silenciosamente.
        if mla_search_value is not None:
            if not mla_search_value:
                query = query.filter(sa_false())
            else:
                mla_item_ids_subquery = (
                    db.query(PublicacionML.item_id)
                    .filter(PublicacionML.mla == mla_search_value)
                    .distinct()
                    .scalar_subquery()
                )
                query = query.filter(ProductoERP.item_id.in_(mla_item_ids_subquery))

    if categoria:
        query = query.filter(ProductoERP.categoria == categoria)

    if subcategorias:
        subcat_list = [int(s.strip()) for s in subcategorias.split(",")]
        query = query.filter(ProductoERP.subcategoria_id.in_(subcat_list))

    if marcas:
        marcas_list = [m.strip().upper() for m in marcas.split(",")]
        query = query.filter(func.upper(ProductoERP.marca).in_(marcas_list))

    # Filtro por PMs (Product Managers) - filtra por pares (marca, categoria)
    if pms:
        from app.models.marca_pm import MarcaPM

        pm_ids = [int(pm.strip()) for pm in pms.split(",")]

        # Obtener pares marca-categoría asignados a esos PMs
        pares_pm = db.query(MarcaPM.marca, MarcaPM.categoria).filter(MarcaPM.usuario_id.in_(pm_ids)).all()

        if pares_pm:
            pares_upper = [(m.upper(), c.upper()) for m, c in pares_pm]
            query = query.filter(
                tuple_(func.upper(ProductoERP.marca), func.upper(ProductoERP.categoria)).in_(pares_upper)
            )
        else:
            # Si no hay marcas asignadas, retornar vacío
            return ProductoListResponse(total=0, page=page, page_size=page_size, productos=[])

    if con_stock is not None:
        query = query.filter(ProductoERP.stock > 0 if con_stock else ProductoERP.stock == 0)

    if con_precio is not None:
        if con_precio:
            query = query.filter(ProductoPricing.precio_lista_ml.isnot(None))
        else:
            query = query.filter(ProductoPricing.precio_lista_ml.is_(None))

    # Filtros de valores específicos
    if con_rebate is not None:
        if con_rebate:
            query = query.filter(ProductoPricing.participa_rebate == True)
        else:
            query = query.filter(
                or_(ProductoPricing.participa_rebate == False, ProductoPricing.participa_rebate.is_(None))
            )

    if con_web_transf is not None:
        if con_web_transf:
            query = query.filter(ProductoPricing.participa_web_transferencia == True)
        else:
            query = query.filter(
                or_(
                    ProductoPricing.participa_web_transferencia == False,
                    ProductoPricing.participa_web_transferencia.is_(None),
                )
            )

    # Filtros de Tienda Nube
    if tn_con_descuento or tn_sin_descuento or tn_no_publicado:
        from app.models.tienda_nube_producto import TiendaNubeProducto

        if tn_con_descuento:
            # Productos que tienen promotional_price (con descuento)
            query = query.join(
                TiendaNubeProducto,
                and_(
                    ProductoERP.item_id == TiendaNubeProducto.item_id,
                    TiendaNubeProducto.activo == True,
                    TiendaNubeProducto.promotional_price.isnot(None),
                    TiendaNubeProducto.promotional_price > 0,
                ),
            )
        elif tn_sin_descuento:
            # Productos publicados pero sin promotional_price
            query = query.join(
                TiendaNubeProducto,
                and_(
                    ProductoERP.item_id == TiendaNubeProducto.item_id,
                    TiendaNubeProducto.activo == True,
                    or_(TiendaNubeProducto.promotional_price.is_(None), TiendaNubeProducto.promotional_price == 0),
                ),
            )
        elif tn_no_publicado:
            # Productos con stock pero NO en Tienda Nube
            from sqlalchemy.sql import exists

            subquery = exists().where(
                and_(TiendaNubeProducto.item_id == ProductoERP.item_id, TiendaNubeProducto.activo == True)
            )
            query = query.filter(and_(ProductoERP.stock > 0, ~subquery))

    # Filtros de markup
    if markup_clasica_positivo is not None:
        if markup_clasica_positivo:
            query = query.filter(ProductoPricing.markup_calculado > 0)
        else:
            query = query.filter(ProductoPricing.markup_calculado < 0)

    if markup_rebate_positivo is not None:
        if markup_rebate_positivo:
            query = query.filter(ProductoPricing.markup_rebate > 0)
        else:
            query = query.filter(ProductoPricing.markup_rebate < 0)

    if markup_oferta_positivo is not None:
        if markup_oferta_positivo:
            query = query.filter(ProductoPricing.markup_oferta > 0)
        else:
            query = query.filter(ProductoPricing.markup_oferta < 0)

    if markup_web_transf_positivo is not None:
        if markup_web_transf_positivo:
            query = query.filter(ProductoPricing.markup_web_real > 0)
        else:
            query = query.filter(ProductoPricing.markup_web_real < 0)

    if out_of_cards is not None:
        if out_of_cards:
            query = query.filter(ProductoPricing.out_of_cards == True)
        else:
            query = query.filter(or_(ProductoPricing.out_of_cards == False, ProductoPricing.out_of_cards.is_(None)))

    # Filtro de oferta (ofertas vigentes en MercadoLibre)
    if con_oferta is not None:
        from app.models.oferta_ml import OfertaML
        from datetime import date

        hoy_date = date.today()

        items_con_oferta_vigente_subquery = (
            db.query(PublicacionML.item_id)
            .join(OfertaML, PublicacionML.mla == OfertaML.mla)
            .filter(OfertaML.fecha_desde <= hoy_date, OfertaML.fecha_hasta >= hoy_date, OfertaML.pvp_seller.isnot(None))
            .distinct()
            .scalar_subquery()
        )

        if con_oferta:
            query = query.filter(ProductoERP.item_id.in_(items_con_oferta_vigente_subquery))
        else:
            query = query.filter(~ProductoERP.item_id.in_(items_con_oferta_vigente_subquery))

    # Filtro unificado de promociones (list-level fold, cross-DB: mlwebhook ->
    # pricing). UNA sola llamada a select_promo_resolver + _resolve_and_fold_mlas
    # por request (spec: "Unified promo filter control resolves to exactly one
    # MLA-set fold" / design D2): reemplaza los antiguos bloques if
    # independientes de promo_tipos, con_promo_aplicada y con_promo_sin_aplicar,
    # que permitían que un producto matcheara "tipo" en una MLA y "estado" en
    # OTRA MLA del mismo producto (regression fix, ver
    # TestConPromoAplicadaAndSinAplicarTogether). Cuando `promo_tipos` está
    # presente, los params legacy con_promo_aplicada/con_promo_sin_aplicar se
    # IGNORAN por completo (D2): sólo sobreviven como fallback type-agnostic
    # cuando NO hay `promo_tipos`.
    tipos_list = [t.strip() for t in promo_tipos.split(",") if t.strip()] if promo_tipos else []
    resolver_entry = select_promo_resolver(
        PromoResolverFns(
            active_promo_type=fetch_mlas_with_active_promo_type,
            started=fetch_mlas_with_started,
            candidate_only=fetch_mlas_with_candidate_only,
            candidate_only_for_types=fetch_mlas_with_candidate_only_for_types,
        ),
        tipos_list or None,
        promo_estado,
        con_promo_aplicada,
        con_promo_sin_aplicar,
    )
    if resolver_entry:
        resolver, log_context = resolver_entry
        query = _resolve_and_fold_mlas(query, db, resolver, log_context)

    # Filtro "con precios mayoristas" (PxQ) — cross-DB: mlwebhook -> pricing.
    # Convive por AND natural con los demás filtros (marca, stock, promos):
    # aplica su propio .filter() y NUNCA reemplaza a otro. Sólo `True` acota;
    # `None` (filtro ausente) y `False` (chip apagado) son no-ops — este filtro
    # es un toggle de presencia, no un ternario "con/sin".
    if con_pxq:
        query = _resolve_and_fold_mlas(
            query,
            db,
            fetch_mlas_with_pxq_tiers,
            "Filtro precios mayoristas (PxQ)",
            detail="Filtro de precios mayoristas no disponible temporalmente",
        )

    # Operador promo: del buscador (feature productos-search-mla-promo-operators,
    # cross-DB: mlwebhook -> pricing). Convive con promo_tipos (AND natural,
    # ambos aplican .filter() por separado). `promo_search_value is not None`
    # (vs truthy) distingue "operador ausente" de "operador presente con
    # valor vacío" (B1): este último falla CERRADO (sa_false), nunca el
    # catálogo completo.
    if promo_search_value is not None:
        if not promo_search_value:
            query = query.filter(sa_false())
        else:
            if promo_search_value.upper() in KNOWN_PROMOTION_TYPES:
                promo_search_resolver = partial(
                    fetch_mlas_with_active_promo_type, [promo_search_value.upper()], applied_only=False
                )
            else:
                promo_search_resolver = partial(fetch_mlas_by_promo_name, promo_search_value)
            query = _resolve_and_fold_mlas(query, db, promo_search_resolver, "Operador promo:")

    # con_promo_aplicada / con_promo_sin_aplicar (legacy, type-agnostic):
    # ahora resueltos por el fold unificado de arriba (select_promo_resolver),
    # únicamente cuando `promo_tipos` está ausente (D2 precedence). NOTA de
    # escala (ex-ADR-5): fetch_mlas_with_started()/fetch_mlas_with_candidate_only()
    # sin `mla_ids` devuelven el universo completo de MLAs de la cuenta
    # (2942 'started' medidos en prod 2026-07-20), bien debajo del límite de
    # ~65535 bind params de Postgres — riesgo teórico a esta escala. Tracked
    # en docs/tech-debt-ledger.md.

    # Filtro de colores (lee del layer de equipo activo, ver productos_shared)
    query = filtro_colores(query, colores, color_slot(None))

    # Filtro de MLA (con/sin publicación) - usar subconsultas para evitar conflictos de join
    if con_mla is not None:
        from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado
        from app.models.item_sin_mla_banlist import ItemSinMLABanlist

        if con_mla:
            # Con MLA: tienen al menos una publicación (sin importar estado)
            items_con_mla_subquery = (
                db.query(MercadoLibreItemPublicado.item_id)
                .filter(MercadoLibreItemPublicado.mlp_id.isnot(None))
                .distinct()
                .subquery()
            )

            query = query.filter(ProductoERP.item_id.in_(select(items_con_mla_subquery.c.item_id)))
        else:
            # Sin MLA: no tienen ninguna publicación (sin importar estado, excluye banlist)
            items_con_mla_subquery = (
                db.query(MercadoLibreItemPublicado.item_id)
                .filter(MercadoLibreItemPublicado.mlp_id.isnot(None))
                .distinct()
                .subquery()
            )

            items_en_banlist_subquery = db.query(ItemSinMLABanlist.item_id).subquery()

            query = query.filter(
                ~ProductoERP.item_id.in_(select(items_con_mla_subquery.c.item_id)),
                ~ProductoERP.item_id.in_(select(items_en_banlist_subquery.c.item_id)),
            )

    # Filtro de estado de publicaciones MLA
    if estado_mla:
        from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado

        if estado_mla == "activa":
            # Tienen al menos una publicación activa
            items_activos_subquery = (
                db.query(MercadoLibreItemPublicado.item_id)
                .filter(
                    MercadoLibreItemPublicado.mlp_id.isnot(None),
                    or_(
                        MercadoLibreItemPublicado.optval_statusId == 2,
                        MercadoLibreItemPublicado.optval_statusId.is_(None),
                    ),
                )
                .distinct()
                .subquery()
            )

            query = query.filter(ProductoERP.item_id.in_(select(items_activos_subquery.c.item_id)))

        elif estado_mla == "pausada":
            # Tienen publicaciones pero ninguna activa
            # 1. Productos que tienen al menos una publicación
            items_con_publis = (
                db.query(MercadoLibreItemPublicado.item_id)
                .filter(MercadoLibreItemPublicado.mlp_id.isnot(None))
                .distinct()
                .subquery()
            )

            # 2. Productos que tienen al menos una publicación activa
            items_activos = (
                db.query(MercadoLibreItemPublicado.item_id)
                .filter(
                    MercadoLibreItemPublicado.mlp_id.isnot(None),
                    or_(
                        MercadoLibreItemPublicado.optval_statusId == 2,
                        MercadoLibreItemPublicado.optval_statusId.is_(None),
                    ),
                )
                .distinct()
                .subquery()
            )

            # Productos con publicaciones PERO sin ninguna activa
            query = query.filter(
                ProductoERP.item_id.in_(select(items_con_publis.c.item_id)),
                ~ProductoERP.item_id.in_(select(items_activos.c.item_id)),
            )

    # Filtro de productos nuevos (últimos 7 días)
    if nuevos_ultimos_7_dias:
        from datetime import UTC, datetime, timedelta

        fecha_limite = datetime.now(UTC) - timedelta(days=7)
        query = query.filter(ProductoERP.fecha_sync >= fecha_limite)

    # Filtro de Tienda Oficial (a nivel MLA, vía MercadoLibreItemPublicado).
    # Un producto es visible cuando AL MENOS UNA de sus publicaciones
    # pertenece a alguna de las tiendas seleccionadas. 'sin_tienda' por lo
    # tanto significa "tiene una publicación sin tienda oficial", no "no
    # tiene ninguna publicación con tienda" — mismo comportamiento que
    # `productos_export.py`, comparten el helper para que nunca diverjan.
    parsed_tiendas = parsear_tiendas_oficiales_mla(tienda_oficial)
    if parsed_tiendas is not None:
        from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado

        predicado_tienda = build_filtro_tiendas_oficiales_mla(parsed_tiendas)
        if predicado_tienda is not None:
            item_ids_tienda = db.query(MercadoLibreItemPublicado.item_id).filter(predicado_tienda).distinct()
            query = query.filter(ProductoERP.item_id.in_(item_ids_tienda))

    # Ordenamiento
    orden_requiere_calculo = False
    if orden_campos and orden_direcciones:
        campos = orden_campos.split(",")
        direcciones = orden_direcciones.split(",")

        for campo, direccion in zip(campos, direcciones):
            # Mapeo de campos del frontend a columnas de la DB
            if campo == "item_id":
                col = ProductoERP.item_id
            elif campo == "codigo":
                col = ProductoERP.codigo
            elif campo == "descripcion":
                col = ProductoERP.descripcion
            elif campo == "marca":
                col = ProductoERP.marca
            elif campo == "moneda_costo":
                col = ProductoERP.moneda_costo
            elif campo == "costo":
                col = ProductoERP.costo
            elif campo == "costo_si":
                # The costo SI column (display only): its pesos, so USD and ARS costs compare as money.
                col = costo_si_columna.orden(f"{ProductoERP.__tablename__}.item_id")
            elif campo == "stock":
                col = ProductoERP.stock
            elif campo == "precio_lista_ml":
                col = ProductoPricing.precio_lista_ml
            elif campo == "markup" or campo == "precio_clasica":
                col = ProductoPricing.markup_calculado
            elif campo == "precio_rebate":
                # Markup rebate requiere cálculo dinámico
                orden_requiere_calculo = True
                continue
            elif campo == "mejor_oferta":
                # Mejor oferta requiere cálculo dinámico
                orden_requiere_calculo = True
                continue
            elif campo == "web_transf":
                col = ProductoPricing.markup_web_real
            else:
                continue

            if direccion == "asc":
                query = query.order_by(col.asc().nullslast())
            else:
                query = query.order_by(col.desc().nullslast())

    # Contar total y paginar
    # Los filtros de markup ahora se aplican en SQL, no necesitamos traer todo
    total_productos = None
    if not orden_requiere_calculo:
        # without the ORDER BY: it never changes the total, and a computed sort (costo SI) would run twice
        total_productos = query.order_by(None).count()
        offset = (page - 1) * page_size
        results = query.offset(offset).limit(page_size).all()
    else:
        # Solo si hay ordenamiento que requiere cálculo dinámico
        results = query.all()
        len(results)

    # Batch-fetch colors for the active layer + the global-layer hint (T-color-layer).
    _item_ids_color = [p.item_id for p, _ in results]
    colores_activo = batch_colores(db, _item_ids_color, layer_activo)
    colores_global_hint = (
        colores_activo if layer_activo == global_layer_id else batch_colores(db, _item_ids_color, global_layer_id)
    )
    _equipo_activo_nombre = None
    if layer_activo != global_layer_id:
        _equipo_activo = db.query(Equipo).filter(Equipo.id == layer_activo).first()
        _equipo_activo_nombre = _equipo_activo.nombre if _equipo_activo else None
    color_hint_equipo_inicial = (
        (_equipo_activo_nombre[0] if _equipo_activo_nombre else None) if layer_activo != global_layer_id else None
    )

    from app.services.pricing_calculator import (
        calcular_comision_ml_total,
        calcular_limpio,
        calcular_markup,
        costos_ars_de,
    )
    from datetime import date

    hoy = date.today()

    # ── T-3..T-6: Prefetch (tipo_cambio, constantes, grupos, comisiones, envio promedio) ──
    # One shared context per request; see app/services/pricing_context.py.
    ctx = build_pricing_context(db, hoy)
    tipo_cambio_usd = ctx.tipo_cambio_usd
    constantes = ctx.constantes

    # ── T-7: Batch-load PublicacionML + OfertaML ────────────────────────
    all_item_ids_page = [r[0].item_id for r in results]
    pubs_by_item, ofertas_by_mla, all_mla_list = cargar_ofertas_vigentes(db, all_item_ids_page, hoy)

    # ── Batch-resolve real shipping costs (one cross-DB query per page) ──────
    envio_real_by_item: dict[int, float] = resolver_costos_envio_batch(db, all_item_ids_page, pubs_by_item=pubs_by_item)

    # ── Batch-resolve PPP (ERP weighted-average cost, informational only) ────
    ppp_by_item = resolver_ppp_batch(db, all_item_ids_page)
    # One read of the page's costs: the live markups are over costo SI in pesos (S13, D1; list cost without one, Q1;
    # None = unknown: no markup), and the costo SI column beside the list cost shows them.
    costo_si_by_item = costo_si_lote.actuales(db, all_item_ids_page, tipo_cambio=tipo_cambio_usd)
    costo_si_page = costos_ars_de(costo_si_by_item)
    try:
        contextos_markup = parse_contextos_query(markup_contextos)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    sell_in_out_batch = resolver_sell_in_out_batch(
        db, all_item_ids_page, hoy, contextos=contextos_markup, costos=costo_si_by_item
    )
    ppp_markups_by_item: dict[int, MarkupCompanions] = {}

    _resolve_envio = partial(resolve_envio, ctx, envio_real_by_item)

    productos = []
    for producto_erp, producto_pricing in results:
        costo_ars = producto_erp.costo if producto_erp.moneda_costo == "ARS" else None

        # T-4: Resolve grupo_id once per product from prefetched map
        grupo_id = ctx.grupo_of(producto_erp.subcategoria_id)

        # PPP accumulator for this product (informational only; None-safe).
        # moneda_costo/tipo_cambio_usd: the PPP source's currency matches
        # producto_erp.moneda_costo by construction (both come from the same
        # coslis_id=1 row — see costo_ppp_service.py module docstring), so
        # this reuses the SAME currency/rate already resolved for the list
        # cost, no extra lookup.
        _ppp_source = ppp_by_item.get(producto_erp.item_id)
        # Every markup site records into the PPP and the sell in / sell out companions alike.
        ppp = MarkupCompanions(
            PppMarkups(_ppp_source, moneda_costo=producto_erp.moneda_costo, tipo_cambio=tipo_cambio_usd),
            sell_in_out_batch.markups(
                producto_erp,
                precio_lista_ml=producto_pricing.precio_lista_ml if producto_pricing else None,
                tipo_cambio=tipo_cambio_usd,
            ),
        )
        ppp_markups_by_item[producto_erp.item_id] = ppp

        # Best current offer and rebate: the shared computation the product
        # detail runs too (app/services/productos_pricing_view.py).
        pubs = pubs_by_item.get(producto_erp.item_id, [])
        costo_si_fila = costo_si_page.get(producto_erp.item_id)  # costo SI in pesos; None = unknown, no markup
        oferta = calcular_mejor_oferta(
            ctx, producto_erp, pubs, ofertas_by_mla, grupo_id, _resolve_envio, costo_ars=costo_si_fila
        )
        if oferta.limpio is not None:
            ppp.record(PPP_KEY_MEJOR_OFERTA, oferta.limpio, percent=False)
        rebate = calcular_rebate(ctx, producto_erp, producto_pricing, grupo_id, _resolve_envio, costo_ars=costo_si_fila)
        precio_rebate = rebate.precio
        markup_rebate = rebate.markup
        if rebate.limpio is not None:
            ppp.record(PPP_KEY_REBATE, rebate.limpio)

        # PPP companion for the clásica (list-cost) markup (T2.6, reopened).
        # The DISPLAYED `markup` field still comes from the stored
        # `markup_calculado` column (untouched below); this recomputes
        # `limpio` in-request with the SAME inputs the batch process uses
        # (pricelist 4 commission, resolved shipping, product IVA) — see
        # costo_ppp_service.py's module docstring for the full rationale.
        # ponytail: the displayed clásica markup is read from a batch-refreshed
        # column while its PPP companion is computed here, live. If the batch
        # has not run since the last price/commission/shipping change, the two
        # figures on the same row disagree until it does. Closing this means
        # computing the displayed markup in-request too, or accepting the
        # staleness window explicitly.
        if producto_pricing and producto_pricing.precio_lista_ml:
            comision_base_clasica = ctx.comision(4, grupo_id)
            if comision_base_clasica:
                comisiones_clasica = calcular_comision_ml_total(
                    float(producto_pricing.precio_lista_ml),
                    comision_base_clasica,
                    producto_erp.iva,
                    constantes=constantes,
                )
                costo_envio_clasica = _resolve_envio(
                    producto_erp.item_id, producto_erp.envio or 0, grupo_id, float(producto_pricing.precio_lista_ml)
                )
                limpio_clasica = calcular_limpio(
                    float(producto_pricing.precio_lista_ml),
                    producto_erp.iva,
                    costo_envio_clasica,
                    comisiones_clasica["comision_total"],
                    constantes=constantes,
                )
                ppp.record(PPP_KEY_CLASICA, limpio_clasica)

        # Out of cards with a priced rebate: the rebate is the best offer. The
        # PPP line follows the value the response now returns.
        mejor = mejor_oferta_out_of_cards(oferta, rebate, producto_pricing)
        if mejor is not oferta and mejor.limpio is not None:
            ppp.record(PPP_KEY_MEJOR_OFERTA, mejor.limpio, percent=False)
        mejor_oferta_precio = mejor.precio
        mejor_oferta_monto = mejor.monto_rebate
        mejor_oferta_pvp = mejor.pvp_seller
        mejor_oferta_markup = mejor.markup
        mejor_oferta_porcentaje = mejor.porcentaje_rebate
        mejor_oferta_fecha_hasta = mejor.fecha_hasta

        # Calcular markups para precios de cuotas
        markup_3_cuotas = None
        markup_6_cuotas = None
        markup_9_cuotas = None
        markup_12_cuotas = None

        if producto_pricing:
            cuotas_config = [
                (precio, pricelist_id, f"{cuotas}_cuotas")
                for precio, pricelist_id, cuotas in ml_cuota_prices(producto_pricing)
            ]

            costo_cuota = costo_si_page.get(producto_erp.item_id)

            for precio_cuota, pricelist_id, nombre_cuota in cuotas_config:
                if precio_cuota and float(precio_cuota) > 0:
                    try:
                        comision_base_cuota = ctx.comision(pricelist_id, grupo_id)

                        if comision_base_cuota and costo_cuota:
                            comisiones_cuota = calcular_comision_ml_total(
                                float(precio_cuota), comision_base_cuota, producto_erp.iva, constantes=constantes
                            )
                            costo_envio_cuota = _resolve_envio(
                                producto_erp.item_id, producto_erp.envio or 0, grupo_id, float(precio_cuota)
                            )
                            limpio_cuota = calcular_limpio(
                                float(precio_cuota),
                                producto_erp.iva,
                                costo_envio_cuota,
                                comisiones_cuota["comision_total"],
                                constantes=constantes,
                            )
                            markup_calculado = calcular_markup(limpio_cuota, costo_cuota) * 100
                            ppp.record(ppp_key_cuota_clasica(nombre_cuota.replace("_cuotas", "")), limpio_cuota)

                            if nombre_cuota == "3_cuotas":
                                markup_3_cuotas = markup_calculado
                            elif nombre_cuota == "6_cuotas":
                                markup_6_cuotas = markup_calculado
                            elif nombre_cuota == "9_cuotas":
                                markup_9_cuotas = markup_calculado
                            elif nombre_cuota == "12_cuotas":
                                markup_12_cuotas = markup_calculado
                    except Exception:
                        pass

        # Calcular markups para precios PVP
        markup_pvp = None
        markup_pvp_3_cuotas = None
        markup_pvp_6_cuotas = None
        markup_pvp_9_cuotas = None
        markup_pvp_12_cuotas = None

        if producto_pricing:
            # Markup PVP clásica
            if producto_pricing.precio_pvp and float(producto_pricing.precio_pvp) > 0:
                try:
                    costo_pvp = costo_si_page.get(producto_erp.item_id)
                    comision_base_pvp = ctx.comision(12, grupo_id)

                    if comision_base_pvp and costo_pvp:
                        pvp_precio = float(producto_pricing.precio_pvp)
                        comisiones_pvp = calcular_comision_ml_total(
                            pvp_precio, comision_base_pvp, producto_erp.iva, constantes=constantes
                        )
                        costo_envio_pvp = _resolve_envio(
                            producto_erp.item_id, producto_erp.envio or 0, grupo_id, pvp_precio
                        )
                        limpio_pvp = calcular_limpio(
                            pvp_precio,
                            producto_erp.iva,
                            costo_envio_pvp,
                            comisiones_pvp["comision_total"],
                            constantes=constantes,
                        )
                        markup_pvp = round(calcular_markup(limpio_pvp, costo_pvp) * 100, 2)
                        ppp.record(PPP_KEY_PVP_CLASICA, limpio_pvp)
                except Exception:
                    pass

            # Markups PVP cuotas
            cuotas_pvp_config = [
                (producto_pricing.precio_pvp_3_cuotas, 18, "pvp_3_cuotas"),
                (producto_pricing.precio_pvp_6_cuotas, 19, "pvp_6_cuotas"),
                (producto_pricing.precio_pvp_9_cuotas, 20, "pvp_9_cuotas"),
                (producto_pricing.precio_pvp_12_cuotas, 21, "pvp_12_cuotas"),
            ]

            costo_cuota_pvp = costo_si_page.get(producto_erp.item_id)

            for precio_cuota_pvp, pricelist_id_pvp, nombre_cuota_pvp in cuotas_pvp_config:
                if precio_cuota_pvp and float(precio_cuota_pvp) > 0:
                    try:
                        comision_base_cuota_pvp = ctx.comision(pricelist_id_pvp, grupo_id)

                        if comision_base_cuota_pvp and costo_cuota_pvp:
                            pvp_cuota_val = float(precio_cuota_pvp)
                            comisiones_cuota_pvp = calcular_comision_ml_total(
                                pvp_cuota_val, comision_base_cuota_pvp, producto_erp.iva, constantes=constantes
                            )
                            costo_envio_pvp_c = _resolve_envio(
                                producto_erp.item_id, producto_erp.envio or 0, grupo_id, pvp_cuota_val
                            )
                            limpio_cuota_pvp = calcular_limpio(
                                pvp_cuota_val,
                                producto_erp.iva,
                                costo_envio_pvp_c,
                                comisiones_cuota_pvp["comision_total"],
                                constantes=constantes,
                            )
                            markup_calculado_pvp = round(calcular_markup(limpio_cuota_pvp, costo_cuota_pvp) * 100, 2)
                            ppp.record(
                                ppp_key_pvp_cuota(nombre_cuota_pvp.replace("pvp_", "").replace("_cuotas", "")),
                                limpio_cuota_pvp,
                            )

                            if nombre_cuota_pvp == "pvp_3_cuotas":
                                markup_pvp_3_cuotas = markup_calculado_pvp
                            elif nombre_cuota_pvp == "pvp_6_cuotas":
                                markup_pvp_6_cuotas = markup_calculado_pvp
                            elif nombre_cuota_pvp == "pvp_9_cuotas":
                                markup_pvp_9_cuotas = markup_calculado_pvp
                            elif nombre_cuota_pvp == "pvp_12_cuotas":
                                markup_pvp_12_cuotas = markup_calculado_pvp
                    except Exception:
                        pass

        producto_obj = ProductoResponse(
            item_id=producto_erp.item_id,
            codigo=producto_erp.codigo,
            descripcion=producto_erp.descripcion,
            marca=producto_erp.marca,
            categoria=producto_erp.categoria,
            subcategoria_id=producto_erp.subcategoria_id,
            moneda_costo=producto_erp.moneda_costo,
            costo=producto_erp.costo,
            costo_ars=costo_ars,
            iva=producto_erp.iva,
            stock=producto_erp.stock,
            precio_lista_ml=producto_pricing.precio_lista_ml if producto_pricing else None,
            # The stored markup only while the cost is known: the recompute never overwrites it from an unknown
            # cost, so without one it would be a stale figure (interfaz §7: unknown is "—").
            markup=producto_pricing.markup_calculado if producto_pricing and costo_si_fila is not None else None,
            usuario_modifico=None,
            fecha_modificacion=producto_pricing.fecha_modificacion if producto_pricing else None,
            tiene_precio=producto_pricing.precio_lista_ml is not None if producto_pricing else False,
            necesita_revision=False,
            participa_rebate=producto_pricing.participa_rebate if producto_pricing else False,
            porcentaje_rebate=float(producto_pricing.porcentaje_rebate)
            if producto_pricing and producto_pricing.porcentaje_rebate is not None
            else PORCENTAJE_REBATE_DEFAULT,
            precio_rebate=precio_rebate,
            markup_rebate=markup_rebate,
            participa_web_transferencia=producto_pricing.participa_web_transferencia if producto_pricing else False,
            porcentaje_markup_web=float(producto_pricing.porcentaje_markup_web)
            if producto_pricing and producto_pricing.porcentaje_markup_web
            else 6.0,
            precio_web_transferencia=float(producto_pricing.precio_web_transferencia)
            if producto_pricing and producto_pricing.precio_web_transferencia
            else None,
            markup_web_real=float(producto_pricing.markup_web_real)
            if producto_pricing and producto_pricing.markup_web_real
            else None,
            preservar_porcentaje_web=producto_pricing.preservar_porcentaje_web if producto_pricing else False,
            web_transf_sigue_clasica=producto_pricing.web_transf_sigue_clasica if producto_pricing else True,
            mejor_oferta_precio=mejor_oferta_precio,
            mejor_oferta_monto_rebate=mejor_oferta_monto,
            mejor_oferta_pvp_seller=mejor_oferta_pvp,
            mejor_oferta_markup=mejor_oferta_markup,
            mejor_oferta_porcentaje_rebate=mejor_oferta_porcentaje,
            mejor_oferta_fecha_hasta=mejor_oferta_fecha_hasta,
            out_of_cards=producto_pricing.out_of_cards if producto_pricing else False,
            color_marcado=(
                colores_activo[producto_erp.item_id].color_ml if producto_erp.item_id in colores_activo else None
            ),
            color_hint_global=(
                colores_global_hint[producto_erp.item_id].color_ml
                if producto_erp.item_id in colores_global_hint
                else None
            ),
            color_hint_equipo_inicial=color_hint_equipo_inicial,
            precio_3_cuotas=float(producto_pricing.precio_3_cuotas)
            if producto_pricing and producto_pricing.precio_3_cuotas
            else None,
            precio_6_cuotas=float(producto_pricing.precio_6_cuotas)
            if producto_pricing and producto_pricing.precio_6_cuotas
            else None,
            precio_9_cuotas=float(producto_pricing.precio_9_cuotas)
            if producto_pricing and producto_pricing.precio_9_cuotas
            else None,
            precio_12_cuotas=float(producto_pricing.precio_12_cuotas)
            if producto_pricing and producto_pricing.precio_12_cuotas
            else None,
            markup_3_cuotas=markup_3_cuotas,
            markup_6_cuotas=markup_6_cuotas,
            markup_9_cuotas=markup_9_cuotas,
            markup_12_cuotas=markup_12_cuotas,
            recalcular_cuotas_auto=producto_pricing.recalcular_cuotas_auto if producto_pricing else None,
            markup_adicional_cuotas_custom=float(producto_pricing.markup_adicional_cuotas_custom)
            if producto_pricing and producto_pricing.markup_adicional_cuotas_custom is not None
            else None,
            markup_adicional_cuotas_pvp_custom=float(producto_pricing.markup_adicional_cuotas_pvp_custom)
            if producto_pricing and producto_pricing.markup_adicional_cuotas_pvp_custom is not None
            else None,
            # Campos PVP
            precio_pvp=float(producto_pricing.precio_pvp) if producto_pricing and producto_pricing.precio_pvp else None,
            precio_pvp_3_cuotas=float(producto_pricing.precio_pvp_3_cuotas)
            if producto_pricing and producto_pricing.precio_pvp_3_cuotas
            else None,
            precio_pvp_6_cuotas=float(producto_pricing.precio_pvp_6_cuotas)
            if producto_pricing and producto_pricing.precio_pvp_6_cuotas
            else None,
            precio_pvp_9_cuotas=float(producto_pricing.precio_pvp_9_cuotas)
            if producto_pricing and producto_pricing.precio_pvp_9_cuotas
            else None,
            precio_pvp_12_cuotas=float(producto_pricing.precio_pvp_12_cuotas)
            if producto_pricing and producto_pricing.precio_pvp_12_cuotas
            else None,
            markup_pvp=markup_pvp,
            markup_pvp_3_cuotas=markup_pvp_3_cuotas,
            markup_pvp_6_cuotas=markup_pvp_6_cuotas,
            markup_pvp_9_cuotas=markup_pvp_9_cuotas,
            markup_pvp_12_cuotas=markup_pvp_12_cuotas,
            catalog_status=None,  # Se llenará después
            has_catalog=None,  # Se llenará después
            ppp=ppp.ppp.payload(),
            costo_si=costo_si_columna.payload(costo_si_by_item.get(producto_erp.item_id)),
            sell_in_out=ppp.sell_in_out.payload(),
        )

        # Los filtros de markup ahora se aplican en SQL
        # Solo agregamos el producto a la lista
        productos.append(producto_obj)

    # Obtener catalog status de los productos con publicaciones ML
    if productos:
        from sqlalchemy import text

        # Reuse T-7 prefetched pubs_by_item instead of re-querying PublicacionML
        item_to_mlas = {}
        for item_id, pub_list in pubs_by_item.items():
            item_to_mlas[item_id] = [pub.mla for pub in pub_list]

        # Vista rápida de tramos mayoristas (PxQ) — UNA query cross-DB
        # acotada a las MLAs de ESTA página (nunca por producto, nunca el
        # universo completo). FAIL-OPEN a propósito: si mlwebhook no responde,
        # el producto se muestra sin chip. El 503 fail-closed es sólo del
        # FILTRO, donde devolver de más sería mentir; acá lo peor que pasa es
        # que falte un adorno.
        if all_mla_list:
            try:
                tiers_by_mla = fetch_pxq_tiers_by_mla(all_mla_list)
            except (RuntimeError, SQLAlchemyError) as exc:
                logger.warning("Vista rápida PxQ no disponible: %s", exc)
                tiers_by_mla = {}

            # Escalera más profunda de una publicación y precio mínimo de todas (resumen_por_producto).
            resumen = resumen_por_producto(item_to_mlas, tiers_by_mla)
            for producto in productos:
                if producto.item_id in resumen:
                    producto.pxq_tramos = resumen[producto.item_id].tramos
                    producto.pxq_precio_desde = resumen[producto.item_id].precio_desde

        # Consultar catalog status de estos MLAs
        if all_mla_list:
            catalog_statuses = db.execute(
                text("""
                SELECT mla, catalog_product_id, status, price_to_win, winner_price
                FROM v_ml_catalog_status_latest
                WHERE mla = ANY(:mla_ids)
            """),
                {"mla_ids": all_mla_list},
            ).fetchall()

            # Crear diccionario mla -> datos de catálogo
            mla_to_catalog = {}
            for mla, catalog_id, status, price_to_win, winner_price in catalog_statuses:
                mla_to_catalog[mla] = {
                    "status": status,
                    "price_to_win": float(price_to_win) if price_to_win else None,
                    "winner_price": float(winner_price) if winner_price else None,
                }

            # Asignar status a productos
            for producto in productos:
                if producto.item_id in item_to_mlas:
                    mlas = item_to_mlas[producto.item_id]
                    # Si tiene catálogo, tomar el primer status encontrado
                    for mla in mlas:
                        if mla in mla_to_catalog:
                            catalog_data = mla_to_catalog[mla]
                            producto.catalog_status = catalog_data["status"]
                            producto.catalog_price_to_win = catalog_data["price_to_win"]
                            producto.catalog_winner_price = catalog_data["winner_price"]
                            producto.has_catalog = True
                            break

    # Obtener precios de Tienda Nube
    if productos:
        page_item_ids = [p.item_id for p in productos]

        tn_precios = db.execute(
            text("""
            SELECT
                item_id,
                price,
                promotional_price,
                CASE WHEN promotional_price IS NOT NULL AND promotional_price > 0 THEN true ELSE false END as has_promotion
            FROM tienda_nube_productos
            WHERE item_id = ANY(:item_ids)
            AND activo = true
        """),
            {"item_ids": page_item_ids},
        ).fetchall()

        # Crear diccionario item_id -> precios TN
        tn_dict = {}
        for item_id, price, promo_price, has_promo in tn_precios:
            tn_dict[item_id] = {
                "price": float(price) if price else None,
                "promotional_price": float(promo_price) if promo_price else None,
                "has_promotion": has_promo,
            }

        # Asignar precios TN a productos
        for producto in productos:
            if producto.item_id in tn_dict:
                tn_data = tn_dict[producto.item_id]
                producto.tn_price = tn_data["price"]
                producto.tn_promotional_price = tn_data["promotional_price"]
                producto.tn_has_promotion = tn_data["has_promotion"]

    # Obtener precios PVP desde precios_ml (rule shared with the product detail)
    if productos:
        page_item_ids = [p.item_id for p in productos]

        # Build producto_erp lookup from original results (avoid per-product DB query)
        erp_by_item_id = {r[0].item_id: r[0] for r in results}

        pvp_dict = fetch_pvp_precios_ml(db, page_item_ids)

        # Asignar precios PVP y calcular markups (using prefetched data)
        for producto in productos:
            if producto.item_id in pvp_dict:
                precios = pvp_precios_mostrados({}, pvp_dict[producto.item_id])

                # Asignar precios PVP
                producto.precio_pvp = precios[12]
                producto.precio_pvp_3_cuotas = precios[18]
                producto.precio_pvp_6_cuotas = precios[19]
                producto.precio_pvp_9_cuotas = precios[20]
                producto.precio_pvp_12_cuotas = precios[21]

                # Use prefetched producto_erp from original results
                producto_erp = erp_by_item_id.get(producto.item_id)

                if producto_erp:
                    # Use prefetched tipo_cambio + grupo + comision
                    costo_pvp = costo_si_page.get(producto_erp.item_id)
                    grupo_id_pvp = ctx.grupo_of(producto_erp.subcategoria_id)

                    pvp_configs = [
                        (producto.precio_pvp, 12, "pvp"),
                        (producto.precio_pvp_3_cuotas, 18, "pvp_3_cuotas"),
                        (producto.precio_pvp_6_cuotas, 19, "pvp_6_cuotas"),
                        (producto.precio_pvp_9_cuotas, 20, "pvp_9_cuotas"),
                        (producto.precio_pvp_12_cuotas, 21, "pvp_12_cuotas"),
                    ]

                    for precio_pvp, pricelist_id, nombre_pvp in pvp_configs:
                        if precio_pvp and precio_pvp > 0:
                            try:
                                comision_base_pvp = ctx.comision(pricelist_id, grupo_id_pvp)

                                if comision_base_pvp and costo_pvp:
                                    comisiones_pvp = calcular_comision_ml_total(
                                        precio_pvp, comision_base_pvp, producto_erp.iva, constantes=constantes
                                    )
                                    costo_envio_pvp = _resolve_envio(
                                        producto_erp.item_id, producto_erp.envio or 0, grupo_id_pvp, precio_pvp
                                    )
                                    limpio_pvp = calcular_limpio(
                                        precio_pvp,
                                        producto_erp.iva,
                                        costo_envio_pvp,
                                        comisiones_pvp["comision_total"],
                                        constantes=constantes,
                                    )
                                    markup_calculado = calcular_markup(limpio_pvp, costo_pvp) * 100
                                    _ppp_acc = ppp_markups_by_item.get(producto.item_id)
                                    if _ppp_acc:
                                        # Record under the SAME base key as the first
                                        # pass: this second pass OVERWRITES the
                                        # displayed markup_pvp* fields below with a
                                        # PrecioML-sourced value, so the PPP line must
                                        # mirror that overwrite exactly (PppMarkups
                                        # .record() overwrites on key collision) — see
                                        # costo_ppp_service.py's module docstring.
                                        _pvp_key = (
                                            PPP_KEY_PVP_CLASICA
                                            if nombre_pvp == "pvp"
                                            else ppp_key_pvp_cuota(
                                                nombre_pvp.replace("pvp_", "").replace("_cuotas", "")
                                            )
                                        )
                                        _ppp_acc.record(_pvp_key, limpio_pvp)

                                    if nombre_pvp == "pvp":
                                        producto.markup_pvp = markup_calculado
                                    elif nombre_pvp == "pvp_3_cuotas":
                                        producto.markup_pvp_3_cuotas = markup_calculado
                                    elif nombre_pvp == "pvp_6_cuotas":
                                        producto.markup_pvp_6_cuotas = markup_calculado
                                    elif nombre_pvp == "pvp_9_cuotas":
                                        producto.markup_pvp_9_cuotas = markup_calculado
                                    elif nombre_pvp == "pvp_12_cuotas":
                                        producto.markup_pvp_12_cuotas = markup_calculado
                            except Exception:
                                # Si hay error calculando el markup, simplemente no lo mostramos
                                pass

                    # Rebuild the PPP payload once per product, after all instalment
                    # variants have been recorded (fix-round finding 6: this was
                    # previously rebuilt inside the pvp_configs loop, up to 5x).
                    _ppp_acc = ppp_markups_by_item.get(producto.item_id)
                    if _ppp_acc:
                        producto.ppp = _ppp_acc.ppp.payload()
                        producto.sell_in_out = _ppp_acc.sell_in_out.payload()

    # Si aplicamos ordenamiento dinámico, necesitamos paginar manualmente
    if orden_requiere_calculo:
        # Ordenamiento dinámico si es necesario
        if orden_requiere_calculo and orden_campos and orden_direcciones:
            campos = orden_campos.split(",")
            direcciones = orden_direcciones.split(",")

            # Ordenar por cada columna con su dirección (en orden inverso para aplicar prioridad correcta)
            for i in range(len(campos) - 1, -1, -1):
                campo = campos[i]
                direccion = direcciones[i]
                reverse = direccion == "desc"

                if campo in ["precio_rebate", "mejor_oferta", "precio_clasica", "web_transf"]:

                    def get_sort_value(prod, campo=campo):
                        if campo == "precio_rebate":
                            val = prod.markup_rebate
                        elif campo == "mejor_oferta":
                            val = prod.mejor_oferta_markup
                            if val is not None:
                                val = val * 100
                        elif campo == "precio_clasica":
                            val = prod.markup
                        elif campo == "web_transf":
                            val = prod.markup_web_real
                        else:
                            val = None
                        return (val is None, val if val is not None else float("-inf"))

                    productos.sort(key=get_sort_value, reverse=reverse)

        total = len(productos)
        offset = (page - 1) * page_size
        productos = productos[offset : offset + page_size]
    else:
        # Si no hay filtros dinámicos, usar el total pre-calculado
        total = total_productos if total_productos is not None else len(productos)

    return ProductoListResponse(total=total, page=page, page_size=page_size, productos=productos)


@router.get("/productos/precios-listas")
def listar_productos_con_precios_listas(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    search: Optional[str] = None,
    categoria: Optional[str] = None,
    marca: Optional[str] = None,
    con_stock: Optional[bool] = None,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    """Lista productos con sus precios en todas las listas de ML"""
    from app.models.precio_ml import PrecioML

    # Query base
    query = db.query(ProductoERP).outerjoin(ProductoPricing, ProductoERP.item_id == ProductoPricing.item_id)

    # Filtros
    if search:
        search_normalized = search.replace("-", "").replace(" ", "").upper()
        query = query.filter(
            or_(
                func.replace(func.replace(func.upper(ProductoERP.descripcion), "-", ""), " ", "").like(
                    f"%{search_normalized}%"
                ),
                func.replace(func.replace(func.upper(ProductoERP.marca), "-", ""), " ", "").like(
                    f"%{search_normalized}%"
                ),
                func.replace(func.upper(ProductoERP.codigo), "-", "").like(f"%{search_normalized}%"),
            )
        )

    if categoria:
        query = query.filter(ProductoERP.categoria == categoria)
    if marca:
        query = query.filter(ProductoERP.marca == marca)
    if con_stock is not None:
        query = query.filter(ProductoERP.stock > 0 if con_stock else ProductoERP.stock == 0)

    total = query.count()
    offset = (page - 1) * page_size
    results = query.offset(offset).limit(page_size).all()

    productos = []
    for producto_erp in results:
        # Obtener precios de todas las listas directamente por item_id
        precios_listas = {}

        for pricelist_id in PRICELIST_IDS_CLASICA_Y_CUOTAS:
            precio_ml = (
                db.query(PrecioML)
                .filter(PrecioML.item_id == producto_erp.item_id, PrecioML.pricelist_id == pricelist_id)
                .first()
            )

            if precio_ml:
                precios_listas[pricelist_id] = {
                    "precio": float(precio_ml.precio) if precio_ml.precio else None,
                    "mla": precio_ml.mla,
                    "cotizacion_dolar": float(precio_ml.cotizacion_dolar) if precio_ml.cotizacion_dolar else None,
                }

        productos.append(
            {
                "item_id": producto_erp.item_id,
                "codigo": producto_erp.codigo,
                "descripcion": producto_erp.descripcion,
                "marca": producto_erp.marca,
                "categoria": producto_erp.categoria,
                "stock": producto_erp.stock,
                "costo": float(producto_erp.costo),
                "moneda_costo": producto_erp.moneda_costo,
                "precios_listas": precios_listas,
            }
        )

    return {"total": total, "page": page, "page_size": page_size, "productos": productos}


# ========== ENDPOINT TIENDA ==========


def tienda_pricing_context(
    *,
    hoy: date,
    tipo_cambio_usd: Optional[float],
    constantes,
    subcat_to_grupo: dict,
    active_version_id: Optional[int],
    comision_base_map: dict,
    comision_adicional_map: dict,
    envio_promedio_by_grupo: dict,
) -> PricingContext:
    """The tienda listing's prefetch as a `PricingContext`.

    Its commission maps are keyed by (version_id, grupo_id) and
    (version_id, cuotas); the context is keyed by grupo / cuotas of the ACTIVE
    version only. Only that version's entries are kept, so two versions that
    share a grupo or a cuotas count can never collapse into one entry.
    """
    return PricingContext(
        hoy=hoy,
        tipo_cambio_usd=tipo_cambio_usd,
        constantes=constantes,
        subcat_to_grupo=subcat_to_grupo,
        active_version_id=active_version_id,
        comision_base={
            grupo_id: base
            for (version_id, grupo_id), base in comision_base_map.items()
            if version_id == active_version_id
        },
        comision_adicional={
            cuotas: adicional
            for (version_id, cuotas), adicional in comision_adicional_map.items()
            if version_id == active_version_id
        },
        envio_promedio_by_grupo=envio_promedio_by_grupo,
    )


@router.get("/productos/tienda", response_model=ProductoTiendaListResponse)
def listar_productos_tienda(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=10000),
    search: Optional[str] = None,
    categoria: Optional[str] = None,
    marcas: Optional[str] = None,
    subcategorias: Optional[str] = None,
    con_stock: Optional[bool] = None,
    con_precio: Optional[bool] = None,
    orden_campos: Optional[str] = None,
    orden_direcciones: Optional[str] = None,
    audit_usuarios: Optional[str] = None,
    audit_tipos_accion: Optional[str] = None,
    audit_fecha_desde: Optional[str] = None,
    audit_fecha_hasta: Optional[str] = None,
    con_rebate: Optional[bool] = None,
    con_oferta: Optional[bool] = None,
    con_web_transf: Optional[bool] = None,
    tn_con_descuento: Optional[bool] = None,
    tn_sin_descuento: Optional[bool] = None,
    tn_no_publicado: Optional[bool] = None,
    markup_clasica_positivo: Optional[bool] = None,
    markup_rebate_positivo: Optional[bool] = None,
    markup_oferta_positivo: Optional[bool] = None,
    markup_web_transf_positivo: Optional[bool] = None,
    out_of_cards: Optional[bool] = None,
    colores: Optional[str] = None,
    pms: Optional[str] = None,
    con_mla: Optional[bool] = None,
    estado_mla: Optional[str] = None,
    nuevos_ultimos_7_dias: Optional[bool] = None,
    # TODO(promos-official-store): param declared, filter not applied. Out of
    # slice A scope (different query shape) — see design section 1.2.
    tienda_oficial: Optional[str] = None,
    equipo_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    """Endpoint específico para la página de Tienda con precio_gremio."""
    from app.models.markup_tienda import MarkupTiendaBrand, MarkupTiendaProducto
    from app.services.pricing_calculator import (
        limpio_web_transferencia,
        markup_sobre_costo,
        obtener_constantes_pricing,
        obtener_tipo_cambio_actual,
    )
    from sqlalchemy import text

    global_layer_id_t = get_global_equipo_id(db)
    layer_activo_t = resolver_layer_activo(equipo_id, current_user, db, global_layer_id_t)

    query = db.query(ProductoERP, ProductoPricing).outerjoin(
        ProductoPricing, ProductoERP.item_id == ProductoPricing.item_id
    )
    query = join_color_layer(query, layer_activo_t)

    # EXCLUIR PRODUCTOS BANEADOS
    from app.models.producto_banlist import ProductoBanlist

    productos_baneados_item_ids = (
        db.query(ProductoBanlist.item_id)
        .filter(ProductoBanlist.activo == True, ProductoBanlist.item_id.isnot(None))
        .all()
    )
    productos_baneados_eans = (
        db.query(ProductoBanlist.ean).filter(ProductoBanlist.activo == True, ProductoBanlist.ean.isnot(None)).all()
    )

    filtros_ban = []
    if productos_baneados_item_ids:
        banned_ids = [pid[0] for pid in productos_baneados_item_ids]
        filtros_ban.append(ProductoERP.item_id.in_(banned_ids))
    if productos_baneados_eans:
        banned_eans = [ean[0] for ean in productos_baneados_eans]
        filtros_ban.append(and_(ProductoERP.ean.in_(banned_eans), ProductoERP.ean.isnot(None), ProductoERP.ean != ""))
    if filtros_ban:
        query = query.filter(~or_(*filtros_ban))

    # FILTRADO POR AUDITORÍA
    if audit_usuarios or audit_tipos_accion or audit_fecha_desde or audit_fecha_hasta:
        from app.models.auditoria import Auditoria
        from datetime import datetime, timedelta, date as date_type

        filtros_audit = [Auditoria.item_id.isnot(None)]

        if audit_usuarios:
            usuarios_ids = [int(u) for u in audit_usuarios.split(",")]
            filtros_audit.append(Auditoria.usuario_id.in_(usuarios_ids))

        if audit_tipos_accion:
            tipos_list = audit_tipos_accion.split(",")
            filtros_audit.append(Auditoria.tipo_accion.in_(tipos_list))

        if audit_fecha_desde:
            try:
                fecha_desde_dt = datetime.strptime(audit_fecha_desde, "%Y-%m-%d %H:%M:%S")
            except ValueError:
                try:
                    fecha_desde_dt = datetime.strptime(audit_fecha_desde, "%Y-%m-%d %H:%M")
                except ValueError:
                    try:
                        fecha_desde_dt = datetime.strptime(audit_fecha_desde, "%Y-%m-%d")
                    except ValueError:
                        fecha_desde_dt = datetime.combine(date_type.today(), datetime.min.time())
            fecha_desde_dt = fecha_desde_dt + timedelta(hours=3)
            filtros_audit.append(Auditoria.fecha >= fecha_desde_dt)

        if audit_fecha_hasta:
            try:
                fecha_hasta_dt = datetime.strptime(audit_fecha_hasta, "%Y-%m-%d %H:%M:%S")
            except ValueError:
                try:
                    fecha_hasta_dt = datetime.strptime(audit_fecha_hasta, "%Y-%m-%d %H:%M")
                except ValueError:
                    try:
                        fecha_hasta_dt = datetime.strptime(audit_fecha_hasta, "%Y-%m-%d")
                        fecha_hasta_dt = fecha_hasta_dt.replace(hour=23, minute=59, second=59)
                    except ValueError:
                        fecha_hasta_dt = datetime.combine(date_type.today(), datetime.max.time())
            fecha_hasta_dt = fecha_hasta_dt + timedelta(hours=3)
            filtros_audit.append(Auditoria.fecha <= fecha_hasta_dt)

        audit_query = db.query(Auditoria.item_id).filter(and_(*filtros_audit))
        item_ids = [item_id for (item_id,) in audit_query.distinct().all()]

        if item_ids:
            query = query.filter(ProductoERP.item_id.in_(item_ids))
        else:
            return ProductoTiendaListResponse(total=0, page=page, page_size=page_size, productos=[])

    # Aplicar filtros
    if search:
        search_normalized = search.replace("-", "").replace(" ", "").upper()
        query = query.filter(
            or_(
                func.replace(func.replace(func.upper(ProductoERP.descripcion), "-", ""), " ", "").like(
                    f"%{search_normalized}%"
                ),
                func.replace(func.replace(func.upper(ProductoERP.marca), "-", ""), " ", "").like(
                    f"%{search_normalized}%"
                ),
                func.replace(func.upper(ProductoERP.codigo), "-", "").like(f"%{search_normalized}%"),
            )
        )
    if categoria:
        query = query.filter(ProductoERP.categoria == categoria)
    if marcas:
        query = query.filter(ProductoERP.marca.in_([m.strip() for m in marcas.split(",")]))
    if subcategorias:
        query = query.filter(ProductoERP.subcategoria_id.in_([int(s.strip()) for s in subcategorias.split(",")]))

    # Filtro por PMs (Product Managers) - filtra por pares (marca, categoria)
    if pms:
        from app.models.marca_pm import MarcaPM

        pm_ids = [int(pm.strip()) for pm in pms.split(",")]
        pares_pm = db.query(MarcaPM.marca, MarcaPM.categoria).filter(MarcaPM.usuario_id.in_(pm_ids)).all()

        if pares_pm:
            pares_upper = [(m.upper(), c.upper()) for m, c in pares_pm]
            query = query.filter(
                tuple_(func.upper(ProductoERP.marca), func.upper(ProductoERP.categoria)).in_(pares_upper)
            )
        else:
            return ProductoTiendaListResponse(total=0, page=page, page_size=page_size, productos=[])

    if con_stock is True:
        query = query.filter(ProductoERP.stock > 0)
    elif con_stock is False:
        query = query.filter(ProductoERP.stock == 0)
    if con_precio is True:
        query = query.filter(ProductoPricing.precio_lista_ml.isnot(None))
    elif con_precio is False:
        query = query.filter(or_(ProductoPricing.precio_lista_ml.is_(None), ProductoPricing.item_id.is_(None)))

    # Filtro rebate
    if con_rebate is not None:
        if con_rebate:
            query = query.filter(ProductoPricing.participa_rebate == True)
        else:
            query = query.filter(
                or_(ProductoPricing.participa_rebate == False, ProductoPricing.participa_rebate.is_(None))
            )

    # Filtro web transferencia
    if con_web_transf is not None:
        if con_web_transf:
            query = query.filter(ProductoPricing.participa_web_transferencia == True)
        else:
            query = query.filter(
                or_(
                    ProductoPricing.participa_web_transferencia == False,
                    ProductoPricing.participa_web_transferencia.is_(None),
                )
            )

    # Filtros de Tienda Nube
    if tn_con_descuento or tn_sin_descuento or tn_no_publicado:
        from app.models.tienda_nube_producto import TiendaNubeProducto

        if tn_con_descuento:
            query = query.join(
                TiendaNubeProducto,
                and_(
                    ProductoERP.item_id == TiendaNubeProducto.item_id,
                    TiendaNubeProducto.activo == True,
                    TiendaNubeProducto.promotional_price.isnot(None),
                    TiendaNubeProducto.promotional_price > 0,
                ),
            )
        elif tn_sin_descuento:
            query = query.join(
                TiendaNubeProducto,
                and_(
                    ProductoERP.item_id == TiendaNubeProducto.item_id,
                    TiendaNubeProducto.activo == True,
                    or_(TiendaNubeProducto.promotional_price.is_(None), TiendaNubeProducto.promotional_price == 0),
                ),
            )
        elif tn_no_publicado:
            from sqlalchemy.sql import exists

            subquery = exists().where(
                and_(TiendaNubeProducto.item_id == ProductoERP.item_id, TiendaNubeProducto.activo == True)
            )
            query = query.filter(and_(ProductoERP.stock > 0, ~subquery))

    # Filtros de markup (soportan True=positivo, False=negativo)
    if markup_clasica_positivo is not None:
        if markup_clasica_positivo:
            query = query.filter(ProductoPricing.markup_calculado > 0)
        else:
            query = query.filter(ProductoPricing.markup_calculado < 0)

    if markup_rebate_positivo is not None:
        if markup_rebate_positivo:
            query = query.filter(ProductoPricing.markup_rebate > 0)
        else:
            query = query.filter(ProductoPricing.markup_rebate < 0)

    if markup_oferta_positivo is not None:
        if markup_oferta_positivo:
            query = query.filter(ProductoPricing.markup_oferta > 0)
        else:
            query = query.filter(ProductoPricing.markup_oferta < 0)

    # The Web Transf. markup filter reads the live markup, below (it needs the request's constants and rate).

    # Filtro out of cards
    if out_of_cards is not None:
        if out_of_cards:
            query = query.filter(ProductoPricing.out_of_cards == True)
        else:
            query = query.filter(or_(ProductoPricing.out_of_cards == False, ProductoPricing.out_of_cards.is_(None)))

    # Filtro de oferta (ofertas vigentes en MercadoLibre)
    if con_oferta is not None:
        from app.models.oferta_ml import OfertaML
        from app.models.publicacion_ml import PublicacionML

        hoy_date = date.today()

        items_con_oferta_vigente_subquery = (
            db.query(PublicacionML.item_id)
            .join(OfertaML, PublicacionML.mla == OfertaML.mla)
            .filter(OfertaML.fecha_desde <= hoy_date, OfertaML.fecha_hasta >= hoy_date, OfertaML.pvp_seller.isnot(None))
            .distinct()
            .scalar_subquery()
        )

        if con_oferta:
            query = query.filter(ProductoERP.item_id.in_(items_con_oferta_vigente_subquery))
        else:
            query = query.filter(~ProductoERP.item_id.in_(items_con_oferta_vigente_subquery))

    # Filtro de colores (vista tienda, lee del layer de equipo activo)
    query = filtro_colores(query, colores, color_slot("tienda"))

    # Filtro de MLA (con/sin publicación)
    if con_mla is not None:
        from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado
        from app.models.item_sin_mla_banlist import ItemSinMLABanlist

        if con_mla:
            items_con_mla_subquery = (
                db.query(MercadoLibreItemPublicado.item_id)
                .filter(MercadoLibreItemPublicado.mlp_id.isnot(None))
                .distinct()
                .subquery()
            )

            query = query.filter(ProductoERP.item_id.in_(select(items_con_mla_subquery.c.item_id)))
        else:
            items_con_mla_subquery = (
                db.query(MercadoLibreItemPublicado.item_id)
                .filter(MercadoLibreItemPublicado.mlp_id.isnot(None))
                .distinct()
                .subquery()
            )

            items_en_banlist_subquery = db.query(ItemSinMLABanlist.item_id).subquery()

            query = query.filter(
                ~ProductoERP.item_id.in_(select(items_con_mla_subquery.c.item_id)),
                ~ProductoERP.item_id.in_(select(items_en_banlist_subquery.c.item_id)),
            )

    # Filtro de estado de publicaciones MLA
    if estado_mla:
        from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado

        if estado_mla == "activa":
            items_activos_subquery = (
                db.query(MercadoLibreItemPublicado.item_id)
                .filter(
                    MercadoLibreItemPublicado.mlp_id.isnot(None),
                    or_(
                        MercadoLibreItemPublicado.optval_statusId == 2,
                        MercadoLibreItemPublicado.optval_statusId.is_(None),
                    ),
                )
                .distinct()
                .subquery()
            )

            query = query.filter(ProductoERP.item_id.in_(select(items_activos_subquery.c.item_id)))

        elif estado_mla == "pausada":
            items_con_publis = (
                db.query(MercadoLibreItemPublicado.item_id)
                .filter(MercadoLibreItemPublicado.mlp_id.isnot(None))
                .distinct()
                .subquery()
            )

            items_activos = (
                db.query(MercadoLibreItemPublicado.item_id)
                .filter(
                    MercadoLibreItemPublicado.mlp_id.isnot(None),
                    or_(
                        MercadoLibreItemPublicado.optval_statusId == 2,
                        MercadoLibreItemPublicado.optval_statusId.is_(None),
                    ),
                )
                .distinct()
                .subquery()
            )

            query = query.filter(
                ProductoERP.item_id.in_(select(items_con_publis.c.item_id)),
                ~ProductoERP.item_id.in_(select(items_activos.c.item_id)),
            )

    # Filtro de productos nuevos (últimos 7 días)
    if nuevos_ultimos_7_dias:
        fecha_limite = datetime.now(UTC) - timedelta(days=7)
        query = query.filter(ProductoERP.fecha_sync >= fecha_limite)

    # ── Ordenamiento ────────────────────────────────────────────────────
    # Mismo patrón que `listar_productos` (arriba en este mismo módulo):
    # whitelist explícita de claves del frontend → columnas, `orden_campos`
    # y `orden_direcciones` como listas paralelas separadas por comas, y
    # `continue` silencioso para cualquier clave desconocida.
    #
    # CRÍTICO: este bloque va ANTES de `query.count()` / `.offset()` /
    # `.limit()` de abajo, de modo que el ORDER BY forma parte de la MISMA
    # consulta paginada. Si se ordenara después (sobre `results`) cada
    # página quedaría ordenada internamente pero el conjunto global no,
    # devolviendo filas equivocadas por página.
    #
    # `varios_porcentaje` y el tipo de cambio se resuelven ACÁ, antes del
    # ORDER BY, porque `precio_sugerido` / `precio_gremio` los necesitan como
    # escalares ligados a la consulta. Son dos lecturas de una sola fila cada
    # una y valen para todo el request, así que adelantarlas no agrega
    # trabajo: más abajo se reutilizan tal cual para el cálculo por fila.
    constantes_pricing = obtener_constantes_pricing(db)
    varios_porcentaje = constantes_pricing.get("varios", 6.5)
    tipo_cambio_usd_t = obtener_tipo_cambio_actual(db, "USD")

    # The live Web Transf. markup the rows show (audit: the stored `markup_web_real` goes stale), as SQL for the
    # filter and the sort; costo SI is joined at most once and shared with the derived price sort.
    costos_t: Optional[Subquery] = None

    def _unir_costos(q):
        nonlocal costos_t
        if costos_t is None:
            q, costos_t = unir_costos_si(q, tipo_cambio_usd_t)
        return q

    def _markup_web_vivo():
        return markup_web_vivo_sql(costos_t, constantes_pricing["comision_tienda_nube"], varios_porcentaje)

    if markup_web_transf_positivo is not None:
        query = _unir_costos(query)
        markup_web = _markup_web_vivo()
        query = query.filter(markup_web > 0 if markup_web_transf_positivo else markup_web < 0)

    orden_aplicado = False
    expresiones_derivadas = None
    # The total, counted before the sort: the sort's joins are at most one row per product
    # (`construir_orden_precios_derivados`), so they never change it, and the count need not compute the costo SI.
    query_total = query
    if orden_campos and orden_direcciones:
        campos = orden_campos.split(",")
        direcciones = orden_direcciones.split(",")

        # `zip` trunca al más corto: si el cliente manda listas de largos
        # distintos se aplican solo los pares completos en vez de fallar.
        for campo, direccion in zip(campos, direcciones):
            campo = campo.strip()
            direccion = direccion.strip().lower()

            # Mapeo de claves del header de Tienda a columnas de la DB
            if campo == "item_id":
                col = ProductoERP.item_id
            elif campo == "codigo":
                col = ProductoERP.codigo
            elif campo == "descripcion":
                col = ProductoERP.descripcion
            elif campo == "marca":
                col = ProductoERP.marca
            elif campo == "stock":
                col = ProductoERP.stock
            elif campo == "costo":
                col = ProductoERP.costo
            elif campo == "costo_si":
                # The costo SI column (display only), as in `listar_productos`.
                col = costo_si_columna.orden(f"{ProductoERP.__tablename__}.item_id")
            elif campo == "precio_clasica":
                # Igual que en `listar_productos`: la columna "Precio Clásica"
                # se ordena por markup, no por precio. La celda muestra precio
                # arriba y markup abajo en ambas páginas; mantener el mismo
                # criterio evita que la misma clave signifique cosas distintas
                # según el endpoint.
                col = ProductoPricing.markup_calculado
            elif campo == "web_transf":
                # The live markup the column shows (`tienda_web_transf`), never the stored one.
                query = _unir_costos(query)
                col = _markup_web_vivo()
            elif campo == "web_tarjeta":
                # NO TOCAR: "Web Tarjeta" no tiene columna propia en la DB.
                # El frontend la calcula al renderizar como
                #     precio_web_transferencia * (1 + porcentaje / 100)
                # donde `porcentaje` es UN único valor global de config,
                # idéntico para todos los productos de la página (ver
                # `markupWebTarjeta` en frontend/src/hooks/useTiendaData.js).
                # Multiplicar por una constante > 0 es una transformación
                # estrictamente monótona: preserva el orden de la variable
                # original. Por lo tanto ordenar por `web_tarjeta` es
                # matemáticamente idéntico a ordenar por
                # `precio_web_transferencia`, y esto NO es una aproximación.
                # (Si algún día el porcentaje pasara a ser por producto o
                # pudiera ser negativo, esta equivalencia deja de valer.)
                col = ProductoPricing.precio_web_transferencia
            elif campo == "precio_3_cuotas":
                col = ProductoPricing.precio_3_cuotas
            elif campo == "precio_6_cuotas":
                col = ProductoPricing.precio_6_cuotas
            elif campo == "precio_9_cuotas":
                col = ProductoPricing.precio_9_cuotas
            elif campo == "precio_12_cuotas":
                col = ProductoPricing.precio_12_cuotas
            elif campo in ("precio_sugerido", "precio_gremio"):
                # Ninguno de los dos tiene columna propia: se derivan por
                # producto de MarkupTiendaProducto / MarkupTiendaBrand (o del
                # override manual de `precio_gremio_override`) sobre el costo
                # convertido a ARS. Pero TODOS esos insumos son columnas o
                # escalares del request, así que la fórmula se replica en SQL
                # y el endpoint sigue paginando en la DB — sin la rama
                # `orden_requiere_calculo` de `listar_productos`, que trae el
                # catálogo entero sin paginar. Ver
                # `construir_orden_precios_derivados` para la equivalencia y
                # para la prueba de que los JOIN no multiplican filas.
                if expresiones_derivadas is None:
                    query = _unir_costos(query)
                    joins_derivados, expresiones_derivadas = construir_orden_precios_derivados(
                        varios_porcentaje=varios_porcentaje,
                        tipo_cambio_usd=tipo_cambio_usd_t,
                        costos=costos_t,
                    )
                    # Se agregan una sola vez aunque el cliente ordene por las
                    # dos claves a la vez.
                    for destino, onclause in joins_derivados:
                        query = query.outerjoin(destino, onclause)
                col = expresiones_derivadas[campo]
            else:
                continue

            # Sólo "desc" invierte; cualquier otro valor (vacío, basura,
            # mayúsculas raras) cae en ascendente, que es el default del
            # frontend. Nunca lanza.
            if direccion == "desc":
                query = query.order_by(col.desc().nullslast())
            else:
                query = query.order_by(col.asc().nullslast())
            orden_aplicado = True

    if orden_aplicado:
        # Desempate estable: sin esto, dos filas con el mismo valor de orden
        # pueden intercambiarse entre llamadas y aparecer duplicadas o
        # ausentes al paginar. `item_id` es la PK de productos_erp.
        query = query.order_by(ProductoERP.item_id.asc())

    total = query_total.order_by(None).count()
    offset = (page - 1) * page_size
    results = query.offset(offset).limit(page_size).all()

    # `constantes_pricing` / `varios_porcentaje` ya se resolvieron arriba del
    # bloque de ordenamiento, que los necesita como escalares.

    # Precargar markups de tienda
    item_ids_results = [r[0].item_id for r in results]

    # Batch-fetch colors for the active layer + the global-layer hint (T-color-layer).
    colores_activo_t = batch_colores(db, item_ids_results, layer_activo_t)
    colores_global_hint_t = (
        colores_activo_t
        if layer_activo_t == global_layer_id_t
        else batch_colores(db, item_ids_results, global_layer_id_t)
    )
    _equipo_activo_nombre_t = None
    if layer_activo_t != global_layer_id_t:
        _equipo_activo_t = db.query(Equipo).filter(Equipo.id == layer_activo_t).first()
        _equipo_activo_nombre_t = _equipo_activo_t.nombre if _equipo_activo_t else None
    color_hint_equipo_inicial_t = _equipo_activo_nombre_t[0] if _equipo_activo_nombre_t else None

    markups_producto_dict = {}
    markups_sugerido_producto_dict = {}
    if item_ids_results:
        markups_producto = (
            db.query(MarkupTiendaProducto)
            .filter(MarkupTiendaProducto.item_id.in_(item_ids_results), MarkupTiendaProducto.activo == True)
            .all()
        )
        markups_producto_dict = {m.item_id: m.markup_porcentaje for m in markups_producto}
        markups_sugerido_producto_dict = {
            m.item_id: m.markup_sugerido for m in markups_producto if m.markup_sugerido is not None
        }

    marcas_unicas = list(set([r[0].marca for r in results if r[0].marca]))
    markups_marca_dict = {}
    markups_sugerido_marca_dict = {}
    if marcas_unicas:
        # ORDER BY explícito en las dos consultas: ni `tb_brand.brand_desc` ni
        # `markups_tienda_brand.brand_id` son únicos por sí solos (las PK /
        # índices únicos incluyen `comp_id`), así que los dict-comprehensions
        # de abajo resuelven colisiones con "gana la última fila". Sin orden
        # esa última fila la elige la DB y el valor mostrado sería
        # no-determinista. Con `ORDER BY ... id` "la última" pasa a ser "la de
        # mayor id", que es exactamente el criterio que replican los MAX() de
        # `construir_orden_precios_derivados`: así el orden SQL y el valor
        # mostrado no pueden divergir.
        brand_query = db.execute(
            text("SELECT brand_desc, brand_id FROM tb_brand WHERE brand_desc = ANY(:marcas) ORDER BY brand_id"),
            {"marcas": marcas_unicas},
        ).fetchall()
        marca_to_brand_id = {row[0]: row[1] for row in brand_query}
        brand_ids = list(marca_to_brand_id.values())
        if brand_ids:
            markups_marca = (
                db.query(MarkupTiendaBrand)
                .filter(MarkupTiendaBrand.brand_id.in_(brand_ids), MarkupTiendaBrand.activo == True)
                .order_by(MarkupTiendaBrand.id)
                .all()
            )
            brand_id_to_markup = {m.brand_id: m.markup_porcentaje for m in markups_marca}
            brand_id_to_sugerido = {
                m.brand_id: m.markup_sugerido for m in markups_marca if m.markup_sugerido is not None
            }
            for marca, brand_id in marca_to_brand_id.items():
                if brand_id in brand_id_to_markup:
                    markups_marca_dict[marca] = brand_id_to_markup[brand_id]
                if brand_id in brand_id_to_sugerido:
                    markups_sugerido_marca_dict[marca] = brand_id_to_sugerido[brand_id]

    # Cargar overrides de precio gremio manual
    from app.models.precio_gremio_override import PrecioGremioOverride

    precio_gremio_overrides = {}
    if item_ids_results:
        overrides = db.query(PrecioGremioOverride).filter(PrecioGremioOverride.item_id.in_(item_ids_results)).all()
        precio_gremio_overrides = {o.item_id: o for o in overrides}

    from app.services.pricing_calculator import (
        obtener_tipo_cambio_actual,
        convertir_a_pesos,
        costos_ars_de,
        calcular_comision_ml_total,
        calcular_limpio,
        calcular_markup,
        GRUPO_DEFAULT,
    )
    from app.models.comision_config import SubcategoriaGrupo
    from app.models.comision_versionada import ComisionVersion, ComisionBase, ComisionAdicionalCuota

    hoy = date.today()
    productos = []

    # ponytail: this tienda listing still carries its own copy of the pricing PREFETCH
    # (the _t closures below; `build_pricing_context` is the single source). The rebate
    # and best offer already run the shared computation over it (`ctx_t`). Moving the
    # prefetch itself to `build_pricing_context` re-reads the rate and the constants
    # this endpoint read above for sorting (two more statements), so it is its own change.
    # ── T-8/T-3: Prefetch tipo_cambio + constantes ───────────────────────
    # Ambos ya se resolvieron arriba del bloque de ordenamiento (una sola
    # lectura cada uno); acá sólo se reusan.
    constantes_t = constantes_pricing

    # ── T-8/T-4: Prefetch SubcategoriaGrupo mapping ─────────────────────
    all_subcat_grupos_t = db.query(SubcategoriaGrupo).all()
    subcat_to_grupo_t = {sg.subcat_id: sg.grupo_id for sg in all_subcat_grupos_t}

    # ── T-8/T-5: Prefetch comision lookup ────────────────────────────────
    _pricelist_pvp_to_web_t = PVP_TO_WEB_PRICELIST
    _pricelist_to_cuotas_t = CUOTAS_BY_PRICELIST

    _active_version_t = (
        db.query(ComisionVersion)
        .filter(
            and_(
                ComisionVersion.fecha_desde <= hoy,
                or_(ComisionVersion.fecha_hasta.is_(None), ComisionVersion.fecha_hasta >= hoy),
                ComisionVersion.activo == True,
            )
        )
        .first()
    )
    _comision_base_map_t: dict = {}
    _comision_adicional_map_t: dict = {}
    if _active_version_t:
        for cb in db.query(ComisionBase).filter(ComisionBase.version_id == _active_version_t.id).all():
            _comision_base_map_t[(_active_version_t.id, cb.grupo_id)] = float(cb.comision_base)
        for ca in (
            db.query(ComisionAdicionalCuota).filter(ComisionAdicionalCuota.version_id == _active_version_t.id).all()
        ):
            _comision_adicional_map_t[(_active_version_t.id, ca.cuotas)] = float(ca.adicional)

    def _lookup_comision_t(pricelist_id: int, grupo_id: int):
        resolved_pl = _pricelist_pvp_to_web_t.get(pricelist_id, pricelist_id)
        if not _active_version_t:
            return None
        base = _comision_base_map_t.get((_active_version_t.id, grupo_id))
        if base is None:
            return None
        if resolved_pl == 4:
            return base
        cuotas = _pricelist_to_cuotas_t.get(resolved_pl)
        if cuotas is None:
            return base
        adicional = _comision_adicional_map_t.get((_active_version_t.id, cuotas), 0)
        return base + adicional

    # ── T-8/T-6: Prefetch envio_promedio_grupo (single bulk query) ──────
    from app.models.producto import ProductoERP as _PE_envio_t

    unique_grupo_ids_t = set(subcat_to_grupo_t.values())
    envio_promedio_by_grupo_t: dict = {gid: 0.0 for gid in unique_grupo_ids_t}
    _grupo_to_subcats_t: dict = {}
    for sc_id, g_id in subcat_to_grupo_t.items():
        _grupo_to_subcats_t.setdefault(g_id, []).append(sc_id)
    _all_subcat_ids_envio_t = list(subcat_to_grupo_t.keys())
    if _all_subcat_ids_envio_t:
        _envio_rows_t = (
            db.query(_PE_envio_t.subcategoria_id, func.avg(_PE_envio_t.envio))
            .filter(
                _PE_envio_t.subcategoria_id.in_(_all_subcat_ids_envio_t),
                _PE_envio_t.activo == True,
                _PE_envio_t.envio > 0,
            )
            .group_by(_PE_envio_t.subcategoria_id)
            .all()
        )
        _subcat_envio_avg_t = {sc_id: float(avg_val) for sc_id, avg_val in _envio_rows_t}
        for gid, sc_list in _grupo_to_subcats_t.items():
            vals = [_subcat_envio_avg_t[sc] for sc in sc_list if sc in _subcat_envio_avg_t]
            if vals:
                envio_promedio_by_grupo_t[gid] = sum(vals) / len(vals)

    # ── T-8/T-7: Batch-load PublicacionML + OfertaML ─────────────────────
    pubs_by_item_t, ofertas_by_mla_t, all_mla_list_t = cargar_ofertas_vigentes(db, item_ids_results, hoy)

    # ── Batch-resolve real shipping costs (one cross-DB query per page) ──────
    envio_real_by_item_t: dict[int, float] = resolver_costos_envio_batch(
        db, item_ids_results, pubs_by_item=pubs_by_item_t
    )

    # ── Batch-resolve PPP (ERP weighted-average cost, informational only) ────
    ppp_by_item_t = resolver_ppp_batch(db, item_ids_results)
    # Costo SI, read once for the page at the rate the markups use: the column beside the list cost, and in pesos the
    # base of Tienda's markups (S13, D1; the list cost without a costo SI step, Q1). None = unknown (a USD cost without
    # a rate, or no cost): no markup, never 0 or a USD figure taken as pesos (interfaz §7).
    costo_si_by_item_t = costo_si_lote.actuales(db, item_ids_results, tipo_cambio=tipo_cambio_usd_t)
    costo_si_ars_t = costos_ars_de(costo_si_by_item_t)
    # Sell in / sell out per channel context (gremio / sugerido: off-ML; web_transf: Tienda Nube), one read.
    sell_in_out_batches_t = resolver_tienda_batches(db, item_ids_results, hoy, costos=costo_si_by_item_t)

    def _resolve_envio_t(item_id: int, producto_envio: float, grupo_id: int, precio: float) -> float:
        # Real cost from mlwebhook DB (already resolved as batch)
        real_cost = envio_real_by_item_t.get(item_id)
        if real_cost is not None:
            return real_cost
        # ERP + grupo-average fallback (existing logic)
        costo_envio = producto_envio or 0
        montot3 = constantes_t["monto_tier3"] if constantes_t else 33000
        if costo_envio == 0 and precio >= montot3 and grupo_id is not None:
            costo_envio = envio_promedio_by_grupo_t.get(grupo_id, 0.0)
        return costo_envio

    # The tienda prefetch above as a PricingContext (no extra query), for the
    # rebate and best-offer computation shared with the Productos listing and
    # the product detail (app/services/productos_pricing_view.py).
    ctx_t = tienda_pricing_context(
        hoy=hoy,
        tipo_cambio_usd=tipo_cambio_usd_t,
        constantes=constantes_t,
        subcat_to_grupo=subcat_to_grupo_t,
        active_version_id=_active_version_t.id if _active_version_t else None,
        comision_base_map=_comision_base_map_t,
        comision_adicional_map=_comision_adicional_map_t,
        envio_promedio_by_grupo=envio_promedio_by_grupo_t,
    )

    for producto_erp, producto_pricing in results:
        # Calcular costo en ARS
        costo_ars = convertir_a_pesos(producto_erp.costo, producto_erp.moneda_costo, tipo_cambio_usd_t)
        costo_si_ars = costo_si_ars_t.get(producto_erp.item_id)

        # T-4: Resolve grupo_id once per product
        grupo_id = subcat_to_grupo_t.get(producto_erp.subcategoria_id, GRUPO_DEFAULT)

        # PPP accumulator for this product (informational only; None-safe).
        # moneda_costo/tipo_cambio_usd_t: same currency by construction as
        # the list cost (see costo_ppp_service.py module docstring) — reuse
        # the already-resolved rate, no extra lookup.
        _ppp_source_t = ppp_by_item_t.get(producto_erp.item_id)
        ppp_t = PppMarkups(_ppp_source_t, moneda_costo=producto_erp.moneda_costo, tipo_cambio=tipo_cambio_usd_t)

        # Best current offer and rebate: the computation shared with the
        # Productos listing and the product detail.
        pubs = pubs_by_item_t.get(producto_erp.item_id, [])
        oferta = calcular_mejor_oferta(ctx_t, producto_erp, pubs, ofertas_by_mla_t, grupo_id, _resolve_envio_t)
        if oferta.limpio is not None:
            ppp_t.record(PPP_KEY_MEJOR_OFERTA, oferta.limpio, percent=False)
        rebate = calcular_rebate(ctx_t, producto_erp, producto_pricing, grupo_id, _resolve_envio_t)
        precio_rebate = rebate.precio
        markup_rebate = rebate.markup
        # The nets of the ML prices (Clásica, Rebate, instalments), for their "c/ SO" line (`CLAVES_ML`).
        limpios_ml_t: dict[str, float] = {}
        if rebate.limpio is not None:
            ppp_t.record(PPP_KEY_REBATE, rebate.limpio)
            limpios_ml_t[PPP_KEY_REBATE] = rebate.limpio

        # PPP companion for the clásica (list-cost) markup (T2.6, reopened).
        # Same rationale as the listing block above.
        if producto_pricing and producto_pricing.precio_lista_ml:
            comision_base_clasica_t = _lookup_comision_t(4, grupo_id)
            if comision_base_clasica_t:
                comisiones_clasica_t = calcular_comision_ml_total(
                    float(producto_pricing.precio_lista_ml),
                    comision_base_clasica_t,
                    producto_erp.iva,
                    constantes=constantes_t,
                )
                costo_envio_clasica_t = _resolve_envio_t(
                    producto_erp.item_id, producto_erp.envio or 0, grupo_id, float(producto_pricing.precio_lista_ml)
                )
                limpio_clasica_t = calcular_limpio(
                    float(producto_pricing.precio_lista_ml),
                    producto_erp.iva,
                    costo_envio_clasica_t,
                    comisiones_clasica_t["comision_total"],
                    constantes=constantes_t,
                )
                ppp_t.record(PPP_KEY_CLASICA, limpio_clasica_t)
                limpios_ml_t[PPP_KEY_CLASICA] = limpio_clasica_t

        # Out of cards with a priced rebate: the rebate is the best offer.
        mejor = mejor_oferta_out_of_cards(oferta, rebate, producto_pricing)
        if mejor is not oferta and mejor.limpio is not None:
            ppp_t.record(PPP_KEY_MEJOR_OFERTA, mejor.limpio, percent=False)
        mejor_oferta_precio = mejor.precio
        mejor_oferta_monto = mejor.monto_rebate
        mejor_oferta_pvp = mejor.pvp_seller
        mejor_oferta_markup = mejor.markup
        mejor_oferta_porcentaje = mejor.porcentaje_rebate
        mejor_oferta_fecha_hasta = mejor.fecha_hasta

        # Precio Gremio - Verificar override manual primero
        precio_gremio_sin_iva, precio_gremio_con_iva, markup_gremio = None, None, None
        tiene_override_gremio = False

        # Si existe override manual, usar esos precios
        if producto_erp.item_id in precio_gremio_overrides:
            override = precio_gremio_overrides[producto_erp.item_id]
            precio_gremio_sin_iva = float(override.precio_gremio_sin_iva_manual)
            precio_gremio_con_iva = float(override.precio_gremio_con_iva_manual)
            tiene_override_gremio = True
            # The manual price stays as stored (D4); its markup is over costo SI.
            if costo_si_ars:
                # Markup = ((Precio / (1 + varios%)) / costo SI) - 1
                precio_base = precio_gremio_sin_iva / (1 + varios_porcentaje / 100)
                markup_gremio = ((precio_base / costo_si_ars) - 1) * 100
        else:
            # Calcular automáticamente según reglas de marca/producto
            if producto_erp.item_id in markups_producto_dict:
                markup_gremio = markups_producto_dict[producto_erp.item_id]
            elif producto_erp.marca and producto_erp.marca in markups_marca_dict:
                markup_gremio = markups_marca_dict[producto_erp.marca]
            # Over costo SI in pesos (owner L20); unknown cost = no price (§7), logged by `costos_ars_de`.
            if markup_gremio is not None and costo_si_ars and costo_si_ars > 0:
                precio_gremio_sin_iva = costo_si_ars * (1 + varios_porcentaje / 100) * (1 + markup_gremio / 100)
                iva_producto = producto_erp.iva if producto_erp.iva else 21.0
                precio_gremio_con_iva = precio_gremio_sin_iva * (1 + iva_producto / 100)

        # Precio Sugerido — markup_clasica + markup_sugerido aplicado sobre fórmula gremio
        markup_sugerido_valor, markup_sugerido_origen = None, None

        # Resolver markup_sugerido con prioridad producto > marca (NULL = 0)
        if producto_erp.item_id in markups_sugerido_producto_dict:
            markup_sugerido_valor = markups_sugerido_producto_dict[producto_erp.item_id]
            markup_sugerido_origen = "producto"
        elif producto_erp.marca and producto_erp.marca in markups_sugerido_marca_dict:
            markup_sugerido_valor = markups_sugerido_marca_dict[producto_erp.marca]
            markup_sugerido_origen = "marca"

        markup_clasica = producto_pricing.markup_calculado if producto_pricing else None
        iva_producto = producto_erp.iva if producto_erp.iva else 21.0
        precio_sugerido_sin_iva, precio_sugerido_con_iva, markup_sugerido_total = computar_precio_sugerido(
            costo_ars=costo_si_ars,  # costo SI (L20); None = unknown, no price
            iva=iva_producto,
            markup_clasica=markup_clasica,
            markup_sugerido_valor=markup_sugerido_valor,
            varios_porcentaje=varios_porcentaje,
        )

        # Markups cuotas
        markup_3_cuotas, markup_6_cuotas, markup_9_cuotas, markup_12_cuotas = None, None, None, None
        if producto_pricing:
            cc = costo_si_ars

            for precio_cuota, pricelist_id, nombre in ml_cuota_prices(producto_pricing):
                if cc and precio_cuota and float(precio_cuota) > 0:
                    try:
                        cb = _lookup_comision_t(pricelist_id, grupo_id)
                        if cb:
                            com = calcular_comision_ml_total(
                                float(precio_cuota), cb, producto_erp.iva, constantes=constantes_t
                            )
                            ce = _resolve_envio_t(
                                producto_erp.item_id, producto_erp.envio or 0, grupo_id, float(precio_cuota)
                            )
                            lim = calcular_limpio(
                                float(precio_cuota),
                                producto_erp.iva,
                                ce,
                                com["comision_total"],
                                constantes=constantes_t,
                            )
                            mc = calcular_markup(lim, cc) * 100
                            ppp_t.record(ppp_key_cuota_clasica(nombre), lim)
                            limpios_ml_t[ppp_key_cuota_clasica(nombre)] = lim
                            if nombre == "3":
                                markup_3_cuotas = mc
                            elif nombre == "6":
                                markup_6_cuotas = mc
                            elif nombre == "9":
                                markup_9_cuotas = mc
                            elif nombre == "12":
                                markup_12_cuotas = mc
                    except Exception:
                        pass

        precio_web_t = (
            float(producto_pricing.precio_web_transferencia)
            if producto_pricing and producto_pricing.precio_web_transferencia
            else None
        )
        # The Web Transf. net at today's constants: the base of both its markup and its "c/ SO" line, so the two
        # always read the same net and the same costo SI (never the stored `markup_web_real`, which does not follow a
        # rate or costo SI change; the stored price and markup are left as they are).
        limpio_web_t = (
            limpio_web_transferencia(
                precio_web_t, iva_producto, constantes_pricing["comision_tienda_nube"], varios_porcentaje
            )
            if precio_web_t
            else None
        )
        # In percent over costo SI in pesos; None without a price or a positive cost (interfaz §7), as "c/ SO".
        markup_web_t = (
            round(markup_sobre_costo(limpio_web_t, costo_si_ars) * 100, 2)
            if limpio_web_t is not None and costo_si_ars
            else None
        )
        sell_in_out_t = sell_in_out_tienda(
            sell_in_out_batches_t,
            producto_erp,
            {
                CLAVE_GREMIO: PrecioTienda(
                    precio_gremio_con_iva, limpio_lista(precio_gremio_sin_iva, varios_porcentaje)
                )
                if precio_gremio_sin_iva and precio_gremio_con_iva
                else None,
                CLAVE_SUGERIDO: PrecioTienda(
                    precio_sugerido_con_iva, limpio_lista(precio_sugerido_sin_iva, varios_porcentaje)
                )
                if precio_sugerido_sin_iva and precio_sugerido_con_iva
                else None,
                CLAVE_WEB_TRANSF: PrecioTienda(precio_web_t, limpio_web_t) if precio_web_t else None,
                # Every ML price takes the list price as its percentage base, as Productos does.
                **(
                    {
                        clave: PrecioTienda(float(producto_pricing.precio_lista_ml), limpio)
                        for clave, limpio in limpios_ml_t.items()
                    }
                    if producto_pricing and producto_pricing.precio_lista_ml
                    else {}
                ),
            },
            tipo_cambio=tipo_cambio_usd_t,
            iva=iva_producto,
        )

        productos.append(
            ProductoTiendaResponse(
                item_id=producto_erp.item_id,
                codigo=producto_erp.codigo,
                descripcion=producto_erp.descripcion,
                marca=producto_erp.marca,
                categoria=producto_erp.categoria,
                subcategoria_id=producto_erp.subcategoria_id,
                moneda_costo=producto_erp.moneda_costo,
                costo=producto_erp.costo,
                costo_ars=costo_ars,
                iva=producto_erp.iva,
                stock=producto_erp.stock,
                precio_lista_ml=producto_pricing.precio_lista_ml if producto_pricing else None,
                # The stored markup only while the cost is known (interfaz §7), as in the Productos listing.
                markup=(
                    producto_pricing.markup_calculado
                    if producto_pricing and costo_si_ars_t.get(producto_erp.item_id) is not None
                    else None
                ),
                usuario_modifico=None,
                fecha_modificacion=producto_pricing.fecha_modificacion if producto_pricing else None,
                tiene_precio=producto_pricing.precio_lista_ml is not None if producto_pricing else False,
                necesita_revision=False,
                participa_rebate=producto_pricing.participa_rebate if producto_pricing else False,
                porcentaje_rebate=float(producto_pricing.porcentaje_rebate)
                if producto_pricing and producto_pricing.porcentaje_rebate is not None
                else PORCENTAJE_REBATE_DEFAULT,
                precio_rebate=precio_rebate,
                markup_rebate=markup_rebate,
                precio_gremio_sin_iva=precio_gremio_sin_iva,
                precio_gremio_con_iva=precio_gremio_con_iva,
                markup_gremio=markup_gremio,
                tiene_override_gremio=tiene_override_gremio,
                precio_sugerido_sin_iva=precio_sugerido_sin_iva,
                precio_sugerido_con_iva=precio_sugerido_con_iva,
                markup_sugerido_valor=markup_sugerido_valor,
                markup_sugerido_total=markup_sugerido_total,
                markup_sugerido_origen=markup_sugerido_origen,
                participa_web_transferencia=producto_pricing.participa_web_transferencia if producto_pricing else False,
                porcentaje_markup_web=float(producto_pricing.porcentaje_markup_web)
                if producto_pricing and producto_pricing.porcentaje_markup_web
                else 6.0,
                precio_web_transferencia=float(producto_pricing.precio_web_transferencia)
                if producto_pricing and producto_pricing.precio_web_transferencia
                else None,
                markup_web_real=markup_web_t,
                preservar_porcentaje_web=producto_pricing.preservar_porcentaje_web if producto_pricing else False,
                web_transf_sigue_clasica=producto_pricing.web_transf_sigue_clasica if producto_pricing else True,
                mejor_oferta_precio=mejor_oferta_precio,
                mejor_oferta_monto_rebate=mejor_oferta_monto,
                mejor_oferta_pvp_seller=mejor_oferta_pvp,
                mejor_oferta_markup=mejor_oferta_markup,
                mejor_oferta_porcentaje_rebate=mejor_oferta_porcentaje,
                mejor_oferta_fecha_hasta=mejor_oferta_fecha_hasta,
                out_of_cards=producto_pricing.out_of_cards if producto_pricing else False,
                color_marcado=(
                    colores_activo_t[producto_erp.item_id].color_ml
                    if producto_erp.item_id in colores_activo_t
                    else None
                ),
                color_marcado_tienda=(
                    colores_activo_t[producto_erp.item_id].color_tienda
                    if producto_erp.item_id in colores_activo_t
                    else None
                ),
                color_hint_global=(
                    colores_global_hint_t[producto_erp.item_id].color_tienda
                    if producto_erp.item_id in colores_global_hint_t
                    else None
                ),
                color_hint_equipo_inicial=color_hint_equipo_inicial_t,
                precio_3_cuotas=float(producto_pricing.precio_3_cuotas)
                if producto_pricing and producto_pricing.precio_3_cuotas
                else None,
                precio_6_cuotas=float(producto_pricing.precio_6_cuotas)
                if producto_pricing and producto_pricing.precio_6_cuotas
                else None,
                precio_9_cuotas=float(producto_pricing.precio_9_cuotas)
                if producto_pricing and producto_pricing.precio_9_cuotas
                else None,
                precio_12_cuotas=float(producto_pricing.precio_12_cuotas)
                if producto_pricing and producto_pricing.precio_12_cuotas
                else None,
                markup_3_cuotas=markup_3_cuotas,
                markup_6_cuotas=markup_6_cuotas,
                markup_9_cuotas=markup_9_cuotas,
                markup_12_cuotas=markup_12_cuotas,
                recalcular_cuotas_auto=producto_pricing.recalcular_cuotas_auto if producto_pricing else None,
                markup_adicional_cuotas_custom=float(producto_pricing.markup_adicional_cuotas_custom)
                if producto_pricing and producto_pricing.markup_adicional_cuotas_custom is not None
                else None,
                markup_adicional_cuotas_pvp_custom=float(producto_pricing.markup_adicional_cuotas_pvp_custom)
                if producto_pricing and producto_pricing.markup_adicional_cuotas_pvp_custom is not None
                else None,
                catalog_status=None,
                has_catalog=None,
                ppp=ppp_t.payload(),
                costo_si=costo_si_columna.payload(costo_si_by_item_t.get(producto_erp.item_id)),
                sell_in_out=sell_in_out_t,
            )
        )

    # Catalog status (reuse T-8/T-7 prefetched pubs_by_item_t)
    if productos:
        item_to_mlas = {}
        for item_id, pub_list in pubs_by_item_t.items():
            item_to_mlas[item_id] = [pub.mla for pub in pub_list]

        if all_mla_list_t:
            catalog_statuses = db.execute(
                text(
                    "SELECT mla, catalog_product_id, status, price_to_win, winner_price FROM v_ml_catalog_status_latest WHERE mla = ANY(:mla_ids)"
                ),
                {"mla_ids": all_mla_list_t},
            ).fetchall()
            mla_to_catalog = {
                mla: {
                    "status": status,
                    "price_to_win": float(ptw) if ptw else None,
                    "winner_price": float(wp) if wp else None,
                }
                for mla, _, status, ptw, wp in catalog_statuses
            }
            for producto in productos:
                if producto.item_id in item_to_mlas:
                    for mla in item_to_mlas[producto.item_id]:
                        if mla in mla_to_catalog:
                            producto.catalog_status = mla_to_catalog[mla]["status"]
                            producto.catalog_price_to_win = mla_to_catalog[mla]["price_to_win"]
                            producto.catalog_winner_price = mla_to_catalog[mla]["winner_price"]
                            producto.has_catalog = True
                            break

    # Tienda Nube
    if productos:
        item_ids = [p.item_id for p in productos]
        tn_precios = db.execute(
            text(
                "SELECT item_id, price, promotional_price, CASE WHEN promotional_price IS NOT NULL AND promotional_price > 0 THEN true ELSE false END FROM tienda_nube_productos WHERE item_id = ANY(:item_ids) AND activo = true"
            ),
            {"item_ids": item_ids},
        ).fetchall()
        tn_dict = {
            item_id: {
                "price": float(price) if price else None,
                "promotional_price": float(pp) if pp else None,
                "has_promotion": hp,
            }
            for item_id, price, pp, hp in tn_precios
        }
        for producto in productos:
            if producto.item_id in tn_dict:
                producto.tn_price = tn_dict[producto.item_id]["price"]
                producto.tn_promotional_price = tn_dict[producto.item_id]["promotional_price"]
                producto.tn_has_promotion = tn_dict[producto.item_id]["has_promotion"]

    return ProductoTiendaListResponse(total=total, page=page, page_size=page_size, productos=productos)


# The detail carries cost and every price: whoever sees products or can edit
# those prices (the same sets the price-writing endpoints accept) reads it.
PERMISOS_VER_PRODUCTO = ["productos.ver", *PERMISOS_EDITAR_PRODUCTOS_O_TIENDA]


@router.get(
    "/productos/{item_id}",
    response_model=ProductoResponse,
    dependencies=[Depends(require_algun_permiso(PERMISOS_VER_PRODUCTO))],
)
def obtener_producto(
    item_id: int,
    equipo_id: Optional[int] = None,
    # Annotated so a direct call (tests call the function) still defaults to None, not to the Query marker.
    markup_contextos: Annotated[
        Optional[str],
        Query(description="CSV of sell-in/out companion contexts: ml:<store_id>, fuera, tn. Omit/todas = global."),
    ] = None,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    result = (
        db.query(ProductoERP, ProductoPricing)
        .outerjoin(ProductoPricing, ProductoERP.item_id == ProductoPricing.item_id)
        .filter(ProductoERP.item_id == item_id)
        .first()
    )

    if not result:
        raise HTTPException(status_code=404, detail="Producto no encontrado")

    producto_erp, producto_pricing = result
    costo_ars = producto_erp.costo if producto_erp.moneda_costo == "ARS" else None

    global_layer_id_d = get_global_equipo_id(db)
    layer_activo_d = resolver_layer_activo(equipo_id, current_user, db, global_layer_id_d)
    colores_activo_d = batch_colores(db, [item_id], layer_activo_d)
    colores_global_hint_d = (
        colores_activo_d if layer_activo_d == global_layer_id_d else batch_colores(db, [item_id], global_layer_id_d)
    )
    _equipo_activo_nombre_d = None
    if layer_activo_d != global_layer_id_d:
        _equipo_activo_d = db.query(Equipo).filter(Equipo.id == layer_activo_d).first()
        _equipo_activo_nombre_d = _equipo_activo_d.nombre if _equipo_activo_d else None
    color_hint_equipo_inicial_d = _equipo_activo_nombre_d[0] if _equipo_activo_nombre_d else None

    # Importar funciones de cálculo
    from app.services.pricing_calculator import (
        obtener_tipo_cambio_actual,
        calcular_comision_ml_total,
        calcular_limpio,
        calcular_markup,
        costos_ars_de,
    )

    # PPP accumulator for this product (informational only; None-safe).
    # moneda_costo/tipo_cambio: the PPP source's currency matches
    # producto_erp.moneda_costo by construction (see costo_ppp_service.py
    # module docstring — same coslis_id=1 row) — resolve the rate the same
    # way every other conditional site in this endpoint does (only when the
    # product is USD-costed), not with an extra unconditional lookup.
    _ppp_source_d = resolver_ppp_batch(db, [item_id]).get(item_id)
    _tipo_cambio_ppp_d = obtener_tipo_cambio_actual(db, "USD") if producto_erp.moneda_costo == "USD" else None
    try:
        contextos_markup_d = parse_contextos_query(markup_contextos)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    # ONE cost read for the costo SI column, the sell in / sell out and every markup below (S13): the rate is the
    # current USD one, as the pricing context's (`build_pricing_context` reads the same `obtener_tipo_cambio_actual`).
    costo_si_d = costo_si_lote.actuales(db, [item_id], tipo_cambio=_tipo_cambio_ppp_d)
    ppp_d = MarkupCompanions(
        PppMarkups(_ppp_source_d, moneda_costo=producto_erp.moneda_costo, tipo_cambio=_tipo_cambio_ppp_d),
        resolver_sell_in_out_batch(
            db, [item_id], date.today(), contextos=contextos_markup_d, costos=costo_si_d
        ).markups(
            producto_erp,
            precio_lista_ml=producto_pricing.precio_lista_ml if producto_pricing else None,
            tipo_cambio=_tipo_cambio_ppp_d,
        ),
    )

    # Markups of the ML list (clásica: PPP companion only; instalments) and of
    # the PVP prices, with the listing's inputs -- pricing context, shipping
    # resolved per price, PVP prices from precios_ml when the product has them --
    # so both endpoints always return the same figures for the same product.
    markups_cuotas_ml = {str(cuota): None for cuota in CUOTAS_BY_PRICELIST.values()}
    markups_pvp = {pricelist_id: None for pricelist_id in PVP_PRICELIST_TO_CAMPO}
    precios_pvp_pricing = {
        pricelist_id: (getattr(producto_pricing, campo) if producto_pricing else None)
        for pricelist_id, campo in PVP_PRICELIST_TO_CAMPO.items()
    }
    precios_pvp_mostrados = pvp_precios_mostrados(
        precios_pvp_pricing, fetch_pvp_precios_ml(db, [producto_erp.item_id]).get(producto_erp.item_id)
    )
    precios_markup = []
    if producto_pricing:
        precios_markup = [(producto_pricing.precio_lista_ml, 4, "clasica")]
        precios_markup += [
            (precio, pricelist_id, cuota) for precio, pricelist_id, cuota in ml_cuota_prices(producto_pricing)
        ]
    # A PVP list whose shown price is empty keeps the markup of the stored one, as the listing does.
    precios_markup += [
        (precios_pvp_mostrados[pricelist_id] or precios_pvp_pricing[pricelist_id], pricelist_id, None)
        for pricelist_id in PVP_PRICELIST_TO_CAMPO
    ]
    precios_markup = [(precio, pl, cuota) for precio, pl, cuota in precios_markup if precio and float(precio) > 0]
    # The offers are read always: an offer needs no stored price. The pricing
    # inputs and the shipping batch only when something is priced -- a stored
    # price, or what the listing prices a rebate or an offer for (its exact
    # preconditions, so the detail never leaves empty what the listing fills).
    pubs_by_item_d, ofertas_by_mla_d, _ = cargar_ofertas_vigentes(db, [producto_erp.item_id], date.today())
    rebate_u_oferta = bool(ofertas_by_mla_d) or bool(
        producto_pricing and producto_pricing.precio_lista_ml and producto_pricing.participa_rebate
    )
    ctx_markups = None
    if precios_markup or rebate_u_oferta:
        try:
            ctx_markups = build_pricing_context(db)
            grupo_id_markups = ctx_markups.grupo_of(producto_erp.subcategoria_id)
            # Over costo SI in pesos (S13, D1; list cost without one, Q1); None = unknown: no markup. The detail's one
            # costo SI read (`costo_si_d`), converted at the pricing context's rate: never read a second time.
            costo_d = costo_si_d.get(producto_erp.item_id)
            costo_markups_ars = (
                costo_si_lote.en_pesos(costo_d.costo, costo_d.moneda, ctx_markups.tipo_cambio_usd) if costo_d else None
            )
            costo_markups = None if costo_markups_ars is None else float(costo_markups_ars)
            envio_real_markups = resolver_costos_envio_batch(db, [producto_erp.item_id], pubs_by_item=pubs_by_item_d)
        except Exception as exc:
            if rebate_u_oferta:
                # The listings fail without these inputs when they price a rebate
                # or an offer; the detail does the same, never empty figures.
                raise
            # Only the stored prices' markups need them: the detail still answers
            # with the prices and empty markups, as when one price fails.
            logger.debug("Markups no calculados para item %s: %s", producto_erp.item_id, exc)
            ctx_markups = None
            precios_markup = []

    # Best current offer and rebate: the same computation the listings run
    # (app/services/productos_pricing_view.py), with the same failures.
    oferta_d, rebate_d = MejorOferta(), Rebate()
    if ctx_markups is not None:
        resolve_envio_d = partial(resolve_envio, ctx_markups, envio_real_markups)
        pubs_d = pubs_by_item_d.get(producto_erp.item_id, [])
        oferta_d = calcular_mejor_oferta(
            ctx_markups,
            producto_erp,
            pubs_d,
            ofertas_by_mla_d,
            grupo_id_markups,
            resolve_envio_d,
            costo_ars=costo_markups,
        )
        rebate_d = calcular_rebate(
            ctx_markups, producto_erp, producto_pricing, grupo_id_markups, resolve_envio_d, costo_ars=costo_markups
        )
    if oferta_d.limpio is not None:
        ppp_d.record(PPP_KEY_MEJOR_OFERTA, oferta_d.limpio, percent=False)
    if rebate_d.limpio is not None:
        ppp_d.record(PPP_KEY_REBATE, rebate_d.limpio)
    mejor_d = mejor_oferta_out_of_cards(oferta_d, rebate_d, producto_pricing)
    if mejor_d is not oferta_d and mejor_d.limpio is not None:
        ppp_d.record(PPP_KEY_MEJOR_OFERTA, mejor_d.limpio, percent=False)

    # Markups of the ML instalments and the PVP lists (ctx_markups is set
    # whenever a price is left to price).
    if precios_markup:
        for precio_markup, pricelist_id_markup, cuota_ml in precios_markup:
            try:
                comision_base_markup = ctx_markups.comision(pricelist_id_markup, grupo_id_markups)
                if not comision_base_markup:
                    continue
                precio_float = float(precio_markup)
                comisiones_markup = calcular_comision_ml_total(
                    precio_float, comision_base_markup, producto_erp.iva, constantes=ctx_markups.constantes
                )
                envio_markup = resolve_envio(
                    ctx_markups,
                    envio_real_markups,
                    producto_erp.item_id,
                    producto_erp.envio or 0,
                    grupo_id_markups,
                    precio_float,
                )
                limpio_markup = calcular_limpio(
                    precio_float,
                    producto_erp.iva,
                    envio_markup,
                    comisiones_markup["comision_total"],
                    constantes=ctx_markups.constantes,
                )
                # Rounded to 2 decimals like every markup this endpoint returns;
                # the listing returns the raw ML instalment figure.
                markup_redondeado = (
                    round(calcular_markup(limpio_markup, costo_markups) * 100, 2) if costo_markups else None
                )
            except Exception as exc:
                # The markup stays empty, as before; leave a trace of why.
                etiqueta = f"{cuota_ml} cuotas" if cuota_ml not in (None, "clasica") else f"lista {pricelist_id_markup}"
                logger.debug("Markup de %s no calculado para item %s: %s", etiqueta, producto_erp.item_id, exc)
                continue
            if cuota_ml == "clasica":
                # The displayed clásica markup is the stored one; only its PPP companion is priced here.
                ppp_d.record(PPP_KEY_CLASICA, limpio_markup)
            elif cuota_ml:
                markups_cuotas_ml[cuota_ml] = markup_redondeado
                ppp_d.record(ppp_key_cuota_clasica(cuota_ml), limpio_markup)
            else:
                markups_pvp[pricelist_id_markup] = markup_redondeado
                cuotas_pvp = CUOTAS_BY_PRICELIST.get(PVP_TO_WEB_PRICELIST[pricelist_id_markup])
                ppp_d.record(ppp_key_pvp_cuota(str(cuotas_pvp)) if cuotas_pvp else PPP_KEY_PVP_CLASICA, limpio_markup)

    markup_pvp = markups_pvp[12]
    markup_pvp_3_cuotas = markups_pvp[18]
    markup_pvp_6_cuotas = markups_pvp[19]
    markup_pvp_9_cuotas = markups_pvp[20]
    markup_pvp_12_cuotas = markups_pvp[21]

    return ProductoResponse(
        item_id=producto_erp.item_id,
        codigo=producto_erp.codigo,
        descripcion=producto_erp.descripcion,
        marca=producto_erp.marca,
        categoria=producto_erp.categoria,
        subcategoria_id=producto_erp.subcategoria_id,
        moneda_costo=producto_erp.moneda_costo,
        costo=producto_erp.costo,
        costo_ars=costo_ars,
        iva=producto_erp.iva,
        stock=producto_erp.stock,
        precio_lista_ml=producto_pricing.precio_lista_ml if producto_pricing else None,
        # The stored markup only while the cost is known (interfaz §7), as in the listings.
        markup=(
            producto_pricing.markup_calculado
            if producto_pricing and costos_ars_de(costo_si_d).get(item_id) is not None
            else None
        ),
        usuario_modifico=None,
        fecha_modificacion=producto_pricing.fecha_modificacion if producto_pricing else None,
        tiene_precio=producto_pricing.precio_lista_ml is not None if producto_pricing else False,
        necesita_revision=False,
        participa_rebate=producto_pricing.participa_rebate if producto_pricing else False,
        porcentaje_rebate=float(producto_pricing.porcentaje_rebate)
        if producto_pricing and producto_pricing.porcentaje_rebate is not None
        else PORCENTAJE_REBATE_DEFAULT,
        precio_rebate=rebate_d.precio,
        markup_rebate=rebate_d.markup,
        participa_web_transferencia=producto_pricing.participa_web_transferencia if producto_pricing else False,
        porcentaje_markup_web=float(producto_pricing.porcentaje_markup_web)
        if producto_pricing and producto_pricing.porcentaje_markup_web
        else 6.0,
        precio_web_transferencia=float(producto_pricing.precio_web_transferencia)
        if producto_pricing and producto_pricing.precio_web_transferencia
        else None,
        markup_web_real=float(producto_pricing.markup_web_real)
        if producto_pricing and producto_pricing.markup_web_real
        else None,
        preservar_porcentaje_web=producto_pricing.preservar_porcentaje_web if producto_pricing else False,
        web_transf_sigue_clasica=producto_pricing.web_transf_sigue_clasica if producto_pricing else True,
        mejor_oferta_precio=mejor_d.precio,
        mejor_oferta_monto_rebate=mejor_d.monto_rebate,
        mejor_oferta_pvp_seller=mejor_d.pvp_seller,
        mejor_oferta_markup=mejor_d.markup,
        mejor_oferta_porcentaje_rebate=mejor_d.porcentaje_rebate,
        mejor_oferta_fecha_hasta=mejor_d.fecha_hasta,
        out_of_cards=producto_pricing.out_of_cards if producto_pricing else False,
        color_marcado=colores_activo_d[item_id].color_ml if item_id in colores_activo_d else None,
        color_hint_global=colores_global_hint_d[item_id].color_ml if item_id in colores_global_hint_d else None,
        color_hint_equipo_inicial=color_hint_equipo_inicial_d,
        precio_3_cuotas=float(producto_pricing.precio_3_cuotas)
        if producto_pricing and producto_pricing.precio_3_cuotas
        else None,
        precio_6_cuotas=float(producto_pricing.precio_6_cuotas)
        if producto_pricing and producto_pricing.precio_6_cuotas
        else None,
        precio_9_cuotas=float(producto_pricing.precio_9_cuotas)
        if producto_pricing and producto_pricing.precio_9_cuotas
        else None,
        precio_12_cuotas=float(producto_pricing.precio_12_cuotas)
        if producto_pricing and producto_pricing.precio_12_cuotas
        else None,
        markup_3_cuotas=markups_cuotas_ml["3"],
        markup_6_cuotas=markups_cuotas_ml["6"],
        markup_9_cuotas=markups_cuotas_ml["9"],
        markup_12_cuotas=markups_cuotas_ml["12"],
        recalcular_cuotas_auto=producto_pricing.recalcular_cuotas_auto if producto_pricing else None,
        markup_adicional_cuotas_custom=float(producto_pricing.markup_adicional_cuotas_custom)
        if producto_pricing and producto_pricing.markup_adicional_cuotas_custom is not None
        else None,
        markup_adicional_cuotas_pvp_custom=float(producto_pricing.markup_adicional_cuotas_pvp_custom)
        if producto_pricing and producto_pricing.markup_adicional_cuotas_pvp_custom is not None
        else None,
        # Campos PVP
        precio_pvp=float(precios_pvp_mostrados[12]) if precios_pvp_mostrados[12] else None,
        precio_pvp_3_cuotas=float(precios_pvp_mostrados[18]) if precios_pvp_mostrados[18] else None,
        precio_pvp_6_cuotas=float(precios_pvp_mostrados[19]) if precios_pvp_mostrados[19] else None,
        precio_pvp_9_cuotas=float(precios_pvp_mostrados[20]) if precios_pvp_mostrados[20] else None,
        precio_pvp_12_cuotas=float(precios_pvp_mostrados[21]) if precios_pvp_mostrados[21] else None,
        markup_pvp=markup_pvp,
        markup_pvp_3_cuotas=markup_pvp_3_cuotas,
        markup_pvp_6_cuotas=markup_pvp_6_cuotas,
        markup_pvp_9_cuotas=markup_pvp_9_cuotas,
        markup_pvp_12_cuotas=markup_pvp_12_cuotas,
        catalog_status=None,
        has_catalog=None,
        ppp=ppp_d.ppp.payload(),
        costo_si=costo_si_columna.payload(costo_si_d.get(item_id)),
        sell_in_out=ppp_d.sell_in_out.payload(),
    )


@router.get("/productos/{item_id}/pricing-stored")
def obtener_precio_stored(
    item_id: int, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)
):
    """
    Obtiene el precio_lista_ml almacenado en productos_pricing para un item_id
    """
    pricing = db.query(ProductoPricing).filter(ProductoPricing.item_id == item_id).first()

    if not pricing:
        raise HTTPException(status_code=404, detail="Precio no encontrado para este producto")

    return {
        "item_id": item_id,
        "precio_lista_ml": float(pricing.precio_lista_ml) if pricing.precio_lista_ml else None,
        "markup_calculado": float(pricing.markup_calculado) if pricing.markup_calculado else None,
    }
