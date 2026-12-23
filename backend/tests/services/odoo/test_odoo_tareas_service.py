"""Pure mapping of the tasks proxy (study §8.4): the "mover" sequence math, domains, values and the overdue flag."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.services.odoo import tareas

BA = timezone(timedelta(hours=-3))
AHORA = datetime(2026, 12, 9, 12, tzinfo=timezone.utc)


def test_after_a_neighbour_the_card_takes_its_sequence_plus_one_and_shifts_nothing_without_collision() -> None:
    assert tareas.calcular_orden([(20, 5), (21, 10)], 20) == (6, [])
    assert tareas.calcular_orden([(20, 5)], 20) == (6, [])


def test_a_collision_shifts_every_later_card_keeping_their_order() -> None:
    assert tareas.calcular_orden([(20, 5), (21, 6), (22, 6), (23, 9)], 20) == (6, [([21, 22], 7), ([23], 10)])


def test_a_later_card_tied_with_the_neighbour_still_ends_after_the_moved_card() -> None:
    # 21 shares 20's sequence but sorts after it (by id): it must land after the moved card (6)
    assert tareas.calcular_orden([(20, 5), (21, 5), (22, 8)], 20) == (6, [([21], 7), ([22], 10)])


def test_without_a_neighbour_the_card_goes_below_the_first_or_to_zero_in_an_empty_stage() -> None:
    assert tareas.calcular_orden([(20, 5), (21, 10)], None) == (4, [])
    assert tareas.calcular_orden([], None) == (0, [])


def test_a_neighbour_outside_the_stage_is_refused() -> None:
    try:
        tareas.calcular_orden([(20, 5)], 99)
    except tareas.VecinoAjeno:
        pass
    else:  # pragma: no cover
        raise AssertionError("expected VecinoAjeno")


def test_my_tasks_domain_names_the_customer_only_when_asked() -> None:
    assert tareas.dominio_mias(41, None) == [("user_ids", "in", [41]), ("state", "not in", ["1_done", "1_canceled"])]
    assert tareas.dominio_mias(41, 5)[-1] == ("pricing_cust_id", "=", 5)


def test_values_map_only_the_fields_sent_and_clear_optional_ones_with_false() -> None:
    assert tareas.valores_tarea({"vence": datetime(2026, 12, 2, 10, tzinfo=BA)}, None) == {
        "date_deadline": "2026-12-02 13:00:00"
    }
    assert tareas.valores_tarea(
        {"vence": None, "descripcion": None, "cust_id": None, "ref": None, "prioridad": 0, "etapa_id": 4}, [41]
    ) == {
        "stage_id": 4,
        "date_deadline": False,
        "description": False,
        "pricing_cust_id": False,
        "pricing_ref": False,
        "priority": "0",
        "user_ids": [(6, 0, [41])],
    }


def test_a_task_is_overdue_only_when_past_its_deadline_and_still_open() -> None:
    ayer = AHORA - timedelta(days=1)

    assert tareas.esta_vencida(ayer, "01_in_progress", AHORA) is True
    assert tareas.esta_vencida(ayer, "1_done", AHORA) is False
    assert tareas.esta_vencida(ayer, "1_canceled", AHORA) is False
    assert tareas.esta_vencida(AHORA + timedelta(days=1), "01_in_progress", AHORA) is False
    assert tareas.esta_vencida(None, "01_in_progress", AHORA) is False
