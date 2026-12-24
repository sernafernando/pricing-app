"""What is asked of ARCA (WSFEv1, through `pyafipws`) so that an invoice is never issued twice.

No Odoo here on purpose: `ws` is pyafipws's `WSFEv1` and a request is a plain dict, so Pricing's own tests cover it.

How a double invoice is avoided. ARCA has no idempotency key: it only refuses a number already taken. So each request
is written down, with its number, before it is sent. When its answer is lost, that number tells what happened: free, it
was not issued (and may be asked again, with the SAME number: if the first one arrives late, ARCA refuses the second);
taken, ARCA is asked for that voucher and its data says whether it is ours.
"""

import base64
import json
import zlib
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any
from urllib.parse import parse_qs, urlsplit

OPEN = "open"  # sent, no answer
ABSENT = "absent"  # sent, no answer, and its number was still free when ARCA was asked
ISSUED = "issued"
REJECTED = "rejected"
NOT_ISSUED = "not_issued"  # its number belongs to another voucher
SOLVED = "solved"  # a person found that it was not issued or was undone in ARCA's own page, or its invoice is gone
PENDING = (OPEN, ABSENT)
UNSOLVED = (*PENDING, ISSUED, SOLVED)  # what a person may solve; `SOLVED` too: they may find it later

# The requests of a series (journal, document type, environment) to settle before sending: the unanswered ones, and
# the approved ones whose CAE did not reach the invoice, because Odoo's own transaction was lost after ARCA's answer.
UNSETTLED = """
    SELECT request.id
      FROM pricing_afip_request request
      LEFT JOIN account_move move ON move.id = request.move_id
     WHERE request.journal_id = %s
       AND request.doc_type = %s
       AND request.environment = %s
       AND (request.state IN ('open', 'absent')
            OR (request.state = 'issued' AND COALESCE(move.afip_auth_code, '') = ''))
     ORDER BY request.id
"""

# "The number or the date does not follow the last voucher": the only refusal that may hide an approval of the same
# request, because the HTTP library repeats by itself a request whose connection failed.
NUMBER_TAKEN = "10016"


# A, B, C, M and the MiPyME ones: each letter's invoice and debit note are the two codes before its credit note.
CREDIT_NOTES = (3, 8, 13, 53, 203, 208, 213)

# ARCA's codes of the VAT rates that go through: 10.5, 21 and 27 %. The rest waits for a trial in homologation.
VAT_RATES = ("4", "5", "6")

# First keys of the advisory locks: one invoice at a time into each ARCA series, one call at a time per invoice, and one
# transaction at a time that gives a Pricing key to a draft, posts it or closes it.
SERIES_LOCK = 842170
INVOICE_LOCK = 842171
KEY_LOCK = 842172

# What Pricing is told when it asks to close a key (`may_close`). `FREE` is not an answer: it can be closed.
FREE = "libre"
CLOSED = "cerrada"
WITH_CAE = "emitida"
BUSY = "ocupada"  # being created, posted or sent right now
UNCERTAIN = "incierta"  # ARCA may have issued it, and nobody solved it here
POSTED = "publicada"  # without a CAE: it counts in the accounting

HOMOLOGATION, PRODUCTION = "homologation", "production"
INVOICE_SERVICES = ("wsfe", "wsfex", "wsbfe", "wsmtxca")


class WrongEnvironment(Exception):
    """It is not certain that the ARCA about to be used is the expected one."""


class Mismatch(Exception):
    """What is about to be sent is not what this document has to say."""


class CreditBusy(Exception):
    """Another credit note of the same invoice is being made or sent."""


class CreditExceeded(Exception):
    """The credit notes would add up to more than their invoice."""


class KeyBusy(Exception):
    """Somebody else is creating, posting or closing the invoice of this key."""


class KeyClosed(Exception):
    """Pricing closed this key: nothing may send or post it."""


class NoAnswer(Exception):
    """ARCA did not answer, or not with what was asked."""


class NumberMoved(Exception):
    """The number about to be sent is not the one the unanswered requests were checked against."""


def environment(configured: str | None, allowed: str | None) -> str:
    """Which ARCA to use. `configured` is BCentral's parameter, which means PRODUCTION when it is missing or misspelled;
    `allowed` is our own switch, homologation until somebody sets it. Both have to say the same."""
    if configured not in (HOMOLOGATION, PRODUCTION) or configured != (allowed or HOMOLOGATION):
        raise WrongEnvironment(f"ARCA is configured as {configured!r} and {allowed or HOMOLOGATION!r} is allowed")
    return configured


