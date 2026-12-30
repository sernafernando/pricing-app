"""What a person changes in a customer goes to its Odoo contact with their own key (owner, 30/12; odoo-roadmap N).

- `recording` wraps every change a person makes: Clientes > Editar, and the phones and emails added or removed, also by
  linking a chat or a mail. What it changed of the contact is left waiting (`odoo_customer_edits`) in the same commit, and
  the `odoo.clientes` worker sends it in seconds (`send`). Without a key of their own it is refused, with nothing saved.
- While one waits, the load of customers (`clientes_carga`) sends the rest of that customer without it. They take turns
  (`clientes_carga.turn`), so an old value never covers a new one.
- If GBP changes that field meanwhile, its value wins as always, and goes with the load: it is no longer the person's.
- One whose person has no key left waits, and whoever may do the same takes it in their own name (`take`). So does a
  customer created in Pricing that is not in Odoo yet.
- The email of a contact with an Odoo user resets a password, so only an administrator changes it, in Odoo, as in the load;
  the rest goes. The card and the bell say so, and it stops waiting once it is equal there.

Off until `ODOO_CUSTOMER_EDITS_OWN_KEYS_ON` (and `ODOO_SALES_OWN_KEYS_ON`): the load takes everything, as it did.
"""

from __future__ import annotations

import logging
from collections.abc import Collection, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Optional

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.database import get_background_db
from app.models.auditoria import Auditoria, TipoAccion, de_entidad
from app.models.notificacion import SeveridadNotificacion
from app.models.odoo_cliente import ODOO_PENDIENTE, OdooCliente
from app.models.odoo_customer_edit import OdooCustomerEdit
from app.models.tb_customer import TBCustomer
from app.models.usuario import Usuario
from app.services.clientes_condicion_iva import COMP_ID
from app.services.notificacion_service import crear_notificaciones_para_permisos
from app.services.odoo import clientes, clientes_carga, own_key
from app.services.odoo.clientes_reglas import contact_values
from app.services.odoo.credenciales import PERMISO_GESTIONAR
from app.services.odoo.rpc import OdooPermiso, cliente
from app.services.permisos_service import PermisosService
from app.workers.handlers.odoo_sync import MAX_INTENTOS, _descripcion_error, backoff

logger = logging.getLogger(__name__)

NEEDS_KEY = "Para cambiar los datos de un cliente necesitás tu clave de Odoo, así el cambio queda a tu nombre."
MAY_EDIT = "clientes.editar"
MAY_CREATE = "clientes.crear"
CREATION = "creation"
# Seconds a change waits for a batch of the load to end; then it goes in the next pass.
PATIENCE = 10

_E = OdooCustomerEdit


class HasOdooUser(RuntimeError):
    """The contact has an Odoo user, so only an administrator changes these `fields`, in Odoo (the addon's `kept`)."""

    def __init__(self, fields: Collection[str]) -> None:
        self.fields = fields
        super().__init__()


def require(db: Session, user: Usuario) -> None:
    """Before changing anything of a customer: refused if this person could not do it in Odoo."""
    if own_key.edits_on() and (refused := own_key.refusal(db, user, NEEDS_KEY)):
        raise refused


def _values(db: Session, cust_id: int) -> dict[str, str]:
    """What its contact has to have now; empty when the customer does not exist."""
    return {
        name: value or ""
        for c in clientes_carga.read_customers(db, [cust_id])
        for name, value in contact_values(c).items()
    }


@contextmanager
def recording(db: Session, cust_id: int, user_id: int, *, waits: bool = False) -> Iterator[None]:
    """Leave for Odoo what the block changes of this customer's contact. Raises `own_key.Refused` when it changes
    something and this person has no key: the caller must not commit. `waits`: it is left waiting for their key instead (the
    chat a customer was created from). Does not commit."""
    if not own_key.edits_on():
        yield
        return
    # One at a time: two at once would not see what the other one adds.
    db.execute(
        select(TBCustomer.cust_id).where(TBCustomer.comp_id == COMP_ID, TBCustomer.cust_id == cust_id).with_for_update()
    )
    before = _values(db, cust_id)
    yield
    db.flush()
    after = _values(db, cust_id)
    changed = {name: value for name, value in after.items() if value != before.get(name)}
    if not changed:
        return
    if not waits:
        require(db, db.get_one(Usuario, user_id))
    if db.scalar(select(OdooCliente.pricing_cust_id).where(OdooCliente.pricing_cust_id == cust_id)) is None:
        return  # it goes whole, with this, the day it goes
    fresh = {"sender_id": user_id, "attempts": 0, "next_attempt_at": func.now(), "last_error": None}
    statement = insert(_E).values(
        [{"pricing_cust_id": cust_id, "field": f, "value": v} | fresh for f, v in changed.items()]
    )
    db.execute(
        statement.on_conflict_do_update(
            index_elements=[_E.pricing_cust_id, _E.field],
            set_=fresh | {"value": statement.excluded.value, "created_at": func.now()},
        )
    )
    clientes.notificar(db)


