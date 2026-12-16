import asyncio
import hashlib
import httpx
import logging
import time
from typing import Any, Dict, List, Set

from sqlalchemy import and_, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.constants import get_system_user_id
from app.models.producto import ProductoERP, ProductoPricing
from app.models.tb_brand import TBBrand
from app.models.tb_category import TBCategory
from app.models.tb_item import TBItem
from app.models.tb_subcategory import TBSubCategory
from app.services.tn_vinculaciones.encolar import MOTIVO_STOCK, encolar_tn
from app.utils.text import decode_html_entities

logger = logging.getLogger(__name__)


def _encolar_tn_sin_frenar(db: Session, item_ids: list[int]) -> None:
    """Enqueue the items whose stock changed for the TN push, in the batch's transaction, inside a savepoint: the
    outbox is secondary, so a failure there is logged and never rolls back the stock (the nightly TN review catches
    those items)."""
    if not item_ids:
        return
    try:
        with db.begin_nested():
            encolar_tn(db, item_ids, MOTIVO_STOCK)
    except Exception:
        logger.exception("erp_sync: TN push enqueue failed for %d items; stock kept", len(item_ids))


# Timeout legacy para el fetch HTTP del gbp-parser. Conservado por si se
# necesita el fetch remoto como fallback, pero el flujo principal ahora usa
# fetch_productos_local() que ejecuta la query directo en PostgreSQL.
ERP_FETCH_TIMEOUT = 300.0


# ERP categories that are not for sale: "Cargar Rubro / Categoria", Servicios, PRODUCCIÓN. The product query skips
# them, and `sincronizar_visibilidad` flags `oculto_por_categoria` on a product already in `productos_erp` once its GBP
# category becomes one.
CATEGORIAS_EXCLUIDAS = (1, 67, 72)

