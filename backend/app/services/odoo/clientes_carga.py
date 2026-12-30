"""Every customer -> Odoo contacts (odoo-roadmap track C; owner, 23/12: "todos los clientes de gbp deberían estar en
odoo"). What each one sends and why one is blocked is in `clientes_reglas`.

`run` compares every customer with what Odoo last accepted (`odoo_clientes.sent_hash`) and sends the ones that differ,
in batches, to the addon's `pricing_load_customers` (`pricing_bridge_links` 18.0.1.5.0), as the Pricing system operator.
Callers: `scripts/odoo_clientes_carga.py` (dry run by default) and the `odoo.clientes_carga` worker, idle until the
first full load turns it on (`is_on`).

- The source is `tb_customer`, which holds GBP's data with the corrections made in Pricing over it, the phones and
  emails added in Pricing, and the IVA condition an order would use (`clientes_condicion_iva`). GBP is not called.
- In order: who bought por fuera, then the rest with an 11-digit document, then everybody else (`Step`).
- A customer gets its `odoo_clientes` row when Odoo has accepted it, or before, when it is chosen in a sale: that one
  waits as `pendiente` and goes alone (`add_waiting`, `send_waiting`; `on_choice`), with the load on or off.
- Safe to stop and repeat: each batch is saved, and the addon looks a customer up by its number before creating it. It
  stops when a call to Odoo fails (`Interrupted`); a customer Odoo refuses only is counted, and tried in the next run.
- Left out: our own company; and, until a person links it, a customer whose document an Odoo contact without a Pricing
  number already has.
- One whose create from Pricing is not confirmed yet (`clientes_altas_en_curso`) waits for it: that create saves the
  row, with its seller, and one of the load's would leave it for a person to solve.
- The addon never changes the email of a contact with an Odoo user, whose password is reset with it. The bell tells it once
  (`KEPT_EMAIL`), and each run asks again, until an administrator makes both equal in Odoo.
- With `own_key` on, one that a person created in Pricing is made in Odoo by its own queue (`odoo.clientes`), with that
  person's key, never by the load. And what a person changed in one that is there waits for that person's key
  (`customer_edits`): meanwhile the rest of that customer goes without it.
"""

from __future__ import annotations

import logging
import time
from array import array
from collections import Counter
from collections.abc import Callable, Container, Iterable, Iterator, Sequence, Set
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import IntEnum
from typing import Any, Optional

from sqlalchemy import and_, case, delete, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import aggregate_order_by, insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_background_db
from app.models.cliente_contacto import ClienteContacto
from app.models.configuracion import Configuracion
from app.models.notificacion import SeveridadNotificacion
from app.models.odoo_cliente import ODOO_CREADO, ODOO_PENDIENTE, AltaClienteEnCurso, OdooCliente
from app.models.odoo_customer_edit import OdooCustomerEdit
from app.models.tb_customer import TBCustomer
from app.models.venta_pedido import VentaPedido
from app.services.clientes_condicion_iva import COMP_ID, condicion_iva_efectiva
from app.services.odoo import own_key
from app.services.notificacion_service import crear_notificaciones_para_permisos
from app.services.odoo.clientes import MODELO, TIPO_AVISO, of_a_person
from app.services.odoo.clientes_reglas import (
    Customer,
    FiscalIds,
    block,
    contact_values,
    fingerprint,
    odoo_values,
    read_document,
)
from app.services.odoo.credenciales import PERMISO_GESTIONAR
from app.services.odoo.cumpleanos import identidad_sistema
from app.services.odoo.facturas import CODIGO_CONDICION, CODIGO_DOCUMENTO
from app.services.odoo.rpc import OdooError, OdooNoConfigurado, cliente
from app.workers.handlers.odoo_sync import _descripcion_error

logger = logging.getLogger(__name__)

