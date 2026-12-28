"""What Mercado Pago still has to release to the company's account, by day (Argentina).

The worker keeps a copy (`refresh`): each day is read whole or not at all, and the answer (`summary`) says when each
one was read. A day not read, or read too long ago, has no total, and neither has the sum."""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.mercadopago_releases import MpReleaseDay, MpReleasePayment
from app.services.mercadopago import informes
from app.services.mercadopago.cliente import PAGINA, PAGOS, MpCliente, MpError, MpEspera, MpSinRespuesta

logger = logging.getLogger(__name__)

TODAY_EVERY = timedelta(minutes=15)
OTHERS_EVERY = timedelta(hours=2)
TODAY_VALID = timedelta(minutes=45)  # an older reading is not told as today's
OTHERS_VALID = timedelta(hours=6)
HORIZON = timedelta(days=400)
MAX_OFFSET = 10_000  # Mercado Pago's own limit
BONUS = "money_transfer"  # how Mercado Libre's bonuses arrive (gbs, 28/12)
SALE = "regular_payment"
# Not our money, or not yet: never counted nor listed apart.
_NOT_OURS = {"refunded", "cancelled", "rejected", "pending", "in_process", "authorized"}
_REASONS = {
    "in_mediation": "en mediación (reclamo abierto)",
    "charged_back": "con contracargo",
}
_COMPLETE, _INCOMPLETE = "completo", "incompleto"
BALANCE_REASON = "Mercado Pago no permite que Pricing lea el saldo disponible. Se ve en su sitio web."
NOTES = (
    "Es lo que Mercado Pago informa pago por pago, neto de sus cargos: cargos posteriores, retenciones o reservas "
    "por reclamos pueden bajarlo.",
    "Las bonificaciones de Mercado Libre se reconocen por el tipo de operación, el mismo de las transferencias desde "
    "otra cuenta de Mercado Pago.",
    "No incluye pagos sin fecha de liberación ni los que tenían fecha anterior a hoy.",
)
SessionFactory = Callable[[], AbstractContextManager[Session]]


# ---------------------------------------------------------------- reading Mercado Pago


class ReleasesClient(MpCliente):
    def _search(self, first: datetime, last: datetime, **params: Any) -> tuple[list[dict[str, Any]], int]:
        data = self._json(
            PAGOS,
            {
                "range": "money_release_date",
                "begin_date": first.isoformat(timespec="milliseconds"),
                "end_date": last.isoformat(timespec="milliseconds"),
                "collector.id": settings.ML_USER_ID,
                **params,
            },
        )
        rows = data.get("results") if isinstance(data, dict) else None
        total = (data.get("paging") or {}).get("total") if isinstance(data, dict) else None
        if not isinstance(rows, list) or type(total) is not int:
            raise MpError("Mercado Pago contestó algo que no se pudo leer")
        return rows, total

    def furthest_day(self, today: date) -> date:
        rows, _ = self._search(
            informes.inicio(today),
            informes.fin(today + HORIZON),
            sort="money_release_date",
            criteria="desc",
            limit=1,
            offset=0,
        )
        return _release_at(rows[0]).astimezone(informes.AR).date() if rows else today

    def day(self, day: date) -> list[dict[str, Any]]:
        """Every payment to be released that day, or an error: never a part of them."""
        first, last = informes.inicio(day), informes.fin(day).replace(microsecond=999_000)
        found: dict[int, dict[str, Any]] = {}
        offset = 0
        while True:
            # By id: many payments share the same release instant, and their order could change between pages.
            rows, total = self._search(first, last, sort="id", criteria="asc", limit=PAGINA, offset=offset)
            if total > MAX_OFFSET:
                raise MpError("Mercado Pago informa demasiados pagos para ese día")
            for row in rows:
                payment = self._payment(row, day)
                found[payment["payment_id"]] = payment
            offset += PAGINA
            if not rows or offset >= total:
                break
        if len(found) != total:
            raise MpError("Los pagos cambiaron mientras se leían: el día no quedó completo")
        return list(found.values())

    def _payment(self, row: Any, day: date) -> dict[str, Any]:
        release_at = _release_at(row)
        if row.get("collector_id") is None:
            raise MpError("Mercado Pago no informó de qué cuenta es un pago")
        self._verificar_cuenta(row["collector_id"])
        if release_at.astimezone(informes.AR).date() != day:
            raise MpError("Mercado Pago contestó pagos de otro día")
        try:
            return dict(
                payment_id=int(row["id"]),
                day=day,
                release_at=release_at.astimezone(UTC),
                status=str(row["status"])[:30],
                release_status=_short(row.get("money_release_status"), 30),
                operation_type=_short(row.get("operation_type"), 40),
                currency=_short(row.get("currency_id"), 10),
                net_amount=_amount((row.get("transaction_details") or {}).get("net_received_amount")),
                refunded_amount=_amount(row.get("transaction_amount_refunded")) or Decimal(0),
            )
        except (KeyError, TypeError, ValueError, AttributeError, InvalidOperation) as exc:
            raise MpError("Mercado Pago contestó algo que no se pudo leer") from exc


