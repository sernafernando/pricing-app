"""The Tienda list's filters (`GET /productos/tienda`), in one place, for every endpoint that must work over exactly
the products the list shows: the list itself, "Calcular Web Transf." (`calcular-web-masivo`) and the exports Tienda's
ExportModal calls (`exportar-vista-actual`, `exportar-clasica`, `exportar-web-transferencia`), which send
`vista=tienda`.

Before (#2438 review), calc and the exports applied their own copies of these filters, and they drifted: "Sin stock"
was dropped (calc rewrote 4597 products, the list showed 3538), search was not normalized ("tplink": 430 listed, 80
recalculated) and the export ignored "Sin Web Transf.".
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from datetime import UTC, date, datetime, timedelta
from typing import Any, Mapping, Optional

from sqlalchemy import and_, func, or_, select, tuple_
from sqlalchemy.orm import Query, Session

from app.models.producto import ProductoERP, ProductoPricing
from app.services import ingresos_stock
from app.services.producto_banlist_filtro import excluir_baneados
from app.services.tienda_nube_filtro import aplicar_filtro_tienda_nube
from app.services.tienda_web_transf import markup_web_vivo_sql, unir_costos_si
from app.utils.text import LIKE_ESCAPE, like_contains

VISTA_TIENDA = "tienda"


@dataclass(frozen=True)
class FiltrosTienda:
    """Every filter of `GET /productos/tienda`, by the list's own parameter names."""

    search: Optional[str] = None
    categoria: Optional[str] = None
    marcas: Optional[str] = None
    subcategorias: Optional[str] = None
    con_stock: Optional[bool] = None
    con_precio: Optional[bool] = None
    audit_usuarios: Optional[str] = None
    audit_tipos_accion: Optional[str] = None
    audit_fecha_desde: Optional[str] = None
    audit_fecha_hasta: Optional[str] = None
    con_rebate: Optional[bool] = None
    con_oferta: Optional[bool] = None
    con_web_transf: Optional[bool] = None
    tn_con_descuento: Optional[bool] = None
    tn_sin_descuento: Optional[bool] = None
    tn_no_publicado: Optional[bool] = None
    markup_clasica_positivo: Optional[bool] = None
    markup_rebate_positivo: Optional[bool] = None
    markup_oferta_positivo: Optional[bool] = None
    markup_web_transf_positivo: Optional[bool] = None
    out_of_cards: Optional[bool] = None
    colores: Optional[str] = None
    pms: Optional[str] = None
    con_mla: Optional[bool] = None
    estado_mla: Optional[str] = None
    nuevos_ultimos_7_dias: Optional[bool] = None
    ingreso: Optional[str] = None  # D3d: nuevos | reingresos
    ingreso_dias: Optional[int] = None  # its period, 7 days by default

    @classmethod
    def desde_parametros(cls, params: Mapping[str, Any]) -> "FiltrosTienda":
        """From the calc body's `filtros` or an export's query parameters: the same names as the list, except the
        Tienda Nube flags, which the modals send as `tiendanube_*`. Anything else is ignored."""
        nombres = {f.name for f in fields(cls)}
        valores = {}
        for clave, valor in params.items():
            if clave.startswith("tiendanube_"):
                clave = "tn_" + clave[len("tiendanube_") :]
            if clave in nombres:
                valores[clave] = valor
        return cls(**valores)


