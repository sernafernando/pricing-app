"""Epson L3350 at 8 % on the JUKEBOX invoice bonuses (sell in factura items, design §6 case 2, owner L3 "e. 2. lo
mismo que el uno."). NOT RUN until the owner confirms.

Tactical 64's note: "7% EN TODOS LOS PRODUCTOS MENOS EN LA L3350 QUE TINE 8% (LO MODIFICO CUANDO INGRESA)". Bonus 100
(tactical 64, operation 364) and bonus 60 (tactical 45, operation 323) are 7 % invoice bonuses. Each gets an item list:
every invoiced item of its operation at the line's value, plus the L3350 at its own 8 %. An operation with no invoice
yet is skipped and reported (its items are not known until Compras links the invoice: run it again then; an item
missing from the list would get nothing, Q4). It is a bonus edit (`bonos_crud.editar_bono_sin_commit`, as the bonus
page saves it): audited, its tactical back to "pendiente de aprobación", its purchase recomputed by the queue.

Refused (nothing written) when a bonus is not an active % invoice bonus, or its invoice has no single L3350 item.

Run it only after PR-B is deployed: before it, the tactical form neither shows nor edits an item list (a full edit
from it keeps the stored list, #2424, but nobody can see or change the L3350's 8 % there).

Dry run is the DEFAULT. Run from `backend/` with `-m`:
    venv/bin/python -m app.scripts.sell_in_factura_items_l3350 --usuario-id 1
    venv/bin/python -m app.scripts.sell_in_factura_items_l3350 --usuario-id 1 --apply --confirmado
    venv/bin/python -m app.scripts.sell_in_factura_items_l3350 --usuario-id 1 --confirmado --rollback <backup.json>
"""

from __future__ import annotations

import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Optional

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.models.pedido_compra_linea_facturada import PedidoCompraLineaFacturada
from app.models.producto import ProductoERP
from app.models.sell_in import SellInBonoMarca
from app.schemas.sell_in_bonos import SellInBonoIn
from app.scripts._sell_in_factura_items import (
    RepairRechazado,
    argumentos,
    descartada,
    guardar_backup,
    imprimir,
    leer_backup,
    sin_catalogo,
)

SCRIPT = "sell_in_factura_items_l3350"
BONOS = (60, 100)
MODELO = "L3350"
PORCENTAJE = Decimal("8")
CENTAVOS = Decimal("0.01")


def _monto(neto: Optional[Decimal], porcentaje: Decimal) -> Optional[Decimal]:
    return None if neto is None else (Decimal(neto) * porcentaje / 100).quantize(CENTAVOS, ROUND_HALF_UP)


def _plan_bono(db: Session, bono_id: int) -> dict:
    from app.services.sell_in import bonos_crud

    bono = db.get(SellInBonoMarca, bono_id)
    if bono is None or bono.alcance != "factura" or bono.tipo != "porcentaje" or bono.estado == "anulada":
        raise RepairRechazado(f"El bono {bono_id} no es un bono por factura por % vivo: no se escribió nada")
    [guardado] = bonos_crud.serializar(db, [bono])
    antes = {"grupos": guardado.get("grupos", []), "items": sin_catalogo(guardado.get("items", []))}
    filas = (
        db.query(PedidoCompraLineaFacturada, ProductoERP.codigo, ProductoERP.descripcion)
        .outerjoin(ProductoERP, ProductoERP.item_id == PedidoCompraLineaFacturada.item_id)
        .filter(PedidoCompraLineaFacturada.pedido_id == bono.pedido_id)
        .order_by(PedidoCompraLineaFacturada.item_id)
        .all()
    )
    base = {"bono_id": bono_id, "tactical_id": bono.tactical_id, "pedido_id": bono.pedido_id, "antes": antes}
    if not filas:
        return {**base, "saltado": f"La operación {bono.pedido_id} todavía no tiene factura: correrlo cuando llegue"}
    modelo = [f.item_id for f, codigo, desc in filas if MODELO in f"{codigo or ''} {desc or ''}".upper()]
    if len(modelo) != 1:
        raise RepairRechazado(
            f"La factura de la operación {bono.pedido_id} tiene {len(modelo)} ítems {MODELO} (se espera 1): "
            "no se escribió nada"
        )
    items = [{"item_id": f.item_id, **({"porcentaje": PORCENTAJE} if f.item_id in modelo else {})} for f, _, _ in filas]
    return {
        **base,
        "valor_linea": bono.porcentaje,
        "item_l3350": modelo[0],
        "despues": {"grupos": [], "items": items},
        "items": [
            {
                "item_id": f.item_id,
                "codigo": codigo,
                "unidades_facturadas": f.cantidad,
                "neto_facturado": f.importe_neto,
                "porcentaje_antes": bono.porcentaje,
                "porcentaje_despues": PORCENTAJE if f.item_id in modelo else bono.porcentaje,
                "monto_antes": _monto(f.importe_neto, bono.porcentaje),
                "monto_despues": _monto(f.importe_neto, PORCENTAJE if f.item_id in modelo else bono.porcentaje),
            }
            for f, codigo, _ in filas
        ],
    }