def _short(value: Any, size: int) -> str | None:
    return str(value)[:size] if value else None


def _amount(value: Any) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def _release_at(row: Any) -> datetime:
    try:
        moment = datetime.fromisoformat(row["money_release_date"])
    except (KeyError, TypeError, ValueError) as exc:
        raise MpError("Mercado Pago contestó algo que no se pudo leer") from exc
    if moment.tzinfo is None:
        raise MpError("Mercado Pago contestó una fecha sin zona horaria")
    return moment


# ---------------------------------------------------------------- the worker


def _read_ago(row: MpReleaseDay, now: datetime) -> timedelta | None:
    return now - informes.con_zona(row.read_at) if row.read_at else None


def _due(row: MpReleaseDay, today: date, now: datetime) -> bool:
    ago = _read_ago(row, now)
    return ago is None or ago >= (TODAY_EVERY if row.day == today else OTHERS_EVERY)


def _store(session: SessionFactory, day: date, payments: list[dict[str, Any]], read_at: datetime) -> None:
    ids = [p["payment_id"] for p in payments]
    with session() as db:
        db.query(MpReleasePayment).filter(MpReleasePayment.day == day).delete(synchronize_session=False)
        for start in range(0, len(ids), 500):  # the ones that moved here from another day
            db.query(MpReleasePayment).filter(MpReleasePayment.payment_id.in_(ids[start : start + 500])).delete(
                synchronize_session=False
            )
        if payments:
            db.execute(insert(MpReleasePayment), payments)
        db.query(MpReleaseDay).filter(MpReleaseDay.day == day).update({"read_at": read_at, "last_error": None})


def _failed(session: SessionFactory, day: date, reason: str) -> None:
    with session() as db:
        db.query(MpReleaseDay).filter(MpReleaseDay.day == day).update({"last_error": reason[:300]})


def refresh(
    session: SessionFactory,
    stop: Callable[[], bool] = lambda: False,
    create_client: Callable[[], ReleasesClient] = ReleasesClient,
) -> dict[str, int]:
    """Reads the days whose copy is old: today, the others, and last the ones that failed before. No database session is open while Mercado Pago is called."""
    now = informes.ahora()
    today = now.date()
    with session() as db:
        for model in (MpReleasePayment, MpReleaseDay):
            db.query(model).filter(model.day < today).delete(synchronize_session=False)
        rows = db.query(MpReleaseDay).all()
        known = {row.day: _due(row, today, now) for row in rows}
        failing = {row.day for row in rows if row.last_error}
    # The furthest day is asked again with the others: new sales push it forward.
    look_further = len(known) < 2 or any(due for day, due in known.items() if day != today)
    result = {"read": 0, "failed": 0}
    if not look_further and not known[today]:
        return result
    with create_client() as client:
        if look_further:
            try:
                last = client.furthest_day(today)
            except MpError as exc:
                logger.warning("mercadopago.releases: the furthest day was not read: %s", exc)
                result["failed"] = 1
                if not known or isinstance(exc, MpSinRespuesta):
                    return result
                # There may be payments beyond the last day we know: it is left to get old, so there is no total.
                last = max(known)
                known[last] = False
                _failed(session, last, str(exc))
            new = [d for n in range((last - today).days + 1) if (d := today + timedelta(days=n)) not in known]
            with session() as db:
                db.add_all([MpReleaseDay(day=day) for day in new])
            known.update(dict.fromkeys(new, True))
        unanswered = 0
        for day in sorted((day for day, due in known.items() if due), key=lambda d: (d != today, d in failing, d)):
            if stop():
                break
            started = informes.ahora().astimezone(UTC)
            try:
                payments = client.day(day)
            except MpError as exc:
                result["failed"] += 1
                logger.warning("mercadopago.releases: %s not read: %s", day, exc)
                _failed(session, day, str(exc))
                unanswered += isinstance(exc, MpSinRespuesta)
                if isinstance(exc, MpEspera) or unanswered == 2:  # asking us to wait, or down: the next pass goes on
                    break
                continue
            _store(session, day, payments, started)
            result["read"] += 1
    return result


