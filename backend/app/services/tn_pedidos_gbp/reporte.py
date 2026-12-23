"""The backlog comparison (tn-pedidos-gbp S7): instead of waiting 14 days of shadow, the shadow of EVERY TN order since
the backlog start (01/10, owner: "al pricing trae desde 01/10") against what GBP did, usable as soon as the shadow job
has gone through the backlog (100 orders per 10-minute run).

- per comparison status (and `review`), overall and in two periods: before 30/11, when GBP's TN module created only
  some orders (so `gbp_missing` there is expected history), and from 30/11 on;
- per compared field: equal, explained (a difference the owner decided, `expected`, or an `informational` field) and
  unexplained;
- the list of orders with an unexplained difference (the ones a person must look at before turning the switch on).
Read-only, from `tn_order_gbp` and the TN order's number and date; no personal data.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.tn_order import TnOrder
from app.models.tn_order_gbp import COMPARISON_STATUSES, TnOrderGbp
from app.services.tn_pedidos_sombra.constants import BACKLOG_START
from app.services.tn_pedidos_sombra.queries import unexplained_fields

# From the week of 30/11 GBP's TN module created almost every TN order (51 of 57, then all); before, 27 of 147
# (handoffs/tn-relevamiento-y-pedidos-tarea.md, "Note on the 01/10 backlog"). 00:00 Argentina.
MODULE_FULL_FROM = datetime(2026, 11, 30, 3, 0, tzinfo=UTC)
MAX_SIN_EXPLICAR = 300


def _utc(valor: datetime | None) -> datetime | None:
    if valor is None:
        return None
    return valor if valor.tzinfo else valor.replace(tzinfo=UTC)


def _vacio() -> dict[str, int]:
    return {**{status: 0 for status in COMPARISON_STATUSES}, "review": 0}


def comparacion_backlog(db: Session) -> dict[str, Any]:
    creado = func.coalesce(TnOrder.tn_created_at, TnOrder.tn_updated_at)
    filas = (
        db.query(
            TnOrderGbp.tn_order_id,
            TnOrder.number,
            creado.label("tn_created_at"),
            TnOrderGbp.state,
            TnOrderGbp.comparison_status,
            TnOrderGbp.comparison,
        )
        .join(TnOrder, TnOrder.tn_order_id == TnOrderGbp.tn_order_id)
        .filter(creado >= BACKLOG_START)
        .order_by(creado, TnOrderGbp.tn_order_id)
        .all()
    )
    por_estado = _vacio()
    periodos = {
        "antes_30_11": {"nombre": "antes_30_11", "desde": BACKLOG_START, "hasta": MODULE_FULL_FROM},
        "desde_30_11": {"nombre": "desde_30_11", "desde": MODULE_FULL_FROM, "hasta": None},
    }
    for periodo in periodos.values():
        periodo.update(total=0, por_estado=_vacio())
    campos: dict[str, dict[str, int]] = {}
    sin_explicar: list[dict[str, Any]] = []

    for fila in filas:
        momento = _utc(fila.tn_created_at)
        periodo = periodos["antes_30_11" if momento < MODULE_FULL_FROM else "desde_30_11"]
        periodo["total"] += 1
        for destino in (por_estado, periodo["por_estado"]):
            destino[fila.comparison_status] = destino.get(fila.comparison_status, 0) + 1
            if fila.state == "review":
                destino["review"] += 1
        for nombre, entrada in ((fila.comparison or {}).get("fields") or {}).items():
            contador = campos.setdefault(nombre, {"iguales": 0, "explicadas": 0, "sin_explicar": 0})
            if entrada.get("equal") is not False:
                contador["iguales"] += 1
            elif entrada.get("expected") or entrada.get("informational"):
                contador["explicadas"] += 1
            else:
                contador["sin_explicar"] += 1
        diferencias = unexplained_fields(fila.comparison)
        if diferencias and len(sin_explicar) < MAX_SIN_EXPLICAR:
            sin_explicar.append(
                {
                    "tn_order_id": fila.tn_order_id,
                    "number": fila.number,
                    "tn_created_at": momento,
                    "campos": diferencias,
                }
            )

    return {
        "desde": BACKLOG_START,
        "total": len(filas),
        "por_estado": por_estado,
        "periodos": list(periodos.values()),
        "campos": [{"campo": nombre, **valores} for nombre, valores in sorted(campos.items())],
        "sin_explicar": sin_explicar,
    }
