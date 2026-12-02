"""CORCISA, tactical 41: from 19 per-model cost bonuses to one invoice line with a % per item (sell in factura items,
design §6 case 1, owner L3 "e. 1. crea un script si querés para hacerlo, pero no lo ejecutemos, esperemos que me lo
confirmen"). NOT RUN until the owner confirms.

Today tactical 41 is 19 `productos` lines, one Logitech model each, 15 different % (3.32 to 7.30), on base
`costo_venta` (applied at sale), because an invoice line could not carry a % per item. FC A 0015-00091704 of
operation 317 is the invoice they belong to. The new definition is the same header with ONE `factura` line on
operation 317: its value is the most frequent % (the lowest on a tie) and every model is on its item list, with its
own % when it differs. It is a full edit (`tacticals.reemplazar`): the 19 cost bonuses are voided (what they took at
sale is released by their engine), the tactical goes back to "pendiente de aprobación", and once approved the
invoice line's purchase lowers the costo SI of those invoices. The plan reports what the cost bonuses had generated
(their consumptions) so it is not counted twice.

Refused (nothing written) when a line is not a single-model % cost bonus or a model is not on operation 317's invoice.
The plan lists under `sin_cargar` any invoiced item that has no cost bonus: it would be off the list (no discount, Q4).

Run it (and `sell_in_factura_items_l3350`) only after PR-B is deployed: before it, the tactical form neither shows nor
edits an item list (a full edit from it keeps the stored list, #2424, but nobody can see or change it there).

Dry run is the DEFAULT. Run from `backend/` with `-m`:
    venv/bin/python -m app.scripts.sell_in_factura_items_corcisa --usuario-id 1
    venv/bin/python -m app.scripts.sell_in_factura_items_corcisa --usuario-id 1 --apply --confirmado
    venv/bin/python -m app.scripts.sell_in_factura_items_corcisa --usuario-id 1 --confirmado --rollback <backup.json>
"""

from __future__ import annotations

import sys
from collections import Counter
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Optional

from sqlalchemy import Engine, func
from sqlalchemy.orm import Session

from app.models.pedido_compra_linea_facturada import PedidoCompraLineaFacturada
from app.models.producto import ProductoERP
from app.models.sell_in import SellInBonoConsumo
from app.models.tactical import Tactical
from app.schemas.tacticals import TacticalIn
from app.scripts._sell_in_factura_items import (
    RepairRechazado,
    argumentos,
    definicion_guardada,
    descartada,
    guardar_backup,
    imprimir,
    leer_backup,
)

SCRIPT = "sell_in_factura_items_corcisa"
TACTICAL = 41
PEDIDO = 317
CENTAVOS = Decimal("0.01")


def plan(db: Session, tactical_id: int = TACTICAL, pedido_id: int = PEDIDO) -> dict:
    """What the run would write, read only: the definition before and after, per item its % and expected amount, and
    what each cost bonus generated at sale."""
    from app.services import tacticals as service

    antes = definicion_guardada(db, tactical_id)
    hijos = [
        h for h in service.serializar(db, [db.get(Tactical, tactical_id)])[0]["lineas"] if h["estado"] != "anulada"
    ]
    otros = [
        h["linea"]
        for h in hijos
        if not (
            h["origen"] == "sell_in_bono"
            and h["alcance"] == "productos"
            and h["modo_monto"] == "porcentaje"
            and len(h["productos"]) == 1
        )
    ]
    if not hijos or otros:
        raise RepairRechazado(
            f"El tactical {tactical_id} no es solo de bonos por % de un modelo (líneas {otros}): no se escribió nada"
        )
    porcentajes = {h["productos"][0]["item_id"]: Decimal(h["valor"]) for h in hijos}
    if len(porcentajes) != len(hijos):
        raise RepairRechazado(f"El tactical {tactical_id} repite un modelo: no se escribió nada")
    facturado = {
        f.item_id: f
        for f in db.query(PedidoCompraLineaFacturada).filter(PedidoCompraLineaFacturada.pedido_id == pedido_id)
    }
    fuera = sorted(set(porcentajes) - set(facturado))
    if fuera:
        raise RepairRechazado(f"No están en la factura de la operación {pedido_id}: {fuera}. No se escribió nada")
    conteo = Counter(porcentajes.values())
    valor = min(p for p, n in conteo.items() if n == max(conteo.values()))
    nuevo = TacticalIn(
        **{
            **antes.model_dump(exclude={"lineas"}),
            "lineas": [
                {
                    "alcance": "factura",
                    "pedido_compra_id": pedido_id,
                    "modo_monto": "porcentaje",
                    "valor": valor,
                    "items": [
                        {"item_id": i, **({"porcentaje": p} if p != valor else {})}
                        for i, p in sorted(porcentajes.items())
                    ],
                }
            ],
        }
    )
    codigos = dict(db.query(ProductoERP.item_id, ProductoERP.codigo).filter(ProductoERP.item_id.in_(porcentajes)))
    items = [
        {
            "item_id": i,
            "codigo": codigos.get(i),
            "porcentaje": p,
            "base_antes": "costo_venta",
            "unidades_facturadas": facturado[i].cantidad,
            "neto_facturado": facturado[i].importe_neto,
            "moneda_factura": facturado[i].moneda,
            "monto_esperado": (
                None
                if facturado[i].importe_neto is None
                else (Decimal(facturado[i].importe_neto) * p / 100).quantize(CENTAVOS, ROUND_HALF_UP)
            ),
        }
        for i, p in sorted(porcentajes.items())
    ]
    c = SellInBonoConsumo
    generado = [
        {"bono_id": b, "consumos": n, "unidades": int(u or 0), "descuento_ars": d or Decimal("0")}
        for b, n, u, d in db.query(c.bono_id, func.count(c.id), func.sum(c.unidades), func.sum(c.descuento_ars))
        .filter(c.bono_id.in_([h["id"] for h in hijos]))
        .group_by(c.bono_id)
        .order_by(c.bono_id)
    ]
    return {
        "script": SCRIPT,
        "tactical_id": tactical_id,
        "pedido_id": pedido_id,
        "valor_linea": valor,
        "bonos_a_anular": sorted(h["id"] for h in hijos),
        # Invoiced items with no cost bonus: off the list, so they would get no discount (Q4). Review before applying.
        "sin_cargar": sorted(set(facturado) - set(porcentajes)),
        "items": items,
        "monto_esperado_total": sum((f["monto_esperado"] or Decimal("0")) for f in items),
        "generado_por_los_bonos_de_costo": generado,
        "antes": antes.model_dump(mode="json"),
        "despues": nuevo.model_dump(mode="json"),
    }


