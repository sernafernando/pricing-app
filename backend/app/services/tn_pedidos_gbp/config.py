"""The switch of "Pricing creates each TN order in GBP" (tn-pedidos-gbp S1, S2). Owner 22/12: "ponele un switch al p3".

One row (`tn_pedidos_gbp_config`, id 1), OFF until a person with `tienda_nube.enviar_pedidos_gbp` turns it on from the
"Pedidos" tab. The sender reads it at the start of a run and again right before every order, so turning it off stops
the next send.

- `only_orders`: TN order ids. Empty = every order; otherwise only these (to try a few orders first).
- `send_from`: orders TN created before it are never sent. Turning the switch on without one sets it to that moment,
  so the backlog GBP's own module left behind is never sent by accident.
Every change leaves a row in `tn_pedidos_gbp_config_historial` (who, when, before, after).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.models.tn_order_gbp import CONFIG_ID, TnPedidosGbpConfig, TnPedidosGbpConfigHistorial

PERMISO_ENVIAR = "tienda_nube.enviar_pedidos_gbp"
MAX_ONLY_ORDERS = 200


@dataclass(frozen=True)
class Config:
    enabled: bool = False
    only_orders: list[int] = field(default_factory=list)
    send_from: datetime | None = None
    updated_at: datetime | None = None
    updated_by_id: int | None = None


def _utc(valor: datetime | None) -> datetime | None:
    """Aware UTC (SQLite, in unit tests, hands timestamps back naive)."""
    if valor is None:
        return None
    return valor if valor.tzinfo else valor.replace(tzinfo=UTC)


def leer(db: Session) -> Config:
    """The current switch; OFF when the row does not exist."""
    fila = db.get(TnPedidosGbpConfig, CONFIG_ID, populate_existing=True)
    if fila is None:
        return Config()
    return Config(
        enabled=bool(fila.enabled),
        only_orders=[int(x) for x in fila.only_orders or []],
        send_from=_utc(fila.send_from),
        updated_at=_utc(fila.updated_at),
        updated_by_id=fila.updated_by_id,
    )


def _como_json(config: Config) -> dict[str, Any]:
    return {
        "enabled": config.enabled,
        "only_orders": list(config.only_orders),
        "send_from": config.send_from.isoformat() if config.send_from else None,
    }


def guardar(
    db: Session,
    *,
    usuario_id: int | None,
    enabled: bool,
    only_orders: Iterable[int],
    send_from: datetime | None,
    now: datetime,
) -> Config:
    """Save the switch and its history row, and commit. Returns what is saved."""
    pedidos = sorted({int(x) for x in only_orders})
    if len(pedidos) > MAX_ONLY_ORDERS:
        raise ValueError(f"Se pueden elegir hasta {MAX_ONLY_ORDERS} pedidos.")
    if enabled and send_from is None:
        send_from = now
    antes = leer(db)
    despues = Config(enabled=enabled, only_orders=pedidos, send_from=_utc(send_from))
    if _como_json(antes) == _como_json(despues):
        return antes
    fila = db.get(TnPedidosGbpConfig, CONFIG_ID)
    if fila is None:
        fila = TnPedidosGbpConfig(id=CONFIG_ID)
        db.add(fila)
    fila.enabled = despues.enabled
    fila.only_orders = despues.only_orders
    fila.send_from = despues.send_from
    fila.updated_by_id = usuario_id
    fila.updated_at = now
    db.add(TnPedidosGbpConfigHistorial(usuario_id=usuario_id, antes=_como_json(antes), despues=_como_json(despues)))
    db.commit()
    return leer(db)


def permite(config: Config, tn_order_id: int, tn_created_at: datetime | None) -> bool:
    """Whether this order may be sent now: switch on, created from `send_from`, and in the allowlist if there is one."""
    if not config.enabled or config.send_from is None or tn_created_at is None:
        return False
    if _utc(tn_created_at) < config.send_from:
        return False
    return not config.only_orders or tn_order_id in config.only_orders
