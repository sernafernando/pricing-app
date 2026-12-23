"""Corrections of TN variant links from the "Vinculaciones TN" window (tn-vinculaciones S3, S5, S6).

Each correction makes the row manual (`origen='manual'`, so the hourly import never overwrites it), recomputes its
state with the import's rules (`importar.recalcular`), records who and why, writes one `auditoria` row per variant
(entity `tn_vinculo`) and resets the per-field baseline, all in the caller's transaction. Nothing is pushed to TN.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.models.auditoria import Auditoria, TipoAccion, de_entidad
from app.models.producto import ProductoERP
from app.models.tienda_nube_producto import TiendaNubeProducto
from app.models.tn_vinculaciones import TnVinculoVariante
from app.services.tn_vinculaciones.baseline import borrar_base, fijar_base
from app.services.tn_vinculaciones.estados import MARCADO_A_MANO
from app.services.tn_vinculaciones.importar import recalcular

MOTIVO_CONFIRMAR = "Confirmado el vínculo de GBP"


class CorreccionError(Exception):
    """A correction that cannot be applied: an HTTP status and a message for the user."""

    def __init__(self, status: int, mensaje: str) -> None:
        super().__init__(mensaje)
        self.status = status
        self.mensaje = mensaje


def motivo_requerido(motivo: str | None) -> str:
    texto = (motivo or "").strip()
    if not texto:
        raise CorreccionError(400, "Contá el motivo de la corrección.")
    return texto


def _fila(db: Session, tn_variant_id: int) -> TnVinculoVariante:
    fila = (
        db.query(TnVinculoVariante).filter(TnVinculoVariante.tn_variant_id == tn_variant_id).with_for_update().first()
    )
    if fila is None:
        raise CorreccionError(404, "No existe esa variante.")
    return fila


def _item_existe(db: Session, item_id: int) -> None:
    if db.query(ProductoERP.item_id).filter(ProductoERP.item_id == item_id).first() is None:
        raise CorreccionError(404, "No existe ese ítem.")


def _foto(fila: TnVinculoVariante) -> dict:
    return {"item_id": fila.item_id, "origen": fila.origen, "estado": fila.estado, "en_piloto": bool(fila.en_piloto)}


def _aplicar(
    db: Session,
    filas: list[TnVinculoVariante],
    *,
    tipo: TipoAccion,
    item_id: int | None,
    estado: str,
    motivo_estado: str | None,
    motivo: str,
    usuario_id: int,
) -> None:
    """Set the link on every row, recompute their state, audit each one and reset (or drop) its baseline."""
    antes = {fila.tn_variant_id: _foto(fila) for fila in filas}
    ahora = datetime.now(UTC)
    for fila in filas:
        if tipo != TipoAccion.TN_VINCULO_DUDA:
            fila.origen, fila.item_id = "manual", item_id
        fila.estado, fila.motivo_estado = estado, motivo_estado
        fila.motivo, fila.updated_by, fila.updated_at = motivo, usuario_id, ahora
        if estado == "no_vincular":
            fila.en_piloto = False
    recalcular(db, filas)
    for fila in filas:
        db.add(
            Auditoria(
                **de_entidad(tipo, fila.tn_variant_id, item_id=fila.item_id),
                usuario_id=usuario_id,
                tipo_accion=tipo,
                valores_anteriores=antes[fila.tn_variant_id],
                valores_nuevos=_foto(fila),
                comentario=motivo,
            )
        )
        if estado == "no_vincular":
            borrar_base(db, fila.tn_variant_id)
        elif tipo != TipoAccion.TN_VINCULO_DUDA:
            fijar_base(db, fila.tn_variant_id, fila.item_id)
    db.flush()


def confirmar_gbp(db: Session, tn_variant_id: int, motivo: str | None, usuario_id: int) -> TnVinculoVariante:
    """Keep GBP's item as a manual link. 409 when GBP does not link the variant."""
    fila = _fila(db, tn_variant_id)
    if fila.gbp_item_id is None:
        raise CorreccionError(409, "GBP no tiene un vínculo para esta variante.")
    texto = (motivo or "").strip() or MOTIVO_CONFIRMAR
    _aplicar(
        db,
        [fila],
        tipo=TipoAccion.TN_VINCULO_CONFIRMADO,
        item_id=fila.gbp_item_id,
        estado="ok",
        motivo_estado=None,
        motivo=texto,
        usuario_id=usuario_id,
    )
    return fila


