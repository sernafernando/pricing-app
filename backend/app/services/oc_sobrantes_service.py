"""Editing or deleting a sobrante of an OC line (Compras, owner 15/12, S13).

Owner, verbatim: "hay que marcarlas como sobrantes, pero que depósito no las pueda borrar". Only holders of
``administracion.actualizar_oc_controlada`` reach these functions (the router requires it); Depósito only sees
sobrantes. Each change locks the OC's pedidos (as receipts and "Actualizar OC" do) and is audited in
``compras_eventos`` (tipo ``sobrante_modificado``) with who, the OC line and the before/after quantity.

The balance never goes negative (owner rule): a sobrante stays between the line's real excess (received minus the
OC quantity) and everything received. Raising it declares received units as surplus, so they are pending again and a
``controlado`` pedido goes back to receiving; putting it back to the real excess closes it again (any edit recalculates
a controlled pedido's state). Deleting it is only possible once no excess is left.
"""

from __future__ import annotations

from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.models.compra_evento import CompraEvento
from app.models.pedido_compra import PedidoCompra
from app.models.pedido_compra_oc import triples_for_pedido
from app.models.pedido_compra_sobrante import PedidoCompraSobrante
from app.models.purchase_order_detail import PurchaseOrderDetail
from app.models.usuario import Usuario
from app.services.oc_recibido import (
    bloquear_pedidos_de_oc,
    fijar_sobrante,
    fmt,
    recibido,
    recibido_en_pricing_por_pod,
    sobrante,
)

EVENTO_SOBRANTE_MODIFICADO = "sobrante_modificado"


def _sobrante_del_pedido(db: Session, pedido_id: int, sobrante_id: int) -> tuple[PedidoCompra, PedidoCompraSobrante]:
    pedido = db.get(PedidoCompra, pedido_id)
    sobrante = db.get(PedidoCompraSobrante, sobrante_id)
    if pedido is None or sobrante is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sobrante no encontrado")
    triple = (int(sobrante.oc_comp_id), int(sobrante.oc_bra_id), int(sobrante.oc_poh_id))
    if triple not in {(int(c), int(b), int(p)) for c, b, p in triples_for_pedido(db, pedido)}:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sobrante no encontrado en este pedido")
    return pedido, sobrante


def _validar_rango(db: Session, key: tuple[int, int, int, int], cantidad: Decimal) -> None:
    """422 unless excess <= cantidad <= received on the line (read under the lock)."""
    comp_id, bra_id, poh_id, pod_id = key
    linea = (
        db.query(PurchaseOrderDetail).filter_by(comp_id=comp_id, bra_id=bra_id, poh_id=poh_id, pod_id=pod_id).first()
    )
    en_pricing = recibido_en_pricing_por_pod(db, [(comp_id, bra_id, poh_id)]).get(key, Decimal("0"))
    confirmed = linea.pod_confirmedqty if linea is not None else None
    minimo = sobrante(linea.pod_qty if linea is not None else 0, confirmed, en_pricing)
    maximo = recibido(confirmed, en_pricing)
    if cantidad < minimo:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"El sobrante no puede ser menor a {fmt(minimo)}: el saldo de Depósito quedaría negativo.",
        )
    if cantidad > maximo:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"El sobrante no puede superar lo recibido en la línea ({fmt(maximo)}).",
        )


def fijar_sobrante_de_pedido(
    db: Session, *, pedido_id: int, sobrante_id: int, cantidad: Decimal, usuario: Usuario
) -> PedidoCompraSobrante | None:
    """Set the sobrante to ``cantidad`` (0 deletes it) and audit the change; returns the row, or None if deleted."""
    pedido, sobrante = _sobrante_del_pedido(db, pedido_id, sobrante_id)
    key = (int(sobrante.oc_comp_id), int(sobrante.oc_bra_id), int(sobrante.oc_poh_id), int(sobrante.pod_id))
    # The row only names the OC to lock; everything that decides the change is read again under the lock.
    try:
        bloquear_pedidos_de_oc(db, *key[:3])
    except OperationalError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="El pedido está siendo recibido en Depósito. Reintentá en unos segundos.",
        ) from exc
    pedido, fila = _sobrante_del_pedido(db, pedido_id, sobrante_id)
    db.refresh(fila)
    _validar_rango(db, key, cantidad)
    cambio = fijar_sobrante(db, key, item_id=fila.item_id, cantidad=cantidad, usuario_id=usuario.id)
    if cambio is not None:
        from app.services.oc_mirror_sync_service import recalcular_estado_controlado

        estado = recalcular_estado_controlado(db, pedido)
        db.add(
            CompraEvento(
                entidad_tipo=CompraEvento.ENTIDAD_TIPO_PEDIDO,
                entidad_id=pedido.id,
                tipo=EVENTO_SOBRANTE_MODIFICADO,
                usuario_id=usuario.id,
                payload={
                    "oc": {"comp_id": key[0], "bra_id": key[1], "poh_id": key[2]},
                    "cambios": [cambio],
                    **({"estado": estado} if estado else {}),
                },
            )
        )
        db.flush()
    return db.get(PedidoCompraSobrante, sobrante_id) if cantidad > 0 else None