# Query optimizada espejo de la del gbp-parser (scriptItem extendido) ejecutada
# 100% local sobre las tablas espejo del ERP. Usa LATERAL JOIN en lugar de
# OUTER APPLY (equivalente PostgreSQL) y devuelve los mismos campos que la
# query SQL Server original para mantener compatibilidad con el resto del sync.
PRODUCTOS_LOCAL_SQL = f"""
SELECT DISTINCT
    ti.item_id                                              AS "Item_ID",
    tc.cat_desc                                             AS "Categoría",
    tb.brand_desc                                           AS "Marca",
    ti.item_code                                            AS "Código",
    UPPER(ti.item_desc)                                     AS "Descripción",

    CASE costo.curr_id WHEN 1 THEN 'ARS' WHEN 2 THEN 'USD' END  AS "Moneda_Costo",
    historia_costo.iclh_price                               AS "iclh_price",
    costo.coslis_price                                      AS "coslis_price",

    CASE tpli.curr_id WHEN 1 THEN 'ARS' WHEN 2 THEN 'USD' END   AS "Moneda",
    upp.it_price                                            AS "UPP",
    tpli.prli_price                                         AS "Lista_Precios_ML",

    ttn.tax_percentage                                      AS "IVA",
    tbmlip.mlp_price4freeshipping                           AS "Envío",
    ml_best.mlp_lastpriceinformedbyml                       AS "Precio_Publicado",
    tsc.subcat_id                                           AS "subcat_id",

    CASE
        WHEN ml_best.item_id IS NULL THEN NULL
        WHEN ml_best.mlp_active THEN 'Publicado'
        ELSE 'Pausado'
    END                                                     AS "Estado",

    ml_best.mlp_publicationid                               AS "MLA",
    ti.item_liquidation                                     AS "item_liquidation"

FROM tb_item ti
LEFT JOIN tb_category tc
    ON tc.comp_id = ti.comp_id AND tc.cat_id = ti.cat_id
LEFT JOIN tb_subcategory tsc
    ON tsc.comp_id = ti.comp_id AND tsc.cat_id = ti.cat_id AND tsc.subcat_id = ti.subcat_id
LEFT JOIN tb_brand tb
    ON tb.comp_id = ti.comp_id AND tb.brand_id = ti.brand_id
LEFT JOIN tb_mercadolibre_items_publicados tbmlip
    ON tbmlip.comp_id = ti.comp_id AND tbmlip.item_id = ti.item_id
LEFT JOIN tb_item_storage tis
    ON tis.comp_id = ti.comp_id AND tis.item_id = ti.item_id
LEFT JOIN tb_item_taxes tit
    ON tit.comp_id = ti.comp_id AND tit.item_id = ti.item_id
LEFT JOIN tb_tax_name ttn
    ON ttn.comp_id = ti.comp_id AND ttn.tax_id = tit.tax_id
LEFT JOIN tb_storage ts
    ON ts.comp_id = ti.comp_id AND ts.stor_id = tis.stor_id
INNER JOIN tb_price_list_items tpli
    ON tpli.comp_id = ti.comp_id AND tpli.item_id = ti.item_id AND tpli.prli_id = 4

LEFT JOIN LATERAL (
    SELECT ticl2.curr_id, ticl2.coslis_price
    FROM tb_item_cost_list ticl2
    WHERE ticl2.item_id = ti.item_id AND ticl2.coslis_id = 1
    LIMIT 1
) costo ON true

LEFT JOIN LATERAL (
    SELECT ticlh2.iclh_price
    FROM tb_item_cost_list_history ticlh2
    WHERE ticlh2.item_id = ti.item_id AND ticlh2.coslis_id = 1
    ORDER BY ticlh2.iclh_id DESC
    LIMIT 1
) historia_costo ON true

LEFT JOIN LATERAL (
    SELECT tit2.it_price
    FROM tb_item_transactions tit2
    WHERE tit2.item_id = ti.item_id AND tit2.puco_id = 10 AND tit2.stor_id = 1 AND tit2.it_price > 0
    ORDER BY tit2.it_cd DESC
    LIMIT 1
) upp ON true

LEFT JOIN LATERAL (
    SELECT mlp2.item_id, mlp2.mlp_lastpriceinformedbyml, mlp2.mlp_active, mlp2.mlp_publicationid
    FROM tb_mercadolibre_items_publicados mlp2
    WHERE mlp2.item_id = ti.item_id AND mlp2.mlp_listing_type_id = 'gold_special'
    ORDER BY
        CASE WHEN mlp2.mlp_catalog_listing THEN 0 ELSE 1 END,
        mlp2.mlp_lastupdate DESC NULLS LAST
    LIMIT 1
) ml_best ON true

WHERE
    (ts.stor_id IS NULL OR ts.stor_id <> 17)
    AND tc.cat_id NOT IN ({", ".join(map(str, CATEGORIAS_EXCLUIDAS))})
    AND (tis.stor_id = 1 OR tis.stor_id IS NULL)
    AND (tbmlip.mlp_listing_type_id = 'gold_special' OR tbmlip.mlp_listing_type_id IS NULL)
"""

# Stock por item del depósito 1 (reemplaza el fetch HTTP a ItemStorage_funGetXMLData).
STOCK_LOCAL_SQL = """
SELECT item_id, COALESCE(itst_cant, 0) AS stock
FROM tb_item_storage
WHERE stor_id = 1
"""


def convertir_a_numero(valor, default=0):
    """Convierte string a número, maneja decimales"""
    try:
        if valor is None or valor == "":
            return default
        if isinstance(valor, (int, float)):
            return valor
        return float(str(valor).replace(",", ""))
    except:
        return default


def convertir_a_entero(valor, default=0):
    """Convierte a entero, truncando decimales"""
    try:
        num = convertir_a_numero(valor, default)
        return int(float(num))
    except:
        return default


async def fetch_productos_erp() -> List[Dict]:
    """Trae productos del ERP via gbp-parser (localhost)"""
    start = time.monotonic()
    async with httpx.AsyncClient(timeout=ERP_FETCH_TIMEOUT) as client:
        response = await client.post(settings.GBP_PARSER_URL, json={"intExpgr_id": 64})
        response.raise_for_status()
        data = response.json()
    elapsed = time.monotonic() - start
    logger.info("fetch_productos_erp: %d items en %.1fs", len(data), elapsed)
    return data