# ---------------------------------------------------------------- the answer


def _sum(payments: list[MpReleasePayment]) -> dict[str, Any]:
    def part(rows: list[MpReleasePayment]) -> dict[str, Any]:
        return {"cantidad": len(rows), "importe": sum((Decimal(p.net_amount) for p in rows), Decimal(0))}

    return {
        **part(payments),
        "ventas": part([p for p in payments if p.operation_type == SALE]),
        "bonificaciones": part([p for p in payments if p.operation_type == BONUS]),
        "otros": part([p for p in payments if p.operation_type not in (SALE, BONUS)]),
    }


def _apart(payment: MpReleasePayment) -> str | None:
    """Why this payment cannot be added up, if so."""
    if payment.status != "approved":
        return _REASONS.get(payment.status, f"en un estado que no conocemos ({payment.status})")
    if payment.refunded_amount:
        return "con una devolución: Mercado Pago no informa cuánto queda"
    if payment.currency != "ARS":
        return f"en otra moneda ({payment.currency or 'sin dato'})"
    if payment.net_amount is None:
        return "sin importe neto informado"
    if payment.release_status not in ("pending", "released"):
        return "sin saber si ya se acreditó"
    return None


def _day(row: MpReleaseDay, payments: list[MpReleasePayment], today: date, now: datetime) -> dict[str, Any]:
    ago = _read_ago(row, now)
    answer = {"fecha": row.day, "leido_at": row.read_at and informes.con_zona(row.read_at).astimezone(informes.AR)}
    if ago is None or ago > (TODAY_VALID if row.day == today else OTHERS_VALID):
        reason = row.last_error or ("Todavía no se leyó" if ago is None else "La última lectura es vieja")
        return {**answer, "estado": _INCOMPLETE, "motivo": reason, "acreditado": None, "pendiente": None, "aparte": []}
    good: dict[str, list[MpReleasePayment]] = {"pending": [], "released": []}
    apart: dict[str, int] = {}
    for payment in payments:
        if payment.status in _NOT_OURS:
            continue
        reason = _apart(payment)
        if not reason and payment.release_status == "released" and row.day != today:
            reason = "ya acreditado antes de su fecha"
        if reason:
            apart[reason] = apart.get(reason, 0) + 1
        else:
            good[payment.release_status].append(payment)
    return {
        **answer,
        "estado": _COMPLETE,
        "motivo": None,
        "acreditado": _sum(good["released"]) if row.day == today else None,
        "pendiente": _sum(good["pending"]),
        "aparte": [{"motivo": reason, "cantidad": count} for reason, count in sorted(apart.items())],
    }


def _add(parts: list[dict[str, Any]]) -> dict[str, Any]:
    def part(rows: list[dict[str, Any]]) -> dict[str, Any]:
        return {"cantidad": sum(r["cantidad"] for r in rows), "importe": sum((r["importe"] for r in rows), Decimal(0))}

    return {**part(parts), **{k: part([p[k] for p in parts]) for k in ("ventas", "bonificaciones", "otros")}}


def summary(db: Session) -> dict[str, Any]:
    now = informes.ahora()
    today = now.date()
    rows = db.query(MpReleaseDay).filter(MpReleaseDay.day >= today).order_by(MpReleaseDay.day).all()
    by_day: dict[date, list[MpReleasePayment]] = {}
    for payment in db.query(MpReleasePayment).filter(MpReleasePayment.day >= today):
        by_day.setdefault(payment.day, []).append(payment)
    if not rows or rows[0].day != today:
        rows.insert(0, MpReleaseDay(day=today))
    days = [_day(row, by_day.get(row.day, []), today, now) for row in rows]
    missing = [d["fecha"] for d in days if d["estado"] == _INCOMPLETE]
    notes = list(NOTES)
    if missing:
        notes.insert(0, "Hay días incompletos (ver `motivo`): no hay total. No sumar los demás como si fuera todo.")
    if any(d["aparte"] for d in days):
        notes.insert(0, "Hay pagos aparte, fuera de los totales: decir cuántos y por qué.")
    return {
        "consultado_at": now,
        "moneda": "ARS",
        "saldo_disponible": {"estado": "sin dato", "importe": None, "motivo": BALANCE_REASON},
        "hoy": days[0],
        "proximos": days[1:],
        "total_pendiente": _add([d["pendiente"] for d in days]) if not missing else None,
        "dias_incompletos": missing,
        "leido_desde": min((d["leido_at"] for d in days if d["leido_at"]), default=None),
        "avisos": notes,
    }
