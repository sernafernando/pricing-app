"""What one Compras operation invoiced, item by item, for the items grid of a tactical's invoice line (sell in factura
items, design §3 UI flow step 2).

- Invoiced lines: the aggregate snapshot (`pedido_compra_lineas_facturadas`, net of credit notes) or, when the line
  picks invoices, only theirs (`facturas_elegidas.facturado_elegido`, the engine's own read). Lines whose item is not in
  the catalog are left out, as the engine never reads them.
- Nothing invoiced yet: the operation's OC lines with their ordered units (`prefill._lineas`), so the user can set the
  values ahead; they have no price nor net.
- With a bonus (`bono_id`, an invoice bonus of this operation): an invoiced item missing from its item list is flagged
  "Ítem nuevo sin cargar" (Q4, owner L3 "opción 2"; the same rule as `bonos.items_sin_cargar`). A bonus with no list
  reaches its whole invoice, so it flags nothing. With it too, an item its % purchase kept an amount for but left
  without a % for costo SI is flagged "Sin % para costo SI" (`bonos.items_sin_porcentaje`, #2424 verify advisory).
- `tipo_cambio`: the rate the engine converts a per-unit amount or a group total at (the operation's own rate, else
  the BNA rate of its invoice date, `bonos._deseada`); `tasa_bna` the latest one, at which a "costo" split converts
  costs (`sell_out.criterio`).

A fixed number of queries whatever the number of lines.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Optional

from sqlalchemy.orm import Session

from app.models.pedido_compra import PedidoCompra
from app.models.pedido_compra_linea_facturada import PedidoCompraLineaFacturada
from app.models.producto import ProductoERP
from app.models.sell_in import SellInBonoItem, SellInBonoMarca
from app.services.sell_in import facturas_elegidas
from app.services.sell_in.bonos import items_sin_porcentaje, tasas_bna_por_fecha
from app.services.sell_in.prefill import _lineas as lineas_oc
from app.services.sell_out.criterio import tasa_bna


class BonoAjeno(Exception):
    """The asked bonus is not an invoice bonus of this operation."""


def _moneda(valor) -> Optional[str]:
    return getattr(valor, "value", valor)


def facturado_operacion(
    db: Session, pedido_id: int, facturas: list[int], bono_id: Optional[int] = None
) -> Optional[dict]:
    """The operation's invoiced lines (or OC lines) for the grid; None when the operation does not exist. Raises
    `BonoAjeno` when `bono_id` is not an invoice bonus of this operation."""
    pedido = db.get(PedidoCompra, pedido_id)
    if pedido is None:
        return None
    listados: Optional[set[int]] = None
    sin_porcentaje: set[int] = set()
    if bono_id is not None:
        bono = db.get(SellInBonoMarca, bono_id)
        if bono is None or bono.alcance != "factura" or bono.pedido_id != pedido_id:
            raise BonoAjeno(f"El bono {bono_id} no es de la operación {pedido_id}")
        listados = {i for (i,) in db.query(SellInBonoItem.item_id).filter(SellInBonoItem.bono_id == bono_id)}
        sin_porcentaje = set(items_sin_porcentaje(db, [bono_id]).get(bono_id, []))

    if facturas:
        filas = [
            (item_id, f.cantidad, f.importe_neto, f.moneda)
            for item_id, f in facturas_elegidas.facturado_elegido(db, pedido_id, facturas).items()
        ]
    else:
        l = PedidoCompraLineaFacturada
        filas = [
            (item_id, int(cantidad), Decimal(neto) if neto is not None else None, moneda)
            for item_id, cantidad, neto, moneda in db.query(l.item_id, l.cantidad, l.importe_neto, l.moneda)
            .filter(l.pedido_id == pedido_id, l.cantidad > 0)
            .order_by(l.item_id)
        ]
    facturado = bool(filas)
    if not facturado:
        filas = [(f["item_id"], f["pedida"], None, None) for f in lineas_oc(db, [pedido])]

    productos = {
        p.item_id: p
        for p in db.query(
            ProductoERP.item_id,
            ProductoERP.codigo,
            ProductoERP.descripcion,
            ProductoERP.categoria,
            ProductoERP.costo,
            ProductoERP.moneda_costo,
        ).filter(ProductoERP.item_id.in_([f[0] for f in filas] or [-1]))
    }
    items = []
    for item_id, cantidad, neto, moneda in filas:
        producto = productos.get(item_id)
        if producto is None:
            continue
        items.append(
            {
                "item_id": item_id,
                "codigo": producto.codigo,
                "descripcion": producto.descripcion,
                "categoria": producto.categoria,
                "cantidad": cantidad,
                "precio_unit": (neto / cantidad).quantize(Decimal("0.01")) if neto is not None and cantidad else None,
                "neto": neto,
                "moneda": moneda if neto is not None else None,
                "costo": Decimal(str(producto.costo)) if producto.costo is not None else None,
                "moneda_costo": _moneda(producto.moneda_costo),
                "sin_cargar": bool(facturado and listados and item_id not in listados),
                "sin_porcentaje": item_id in sin_porcentaje,
            }
        )

    monedas = {i["moneda"] for i in items}
    tasa = Decimal(pedido.tipo_cambio) if pedido.tipo_cambio is not None else None
    if tasa is None and pedido.fecha_factura is not None:
        tasa = tasas_bna_por_fecha(db, {pedido.fecha_factura}).get(pedido.fecha_factura)
    return {
        "pedido_id": pedido_id,
        "facturado": facturado,
        "moneda": monedas.pop() if len(monedas) == 1 else None,
        "tipo_cambio": tasa,
        "tasa_bna": tasa_bna(db),
        "items": items,
    }
