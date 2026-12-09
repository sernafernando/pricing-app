"""The Nubimetrics request budget on PostgreSQL (#2522 verify blocker 1): requests racing for the last units can
never take more than the budget, because each takes its unit with one conditional UPDATE on the period's row."""

from __future__ import annotations

import threading
from datetime import datetime, timezone

import pytest
from sqlalchemy.orm import Session

from app.models.configuracion import Configuracion
from app.models.nubimetrics import NubimetricsCupo
from app.services import nubimetrics_estado
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

AHORA = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)
HILOS = 12


@pytest.mark.parametrize("clave", ["nubimetrics_llamadas_por_dia", "nubimetrics_llamadas_por_hora"])
def test_concurrent_requests_never_take_more_than_the_budget(clave):
    with throwaway_schema("nubi_cupo", [Configuracion.__table__, NubimetricsCupo.__table__]) as engine:
        with Session(engine) as db:
            db.add(Configuracion(clave=clave, valor="5", descripcion="test", tipo="string"))
            db.commit()

        largada = threading.Barrier(HILOS)
        tomadas: list[bool] = []

        def pedir() -> None:
            with Session(engine) as db:
                largada.wait()
                try:
                    nubimetrics_estado.reservar(db, AHORA)
                    tomadas.append(True)
                except nubimetrics_estado.SinCupo:
                    tomadas.append(False)

        hilos = [threading.Thread(target=pedir) for _ in range(HILOS)]
        for hilo in hilos:
            hilo.start()
        for hilo in hilos:
            hilo.join()

        assert tomadas.count(True) == 5
        with Session(engine) as db:
            dia, hora = nubimetrics_estado.usadas(db, AHORA)
        assert (dia, hora) == (5, 5)
