"""Reads of the "Vinculaciones TN" window (tn-vinculaciones S3): per-tab counts, one tab's rows, a variant's history
and the item search. Set-based: a page of rows costs a fixed number of queries, whatever its size."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import ColumnElement, exists, func, or_
from sqlalchemy.orm import Session

from app.models.auditoria import ENTIDAD_TN_VINCULO, Auditoria
from app.models.producto import ProductoERP
from app.models.tienda_nube_producto import TiendaNubeProducto
from app.models.tn_vinculaciones import ESTADOS, TnPushPendiente, TnVinculoVariante
from app.models.usuario import Usuario
from app.services.tn_vinculaciones.encolar import PUSH_ERROR
from app.services.tn_vinculaciones.estados import normalizar_codigo
from app.services.tn_vinculaciones.importar import candidatos_ean

LIMITE_ITEMS = 20


@dataclass(frozen=True)
class _Tn:
    nombre: str | None
    sku: str | None
    published: bool | None
    activo: bool | None
    precio: object
    promo: object
    item_id: int | None


def resumen(db: Session) -> dict:
    """Rows per state (every state, 0 included), rows in the pilot and the last GBP read."""
    conteo = dict(db.query(TnVinculoVariante.estado, func.count()).group_by(TnVinculoVariante.estado).all())
    en_piloto = (
        db.query(func.count(TnVinculoVariante.tn_variant_id)).filter(TnVinculoVariante.en_piloto.is_(True)).scalar()
    )
    return {
        "por_estado": {estado: conteo.get(estado, 0) for estado in ESTADOS},
        "en_piloto": en_piloto or 0,
        "gbp_leido_el": db.query(func.max(TnVinculoVariante.gbp_leido_el)).scalar(),
    }


def _patron(texto: str) -> str:
    escapado = texto.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escapado}%"


def _filtro_texto(q: str) -> ColumnElement[bool]:
    """TN product name or SKU, the chosen or GBP's item code, or the TN variant/product id."""
    patron = _patron(q)
    v = TnVinculoVariante
    condiciones = [
        exists().where(
            TiendaNubeProducto.variant_id == v.tn_variant_id,
            or_(
                TiendaNubeProducto.product_name.ilike(patron, escape="\\"),
                TiendaNubeProducto.variant_sku.ilike(patron, escape="\\"),
            ),
        ),
        exists().where(
            or_(ProductoERP.item_id == v.item_id, ProductoERP.item_id == v.gbp_item_id),
            ProductoERP.codigo.ilike(patron, escape="\\"),
        ),
    ]
    if q.isdigit():
        condiciones += [v.tn_variant_id == int(q), v.tn_product_id == int(q)]
    return or_(*condiciones)