# --- Sending -------------------------------------------------------------------------------------------------------


def due(db: Session, now: datetime, limit: int) -> list[tuple[int, Optional[int]]]:
    """`(customer, sender)` of the ones to send now, the oldest first. One whose contact does not exist yet waits for it."""
    rows = db.execute(
        select(_E.pricing_cust_id, _E.sender_id)
        .join(OdooCliente, OdooCliente.pricing_cust_id == _E.pricing_cust_id)
        .where(OdooCliente.odoo_partner_id.is_not(None), _E.next_attempt_at <= now)
        .group_by(_E.pricing_cust_id, _E.sender_id)
        .order_by(func.min(_E.next_attempt_at))
        .limit(limit)
    )
    return [(row.pricing_cust_id, row.sender_id) for row in rows]


def _of(cust_id: int, sender_id: Optional[int]):
    return and_(_E.pricing_cust_id == cust_id, _E.sender_id.is_not_distinct_from(sender_id))


def send(cust_id: int, sender_id: Optional[int]) -> None:
    """Send what this person changed of this customer. Safe to repeat: the addon writes only what differs. Blocking.
    Raises an `OdooError`, `own_key.WithoutKey` when their key stopped working, `HasOdooUser`, or
    `clientes_carga.Busy`."""
    with clientes_carga.turn(patience=PATIENCE) as db:
        # First what waits: one changed right after is seen as newer, never as replaced by GBP.
        waiting = db.execute(select(_E.id, _E.field, _E.value).where(_of(cust_id, sender_id))).all()
        values = _values(db, cust_id)
        theirs = {row.field: row.value for row in waiting if values.get(row.field) == row.value}
        _forget(row for row in waiting if row.field not in theirs)
        if not theirs:
            return
        sent = {name: value or False for name, value in theirs.items()}
        answer = own_key.act(
            get_background_db,
            sender_id,
            lambda person: cliente().execute_kw(person, clientes.MODELO, "pricing_edit_customer", [cust_id, sent]),
        )
        kept = answer["kept"]
        _forget((row for row in waiting if row.field in theirs and row.field not in kept), sender_id)
        if kept:
            raise HasOdooUser(kept)


def _forget(rows, sender_id: Optional[int] = None) -> None:
    """Delete these, except one that somebody changed meanwhile."""
    same = [and_(_E.id == row.id, _E.value == row.value) for row in rows]
    if same:
        mine = [_E.sender_id == sender_id] if sender_id else []
        with get_background_db() as db:
            db.execute(delete(_E).where(or_(*same), *mine))


def failed(cust_id: int, sender_id: Optional[int], error: Exception) -> None:
    """Charge a failure. Without a key, or without the permission for it in Odoo, they wait for it without counting, and
    somebody else may take them. For an administrator they wait without counting too. Each case rings the bell once."""
    if isinstance(error, OdooPermiso):
        error = own_key.WithoutKey(own_key.LOST)
    described, now = _descripcion_error(error), datetime.now(UTC)
    with get_background_db() as db:
        query = select(_E).where(_of(cust_id, sender_id))
        if isinstance(error, HasOdooUser):
            query = query.where(_E.field.in_(error.fields))
        rows = db.scalars(query.with_for_update()).all()
        if not rows:
            return
        if isinstance(error, (own_key.WithoutKey, HasOdooUser)):
            notice = None
            if all(row.last_error == described for row in rows):
                pass  # told already
            elif isinstance(error, HasOdooUser):
                notice = (
                    f"El email nuevo del cliente {cust_id} no pasa a Odoo: su contacto tiene un usuario de Odoo y con ese "
                    "email se recupera la contraseña. Lo cambia un administrador, en Odoo."
                )
            else:
                notice = (
                    f"Un cambio en el cliente {cust_id} no pasa a Odoo: quien lo hizo ya no tiene su clave o su permiso "
                    "de Odoo. Pasa solo cuando los tenga, o alguien que edite clientes abre la ficha y toca "
                    "Pasarlo a mi nombre."
                )
            for row in rows:
                row.last_error, row.next_attempt_at = described, now + clientes.WITHOUT_KEY_WAIT
        else:
            for row in rows:
                row.attempts = min(row.attempts + 1, 1000)
                row.last_error, row.next_attempt_at = described, now + backoff(row.attempts)
            notice = None
            if any(row.attempts == MAX_INTENTOS for row in rows):
                notice = (
                    f"Un cambio en el cliente {cust_id} no pasa a Odoo tras {MAX_INTENTOS} intentos "
                    f"({type(error).__name__}). Se sigue intentando."
                )
        if notice:
            crear_notificaciones_para_permisos(
                db,
                permisos_requeridos=[PERMISO_GESTIONAR],
                tipo=clientes.TIPO_AVISO,
                mensaje=notice,
                severidad=SeveridadNotificacion.WARNING,
            )


