from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from sqlalchemy import or_, func, and_, select, tuple_, false as sa_false
from sqlalchemy.exc import SQLAlchemyError
from typing import Optional
from app.core.database import get_db
from app.models.producto import ProductoERP, ProductoPricing
from app.models.usuario import Usuario
from app.api.deps import get_current_user
from app.api.endpoints.productos_shared import validar_ingreso
from app.services.ingresos_stock import condicion_ingreso
from app.services.costo_si import lote as costo_si_lote
from app.services.producto_banlist_filtro import excluir_baneados
from app.services.tienda_filtros import VISTA_TIENDA, FiltrosTienda, filtrar_como_tienda
from app.services.tienda_nube_filtro import aplicar_filtro_tienda_nube
from fastapi.responses import Response
import logging

from app.api.endpoints.productos_shared import (  # noqa: F401
    ExportItemIdsBody,
    ExportRebateRequest,
    solo_item_ids,
    batch_colores,
    color_slot,
    filtro_colores,
    join_color_layer,
    resolver_layer_activo,
    coerce_equipo_id,
    parsear_tiendas_oficiales_mla as _parsear_tiendas_oficiales_mla,
    build_filtro_tiendas_oficiales_mla as _build_filtro_tiendas_oficiales_mla,
)
from app.services.ml_pxq_tiers_read_service import fetch_mlas_with_pxq_tiers
from app.services.promo_filter_resolver import PromoResolverFns, select_promo_resolver
from app.services.ml_promotions_service import (
    fetch_mlas_with_active_promo_type,
    fetch_mlas_with_candidate_only,
    fetch_mlas_with_candidate_only_for_types,
    fetch_mlas_with_started,
)

logger = logging.getLogger(__name__)

router = APIRouter()

# Each price list the export modal offers, with the permission that gates it there and here.
PERMISOS_EXPORTAR = {
    "vista_actual": ("productos.exportar_vista_actual", "la vista actual"),
    "rebate": ("productos.exportar_rebate", "la lista de Rebate ML"),
    "web_transferencia": ("productos.exportar_web_transferencia", "la lista de Web Transferencia"),
    "clasica": ("productos.exportar_clasica", "la lista de precios clásica"),
    "pvp": ("productos.exportar_pvp", "la lista PVP"),
    # Tienda's lists: the modal's "Lista Gremio", "Lista Sugerido" and "Lista Tienda" (Web Transferencia) tabs.
    "lista_gremio": ("tienda.exportar_lista_gremio", "la Lista Gremio"),
    "lista_sugerido": ("tienda.exportar_lista_sugerido", "la Lista Sugerido"),
    "lista_web_transferencia": ("tienda.exportar_lista_tienda", "la Lista Web Transferencia de Tienda"),
}


# The "Fuente costo SI" cell of the vista-actual export: where the costo SI number comes from.
_FUENTE_COSTO_SI = {costo_si_lote.FUENTE_COSTO_SI: "costo SI", costo_si_lote.FUENTE_LISTA: "lista"}


def _requerir_permiso_exportar(db: Session, current_user: Usuario, tipo: str) -> None:
    """403 unless the user holds the permission of this kind of export (`PERMISOS_EXPORTAR`)."""
    from app.services.permisos_service import verificar_permiso

    codigo, lista = PERMISOS_EXPORTAR[tipo]
    if not verificar_permiso(db, current_user, codigo):
        raise HTTPException(status_code=403, detail=f"No tienes permiso para exportar {lista}")


def _cargar_precios_mlwebhook(mla_ids: list[str]) -> dict[str, float]:
    """
    Consulta ml_previews (DB webhook) para obtener el precio publicado en ML
    de un lote de MLAs. Retorna {mla_id: precio}. Si la DB no está disponible,
    retorna dict vacío sin romper el export.
    """
    from sqlalchemy import text
    from app.core.database import get_mlwebhook_engine

    result: dict[str, float] = {}
    if not mla_ids:
        return result
    try:
        engine = get_mlwebhook_engine()
        resources = [f"/items/{mla}" for mla in mla_ids]
        with engine.connect() as conn:
            rows = conn.execute(
                text("""
                    SELECT DISTINCT ON (resource) resource, price
                    FROM ml_previews
                    WHERE resource = ANY(:resources)
                      AND price IS NOT NULL
                    ORDER BY resource, last_updated DESC
                """),
                {"resources": resources},
            ).fetchall()
        for row in rows:
            mla = row.resource.replace("/items/", "")
            if row.price:
                result[mla] = float(row.price)
    except Exception as e:
        logger.warning("No se pudo consultar ml_previews para precios: %s", e)
    return result


def _apply_search_filter(query, search: Optional[str]):
    """Aplica filtro de búsqueda sobre ProductoERP (descripcion, marca, codigo).

    Soporta los mismos operadores que el listado de productos:
      - `*valor`       → termina en `valor`
      - `valor*`       → comienza con `valor`
      - `campo:valor`  → match sobre `ean`/`codigo`/`marca` (exacto) o `desc`/`descripcion` (normalizado)
      - texto plano    → contiene (normalizado: sin guiones ni espacios, case-insensitive)

    Retorna el query con el filtro aplicado, o el query original si `search` es vacío.
    """
    if not search:
        return query

    search_filter = None

    if ":" in search and not search.startswith("*") and not search.endswith("*"):
        parts = search.split(":", 1)
        if len(parts) == 2:
            field, value = parts[0].strip().lower(), parts[1].strip()
            if field in ("ean", "codigo"):
                search_filter = and_(
                    ProductoERP.codigo.isnot(None),
                    ProductoERP.codigo != "",
                    func.upper(ProductoERP.codigo) == value.upper(),
                )
            elif field == "marca":
                search_filter = and_(
                    ProductoERP.marca.isnot(None),
                    ProductoERP.marca != "",
                    func.upper(ProductoERP.marca) == value.upper(),
                )
            elif field in ("desc", "descripcion"):
                value_normalized = value.replace("-", "").replace(" ", "").upper()
                search_filter = and_(
                    ProductoERP.descripcion.isnot(None),
                    func.replace(func.replace(func.upper(ProductoERP.descripcion), "-", ""), " ", "").like(
                        f"%{value_normalized}%"
                    ),
                )
    elif search.startswith("*") and not search.endswith("*"):
        value = search[1:].upper()
        search_filter = or_(
            and_(ProductoERP.descripcion.isnot(None), func.upper(ProductoERP.descripcion).like(f"%{value}")),
            and_(ProductoERP.marca.isnot(None), func.upper(ProductoERP.marca).like(f"%{value}")),
            and_(ProductoERP.codigo.isnot(None), func.upper(ProductoERP.codigo).like(f"%{value}")),
        )
    elif search.endswith("*") and not search.startswith("*"):
        value = search[:-1].upper()
        search_filter = or_(
            and_(ProductoERP.descripcion.isnot(None), func.upper(ProductoERP.descripcion).like(f"{value}%")),
            and_(ProductoERP.marca.isnot(None), func.upper(ProductoERP.marca).like(f"{value}%")),
            and_(ProductoERP.codigo.isnot(None), func.upper(ProductoERP.codigo).like(f"{value}%")),
        )
    else:
        search_normalized = search.replace("-", "").replace(" ", "").upper()
        search_filter = or_(
            func.replace(func.replace(func.upper(ProductoERP.descripcion), "-", ""), " ", "").like(
                f"%{search_normalized}%"
            ),
            func.replace(func.replace(func.upper(ProductoERP.marca), "-", ""), " ", "").like(f"%{search_normalized}%"),
            func.replace(func.upper(ProductoERP.codigo), "-", "").like(f"%{search_normalized}%"),
        )

    if search_filter is not None:
        query = query.filter(search_filter)
    return query


def _resolve_and_fold_mlas(query, db: Session, resolver, log_context: str):
    """PR #1 bugfix (FF-2): shared MLA-set fold for promo filters, mirrored
    verbatim from `productos_listing.py::_resolve_and_fold_mlas` so all 7
    export endpoints get the same fail-closed empty-set + 503-on-resolver-
    failure behavior as `listar_productos`. A later PR (2a/2b, FF-1/FF-5)
    extracts this into `productos_shared.py` as the single shared
    implementation across list AND export — duplicating it here now is the
    deliberate "mirror /exportar-clasica, don't refactor yet" scope of PR #1.
    """
    from app.models.publicacion_ml import PublicacionML

    try:
        mlas = resolver()
    except (RuntimeError, SQLAlchemyError) as exc:
        logger.warning("%s no disponible: %s", log_context, exc)
        raise HTTPException(
            status_code=503,
            detail="Filtro de promociones no disponible temporalmente",
        ) from exc

    if not mlas:
        # EMPTY-SET GUARD: zero matching MLAs => zero products, never the
        # unfiltered catalog.
        return query.filter(sa_false())

    items_subquery = db.query(PublicacionML.item_id).filter(PublicacionML.mla.in_(mlas)).distinct().scalar_subquery()
    return query.filter(ProductoERP.item_id.in_(items_subquery))


def _apply_promo_filters(
    query,
    db: Session,
    promo_tipos: Optional[str],
    promo_estado: Optional[str],
    con_promo_aplicada: Optional[bool],
    con_promo_sin_aplicar: Optional[bool],
):
    """FF-2 bugfix: wires the same `select_promo_resolver` decision table
    `listar_productos` uses into every export endpoint — previously entirely
    absent here (0 matches per the spec's `rg` baseline)."""
    if promo_estado is not None and promo_estado not in ("disponible", "aplicada", "sin_aplicar"):
        raise HTTPException(
            status_code=422,
            detail="promo_estado inválido: debe ser 'disponible', 'aplicada' o 'sin_aplicar'",
        )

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
    return query


def _apply_pxq_filter(query, db: Session, con_pxq: Optional[bool]):
    """Wires the LISTADO's "con precios mayoristas" filter into the exports.

    Same fail-CLOSED contract as the promo filters next door: an export that
    silently widens its set is a spreadsheet someone prices from, so an
    unreachable mlwebhook 503s instead of exporting the catalog. Only `True`
    narrows (presence toggle, mirrors `listar_productos`).
    """
    if not con_pxq:
        return query
    return _resolve_and_fold_mlas(
        query,
        db,
        fetch_mlas_with_pxq_tiers,
        "Filtro precios mayoristas (PxQ)",
    )


def _apply_con_mla_filter(query, db: Session, con_mla: Optional[bool]):
    """FF-3 bugfix: 'con MLA / sin MLA' filter, mirrored from
    `listar_productos` (previously missing on every export endpoint, and
    declared-but-unused on `/exportar-clasica`)."""
    if con_mla is None:
        return query

    from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado
    from app.models.item_sin_mla_banlist import ItemSinMLABanlist

    items_con_mla_subquery = (
        db.query(MercadoLibreItemPublicado.item_id)
        .filter(MercadoLibreItemPublicado.mlp_id.isnot(None))
        .distinct()
        .subquery()
    )
    if con_mla:
        return query.filter(ProductoERP.item_id.in_(select(items_con_mla_subquery.c.item_id)))

    items_en_banlist_subquery = db.query(ItemSinMLABanlist.item_id).subquery()
    return query.filter(
        ~ProductoERP.item_id.in_(select(items_con_mla_subquery.c.item_id)),
        ~ProductoERP.item_id.in_(select(items_en_banlist_subquery.c.item_id)),
    )


def _apply_estado_mla_filter(query, db: Session, estado_mla: Optional[str]):
    """FF-3 bugfix: 'activa'/'pausada' MLA-state filter, mirrored from
    `listar_productos` / `/exportar-clasica` (single implementation reused by
    every endpoint, rather than the per-endpoint copies this replaces)."""
    if not estado_mla:
        return query

    from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado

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
    if estado_mla == "activa":
        return query.filter(ProductoERP.item_id.in_(select(items_activos_subquery.c.item_id)))

    if estado_mla == "pausada":
        items_con_publis = (
            db.query(MercadoLibreItemPublicado.item_id)
            .filter(MercadoLibreItemPublicado.mlp_id.isnot(None))
            .distinct()
            .subquery()
        )
        return query.filter(
            ProductoERP.item_id.in_(select(items_con_publis.c.item_id)),
            ~ProductoERP.item_id.in_(select(items_activos_subquery.c.item_id)),
        )

    return query


def _apply_nuevos_7_dias_filter(query, nuevos_ultimos_7_dias: Optional[bool]):
    """FF-3 bugfix: 'created in the last 7 days' filter, mirrored from
    `listar_productos`."""
    if not nuevos_ultimos_7_dias:
        return query

    from datetime import UTC, datetime, timedelta

    fecha_limite = datetime.now(UTC) - timedelta(days=7)
    return query.filter(ProductoERP.fecha_sync >= fecha_limite)


def _apply_ingreso_filter(query, ingreso: Optional[str], ingreso_dias: Optional[int]):
    """D3d: Nuevos ingresos / Reingresos of the last `ingreso_dias` days, as the list (`listar_productos`)."""
    if not validar_ingreso(ingreso):
        return query
    return query.filter(condicion_ingreso(ProductoERP.item_id, ingreso, ingreso_dias))


