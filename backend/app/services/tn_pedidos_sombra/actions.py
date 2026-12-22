"""What a later phase WOULD do to GBP's order (tn-pedidos-sombra S1, S4). Nothing is sent: the actions are only recorded in
`tn_order_gbp.would_actions`.

- `move_ssos_10_to_20`: the order was in the commercial area (10) and TN now shows it paid
  (`wsSaleOrder_funUpdateSSOS_ID`, to confirm).
- `cancel`: a TN cancelled or voided order GBP created and that is still before the preparation states. How GBP
  cancels is to confirm with GBP: on prod, a person deletes the order (history type 20) and `SaleOrder_funDeleteData`
  is not what GBP uses (owner, 21/12).
- `cancel_manual`: the same, but GBP's order is already in 20 or 50: a person handles it.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.services.tn_pedidos_sombra import constants as c

MOVE = "move_ssos_10_to_20"
CANCEL = "cancel"
CANCEL_MANUAL = "cancel_manual"
_CANCELS = (CANCEL, CANCEL_MANUAL)


def would_actions(
    previous: Sequence[dict[str, Any]],
    *,
    previous_target: int | None,
    target: int | None,
    cancelled: bool,
    gbp_ssos_id: int | None,
) -> list[dict[str, Any]]:
    """The actions recorded so far plus what this build adds. A move is kept once seen; a cancel is recomputed with
    GBP's state at that time."""
    actions = [dict(action) for action in previous]
    names = {action["action"] for action in actions}
    if previous_target == c.SSOS_AREA_COMERCIAL and target == c.SSOS_PAID and MOVE not in names:
        actions.append({"action": MOVE})
    if cancelled and gbp_ssos_id is not None:
        actions = [action for action in actions if action["action"] not in _CANCELS]
        if gbp_ssos_id in c.SSOS_CANCEL_BY_HAND:
            actions.append({"action": CANCEL_MANUAL, "gbp_ssos_id": gbp_ssos_id})
        else:
            actions.append({"action": CANCEL, "gbp_ssos_id": gbp_ssos_id, "method": c.CANCEL_METHOD})
    return actions
