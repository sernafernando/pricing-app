"""The Odoo partner of a customer Pricing created (cargador-clientes S7).

GBP gives the number first; the Odoo res.partner then carries that SAME number as `ref` and `pricing_cust_id`. The
partner is made by the Pricing system operator (`ODOO_SISTEMA_UID` / `ODOO_SISTEMA_KEY`, as the birthdays) or, with
`own_key` on, by the person who created the customer (`person_for`).

Idempotent: the partner is looked up by `pricing_cust_id` first (archived ones too), so a retry after a
create whose answer was lost links the existing partner instead of making a second one.

Only base fields are sent: no `vat` or l10n fields (Odoo's own validation of those is not wanted here). Used by the
create endpoint (`services/clientes_alta.py`) and by the `odoo.clientes` retry worker. A failure is stored as the
error type and Odoo operation only, never its message or the key.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.database import get_background_db
from app.models.odoo_cliente import OdooCliente
from app.models.usuario import Usuario
from app.models.venta_pedido import VentaPedido
from app.services.odoo import own_key
from app.services.odoo.cumpleanos import identidad_sistema
from app.services.odoo.rpc import Identidad, OdooNoConfigurado, cliente
from app.services.permisos_service import verificar_permiso
from app.workers.handlers.odoo_sync import _descripcion_error, backoff

# LISTEN channel of the `odoo.clientes` worker.
CANAL = "odoo_clientes"
MODELO = "res.partner"
PERMISO_CREAR = "clientes.crear"
# One whose creator has no key is looked at again after this: somebody who has it may have chosen it in a sale.
WITHOUT_KEY_WAIT = timedelta(minutes=10)
# Create quietly: no chatter log, no follower subscription, no tracking mails.
SIN_MAILS = {"tracking_disable": True, "mail_create_nolog": True, "mail_create_nosubscribe": True}


def configurado() -> bool:
    """True when Odoo and the system operator are configured (else nothing is attempted)."""
    try:
        identidad_sistema()
        cliente()
    except OdooNoConfigurado:
        return False
    return True


def valores_partner(fila: OdooCliente) -> dict[str, Any]:
    """The partner's base fields; empty optional fields are left out."""
    valores: dict[str, Any] = {
        "name": fila.nombre,
        "ref": str(fila.pricing_cust_id),
        "pricing_cust_id": fila.pricing_cust_id,
    }
    opcionales = {
        "email": fila.email,
        "phone": fila.telefono,
        "street": fila.direccion,
        "city": fila.localidad,
        "zip": fila.codigo_postal,
    }
    valores.update({campo: valor for campo, valor in opcionales.items() if valor})
    return valores


def person_for(db: Session, fila: OdooCliente) -> Optional[int]:
    """Whose key puts this customer in Odoo; None: the system operator's (`own_key` is off, or no person created it, as in
    the orders of Tienda Nube). Its creator; without a key, the first one with it, and who may create customers, that chose
    it in a sale. If there is nobody yet, `WithoutKey`: it waits."""
    creador = fila.creado_por_usuario_id
    if not own_key.is_on() or creador is None:
        return None
    ventas = select(VentaPedido.creado_por_usuario_id).where(VentaPedido.pricing_cust_id == fila.pricing_cust_id)
    for usuario_id in dict.fromkeys([creador, *db.scalars(ventas.order_by(VentaPedido.id))]):
        usuario = db.get(Usuario, usuario_id) if usuario_id else None
        if usuario and own_key.has_key(db, usuario) and verificar_permiso(db, usuario, PERMISO_CREAR):
            return usuario.id
    raise own_key.WithoutKey(own_key.LOST)


def pasar(valores: dict[str, Any], usuario_id: Optional[int]) -> int:
    """`asegurar_partner` as the person `person_for` said. Blocking."""
    if usuario_id is None:
        return asegurar_partner(valores)
    return own_key.act(get_background_db, usuario_id, lambda identidad: asegurar_partner(valores, identidad))


def asegurar_partner(valores: dict[str, Any], persona: Optional[Identidad] = None) -> int:
    """The partner id for `valores["pricing_cust_id"]`: the existing one, else a new one. Raises `OdooNoConfigurado`
    or an `OdooError` on failure. Blocking (HTTP): call it off the event loop."""
    if persona is not None:  # they have no right over contacts: the addon looks it up and makes it
        return int(cliente().execute_kw(persona, MODELO, "pricing_new_customer", [valores]))
    identidad = identidad_sistema()
    rpc = cliente()
    encontrados = rpc.execute_kw(
        identidad,
        MODELO,
        "search",
        [[("pricing_cust_id", "=", valores["pricing_cust_id"])]],
        {"limit": 1, "context": {"active_test": False}},
    )
    if encontrados:
        return int(encontrados[0])
    creado = rpc.execute_kw(identidad, MODELO, "create", [valores], {"context": SIN_MAILS})
    return int(creado[0] if isinstance(creado, list) else creado)


def registrar_fallo(fila: OdooCliente, exc: Exception) -> None:
    """Count a failed attempt: the row stays pending and is retried after the backoff. One that waits for
    somebody with a key did not fail: it is not counted, so it never gives up. Does not commit."""
    if isinstance(exc, own_key.WithoutKey) and not isinstance(exc, own_key.KeyRefused):
        fila.odoo_ultimo_error = _descripcion_error(exc)
        fila.odoo_proximo_intento_el = datetime.now(timezone.utc) + WITHOUT_KEY_WAIT
        return
    fila.odoo_intentos = int(fila.odoo_intentos or 0) + 1
    fila.odoo_ultimo_error = _descripcion_error(exc)
    fila.odoo_proximo_intento_el = datetime.now(timezone.utc) + backoff(fila.odoo_intentos)


def notificar(db: Session) -> None:
    """Wake the `odoo.clientes` worker when the caller's transaction commits (Postgres only)."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_notify(:canal, '')"), {"canal": CANAL})