async def fetch_stock_erp() -> Dict[int, int]:
    """Trae stock de todos los productos via gbp-parser (localhost)"""
    start = time.monotonic()
    async with httpx.AsyncClient(timeout=ERP_FETCH_TIMEOUT) as client:
        response = await client.get(
            settings.GBP_PARSER_URL, params={"opName": "ItemStorage_funGetXMLData", "intStor_id": 1, "intItem_id": -1}
        )
        response.raise_for_status()
        data = response.json()

        stock_dict = {}
        for item in data:
            item_id = convertir_a_entero(item.get("item_id"))
            stock = convertir_a_entero(item.get("Stock", 0))
            stock_dict[item_id] = stock

    elapsed = time.monotonic() - start
    logger.info("fetch_stock_erp: %d items en %.1fs", len(stock_dict), elapsed)
    return stock_dict


def calcular_hash(producto: Dict) -> str:
    """Calcula hash de los datos relevantes para detectar cambios.

    Este hash es lo ÚNICO que decide si se reescriben las columnas de
    `productos_erp` (ver el `elif hash_datos != hash_nuevo` más abajo; la rama
    `else` solo parchea `stock`). Todo campo que se persista y pueda cambiar
    solo en el ERP tiene que estar acá, o el cambio queda invisible.

    Faltaban 4 de los campos que el sync persiste, y cada uno tenía el mismo
    modo de falla — un cambio aislado en el ERP quedaba invisible para siempre:

    - `Moneda_Costo`: cambiar `tb_item_cost_list.curr_id` sin tocar
      `coslis_price` dejaba `moneda_costo` congelado en la moneda vieja, y el
      mismo número de costo pasaba a leerse en la moneda equivocada (reportado
      en el item_id 1972).
    - `Marca` / `Categoría` / `subcat_id`: una recategorización sin cambio de
      precio ni de stock no se propagaba. `subcategoria_id` alimenta
      `obtener_grupo_subcategoria` -> comisión ML -> markup, así que el
      producto seguía cotizando con el grupo de comisión viejo.

    Cambiar esta lista invalida todos los `hash_datos` persistidos: el primer
    sync posterior marca TODOS los productos como actualizados (una sola
    corrida) y de paso corrige los que ya venían driftados.
    """
    campos = (
        producto.get("Código", ""),
        producto.get("coslis_price", 0),
        producto.get("Moneda_Costo", ""),
        producto.get("Descripción", ""),
        producto.get("Marca", ""),
        producto.get("Categoría", ""),
        producto.get("subcat_id", ""),
        producto.get("Stock", 0),
        producto.get("Envío", 0),
        producto.get("IVA", 0),
    )
    # Separador explícito: concatenar en crudo hace que Marca="AB" + Categoría="C"
    # colisione con "A" + "BC". \x1f (unit separator) no aparece en datos del ERP.
    datos = "\x1f".join(str(campo) for campo in campos)
    return hashlib.sha256(datos.encode()).hexdigest()


def fetch_productos_local(db: Session) -> List[Dict]:
    """Ejecuta la query optimizada sobre las tablas espejo locales en PostgreSQL.

    Reemplaza el fetch HTTP al gbp-parser (que tarda 2+ min). Asume que las tablas
    espejo (`tb_item`, `tb_price_list_items`, `tb_item_storage`, etc.) están al día
    via cron de `sync_all_incremental`.
    """
    start = time.monotonic()
    result = db.execute(text(PRODUCTOS_LOCAL_SQL))
    productos = [dict(row._mapping) for row in result]
    elapsed = time.monotonic() - start
    logger.info("✅ fetch_productos_local: %d items en %.2fs", len(productos), elapsed)
    return productos


def fetch_stock_local(db: Session) -> Dict[int, int]:
    """Trae el stock por item del depósito 1 desde tb_item_storage local."""
    start = time.monotonic()
    result = db.execute(text(STOCK_LOCAL_SQL))
    stock_dict = {row.item_id: convertir_a_entero(row.stock) for row in result}
    elapsed = time.monotonic() - start
    logger.info("✅ fetch_stock_local: %d items en %.2fs", len(stock_dict), elapsed)
    return stock_dict