BATCH = 200  # the addon's `MAX_BATCH`
# Read and compared at once. It runs inside the worker that handles the sales: only the numbers of the customers are kept
# for all of them (`array`), never their data.
PAGE = 1000
TIMEOUT = 120.0
# Odoo is one process: between batches the people using it get their turn.
PAUSE = 0.5
RUN_LOCK_KEY = 84_217_043  # next free key of the project's 84_217_xxx series
TURN_LOCK_KEY = 84_217_044  # next free key of the same series
# `sent_hash` of one that went without what a person changed: like no other, so it is compared again.
IN_PART = "in_part"
SWITCH = "odoo.clientes_carga"
ON = "activa"
# More changes than this at once in customers already in Odoo are a broken source, not work to do.
JUMP_MIN, JUMP_PERCENT = 500, 5
WITH_ARCHIVED = {"active_test": False}
# Why one that waits did not go (`send_waiting`).
HELD = "held"
REFUSED = "refused"
NOT_IN_PRICING = "not_in_pricing"
# On one that is in Odoo with another email (`odoo_ultimo_error`).
KEPT_EMAIL = "kept_email"

_T = TBCustomer.__table__
_O = OdooCliente.__table__


class Step(IntEnum):
    POR_FUERA = 1
    ELEVEN_DIGITS = 2
    REST = 3


class AnotherRun(RuntimeError):
    """Another run holds the lock."""


class SuspiciousChange(RuntimeError):
    """Too many customers changed at once; nothing was sent. `accept_changes` goes on anyway."""


class Interrupted(RuntimeError):
    """A call to Odoo failed: what was done is saved, the next run goes on."""

    def __init__(self, summary: "Summary", cause: Exception) -> None:
        self.summary = summary
        super().__init__(_descripcion_error(cause))


@dataclass
class Summary:
    customers: int = 0
    to_create: int = 0
    to_update: int = 0
    unchanged: int = 0
    inactive: int = 0
    lost: int = 0  # sent before, and Odoo no longer has them (only when it is verified)
    created: int = 0
    updated: int = 0
    pending: int = 0  # planned and not tried (limit, or out of time)
    unfinished: bool = False  # out of time while comparing: nothing was sent
    by_step: Counter = field(default_factory=Counter)  # to send
    blocked: dict[int, str] = field(default_factory=dict)
    repeated: dict[str, list[int]] = field(default_factory=dict)
    held: dict[int, int] = field(default_factory=dict)  # customer -> the Odoo contact a person has to link
    waiting: set[int] = field(default_factory=set)  # their create from Pricing is not confirmed yet
    of_a_person: set[int] = field(default_factory=set)  # they go with the key of who created them
    refused: dict[int, str] = field(default_factory=dict)
    kept_email: set[int] = field(default_factory=set)  # their contact has an Odoo user: a person changes it there

    def counts(self) -> dict[str, Any]:
        """Numbers only, for the job's detail and the log."""
        numbers = {name: value for name, value in vars(self).items() if isinstance(value, int)}
        return {
            **numbers,
            "by_step": {Step(step).name.lower(): n for step, n in sorted(self.by_step.items())},
            "blocked": dict(Counter(self.blocked.values())),
            "repeated_documents": len(self.repeated),
            "held": len(self.held),
            "waiting": len(self.waiting),
            "of_a_person": len(self.of_a_person),
            "refused": len(self.refused),
            "kept_email": len(self.kept_email),
        }


# --- Pricing side --------------------------------------------------------------------------------------------------

_POR_FUERA = text("""
    SELECT cliente_codigo::int AS cust_id FROM ventas_fuera_operaciones
    WHERE tipo <> 'Nc' AND cliente_codigo ~ '^[0-9]{1,9}$' AND upper(trim(cliente)) NOT LIKE 'CONSUMIDOR FINAL%'
    UNION
    SELECT cust_id FROM ventas_fuera_ml_metricas
    WHERE signo = 1 AND cust_id IS NOT NULL AND upper(trim(COALESCE(cliente, ''))) NOT LIKE 'CONSUMIDOR FINAL%'
""")


def _digits(value: Optional[str]) -> str:
    return "".join(c for c in value or "" if c in "0123456789")


def customers_by_step(db: Session) -> dict[Step, array[int]]:
    """The numbers of every customer that has to be in Odoo, in the order they go."""
    own = _digits(settings.AFIP_CUIT)
    por_fuera = set(db.scalars(_POR_FUERA))
    steps = {step: array("i") for step in Step}
    everybody = select(_T.c.cust_id, _T.c.cust_taxnumber).where(_T.c.comp_id == COMP_ID, _T.c.cust_id > 0)
    for cust_id, document in db.execute(everybody.order_by(_T.c.cust_id).execution_options(yield_per=PAGE)):
        digits = _digits(document)
        if own and digits == own:
            continue
        rest = Step.ELEVEN_DIGITS if len(digits) == 11 else Step.REST
        steps[Step.POR_FUERA if cust_id in por_fuera else rest].append(cust_id)
    return steps