def cambiar(db: Session, tn_variant_id: int, item_id: int, motivo: str | None, usuario_id: int) -> TnVinculoVariante:
    """Link the variant to `item_id` by hand."""
    texto = motivo_requerido(motivo)
    fila = _fila(db, tn_variant_id)
    _item_existe(db, item_id)
    _aplicar(
        db,
        [fila],
        tipo=TipoAccion.TN_VINCULO_CAMBIADO,
        item_id=item_id,
        estado="ok",
        motivo_estado=None,
        motivo=texto,
        usuario_id=usuario_id,
    )
    return fila


def no_vincular(db: Session, tn_variant_id: int, motivo: str | None, usuario_id: int) -> TnVinculoVariante:
    """Mark the variant "do not link": no item, out of the pilot, no baseline; it is never pushed."""
    texto = motivo_requerido(motivo)
    fila = _fila(db, tn_variant_id)
    _aplicar(
        db,
        [fila],
        tipo=TipoAccion.TN_VINCULO_NO_VINCULAR,
        item_id=None,
        estado="no_vincular",
        motivo_estado=None,
        motivo=texto,
        usuario_id=usuario_id,
    )
    return fila


def marcar_duda(db: Session, tn_variant_id: int, motivo: str | None, usuario_id: int) -> TnVinculoVariante:
    """Send an OK row back to Dudas, keeping its item and source, until a correction. 409 for any other state."""
    texto = motivo_requerido(motivo)
    fila = _fila(db, tn_variant_id)
    if fila.estado != "ok":
        raise CorreccionError(409, "Solo se puede marcar duda en un vínculo OK.")
    _aplicar(
        db,
        [fila],
        tipo=TipoAccion.TN_VINCULO_DUDA,
        item_id=fila.item_id,
        estado="duda",
        motivo_estado=MARCADO_A_MANO,
        motivo=texto,
        usuario_id=usuario_id,
    )
    return fila


def vincular_producto(
    db: Session, tn_product_id: int, item_id: int, motivo: str | None, usuario_id: int
) -> list[TnVinculoVariante]:
    """Link every active variant of the TN product (in our mirror) to one item. 404 when it has none."""
    texto = motivo_requerido(motivo)
    _item_existe(db, item_id)
    variantes = sorted(
        {
            v
            for (v,) in db.query(TiendaNubeProducto.variant_id).filter(
                TiendaNubeProducto.product_id == tn_product_id, TiendaNubeProducto.activo.is_(True)
            )
        }
    )
    if not variantes:
        raise CorreccionError(404, "Ese producto de Tienda Nube no tiene variantes activas.")
    filas = {
        f.tn_variant_id: f
        for f in db.query(TnVinculoVariante)
        .filter(TnVinculoVariante.tn_variant_id.in_(variantes))
        .with_for_update()
        .all()
    }
    for variant_id in variantes:
        if variant_id not in filas:
            # Not imported yet: the row starts as the import would have left it.
            fila = TnVinculoVariante(
                tn_variant_id=variant_id, tn_product_id=tn_product_id, origen="gbp", estado="sin_vincular"
            )
            fila.en_piloto = False
            db.add(fila)
            filas[variant_id] = fila
    ordenadas = [filas[v] for v in variantes]
    _aplicar(
        db,
        ordenadas,
        tipo=TipoAccion.TN_VINCULO_CAMBIADO,
        item_id=item_id,
        estado="ok",
        motivo_estado=None,
        motivo=texto,
        usuario_id=usuario_id,
    )
    return ordenadas
