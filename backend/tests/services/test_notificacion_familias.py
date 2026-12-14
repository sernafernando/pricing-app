"""Notification families (study §9.4/§9.5): the Odoo bell notices `agenda.*` form the user-facing family `agenda`
("Tareas y eventos"), never "tecnicas"; `odoo.*` (P2 sync and reconcile) stays technical."""

from __future__ import annotations

import pytest

from app.models.notificacion import Notificacion
from app.services.notificacion_familias import (
    FAMILIAS,
    conteo_por_familia,
    es_de_producto,
    familia_de_tipo,
    filtro_familia,
)

AGENDA = [
    "agenda.tarea_asignada",
    "agenda.tarea_etapa",
    "agenda.tarea_vence",
    "agenda.evento_pronto",
    "agenda.evento_invitacion",
]


@pytest.mark.parametrize("tipo", AGENDA)
def test_agenda_notices_are_the_user_facing_agenda_family(tipo: str) -> None:
    assert familia_de_tipo(tipo) == "agenda"
    assert es_de_producto(tipo) is False


def test_agenda_is_a_family_and_is_counted() -> None:
    assert "agenda" in FAMILIAS
    assert conteo_por_familia({"agenda.tarea_vence": 2, "agenda.evento_pronto": 1, "markup_bajo": 4}) == {
        "compras": 0,
        "markup": 4,
        "tecnicas": 0,
        "otras": 0,
        "agenda": 3,
    }


def test_previous_families_are_unchanged() -> None:
    assert familia_de_tipo("compras.faltantes") == "compras"
    assert familia_de_tipo("markup_bajo") == "markup"
    assert familia_de_tipo("tickets.vikunja_sync_error") == "tecnicas"
    assert familia_de_tipo("item_sin_mla") == "otras"


def test_the_agenda_filter_selects_only_agenda_rows_and_otras_excludes_them(db, active_user) -> None:
    for tipo in ["agenda.tarea_asignada", "item_sin_mla", "ml_bot.llm_failover", "agendado_x"]:
        db.add(Notificacion(user_id=active_user.id, tipo=tipo, mensaje="m"))
    db.flush()

    def tipos(familia: str) -> set[str]:
        return {n.tipo for n in db.query(Notificacion).filter(filtro_familia(familia)).all()}

    assert tipos("agenda") == {"agenda.tarea_asignada"}
    assert tipos("otras") == {"item_sin_mla", "agendado_x"}
    assert tipos("tecnicas") == {"ml_bot.llm_failover"}