def repeated_documents(db: Session) -> dict[str, list[int]]:
    """The valid documents more than one customer has, and whose they are: of all of them, also when a run is of one step."""
    digits = func.regexp_replace(_T.c.cust_taxnumber, "[^0-9]", "", "g").label("digits")
    customers = select(_T.c.cust_id, digits).where(_T.c.comp_id == COMP_ID, _T.c.cust_id > 0).subquery()
    groups = (
        select(customers.c.digits, func.array_agg(aggregate_order_by(customers.c.cust_id, customers.c.cust_id)))
        .where(func.length(customers.c.digits).in_((7, 8, 11)), customers.c.digits != _digits(settings.AFIP_CUIT))
        .group_by(customers.c.digits)
        .having(func.count() > 1)
    )
    return {document: ids for document, ids in db.execute(groups) if read_document(document, None).number}


_READ = (
    "cust_id",
    "cust_name",
    "cust_taxnumber",
    "tnt_id",
    "cust_inactive",
    "cust_email",
    "cust_cellphone",
    "cust_phone1",
    "cust_address",
    "cust_city",
    "cust_zip",
)


def read_customers(db: Session, ids: Sequence[int]) -> list[Customer]:
    """These customers as Pricing has them now, in the same order."""
    conditions = condicion_iva_efectiva(db, ids)
    added: dict[tuple[int, str], str] = {}
    contacts = select(ClienteContacto.cust_id, ClienteContacto.tipo, ClienteContacto.valor).where(
        ClienteContacto.cust_id.in_(ids), ClienteContacto.borrado_at.is_(None)
    )
    for cust_id, kind, value in db.execute(contacts.order_by(ClienteContacto.id)):
        added.setdefault((cust_id, kind), value)
    columns = [_T.c[name] for name in _READ]
    rows = {c.cust_id: c for c in db.execute(select(*columns).where(_T.c.comp_id == COMP_ID, _T.c.cust_id.in_(ids)))}
    return [
        Customer(
            pricing_cust_id=c.cust_id,
            name=c.cust_name,
            document=c.cust_taxnumber,
            gbp_document_type=c.tnt_id,
            condition=conditions.get(c.cust_id),
            active=not c.cust_inactive,
            email=added.get((c.cust_id, "email")) or c.cust_email,
            phone=added.get((c.cust_id, "telefono")) or (c.cust_cellphone or "").strip() or c.cust_phone1,
            address=c.cust_address,
            city=c.cust_city,
            zip_code=c.cust_zip,
        )
        for c in (rows[i] for i in ids if i in rows)
    ]


def _being_created(db: Session, customers: Sequence[Customer]) -> set[int]:
    """Those without a row here whose document an open create holds. The creates are read before the rows: one that is
    confirmed meanwhile leaves its row in the same commit that lets its document go."""
    by_document: dict[str, list[int]] = {}
    for customer in customers:
        if digits := _digits(customer.document):
            by_document.setdefault(digits, []).append(customer.pricing_cust_id)
    open_creates = db.scalars(
        select(AltaClienteEnCurso.documento).where(AltaClienteEnCurso.documento.in_(by_document))
    ).all()
    found = {number for document in open_creates for number in by_document[document]}
    if not found:
        return found
    return found - set(db.scalars(select(_O.c.pricing_cust_id).where(_O.c.pricing_cust_id.in_(found))))


def _of_a_person(db: Session, ids: Sequence[int]) -> set[int]:
    """Those of these that a person created and are not in Odoo yet: `odoo.clientes` takes them, with that person's key."""
    if not own_key.is_on():
        return set()
    theirs = select(_O.c.pricing_cust_id).where(
        _O.c.pricing_cust_id.in_(ids),
        _O.c.origen == "alta",
        of_a_person(),
        _O.c.odoo_partner_id.is_(None),
    )
    return set(db.scalars(theirs))