ABM_FIELDS = ("codigo", "descripcion", "marca", "categoria", "subcategoria_id")


def abm_desactualizados(db: Session, emitidos: Set[int]) -> List[Dict[str, Any]]:
    """ABM fields of the products the ERP query no longer returns, where they differ from `tb_item`.

    `PRODUCTOS_LOCAL_SQL` skips items of the excluded categories (1, 67, 72), not in price list 4, or stored only in
    depot 17. A GBP ABM that moves a product there (item 3443: code 2611 -> NBD4-16, to PRODUCCIÓN) makes the main
    loop skip it for good, so its `productos_erp` row kept the old code, description, brand and category. The values
    here mirror the query's: uppercased decoded description, code without quotes, brand/category names, and the
    subcategory only when `tb_subcategory` has it. Products with no `tb_item` row are left alone.

    Returns one `{"item_id", "cambios": {field: (stored, erp)}}` per drifted product, ordered by item_id.
    """
    filas = (
        db.query(ProductoERP, TBItem, TBBrand.brand_desc, TBCategory.cat_desc, TBSubCategory.subcat_id)
        .join(TBItem, TBItem.item_id == ProductoERP.item_id)
        .outerjoin(TBBrand, and_(TBBrand.comp_id == TBItem.comp_id, TBBrand.brand_id == TBItem.brand_id))
        .outerjoin(TBCategory, and_(TBCategory.comp_id == TBItem.comp_id, TBCategory.cat_id == TBItem.cat_id))
        .outerjoin(
            TBSubCategory,
            and_(
                TBSubCategory.comp_id == TBItem.comp_id,
                TBSubCategory.cat_id == TBItem.cat_id,
                TBSubCategory.subcat_id == TBItem.subcat_id,
            ),
        )
        .order_by(ProductoERP.item_id, TBItem.comp_id)
        .all()
    )
    resultado: List[Dict[str, Any]] = []
    vistos: Set[int] = set()
    for producto, item, marca, categoria, subcat_id in filas:
        if producto.item_id in emitidos or producto.item_id in vistos:
            continue
        vistos.add(producto.item_id)
        erp = {
            "codigo": (item.item_code or "").replace('"', ""),
            "descripcion": decode_html_entities((item.item_desc or "").upper()),
            "marca": marca,
            "categoria": categoria,
            "subcategoria_id": subcat_id,
        }
        cambios = {
            campo: (getattr(producto, campo), valor)
            for campo, valor in erp.items()
            if getattr(producto, campo) != valor
        }
        if cambios:
            resultado.append({"item_id": producto.item_id, "cambios": cambios})
    return resultado


def refrescar_abm_fuera_de_query(db: Session, emitidos: Set[int]) -> int:
    """Write the drift `abm_desactualizados` finds; returns how many products changed. Never touches cost or stock.

    An empty `emitidos` means the mirror query returned nothing (broken mirror), so nothing is refreshed. The caller
    commits, together with `sincronizar_visibilidad`: both land or neither does.
    """
    if not emitidos:
        return 0
    desactualizados = abm_desactualizados(db, emitidos)
    if not desactualizados:
        return 0
    productos = {
        p.item_id: p
        for p in db.query(ProductoERP).filter(ProductoERP.item_id.in_([d["item_id"] for d in desactualizados]))
    }
    for d in desactualizados:
        for campo, (_, valor) in d["cambios"].items():
            setattr(productos[d["item_id"]], campo, valor)
        logger.info("erp_sync: item %s ABM refreshed from tb_item: %s", d["item_id"], sorted(d["cambios"]))
    return len(desactualizados)


