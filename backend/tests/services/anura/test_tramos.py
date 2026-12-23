"""One real call = one row (owner 23/12). The legs follow the patterns gbs measured on 90 days of our table: an internal
call is 2 records and a customer's call passed on by the Preatendedor 3. Ids, seconds and durations are those of the
two examples gbs read side by side; the numbers are invented."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from time import process_time

import pytest

from app.services.anura.tramos import Tramo, unir

BASE = datetime(2026, 12, 22, 20, 29, 0, tzinfo=UTC)
PREAT, RECEPCION, DEPOSITO, VENTAS, SOPORTE, BUZON = 1, 2, 3, 4, 5, 6
TIPOS = {PREAT: "preatendedor", VENTAS: "grupo", BUZON: "voicemail"}
UNO, DOS = "1123456789", "1198765432"


def leg(ident: int, segundo: float, sentido: str, cuenta: int, duracion: int, numero: str | None = None) -> Tramo:
    return Tramo(
        ident,
        BASE + timedelta(seconds=segundo),
        sentido == "IN",
        numero,
        duracion,
        cuenta,
        TIPOS.get(cuenta, "usuario"),
    )


def grupos(*legs: Tramo) -> set[frozenset[int]]:
    uniones = unir(legs)
    ids = [t.anura_id for u in uniones for t in u.tramos]
    assert sorted(ids) == sorted(t.anura_id for t in legs)  # every leg is in exactly one call: none lost or repeated
    return {frozenset(t.anura_id for t in u.tramos) for u in uniones}


def sueltas(*legs: Tramo) -> set[int]:
    return {t.anura_id for u in unir(legs) if u.suelta for t in u.tramos}


def transferencia(base: int, segundo: float, numero: str | None, *, menu: int = 15, hablado: int = 211) -> list[Tramo]:
    return [
        leg(base, segundo, "IN", PREAT, menu, numero),
        leg(base + 1, segundo + menu, "OUT", PREAT, hablado),
        leg(base + 2, segundo + menu + 1, "IN", VENTAS, hablado, numero),
    ]


def test_an_internal_call_is_one_from_the_caller_to_the_called() -> None:
    [u] = unir([leg(63224, 0, "IN", DEPOSITO, 262), leg(63225, 0, "OUT", RECEPCION, 262)])
    assert u.interna and not u.suelta
    assert (u.salida.cuenta_id, u.destino.cuenta_id) == (RECEPCION, DEPOSITO)


@pytest.mark.parametrize("numero", [UNO, None], ids=["number", "withheld"])
def test_a_call_the_preatendedor_passes_on_is_one(numero: str | None) -> None:
    [u] = unir(transferencia(100, 3, numero))
    assert not u.suelta and not u.interna
    assert [t.anura_id for t in u.tramos] == [100, 101, 102]


@pytest.mark.parametrize(
    "tramo",
    [
        leg(1, 0, "IN", PREAT, 17, UNO),
        leg(1, 0, "IN", PREAT, 17),
        leg(1, 0, "OUT", RECEPCION, 40, UNO),
        leg(1, 0, "IN", SOPORTE, 60, UNO),
    ],
    ids=["menu only", "withheld, menu only", "outgoing", "straight to the interno"],
)
def test_a_call_of_one_record_stays_as_it_is(tramo: Tramo) -> None:
    [u] = unir([tramo])
    assert u.tramos == (tramo,) and not u.suelta and not u.interna


def test_two_calls_at_once_through_the_preatendedor_are_told_apart() -> None:
    """Both menus end within 5 s: the closest fit and the number tell whose legs are whose."""
    a, b = transferencia(100, 0, UNO, menu=15, hablado=211), transferencia(200, 2, DOS, menu=16, hablado=90)
    assert grupos(*a, *b) == {frozenset({100, 101, 102}), frozenset({200, 201, 202})}
    assert sueltas(*a, *b) == set()


def test_two_internal_calls_at_once_are_told_apart_by_their_duration() -> None:
    legs = [
        leg(1, 0, "OUT", RECEPCION, 60),
        leg(2, 0, "IN", DEPOSITO, 60),
        leg(3, 1, "OUT", SOPORTE, 95),
        leg(4, 1, "IN", 7, 95),
    ]
    assert grupos(*legs) == {frozenset({1, 2}), frozenset({3, 4})}


def test_an_internal_call_at_the_same_time_as_a_withheld_transfer() -> None:
    """The three destinations have no number: only the second and the duration say which is which."""
    legs = [
        *transferencia(100, 0, None, menu=15, hablado=211),
        leg(1, 15, "OUT", RECEPCION, 40),
        leg(2, 15, "IN", 7, 40),
    ]
    assert grupos(*legs) == {frozenset({100, 101, 102}), frozenset({1, 2})}


def test_two_identical_internal_calls_are_never_guessed() -> None:
    legs = [leg(i, 0, s, c, 60) for i, s, c in ((1, "OUT", 2), (2, "IN", 3), (3, "OUT", 5), (4, "IN", 7))]
    assert grupos(*legs) == {frozenset({i}) for i in (1, 2, 3, 4)}
    assert sueltas(*legs) == {1, 2, 3, 4}


def test_two_identical_transfers_still_join_by_their_number() -> None:
    """The Preatendedor's own two legs are interchangeable: they stay apart, marked; the two calls do not."""
    a, b = transferencia(100, 0, UNO), transferencia(200, 0, DOS)
    assert grupos(*a, *b) == {frozenset({100, 102}), frozenset({200, 202}), frozenset({101}), frozenset({201})}
    assert sueltas(*a, *b) == {101, 201}