@router.post("/productos/exportar-rebate")
def exportar_rebate(
    request: ExportRebateRequest, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)
):
    """Exporta productos con rebate a Excel. Con `item_ids`, exactamente esos productos (no combina con `filtros`)."""
    _requerir_permiso_exportar(db, current_user, "rebate")
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment
    from datetime import datetime, date
    from calendar import monthrange
    from io import BytesIO
    from fastapi.responses import StreamingResponse
    from app.models.publicacion_ml import PublicacionML
    from app.models.mla_banlist import MLABanlist
    from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado

    # Obtener MLAs baneados
    mlas_baneados = db.query(MLABanlist.mla).filter(MLABanlist.activo == True).all()
    mlas_baneados_set = {mla[0] for mla in mlas_baneados}

    # Filtro de tiendas oficiales (MLA): parsear CSV una sola vez al inicio.
    # `tiendas_oficiales` (plural) opera a nivel MLA, distinto de filtros["tienda_oficial"]
    # (singular, scope producto). Si parser devuelve None → no aplica filtro.
    parsed_tiendas_oficiales = _parsear_tiendas_oficiales_mla(request.tiendas_oficiales)
    filtro_tiendas_oficiales_mla = (
        _build_filtro_tiendas_oficiales_mla(parsed_tiendas_oficiales) if parsed_tiendas_oficiales is not None else None
    )
    # Subquery de MLAs (mlp_publicationID) permitidos. Se usa en .filter(PublicacionML.mla.in_(...))
    # porque la query primaria de Rebate es sobre PublicacionML, no sobre MercadoLibreItemPublicado.
    subq_mlas_permitidos = None
    if filtro_tiendas_oficiales_mla is not None:
        subq_mlas_permitidos = (
            db.query(MercadoLibreItemPublicado.mlp_publicationID)
            .filter(
                filtro_tiendas_oficiales_mla,
                MercadoLibreItemPublicado.mlp_publicationID.isnot(None),
            )
            .subquery()
        )

    # Fechas por defecto
    hoy = date.today()
    fecha_desde = request.fecha_desde
    fecha_hasta = request.fecha_hasta
    if not fecha_desde:
        fecha_desde = hoy.strftime("%Y-%m-%d")
    if not fecha_hasta:
        ultimo_dia = monthrange(hoy.year, hoy.month)[1]
        fecha_hasta = f"{hoy.year}-{hoy.month:02d}-{ultimo_dia:02d}"

    # Determinar pricelist_id según tipo_cuotas
    pricelist_map = {"clasica": 4, "3": 17, "6": 14, "9": 13, "12": 23}
    pricelist_id = pricelist_map.get(request.tipo_cuotas, 4)

    # Mapeo lista web → PVP equivalente para buscar MLAs en ambas listas
    pvp_equivalente_map = {"clasica": 12, "3": 18, "6": 19, "9": 20, "12": 21}
    pricelist_pvp_equivalente = pvp_equivalente_map.get(request.tipo_cuotas)

    # Construir query con filtros
    layer_activo = resolver_layer_activo(coerce_equipo_id(request.filtros), current_user, db)
    query = (
        db.query(ProductoERP, ProductoPricing)
        .join(ProductoPricing, ProductoERP.item_id == ProductoPricing.item_id)
        .filter(ProductoPricing.participa_rebate == True, ProductoPricing.out_of_cards != True)
    )
    query = join_color_layer(query, layer_activo)
    query = solo_item_ids(query, request.item_ids)

    # Aplicar filtros si existen
    if request.filtros:
        filtros = request.filtros

        query = _apply_search_filter(query, filtros.get("search"))

        if filtros.get("con_stock") is not None:
            query = query.filter(ProductoERP.stock > 0 if filtros["con_stock"] else ProductoERP.stock == 0)

        if filtros.get("con_precio") is not None:
            if filtros["con_precio"]:
                query = query.filter(ProductoPricing.precio_lista_ml.isnot(None))
            else:
                query = query.filter(ProductoPricing.precio_lista_ml.is_(None))

        if filtros.get("marcas"):
            marcas_list = [m.strip().upper() for m in filtros["marcas"].split(",")]
            query = query.filter(func.upper(ProductoERP.marca).in_(marcas_list))

        if filtros.get("subcategorias"):
            subcat_list = [int(s.strip()) for s in filtros["subcategorias"].split(",")]
            query = query.filter(ProductoERP.subcategoria_id.in_(subcat_list))

        if filtros.get("con_oferta") is not None:
            # Filtro de oferta si es necesario
            pass

        if filtros.get("con_web_transf") is not None:
            if filtros["con_web_transf"]:
                query = query.filter(ProductoPricing.participa_web_transferencia == True)
            else:
                query = query.filter(
                    or_(
                        ProductoPricing.participa_web_transferencia == False,
                        ProductoPricing.participa_web_transferencia.is_(None),
                    )
                )

        # Filtro de colores (lee del layer de equipo activo, ver productos_shared)
        query = filtro_colores(query, filtros.get("colores"), color_slot(None))

        if filtros.get("pms"):
            from app.models.marca_pm import MarcaPM

            pms_ids = [int(pm) for pm in filtros["pms"].split(",")]
            pares_pm = db.query(MarcaPM.marca, MarcaPM.categoria).filter(MarcaPM.usuario_id.in_(pms_ids)).all()
            if pares_pm:
                pares_upper = [(m.upper(), c.upper()) for m, c in pares_pm]
                query = query.filter(
                    tuple_(func.upper(ProductoERP.marca), func.upper(ProductoERP.categoria)).in_(pares_upper)
                )
            else:
                query = query.filter(ProductoERP.item_id == -1)

        if filtros.get("con_rebate") is not None:
            if filtros["con_rebate"]:
                query = query.filter(ProductoPricing.participa_rebate == True)
            else:
                query = query.filter(
                    or_(ProductoPricing.participa_rebate == False, ProductoPricing.participa_rebate.is_(None))
                )

        if filtros.get("out_of_cards") is not None:
            if filtros["out_of_cards"]:
                query = query.filter(ProductoPricing.out_of_cards == True)
            else:
                query = query.filter(or_(ProductoPricing.out_of_cards == False, ProductoPricing.out_of_cards.is_(None)))

        if filtros.get("markup_clasica_positivo") is not None:
            if filtros["markup_clasica_positivo"]:
                query = query.filter(ProductoPricing.markup > 0)
            else:
                query = query.filter(ProductoPricing.markup <= 0)

        if filtros.get("markup_rebate_positivo") is not None:
            if filtros["markup_rebate_positivo"]:
                query = query.filter(ProductoPricing.markup_rebate > 0)
            else:
                query = query.filter(ProductoPricing.markup_rebate <= 0)

        if filtros.get("markup_oferta_positivo") is not None:
            if filtros["markup_oferta_positivo"]:
                query = query.filter(ProductoPricing.mejor_oferta_markup > 0)
            else:
                query = query.filter(ProductoPricing.mejor_oferta_markup <= 0)

        if filtros.get("markup_web_transf_positivo") is not None:
            if filtros["markup_web_transf_positivo"]:
                query = query.filter(ProductoPricing.markup_web_real > 0)
            else:
                query = query.filter(ProductoPricing.markup_web_real <= 0)

        # Filtros de auditoría
        if (
            filtros.get("audit_usuarios")
            or filtros.get("audit_tipos_accion")
            or filtros.get("audit_fecha_desde")
            or filtros.get("audit_fecha_hasta")
        ):
            from app.models.auditoria import Auditoria, es_de_producto

            # Subquery para obtener item_ids que cumplen con los filtros de auditoría
            audit_query = db.query(Auditoria.item_id).filter(es_de_producto()).distinct()

            if filtros.get("audit_usuarios"):
                usuarios_ids = [int(u) for u in filtros["audit_usuarios"].split(",")]
                audit_query = audit_query.filter(Auditoria.usuario_id.in_(usuarios_ids))

            if filtros.get("audit_tipos_accion"):
                tipos_list = filtros["audit_tipos_accion"].split(",")
                audit_query = audit_query.filter(Auditoria.tipo_accion.in_(tipos_list))

            if filtros.get("audit_fecha_desde"):
                from datetime import datetime, timedelta

                try:
                    fecha_desde_dt = datetime.strptime(filtros["audit_fecha_desde"], "%Y-%m-%d %H:%M:%S")
                except ValueError:
                    try:
                        fecha_desde_dt = datetime.strptime(filtros["audit_fecha_desde"], "%Y-%m-%d %H:%M")
                    except ValueError:
                        try:
                            fecha_desde_dt = datetime.strptime(filtros["audit_fecha_desde"], "%Y-%m-%d")
                        except ValueError:
                            from datetime import date

                            fecha_desde_dt = datetime.combine(date.today(), datetime.min.time())

                # Convertir de hora local (ART = UTC-3) a UTC sumando 3 horas
                fecha_desde_dt = fecha_desde_dt + timedelta(hours=3)
                audit_query = audit_query.filter(Auditoria.fecha >= fecha_desde_dt)

            if filtros.get("audit_fecha_hasta"):
                from datetime import datetime, timedelta

                try:
                    fecha_hasta_dt = datetime.strptime(filtros["audit_fecha_hasta"], "%Y-%m-%d %H:%M:%S")
                except ValueError:
                    try:
                        fecha_hasta_dt = datetime.strptime(filtros["audit_fecha_hasta"], "%Y-%m-%d %H:%M")
                    except ValueError:
                        try:
                            fecha_hasta_dt = datetime.strptime(filtros["audit_fecha_hasta"], "%Y-%m-%d")
                            fecha_hasta_dt = fecha_hasta_dt.replace(hour=23, minute=59, second=59)
                        except ValueError:
                            from datetime import date

                            fecha_hasta_dt = datetime.combine(date.today(), datetime.max.time())

                # Convertir de hora local (ART = UTC-3) a UTC sumando 3 horas
                fecha_hasta_dt = fecha_hasta_dt + timedelta(hours=3)
                audit_query = audit_query.filter(Auditoria.fecha <= fecha_hasta_dt)

            item_ids_auditados = [item_id for (item_id,) in audit_query.all()]
            if item_ids_auditados:
                query = query.filter(ProductoERP.item_id.in_(item_ids_auditados))
            else:
                # Si no hay items que cumplan con los filtros de auditoría, no devolver nada
                query = query.filter(ProductoERP.item_id == -1)

        # Filtro de estado de publicaciones MLA (FF-3: ahora vía el helper
        # compartido en lugar de una copia inline).
        query = _apply_estado_mla_filter(query, db, filtros.get("estado_mla"))

        # FF-2/FF-3 bugfix: promo_tipos/promo_estado/con_promo_aplicada/
        # con_promo_sin_aplicar, con_mla y nuevos_ultimos_7_dias faltaban por
        # completo en este endpoint (0 matches per el baseline de spec FF-2).
        query = _apply_promo_filters(
            query,
            db,
            filtros.get("promo_tipos"),
            filtros.get("promo_estado"),
            filtros.get("con_promo_aplicada"),
            filtros.get("con_promo_sin_aplicar"),
        )
        query = _apply_pxq_filter(query, db, filtros.get("con_pxq"))
        query = _apply_con_mla_filter(query, db, filtros.get("con_mla"))
        query = _apply_nuevos_7_dias_filter(query, filtros.get("nuevos_ultimos_7_dias"))
        query = _apply_ingreso_filter(query, filtros.get("ingreso"), filtros.get("ingreso_dias"))

    # Filtro de estado_mla directo del request (fuera del dict filtros) — el
    # helper compartido reemplaza la segunda copia inline de este mismo bloque.
    if request.estado_mla:
        query = _apply_estado_mla_filter(query, db, request.estado_mla)

    productos = query.all()

    # Crear Excel
    wb = Workbook()
    ws = wb.active
    ws.title = "Rebate Export"

    # Headers
    if request.formato == "nuevo":
        headers = [
            "MLA",
            "",
            "",
            "",
            "TIPO DE OFERTA",
            "DESDE",
            "HASTA",
            "PVP LLENO",
            "PVP SELLER",
        ]
    else:
        # Formato tradicional (original)
        headers = [
            "REBATE",
            "MARCA",
            "DESDE",
            "HASTA",
            "TIPO DE OFERTA",
            "CATEGORÍA",
            "DESCRIPCIÓN DE LA PUBLICACIÓN",
            "TIPO DE PUBLICACIÓN",
            "STOCK",
            "FULL",
            "MLAs",
            "PVP LLENO",
            "PVP SELLER",
        ]

    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal="center")

    # Header columna T para formato nuevo
    if request.formato == "nuevo":
        cell = ws.cell(row=1, column=20, value="REBATE %")
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal="center")

    # Precargar todos los MLA IDs de los productos del export para fallback batch a ml_previews
    item_ids_export = [p[0].item_id for p in productos]
    all_mla_ids = [
        mla_id
        for (mla_id,) in db.query(PublicacionML.mla)
        .filter(PublicacionML.item_id.in_(item_ids_export), PublicacionML.activo == True)
        .all()
    ]
    mlwebhook_prices: dict[str, float] | None = None  # lazy: se carga solo si se necesita

    # Datos
    row = 2
    for producto_erp, producto_pricing in productos:
        # Buscar MLAs de la lista seleccionada
        query_mlas = db.query(PublicacionML).filter(
            PublicacionML.item_id == producto_erp.item_id,
            PublicacionML.pricelist_id == pricelist_id,
            PublicacionML.activo == True,
        )
        if subq_mlas_permitidos is not None:
            query_mlas = query_mlas.filter(PublicacionML.mla.in_(select(subq_mlas_permitidos)))
        mlas = query_mlas.all()

        # Para cuotas: también traer MLAs de la pricelist PVP equivalente y unificar
        if pricelist_pvp_equivalente:
            query_mlas_pvp = db.query(PublicacionML).filter(
                PublicacionML.item_id == producto_erp.item_id,
                PublicacionML.pricelist_id == pricelist_pvp_equivalente,
                PublicacionML.activo == True,
            )
            if subq_mlas_permitidos is not None:
                query_mlas_pvp = query_mlas_pvp.filter(PublicacionML.mla.in_(select(subq_mlas_permitidos)))
            mlas_pvp = query_mlas_pvp.all()
            # Deduplicar por MLA (el código MLA es único, priorizar el de cuotas)
            mlas_existentes = {m.mla for m in mlas}
            for m in mlas_pvp:
                if m.mla not in mlas_existentes:
                    mlas.append(m)
                    mlas_existentes.add(m.mla)

        # Si no tiene MLAs, skip
        if not mlas:
            continue

        # Obtener precio de la lista seleccionada de PrecioML
        from app.models.precio_ml import PrecioML

        precio_lista = (
            db.query(PrecioML)
            .filter(PrecioML.item_id == producto_erp.item_id, PrecioML.pricelist_id == pricelist_id)
            .first()
        )

        precio_pricelist = float(precio_lista.precio) if precio_lista and precio_lista.precio else 0

        # También obtener precio de la pricelist PVP equivalente (para MLAs que vengan de PVP)
        precio_pricelist_pvp = 0
        if pricelist_pvp_equivalente:
            precio_lista_pvp = (
                db.query(PrecioML)
                .filter(PrecioML.item_id == producto_erp.item_id, PrecioML.pricelist_id == pricelist_pvp_equivalente)
                .first()
            )
            precio_pricelist_pvp = float(precio_lista_pvp.precio) if precio_lista_pvp and precio_lista_pvp.precio else 0

        # NO skipear acá: si precios_ml no tiene registro, el fallback por MLA
        # (mlp_lastPriceInformedByML) más abajo resuelve el PVP LLENO real de ML

        porcentaje_rebate = float(producto_pricing.porcentaje_rebate or 3.8)

        if pricelist_id == 4:
            # Clásica: necesita precio_lista_ml como base
            if not producto_pricing.precio_lista_ml:
                continue
            precio_base = float(producto_pricing.precio_lista_ml)
            # PVP SELLER = precio_lista_ml / (1 - rebate%)
            pvp_seller = precio_base / (1 - porcentaje_rebate / 100)
            # PVP LLENO se determina por MLA (web o pvp) más abajo
        else:
            # Cuotas: usar el precio editado de la columna de cuotas (ProductoPricing)
            # como base para PVP SELLER, y el precio de la pricelist (PrecioML) como PVP LLENO
            cuotas_campo_map = {
                "3": "precio_3_cuotas",
                "6": "precio_6_cuotas",
                "9": "precio_9_cuotas",
                "12": "precio_12_cuotas",
            }
            campo_cuota = cuotas_campo_map.get(request.tipo_cuotas)
            precio_cuota_editado = float(getattr(producto_pricing, campo_cuota, None) or 0) if campo_cuota else 0

            if precio_cuota_editado == 0:
                # Si no tiene precio de cuota editado, skip este producto
                continue

            porcentaje_cuotas = (
                request.porcentaje_rebate_override
                if request.porcentaje_rebate_override is not None
                else porcentaje_rebate
            )
            # PVP SELLER = precio editado de cuotas / (1 - rebate%)
            pvp_seller = precio_cuota_editado / (1 - porcentaje_cuotas / 100)

        # Una fila por cada MLA (excluyendo los baneados)
        for mla in mlas:
            # Saltar si el MLA está en la banlist
            if mla.mla in mlas_baneados_set:
                continue

            # Determinar PVP LLENO según la pricelist del MLA (con fallback)
            es_mla_pvp = pricelist_pvp_equivalente and mla.pricelist_id == pricelist_pvp_equivalente
            if es_mla_pvp:
                precio_base_lleno = precio_pricelist_pvp if precio_pricelist_pvp > 0 else precio_pricelist
            else:
                precio_base_lleno = precio_pricelist if precio_pricelist > 0 else precio_pricelist_pvp

            # Fallback: si no hay PrecioML para ninguna lista, usar el precio real del MLA
            if precio_base_lleno == 0:
                # 1) Intentar desde tb_mercadolibre_items_publicados
                mla_publicado = (
                    db.query(MercadoLibreItemPublicado)
                    .filter(MercadoLibreItemPublicado.mlp_publicationID == mla.mla)
                    .first()
                )
                if mla_publicado and mla_publicado.mlp_lastPriceInformedByML:
                    precio_base_lleno = float(mla_publicado.mlp_lastPriceInformedByML)

            if precio_base_lleno == 0:
                # 2) Intentar desde ml_previews (DB webhook) — precio real publicado en ML
                if mlwebhook_prices is None:
                    mlwebhook_prices = _cargar_precios_mlwebhook(all_mla_ids)
                precio_webhook = mlwebhook_prices.get(mla.mla, 0)
                if precio_webhook > 0:
                    precio_base_lleno = precio_webhook

            if pricelist_id == 4:
                pvp_lleno = precio_base_lleno
            else:
                offset_lleno = request.offset_pvp_lleno if request.offset_pvp_lleno is not None else 0
                pvp_lleno = precio_base_lleno * (1 + offset_lleno / 100)

            # Si no hay PVP LLENO válido para este MLA, skip
            if not pvp_lleno or pvp_lleno == 0:
                continue

            if request.formato == "nuevo":
                # Formato DXI (9 columnas + col T = rebate%)
                ws.cell(row=row, column=1, value=mla.mla)
                ws.cell(row=row, column=2, value="")
                ws.cell(row=row, column=3, value="")
                ws.cell(row=row, column=4, value="")
                ws.cell(row=row, column=5, value="DxI")
                ws.cell(row=row, column=6, value=fecha_desde)
                ws.cell(row=row, column=7, value=fecha_hasta)
                ws.cell(row=row, column=8, value=round(pvp_lleno, 2))
                ws.cell(row=row, column=9, value=round(pvp_seller, 2))
                # Columna T (20): porcentaje de rebate formateado (ej: "3,80%")
                rebate_mostrar = porcentaje_cuotas if pricelist_id != 4 else porcentaje_rebate
                ws.cell(row=row, column=20, value=f"{rebate_mostrar:.2f}%".replace(".", ","))
            else:
                # Formato tradicional
                rebate_mostrar = porcentaje_cuotas if pricelist_id != 4 else porcentaje_rebate
                ws.cell(row=row, column=1, value=f"{rebate_mostrar}%")
                ws.cell(row=row, column=2, value=producto_erp.marca or "")
                ws.cell(row=row, column=3, value=fecha_desde)
                ws.cell(row=row, column=4, value=fecha_hasta)
                ws.cell(row=row, column=5, value="DxI")
                ws.cell(row=row, column=6, value="")  # Categoría vacía
                ws.cell(row=row, column=7, value=mla.item_title or producto_erp.descripcion or "")
                ws.cell(row=row, column=8, value="Clásica" if pricelist_id == 4 else f"{request.tipo_cuotas} Cuotas")
                ws.cell(row=row, column=9, value=producto_erp.stock)
                ws.cell(row=row, column=10, value="FALSE")
                ws.cell(row=row, column=11, value=mla.mla)
                ws.cell(row=row, column=12, value=pvp_lleno)
                ws.cell(row=row, column=13, value=round(pvp_seller, 2))

            row += 1

    # Ocultar columnas vacías J-S (10 a 19) en formato nuevo
    if request.formato == "nuevo":
        for col_letter in ["J", "K", "L", "M", "N", "O", "P", "Q", "R", "S"]:
            ws.column_dimensions[col_letter].hidden = True

    # Guardar en memoria
    output = BytesIO()
    wb.save(output)
    output.seek(0)

    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=rebate_export_{hoy.strftime('%Y%m%d')}.xlsx"},
    )