def check_connection(expected: str, kind: str, url: str | None) -> None:
    """A connection made for one environment is not used in the other."""
    of_homologation = "wswhomo." in (url or "")
    if not url or kind != expected or of_homologation != (expected == HOMOLOGATION):
        raise WrongEnvironment(f"the connection is of {kind} ({url}) and {expected} is expected")


def credit_note_of(kind: int) -> int:
    """The credit note's type, with the same letter, of an invoice's or debit note's."""
    for credit in CREDIT_NOTES:
        if kind in (credit - 2, credit - 1):
            return credit
    raise Mismatch(f"a voucher of type {kind} cannot be credited")


def check(invoice: dict[str, Any], receiver: tuple[int, int] | None, credited: dict[str, int] | None) -> None:
    """Refuse a voucher for another receiver, or a credit note that does not name its invoice, with its letter.

    `receiver`: document type and number it has to have (None: not known). `credited`: `type`, `pos` and `number` of
    the invoice of a credit note. BCentral replaces an invoice it does not find by a period: that is refused too.
    """
    if receiver and (int(invoice["tipo_doc"] or 0), int(invoice["nro_doc"] or 0)) != receiver:
        raise Mismatch("the customer's document in Odoo is not the one its invoice was issued with")
    kind = int(invoice["tipo_cbte"])
    if kind not in CREDIT_NOTES:
        return
    if not credited:
        raise Mismatch("a credit note has to be made from its invoice")
    if credit_note_of(credited["type"]) != kind:
        raise Mismatch(f"a credit note of type {kind} cannot credit a voucher of type {credited['type']}")
    linked = [(int(v["tipo"]), int(v["pto_vta"]), int(v["nro"])) for v in invoice["cbtes_asoc"]]
    if linked != [(credited["type"], credited["pos"], credited["number"])] or invoice.get("periodo_cbtes_asoc"):
        raise Mismatch("the credit note does not name its invoice")


def tax_problem(mark: str | bool, vat_code: str | bool) -> str:
    """Why an invoice with this tax is not sent; empty when it is. `mark` is BCentral's own `tax_type` of the tax group.

    BCentral sends every group not marked `vat` as another tax ("tributo"). And it takes its amounts from the entries of
    the taxes, which Odoo deletes when they are zero: "No Gravado", "Exento" and 0 % would go in the wrong place, or none.
    """
    if vat_code not in VAT_RATES:
        return (
            "is not enabled yet: only VAT of 27, 21 and 10.5 % goes through until the others are tried in homologation"
        )
    return "" if mark == "vat" else "is VAT and its tax group is not marked as VAT: it has to be corrected in Odoo"


def take_credit(cr: Any, invoice_id: int, credit_id: int, amount: Any) -> None:
    """Reserve `amount` of an invoice for the credit note `credit_id` (0: about to be created), until `cr` commits.

    Every credit note not cancelled counts, drafts included. Writing the invoice's row is what makes it safe: a
    transaction that began before another one took it fails there, and Odoo repeats it with the current data.
    """
    cr.execute(
        "UPDATE account_move SET write_date = write_date WHERE id = "
        "(SELECT id FROM account_move WHERE id = %s FOR UPDATE SKIP LOCKED) RETURNING amount_total",
        (invoice_id,),
    )
    invoice = cr.fetchone()
    if not invoice:
        raise CreditBusy("another credit note of this invoice is being made or sent")
    cr.execute(
        "SELECT COALESCE(SUM(amount_total), 0) FROM account_move WHERE reversed_entry_id = %s AND id <> %s "
        "AND move_type = 'out_refund' AND (state <> 'cancel' OR COALESCE(afip_auth_code, '') <> '')",
        (invoice_id, credit_id),
    )
    credited = float(cr.fetchone()[0])
    if credited + float(amount) - float(invoice[0]) > 0.005:
        raise CreditExceeded(f"{credited:.2f} of {float(invoice[0]):.2f} is already credited, drafts included")


def lock(cr: Any, kind: int, key: int) -> bool:
    """Whether `cr` got it. It is held until `cr` commits or is undone."""
    cr.execute("SELECT pg_try_advisory_xact_lock(%s, %s)", (kind, key))
    return cr.fetchone()[0]


def _lock_key(cr: Any, clave: str) -> bool:
    return lock(cr, KEY_LOCK, zlib.crc32(clave.encode()) - 2**31)  # two keys with the same number only wait