def test_a_transfer_without_its_destination_keeps_the_entry_s_number() -> None:
    entrada, salida, _ = transferencia(100, 0, UNO)
    assert grupos(entrada, salida) == {frozenset({100, 101})}


@pytest.mark.parametrize(
    "legs",
    [
        [leg(1, 0, "OUT", RECEPCION, 60)],  # the 17 outgoing without a twin
        [leg(1, 0, "OUT", RECEPCION, 60), leg(2, 0, "IN", DEPOSITO, 64)],  # another duration
        [leg(1, 0, "OUT", RECEPCION, 60), leg(2, 6, "IN", DEPOSITO, 60)],  # too far apart
        [leg(1, 0, "OUT", RECEPCION, 60), leg(2, 0, "IN", RECEPCION, 60)],  # nobody calls their own interno
        [leg(1, 0, "OUT", PREAT, 60)],  # a transfer whose entry is not there
    ],
    ids=["alone", "duration", "apart", "same interno", "no entry"],
)
def test_a_leg_without_its_other_half_stays_visible_and_marked(legs: list[Tramo]) -> None:
    assert grupos(*legs) == {frozenset({t.anura_id}) for t in legs}
    assert sueltas(*legs) == {t.anura_id for t in legs}


def test_a_small_difference_still_joins_when_nothing_else_fits() -> None:
    assert grupos(leg(1, 0, "OUT", RECEPCION, 60), leg(2, 4, "IN", DEPOSITO, 57)) == {frozenset({1, 2})}


def test_the_same_customer_calling_twice_is_two_calls() -> None:
    a, b = transferencia(100, 0, UNO), transferencia(200, 600, UNO)
    assert grupos(*a, *b) == {frozenset({100, 101, 102}), frozenset({200, 201, 202})}


def test_an_ambiguous_call_never_splits_another_one() -> None:
    """A missed transfer is one call whatever else happened in the period."""
    perdida = [leg(1, 0, "IN", PREAT, 15, UNO), leg(2, 15, "OUT", PREAT, 0)]
    ambigua = [
        leg(10, 1800, "IN", PREAT, 10, DOS),
        leg(11, 1800, "IN", PREAT, 10, DOS),
        leg(12, 1810, "IN", VENTAS, 30, DOS),
    ]
    assert frozenset({1, 2}) in grupos(*perdida, *ambigua)
    assert sueltas(*perdida, *ambigua) == {10, 11, 12}


def test_a_transfer_with_a_doubtful_destination_next_to_it_is_marked_too() -> None:
    """The destination rang with the transfer but its duration does not fit: both rows say they are not certain."""
    legs = [leg(1, 0, "IN", PREAT, 15), leg(2, 15, "OUT", PREAT, 100), leg(3, 15, "IN", VENTAS, 96)]
    assert grupos(*legs) == {frozenset({1, 2}), frozenset({3})}
    assert sueltas(*legs) == {1, 2, 3}


def test_the_whole_history_joins_in_bounded_time() -> None:
    """50,000 legs, more than Anura's full history (46,000): joining is not quadratic. It takes well under a second;
    the limit only leaves room for a busy CI machine (the quadratic version needed about 40 s)."""
    legs: list[Tramo] = []
    llamadas = 0
    while len(legs) < 50_000:
        n, segundo = len(legs), llamadas * 300.0
        clase = llamadas % 4
        if clase == 0:
            legs += transferencia(n, segundo, UNO if llamadas % 8 else None, hablado=60 + llamadas % 200)
        elif clase == 1:
            legs += [leg(n, segundo, "OUT", RECEPCION, 50), leg(n + 1, segundo, "IN", DEPOSITO, 50)]
        elif clase == 2:
            legs.append(leg(n, segundo, "OUT", RECEPCION, 90, DOS))
        else:
            legs.append(leg(n, segundo, "IN", PREAT, 12, DOS))
        llamadas += 1

    desde = process_time()
    uniones = unir(legs)
    assert process_time() - desde < 5

    assert len(uniones) == llamadas and not any(u.suelta for u in uniones)
