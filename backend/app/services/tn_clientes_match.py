"""Links each Tienda Nube order to our customer (`tb_customer`, the customer table synced from GBP) and keeps the TN
values of fields that customer has empty (tn-ventas-directo L60b, design §8).

Match order, first hit wins (dry-run 2026-11-30 on 1,368 orders: 98.2% by document, 0.3% email, 1.5% none):

| step | TN key -> our key                                   | source         | confidence |
|------|-----------------------------------------------------|----------------|------------|
| 1    | document, same kind (CUIT = CUIT, DNI = DNI)         | `doc`          | 1.00       |
| 2    | CUIT <-> DNI (a CUIT's middle 8 digits are the DNI)  | `doc_cuit_dni` | 0.90       |
| 3    | email, trimmed and lowercased                       | `email`        | 0.80       |
| 4    | phone, last 10 digits                               | `phone`        | 0.60       |

A key that points to several customers is `ambiguo`: nothing is linked and the next steps are NOT tried (a weaker key
must not decide what a stronger one could not). No key = `none`. Rules:
- Only orders without a customer are processed: a link is never overwritten.
- An order that fails (odd payload) is `error`; it never stops the rest of the batch.
- Unlinked orders (`none` / `ambiguo` / `error`) are retried once a day, in case the customer appears in GBP later.
- `tb_customer` is only read. A TN email / phone / address goes to `cliente_datos_tn` only when our customer has that
  field empty, with the order and the date TN saw it; the same value is stored once (emails trimmed and lowercased).
- `reporte_vinculos` counts the result for administrators (counts only).
"""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.cliente_dato_tn import ClienteDatoTn

logger = logging.getLogger(__name__)

RETRY_AFTER = timedelta(days=1)
# What an odd payload can raise while one order is read or matched. The order is marked `error` (retried daily like
# the other unlinked ones) and the rest of the batch goes on.
_ORDER_ERRORS = (ValueError, TypeError, KeyError, AttributeError, IndexError)
CONFIDENCE = {
    "doc": Decimal("1.00"),
    "doc_cuit_dni": Decimal("0.90"),
    "email": Decimal("0.80"),
    "phone": Decimal("0.60"),
}

# Every `tn_orders.cliente_match_source` value.
SOURCES = (*CONFIDENCE, "none", "ambiguo", "error")

_DIGITS = re.compile(r"\D")


def _text(value: Any) -> str:
    """A TN field as text: TN may send a phone or a document as a JSON number. Booleans, objects and lists are not
    values here."""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)
    return ""


def _digits(value: Any) -> str:
    return _DIGITS.sub("", _text(value))


def doc_key(value: Any) -> tuple[str, str] | None:
    """`("cuit", 11 digits)` or `("dni", digits without leading zeros)`; anything else is not a document.
    Zeros only (a CUIT whose middle 8 digits are zeros, a DNI of zeros) are placeholders, not documents."""
    digits = _digits(value)
    if len(digits) == 11:
        return ("cuit", digits) if _cuit_middle(digits) else None
    if 6 <= len(digits) <= 9:
        dni = digits.lstrip("0")
        return ("dni", dni) if dni else None
    return None


def _cuit_middle(cuit: str) -> str:
    return cuit[2:10].lstrip("0")


def email_key(value: Any) -> str | None:
    email = _text(value).strip().lower()
    return email if "@" in email else None


def phone_key(value: Any) -> str | None:
    """Last 10 digits (area code + number, whatever prefix was typed: +54, 9, 0). Under 8 digits is not a phone.
    Same rule as `_BY_CONTACT_SQL`, which compares `right(digits, 10)`."""
    digits = _digits(value)
    return digits[-10:] if len(digits) >= 8 else None


_PENDING_SQL = text("""
    SELECT tn_order_id, tn_created_at, contact_identification, contact_email, contact_phone, raw
    FROM tn_orders
    WHERE cliente_id IS NULL AND (cliente_matched_at IS NULL OR cliente_matched_at <= :retry_before)
""")