def _changed_by_a_person(db: Session, customers: Sequence[Customer]) -> dict[int, set[str]]:
    """The fields that go with the key of who changed them, of each of these that is in Odoo. Not one that has another
    value by now: GBP changed it afterwards."""
    if not own_key.edits_on():
        return {}
    values = {c.pricing_cust_id: contact_values(c) for c in customers}
    edits = select(OdooCustomerEdit.pricing_cust_id, OdooCustomerEdit.field, OdooCustomerEdit.value).join(
        _O, and_(_O.c.pricing_cust_id == OdooCustomerEdit.pricing_cust_id, _O.c.odoo_partner_id.is_not(None))
    )
    found: dict[int, set[str]] = {}
    for number, name, value in db.execute(edits.where(OdooCustomerEdit.pricing_cust_id.in_(values))):
        if (values[number][name] or "") == value:
            found.setdefault(number, set()).add(name)
    return found


# --- Odoo side -----------------------------------------------------------------------------------------------------


class _Odoo:
    """The operator's calls. Resolving them raises `OdooNoConfigurado` when Odoo or the operator is not set."""

    def __init__(self) -> None:
        self._identity = identidad_sistema()
        self._rpc = cliente()

    def call(self, model: str, method: str, *args: Any, timeout: Optional[float] = None, **kwargs: Any) -> Any:
        return self._rpc.execute_kw(self._identity, model, method, args, kwargs, timeout=timeout)

    def fiscal_ids(self) -> FiscalIds:
        fields = self.call(MODELO, "fields_get", [], attributes=["type"])
        if "pricing_load_created" not in fields:  # its last addition
            raise OdooNoConfigurado("pricing_bridge_links 18.0.1.5.0 is not installed in Odoo")
        return FiscalIds(
            documents=self._by_code("l10n_latam.identification.type", "l10n_ar_afip_code", CODIGO_DOCUMENTO.values()),
            conditions=self._by_code("l10n_ar.afip.responsibility.type", "code", CODIGO_CONDICION.values()),
        )

    def _by_code(self, model: str, name: str, codes: Iterable[str]) -> dict[str, int]:
        wanted = sorted(set(codes))
        rows = self.call(model, "search_read", [(name, "in", wanted)], fields=[name], order="id desc")
        found = {row[name]: int(row["id"]) for row in rows}
        if missing := [code for code in wanted if code not in found]:
            raise OdooNoConfigurado(f"Odoo has no {model} with the ARCA code {', '.join(missing)}")
        return found

    def unlinked(self) -> dict[str, int]:
        """Document -> contact, of the contacts with a document and no Pricing number."""
        domain = [("vat", "!=", False), ("pricing_cust_id", "in", [False, 0]), ("parent_id", "=", False)]
        rows = self.call(MODELO, "search_read", domain, fields=["vat"], context=WITH_ARCHIVED)
        return {digits: int(row["id"]) for row in rows if (digits := _digits(row["vat"]))}

    def contacts(self, numbers: Sequence[int]) -> dict[int, int]:
        rows = self.call(
            MODELO,
            "search_read",
            [("pricing_cust_id", "in", list(numbers))],
            fields=["pricing_cust_id"],
            context=WITH_ARCHIVED,
        )
        return {int(row["pricing_cust_id"]): int(row["id"]) for row in rows}

    def load(self, batch: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
        answers = self.call(MODELO, "pricing_load_customers", list(batch), timeout=TIMEOUT)
        if [a.get("pricing_cust_id") for a in answers] != [v["pricing_cust_id"] for v in batch]:
            raise OdooError(f"{MODELO}.pricing_load_customers", "the answer is not of the customers sent")
        return answers

    def unload(self, pairs: Sequence[tuple[int, int]]) -> dict[int, str]:
        answers = self.call(MODELO, "pricing_unload_customers", [list(p) for p in pairs], timeout=TIMEOUT)
        return {int(a["pricing_cust_id"]): a["result"] for a in answers}


# ARCA's codes in place of Odoo's ids: comparing does not need Odoo.
_CODES = FiscalIds({c: int(c) for c in CODIGO_DOCUMENTO.values()}, {c: int(c) for c in CODIGO_CONDICION.values()})


def _hash(customer: Customer) -> str:
    return fingerprint(odoo_values(customer, _CODES))


# --- The run -------------------------------------------------------------------------------------------------------


@contextmanager
def _lock() -> Iterator[None]:
    """One run at a time. Its session waits through the Odoo calls, so the pool's idle-in-transaction kill is off for
    that transaction only (as in the products)."""
    with get_background_db() as db:
        db.execute(text("SET LOCAL idle_in_transaction_session_timeout = 0"))
        if not db.execute(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": RUN_LOCK_KEY}).scalar():
            raise AnotherRun("another odoo.clientes_carga run is in progress")
        yield


class Busy(RuntimeError):
    """Somebody else's turn did not end in time. Nothing was read or sent."""


@contextmanager
def turn(patience: Optional[int] = None) -> Iterator[Session]:
    """One at a time, a batch of the load or what a person changed: each one reads and sends within its turn, so an older
    value never arrives after a newer one. Its session waits through the call to Odoo, as in `_lock`. `Busy` when it
    waited `patience` seconds for it."""
    with get_background_db() as db:
        db.execute(text("SET LOCAL idle_in_transaction_session_timeout = 0"))
        db.execute(text(f"SET LOCAL statement_timeout = '{int(TIMEOUT) + 60}s'"))
        db.execute(text(f"SET LOCAL lock_timeout = '{int(patience or 0)}s'"))  # 0: as long as it takes
        try:
            db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": TURN_LOCK_KEY})
        except OperationalError as error:
            if getattr(error.orig, "pgcode", None) != "55P03":  # lock_not_available
                raise
            raise Busy from error
        yield db


def is_on(db: Session) -> bool:
    """True once a full load finished: until then the worker sends nothing."""
    row = db.get(Configuracion, SWITCH)
    return row is not None and row.valor == ON


def _set_switch(value: str) -> None:
    with get_background_db() as db:
        db.merge(
            Configuracion(
                clave=SWITCH,
                valor=value,
                descripcion="El worker mantiene los clientes de Odoo. Lo enciende la primera carga completa.",
                tipo="string",
            )
        )


def _pages(ids: Sequence[int], size: int) -> Iterator[Sequence[int]]:
    for start in range(0, len(ids), size):
        yield list(ids[start : start + size])


def _plan(
    steps: dict[Step, array[int]],
    odoo: Optional[_Odoo],
    verify: bool,
    summary: Summary,
    keep_going: Callable[[], bool],
) -> array[int]:
    """Who has to be sent, in order. Reads page by page; nothing of a customer but its number is kept."""
    unlinked = odoo.unlinked() if odoo else {}
    plan = array("i")
    for step, page in ((step, page) for step, numbers in steps.items() for page in _pages(numbers, PAGE)):
        if not keep_going():
            summary.unfinished = True
            return array("i")
        with get_background_db() as db:
            sent = {
                row.pricing_cust_id: row
                for row in db.execute(
                    select(_O.c.pricing_cust_id, _O.c.sent_hash, _O.c.odoo_partner_id).where(
                        _O.c.pricing_cust_id.in_(page)
                    )
                )
            }
            customers = read_customers(db, page)
            being_created = _being_created(db, customers)
            of_a_person = _of_a_person(db, page)
        in_odoo = odoo.contacts(page) if odoo and verify else None
        for customer in customers:
            number = customer.pricing_cust_id
            document = read_document(customer.document, customer.gbp_document_type).number
            if reason := block(customer):
                summary.blocked[number] = reason
            summary.inactive += not customer.active
            previous = sent.get(number)
            linked = previous is not None and previous.odoo_partner_id is not None
            sent_before = linked and previous.sent_hash is not None
            if sent_before and in_odoo is not None and in_odoo.get(number) != previous.odoo_partner_id:
                summary.lost += 1
            elif sent_before and previous.sent_hash == _hash(customer):
                summary.unchanged += 1
                continue
            if number in being_created:
                summary.waiting.add(number)
                continue
            if number in of_a_person:
                summary.of_a_person.add(number)
                continue
            if not linked and document in unlinked:
                summary.held[number] = unlinked[document]
                continue
            if linked:
                summary.to_update += 1
            else:
                summary.to_create += 1
            summary.by_step[int(step)] += 1
            plan.append(number)
    return plan


def _record(customer: Customer) -> dict[str, Any]:
    """The customer's own columns of its row."""
    values = odoo_values(customer, _CODES)
    document = read_document(customer.document, customer.gbp_document_type)
    row = {
        "pricing_cust_id": customer.pricing_cust_id,
        "gbp_cust_id": customer.pricing_cust_id,
        "nombre": values["name"],
        "documento_tipo": document.type,
        "documento": document.number,
        "email": values["email"] or None,
        "telefono": values["phone"] or None,
        "direccion": values["street"] or None,
        "localidad": values["city"] or None,
        "codigo_postal": values["zip"] or None,
        "condicion_fiscal": customer.condition or None,
        "origen": "backfill",
        "active": customer.active,
        "block_reason": values["pricing_block"] or None,
    }
    for name, value in row.items():
        # Odoo has it whole; ours is a copy, and a text too long for it must not stop the load.
        if isinstance(value, str) and (size := getattr(_O.c[name].type, "length", None)):
            row[name] = value[:size]
    return row


def _save(
    sent: Sequence[tuple[Customer, int, bool]],
    started: Optional[datetime],
    in_part: Container[int],
    kept_email: Set[int] = frozenset(),
) -> None:
    """The customers Odoo accepted: `(customer, contact id, whether it was created now)`. `in_part`: the ones that went
    without something; `kept_email`: the ones whose email Odoo did not change."""
    now = datetime.now(UTC)
    rows = [
        {
            **_record(customer),
            "odoo_partner_id": contact_id,
            "odoo_estado": ODOO_CREADO,
            "odoo_ultimo_error": KEPT_EMAIL if customer.pricing_cust_id in kept_email else None,
            # Neither mark is ever equal to what it has now, so the next run asks again.
            "sent_hash": KEPT_EMAIL
            if customer.pricing_cust_id in kept_email
            else IN_PART
            if customer.pricing_cust_id in in_part
            else _hash(customer),
            "synced_at": now,
            "load_run": started,
            "created_by_load": created,
        }
        for customer, contact_id, created in sent
    ]
    statement = insert(_O).values(rows)
    new = statement.excluded
    # A customer created here must keep a document, whatever GBP says now.
    keeps = and_(_O.c.origen == "alta", new.documento.is_(None))
    # Which run linked it is told once.
    first = _O.c.sent_hash.is_(None)
    changes = {name: new[name] for name in rows[0] if name not in ("pricing_cust_id", "origen")}
    changes |= {name: case((keeps, _O.c[name]), else_=new[name]) for name in ("documento", "documento_tipo")}
    # Nor lose the condition it was created with: `comparar_con_gbp` corrects GBP's from it.
    changes["condicion_fiscal"] = case((_O.c.origen == "alta", _O.c.condicion_fiscal), else_=new.condicion_fiscal)
    changes |= {
        "load_run": case((first, new.load_run), else_=_O.c.load_run),
        "actualizado_el": now,
    }
    with get_background_db() as db:
        _tell_kept_email(db, kept_email)
        # After a restore Odoo may give one customer the id another one had here.
        db.execute(
            update(_O)
            .where(
                or_(*(and_(_O.c.odoo_partner_id == c, _O.c.pricing_cust_id != cu.pricing_cust_id) for cu, c, _ in sent))
            )
            .values(
                odoo_partner_id=None,
                odoo_estado=ODOO_PENDIENTE,
                sent_hash=None,
                odoo_proximo_intento_el=now + timedelta(days=1),
            )
        )
        db.execute(statement.on_conflict_do_update(index_elements=[_O.c.pricing_cust_id], set_=changes))


def _tell_kept_email(db: Session, numbers: Set[int]) -> None:
    """Ring the bell for the ones not told yet. Before saving their rows."""
    told = select(_O.c.pricing_cust_id).where(_O.c.pricing_cust_id.in_(numbers), _O.c.odoo_ultimo_error == KEPT_EMAIL)
    if not numbers or not (new := numbers - set(db.scalars(told))):
        return
    crear_notificaciones_para_permisos(
        db,
        permisos_requeridos=[PERMISO_GESTIONAR],
        tipo=TIPO_AVISO,
        mensaje=(
            "El email de estos clientes cambió en Pricing y en Odoo quedó el anterior, porque su contacto tiene un "
            "usuario de Odoo y con ese email se recupera la contraseña. Si el nuevo es correcto, lo cambia un "
            f"administrador en Odoo: {', '.join(map(str, sorted(new)))}."
        ),
        severidad=SeveridadNotificacion.WARNING,
    )


def _send(odoo: _Odoo, ids: Sequence[int], fiscal: FiscalIds, started: Optional[datetime], summary: Summary) -> None:
    """`started`: the run they are of, None for one that goes alone, which undoing a run leaves."""
    with turn() if own_key.edits_on() else nullcontext():
        _send_now(odoo, ids, fiscal, started, summary)


def _send_now(
    odoo: _Odoo, ids: Sequence[int], fiscal: FiscalIds, started: Optional[datetime], summary: Summary
) -> None:
    with get_background_db() as db:
        customers = read_customers(db, ids)  # again: the plan may be hours old
        being_created = _being_created(db, customers)
        by_a_person = _of_a_person(db, ids)
        changed = _changed_by_a_person(db, customers)
    summary.waiting |= being_created
    summary.of_a_person |= by_a_person
    customers = [c for c in customers if c.pricing_cust_id not in being_created | by_a_person]
    if not customers:
        return
    values = [
        {
            name: value
            for name, value in odoo_values(c, fiscal).items()
            if name not in changed.get(c.pricing_cust_id, ())
        }
        for c in customers
    ]
    answers = odoo.load(values)
    accepted, kept_email = [], set()
    for customer, answer in zip(customers, answers, strict=True):
        if "error" in answer:
            summary.refused[customer.pricing_cust_id] = str(answer["error"])
            continue
        if "email" in answer.get("kept", ()):
            kept_email.add(customer.pricing_cust_id)
        accepted.append((customer, int(answer["id"]), bool(answer["loaded"])))
        summary.created += bool(answer["created"])
        summary.updated += not answer["created"]
    if accepted:
        _save(accepted, started, changed, kept_email)
    summary.kept_email |= kept_email


def run(
    *,
    apply: bool = False,
    step: Optional[Step] = None,
    limit: Optional[int] = None,
    only_data: bool = False,
    verify: bool = False,
    accept_changes: bool = False,
    turns_on: bool = True,
    keep_going: Callable[[], bool] = lambda: True,
) -> Summary:
    """One run. Without `apply` nothing is written, in Odoo or here; `only_data` does not call Odoo at all.

    `step`: only those customers. `limit` caps the ones sent. `verify` also asks Odoo whether it still has the ones sent
    before. `keep_going` is asked before each page compared and each batch sent. A full run with nothing left turns the
    worker on, unless `turns_on` is false (the worker's own runs: it may have been turned off meanwhile). Raises
    `OdooNoConfigurado`, `AnotherRun`, `SuspiciousChange`, an `OdooError` before the batches, or `Interrupted` while
    sending them.
    """
    if apply and only_data:
        raise ValueError("only_data never writes")
    if limit is not None and limit <= 0:
        raise ValueError("limit must be positive")
    started = datetime.now(UTC)
    with _lock():
        odoo = None if only_data else _Odoo()
        fiscal = odoo.fiscal_ids() if odoo else None
        with get_background_db() as db:
            steps = customers_by_step(db)
            repeated = repeated_documents(db)
            linked = db.scalar(select(func.count()).select_from(_O).where(_O.c.sent_hash.is_not(None)))
        if step is not None:
            steps = {step: steps[step]}
        summary = Summary(customers=sum(map(len, steps.values())), repeated=repeated)
        plan = _plan(steps, odoo, verify, summary, keep_going)
        if not apply or odoo is None or fiscal is None or summary.unfinished:
            return summary
        most = max(JUMP_MIN, linked * JUMP_PERCENT // 100)
        if summary.to_update > most and not accept_changes:
            raise SuspiciousChange(f"{summary.to_update} customers already in Odoo changed at once")
        chosen = plan if limit is None else plan[:limit]
        summary.pending = len(plan)
        for number, batch in enumerate(_pages(chosen, BATCH)):
            if number:
                time.sleep(PAUSE)
            if not keep_going():
                break
            try:
                _send(odoo, batch, fiscal, started, summary)
            except OdooError as error:
                raise Interrupted(summary, error) from error
            summary.pending -= len(batch)
        if turns_on and step is None and not summary.pending:
            _set_switch(ON)
        logger.info("odoo.clientes_carga: %s", summary.counts())
        return summary


# --- One by one, when it is chosen in a sale (`on_choice`) ----------------------------------------------------------


def add_waiting(db: Session, cust_id: int) -> bool:
    """Its row, to be sent; two at once leave one. False, and no row, when it does not exist, is our own company, or its
    create from Pricing is not confirmed yet. Does not commit."""
    customers = read_customers(db, [cust_id])
    own = _digits(settings.AFIP_CUIT)
    if not customers or (own and _digits(customers[0].document) == own) or _being_created(db, customers):
        return False
    db.execute(insert(_O).values(_record(customers[0]) | {"odoo_estado": ODOO_PENDIENTE}).on_conflict_do_nothing())
    return True


def send_waiting(ids: Sequence[int]) -> dict[int, str]:
    """Send these waiting customers as a run would, and return why each of the ones that did not go. The full load may
    run at the same time: the addon looks each one up by its number, which is unique there. Raises an `OdooError` or
    `OdooNoConfigurado` when it is nobody's data."""
    odoo = _Odoo()
    fiscal, unlinked = odoo.fiscal_ids(), odoo.unlinked()
    with get_background_db() as db:
        customers = read_customers(db, ids)
    documents = {c.pricing_cust_id: read_document(c.document, c.gbp_document_type).number for c in customers}
    failed = dict.fromkeys(set(ids) - documents.keys(), NOT_IN_PRICING)
    failed |= {number: HELD for number, document in documents.items() if document in unlinked}
    summary = Summary()
    if rest := [number for number in documents if number not in failed]:
        _send(odoo, rest, fiscal, None, summary)
    return failed | dict.fromkeys(summary.refused, REFUSED)


# --- Undoing -------------------------------------------------------------------------------------------------------


def load_runs(db: Session) -> list[tuple[datetime, int, int]]:
    """When each run that linked customers began, how many it linked and how many contacts it created."""
    created = func.count().filter(_O.c.created_by_load)
    rows = db.execute(
        select(_O.c.load_run, func.count(), created)
        .where(_O.c.load_run.is_not(None))
        .group_by(_O.c.load_run)
        .order_by(_O.c.load_run)
    )
    return [(r[0], r[1], r[2]) for r in rows]


def undo(load_run: datetime, *, apply: bool = False, keep_going: Callable[[], bool] = lambda: True) -> Counter:
    """Undo one run and turn the worker off. Its contacts nobody used are deleted from Odoo and the used ones archived;
    a contact it only linked stays, with the data it was given. Then its rows here. A customer with a sale in Pricing, or
    whose contact Odoo refuses to archive (`kept`), is left as it is. Without `apply` it only counts. Repeating it goes
    on where it stopped."""
    with _lock():
        with get_background_db() as db:
            with_sale = _O.c.pricing_cust_id.in_(select(VentaPedido.pricing_cust_id))
            rows = db.execute(
                select(
                    _O.c.pricing_cust_id,
                    _O.c.odoo_partner_id,
                    _O.c.origen,
                    _O.c.created_by_load,
                    with_sale.label("sale"),
                )
                .where(_O.c.load_run == load_run)
                .order_by(_O.c.pricing_cust_id)
            ).all()
        result = Counter(with_sale=sum(1 for r in rows if r.sale))
        rows = [r for r in rows if not r.sale]
        result["created"] = sum(1 for r in rows if r.created_by_load and r.origen == "backfill")
        result["only_linked"] = len(rows) - result["created"]
        if not apply:
            return result
        _set_switch("apagada")
        odoo = _Odoo()
        for batch in _pages(rows, BATCH):
            if not keep_going():
                break
            made = [
                (r.pricing_cust_id, r.odoo_partner_id) for r in batch if r.created_by_load and r.origen == "backfill"
            ]
            answers = odoo.unload(made) if made else {}
            result.update(answers.values())
            ids = [r.pricing_cust_id for r in batch if answers.get(r.pricing_cust_id) != "kept"]
            with get_background_db() as db:
                # One created from Pricing is not this load's to delete: it goes back to how it was before it.
                db.execute(
                    update(_O)
                    .where(_O.c.pricing_cust_id.in_(ids), _O.c.origen == "alta")
                    .values(sent_hash=None, synced_at=None, load_run=None, created_by_load=False, block_reason=None)
                )
                db.execute(delete(_O).where(_O.c.pricing_cust_id.in_(ids), _O.c.origen == "backfill"))
        return result
