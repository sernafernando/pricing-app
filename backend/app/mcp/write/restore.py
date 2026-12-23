"""Undo of the AI writes whose previous state no screen save can put back exactly (owner 23/12: every MCP write can be
undone and goes back to the exact previous state):

- a Clásica that did not exist: its price goes away through THE Clásica deletion (`delete_clasica_prices`: copy to
  restore, price history, origin), and the cuotas and the Web Transferencia the product had stay;
- a product's own Sugerido that did not exist: the row the save created goes away (or only its value, when the row was
  there before or was edited since), so the brand's Sugerido and gremio apply again;
- a Web Transferencia: its switches, its %, its price and whether it was ordered under the floor.

Only the undo path calls this, after the live re-check, as the user and with the permission of the screen that edits
the same value. Everything else is undone through the app's own endpoints (`families`).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.mcp import store
from app.mcp.write import live, tienda
from app.models.markup_tienda import MarkupTiendaProducto
from app.models.producto import ProductoERP, ProductoPricing

MOTIVO = "Deshacer acción de IA"


class SinPermiso(Exception):
    """The user lacks the permission of the screen that edits this value (message = the permission)."""


def _require(db: Session, usuario_id: int, *permisos: str) -> None:
    usuario = store.load_user(db, usuario_id)
    if not (usuario and usuario.activo and any(store.has_permission(db, usuario, p) for p in permisos)):
        raise SinPermiso(permisos[0])


def clasica(db: Session, usuario_id: int, item_id: int, antes: dict[str, Any]) -> None:
    """Put the web list (Clásica + cuotas) back to the `antes` snapshot; a missing price means there was none."""
    from app.api.endpoints.pricing import PERMISOS_EDITAR_PRODUCTOS, _registrar_cambio_precio_clasica
    from app.models.clasica_auto_delete import SOURCE_MANUAL
    from app.models.producto_precio_origen import upsert_origen_manual
    from app.services.clasica_auto_delete import delete_clasica_prices
    from app.services.web_transferencia import MOTIVO_CLASICA, bloquear_filas, recalcular_tras_cambio_de_precio

    _require(db, usuario_id, tienda.PERMISO_MARKUP_MASIVO, *PERMISOS_EDITAR_PRODUCTOS)
    pricing = bloquear_filas(db, [item_id])[item_id]
    precio = antes.get("precio")
    if precio is None:
        web = pricing.precio_web_transferencia, pricing.markup_web_real
        delete_clasica_prices(db, pricing, source=SOURCE_MANUAL, user_id=usuario_id, motivo=MOTIVO, recompute=False)
        # The deletion clears the web price too; the load being undone never set it. One that follows the Clásica is
        # recomputed below without it, one that does not stays as it was.
        pricing.precio_web_transferencia, pricing.markup_web_real = web
    else:
        _registrar_cambio_precio_clasica(
            db,
            pricing=pricing,
            item_id=item_id,
            usuario_id=usuario_id,
            precio_anterior=pricing.precio_lista_ml,
            precio_nuevo=precio,
            comentario=MOTIVO,
            motivo=MOTIVO,
        )
        pricing.precio_lista_ml = precio
        pricing.usuario_id = usuario_id
        pricing.fecha_modificacion = datetime.now(UTC)
        upsert_origen_manual(db, item_id, ["precio_lista_ml"], fecha=pricing.fecha_modificacion)
    for cuota in live.CUOTAS:
        if f"cuota_{cuota}" not in antes:
            continue  # stored before the snapshot had cuotas: the deletion took the ones the load set (with its copy)
        setattr(pricing, f"precio_{cuota}_cuotas", antes.get(f"cuota_{cuota}"))
    recalcular_tras_cambio_de_precio(db, [item_id], MOTIVO_CLASICA, usuario_id=usuario_id)
    db.commit()


def sugerido_sin_valor_propio(db: Session, usuario_id: int, item_id: int, antes: dict[str, Any]) -> None:
    """The product had no Sugerido of its own (none, or its brand's): take away the one the action set."""
    from app.api.endpoints.markups_tienda import _resolver_markup_gremio

    _require(db, usuario_id, tienda.PERMISO_SUGERIDO)
    fila = db.query(MarkupTiendaProducto).filter(MarkupTiendaProducto.item_id == item_id).with_for_update().first()
    if fila is None:
        return
    marca = db.query(ProductoERP.marca).filter(ProductoERP.item_id == item_id).scalar()
    intacta = not fila.notas and float(fila.markup_porcentaje) == float(_resolver_markup_gremio(db, marca))
    if antes.get("fila_propia") is False and intacta:
        db.delete(fila)  # the row exists only because of the action
    else:
        fila.markup_sugerido = None
        fila.updated_by_id = usuario_id
    db.commit()


def web_transferencia(
    db: Session, usuario_id: int, item_id: int, antes: dict[str, Any], precio_aplicado: float | None
) -> str | None:
    """Switches and % as they were. The price too, unless something moved it since the action (the dollar, the cost,
    the Clásica): then it is recomputed for the restored %, not set back to a price of other inputs. When it
    cannot be recomputed (no cost, no VAT...) the old price goes back too, and the returned text says why."""
    from app.models.auditoria import TipoAccion
    from app.models.web_transferencia import WebTransferenciaCambio
    from app.services.auditoria_service import registrar_auditoria
    from app.services.tn_vinculaciones.encolar import MOTIVO_WEB_TRANSFERENCIA, encolar_tn
    from app.services.web_transferencia import (
        MOTIVO_N,
        bloquear_filas,
        guardar_orden_bajo_piso,
        leer_ajustes,
        recalcular_precios_web,
    )

    _require(db, usuario_id, tienda.PERMISO_WEB)
    pricing: ProductoPricing = bloquear_filas(db, [item_id])[item_id]
    actual = tienda.web_snapshot(db, item_id) or {}
    pricing.participa_web_transferencia = antes["participa"]
    pricing.porcentaje_markup_web = antes["porcentaje_markup"]
    pricing.preservar_porcentaje_web = antes["preservar_porcentaje"]
    pricing.web_transf_sigue_clasica = antes["sigue_clasica"]
    guardar_orden_bajo_piso(db, [item_id], bool(antes.get("bajo_piso")))
    pricing.usuario_id = usuario_id
    pricing.fecha_modificacion = datetime.now(UTC)
    recalcular = antes["participa"] and actual.get("precio") != precio_aplicado
    omitido: str | None = None
    if recalcular:
        resumen = recalcular_precios_web(db, [item_id], MOTIVO_N, forzar=True, usuario_id=usuario_id)
        omitido = next((motivo for _, motivo in resumen.omitidos), None)
    if not recalcular or omitido is not None:
        pricing.precio_web_transferencia, pricing.markup_web_real = antes["precio"], antes["markup"]
        if antes["precio"] is not None:
            db.add(
                WebTransferenciaCambio(
                    item_id=item_id,
                    lote_id=str(uuid.uuid4()),
                    motivo=MOTIVO_N,
                    precio_anterior=actual.get("precio"),
                    precio_nuevo=antes["precio"],
                    markup_web_anterior=actual.get("markup"),
                    markup_web_nuevo=antes["markup"],
                    porcentaje_markup_web=antes["porcentaje_markup"] or 0,
                    redondeo=leer_ajustes(db).redondeo,
                    costo_ars=tienda.costo_ars(db, item_id) or 0,
                    usuario_id=usuario_id,
                )
            )
    encolar_tn(db, [item_id], MOTIVO_WEB_TRANSFERENCIA)
    db.flush()
    registrar_auditoria(  # commits: the restore and its audit go together
        db=db,
        usuario_id=usuario_id,
        tipo_accion=TipoAccion.MODIFICAR_PRECIO_WEB if antes["participa"] else TipoAccion.DESACTIVAR_WEB_TRANSFERENCIA,
        item_id=item_id,
        valores_anteriores=actual,
        valores_nuevos=tienda.web_snapshot(db, item_id),
        comentario=MOTIVO,
    )
    if omitido is None:
        return None
    return f"volvió al precio de antes sin recalcularlo: hoy no se puede calcular ({omitido})"