def is_closed(cr: Any, clave: str) -> bool:
    cr.execute("SELECT 1 FROM pricing_closed_key WHERE clave = %s", (clave,))
    return cr.fetchone() is not None


def rival(cr: Any, move_id: int, request: dict[str, Any]) -> int | None:
    """Another invoice that may be the owner of this request's number. A number that was free is sent again, with the
    next invoice: if both say the same (one sale invoiced twice in a day), ARCA's voucher cannot tell whose it is."""
    cr.execute(
        "SELECT move_id FROM pricing_afip_request WHERE move_id <> %s AND journal_id = %s AND doc_type = %s "
        "AND environment = %s AND number = %s AND state IN ('open', 'absent', 'issued') ORDER BY id LIMIT 1",
        (move_id, *(request[name] for name in ("journal_id", "doc_type", "environment", "number"))),
    )
    return (cr.fetchone() or [None])[0]


def refuse_closed(cr: Any, fresh: Callable[[], AbstractContextManager[Any]], clave: str) -> None:
    """Before `cr` gives `clave` to a draft, posts it or sends it. Nobody closes it from now until `cr` ends.

    `fresh` opens a new transaction: `cr` may have begun before the key was closed, and would not see it.
    """
    if not _lock_key(cr, clave):
        raise KeyBusy("another call is creating, posting or closing it")
    with fresh() as now:
        if is_closed(now, clave):
            raise KeyClosed("it was closed from Pricing")


def may_close(cr: Any, fresh: Callable[[], AbstractContextManager[Any]], clave: str) -> tuple[str, int | None]:
    """Whether `cr` may close `clave`, and its invoice, if there is one. With `FREE`, nothing creates, posts or sends
    it until `cr` ends. A request of either ARCA counts: closing says that none of them ends in an invoice."""
    if not _lock_key(cr, clave):
        return BUSY, None
    with fresh() as now:
        now.execute("SELECT id FROM account_move WHERE pricing_clave = %s", (clave,))
        move_id = (now.fetchone() or [None])[0]
    if move_id and not lock(cr, INVOICE_LOCK, move_id):
        return BUSY, move_id
    with fresh() as now:  # after the lock: what a call that has just ended left written
        if move_id:
            now.execute("SELECT state, afip_auth_code FROM account_move WHERE id = %s", (move_id,))
            state, cae = now.fetchone() or (None, None)
            if cae:
                return WITH_CAE, move_id
        if is_closed(now, clave):
            return CLOSED, move_id
        if not move_id:
            return FREE, None
        now.execute(
            "SELECT 1 FROM pricing_afip_request WHERE move_id = %s AND state IN ('open', 'absent', 'issued') LIMIT 1",
            (move_id,),
        )
        if now.fetchone():
            return UNCERTAIN, move_id
    return (POSTED if state == "posted" else FREE), move_id


def _problem(ws: Any) -> str:
    return " ".join(str(t) for t in (ws.Excepcion, ws.ErrMsg) if t)


def last_number(ws: Any, doc_type: str, pos: int) -> int:
    answer = ws.CompUltimoAutorizado(doc_type, pos)
    if _problem(ws) or answer in (None, "", False):
        raise NoAnswer(_problem(ws) or "no last number")
    return int(answer)


def voucher(ws: Any, doc_type: str, pos: int, number: int) -> dict[str, Any]:
    """An authorized voucher as a request, plus its `cae` and `due` (YYYYMMDD)."""
    ws.CompConsultar(doc_type, pos, number)
    if _problem(ws) or not ws.CAE:
        raise NoAnswer(_problem(ws) or f"no data of voucher {number}")
    return {**as_request(ws.factura), "cae": str(ws.CAE), "due": str(ws.Vencimiento)}


def as_request(invoice: dict[str, Any]) -> dict[str, Any]:
    """pyafipws's `factura` with the types `same` compares."""
    return {
        "number": int(invoice["cbt_desde"]),
        "receiver_type": int(invoice["tipo_doc"] or 0),
        "receiver": int(invoice["nro_doc"] or 0),
        "date": str(invoice["fecha_cbte"]),
        "currency": str(invoice["moneda_id"]),
        "total": round(float(invoice["imp_total"] or 0), 2),
        "net": round(float(invoice["imp_neto"] or 0), 2),
        "vat": round(float(invoice["imp_iva"] or 0), 2),
        "condition": int(invoice.get("condicion_iva_receptor_id") or 0),
    }