# --- On the card ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Waiting:
    """Something of the customer that is not in Odoo yet. `what`: a field of the contact, or `CREATION`."""

    what: str
    by: Optional[str]
    without_key: bool
    can_take: bool
    needs_admin: bool


class NothingToTake(LookupError):
    """Nobody has to take anything of this customer, or this person may not."""


def _locked(query):
    """Locked and read again: what was read before the lock may have changed."""
    return query.with_for_update().execution_options(populate_existing=True)


def _creation(db: Session, cust_id: int, *, lock: bool = False) -> Optional[OdooCliente]:
    """The customer, when a person created it and it is not in Odoo yet."""
    query = select(OdooCliente).where(
        OdooCliente.pricing_cust_id == cust_id,
        OdooCliente.odoo_estado == ODOO_PENDIENTE,
        OdooCliente.origen == "alta",
        clientes.of_a_person(),
    )
    return db.scalar(_locked(query) if lock else query)


def _edits(db: Session, cust_id: int, *, lock: bool = False) -> list[OdooCustomerEdit]:
    if not own_key.edits_on():
        return []
    query = select(_E).where(_E.pricing_cust_id == cust_id).order_by(_E.id)
    rows = db.scalars(_locked(query) if lock else query).all()
    values = _values(db, cust_id) if rows else {}
    return [row for row in rows if values.get(row.field) == row.value]


def waiting(db: Session, cust_id: int, user: Usuario) -> list[Waiting]:
    """What of this customer waits for Odoo, and whether this user may take it."""
    if not own_key.is_on():
        return []
    found = [(row.field, row.sender_id, row.last_error) for row in _edits(db, cust_id)]
    if creation := _creation(db, cust_id):
        found.insert(0, (CREATION, creation.creado_por_usuario_id, creation.odoo_ultimo_error))
    if not found:
        return []
    names = dict(
        db.execute(select(Usuario.id, Usuario.nombre).where(Usuario.id.in_({f[1] for f in found if f[1]}))).all()
    )
    has = PermisosService(db)
    may = {code: has.tiene_permiso(user, code) for code in (MAY_EDIT, MAY_CREATE)}
    result = []
    for what, sender_id, error in found:
        stopped = error == own_key.WithoutKey.__name__
        allowed = may[MAY_CREATE if what == CREATION else MAY_EDIT]
        result.append(
            Waiting(
                what,
                names.get(sender_id),
                stopped,
                stopped and allowed and sender_id != user.id,
                error == HasOdooUser.__name__,
            )
        )
    return result


def take(db: Session, cust_id: int, user: Usuario) -> None:
    """What waits for a key that stopped working goes now, in the name of this person. Audited, with whose it was.
    Commits. Raises `own_key.Refused` without a key of their own, or `NothingToTake`."""
    mine = {w.what for w in waiting(db, cust_id, user) if w.can_take}
    if not mine:
        raise NothingToTake("No hay nada de este cliente para pasar a tu nombre.")
    if refused := own_key.refusal(db, user, NEEDS_KEY):
        raise refused
    lost, taken = own_key.WithoutKey.__name__, {}
    creation = _creation(db, cust_id, lock=True) if CREATION in mine else None
    if creation is not None and creation.odoo_ultimo_error == lost:
        taken[CREATION] = creation.creado_por_usuario_id
        creation.creado_por_usuario_id, creation.odoo_ultimo_error = user.id, None
        creation.odoo_proximo_intento_el = func.now()
    for row in _edits(db, cust_id, lock=True):
        if row.field in mine and row.last_error == lost:
            taken[row.field] = row.sender_id
            row.sender_id, row.last_error, row.attempts, row.next_attempt_at = user.id, None, 0, func.now()
    if not taken:
        raise NothingToTake("Otra persona lo acaba de pasar a su nombre.")
    db.add(
        Auditoria(
            **de_entidad(TipoAccion.CUSTOMER_CHANGES_TAKEN, cust_id),
            usuario_id=user.id,
            tipo_accion=TipoAccion.CUSTOMER_CHANGES_TAKEN,
            valores_anteriores=taken,
            valores_nuevos=dict.fromkeys(taken, user.id),
        )
    )
    clientes.notificar(db)
    db.commit()


def drain(now: datetime, limit: int, keep_going) -> tuple[int, int]:
    """Send the due ones once each. How many went and how many failed."""
    if not own_key.edits_on():
        return 0, 0
    with get_background_db() as db:
        chosen = due(db, now, limit)
    sent = errors = 0
    for cust_id, sender_id in chosen:
        if not keep_going():
            break
        try:
            send(cust_id, sender_id)
            sent += 1
        except clientes_carga.Busy:
            logger.info("customer edits: the load has the turn, they go in the next pass")
            break
        except Exception as error:  # noqa: BLE001 - any failure is charged to its rows, never stops the queue
            failed(cust_id, sender_id, error)
            errors += 1
    return sent, errors