def visibilidad_pendiente(db: Session) -> Dict[str, List[int]]:
    """Read only: products to hide (GBP category now excluded) and to show again (category for sale again).

    The owner's rule (#2738): a product moved to PRODUCCIÓN is not for sale, like the ones the query never brings.
    Only `oculto_por_categoria` follows the category; `activo` is never read or written here, so a manually inactive
    row, or a product that left the query for another reason (depot 17, not in list 4), stays as it is. Products with
    no `tb_item` row are left alone.
    """
    excluida = TBItem.cat_id.in_(CATEGORIAS_EXCLUIDAS)
    filas = (
        db.query(ProductoERP.item_id, ProductoERP.oculto_por_categoria, excluida)
        .join(TBItem, TBItem.item_id == ProductoERP.item_id)
        .order_by(ProductoERP.item_id, TBItem.comp_id)
        .all()
    )
    estado: Dict[int, Any] = {}
    for item_id, oculto, es_excluida in filas:
        estado.setdefault(item_id, (bool(oculto), bool(es_excluida)))
    return {
        "ocultar": [i for i, (oculto, exc) in estado.items() if exc and not oculto],
        "mostrar": [i for i, (oculto, exc) in estado.items() if not exc and oculto],
    }


def sincronizar_visibilidad(db: Session) -> Dict[str, List[int]]:
    """Apply `visibilidad_pendiente` to `oculto_por_categoria`; the caller commits. The product's ML / Tienda Nube
    publications are not touched: `publicaciones_abiertas` lists them for the owner. Returns the item_ids hidden and
    shown again."""
    pendiente = visibilidad_pendiente(db)
    for clave, valor in (("ocultar", True), ("mostrar", False)):
        if pendiente[clave]:
            db.query(ProductoERP).filter(ProductoERP.item_id.in_(pendiente[clave])).update(
                {ProductoERP.oculto_por_categoria: valor}, synchronize_session=False
            )
    for item_id in pendiente["ocultar"]:
        logger.info("erp_sync: item %s hidden: its ERP category is excluded from sale", item_id)
    for item_id in pendiente["mostrar"]:
        logger.info("erp_sync: item %s shown again: its ERP category is for sale", item_id)
    return {"ocultados": pendiente["ocultar"], "reactivados": pendiente["mostrar"]}


def sincronizar_fuera_de_query(db: Session, emitidos: Set[int]) -> Dict[str, Any]:
    """ABM refresh + category flag for the products the query no longer returns, in ONE transaction: committed
    together, or rolled back together if either step fails (the exception propagates). Nothing runs when `emitidos`
    is empty (broken mirror)."""
    if not emitidos:
        return {"abm": 0, "ocultados": [], "reactivados": []}
    try:
        abm = refrescar_abm_fuera_de_query(db, emitidos)
        visibilidad = sincronizar_visibilidad(db)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"abm": abm, **visibilidad}


def publicaciones_abiertas(db: Session, item_ids: List[int]) -> Dict[int, List[str]]:
    """Open ML / Tienda Nube publications of `item_ids`, for the owner to decide on: nothing here changes them.

    ML: the product's mapped MLAs (`publicaciones_ml.activo`). Tienda Nube: variants present in the last sync and
    published. Returns `{item_id: ["ML MLA…", "TN product/variant", …]}` only for items with at least one.
    """
    from app.models.publicacion_ml import PublicacionML
    from app.models.tienda_nube_producto import TiendaNubeProducto

    resultado: Dict[int, List[str]] = {}
    if not item_ids:
        return resultado
    for item_id, mla in (
        db.query(PublicacionML.item_id, PublicacionML.mla)
        .filter(PublicacionML.item_id.in_(item_ids), PublicacionML.activo.is_(True))
        .order_by(PublicacionML.item_id, PublicacionML.mla)
    ):
        resultado.setdefault(item_id, []).append(f"ML {mla}")
    for item_id, product_id, variant_id in (
        db.query(TiendaNubeProducto.item_id, TiendaNubeProducto.product_id, TiendaNubeProducto.variant_id)
        .filter(
            TiendaNubeProducto.item_id.in_(item_ids),
            TiendaNubeProducto.activo.is_(True),
            TiendaNubeProducto.published.is_(True),
        )
        .order_by(TiendaNubeProducto.item_id, TiendaNubeProducto.product_id, TiendaNubeProducto.variant_id)
    ):
        resultado.setdefault(item_id, []).append(f"TN {product_id}/{variant_id}")
    return resultado