def same(request: dict[str, Any], other: dict[str, Any]) -> bool:
    exact = all(request[key] == other[key] for key in ("number", "receiver_type", "receiver", "date", "currency"))
    return exact and all(abs(request[key] - other[key]) < 0.005 for key in ("total", "net", "vat"))


def changed(sent: dict[str, Any], now: dict[str, Any]) -> list[str]:
    """What an invoice has now that differs from the request ARCA may have approved. `now` has only what is frozen:
    the date and the number are not, a new attempt has its own."""
    return [
        name
        for name, value in now.items()
        if (abs(sent[name] - value) >= 0.005 if isinstance(value, float) else sent[name] != value)
    ]


def outcome(saved_cae: str | None, busy: bool, states: list[str]) -> str:
    """What is known of an invoice that had no CAE when the call began. `saved_cae` and `states` (its requests, newest
    first) are read now; `busy`: another call is sending it. An earlier unresolved request counts more than a later
    refusal: it may still arrive."""
    if busy or saved_cae or any(state in (OPEN, ABSENT, ISSUED, SOLVED) for state in states):
        return "incierta"
    return "rechazada" if states[:1] == [REJECTED] else "borrador"


def settle(
    ws: Any, doc_type: str, pos: int, requests: list[dict[str, Any]]
) -> tuple[list[tuple[dict[str, Any], str, dict[str, Any] | None]], int]:
    """What became of the unsettled requests of one series, and the only number that may be sent next.

    Each result is `(request, state, voucher)`; `voucher` only when it was issued. Raises `NoAnswer`: nothing may be
    sent in this series until ARCA answers.
    """
    last = last_number(ws, doc_type, pos)
    results: list[tuple[dict[str, Any], str, dict[str, Any] | None]] = []
    for request in requests:
        approved = request.get("state") == ISSUED  # ARCA said so: nothing it says now makes it not issued
        if request["number"] > last:
            if approved:
                raise NoAnswer(f"it approved number {request['number']} and now says the last one is {last}")
            results.append((request, ABSENT, None))
            continue
        found = voucher(ws, doc_type, pos, request["number"])
        results.append((request, ISSUED, found) if approved or same(request, found) else (request, NOT_ISSUED, None))
    return results, last + 1


def _number_taken(ws: Any, number: int) -> bool:
    """Whether ARCA has already used `number`, or it cannot be known. Leaves in `ws` the answer it had."""
    answer = dict(vars(ws))
    try:
        return last_number(ws, answer["factura"]["tipo_cbte"], answer["factura"]["punto_vta"]) >= number
    except NoAnswer:
        return True
    finally:
        vars(ws).update(answer)


def guard(
    ws: Any,
    rate: float | None,
    next_number: int | None,
    opening: Callable[[dict[str, Any]], Any],
    closing: Callable[[Any, str, str], None],
    checking: Callable[[dict[str, Any]], None] = lambda invoice: None,
) -> None:
    """Make `ws.CAESolicitar` write each request down before sending it, and its answer when there is one.

    `rate` (pesos per unit) replaces the exchange rate. `next_number`, from `settle`, is the only one accepted.
    `checking` raises when the voucher must not be sent.
    """
    send = ws.CAESolicitar
    # It would accept as this invoice an identical one already issued.
    ws.Reprocesar = False

    def ask() -> Any:
        invoice = ws.factura
        if rate is not None:
            invoice["moneda_ctz"] = rate
        checking(invoice)
        request = as_request(invoice)
        if next_number and request["number"] != next_number:
            raise NumberMoved(f"ARCA is at number {request['number']}, {next_number} was expected: try again")
        entry = opening(request)
        cae = send()
        detail = " ".join(str(t) for t in (ws.Obs, ws.ErrMsg) if t)
        if ws.Resultado == "A" and ws.CAE:
            closing(entry, ISSUED, detail)
        elif ws.Resultado == "R" and (NUMBER_TAKEN not in detail or not _number_taken(ws, request["number"])):
            closing(entry, REJECTED, detail)
        return cae

    ws.CAESolicitar = ask


def qr_with(url: str, **changes: Any) -> str:
    """The same ARCA QR address with other data."""
    data = json.loads(base64.b64decode(parse_qs(urlsplit(url).query)["p"][0].replace(" ", "+")))
    packed = base64.b64encode(json.dumps({**data, **changes}, separators=(",", ":")).encode()).decode()
    return f"{url.split('?', 1)[0]}?p={packed}"