# No DISTINCT ON / ORDER BY here: with them Postgres walks the `cust_id` index over every customer instead of looking
# the documents up. `_Index` keeps one row per customer (lowest `comp_id`).
_CANDIDATE_COLUMNS = """
    SELECT cust_id, comp_id,
           regexp_replace(coalesce(cust_taxnumber, ''), '\\D', '', 'g') AS doc,
           lower(trim(coalesce(cust_email, ''))) AS email,
           right(regexp_replace(coalesce(cust_phone1, ''), '\\D', '', 'g'), 10) AS phone1,
           right(regexp_replace(coalesce(cust_cellphone, ''), '\\D', '', 'g'), 10) AS phone2,
           cust_email, cust_phone1, cust_cellphone, cust_address
    FROM tb_customer
"""
# Documents: equality on the raw column, so it is an index lookup (`ix_tb_customer_cust_taxnumber`) instead of a scan
# of every customer. `_taxnumber_forms` lists the formats GBP stores (prod 2026-11-30: 332k digits only, 68k CUIT with
# dashes, 4 with dots, 42 other shapes that this lookup does not find).
_BY_DOC_SQL = text(_CANDIDATE_COLUMNS + " WHERE cust_taxnumber = ANY(:taxnumbers)")
# Email / phone: a scan, so it only runs for the orders no document found (~2% of them).
_BY_CONTACT_SQL = text(
    _CANDIDATE_COLUMNS
    + """
    WHERE lower(trim(coalesce(cust_email, ''))) = ANY(:emails)
       OR right(regexp_replace(coalesce(cust_phone1, ''), '\\D', '', 'g'), 10) = ANY(:phones)
       OR right(regexp_replace(coalesce(cust_cellphone, ''), '\\D', '', 'g'), 10) = ANY(:phones)
"""
)

# CUIT prefixes for people (20, 23, 24, 27) and companies (30, 33, 34).
_CUIT_PREFIXES = ("20", "23", "24", "27", "30", "33", "34")


def _dni_forms(dni: str) -> set[str]:
    """A DNI as GBP may store it: digits, zero-padded up to 9, or with thousands dots."""
    forms = {dni.zfill(width) for width in range(len(dni), 10)}
    forms.add(f"{int(dni):,}".replace(",", "."))
    return forms


def _cuit_forms(cuit: str) -> set[str]:
    return {cuit, f"{cuit[:2]}-{cuit[2:10]}-{cuit[10]}"}


def _taxnumber_forms(doc: tuple[str, str]) -> set[str]:
    """Every stored `cust_taxnumber` that steps 1-2 can match for a TN document."""
    kind, digits = doc
    if kind == "cuit":
        return _cuit_forms(digits) | _dni_forms(_cuit_middle(digits))
    forms = _dni_forms(digits)
    if len(digits) <= 8:  # a CUIT holding this DNI: any prefix, any check digit
        middle = digits.zfill(8)
        forms |= {f for p in _CUIT_PREFIXES for check in "0123456789" for f in _cuit_forms(f"{p}{middle}{check}")}
    return forms


# One statement for the whole batch; `cliente_id IS NULL` keeps an existing link even if another run got there first.
_LINK_SQL = text("""
    UPDATE tn_orders t
    SET cliente_id = v.cliente_id, cliente_match_source = v.source, cliente_match_confidence = v.confidence,
        cliente_matched_at = :now
    FROM unnest(
        CAST(:ids AS bigint[]), CAST(:clientes AS integer[]), CAST(:sources AS text[]), CAST(:confidences AS numeric[])
    ) AS v(tn_order_id, cliente_id, source, confidence)
    WHERE t.tn_order_id = v.tn_order_id AND t.cliente_id IS NULL
""")


def _tn_keys(order: dict[str, Any]) -> dict[str, Any]:
    raw = order["raw"] or {}
    customer = raw.get("customer") if isinstance(raw.get("customer"), dict) else {}
    phones = [order["contact_phone"], customer.get("phone"), raw.get("billing_phone")]
    return {
        "doc": doc_key(order["contact_identification"] or customer.get("identification")),
        "email": email_key(order["contact_email"] or customer.get("email")),
        "phones": [p for p in dict.fromkeys(phone_key(v) for v in phones) if p],
        "email_value": order["contact_email"] or customer.get("email"),
        "phone_value": next((v for v in phones if phone_key(v)), None),
        "address_value": _address(raw.get("shipping_address")),
    }


