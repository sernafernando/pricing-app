"""The state of a venta por fuera's pedido (`app.models.venta_fuera_pedido` explains each one).

Every change goes through here, with the row locked, so two workers or two people cannot both move the same pedido.
Nothing here calls Odoo or GBP, and the caller commits: before the external call, and again with its answer.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.venta_fuera_pedido import (
    BORRADOR,
    EDITABLES,
    ERROR,
    FACTURADO,
    GBP_CREADO,
    GBP_ENVIANDO,
    GBP_INCIERTO,
    ODOO_ENVIANDO,
    TRANSICIONES,
    VentaFueraPedido,
)

_LARGO_ERROR = 500
# Trying again is safe here: Odoo recognises the key, `facturado` has not called GBP, and `gbp_incierto` only looks.
_REINTENTABLES = (ODOO_ENVIANDO, FACTURADO, GBP_INCIERTO)
# What each step may write along with the new state; the content is only written by `abrir_para_editar`'s caller.
_DATOS: dict[str, frozenset[str]] = {
    ODOO_ENVIANDO: frozenset({"cotizacion", "receptor_documento_tipo", "receptor_documento", "receptor_condicion_iva"}),
    FACTURADO: frozenset(
        {
            "odoo_move_id",
            "factura_ambiente",
            "factura_tipo",
            "factura_letra",
            "factura_numero",
            "factura_fecha",
            "cae",
            "cae_vence",
        }
    ),
    GBP_ENVIANDO: frozenset({"gbp_documento"}),
    GBP_CREADO: frozenset({"gbp_bra_id", "gbp_soh_id"}),
}


class PedidoNoEncontrado(LookupError):
    """There is no pedido with that id."""


class CambioInvalido(RuntimeError):
    """The pedido is not in a state that allows it: somebody else moved it, or it was already sent."""


def tomar(db: Session, pedido_id: int) -> VentaFueraPedido:
    """The pedido with its row locked until the caller commits, and its data as it is now."""
    db.flush()  # the application's sessions do not: reading the row again would lose what the caller edited
    pedido = db.scalars(
        select(VentaFueraPedido)
        .where(VentaFueraPedido.id == pedido_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()
    if pedido is None:
        raise PedidoNoEncontrado(pedido_id)
    return pedido


def abrir_para_editar(db: Session, pedido_id: int) -> VentaFueraPedido:
    """The locked pedido, back to `borrador`, for the caller to change its content. Only while nothing was sent, or
    it was refused."""
    pedido = tomar(db, pedido_id)
    if pedido.estado not in EDITABLES:
        raise CambioInvalido(f"pedido {pedido_id} is {pedido.estado}: its content cannot change any more")
    if pedido.estado == ERROR:
        _mover(pedido, BORRADOR)
        for campo in _DATOS[ODOO_ENVIANDO]:
            setattr(pedido, campo, None)  # of the refused invoice: they are set again when it is sent
    return pedido


def cambiar_estado(
    db: Session,
    pedido_id: int,
    desde: str,
    hacia: str,
    *,
    error: Optional[str] = None,
    proximo_intento_el: Optional[datetime] = None,
    **datos: Any,
) -> VentaFueraPedido:
    """Move the pedido, only if it is still `desde`, together with what that step brings (`datos`: the invoice, the
    GBP document). The database refuses a state without its data."""
    pedido = tomar(db, pedido_id)
    if pedido.estado != desde:
        raise CambioInvalido(f"pedido {pedido_id} is {pedido.estado}, not {desde}")
    if ajenos := set(datos) - _DATOS.get(hacia, frozenset()):
        raise ValueError(f"{sorted(ajenos)} do not belong to {hacia}")
    if hacia == FACTURADO and desde != ODOO_ENVIANDO and datos:
        raise ValueError(f"{sorted(datos)}: the invoice was already issued")
    if hacia == ODOO_ENVIANDO and desde in EDITABLES and (faltan := _DATOS[hacia] - set(datos)):
        raise ValueError(f"{sorted(faltan)} are set every time it is sent")
    if hacia == ODOO_ENVIANDO and not pedido.lineas:
        raise CambioInvalido(f"pedido {pedido_id} has no lines")
    _mover(pedido, hacia, error=error, proximo_intento_el=proximo_intento_el)
    for campo, valor in datos.items():
        setattr(pedido, campo, valor)
    db.flush()
    return pedido


def reintentar_despues(db: Session, pedido_id: int, estado: str, error: str, cuando: Optional[datetime]) -> None:
    """The step failed and the pedido stays where it is: count it, and when to try again (None: a person).
    Not while a GBP document may exist unnoticed: that is `gbp_incierto`, never another attempt."""
    if estado not in _REINTENTABLES:
        raise CambioInvalido(f"{estado} is not a step that can be tried again")
    pedido = tomar(db, pedido_id)
    if pedido.estado != estado:
        raise CambioInvalido(f"pedido {pedido_id} is {pedido.estado}, not {estado}")
    pedido.intentos += 1
    pedido.ultimo_error = error[:_LARGO_ERROR]
    pedido.proximo_intento_el = cuando
    db.flush()


def _mover(
    pedido: VentaFueraPedido, hacia: str, error: Optional[str] = None, proximo_intento_el: Optional[datetime] = None
) -> None:
    if hacia not in TRANSICIONES[pedido.estado]:
        raise CambioInvalido(f"pedido {pedido.id} cannot go from {pedido.estado} to {hacia}")
    if hacia == FACTURADO and pedido.estado in (GBP_ENVIANDO, GBP_INCIERTO):
        pedido.intentos += 1  # GBP did not take it: the count goes on, so a person is told in the end
    elif hacia not in (GBP_ENVIANDO, GBP_INCIERTO):
        pedido.intentos = 0
    pedido.estado = hacia
    pedido.ultimo_error = error[:_LARGO_ERROR] if error else None
    pedido.proximo_intento_el = proximo_intento_el