def _desde_fecha_audit(valor: str, *, hasta: bool) -> datetime:
    try:
        fecha = datetime.strptime(valor, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        try:
            fecha = datetime.strptime(valor, "%Y-%m-%d %H:%M")
        except ValueError:
            try:
                fecha = datetime.strptime(valor, "%Y-%m-%d")
                if hasta:
                    fecha = fecha.replace(hour=23, minute=59, second=59)
            except ValueError:
                fecha = datetime.combine(date.today(), datetime.max.time() if hasta else datetime.min.time())
    return fecha + timedelta(hours=3)


def aplicar_filtros_tienda(query: Query, db: Session, f: FiltrosTienda) -> Optional[Query]:
    """`query` (over `ProductoERP` outer-joined to `ProductoPricing` and the color layer) narrowed by every list filter
    but the live Web Transf. markup (`filtrar_markup_web_vivo`, it needs the request's constants and rate).

    None means "no product": the audit filter or the PMs matched nothing (the list answers an empty page then).
    """
    from app.api.endpoints.productos_shared import color_slot, filtro_colores

    query = excluir_baneados(query)

    if f.audit_usuarios or f.audit_tipos_accion or f.audit_fecha_desde or f.audit_fecha_hasta:
        from app.models.auditoria import Auditoria, es_de_producto

        filtros_audit = [Auditoria.item_id.isnot(None), es_de_producto()]
        if f.audit_usuarios:
            filtros_audit.append(Auditoria.usuario_id.in_([int(u) for u in f.audit_usuarios.split(",")]))
        if f.audit_tipos_accion:
            filtros_audit.append(Auditoria.tipo_accion.in_(f.audit_tipos_accion.split(",")))
        if f.audit_fecha_desde:
            filtros_audit.append(Auditoria.fecha >= _desde_fecha_audit(f.audit_fecha_desde, hasta=False))
        if f.audit_fecha_hasta:
            filtros_audit.append(Auditoria.fecha <= _desde_fecha_audit(f.audit_fecha_hasta, hasta=True))

        item_ids = [item_id for (item_id,) in db.query(Auditoria.item_id).filter(and_(*filtros_audit)).distinct()]
        if not item_ids:
            return None
        query = query.filter(ProductoERP.item_id.in_(item_ids))

    if f.search:
        # Normalized: no dashes or spaces, upper case ("tp-link", "TP Link" and "tplink" find the same products).
        search_normalized = f.search.replace("-", "").replace(" ", "").upper()
        query = query.filter(
            or_(
                func.replace(func.replace(func.upper(ProductoERP.descripcion), "-", ""), " ", "").like(
                    like_contains(search_normalized), escape=LIKE_ESCAPE
                ),
                func.replace(func.replace(func.upper(ProductoERP.marca), "-", ""), " ", "").like(
                    like_contains(search_normalized), escape=LIKE_ESCAPE
                ),
                func.replace(func.upper(ProductoERP.codigo), "-", "").like(
                    like_contains(search_normalized), escape=LIKE_ESCAPE
                ),
            )
        )
    if f.categoria:
        query = query.filter(ProductoERP.categoria == f.categoria)
    if f.marcas:
        query = query.filter(ProductoERP.marca.in_([m.strip() for m in f.marcas.split(",")]))
    if f.subcategorias:
        query = query.filter(ProductoERP.subcategoria_id.in_([int(s.strip()) for s in f.subcategorias.split(",")]))

    # PMs: pairs (marca, categoria)
    if f.pms:
        from app.models.marca_pm import MarcaPM

        pm_ids = [int(pm.strip()) for pm in f.pms.split(",")]
        pares_pm = db.query(MarcaPM.marca, MarcaPM.categoria).filter(MarcaPM.usuario_id.in_(pm_ids)).all()
        if not pares_pm:
            return None
        pares_upper = [(m.upper(), c.upper()) for m, c in pares_pm]
        query = query.filter(tuple_(func.upper(ProductoERP.marca), func.upper(ProductoERP.categoria)).in_(pares_upper))

    if f.con_stock is True:
        query = query.filter(ProductoERP.stock > 0)
    elif f.con_stock is False:
        query = query.filter(ProductoERP.stock == 0)
    if f.con_precio is True:
        query = query.filter(ProductoPricing.precio_lista_ml.isnot(None))
    elif f.con_precio is False:
        query = query.filter(or_(ProductoPricing.precio_lista_ml.is_(None), ProductoPricing.item_id.is_(None)))

    if f.con_rebate is not None:
        if f.con_rebate:
            query = query.filter(ProductoPricing.participa_rebate == True)  # noqa: E712
        else:
            query = query.filter(
                or_(ProductoPricing.participa_rebate == False, ProductoPricing.participa_rebate.is_(None))  # noqa: E712
            )

    if f.con_web_transf is not None:
        if f.con_web_transf:
            query = query.filter(ProductoPricing.participa_web_transferencia == True)  # noqa: E712
        else:
            query = query.filter(
                or_(
                    ProductoPricing.participa_web_transferencia == False,  # noqa: E712
                    ProductoPricing.participa_web_transferencia.is_(None),
                )
            )

    query = aplicar_filtro_tienda_nube(query, f.tn_con_descuento, f.tn_sin_descuento, f.tn_no_publicado)

    # Markups (True = positive, False = negative), stored; the Web Transf. one is live (`filtrar_markup_web_vivo`).
    for positivo, columna in (
        (f.markup_clasica_positivo, ProductoPricing.markup_calculado),
        (f.markup_rebate_positivo, ProductoPricing.markup_rebate),
        (f.markup_oferta_positivo, ProductoPricing.markup_oferta),
    ):
        if positivo is not None:
            query = query.filter(columna > 0 if positivo else columna < 0)

    if f.out_of_cards is not None:
        if f.out_of_cards:
            query = query.filter(ProductoPricing.out_of_cards == True)  # noqa: E712
        else:
            query = query.filter(
                or_(ProductoPricing.out_of_cards == False, ProductoPricing.out_of_cards.is_(None))  # noqa: E712
            )

    # Offers in force on MercadoLibre
    if f.con_oferta is not None:
        from app.models.oferta_ml import OfertaML
        from app.models.publicacion_ml import PublicacionML

        hoy = date.today()
        con_oferta_vigente = (
            db.query(PublicacionML.item_id)
            .join(OfertaML, PublicacionML.mla == OfertaML.mla)
            .filter(OfertaML.fecha_desde <= hoy, OfertaML.fecha_hasta >= hoy, OfertaML.pvp_seller.isnot(None))
            .distinct()
            .scalar_subquery()
        )
        if f.con_oferta:
            query = query.filter(ProductoERP.item_id.in_(con_oferta_vigente))
        else:
            query = query.filter(~ProductoERP.item_id.in_(con_oferta_vigente))

    # Colors: the Tienda slot of the active team's layer
    query = filtro_colores(query, f.colores, color_slot(VISTA_TIENDA))

    if f.con_mla is not None or f.estado_mla:
        from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado

        con_publicacion = (
            db.query(MercadoLibreItemPublicado.item_id)
            .filter(MercadoLibreItemPublicado.mlp_id.isnot(None))
            .distinct()
            .subquery()
        )
        activas = (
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

        if f.con_mla is True:
            query = query.filter(ProductoERP.item_id.in_(select(con_publicacion.c.item_id)))
        elif f.con_mla is False:
            from app.models.item_sin_mla_banlist import ItemSinMLABanlist

            en_banlist_sin_mla = db.query(ItemSinMLABanlist.item_id).subquery()
            query = query.filter(
                ~ProductoERP.item_id.in_(select(con_publicacion.c.item_id)),
                ~ProductoERP.item_id.in_(select(en_banlist_sin_mla.c.item_id)),
            )

        if f.estado_mla == "activa":
            query = query.filter(ProductoERP.item_id.in_(select(activas.c.item_id)))
        elif f.estado_mla == "pausada":
            query = query.filter(
                ProductoERP.item_id.in_(select(con_publicacion.c.item_id)),
                ~ProductoERP.item_id.in_(select(activas.c.item_id)),
            )

    if f.nuevos_ultimos_7_dias:
        query = query.filter(ProductoERP.fecha_sync >= datetime.now(UTC) - timedelta(days=7))

    if f.ingreso:
        query = query.filter(ingresos_stock.condicion_ingreso(ProductoERP.item_id, f.ingreso, f.ingreso_dias))

    return query


def filtrar_markup_web_vivo(
    query: Query,
    positivo: Optional[bool],
    tipo_cambio_usd: Optional[float],
    constantes: Mapping[str, Any],
    costos=None,
):
    """The list's "Markup Web Transf." filter, on the live markup the rows show (never the stored one). Returns the
    query and the costo SI subquery it joined (`costos` when given, so the list's sort shares one join)."""
    if positivo is None:
        return query, costos
    if costos is None:
        query, costos = unir_costos_si(query, tipo_cambio_usd)
    from app.services.pricing_calculator import porcentaje_tienda

    markup_web = markup_web_vivo_sql(costos, constantes["comision_tienda_nube"], porcentaje_tienda(constantes))
    return query.filter(markup_web > 0 if positivo else markup_web < 0), costos


def alcance_tienda(db: Session, current_user, filtros: FiltrosTienda, equipo_id: Optional[int] = None):
    """The `item_id`s the Tienda list shows for `filtros` (every page), as a SELECT for `item_id IN (...)`, or None
    when no product matches. `equipo_id` picks the color layer, as on the list."""
    from app.api.endpoints.productos_shared import get_global_equipo_id, join_color_layer, resolver_layer_activo
    from app.services.pricing_calculator import obtener_constantes_pricing, obtener_tipo_cambio_actual

    layer = resolver_layer_activo(equipo_id, current_user, db, get_global_equipo_id(db))
    query = db.query(ProductoERP.item_id).outerjoin(ProductoPricing, ProductoERP.item_id == ProductoPricing.item_id)
    query = aplicar_filtros_tienda(join_color_layer(query, layer), db, filtros)
    if query is None:
        return None
    if filtros.markup_web_transf_positivo is not None:
        query, _ = filtrar_markup_web_vivo(
            query,
            filtros.markup_web_transf_positivo,
            obtener_tipo_cambio_actual(db, "USD"),
            obtener_constantes_pricing(db),
        )
    return query.subquery()


def filtrar_como_tienda(query: Query, db: Session, current_user, filtros: FiltrosTienda, equipo_id=None) -> Query:
    """`query` (over `ProductoERP`) narrowed to exactly the products the Tienda list shows for `filtros`."""
    from sqlalchemy import false

    alcance = alcance_tienda(db, current_user, filtros, equipo_id)
    if alcance is None:
        return query.filter(false())
    return query.filter(ProductoERP.item_id.in_(select(alcance.c.item_id)))