async def sincronizar_erp(db: Session) -> Dict:
    """Sincroniza productos del ERP con la base de datos.

    Flujo:
    1. Sync incremental rápido de tb_price_list_items (precios cambian seguido).
    2. Ejecuta la query optimizada SOBRE las tablas espejo locales (no HTTP al ERP).
    3. **Stock se trae por HTTP via gbp-parser** (`ItemStorage_funGetXMLData`) porque
       `tb_item_storage` se actualiza por `itst_LastAvailableInRelalculation`, que solo
       se mueve al recalcular disponibilidad — NO refleja cambios de stock real-time
       (ventas, movimientos). El fetch HTTP es rápido (~1-2 seg) y trae el estado actual.
    4. Procesa los resultados igual que antes (upsert en productos_erp + pricing).

    Las demás tablas espejo (tb_item, tb_brand, tb_mercadolibre_items_publicados, etc.)
    se asume que las mantiene al día el cron de sync_all_incremental.
    """

    stats = {
        "productos_nuevos": 0,
        "productos_actualizados": 0,
        "productos_sin_cambios": 0,
        "productos_duplicados": 0,
        "productos_abm_refrescados": 0,
        "productos_ocultados": 0,
        "productos_reactivados": 0,
        "precios_sincronizados": 0,
        "errores": [],
    }

    try:
        system_user_id = get_system_user_id(db)

        # Sync previo de tb_price_list_items (precios cambian con frecuencia).
        # to_thread porque la función usa requests bloqueante.
        # NOTA: tb_item_storage NO se sincroniza acá; el stock se trae directo del ERP
        # más abajo via fetch_stock_erp() para tener valores real-time.
        from app.scripts.sync_price_list_items import sync_price_list_items_incremental

        logger.info("🔄 Sincronizando tb_price_list_items (lista 4)...")
        await asyncio.to_thread(sync_price_list_items_incremental, db, price_list_id=4)

        logger.info("🔄 Ejecutando query local de productos...")
        productos = fetch_productos_local(db)

        # `fetch_productos_local` left a read transaction open on `db`. Close it before
        # the HTTP round-trip below, otherwise the session stays `idle in transaction`
        # for the whole fetch and holds its pool connection hostage. Only reads ran above,
        # so committing here discards no work -- keep it that way if you add code before
        # this point: a write moved above would be committed early, and `expire_on_commit`
        # would invalidate any ORM instance loaded beforehand (today there are none:
        # `system_user_id` is a scalar and `fetch_productos_local` returns plain dicts).
        db.commit()

        logger.info("🔄 Trayendo stock real-time del ERP (gbp-parser)...")
        stock_dict = await fetch_stock_erp()

        logger.info("🔄 Procesando %d productos...", len(productos))

        # Detectar duplicados en el ERP
        items_dict = {}

        for producto_data in productos:
            item_id = convertir_a_entero(producto_data.get("Item_ID"))
            envio_actual = convertir_a_numero(producto_data.get("Envío"), 0)

            if item_id in items_dict:
                # Si ya existe, comparar envío
                envio_guardado = convertir_a_numero(items_dict[item_id].get("Envío"), 0)
                if envio_actual > envio_guardado:
                    items_dict[item_id] = producto_data
                stats["productos_duplicados"] += 1
            else:
                items_dict[item_id] = producto_data

        productos_unicos = list(items_dict.values())

        print(
            f"Productos únicos: {len(productos_unicos)}, duplicados resueltos por mayor envío: {stats['productos_duplicados']}"
        )

        # Procesar en lotes de 100
        batch_size = 100
        for i in range(0, len(productos_unicos), batch_size):
            batch = productos_unicos[i : i + batch_size]

            # Prefetch: mirror the loop's per-row key derivation (below) EXACTLY
            # so the prefetch key set equals the set of item_ids the loop will
            # look up. The loop derives item_id via convertir_a_entero(...) and
            # `continue`s on falsy — so we apply the same convert + skip-falsy
            # filter here. Dedup via set() is harmless (productos_unicos is
            # already deduped by item_id).
            batch_ids = {iid for producto_data in batch if (iid := convertir_a_entero(producto_data.get("Item_ID")))}

            productos_dict = {
                p.item_id: p for p in db.query(ProductoERP).filter(ProductoERP.item_id.in_(batch_ids)).all()
            }
            pricing_dict = {
                pr.item_id: pr for pr in db.query(ProductoPricing).filter(ProductoPricing.item_id.in_(batch_ids)).all()
            }
            # The costo SI of the products whose new ERP price gets a markup below: one read per batch, not per product.
            from app.services.costo_si import lote

            con_precio_nuevo = {
                iid
                for producto_data in batch
                if (iid := convertir_a_entero(producto_data.get("Item_ID")))
                and (convertir_a_numero(producto_data.get("Precio_Publicado"), None) or 0) > 0
            }
            sin_precio = [
                i for i in con_precio_nuevo if (pr := pricing_dict.get(i)) is None or pr.precio_lista_ml is None
            ]
            costos_si_batch = lote.actuales(db, sin_precio) if sin_precio else {}
            # Items whose `stock` this batch changes: the TN push outbox, with the batch's commit (tn-vinculaciones).
            stock_cambiado = []

            for producto_data in batch:
                try:
                    item_id = convertir_a_entero(producto_data.get("Item_ID"))
                    if not item_id:
                        continue

                    stock = stock_dict.get(item_id, 0)
                    producto_data["Stock"] = stock
                    # El espejo del ERP guarda la descripción HTML-encodeada
                    # (p. ej. "BLACK &AMP; DECKER"). Decodificamos antes de
                    # calcular el hash para que el valor limpio sea el que se
                    # persiste y compara, sin churn de re-sync.
                    producto_data["Descripción"] = decode_html_entities(producto_data.get("Descripción"))
                    hash_nuevo = calcular_hash(producto_data)

                    producto_existente = productos_dict.get(item_id)

                    codigo = str(producto_data.get("Código", "")).replace('"', "")
                    costo = convertir_a_numero(producto_data.get("coslis_price", 0))
                    iva = convertir_a_numero(producto_data.get("IVA", 0))
                    precio_publicado = convertir_a_numero(producto_data.get("Precio_Publicado"), None)
                    envio = convertir_a_numero(producto_data.get("Envío"), None)
                    subcategoria_id = convertir_a_entero(producto_data.get("subcat_id"), None)

                    if not producto_existente:
                        nuevo_producto = ProductoERP(
                            item_id=item_id,
                            codigo=codigo,
                            descripcion=producto_data.get("Descripción"),
                            marca=producto_data.get("Marca"),
                            categoria=producto_data.get("Categoría"),
                            subcategoria_id=subcategoria_id,
                            moneda_costo=producto_data.get("Moneda_Costo"),
                            costo=costo,
                            iva=iva,
                            stock=stock,
                            envio=envio,
                            hash_datos=hash_nuevo,
                        )
                        db.add(nuevo_producto)
                        stats["productos_nuevos"] += 1
                        stock_cambiado.append(item_id)

                    elif producto_existente.hash_datos != hash_nuevo:
                        producto_existente.codigo = codigo
                        producto_existente.descripcion = producto_data.get("Descripción")
                        producto_existente.marca = producto_data.get("Marca")
                        producto_existente.categoria = producto_data.get("Categoría")
                        producto_existente.subcategoria_id = subcategoria_id
                        producto_existente.moneda_costo = producto_data.get("Moneda_Costo")
                        producto_existente.costo = costo
                        producto_existente.iva = iva
                        if producto_existente.stock != stock:
                            stock_cambiado.append(item_id)
                        producto_existente.stock = stock
                        producto_existente.envio = envio
                        producto_existente.hash_datos = hash_nuevo
                        stats["productos_actualizados"] += 1
                    else:
                        if producto_existente.stock != stock:
                            producto_existente.stock = stock
                            stats["productos_actualizados"] += 1
                            stock_cambiado.append(item_id)
                        else:
                            stats["productos_sin_cambios"] += 1

                    # SINCRONIZAR PRECIO si viene del ERP
                    if precio_publicado and precio_publicado > 0:
                        pricing = pricing_dict.get(item_id)

                        # SOLO actualizar si NO existe o NO tiene precio
                        if not pricing or pricing.precio_lista_ml is None:
                            from app.services.pricing_calculator import (
                                obtener_tipo_cambio_actual,
                                convertir_a_pesos,
                                moneda_de,
                                obtener_grupo_subcategoria,
                                obtener_comision_base,
                                calcular_comision_ml_total,
                                calcular_limpio,
                                calcular_markup,
                            )

                            moneda_costo = producto_data.get("Moneda_Costo")
                            tipo_cambio = None
                            if moneda_costo == "USD":
                                tipo_cambio = obtener_tipo_cambio_actual(db, "USD")

                            # Costo SI when the product has one (S13); otherwise the list cost this sync is
                            # writing, which is the reader's 'lista' fallback (Q1) before it is flushed.
                            vigente = costos_si_batch.get(item_id)
                            if vigente and vigente.fuente == lote.FUENTE_COSTO_SI and vigente.costo_ars is not None:
                                costo_ars = float(vigente.costo_ars)
                            elif not costo or costo <= 0 or (moneda_de(moneda_costo) != "ARS" and not tipo_cambio):
                                # No cost in pesos (a list cost of 0 is the ERP's missing one, or USD without a
                                # rate): NULL stays NULL, never a made-up markup (interfaz §7).
                                costo_ars = None
                                logger.info(
                                    "erp_sync: item %s new price kept without markup: sin costo en pesos", item_id
                                )
                            else:
                                costo_ars = convertir_a_pesos(costo, moneda_costo, tipo_cambio)
                            grupo_id = obtener_grupo_subcategoria(db, subcategoria_id)
                            comision_base = obtener_comision_base(db, 4, grupo_id)

                            markup_calculado = None
                            if comision_base and costo_ars is not None:
                                # Usar db=db para obtener constantes actualizadas de pricing_constants
                                comisiones = calcular_comision_ml_total(precio_publicado, comision_base, iva, db=db)
                                limpio = calcular_limpio(
                                    precio_publicado,
                                    iva,
                                    envio or 0,
                                    comisiones["comision_total"],
                                    db=db,
                                    grupo_id=grupo_id,
                                )
                                markup = calcular_markup(limpio, costo_ars)
                                markup_calculado = round(markup * 100, 2)

                            if not pricing:
                                pricing = ProductoPricing(
                                    item_id=item_id,
                                    precio_lista_ml=precio_publicado,
                                    markup_calculado=markup_calculado,
                                    usuario_id=system_user_id,
                                    motivo_cambio="Sincronización ERP - Inicial",
                                )
                                db.add(pricing)
                                stats["precios_sincronizados"] += 1

                except Exception as e:
                    stats["errores"].append(f"Error en item {item_id}: {str(e)}")

            # Commit por lote
            try:
                _encolar_tn_sin_frenar(db, stock_cambiado)
                db.commit()
                print(f"Lote {i // batch_size + 1} procesado ({i + len(batch)}/{len(productos_unicos)})")
            except Exception as e:
                db.rollback()
                stats["errores"].append(f"Error en lote {i // batch_size + 1}: {str(e)}")

        # Products the query no longer returns (moved to an excluded category, ...) still follow the GBP ABM, and the
        # ones whose GBP category is excluded are hidden from sale (shown again if they leave it). One transaction.
        try:
            fuera = sincronizar_fuera_de_query(db, set(items_dict))
            stats["productos_abm_refrescados"] = fuera["abm"]
            stats["productos_ocultados"] = len(fuera["ocultados"])
            stats["productos_reactivados"] = len(fuera["reactivados"])
        except Exception as e:
            stats["errores"].append(f"Error sincronizando productos fuera de la query: {str(e)}")

        print(f"Sincronización completada: {stats}")

    except Exception as e:
        db.rollback()
        stats["errores"].append(f"Error general: {str(e)}")
        print(f"Error en sincronización: {e}")

    return stats