def _address(value: Any) -> str | None:
    if not isinstance(value, dict) or not value.get("address"):
        return None
    street = " ".join(str(value[k]).strip() for k in ("address", "number") if value.get(k))
    city = str(value.get("city") or "").strip()
    zipcode = str(value.get("zipcode") or "").strip()
    text_value = ", ".join(p for p in (street, city) if p)
    return f"{text_value} ({zipcode})" if zipcode else text_value


class _Index:
    def __init__(self, rows: list[Any]) -> None:
        rows = list({row.cust_id: row for row in sorted(rows, key=lambda r: (r.cust_id, -r.comp_id))}.values())
        self.customers = {row.cust_id: row for row in rows}
        self.cuit: dict[str, set[int]] = defaultdict(set)
        self.dni: dict[str, set[int]] = defaultdict(set)
        self.cuit_middle: dict[str, set[int]] = defaultdict(set)
        self.email: dict[str, set[int]] = defaultdict(set)
        self.phone: dict[str, set[int]] = defaultdict(set)
        for row in rows:
            key = doc_key(row.doc)
            if key and key[0] == "cuit":
                self.cuit[key[1]].add(row.cust_id)
                self.cuit_middle[_cuit_middle(key[1])].add(row.cust_id)
            elif key:
                self.dni[key[1]].add(row.cust_id)
            if email_key(row.email):
                self.email[row.email].add(row.cust_id)
            for phone in (row.phone1, row.phone2):
                if phone and len(phone) >= 8:
                    self.phone[phone].add(row.cust_id)

    def _doc_steps(self, doc: tuple[str, str] | None) -> list[tuple[str, set[int]]]:
        if doc and doc[0] == "cuit":
            return [("doc", self.cuit.get(doc[1], set())), ("doc_cuit_dni", self.dni.get(_cuit_middle(doc[1]), set()))]
        if doc:
            return [("doc", self.dni.get(doc[1], set())), ("doc_cuit_dni", self.cuit_middle.get(doc[1], set()))]
        return []

    def doc_hit(self, keys: dict[str, Any]) -> bool:
        return any(hits for _, hits in self._doc_steps(keys["doc"]))

    def match(self, keys: dict[str, Any]) -> tuple[str, int | None]:
        """`(source, cust_id)`; `cust_id` is None for `none` and `ambiguo`."""
        steps = self._doc_steps(keys["doc"])
        if keys["email"]:
            steps.append(("email", self.email.get(keys["email"], set())))
        for phone in keys["phones"]:
            steps.append(("phone", self.phone.get(phone, set())))
        for source, hits in steps:
            if len(hits) == 1:
                return source, next(iter(hits))
            if len(hits) > 1:
                return "ambiguo", None
        return "none", None


def _datos_vacios(customer: Any, keys: dict[str, Any]) -> list[tuple[str, str]]:
    """The TN values of the fields our customer has empty."""
    datos = []
    if not email_key(customer.cust_email) and email_key(keys["email_value"]):
        datos.append(("email", email_key(keys["email_value"])))
    if not phone_key(customer.cust_phone1) and not phone_key(customer.cust_cellphone) and keys["phone_value"]:
        datos.append(("telefono", _text(keys["phone_value"]).strip()))
    if not _text(customer.cust_address).strip() and keys["address_value"]:
        datos.append(("direccion", keys["address_value"]))
    return datos


class _OrderFailed(Exception):
    """An order whose keys could not be read (already logged)."""


def _log_error(tn_order_id: int, exc: Exception) -> None:
    # The order id and the error type only: the message could carry the customer's data.
    logger.warning("tn_clientes_match: order %s skipped: %s", tn_order_id, type(exc).__name__)