def plan(db: Session, bono_ids: tuple[int, ...] = BONOS) -> dict:
    """What the run would write, read only: per bonus its item list before and after and the amount per item."""
    return {"script": SCRIPT, "bonos": [_plan_bono(db, b) for b in bono_ids]}


def _editar(db: Session, bono_id: int, lista: dict, usuario_id: int) -> dict:
    from app.services.sell_in import bonos_crud

    bono = db.get(SellInBonoMarca, bono_id)
    cuerpo = bonos_crud.entrada_guardada(db, bono).model_dump(exclude_unset=True)
    data = SellInBonoIn(**{**cuerpo, "grupos": lista["grupos"], "items": lista["items"]})
    bonos_crud.editar_bono_sin_commit(db, bono_id, data, usuario_id, a_pendiente_si_cambia=True)
    db.commit()
    db.refresh(bono)
    return {"bono_id": bono_id, "estado": bono.estado}


def _aplicar(db: Session, salida: dict, clave: str, usuario_id: int) -> list[dict]:
    return [_editar(db, b["bono_id"], b[clave], usuario_id) for b in salida["bonos"] if "saltado" not in b]


def run(
    engine: Engine, *, usuario_id: int, apply: bool, backup_dir: Path = Path("."), bono_ids: tuple[int, ...] = BONOS
) -> dict:
    """Dry run: the plan, then the write played and rolled back. `apply`: backup, then the write, committed."""
    if not apply:
        with descartada(engine) as db:
            salida = plan(db, bono_ids)
            salida["resultado_simulado"] = _aplicar(db, salida, "despues", usuario_id)
        return {"dry_run": True, **salida}
    with Session(engine, autoflush=False) as db:
        salida = plan(db, bono_ids)
        backup = guardar_backup(backup_dir, SCRIPT, salida)
        salida["resultado"] = _aplicar(db, salida, "despues", usuario_id)
    return {"dry_run": False, "backup": str(backup), **salida}


def rollback(engine: Engine, ruta: Path, *, usuario_id: int) -> dict:
    """Each edited bonus's backed-up item list, back through the same edit."""
    backup = leer_backup(ruta, SCRIPT)
    with Session(engine, autoflush=False) as db:
        return {"rollback": str(ruta), "bonos": _aplicar(db, backup, "antes", usuario_id)}


def main(argv: Optional[list[str]] = None) -> int:
    args = argumentos("Epson L3350 at 8 % on invoice bonuses 60 and 100 (dry run by default).", argv)
    from app.core import database

    try:
        if args.rollback:
            imprimir(rollback(database.engine, args.rollback, usuario_id=args.usuario_id))
        else:
            imprimir(run(database.engine, usuario_id=args.usuario_id, apply=args.apply, backup_dir=args.backup_dir))
    except (RepairRechazado, ValueError) as exc:  # ValueError: every service's refusal (SellInBonoError, ...)
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
