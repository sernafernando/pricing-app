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

from sqlalchemy import ColumnElement, or_, select, text
from sqlalchemy.orm import Session

from app.core.database import get_background_db
from app.models.notificacion import SeveridadNotificacion
from app.models.odoo_cliente import ODOO_PENDIENTE, OdooCliente
from app.services.notificacion_service import crear_notificaciones_para_permisos
from app.services.odoo import own_key
from app.services.odoo.credenciales import PERMISO_GESTIONAR
from app.services.odoo.cumpleanos import identidad_sistema
from app.services.odoo.rpc import Identidad, OdooNoConfigurado, cliente
from app.workers.handlers.odoo_sync import _descripcion_error, backoff

# LISTEN channel of the `odoo.clientes` worker.
CANAL = "odoo_clientes"
MODELO = "res.partner"
TIPO_AVISO = "odoo.cliente_error"
# One whose creator's key stopped working is looked at again after this.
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


def of_a_person() -> ColumnElement[bool]:
    """A person created it, also one who was deleted since (`leave_without_person`), and not the orders of Tienda Nube."""
    return or_(
        OdooCliente.creado_por_usuario_id.is_not(None),
        OdooCliente.odoo_ultimo_error == own_key.WithoutKey.__name__,
    )


def leave_without_person(db: Session, usuario_id: int) -> None:
    """Before deleting this user: the customers they created that are not in Odoo yet wait for somebody to take them
    (`customer_edits.take`), and it is told. Without this mark, no creator would read as nobody's. Does not commit."""
    theirs = select(OdooCliente).where(
        OdooCliente.creado_por_usuario_id == usuario_id, OdooCliente.odoo_estado == ODOO_PENDIENTE
    )
    for fila in db.scalars(theirs.with_for_update()):
        _wait_without_key(db, fila)
    db.flush()


def _wait_without_key(db: Session, fila: OdooCliente) -> None:
    """It waits for its creator's key, or for somebody to take it. Rings the bell the first time."""
    lost = own_key.WithoutKey.__name__
    if fila.odoo_ultimo_error != lost and own_key.is_on():
        crear_notificaciones_para_permisos(
            db,
            permisos_requeridos=[PERMISO_GESTIONAR],
            tipo=TIPO_AVISO,
            mensaje=(
                f"El cliente {fila.pricing_cust_id} no pasa a Odoo: la clave de Odoo de quien lo creó dejó de "
                "funcionar. Pasa solo, a su nombre, cuando tenga una nueva, o alguien que cree clientes abre la ficha y "
                "toca Pasarlo a mi nombre."
            ),
            severidad=SeveridadNotificacion.WARNING,
        )
    fila.odoo_ultimo_error = lost


def person_for(fila: OdooCliente) -> Optional[int]:
    """Who created this customer: it goes to Odoo with their key. None, the system operator's: `own_key` is off, or nobody
    created it (the orders of Tienda Nube). `WithoutKey` when that person was deleted."""
    if not own_key.is_on():
        return None
    if fila.creado_por_usuario_id is None and fila.odoo_ultimo_error == own_key.WithoutKey.__name__:
        raise own_key.WithoutKey(own_key.LOST)
    return fila.creado_por_usuario_id


def pasar(valores: dict[str, Any], usuario_id: Optional[int]) -> int:
    """`asegurar_partner` as the person `person_for` said. `WithoutKey` when their key stopped working. Blocking."""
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


def registrar_fallo(db: Session, fila: OdooCliente, exc: Exception) -> None:
    """Count a failed attempt: the row stays pending and is retried after the backoff. One whose creator's key stopped
    working waits for it without counting, and rings the bell once. Does not commit."""
    if isinstance(exc, own_key.WithoutKey):
        _wait_without_key(db, fila)
        fila.odoo_proximo_intento_el = datetime.now(timezone.utc) + WITHOUT_KEY_WAIT
        return
    fila.odoo_intentos = int(fila.odoo_intentos or 0) + 1
    fila.odoo_ultimo_error = _descripcion_error(exc)
    fila.odoo_proximo_intento_el = datetime.now(timezone.utc) + backoff(fila.odoo_intentos)


def notificar(db: Session) -> None:
    """Wake the `odoo.clientes` worker when the caller's transaction commits (Postgres only)."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_notify(:canal, '')"), {"canal": CANAL})