def vincular_clientes(db: Session, *, now: datetime | None = None) -> dict[str, int]:
    """Links the orders without a customer that are due (never tried, or tried over a day ago). Does not commit."""
    now = now or datetime.now(UTC)
    pending = [dict(r) for r in db.execute(_PENDING_SQL, {"retry_before": now - RETRY_AFTER}).mappings()]
    counters = {"revisadas": len(pending), **{s: 0 for s in SOURCES}, "datos_tn_nuevos": 0}
    if not pending:
        return counters

    keys: dict[int, dict[str, Any]] = {}
    forms: set[str] = set()
    for order in pending:
        try:
            order_keys = _tn_keys(order)
            forms |= _taxnumber_forms(order_keys["doc"]) if order_keys["doc"] else set()
        except _ORDER_ERRORS as exc:
            _log_error(order["tn_order_id"], exc)
            continue
        keys[order["tn_order_id"]] = order_keys
    taxnumbers = sorted(forms)
    rows = list(db.execute(_BY_DOC_SQL, {"taxnumbers": taxnumbers})) if taxnumbers else []
    index = _Index(rows)
    sin_doc = [k for k in keys.values() if not index.doc_hit(k)]
    emails = sorted({k["email"] for k in sin_doc if k["email"]})
    phones = sorted({p for k in sin_doc for p in k["phones"]})
    if emails or phones:
        rows += db.execute(_BY_CONTACT_SQL, {"emails": emails, "phones": phones})
        index = _Index(rows)

    links: list[tuple[int, int | None, str]] = []
    datos: list[dict[str, Any]] = []
    for order in pending:
        order_keys = keys.get(order["tn_order_id"])
        try:
            if order_keys is None:  # failed while reading its keys
                raise _OrderFailed
            source, cust_id = index.match(order_keys)
            datos_order = _datos_vacios(index.customers[cust_id], order_keys) if cust_id is not None else []
        except _OrderFailed:
            source, cust_id, datos_order = "error", None, []
        except _ORDER_ERRORS as exc:
            _log_error(order["tn_order_id"], exc)
            source, cust_id, datos_order = "error", None, []
        counters[source] += 1
        links.append((order["tn_order_id"], cust_id, source))
        datos += [
            {
                "cust_id": cust_id,
                "campo": campo,
                "valor": valor,
                "tn_order_id": order["tn_order_id"],
                "observado_at": order["tn_created_at"] or now,
            }
            for campo, valor in datos_order
        ]

    db.execute(
        _LINK_SQL,
        {
            "ids": [tn_order_id for tn_order_id, _, _ in links],
            "clientes": [cust_id for _, cust_id, _ in links],
            "sources": [source for _, _, source in links],
            "confidences": [CONFIDENCE.get(source) for _, _, source in links],
            "now": now,
        },
    )
    if datos:
        # Earliest first: when two orders bring the same value, the stored date is the first time TN saw it.
        datos.sort(key=lambda d: d["observado_at"])
        result = db.execute(
            insert(ClienteDatoTn)
            .values(datos)
            .on_conflict_do_nothing(constraint="uq_cliente_datos_tn_cust_campo_valor")
        )
        counters["datos_tn_nuevos"] = result.rowcount or 0
    db.flush()
    return counters


_REPORT_SQL = text("""
    SELECT count(*) AS ordenes,
           count(*) FILTER (WHERE cliente_match_source IS NULL) AS sin_intentar,
           count(DISTINCT cliente_id) AS clientes_vinculados,
           count(DISTINCT cliente_id) FILTER (WHERE inactivo) AS clientes_inactivos,
           count(*) FILTER (WHERE inactivo) AS ordenes_cliente_inactivo
    FROM (
        SELECT o.cliente_id, o.cliente_match_source,
               EXISTS (SELECT 1 FROM tb_customer c WHERE c.cust_id = o.cliente_id AND c.cust_inactive) AS inactivo
        FROM tn_orders o
    ) t
""")
_REPORT_BY_SOURCE_SQL = text("""
    SELECT cliente_match_source, count(*) FROM tn_orders
    WHERE cliente_match_source IS NOT NULL GROUP BY cliente_match_source
""")


def reporte_vinculos(db: Session) -> dict[str, Any]:
    """How the TN orders matched our customers (design §8 report). Counts only, no customer data.
    `sin_intentar`: stored but not processed yet; `clientes_inactivos`: linked customers GBP marks inactive."""
    totals = dict(db.execute(_REPORT_SQL).mappings().one())
    por_fuente = {source: 0 for source in SOURCES}
    por_fuente.update({source: n for source, n in db.execute(_REPORT_BY_SOURCE_SQL)})
    return {
        "ordenes": totals["ordenes"],
        "sin_intentar": totals["sin_intentar"],
        "por_fuente": por_fuente,
        "clientes_vinculados": totals["clientes_vinculados"],
        "clientes_inactivos": totals["clientes_inactivos"],
        "ordenes_cliente_inactivo": totals["ordenes_cliente_inactivo"],
    }
