"""The Odoo partner of a customer Pricing created (cargador-clientes S7).

GBP gives the number first; the Odoo res.partner then carries that SAME number as `ref` and `pricing_cust_id`. The
partner is made by the Pricing system operator (`ODOO_SISTEMA_UID` / `ODOO_SISTEMA_KEY`, as the birthdays), never with
a person's key. Idempotent: the partner is looked up by `pricing_cust_id` first (archived ones too), so a retry after a
create whose answer was lost links the existing partner instead of making a second one.

Only base fields are sent: no `vat` or l10n fields (Odoo's own validation of those is not wanted here). Used by the
create endpoint (`services/clientes_alta.py`) and by the `odoo.clientes` retry worker. A failure is stored as the
error type and Odoo operation only, never its message or the key.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.odoo_cliente import OdooCliente
from app.services.odoo.cumpleanos import identidad_sistema
from app.services.odoo.rpc import OdooNoConfigurado, cliente
from app.workers.handlers.odoo_sync import _descripcion_error, backoff

# LISTEN channel of the `odoo.clientes` worker.
CANAL = "odoo_clientes"
MODELO = "res.partner"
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


def asegurar_partner(valores: dict[str, Any]) -> int:
    """The partner id for `valores["pricing_cust_id"]`: the existing one, else a new one. Raises `OdooNoConfigurado`
    or an `OdooError` on failure. Blocking (HTTP): call it off the event loop."""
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
    """Count a failed attempt: the row stays pending and is retried after the backoff. Does not commit."""
    fila.odoo_intentos = int(fila.odoo_intentos or 0) + 1
    fila.odoo_ultimo_error = _descripcion_error(exc)
    fila.odoo_proximo_intento_el = datetime.now(timezone.utc) + backoff(fila.odoo_intentos)


def notificar(db: Session) -> None:
    """Wake the `odoo.clientes` worker when the caller's transaction commits (Postgres only)."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_notify(:canal, '')"), {"canal": CANAL})