@router.api_route("/exportar-web-transferencia", methods=["GET", "POST"])
def exportar_web_transferencia(
    porcentaje_adicional: float = Query(0, description="Porcentaje adicional a sumar"),
    currency_id: int = Query(1, description="ID de moneda: 1=ARS, 2=USD"),
    offset_dolar: float = Query(0, description="Offset en pesos para ajustar el dólar"),
    redondear: bool = Query(True, description="Redondear precios ARS a múltiplo de 10"),
    search: Optional[str] = None,
    con_stock: Optional[bool] = None,
    con_precio: Optional[bool] = None,
    marcas: Optional[str] = None,
    subcategorias: Optional[str] = None,
    con_rebate: Optional[bool] = None,
    con_oferta: Optional[bool] = None,
    con_web_transf: Optional[bool] = None,
    tiendanube_con_descuento: Optional[bool] = None,
    tiendanube_sin_descuento: Optional[bool] = None,
    tiendanube_no_publicado: Optional[bool] = None,
    markup_clasica_positivo: Optional[bool] = None,
    markup_rebate_positivo: Optional[bool] = None,
    markup_oferta_positivo: Optional[bool] = None,
    markup_web_transf_positivo: Optional[bool] = None,
    out_of_cards: Optional[bool] = None,
    colores: Optional[str] = None,
    pms: Optional[str] = None,
    audit_usuarios: Optional[str] = None,
    audit_tipos_accion: Optional[str] = None,
    audit_fecha_desde: Optional[str] = None,
    audit_fecha_hasta: Optional[str] = None,
    con_mla: Optional[bool] = None,
    estado_mla: Optional[str] = None,
    nuevos_ultimos_7_dias: Optional[bool] = None,
    ingreso: Optional[str] = None,
    ingreso_dias: Optional[int] = None,
    con_pxq: Optional[bool] = None,
    promo_tipos: Optional[str] = None,
    promo_estado: Optional[str] = None,
    con_promo_aplicada: Optional[bool] = None,
    con_promo_sin_aplicar: Optional[bool] = None,
    equipo_id: Optional[int] = None,
    vista: Optional[str] = None,  # "tienda": the Tienda list's filters (`tienda_filtros`)
    body: Optional[ExportItemIdsBody] = None,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    """Exporta precios de Web Transferencia en formato Excel con filtros opcionales. Por POST, `body.item_ids` acota
    a esos productos (`ExportItemIdsBody`)."""
    _requerir_permiso_exportar(db, current_user, "web_transferencia")
    from io import BytesIO
    from openpyxl import Workbook
    from app.models.tipo_cambio import TipoCambio

    layer_activo = resolver_layer_activo(equipo_id, current_user, db)

    # Obtener productos con precio web transferencia
    query = (
        db.query(ProductoERP.item_id, ProductoERP.codigo, ProductoPricing.precio_web_transferencia)
        .join(ProductoPricing, ProductoERP.item_id == ProductoPricing.item_id)
        .filter(
            ProductoPricing.participa_web_transferencia == True, ProductoPricing.precio_web_transferencia.isnot(None)
        )
    )
    query = join_color_layer(query, layer_activo)
    query = solo_item_ids(query, body.item_ids if body else None)
    if (body.item_ids if body else None) is None:  # the list hides them; an explicit set is exactly itself
        query = excluir_baneados(query)
    if vista == VISTA_TIENDA and (body.item_ids if body else None) is None:
        # From Tienda: exactly the products the Tienda list shows, through the list's own filters (#2438).
        # The list's filters are all in that scope, so the Productos filters below must not apply again.
        query = filtrar_como_tienda(
            query,
            db,
            current_user,
            FiltrosTienda.desde_parametros(
                dict(
                    search=search,
                    con_stock=con_stock,
                    con_precio=con_precio,
                    marcas=marcas,
                    subcategorias=subcategorias,
                    con_rebate=con_rebate,
                    con_oferta=con_oferta,
                    con_web_transf=con_web_transf,
                    tiendanube_con_descuento=tiendanube_con_descuento,
                    tiendanube_sin_descuento=tiendanube_sin_descuento,
                    tiendanube_no_publicado=tiendanube_no_publicado,
                    markup_clasica_positivo=markup_clasica_positivo,
                    markup_rebate_positivo=markup_rebate_positivo,
                    markup_oferta_positivo=markup_oferta_positivo,
                    markup_web_transf_positivo=markup_web_transf_positivo,
                    out_of_cards=out_of_cards,
                    colores=colores,
                    pms=pms,
                    audit_usuarios=audit_usuarios,
                    audit_tipos_accion=audit_tipos_accion,
                    audit_fecha_desde=audit_fecha_desde,
                    audit_fecha_hasta=audit_fecha_hasta,
                    con_mla=con_mla,
                    estado_mla=estado_mla,
                    nuevos_ultimos_7_dias=nuevos_ultimos_7_dias,
                    ingreso=validar_ingreso(ingreso),
                    ingreso_dias=ingreso_dias,
                )
            ),
            equipo_id,
        )
        search = con_stock = con_precio = marcas = subcategorias = None
        con_rebate = con_oferta = con_web_transf = out_of_cards = colores = pms = None
        tiendanube_con_descuento = tiendanube_sin_descuento = tiendanube_no_publicado = None
        markup_clasica_positivo = markup_rebate_positivo = markup_oferta_positivo = None
        markup_web_transf_positivo = con_mla = estado_mla = nuevos_ultimos_7_dias = ingreso = None
        audit_usuarios = audit_tipos_accion = audit_fecha_desde = audit_fecha_hasta = None

    # FILTRADO POR AUDITORÍA (igual que en el listado principal)
    if audit_usuarios or audit_tipos_accion or audit_fecha_desde or audit_fecha_hasta:
        from app.models.auditoria import Auditoria, es_de_producto
        from datetime import datetime

        # Construir filtros de auditoría base
        filtros_audit = [Auditoria.item_id.isnot(None), es_de_producto()]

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
                        from datetime import date

                        fecha_desde_dt = datetime.combine(date.today(), datetime.min.time())

            # Convertir de hora local (ART = UTC-3) a UTC sumando 3 horas
            from datetime import timedelta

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
                        from datetime import date

                        fecha_hasta_dt = datetime.combine(date.today(), datetime.max.time())

            # Convertir de hora local (ART = UTC-3) a UTC sumando 3 horas
            from datetime import timedelta

            fecha_hasta_dt = fecha_hasta_dt + timedelta(hours=3)

            filtros_audit.append(Auditoria.fecha <= fecha_hasta_dt)

        # Obtener productos que tienen auditorías cumpliendo los criterios
        audit_query = db.query(Auditoria.item_id).filter(and_(*filtros_audit))
        item_ids_audit = [item_id for (item_id,) in audit_query.distinct().all()]

        if item_ids_audit:
            query = query.filter(ProductoERP.item_id.in_(item_ids_audit))
        else:
            # Si no hay productos con las auditorías filtradas, retornar vacío
            wb = Workbook()
            ws = wb.active
            ws.append(["No se encontraron productos con los filtros aplicados"])
            output = BytesIO()
            wb.save(output)
            output.seek(0)
            return Response(
                content=output.getvalue(),
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": "attachment; filename=web_transferencia_vacia.xlsx"},
            )

    # Aplicar filtros básicos
    query = _apply_search_filter(query, search)

    if con_stock:
        query = query.filter(ProductoERP.stock > 0)

    if con_precio:
        query = query.filter(ProductoPricing.precio_lista_ml.isnot(None))

    if marcas:
        marcas_list = [m.strip().upper() for m in marcas.split(",")]
        query = query.filter(func.upper(ProductoERP.marca).in_(marcas_list))

    if subcategorias:
        subcats_list = [int(s) for s in subcategorias.split(",")]
        query = query.filter(ProductoERP.subcategoria_id.in_(subcats_list))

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
            # Si el PM no tiene marcas asignadas, no hay productos
            wb = Workbook()
            ws = wb.active
            ws.append(["No hay productos para los PMs seleccionados"])
            output = BytesIO()
            wb.save(output)
            output.seek(0)
            return Response(
                content=output.getvalue(),
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": "attachment; filename=web_transferencia_vacia.xlsx"},
            )

    # Filtro por colores (lee del layer de equipo activo, ver productos_shared)
    query = filtro_colores(query, colores, color_slot(None))

    # Filtros booleanos avanzados
    if con_rebate is not None:
        if con_rebate:
            query = query.filter(ProductoPricing.participa_rebate == True)
        else:
            query = query.filter(
                or_(ProductoPricing.participa_rebate == False, ProductoPricing.participa_rebate.is_(None))
            )

    if con_oferta is not None:
        # Este filtro requiere join con ofertas, se aplicará después
        pass

    if out_of_cards is not None:
        if out_of_cards:
            query = query.filter(ProductoPricing.out_of_cards == True)
        else:
            query = query.filter(or_(ProductoPricing.out_of_cards == False, ProductoPricing.out_of_cards.is_(None)))

    # Filtros de Tienda Nube: the Tienda list's own predicate (tienda_nube_productos)
    query = aplicar_filtro_tienda_nube(
        query, tiendanube_con_descuento, tiendanube_sin_descuento, tiendanube_no_publicado
    )

    # Filtro de estado de publicaciones MLA (FF-3: helper compartido).
    query = _apply_estado_mla_filter(query, db, estado_mla)

    # FF-2/FF-3 bugfix: promo_tipos/promo_estado/con_promo_aplicada/
    # con_promo_sin_aplicar, con_mla y nuevos_ultimos_7_dias faltaban por
    # completo en este endpoint.
    query = _apply_promo_filters(query, db, promo_tipos, promo_estado, con_promo_aplicada, con_promo_sin_aplicar)
    query = _apply_pxq_filter(query, db, con_pxq)
    query = _apply_con_mla_filter(query, db, con_mla)
    query = _apply_nuevos_7_dias_filter(query, nuevos_ultimos_7_dias)
    query = _apply_ingreso_filter(query, ingreso, ingreso_dias)

    productos = query.all()

    # Aplicar filtros de markup y oferta (requieren cálculos, se hacen después de la query)
    if (
        markup_clasica_positivo is not None
        or markup_rebate_positivo is not None
        or markup_oferta_positivo is not None
        or markup_web_transf_positivo is not None
        or con_oferta is not None
    ):
        from app.models.oferta_ml import OfertaML
        from app.models.publicacion_ml import PublicacionML
        from datetime import date

        productos_filtrados = []
        hoy = date.today()

        for producto in productos:
            item_id = producto[0]
            incluir = True

            # Obtener ProductoERP para el item_id
            producto_erp = db.query(ProductoERP).filter(ProductoERP.item_id == item_id).first()
            if not producto_erp:
                continue

            producto_pricing = db.query(ProductoPricing).filter(ProductoPricing.item_id == item_id).first()
            if not producto_pricing:
                continue

            # Filtro de markup clásica
            if markup_clasica_positivo is not None and incluir:
                markup = producto_pricing.markup_calculado if producto_pricing else None
                if markup is not None:
                    if markup_clasica_positivo and markup < 0:
                        incluir = False
                    elif not markup_clasica_positivo and markup >= 0:
                        incluir = False
                else:
                    incluir = False

            # Filtro de markup web transferencia
            if markup_web_transf_positivo is not None and incluir:
                if producto_pricing and producto_pricing.markup_web_real is not None:
                    markup_web = float(producto_pricing.markup_web_real)
                    if markup_web_transf_positivo and markup_web < 0:
                        incluir = False
                    elif not markup_web_transf_positivo and markup_web >= 0:
                        incluir = False
                else:
                    incluir = False

            # Filtro de oferta
            if con_oferta is not None and incluir:
                pubs = db.query(PublicacionML).filter(PublicacionML.item_id == item_id).all()
                tiene_oferta = False
                for pub in pubs:
                    oferta = (
                        db.query(OfertaML)
                        .filter(
                            OfertaML.mla == pub.mla,
                            OfertaML.fecha_desde <= hoy,
                            OfertaML.fecha_hasta >= hoy,
                            OfertaML.pvp_seller.isnot(None),
                        )
                        .first()
                    )
                    if oferta:
                        tiene_oferta = True
                        break
                if con_oferta and not tiene_oferta:
                    incluir = False
                elif not con_oferta and tiene_oferta:
                    incluir = False

            if incluir:
                productos_filtrados.append(producto)

        productos = productos_filtrados

    # Obtener dólar venta si currency_id es 2
    dolar_ajustado = None
    if currency_id == 2:
        tipo_cambio = db.query(TipoCambio).order_by(TipoCambio.id.desc()).first()
        if tipo_cambio:
            dolar_ajustado = float(tipo_cambio.venta) + offset_dolar

    # Crear Excel
    wb = Workbook()
    ws = wb.active
    ws.title = "Web Transferencia"

    # Header
    ws.append(["Código/EAN", "Precio", "ID Moneda"])

    # Datos - todo como texto
    for item_id, codigo, precio_base in productos:
        # Aplicar porcentaje adicional
        precio_final = float(precio_base) * (1 + porcentaje_adicional / 100)

        # Si es USD, dividir por dólar ajustado
        if currency_id == 2 and dolar_ajustado:
            precio_final = precio_final / dolar_ajustado
            # Para USD, redondear a 2 decimales
            precio_str = f"{precio_final:.2f}"
        elif redondear:
            # Para ARS, redondear a múltiplo de 10
            precio_final = round(precio_final / 10) * 10
            precio_str = str(int(precio_final))
        else:
            # Redondeo desactivado: exportar el precio exacto
            precio_str = f"{precio_final:.2f}"

        ws.append([str(codigo), precio_str, str(currency_id)])

    # Guardar en memoria
    output = BytesIO()
    wb.save(output)
    output.seek(0)

    return Response(
        content=output.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=web_transferencia.xlsx"},
    )


@router.api_route("/exportar-clasica", methods=["GET", "POST"])
def exportar_clasica(
    porcentaje_adicional: float = Query(0, description="Porcentaje adicional sobre rebate"),
    tipo_cuotas: str = Query(
        "clasica", description="Tipo de cuotas: clasica, 3, 6, 9, 12, pvp, pvp_3, pvp_6, pvp_9, pvp_12"
    ),
    currency_id: int = Query(1, description="ID de moneda: 1=ARS, 2=USD"),
    offset_dolar: float = Query(0, description="Offset en pesos para ajustar el dólar"),
    redondear: bool = Query(True, description="Redondear precios ARS a múltiplo de 10"),
    search: Optional[str] = None,
    con_stock: Optional[bool] = None,
    con_precio: Optional[bool] = None,
    marcas: Optional[str] = None,
    subcategorias: Optional[str] = None,
    con_rebate: Optional[bool] = None,
    con_oferta: Optional[bool] = None,
    con_web_transf: Optional[bool] = None,
    tiendanube_con_descuento: Optional[bool] = None,
    tiendanube_sin_descuento: Optional[bool] = None,
    tiendanube_no_publicado: Optional[bool] = None,
    markup_clasica_positivo: Optional[bool] = None,
    markup_rebate_positivo: Optional[bool] = None,
    markup_oferta_positivo: Optional[bool] = None,
    markup_web_transf_positivo: Optional[bool] = None,
    out_of_cards: Optional[bool] = None,
    colores: Optional[str] = None,
    pms: Optional[str] = None,
    audit_usuarios: Optional[str] = None,
    audit_tipos_accion: Optional[str] = None,
    audit_fecha_desde: Optional[str] = None,
    audit_fecha_hasta: Optional[str] = None,
    con_mla: Optional[bool] = None,
    estado_mla: Optional[str] = None,
    nuevos_ultimos_7_dias: Optional[bool] = None,
    ingreso: Optional[str] = None,
    ingreso_dias: Optional[int] = None,
    con_pxq: Optional[bool] = None,
    promo_tipos: Optional[str] = None,
    promo_estado: Optional[str] = None,
    con_promo_aplicada: Optional[bool] = None,
    con_promo_sin_aplicar: Optional[bool] = None,
    tienda_oficial: Optional[str] = None,
    tiendas_oficiales: Optional[str] = Query(
        None,
        description=(
            "CSV de IDs de tiendas oficiales con literal 'sin_tienda'. "
            "Filtra columnas MLA dinámicas (mlp_official_store_id). "
            "Ej: 'sin_tienda,57997,144'. "
            "Distinto de 'tienda_oficial' (filtro a nivel producto)."
        ),
    ),
    equipo_id: Optional[int] = None,
    vista: Optional[str] = None,  # "tienda": the Tienda list's filters (`tienda_filtros`)
    body: Optional[ExportItemIdsBody] = None,
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Exporta precios de Clásica. Si tiene rebate activo, aplica % sobre precio rebate. Los `tipo_cuotas` pvp* son
    la lista PVP, con su propio permiso. Por POST, `body.item_ids` acota a esos productos (`ExportItemIdsBody`)."""
    _requerir_permiso_exportar(db, current_user, "pvp" if tipo_cuotas.startswith("pvp") else "clasica")
    from io import BytesIO
    from openpyxl import Workbook
    from app.models.tipo_cambio import TipoCambio

    layer_activo = resolver_layer_activo(equipo_id, current_user, db)

    # Obtener productos con precio clásica y precios con cuotas
    query = (
        db.query(
            ProductoERP.item_id,
            ProductoERP.codigo,
            ProductoPricing.precio_lista_ml,
            ProductoPricing.participa_rebate,
            ProductoPricing.porcentaje_rebate,
            ProductoPricing.precio_3_cuotas,
            ProductoPricing.precio_6_cuotas,
            ProductoPricing.precio_9_cuotas,
            ProductoPricing.precio_12_cuotas,
            ProductoPricing.precio_pvp,
            ProductoPricing.precio_pvp_3_cuotas,
            ProductoPricing.precio_pvp_6_cuotas,
            ProductoPricing.precio_pvp_9_cuotas,
            ProductoPricing.precio_pvp_12_cuotas,
        )
        .join(ProductoPricing, ProductoERP.item_id == ProductoPricing.item_id)
        .filter(ProductoPricing.precio_lista_ml.isnot(None))
    )
    query = join_color_layer(query, layer_activo)
    query = solo_item_ids(query, body.item_ids if body else None)
    if (body.item_ids if body else None) is None:  # the list hides them; an explicit set is exactly itself
        query = excluir_baneados(query)
    if vista == VISTA_TIENDA and (body.item_ids if body else None) is None:
        # From Tienda: exactly the products the Tienda list shows, through the list's own filters (#2438).
        # The list's filters are all in that scope, so the Productos filters below must not apply again.
        query = filtrar_como_tienda(
            query,
            db,
            current_user,
            FiltrosTienda.desde_parametros(
                dict(
                    search=search,
                    con_stock=con_stock,
                    con_precio=con_precio,
                    marcas=marcas,
                    subcategorias=subcategorias,
                    con_rebate=con_rebate,
                    con_oferta=con_oferta,
                    con_web_transf=con_web_transf,
                    tiendanube_con_descuento=tiendanube_con_descuento,
                    tiendanube_sin_descuento=tiendanube_sin_descuento,
                    tiendanube_no_publicado=tiendanube_no_publicado,
                    markup_clasica_positivo=markup_clasica_positivo,
                    markup_rebate_positivo=markup_rebate_positivo,
                    markup_oferta_positivo=markup_oferta_positivo,
                    markup_web_transf_positivo=markup_web_transf_positivo,
                    out_of_cards=out_of_cards,
                    colores=colores,
                    pms=pms,
                    audit_usuarios=audit_usuarios,
                    audit_tipos_accion=audit_tipos_accion,
                    audit_fecha_desde=audit_fecha_desde,
                    audit_fecha_hasta=audit_fecha_hasta,
                    con_mla=con_mla,
                    estado_mla=estado_mla,
                    nuevos_ultimos_7_dias=nuevos_ultimos_7_dias,
                    ingreso=validar_ingreso(ingreso),
                    ingreso_dias=ingreso_dias,
                )
            ),
            equipo_id,
        )
        search = con_stock = con_precio = marcas = subcategorias = None
        con_rebate = con_oferta = con_web_transf = out_of_cards = colores = pms = None
        tiendanube_con_descuento = tiendanube_sin_descuento = tiendanube_no_publicado = None
        markup_clasica_positivo = markup_rebate_positivo = markup_oferta_positivo = None
        markup_web_transf_positivo = con_mla = estado_mla = nuevos_ultimos_7_dias = ingreso = None
        audit_usuarios = audit_tipos_accion = audit_fecha_desde = audit_fecha_hasta = None

    # FILTRADO POR AUDITORÍA (igual que en el listado principal)
    if audit_usuarios or audit_tipos_accion or audit_fecha_desde or audit_fecha_hasta:
        from app.models.auditoria import Auditoria, es_de_producto
        from datetime import datetime

        # Construir filtros de auditoría base
        filtros_audit = [Auditoria.item_id.isnot(None), es_de_producto()]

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
                        from datetime import date

                        fecha_desde_dt = datetime.combine(date.today(), datetime.min.time())

            # Convertir de hora local (ART = UTC-3) a UTC sumando 3 horas
            from datetime import timedelta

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
                        from datetime import date

                        fecha_hasta_dt = datetime.combine(date.today(), datetime.max.time())

            # Convertir de hora local (ART = UTC-3) a UTC sumando 3 horas
            from datetime import timedelta

            fecha_hasta_dt = fecha_hasta_dt + timedelta(hours=3)

            filtros_audit.append(Auditoria.fecha <= fecha_hasta_dt)

        # Obtener productos que tienen auditorías cumpliendo los criterios
        audit_query = db.query(Auditoria.item_id).filter(and_(*filtros_audit))
        item_ids_audit = [item_id for (item_id,) in audit_query.distinct().all()]

        if item_ids_audit:
            query = query.filter(ProductoERP.item_id.in_(item_ids_audit))
        else:
            # Si no hay productos con las auditorías filtradas, retornar vacío
            from io import BytesIO
            from openpyxl import Workbook

            wb = Workbook()
            ws = wb.active
            ws.append(["No se encontraron productos con los filtros aplicados"])
            output = BytesIO()
            wb.save(output)
            output.seek(0)
            return Response(
                content=output.getvalue(),
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": "attachment; filename=exportacion_clasica_vacia.xlsx"},
            )

    # Aplicar filtros básicos (con soporte para operadores *, +, :)
    query = _apply_search_filter(query, search)

    if con_stock:
        query = query.filter(ProductoERP.stock > 0)

    if con_precio:
        query = query.filter(ProductoPricing.precio_lista_ml.isnot(None))

    if marcas:
        marcas_list = [m.strip().upper() for m in marcas.split(",")]
        query = query.filter(func.upper(ProductoERP.marca).in_(marcas_list))

    if subcategorias:
        subcats_list = [int(s) for s in subcategorias.split(",")]
        query = query.filter(ProductoERP.subcategoria_id.in_(subcats_list))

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
            # Si el PM no tiene marcas asignadas, no hay productos
            from io import BytesIO
            from openpyxl import Workbook

            wb = Workbook()
            ws = wb.active
            ws.append(["No hay productos para los PMs seleccionados"])
            output = BytesIO()
            wb.save(output)
            output.seek(0)
            return Response(
                content=output.getvalue(),
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": "attachment; filename=exportacion_clasica_vacia.xlsx"},
            )

    # Filtro por colores (lee del layer de equipo activo, ver productos_shared)
    query = filtro_colores(query, colores, color_slot(None))

    # Filtros booleanos avanzados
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

    if out_of_cards is not None:
        if out_of_cards:
            query = query.filter(ProductoPricing.out_of_cards == True)
        else:
            query = query.filter(or_(ProductoPricing.out_of_cards == False, ProductoPricing.out_of_cards.is_(None)))

    # Filtros de Tienda Nube: the Tienda list's own predicate (tienda_nube_productos)
    query = aplicar_filtro_tienda_nube(
        query, tiendanube_con_descuento, tiendanube_sin_descuento, tiendanube_no_publicado
    )

    # Filtro de estado de publicaciones MLA (FF-3: helper compartido; antes
    # solo este endpoint declaraba con_mla/nuevos_ultimos_7_dias en la firma
    # pero nunca los aplicaba a la query).
    query = _apply_estado_mla_filter(query, db, estado_mla)
    query = _apply_con_mla_filter(query, db, con_mla)
    query = _apply_nuevos_7_dias_filter(query, nuevos_ultimos_7_dias)
    query = _apply_ingreso_filter(query, ingreso, ingreso_dias)

    # FF-2 bugfix: promo_tipos/promo_estado/con_promo_aplicada/
    # con_promo_sin_aplicar faltaban por completo en este endpoint.
    query = _apply_promo_filters(query, db, promo_tipos, promo_estado, con_promo_aplicada, con_promo_sin_aplicar)
    query = _apply_pxq_filter(query, db, con_pxq)

    # FF-3: `tienda_oficial` (singular, scope producto) sigue siendo dead
    # code, igual que en listar_productos:701 — arreglar ese lado del list es
    # fuera de alcance de este PR; NO se propaga como filtro silencioso aquí
    # (nunca se aplica a la query), y el registry del export builder (PR 5+)
    # no debe anunciarlo como funcional hasta que el list-side gap se arregle
    # por separado. Distinto de `tiendas_oficiales` (plural, scope MLA) que sí
    # se aplica más abajo.

    productos = query.all()

    # Aplicar filtros de markup y oferta (requieren cálculos, se hacen después de la query)
    if (
        markup_clasica_positivo is not None
        or markup_rebate_positivo is not None
        or markup_oferta_positivo is not None
        or markup_web_transf_positivo is not None
        or con_oferta is not None
    ):
        from app.services.pricing_calculator import (
            costos_ars_actuales,
            obtener_grupo_subcategoria,
            obtener_comision_base,
            calcular_comision_ml_total,
            calcular_limpio,
            calcular_markup,
        )
        from app.models.oferta_ml import OfertaML
        from app.models.publicacion_ml import PublicacionML
        from datetime import date

        productos_filtrados = []
        hoy = date.today()
        # The rebate filter's cost, read once for every product (not per product)
        costos_rebate = costos_ars_actuales(db, [p[0] for p in productos]) if markup_rebate_positivo is not None else {}

        for producto in productos:
            item_id = producto[0]
            incluir = True

            # Obtener ProductoERP para el item_id
            producto_erp = db.query(ProductoERP).filter(ProductoERP.item_id == item_id).first()
            if not producto_erp:
                continue

            producto_pricing = db.query(ProductoPricing).filter(ProductoPricing.item_id == item_id).first()
            if not producto_pricing:
                continue

            # Filtro de markup clásica
            if markup_clasica_positivo is not None and incluir:
                markup = producto_pricing.markup_calculado if producto_pricing else None
                if markup is not None:
                    if markup_clasica_positivo and markup < 0:
                        incluir = False
                    elif not markup_clasica_positivo and markup >= 0:
                        incluir = False
                else:
                    incluir = False

            # Filtro de markup rebate
            if markup_rebate_positivo is not None and incluir:
                if producto_pricing and producto_pricing.participa_rebate and producto_pricing.precio_lista_ml:
                    try:
                        precio_rebate = float(producto_pricing.precio_lista_ml) * (
                            1 + float(producto_pricing.porcentaje_rebate or 3.8) / 100
                        )
                        # Over costo SI in pesos (S13, D1; list cost without one, Q1); None = unknown: excluded.
                        costo_ars = costos_rebate.get(item_id)
                        grupo_id = obtener_grupo_subcategoria(db, producto_erp.subcategoria_id)
                        comision_base = obtener_comision_base(db, 4, grupo_id)  # 4 = Clásica
                        if comision_base and costo_ars:
                            comisiones = calcular_comision_ml_total(
                                precio_rebate, comision_base, producto_erp.iva, db=db
                            )
                            limpio = calcular_limpio(
                                precio_rebate,
                                producto_erp.iva,
                                producto_erp.envio or 0,
                                comisiones["comision_total"],
                                db=db,
                                grupo_id=grupo_id,
                            )
                            markup_rebate = calcular_markup(limpio, costo_ars) * 100
                            if markup_rebate_positivo and markup_rebate < 0:
                                incluir = False
                            elif not markup_rebate_positivo and markup_rebate >= 0:
                                incluir = False
                        else:
                            incluir = False
                    except Exception as e:
                        logger.warning("Error calculando markup rebate para item %s: %s", item_id, e)
                        incluir = False
                else:
                    incluir = False

            # Filtro de oferta
            if con_oferta is not None and incluir:
                pubs = db.query(PublicacionML).filter(PublicacionML.item_id == item_id).all()
                tiene_oferta = False
                for pub in pubs:
                    oferta = (
                        db.query(OfertaML)
                        .filter(
                            OfertaML.mla == pub.mla,
                            OfertaML.fecha_desde <= hoy,
                            OfertaML.fecha_hasta >= hoy,
                            OfertaML.pvp_seller.isnot(None),
                        )
                        .first()
                    )
                    if oferta:
                        tiene_oferta = True
                        break
                if con_oferta and not tiene_oferta:
                    incluir = False
                elif not con_oferta and tiene_oferta:
                    incluir = False

            # Filtro de markup oferta
            if markup_oferta_positivo is not None and incluir:
                # Implementación similar a markup rebate pero con precio de oferta
                # Por simplicidad, si llegó hasta acá y tiene oferta, se incluye
                pass

            # Filtro de markup web transferencia
            if markup_web_transf_positivo is not None and incluir:
                if producto_pricing and producto_pricing.markup_web_real is not None:
                    markup_web = float(producto_pricing.markup_web_real)
                    if markup_web_transf_positivo and markup_web < 0:
                        incluir = False
                    elif not markup_web_transf_positivo and markup_web >= 0:
                        incluir = False
                else:
                    incluir = False

            if incluir:
                productos_filtrados.append(producto)

        productos = productos_filtrados

    # Obtener dólar venta si currency_id es 2
    dolar_ajustado = None
    if currency_id == 2:
        tipo_cambio = db.query(TipoCambio).order_by(TipoCambio.id.desc()).first()
        if tipo_cambio:
            dolar_ajustado = float(tipo_cambio.venta) + offset_dolar

    # Determinar qué prli_ids corresponden al tipo de cuotas seleccionado
    # Cada tipo tiene una lista Web y una PVP (ambas representan el mismo precio)
    # Mapeo tipo_cuotas -> [prli_id_web, prli_id_pvp]
    tipo_cuotas_to_prli = {
        "clasica": [4, 12],  # Clásica Web + PVP
        "3": [17, 18],  # 3 Cuotas Web + PVP
        "6": [14, 19],  # 6 Cuotas Web + PVP
        "9": [13, 20],  # 9 Cuotas Web + PVP
        "12": [23, 21],  # 12 Cuotas Web + PVP
        "pvp": [12],  # PVP Base (solo lista 12)
        "pvp_3": [18],  # PVP 3 Cuotas (solo lista 18)
        "pvp_6": [19],  # PVP 6 Cuotas (solo lista 19)
        "pvp_9": [20],  # PVP 9 Cuotas (solo lista 20)
        "pvp_12": [21],  # PVP 12 Cuotas (solo lista 21)
    }

    prli_ids_seleccionados = tipo_cuotas_to_prli.get(tipo_cuotas, [])

    # Obtener MLA IDs para cada producto de la lista seleccionada
    from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado

    # Filtro de tiendas oficiales (MLA): se inyecta como AND directo en la query
    # primaria de MercadoLibreItemPublicado (no necesita subquery porque la query
    # ya está sobre ese modelo). Distinto de `tienda_oficial` (singular, scope producto).
    parsed_tiendas_oficiales = _parsear_tiendas_oficiales_mla(tiendas_oficiales)
    filtro_tiendas_oficiales_mla = (
        _build_filtro_tiendas_oficiales_mla(parsed_tiendas_oficiales) if parsed_tiendas_oficiales is not None else None
    )

    # Crear diccionario: item_id -> [mla_ids]
    mla_por_item = {}

    if prli_ids_seleccionados:
        # Consultar publicaciones de AMBAS listas (Web y PVP) para el tipo seleccionado
        # optval_statusId: 2 = Publicada, 3 = Pausada, 5 = Finalizada, 6 = Pausada Forzada, 10 = Des-Enlazada
        item_ids = [p[0] for p in productos]

        query_publicaciones = db.query(
            MercadoLibreItemPublicado.item_id, MercadoLibreItemPublicado.mlp_publicationID
        ).filter(
            MercadoLibreItemPublicado.item_id.in_(item_ids),
            MercadoLibreItemPublicado.prli_id.in_(prli_ids_seleccionados),
            MercadoLibreItemPublicado.mlp_id.isnot(None),
            # Incluir publicadas (2), pausadas (3), pausadas forzadas (6)
            # Excluir finalizadas (5) y des-enlazadas (10)
            or_(
                MercadoLibreItemPublicado.optval_statusId == 2,
                MercadoLibreItemPublicado.optval_statusId == 3,
                MercadoLibreItemPublicado.optval_statusId == 6,
                MercadoLibreItemPublicado.optval_statusId.is_(None),
            ),
        )
        if filtro_tiendas_oficiales_mla is not None:
            query_publicaciones = query_publicaciones.filter(filtro_tiendas_oficiales_mla)

        publicaciones = query_publicaciones.all()

        # Agrupar MLAs por item_id. Web+PVP prli lists can share the same
        # mlp_publicationID — keep the first occurrence only (dedupe).
        seen_mla_por_item: dict[int, set[str]] = {}
        for item_id, mla_id in publicaciones:
            if not mla_id:
                continue
            seen = seen_mla_por_item.setdefault(item_id, set())
            if mla_id in seen:
                continue
            seen.add(mla_id)
            mla_por_item.setdefault(item_id, []).append(mla_id)

    # Determinar el número máximo de MLAs que tiene cualquier producto
    max_mlas = max([len(mlas) for mlas in mla_por_item.values()]) if mla_por_item else 0

    # Crear Excel
    wb = Workbook()
    ws = wb.active
    ws.title = tipo_cuotas.title()

    # Header - Columnas base + una columna por cada MLA
    header = ["Código/EAN", "Precio", "ID Moneda"]
    for i in range(max_mlas):
        header.append(f"MLA {i + 1}")
    ws.append(header)

    # Datos
    for (
        item_id,
        codigo,
        precio_clasica,
        participa_rebate,
        porcentaje_rebate,
        precio_3,
        precio_6,
        precio_9,
        precio_12,
        precio_pvp,
        precio_pvp_3,
        precio_pvp_6,
        precio_pvp_9,
        precio_pvp_12,
    ) in productos:
        # Determinar qué precio usar según tipo_cuotas
        if tipo_cuotas == "clasica":
            # Si tiene rebate activo, calcular precio rebate y aplicar % adicional
            if participa_rebate and porcentaje_rebate:
                precio_rebate = precio_clasica * (1 + float(porcentaje_rebate) / 100)
                precio_exportar = precio_rebate * (1 + porcentaje_adicional / 100)
            else:
                # Si no tiene rebate, usar precio clásica sin modificar
                precio_exportar = precio_clasica
        elif tipo_cuotas == "3":
            # Si no hay precio de 3 cuotas, saltar este producto
            if not precio_3:
                continue
            precio_exportar = float(precio_3)
        elif tipo_cuotas == "6":
            # Si no hay precio de 6 cuotas, saltar este producto
            if not precio_6:
                continue
            precio_exportar = float(precio_6)
        elif tipo_cuotas == "9":
            # Si no hay precio de 9 cuotas, saltar este producto
            if not precio_9:
                continue
            precio_exportar = float(precio_9)
        elif tipo_cuotas == "12":
            # Si no hay precio de 12 cuotas, saltar este producto
            if not precio_12:
                continue
            precio_exportar = float(precio_12)
        elif tipo_cuotas == "pvp":
            # Usar precio PVP clásico (sin cuotas)
            if not precio_pvp:
                continue
            precio_exportar = float(precio_pvp)
        elif tipo_cuotas == "pvp_3":
            # Si no hay precio PVP 3 cuotas, saltar este producto
            if not precio_pvp_3:
                continue
            precio_exportar = float(precio_pvp_3)
        elif tipo_cuotas == "pvp_6":
            # Si no hay precio PVP 6 cuotas, saltar este producto
            if not precio_pvp_6:
                continue
            precio_exportar = float(precio_pvp_6)
        elif tipo_cuotas == "pvp_9":
            # Si no hay precio PVP 9 cuotas, saltar este producto
            if not precio_pvp_9:
                continue
            precio_exportar = float(precio_pvp_9)
        elif tipo_cuotas == "pvp_12":
            # Si no hay precio PVP 12 cuotas, saltar este producto
            if not precio_pvp_12:
                continue
            precio_exportar = float(precio_pvp_12)
        else:
            precio_exportar = precio_clasica

        # Si es USD, dividir por dólar ajustado
        if currency_id == 2 and dolar_ajustado:
            precio_final = precio_exportar / dolar_ajustado
            # Para USD, redondear a 2 decimales
            precio_str = f"{precio_final:.2f}"
        elif tipo_cuotas.startswith("pvp"):
            # Para PVP en ARS, exportar precio exacto sin redondear
            precio_str = f"{float(precio_exportar):.2f}"
        elif redondear:
            # Para ARS (clásica/cuotas), redondear a múltiplo de 10
            precio_final = round(precio_exportar / 10) * 10
            precio_str = str(int(precio_final))
        else:
            # Redondeo desactivado: exportar el precio exacto
            precio_str = f"{float(precio_exportar):.2f}"

        # Obtener MLAs de la lista seleccionada para este item
        mlas = mla_por_item.get(item_id, [])

        # Crear fila con columnas base
        fila = [str(codigo), precio_str, str(currency_id)]

        # Agregar cada MLA en su propia columna
        for i in range(max_mlas):
            if i < len(mlas):
                fila.append(mlas[i])
            else:
                fila.append("")  # Columna vacía si no hay MLA

        ws.append(fila)

    # Guardar en memoria
    output = BytesIO()
    wb.save(output)
    output.seek(0)

    return Response(
        content=output.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=clasica.xlsx"},
    )


@router.api_route("/exportar-vista-actual", methods=["GET", "POST"])
def exportar_vista_actual(
    page: int = 1,
    page_size: int = 10000,
    search: Optional[str] = None,
    con_stock: Optional[bool] = None,
    con_precio: Optional[bool] = None,
    marcas: Optional[str] = None,
    subcategorias: Optional[str] = None,
    con_rebate: Optional[bool] = None,
    con_oferta: Optional[bool] = None,
    con_web_transf: Optional[bool] = None,
    tiendanube_con_descuento: Optional[bool] = None,
    tiendanube_sin_descuento: Optional[bool] = None,
    tiendanube_no_publicado: Optional[bool] = None,
    markup_clasica_positivo: Optional[bool] = None,
    markup_rebate_positivo: Optional[bool] = None,
    markup_oferta_positivo: Optional[bool] = None,
    markup_web_transf_positivo: Optional[bool] = None,
    out_of_cards: Optional[bool] = None,
    colores: Optional[str] = None,
    pms: Optional[str] = None,
    audit_usuarios: Optional[str] = None,
    audit_tipos_accion: Optional[str] = None,
    audit_fecha_desde: Optional[str] = None,
    audit_fecha_hasta: Optional[str] = None,
    con_mla: Optional[bool] = None,
    estado_mla: Optional[str] = None,
    nuevos_ultimos_7_dias: Optional[bool] = None,
    ingreso: Optional[str] = None,
    ingreso_dias: Optional[int] = None,
    con_pxq: Optional[bool] = None,
    promo_tipos: Optional[str] = None,
    promo_estado: Optional[str] = None,
    con_promo_aplicada: Optional[bool] = None,
    con_promo_sin_aplicar: Optional[bool] = None,
    equipo_id: Optional[int] = None,
    vista: Optional[str] = None,  # "tienda": the Tienda list's filters (`tienda_filtros`)
    body: Optional[ExportItemIdsBody] = None,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    """Exporta la vista actual de productos a Excel con todos los datos. Por POST, `body.item_ids` acota a esos
    productos (`ExportItemIdsBody`)."""
    _requerir_permiso_exportar(db, current_user, "vista_actual")
    # The "Costo" column is the ERP list cost, not costo SI: only with `productos.ver_costos` (owner 09/12: sellers see
    # costo SI, which stays in its own column).
    from app.services.permisos_service import verificar_permiso

    # Only Tienda's export (`vista=tienda`): Productos keeps its own rules for this column.
    ver_costos = vista != VISTA_TIENDA or verificar_permiso(db, current_user, "productos.ver_costos")
    try:
        import logging

        logger = logging.getLogger(__name__)
        logger.info(
            f"Exportar vista actual - Filtros TN: con_descuento={tiendanube_con_descuento}, sin_descuento={tiendanube_sin_descuento}, no_publicado={tiendanube_no_publicado}"
        )

        from openpyxl import Workbook
        from openpyxl.styles import Font, Alignment, PatternFill
        from io import BytesIO
        from fastapi.responses import StreamingResponse

        layer_activo = resolver_layer_activo(equipo_id, current_user, db)

        # Usar la misma lógica de obtener_productos para filtrar
        query = db.query(ProductoERP, ProductoPricing).outerjoin(
            ProductoPricing, ProductoERP.item_id == ProductoPricing.item_id
        )
        query = join_color_layer(query, layer_activo)
        query = solo_item_ids(query, body.item_ids if body else None)
        if (body.item_ids if body else None) is None:  # the list hides them; an explicit set is exactly itself
            query = excluir_baneados(query)
        if vista == VISTA_TIENDA and (body.item_ids if body else None) is None:
            # From Tienda: exactly the products the Tienda list shows, through the list's own filters (#2438).
            # The list's filters are all in that scope, so the Productos filters below must not apply again.
            query = filtrar_como_tienda(
                query,
                db,
                current_user,
                FiltrosTienda.desde_parametros(
                    dict(
                        search=search,
                        con_stock=con_stock,
                        con_precio=con_precio,
                        marcas=marcas,
                        subcategorias=subcategorias,
                        con_rebate=con_rebate,
                        con_oferta=con_oferta,
                        con_web_transf=con_web_transf,
                        tiendanube_con_descuento=tiendanube_con_descuento,
                        tiendanube_sin_descuento=tiendanube_sin_descuento,
                        tiendanube_no_publicado=tiendanube_no_publicado,
                        markup_clasica_positivo=markup_clasica_positivo,
                        markup_rebate_positivo=markup_rebate_positivo,
                        markup_oferta_positivo=markup_oferta_positivo,
                        markup_web_transf_positivo=markup_web_transf_positivo,
                        out_of_cards=out_of_cards,
                        colores=colores,
                        pms=pms,
                        audit_usuarios=audit_usuarios,
                        audit_tipos_accion=audit_tipos_accion,
                        audit_fecha_desde=audit_fecha_desde,
                        audit_fecha_hasta=audit_fecha_hasta,
                        con_mla=con_mla,
                        estado_mla=estado_mla,
                        nuevos_ultimos_7_dias=nuevos_ultimos_7_dias,
                        ingreso=validar_ingreso(ingreso),
                        ingreso_dias=ingreso_dias,
                    )
                ),
                equipo_id,
            )
            search = con_stock = con_precio = marcas = subcategorias = None
            con_rebate = con_oferta = con_web_transf = out_of_cards = colores = pms = None
            tiendanube_con_descuento = tiendanube_sin_descuento = tiendanube_no_publicado = None
            markup_clasica_positivo = markup_rebate_positivo = markup_oferta_positivo = None
            markup_web_transf_positivo = con_mla = estado_mla = nuevos_ultimos_7_dias = ingreso = None
            audit_usuarios = audit_tipos_accion = audit_fecha_desde = audit_fecha_hasta = None

        # Aplicar todos los filtros (reutilizar la lógica del endpoint obtener_productos)
        query = _apply_search_filter(query, search)

        if con_stock is not None:
            query = query.filter(ProductoERP.stock > 0 if con_stock else ProductoERP.stock == 0)

        if con_precio is not None:
            if con_precio:
                query = query.filter(ProductoPricing.precio_lista_ml.isnot(None))
            else:
                query = query.filter(ProductoPricing.precio_lista_ml.is_(None))

        if marcas:
            marcas_list = [m.strip().upper() for m in marcas.split(",")]
            query = query.filter(func.upper(ProductoERP.marca).in_(marcas_list))

        if subcategorias:
            subcat_list = [int(s.strip()) for s in subcategorias.split(",")]
            query = query.filter(ProductoERP.subcategoria_id.in_(subcat_list))

        if con_rebate is not None:
            if con_rebate:
                query = query.filter(ProductoPricing.participa_rebate == True)
            else:
                query = query.filter(
                    or_(ProductoPricing.participa_rebate == False, ProductoPricing.participa_rebate.is_(None))
                )

        if con_oferta is not None:
            if con_oferta:
                query = query.filter(ProductoPricing.precio_3_cuotas.isnot(None))
            else:
                query = query.filter(ProductoPricing.precio_3_cuotas.is_(None))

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

        # Filtros de Tienda Nube: the Tienda list's own predicate (tienda_nube_productos)
        query = aplicar_filtro_tienda_nube(
            query, tiendanube_con_descuento, tiendanube_sin_descuento, tiendanube_no_publicado
        )

        if out_of_cards is not None:
            if out_of_cards:
                query = query.filter(ProductoPricing.out_of_cards == True)
            else:
                query = query.filter(or_(ProductoPricing.out_of_cards == False, ProductoPricing.out_of_cards.is_(None)))

        if markup_clasica_positivo is not None:
            if markup_clasica_positivo:
                query = query.filter(ProductoPricing.markup_calculado > 0)
            else:
                query = query.filter(ProductoPricing.markup_calculado <= 0)

        if markup_rebate_positivo is not None:
            if markup_rebate_positivo:
                query = query.filter(ProductoPricing.markup_rebate > 0)
            else:
                query = query.filter(ProductoPricing.markup_rebate <= 0)

        if markup_oferta_positivo is not None:
            if markup_oferta_positivo:
                query = query.filter(ProductoPricing.markup_oferta > 0)
            else:
                query = query.filter(ProductoPricing.markup_oferta <= 0)

        if markup_web_transf_positivo is not None:
            if markup_web_transf_positivo:
                query = query.filter(ProductoPricing.markup_web_real > 0)
            else:
                query = query.filter(ProductoPricing.markup_web_real <= 0)

        # Filtro de colores (lee del layer de equipo activo, ver productos_shared)
        query = filtro_colores(query, colores, color_slot(None))

        if pms:
            from app.models.marca_pm import MarcaPM

            pms_ids = [int(pm) for pm in pms.split(",")]
            pares_pm = db.query(MarcaPM.marca, MarcaPM.categoria).filter(MarcaPM.usuario_id.in_(pms_ids)).all()
            if pares_pm:
                pares_upper = [(m.upper(), c.upper()) for m, c in pares_pm]
                query = query.filter(
                    tuple_(func.upper(ProductoERP.marca), func.upper(ProductoERP.categoria)).in_(pares_upper)
                )
            else:
                query = query.filter(ProductoERP.item_id == -1)

        # Filtros de auditoría
        if audit_usuarios or audit_tipos_accion or audit_fecha_desde or audit_fecha_hasta:
            from app.models.auditoria import Auditoria, es_de_producto
            from datetime import datetime, timedelta

            subquery_filters = []
            if audit_usuarios:
                usuarios_list = [int(u.strip()) for u in audit_usuarios.split(",")]
                subquery_filters.append(Auditoria.usuario_id.in_(usuarios_list))
            if audit_tipos_accion:
                tipos_list = audit_tipos_accion.split(",")
                subquery_filters.append(Auditoria.tipo_accion.in_(tipos_list))
            if audit_fecha_desde:
                try:
                    fecha_inicio = datetime.strptime(audit_fecha_desde, "%Y-%m-%d %H:%M:%S")
                except ValueError:
                    try:
                        fecha_inicio = datetime.strptime(audit_fecha_desde, "%Y-%m-%d %H:%M")
                    except ValueError:
                        try:
                            fecha_inicio = datetime.strptime(audit_fecha_desde, "%Y-%m-%d")
                        except ValueError:
                            from datetime import date

                            fecha_inicio = datetime.combine(date.today(), datetime.min.time())
                subquery_filters.append(Auditoria.fecha >= fecha_inicio)
            if audit_fecha_hasta:
                try:
                    fecha_fin = datetime.strptime(audit_fecha_hasta, "%Y-%m-%d %H:%M:%S") + timedelta(days=1)
                except ValueError:
                    try:
                        fecha_fin = datetime.strptime(audit_fecha_hasta, "%Y-%m-%d %H:%M") + timedelta(days=1)
                    except ValueError:
                        try:
                            fecha_fin = datetime.strptime(audit_fecha_hasta, "%Y-%m-%d") + timedelta(days=1)
                        except ValueError:
                            from datetime import date

                            fecha_fin = datetime.combine(date.today(), datetime.max.time())
                subquery_filters.append(Auditoria.fecha < fecha_fin)

            if subquery_filters:
                from sqlalchemy import exists

                query = query.filter(
                    exists().where(and_(Auditoria.item_id == ProductoERP.item_id, es_de_producto(), *subquery_filters))
                )

        # Filtro de estado de publicaciones MLA (FF-3: helper compartido).
        query = _apply_estado_mla_filter(query, db, estado_mla)

        # FF-2/FF-3 bugfix: promo_tipos/promo_estado/con_promo_aplicada/
        # con_promo_sin_aplicar, con_mla y nuevos_ultimos_7_dias faltaban por
        # completo en este endpoint.
        query = _apply_promo_filters(query, db, promo_tipos, promo_estado, con_promo_aplicada, con_promo_sin_aplicar)
        query = _apply_pxq_filter(query, db, con_pxq)
        query = _apply_con_mla_filter(query, db, con_mla)
        query = _apply_nuevos_7_dias_filter(query, nuevos_ultimos_7_dias)
        query = _apply_ingreso_filter(query, ingreso, ingreso_dias)

        # Ejecutar query
        productos = query.limit(page_size).offset((page - 1) * page_size).all()
        logger.info(f"Se encontraron {len(productos)} productos para exportar")

        # Batch-fetch colors for the active layer (T-color-layer).
        colores_activo_export = batch_colores(db, [p.item_id for p, _ in productos], layer_activo)

        # The costo SI beside the list cost (sell-in-costo-si T3 PR 2, display only), one read for the sheet.
        from app.services.pricing_calculator import obtener_tipo_cambio_actual

        costo_si_export = costo_si_lote.actuales(
            db, [p.item_id for p, _ in productos], tipo_cambio=obtener_tipo_cambio_actual(db, "USD")
        )

        # Crear Excel
        wb = Workbook()
        ws = wb.active
        ws.title = "Vista Actual"

        # Encabezados
        headers = [
            "Código",
            "Descripción",
            "Marca",
            "Stock",
            "Costo",
            "Costo SI",
            "Fuente costo SI",
            "Precio Clásica",
            "Markup Clásica (%)",
            "Precio Rebate",
            "Markup Rebate (%)",
            "Precio Oferta",
            "Markup Oferta (%)",
            "Precio Web Transf",
            "Markup Web (%)",
            "Precio TN",
            "Descuento TN (%)",
            "Publicado TN",
            "Out of Cards",
            "Color",
        ]

        for col_num, header in enumerate(headers, 1):
            cell = ws.cell(row=1, column=col_num, value=header)
            cell.font = Font(bold=True)
            cell.alignment = Alignment(horizontal="center")
            cell.fill = PatternFill(start_color="366092", end_color="366092", fill_type="solid")
            cell.font = Font(bold=True, color="FFFFFF")

        # Datos
        row_num = 2
        for producto_erp, producto_pricing in productos:
            ws.cell(row=row_num, column=1, value=producto_erp.codigo or "")
            ws.cell(row=row_num, column=2, value=producto_erp.descripcion or "")
            ws.cell(row=row_num, column=3, value=producto_erp.marca or "")
            ws.cell(row=row_num, column=4, value=producto_erp.stock or 0)
            if ver_costos:
                ws.cell(row=row_num, column=5, value=float(producto_erp.costo) if producto_erp.costo else 0)
            _costo_si = costo_si_export.get(producto_erp.item_id)
            _con_costo_si = _costo_si is not None and _costo_si.costo is not None
            ws.cell(row=row_num, column=6, value=float(_costo_si.costo) if _con_costo_si else None)
            ws.cell(row=row_num, column=7, value=_FUENTE_COSTO_SI.get(_costo_si.fuente, "") if _con_costo_si else "")

            if producto_pricing:
                ws.cell(
                    row=row_num,
                    column=8,
                    value=float(producto_pricing.precio_lista_ml) if producto_pricing.precio_lista_ml else None,
                )
                ws.cell(
                    row=row_num,
                    column=9,
                    value=float(producto_pricing.markup_calculado) if producto_pricing.markup_calculado else None,
                )

                # Calcular precio rebate dinámicamente (misma fórmula que el listado)
                precio_rebate = None
                if producto_pricing.participa_rebate and producto_pricing.precio_lista_ml:
                    porcentaje_rebate = float(producto_pricing.porcentaje_rebate or 3.8)
                    precio_rebate = float(producto_pricing.precio_lista_ml) / (1 - porcentaje_rebate / 100)
                ws.cell(row=row_num, column=10, value=precio_rebate)

                ws.cell(
                    row=row_num,
                    column=11,
                    value=float(producto_pricing.markup_rebate) if producto_pricing.markup_rebate else None,
                )
                ws.cell(
                    row=row_num,
                    column=12,
                    value=float(producto_pricing.precio_3_cuotas) if producto_pricing.precio_3_cuotas else None,
                )
                ws.cell(
                    row=row_num,
                    column=13,
                    value=float(producto_pricing.markup_oferta) if producto_pricing.markup_oferta else None,
                )
                ws.cell(
                    row=row_num,
                    column=14,
                    value=float(producto_pricing.precio_web_transferencia)
                    if producto_pricing.precio_web_transferencia
                    else None,
                )
                ws.cell(
                    row=row_num,
                    column=15,
                    value=float(producto_pricing.markup_web_real) if producto_pricing.markup_web_real else None,
                )

                # Tienda Nube
                ws.cell(
                    row=row_num,
                    column=16,
                    value=float(producto_pricing.precio_tiendanube) if producto_pricing.precio_tiendanube else None,
                )
                ws.cell(
                    row=row_num,
                    column=17,
                    value=float(producto_pricing.descuento_tiendanube)
                    if producto_pricing.descuento_tiendanube
                    else None,
                )
                ws.cell(row=row_num, column=18, value="Sí" if producto_pricing.publicado_tiendanube else "No")

                ws.cell(row=row_num, column=19, value="Sí" if producto_pricing.out_of_cards else "No")

            # Color lives in producto_color independently of productos_pricing (PR3),
            # so it must be written for every product regardless of pricing presence.
            _color_activo_row = colores_activo_export.get(producto_erp.item_id)
            ws.cell(row=row_num, column=20, value=(_color_activo_row.color_ml if _color_activo_row else None) or "")

            row_num += 1

        # Ajustar anchos de columna
        for column in ws.columns:
            max_length = 0
            column_letter = column[0].column_letter
            for cell in column:
                try:
                    if cell.value:
                        max_length = max(max_length, len(str(cell.value)))
                except Exception as e:
                    logger.warning("Error calculando ancho de columna %s: %s", column_letter, e)
            adjusted_width = min(max_length + 2, 50)
            ws.column_dimensions[column_letter].width = adjusted_width

        # Guardar en BytesIO
        output = BytesIO()
        wb.save(output)
        output.seek(0)

        return StreamingResponse(
            output,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": "attachment; filename=vista_actual.xlsx"},
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Error en exportar_vista_actual: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error al exportar vista actual: {str(e)}")


@router.get("/exportar-lista-gremio")
def exportar_lista_gremio(
    search: Optional[str] = None,
    con_stock: Optional[bool] = None,
    marcas: Optional[str] = None,
    subcategorias: Optional[str] = None,
    colores: Optional[str] = None,
    con_precio_gremio: Optional[bool] = None,
    con_mla: Optional[bool] = None,
    estado_mla: Optional[str] = None,
    nuevos_ultimos_7_dias: Optional[bool] = None,
    ingreso: Optional[str] = None,
    ingreso_dias: Optional[int] = None,
    con_pxq: Optional[bool] = None,
    promo_tipos: Optional[str] = None,
    promo_estado: Optional[str] = None,
    con_promo_aplicada: Optional[bool] = None,
    con_promo_sin_aplicar: Optional[bool] = None,
    currency_id: int = 1,  # 1=ARS, 2=USD
    offset_dolar: float = 0,  # Offset para el tipo de cambio
    equipo_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    """Exporta Lista Gremio a Excel con precios calculados. Soporta ARS y USD."""
    _requerir_permiso_exportar(db, current_user, "lista_gremio")
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill
    from io import BytesIO
    from fastapi.responses import StreamingResponse
    from sqlalchemy import text
    from app.models.markup_tienda import MarkupTiendaBrand, MarkupTiendaProducto
    from app.services.pricing_calculator import (
        costos_ars_actuales,
        obtener_constantes_pricing,
        obtener_tipo_cambio_actual,
    )

    try:
        # Obtener constantes y tipo de cambio
        constantes = obtener_constantes_pricing(db)
        varios_porcentaje = constantes.get("varios", 7)
        tipo_cambio = obtener_tipo_cambio_actual(db, "USD")

        # Ajustar tipo de cambio con offset
        tipo_cambio_ajustado = tipo_cambio + offset_dolar if tipo_cambio else None

        # Cargar markups de tienda
        markups_marca = db.query(MarkupTiendaBrand).filter(MarkupTiendaBrand.activo == True).all()
        markups_marca_dict = {m.brand_desc.upper(): m.markup_porcentaje for m in markups_marca if m.brand_desc}

        markups_producto = db.query(MarkupTiendaProducto).filter(MarkupTiendaProducto.activo == True).all()
        markups_producto_dict = {m.item_id: m.markup_porcentaje for m in markups_producto}

        # Cargar overrides manuales
        from app.models.precio_gremio_override import PrecioGremioOverride

        precio_gremio_overrides = {}
        overrides = db.query(PrecioGremioOverride).all()
        precio_gremio_overrides = {o.item_id: o for o in overrides}

        # Cargar nombres de subcategorías
        subcats_result = db.execute(text("SELECT subcat_id, subcat_desc FROM tb_subcategory"))
        subcats_dict = {row.subcat_id: row.subcat_desc for row in subcats_result}

        layer_activo = resolver_layer_activo(equipo_id, current_user, db)

        # Query base
        query = db.query(ProductoERP, ProductoPricing).outerjoin(
            ProductoPricing, ProductoERP.item_id == ProductoPricing.item_id
        )
        query = join_color_layer(query, layer_activo)

        # Aplicar filtros
        query = _apply_search_filter(query, search)

        if con_stock is not None:
            query = query.filter(ProductoERP.stock > 0 if con_stock else ProductoERP.stock == 0)

        if marcas:
            marcas_list = [m.strip().upper() for m in marcas.split(",")]
            query = query.filter(func.upper(ProductoERP.marca).in_(marcas_list))

        if subcategorias:
            subcat_list = [int(s.strip()) for s in subcategorias.split(",")]
            query = query.filter(ProductoERP.subcategoria_id.in_(subcat_list))

        # Filtro de colores (vista tienda, lee del layer de equipo activo)
        query = filtro_colores(query, colores, color_slot("tienda"))

        # FF-2/FF-3 bugfix: estos filtros faltaban por completo en este
        # endpoint (0 matches per el baseline de spec FF-2/FF-3).
        query = _apply_estado_mla_filter(query, db, estado_mla)
        query = _apply_promo_filters(query, db, promo_tipos, promo_estado, con_promo_aplicada, con_promo_sin_aplicar)
        query = _apply_pxq_filter(query, db, con_pxq)
        query = _apply_con_mla_filter(query, db, con_mla)
        query = _apply_nuevos_7_dias_filter(query, nuevos_ultimos_7_dias)
        query = _apply_ingreso_filter(query, ingreso, ingreso_dias)

        # Ejecutar query
        results = query.order_by(ProductoERP.marca, ProductoERP.codigo).all()

        # Costo SI in pesos, the price base (owner L20, as the Tienda listing), one read for the whole export. None =
        # unknown (no cost, or a USD cost without a rate): no price, logged, never 0 or USD taken as pesos (§7).
        costos_si_ars = costos_ars_actuales(db, [p.item_id for p, _ in results], tipo_cambio)

        # Crear Excel
        wb = Workbook()
        ws = wb.active
        ws.title = "Lista Gremio"

        # Headers - cambiar según moneda
        moneda_texto = "USD" if currency_id == 2 else "ARS"
        headers = [
            "Marca",
            "Categoría",
            "Subcategoría",
            "Código",
            "Descripción",
            "Stock",
            f"Precio Gremio {moneda_texto} s/IVA",
            f"Precio Gremio {moneda_texto} c/IVA",
        ]
        header_fill = PatternFill(start_color="366092", end_color="366092", fill_type="solid")
        header_font = Font(bold=True, color="FFFFFF")

        for col, header in enumerate(headers, 1):
            cell = ws.cell(row=1, column=col, value=header)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center")

        # Datos
        row_num = 2
        for producto_erp, producto_pricing in results:
            # Calcular costo en ARS
            costo_ars = costos_si_ars.get(producto_erp.item_id)

            # Calcular precio gremio - Verificar override manual primero
            precio_gremio_sin_iva = None
            precio_gremio_con_iva = None
            markup_gremio = None

            # Si existe override manual, usar esos precios
            if producto_erp.item_id in precio_gremio_overrides:
                override = precio_gremio_overrides[producto_erp.item_id]
                precio_gremio_sin_iva = float(override.precio_gremio_sin_iva_manual)
                precio_gremio_con_iva = float(override.precio_gremio_con_iva_manual)
            else:
                # Calcular automáticamente según reglas
                # Primero buscar markup por producto
                if producto_erp.item_id in markups_producto_dict:
                    markup_gremio = markups_producto_dict[producto_erp.item_id]
                # Si no, buscar por marca
                elif producto_erp.marca and producto_erp.marca.upper() in markups_marca_dict:
                    markup_gremio = markups_marca_dict[producto_erp.marca.upper()]

                if markup_gremio is not None and costo_ars and costo_ars > 0:
                    precio_gremio_sin_iva = costo_ars * (1 + varios_porcentaje / 100) * (1 + markup_gremio / 100)
                    iva_producto = producto_erp.iva if producto_erp.iva else 21.0
                    precio_gremio_con_iva = precio_gremio_sin_iva * (1 + iva_producto / 100)

            # Convertir a USD si es necesario
            if currency_id == 2 and tipo_cambio_ajustado and tipo_cambio_ajustado > 0:
                if precio_gremio_sin_iva:
                    precio_gremio_sin_iva = precio_gremio_sin_iva / tipo_cambio_ajustado
                if precio_gremio_con_iva:
                    precio_gremio_con_iva = precio_gremio_con_iva / tipo_cambio_ajustado

            # Filtro de solo productos con precio gremio
            if con_precio_gremio and precio_gremio_sin_iva is None:
                continue

            ws.cell(row=row_num, column=1, value=producto_erp.marca or "")
            ws.cell(row=row_num, column=2, value=producto_erp.categoria or "")
            ws.cell(row=row_num, column=3, value=subcats_dict.get(producto_erp.subcategoria_id, "") or "")
            ws.cell(row=row_num, column=4, value=producto_erp.codigo or "")
            ws.cell(row=row_num, column=5, value=producto_erp.descripcion or "")
            ws.cell(row=row_num, column=6, value=producto_erp.stock or 0)
            ws.cell(row=row_num, column=7, value=round(precio_gremio_sin_iva, 2) if precio_gremio_sin_iva else None)
            ws.cell(row=row_num, column=8, value=round(precio_gremio_con_iva, 2) if precio_gremio_con_iva else None)

            row_num += 1

        # Ajustar anchos de columna
        column_widths = [15, 20, 20, 15, 50, 10, 18, 18]
        for i, width in enumerate(column_widths, 1):
            ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = width

        # Guardar en BytesIO
        output = BytesIO()
        wb.save(output)
        output.seek(0)

        return StreamingResponse(
            output,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": "attachment; filename=lista_gremio.xlsx"},
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Error en exportar_lista_gremio: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error al exportar lista gremio: {str(e)}")


@router.get("/exportar-lista-sugerido")
def exportar_lista_sugerido(
    search: Optional[str] = None,
    con_stock: Optional[bool] = None,
    marcas: Optional[str] = None,
    subcategorias: Optional[str] = None,
    colores: Optional[str] = None,
    con_precio_sugerido: Optional[bool] = None,
    con_mla: Optional[bool] = None,
    estado_mla: Optional[str] = None,
    nuevos_ultimos_7_dias: Optional[bool] = None,
    ingreso: Optional[str] = None,
    ingreso_dias: Optional[int] = None,
    con_pxq: Optional[bool] = None,
    promo_tipos: Optional[str] = None,
    promo_estado: Optional[str] = None,
    con_promo_aplicada: Optional[bool] = None,
    con_promo_sin_aplicar: Optional[bool] = None,
    currency_id: int = 1,  # 1=ARS, 2=USD
    offset_dolar: float = 0,
    equipo_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    """Exporta Lista Precio Sugerido a Excel. Fórmula: costo * (1+varios%) * (1 + (markup_clasica + markup_sugerido)%)."""
    _requerir_permiso_exportar(db, current_user, "lista_sugerido")
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill
    from io import BytesIO
    from fastapi.responses import StreamingResponse
    from sqlalchemy import text
    from app.models.markup_tienda import MarkupTiendaBrand, MarkupTiendaProducto
    from app.services.pricing_calculator import (
        costos_ars_actuales,
        obtener_constantes_pricing,
        obtener_tipo_cambio_actual,
    )

    try:
        # Obtener constantes y tipo de cambio
        constantes = obtener_constantes_pricing(db)
        varios_porcentaje = constantes.get("varios", 7)
        tipo_cambio = obtener_tipo_cambio_actual(db, "USD")

        # Ajustar tipo de cambio con offset
        tipo_cambio_ajustado = tipo_cambio + offset_dolar if tipo_cambio else None

        # Cargar markups sugerido de tienda
        markups_marca = db.query(MarkupTiendaBrand).filter(MarkupTiendaBrand.activo == True).all()
        markups_sugerido_marca_dict = {
            m.brand_desc.upper(): m.markup_sugerido
            for m in markups_marca
            if m.brand_desc and m.markup_sugerido is not None
        }

        markups_producto = db.query(MarkupTiendaProducto).filter(MarkupTiendaProducto.activo == True).all()
        markups_sugerido_producto_dict = {
            m.item_id: m.markup_sugerido for m in markups_producto if m.markup_sugerido is not None
        }

        # Cargar nombres de subcategorías
        subcats_result = db.execute(text("SELECT subcat_id, subcat_desc FROM tb_subcategory"))
        subcats_dict = {row.subcat_id: row.subcat_desc for row in subcats_result}

        layer_activo = resolver_layer_activo(equipo_id, current_user, db)

        # Query base
        query = db.query(ProductoERP, ProductoPricing).outerjoin(
            ProductoPricing, ProductoERP.item_id == ProductoPricing.item_id
        )
        query = join_color_layer(query, layer_activo)

        # Aplicar filtros
        query = _apply_search_filter(query, search)

        if con_stock is not None:
            query = query.filter(ProductoERP.stock > 0 if con_stock else ProductoERP.stock == 0)

        if marcas:
            marcas_list = [m.strip().upper() for m in marcas.split(",")]
            query = query.filter(func.upper(ProductoERP.marca).in_(marcas_list))

        if subcategorias:
            subcat_list = [int(s.strip()) for s in subcategorias.split(",")]
            query = query.filter(ProductoERP.subcategoria_id.in_(subcat_list))

        # Filtro de colores (vista tienda, lee del layer de equipo activo)
        query = filtro_colores(query, colores, color_slot("tienda"))

        # FF-2/FF-3 bugfix: estos filtros faltaban por completo en este
        # endpoint (0 matches per el baseline de spec FF-2/FF-3).
        query = _apply_estado_mla_filter(query, db, estado_mla)
        query = _apply_promo_filters(query, db, promo_tipos, promo_estado, con_promo_aplicada, con_promo_sin_aplicar)
        query = _apply_pxq_filter(query, db, con_pxq)
        query = _apply_con_mla_filter(query, db, con_mla)
        query = _apply_nuevos_7_dias_filter(query, nuevos_ultimos_7_dias)
        query = _apply_ingreso_filter(query, ingreso, ingreso_dias)

        # Ejecutar query
        results = query.order_by(ProductoERP.marca, ProductoERP.codigo).all()

        # Costo SI in pesos, the price base (owner L20), as in the gremio export.
        costos_si_ars = costos_ars_actuales(db, [p.item_id for p, _ in results], tipo_cambio)

        # Crear Excel
        wb = Workbook()
        ws = wb.active
        ws.title = "Lista Sugerido"

        # Headers
        moneda_texto = "USD" if currency_id == 2 else "ARS"
        headers = [
            "Marca",
            "Categoría",
            "Subcategoría",
            "Código",
            "Descripción",
            "Stock",
            "Markup Clásica %",
            "Markup Sugerido %",
            "Markup Total %",
            f"Precio Sugerido {moneda_texto} s/IVA",
            f"Precio Sugerido {moneda_texto} c/IVA",
        ]
        header_fill = PatternFill(start_color="4A7C59", end_color="4A7C59", fill_type="solid")
        header_font = Font(bold=True, color="FFFFFF")

        for col, header in enumerate(headers, 1):
            cell = ws.cell(row=1, column=col, value=header)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center")

        # Datos
        row_num = 2
        for producto_erp, producto_pricing in results:
            # Calcular costo en ARS
            costo_ars = costos_si_ars.get(producto_erp.item_id)

            # Resolver markup_sugerido (producto > marca)
            markup_sugerido_valor = None
            if producto_erp.item_id in markups_sugerido_producto_dict:
                markup_sugerido_valor = markups_sugerido_producto_dict[producto_erp.item_id]
            elif producto_erp.marca and producto_erp.marca.upper() in markups_sugerido_marca_dict:
                markup_sugerido_valor = markups_sugerido_marca_dict[producto_erp.marca.upper()]

            # markup_clasica viene de markup_calculado
            markup_clasica = producto_pricing.markup_calculado if producto_pricing else None

            # Calcular precio sugerido
            precio_sugerido_sin_iva = None
            precio_sugerido_con_iva = None
            markup_total = None

            if markup_clasica is not None and costo_ars and costo_ars > 0:
                # Si no hay markup_sugerido configurado, usar 0 (precio = solo markup_clasica)
                effective_sugerido = markup_sugerido_valor if markup_sugerido_valor is not None else 0.0
                markup_total = markup_clasica + effective_sugerido
                precio_sugerido_sin_iva = costo_ars * (1 + varios_porcentaje / 100) * (1 + markup_total / 100)
                iva_producto = producto_erp.iva if producto_erp.iva else 21.0
                precio_sugerido_con_iva = precio_sugerido_sin_iva * (1 + iva_producto / 100)

            # Convertir a USD si es necesario
            if currency_id == 2 and tipo_cambio_ajustado and tipo_cambio_ajustado > 0:
                if precio_sugerido_sin_iva:
                    precio_sugerido_sin_iva = precio_sugerido_sin_iva / tipo_cambio_ajustado
                if precio_sugerido_con_iva:
                    precio_sugerido_con_iva = precio_sugerido_con_iva / tipo_cambio_ajustado

            # Filtro de solo productos con precio sugerido
            if con_precio_sugerido and precio_sugerido_sin_iva is None:
                continue

            ws.cell(row=row_num, column=1, value=producto_erp.marca or "")
            ws.cell(row=row_num, column=2, value=producto_erp.categoria or "")
            ws.cell(row=row_num, column=3, value=subcats_dict.get(producto_erp.subcategoria_id, "") or "")
            ws.cell(row=row_num, column=4, value=producto_erp.codigo or "")
            ws.cell(row=row_num, column=5, value=producto_erp.descripcion or "")
            ws.cell(row=row_num, column=6, value=producto_erp.stock or 0)
            ws.cell(row=row_num, column=7, value=round(markup_clasica, 2) if markup_clasica is not None else None)
            ws.cell(
                row=row_num,
                column=8,
                value=round(markup_sugerido_valor, 2) if markup_sugerido_valor is not None else None,
            )
            ws.cell(row=row_num, column=9, value=round(markup_total, 2) if markup_total is not None else None)
            ws.cell(
                row=row_num, column=10, value=round(precio_sugerido_sin_iva, 2) if precio_sugerido_sin_iva else None
            )
            ws.cell(
                row=row_num, column=11, value=round(precio_sugerido_con_iva, 2) if precio_sugerido_con_iva else None
            )

            row_num += 1

        # Ajustar anchos de columna
        column_widths = [15, 20, 20, 15, 50, 10, 16, 16, 14, 20, 20]
        for i, width in enumerate(column_widths, 1):
            ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = width

        # Guardar en BytesIO
        output = BytesIO()
        wb.save(output)
        output.seek(0)

        return StreamingResponse(
            output,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": "attachment; filename=lista_sugerido.xlsx"},
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Error en exportar_lista_sugerido: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error al exportar lista sugerido: {str(e)}")


@router.get("/exportar-lista-web-transferencia")
def exportar_lista_web_transferencia(
    search: Optional[str] = None,
    con_stock: Optional[bool] = None,
    marcas: Optional[str] = None,
    subcategorias: Optional[str] = None,
    colores: Optional[str] = None,
    con_mla: Optional[bool] = None,
    estado_mla: Optional[str] = None,
    nuevos_ultimos_7_dias: Optional[bool] = None,
    ingreso: Optional[str] = None,
    ingreso_dias: Optional[int] = None,
    con_pxq: Optional[bool] = None,
    promo_tipos: Optional[str] = None,
    promo_estado: Optional[str] = None,
    con_promo_aplicada: Optional[bool] = None,
    con_promo_sin_aplicar: Optional[bool] = None,
    currency_id: int = 1,  # 1=ARS, 2=USD
    offset_dolar: float = 0,  # Offset para el tipo de cambio
    equipo_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    """Exporta Lista Web Transferencia a Excel con formato de lista (como Lista Gremio).
    Usa el precio_web_transferencia almacenado. Soporta ARS y USD."""
    _requerir_permiso_exportar(db, current_user, "lista_web_transferencia")
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill
    from io import BytesIO
    from fastapi.responses import StreamingResponse
    from sqlalchemy import text
    from app.services.pricing_calculator import obtener_tipo_cambio_actual

    try:
        # Obtener tipo de cambio
        tipo_cambio = obtener_tipo_cambio_actual(db, "USD")

        # Ajustar tipo de cambio con offset
        tipo_cambio_ajustado = tipo_cambio + offset_dolar if tipo_cambio else None

        # Cargar nombres de subcategorías
        subcats_result = db.execute(text("SELECT subcat_id, subcat_desc FROM tb_subcategory"))
        subcats_dict = {row.subcat_id: row.subcat_desc for row in subcats_result}

        layer_activo = resolver_layer_activo(equipo_id, current_user, db)

        # Query base: solo productos con web transferencia activa y precio definido
        query = (
            db.query(ProductoERP, ProductoPricing)
            .join(ProductoPricing, ProductoERP.item_id == ProductoPricing.item_id)
            .filter(
                ProductoPricing.participa_web_transferencia == True,
                ProductoPricing.precio_web_transferencia.isnot(None),
            )
        )
        query = join_color_layer(query, layer_activo)

        # Aplicar filtros
        query = _apply_search_filter(query, search)

        if con_stock is not None:
            query = query.filter(ProductoERP.stock > 0 if con_stock else ProductoERP.stock == 0)

        if marcas:
            marcas_list = [m.strip().upper() for m in marcas.split(",")]
            query = query.filter(func.upper(ProductoERP.marca).in_(marcas_list))

        if subcategorias:
            subcat_list = [int(s.strip()) for s in subcategorias.split(",")]
            query = query.filter(ProductoERP.subcategoria_id.in_(subcat_list))

        # Filtro de colores (vista tienda, lee del layer de equipo activo)
        query = filtro_colores(query, colores, color_slot("tienda"))

        # FF-2/FF-3 bugfix: estos filtros faltaban por completo en este
        # endpoint (0 matches per el baseline de spec FF-2/FF-3).
        query = _apply_estado_mla_filter(query, db, estado_mla)
        query = _apply_promo_filters(query, db, promo_tipos, promo_estado, con_promo_aplicada, con_promo_sin_aplicar)
        query = _apply_pxq_filter(query, db, con_pxq)
        query = _apply_con_mla_filter(query, db, con_mla)
        query = _apply_nuevos_7_dias_filter(query, nuevos_ultimos_7_dias)
        query = _apply_ingreso_filter(query, ingreso, ingreso_dias)

        # Ejecutar query
        results = query.order_by(ProductoERP.marca, ProductoERP.codigo).all()

        # Crear Excel
        wb = Workbook()
        ws = wb.active
        ws.title = "Lista Web Transferencia"

        # Headers
        moneda_texto = "USD" if currency_id == 2 else "ARS"
        headers = [
            "Marca",
            "Categoría",
            "Subcategoría",
            "Código",
            "Descripción",
            "Stock",
            f"Precio Web Transf. {moneda_texto} s/IVA",
            f"Precio Web Transf. {moneda_texto} c/IVA",
        ]
        header_fill = PatternFill(start_color="2E7D32", end_color="2E7D32", fill_type="solid")
        header_font = Font(bold=True, color="FFFFFF")

        for col, header in enumerate(headers, 1):
            cell = ws.cell(row=1, column=col, value=header)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center")

        # Datos
        row_num = 2
        for producto_erp, producto_pricing in results:
            precio_con_iva = float(producto_pricing.precio_web_transferencia)

            # Derivar precio sin IVA
            iva_producto = producto_erp.iva if producto_erp.iva else 21.0
            precio_sin_iva = precio_con_iva / (1 + iva_producto / 100)

            # Convertir a USD si es necesario
            if currency_id == 2 and tipo_cambio_ajustado and tipo_cambio_ajustado > 0:
                precio_sin_iva = precio_sin_iva / tipo_cambio_ajustado
                precio_con_iva = precio_con_iva / tipo_cambio_ajustado

            ws.cell(row=row_num, column=1, value=producto_erp.marca or "")
            ws.cell(row=row_num, column=2, value=producto_erp.categoria or "")
            ws.cell(row=row_num, column=3, value=subcats_dict.get(producto_erp.subcategoria_id, "") or "")
            ws.cell(row=row_num, column=4, value=producto_erp.codigo or "")
            ws.cell(row=row_num, column=5, value=producto_erp.descripcion or "")
            ws.cell(row=row_num, column=6, value=producto_erp.stock or 0)
            ws.cell(row=row_num, column=7, value=round(precio_sin_iva, 2))
            ws.cell(row=row_num, column=8, value=round(precio_con_iva, 2))

            row_num += 1

        # Ajustar anchos de columna
        column_widths = [15, 20, 20, 15, 50, 10, 22, 22]
        for i, width in enumerate(column_widths, 1):
            ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = width

        # Guardar en BytesIO
        output = BytesIO()
        wb.save(output)
        output.seek(0)

        return StreamingResponse(
            output,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": "attachment; filename=lista_web_transferencia.xlsx"},
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Error en exportar_lista_web_transferencia: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error al exportar lista web transferencia: {str(e)}")
