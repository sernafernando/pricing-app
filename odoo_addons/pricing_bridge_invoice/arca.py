"""What is asked of ARCA (WSFEv1, through `pyafipws`) so that an invoice is never issued twice.

No Odoo here on purpose: `ws` is pyafipws's `WSFEv1` and a request is a plain dict, so Pricing's own tests cover it.

How a double invoice is avoided. ARCA has no idempotency key: it only refuses a number already taken. So each request
is written down, with its number, before it is sent. When its answer is lost, that number tells what happened: free, it
was not issued (and may be asked again, with the SAME number: if the first one arrives late, ARCA refuses the second);
taken, ARCA is asked for that voucher and its data says whether it is ours.
"""

import base64
import json
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, urlsplit

OPEN = "open"  # sent, no answer
ABSENT = "absent"  # sent, no answer, and its number was still free when ARCA was asked
ISSUED = "issued"
REJECTED = "rejected"
NOT_ISSUED = "not_issued"  # its number belongs to another voucher
SOLVED = "solved"  # a person found out what happened and dealt with it
PENDING = (OPEN, ABSENT)

# The requests of a series (journal, document type) to settle before sending: the unanswered ones, and the approved ones
# whose CAE did not reach the invoice, because Odoo's own transaction was lost after ARCA's answer.
UNSETTLED = """
    SELECT request.id
      FROM pricing_afip_request request
      LEFT JOIN account_move move ON move.id = request.move_id
     WHERE request.journal_id = %s
       AND request.doc_type = %s
       AND (request.state IN ('open', 'absent')
            OR (request.state = 'issued' AND COALESCE(move.afip_auth_code, '') = ''))
     ORDER BY request.id
"""

# "The number or the date does not follow the last voucher": the only refusal that may hide an approval of the same
# request, because the HTTP library repeats by itself a request whose connection failed.
NUMBER_TAKEN = "10016"


class NoAnswer(Exception):
    """ARCA did not answer, or not with what was asked."""


class NumberMoved(Exception):
    """The number about to be sent is not the one the unanswered requests were checked against."""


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
    }


def same(request: dict[str, Any], other: dict[str, Any]) -> bool:
    exact = all(request[key] == other[key] for key in ("number", "receiver_type", "receiver", "date", "currency"))
    return exact and all(abs(request[key] - other[key]) < 0.005 for key in ("total", "net", "vat"))


def outcome(saved_cae: str | None, busy: bool, last_state: str | None) -> str:
    """What is known of an invoice that had no CAE when the call began. `saved_cae` and `last_state` are read now;
    `busy`: another call is sending it."""
    if busy or saved_cae or last_state in (OPEN, ABSENT, ISSUED):
        return "incierta"
    return "rechazada" if last_state == REJECTED else "borrador"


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
) -> None:
    """Make `ws.CAESolicitar` write each request down before sending it, and its answer when there is one.

    `rate` (pesos per unit) replaces the exchange rate. `next_number`, from `settle`, is the only one accepted.
    """
    send = ws.CAESolicitar
    # It would accept as this invoice an identical one already issued.
    ws.Reprocesar = False

    def ask() -> Any:
        invoice = ws.factura
        if rate is not None:
            invoice["moneda_ctz"] = rate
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


def qr_with_rate(url: str, rate: float) -> str:
    """The same ARCA QR address with another exchange rate."""
    data = json.loads(base64.b64decode(parse_qs(urlsplit(url).query)["p"][0].replace(" ", "+")))
    data["ctz"] = rate
    packed = base64.b64encode(json.dumps(data, separators=(",", ":")).encode()).decode()
    return f"{url.split('?', 1)[0]}?p={packed}"