def _reemplazar(db: Session, tactical_id: int, definicion: dict, usuario_id: int, hoy: Optional[date] = None) -> dict:
    from app.services import tacticals as service

    tactical = service.reemplazar(db, tactical_id, TacticalIn(**definicion), usuario_id, hoy=hoy)
    fila = service.serializar(db, [tactical])[0]
    return {"estado": tactical.estado, "lineas": [(h["linea"], h["origen"], h["estado"]) for h in fila["lineas"]]}


def run(
    engine: Engine,
    *,
    usuario_id: int,
    apply: bool,
    backup_dir: Path = Path("."),
    tactical_id: int = TACTICAL,
    pedido_id: int = PEDIDO,
) -> dict:
    """Dry run: the plan, then the write played and rolled back. `apply`: backup, then the write, committed."""
    if not apply:
        with descartada(engine) as db:
            salida = plan(db, tactical_id, pedido_id)
            salida["resultado_simulado"] = _reemplazar(db, salida["tactical_id"], salida["despues"], usuario_id)
        return {"dry_run": True, **salida}
    with Session(engine, autoflush=False) as db:
        salida = plan(db, tactical_id, pedido_id)
        backup = guardar_backup(backup_dir, SCRIPT, salida)
        salida["resultado"] = _reemplazar(db, salida["tactical_id"], salida["despues"], usuario_id)
    return {"dry_run": False, "backup": str(backup), **salida}


def rollback(engine: Engine, ruta: Path, *, usuario_id: int) -> dict:
    """The backed-up definition, back as a full edit (new children: the voided ones keep their trace)."""
    backup = leer_backup(ruta, SCRIPT)
    with Session(engine, autoflush=False) as db:
        # The invoice line made the tactical date-less (its dates follow the invoice); the backed-up end date comes
        # back as it was, even when it is already past (the full edit refuses a NEW end date before today).
        hasta = backup["antes"]["fecha_hasta"]
        hoy = min(date.today(), date.fromisoformat(hasta)) if hasta else None
        return {"rollback": str(ruta), **_reemplazar(db, backup["tactical_id"], backup["antes"], usuario_id, hoy)}


def main(argv: Optional[list[str]] = None) -> int:
    args = argumentos("Tactical 41 (CORCISA) to one invoice line with a % per item (dry run by default).", argv)
    from app.core import database

    try:
        if args.rollback:
            imprimir(rollback(database.engine, args.rollback, usuario_id=args.usuario_id))
        else:
            imprimir(run(database.engine, usuario_id=args.usuario_id, apply=args.apply, backup_dir=args.backup_dir))
    except (RepairRechazado, ValueError) as exc:  # ValueError: every service's refusal (TacticalError, ...)
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