def listar(db: Session, estado: str, q: str | None, page: int, page_size: int) -> tuple[list[dict], int]:
    """One tab's rows, by TN product then variant (the "Sin vincular" tab groups by product), and the tab's total."""
    consulta = db.query(TnVinculoVariante).filter(TnVinculoVariante.estado == estado)
    texto = (q or "").strip()
    if texto:
        consulta = consulta.filter(_filtro_texto(texto))
    total = consulta.count()
    filas = (
        consulta.order_by(TnVinculoVariante.tn_product_id, TnVinculoVariante.tn_variant_id)
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return describir(db, filas), total


def _espejo(db: Session, variantes: list[int]) -> dict[int, _Tn]:
    """Our TN mirror's data per variant; an active row wins over a duplicate, then the newest one."""
    if not variantes:
        return {}
    filas = (
        db.query(
            TiendaNubeProducto.variant_id,
            TiendaNubeProducto.product_name,
            TiendaNubeProducto.variant_sku,
            TiendaNubeProducto.published,
            TiendaNubeProducto.activo,
            TiendaNubeProducto.price,
            TiendaNubeProducto.promotional_price,
            TiendaNubeProducto.item_id,
        )
        .filter(TiendaNubeProducto.variant_id.in_(variantes))
        .order_by(func.coalesce(TiendaNubeProducto.activo, False), TiendaNubeProducto.id)
        .all()
    )
    # Ascending order, last write wins: the active, newest row of each variant.
    return {f.variant_id: _Tn(*tuple(f)[1:]) for f in filas}


def _errores_de_envio(db: Session, item_ids: set[int]) -> dict[int, dict]:
    """The items whose TN push was given up ('error' outbox rows): their failures and last error."""
    if not item_ids:
        return {}
    filas = db.query(TnPushPendiente.item_id, TnPushPendiente.intentos, TnPushPendiente.ultimo_error).filter(
        TnPushPendiente.item_id.in_(sorted(item_ids)), TnPushPendiente.estado == PUSH_ERROR
    )
    return {item_id: {"intentos": intentos, "error": error} for item_id, intentos, error in filas}


def describir(db: Session, filas: Sequence[TnVinculoVariante]) -> list[dict]:
    """The rows as the window shows them: TN's data, every source's item (code and description) and who changed it."""
    espejo = _espejo(db, [f.tn_variant_id for f in filas])
    candidatos = candidatos_ean(db, {normalizar_codigo(t.sku) for t in espejo.values()} - {None})
    ean_de = {v: candidatos.get(normalizar_codigo(t.sku), ()) for v, t in espejo.items()}
    ids = {i for f in filas for i in (f.item_id, f.gbp_item_id)} | {t.item_id for t in espejo.values()}
    ids |= {i for items in ean_de.values() for i in items}
    ids.discard(None)
    items = {
        r.item_id: {"item_id": r.item_id, "codigo": r.codigo, "descripcion": r.descripcion}
        for r in db.query(ProductoERP.item_id, ProductoERP.codigo, ProductoERP.descripcion).filter(
            ProductoERP.item_id.in_(sorted(ids))
        )
    }
    usuarios_ids = sorted({f.updated_by for f in filas if f.updated_by is not None})
    usuarios = (
        dict(db.query(Usuario.id, Usuario.nombre).filter(Usuario.id.in_(usuarios_ids)).all()) if usuarios_ids else {}
    )

    errores = _errores_de_envio(db, {f.item_id for f in filas if f.item_id is not None})

    def ref(item_id: int | None) -> dict | None:
        return None if item_id is None else items.get(item_id, {"item_id": item_id})

    salida = []
    for f in filas:
        tn = espejo.get(f.tn_variant_id)
        salida.append(
            {
                "tn_variant_id": f.tn_variant_id,
                "tn_product_id": f.tn_product_id,
                "producto_nombre": tn.nombre if tn else None,
                "variant_sku": tn.sku if tn else None,
                "published": tn.published if tn else None,
                "activo": tn.activo if tn else None,
                "precio_tn": tn.precio if tn else None,
                "precio_promocional_tn": tn.promo if tn else None,
                "item": ref(f.item_id),
                "origen": f.origen,
                "estado": f.estado,
                "motivo_estado": f.motivo_estado,
                "gbp_item": ref(f.gbp_item_id),
                "sku_item": ref(tn.item_id) if tn else None,
                "candidatos_ean": [ref(i) for i in ean_de.get(f.tn_variant_id, ())],
                "en_piloto": bool(f.en_piloto),
                "envio_error": errores.get(f.item_id),
                "gbp_last_price": f.gbp_last_price,
                "gbp_last_promo": f.gbp_last_promo,
                "gbp_last_stock": f.gbp_last_stock,
                "gbp_last_update": f.gbp_last_update,
                "motivo": f.motivo,
                "updated_by": usuarios.get(f.updated_by),
                "updated_at": f.updated_at,
            }
        )
    return salida


def historial(db: Session, tn_variant_id: int) -> list[dict]:
    """The variant's audit rows (entity `tn_vinculo`), newest first."""
    filas = (
        db.query(Auditoria, Usuario.nombre)
        .outerjoin(Usuario, Usuario.id == Auditoria.usuario_id)
        .filter(Auditoria.entidad_tipo == ENTIDAD_TN_VINCULO, Auditoria.entidad_id == tn_variant_id)
        .order_by(Auditoria.fecha.desc(), Auditoria.id.desc())
        .all()
    )
    return [
        {
            "id": a.id,
            "fecha": a.fecha,
            "tipo_accion": a.tipo_accion.value,
            "usuario": nombre,
            "item_id": a.item_id,
            "valores_anteriores": a.valores_anteriores,
            "valores_nuevos": a.valores_nuevos,
            "comentario": a.comentario,
        }
        for a, nombre in filas
    ]


def buscar_items(db: Session, q: str | None) -> list[dict]:
    """Up to 20 ERP items whose code or description contains `q`, by code ("Cambiar a…", "Vincular a…")."""
    texto = (q or "").strip()
    if not texto:
        return []
    patron = _patron(texto)
    filas = (
        db.query(ProductoERP.item_id, ProductoERP.codigo, ProductoERP.descripcion)
        .filter(or_(ProductoERP.codigo.ilike(patron, escape="\\"), ProductoERP.descripcion.ilike(patron, escape="\\")))
        .order_by(ProductoERP.codigo, ProductoERP.item_id)
        .limit(LIMITE_ITEMS)
        .all()
    )
    return [{"item_id": r.item_id, "codigo": r.codigo, "descripcion": r.descripcion} for r in filas]
