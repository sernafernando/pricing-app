"""AFIP corrector on use (afip-corrector-pricing): when a customer is used, Pricing checks its IVA condition against
ARCA and corrects its OWN customer data (`odoo_clientes.condicion_fiscal`), with one historial row per correction.

Owner (22/12): "por ahora corrige solo en pricing" -> GBP (`tb_customer`) is never written.
Guards kept from earlier decisions:
- a DNI customer is Consumidor Final and ARCA's Constancia is never asked (cargador-dni);
- a stored Consumidor Final is never changed (CF is always a valid choice for any buyer, cargador-dni rule 3);
- an empty Constancia, an error or no answer is UNKNOWN, never a reason to correct (afip-monotributo-gap.md §4-5).

Every name and document here is invented.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.models.cliente_condicion_iva_historial import ClienteCondicionIvaHistorial
from app.models.odoo_cliente import OdooCliente
from app.models.tb_customer import TBCustomer
from app.models.tb_fiscal_class import TBFiscalClass
from app.models.tn_order import TnOrder
from app.services import clientes_condicion_iva as corrector
from app.services.afip_service import AfipServiceError

CUIT = "20999999999"
CUIT_2 = "27888888883"
AHORA = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)

RI = {
    "estadoClave": "ACTIVO",
    "impuesto": [{"idImpuesto": 30, "estado": "AC"}],
    "constancia": {"regimenGeneral": True, "monotributo": False, "errores": []},
}
EXENTO = {
    "estadoClave": "ACTIVO",
    "impuesto": [{"idImpuesto": 32, "estado": "AC"}],
    "constancia": {"regimenGeneral": True, "monotributo": False, "errores": []},
}
MONOTRIBUTO = {
    "estadoClave": "ACTIVO",
    "impuesto": [{"idImpuesto": 20, "estado": "AC"}],
    "constancia": {"regimenGeneral": False, "monotributo": True, "errores": []},
}
# Active clave, no regimes, no error: ARCA's "Consumidor Final (ARCA: sin impuestos activos)" = unknown here.
VACIA = {
    "estadoClave": "ACTIVO",
    "impuesto": [],
    "constancia": {"regimenGeneral": False, "monotributo": False, "errores": []},
}
CON_ERROR = {"constanciaError": "timeout inventado"}


class FakeAfip:
    """Stands in for `AfipService`: answers `get_persona` from a dict and records every CUIT asked."""

    def __init__(self, respuestas: dict[str, Any]) -> None:
        self.respuestas = respuestas
        self.consultados: list[str] = []

    async def get_persona(self, cuit: str) -> tuple[dict[str, Any], str]:
        self.consultados.append(cuit)
        respuesta = self.respuestas[cuit]
        if isinstance(respuesta, Exception):
            raise respuesta
        return respuesta, "ws_sr_constancia_inscripcion"


@pytest.fixture()
def clases(db) -> None:
    db.add_all(
        [
            TBFiscalClass(fc_id=1, fc_desc="IVA Responsable Inscripto"),
            TBFiscalClass(fc_id=2, fc_desc="Consumidor Final"),
            TBFiscalClass(fc_id=3, fc_desc="Responsable Monotributo"),
            TBFiscalClass(fc_id=4, fc_desc="IVA Sujeto Exento"),
        ]
    )
    db.flush()


def _cliente(
    db,
    cust_id: int = 427_001,
    *,
    documento: str = CUIT,
    tipo: str = "CUIT",
    condicion: str | None = "Responsable Monotributo",
    verificada_el: datetime | None = None,
) -> OdooCliente:
    fila = OdooCliente.desde_gbp(
        cust_id,
        nombre="Cliente Inventado",
        documento_tipo=tipo,
        documento=documento,
        origen="alta",
        condicion_fiscal=condicion,
        condicion_iva_verificada_el=verificada_el,
    )
    db.add(fila)
    db.flush()
    return fila


def _historial(db) -> list[ClienteCondicionIvaHistorial]:
    return db.query(ClienteCondicionIvaHistorial).order_by(ClienteCondicionIvaHistorial.id).all()


def _verificar(db, fila: OdooCliente, afip: FakeAfip) -> str:
    return asyncio.run(corrector.verificar_al_usar(db, fila, fuente=corrector.FUENTE_TN_PEDIDO, afip=afip, now=AHORA))


def test_a_mismatch_with_a_positive_arca_registration_is_corrected_in_pricing_with_a_historial_row(db, clases) -> None:
    fila = _cliente(db, condicion="Responsable Monotributo")
    afip = FakeAfip({CUIT: RI})

    resultado = _verificar(db, fila, afip)

    assert resultado == corrector.CORREGIDA
    assert fila.condicion_fiscal == "IVA Responsable Inscripto"
    assert corrector.como_utc(fila.condicion_iva_verificada_el) == AHORA
    [fila_historial] = _historial(db)
    assert fila_historial.pricing_cust_id == 427_001
    assert fila_historial.valor_anterior == "Responsable Monotributo"
    assert fila_historial.valor_nuevo == "IVA Responsable Inscripto"
    assert fila_historial.condicion_arca == "Responsable Inscripto"
    assert fila_historial.fuente == corrector.FUENTE_TN_PEDIDO


def test_gbp_is_never_written(db, clases) -> None:
    db.add(TBCustomer(comp_id=1, cust_id=427_001, cust_name="Cliente Inventado", fc_id=3, cust_taxnumber=CUIT))
    fila = _cliente(db)

    _verificar(db, fila, FakeAfip({CUIT: RI}))
    db.expire_all()

    assert db.get(TBCustomer, (1, 427_001)).fc_id == 3


def test_an_empty_stored_condition_is_filled_from_a_positive_registration(db, clases) -> None:
    fila = _cliente(db, condicion=None)

    assert _verificar(db, fila, FakeAfip({CUIT: EXENTO})) == corrector.CORREGIDA

    assert fila.condicion_fiscal == "IVA Sujeto Exento"
    assert [(h.valor_anterior, h.valor_nuevo) for h in _historial(db)] == [(None, "IVA Sujeto Exento")]


def test_a_matching_condition_is_left_alone_and_stamped(db, clases) -> None:
    fila = _cliente(db, condicion="Responsable Monotributo")

    assert _verificar(db, fila, FakeAfip({CUIT: MONOTRIBUTO})) == corrector.COINCIDE

    assert fila.condicion_fiscal == "Responsable Monotributo"
    assert corrector.como_utc(fila.condicion_iva_verificada_el) == AHORA
    assert _historial(db) == []


@pytest.mark.parametrize("persona", [VACIA, CON_ERROR], ids=["empty-constancia", "constancia-error"])
def test_an_unknown_arca_answer_never_corrects(db, clases, persona: dict[str, Any]) -> None:
    """An empty Constancia is ARCA's 'Consumidor Final (sin impuestos activos)', which the 429544 case proved
    unsafe: it is unknown, never a reason to move a monotributista to Consumidor Final."""
    fila = _cliente(db, condicion="Responsable Monotributo")

    assert _verificar(db, fila, FakeAfip({CUIT: persona})) == corrector.SIN_DATO_ARCA

    assert fila.condicion_fiscal == "Responsable Monotributo"
    assert _historial(db) == []


def test_arca_failing_changes_nothing_and_retries_next_use(db, clases) -> None:
    fila = _cliente(db)
    afip = FakeAfip({CUIT: AfipServiceError("ARCA caída (inventado)")})

    assert _verificar(db, fila, afip) == corrector.ERROR_ARCA

    assert fila.condicion_fiscal == "Responsable Monotributo"
    assert fila.condicion_iva_verificada_el is None
    assert _historial(db) == []


def test_a_stored_consumidor_final_is_never_changed_and_arca_is_not_asked(db, clases) -> None:
    fila = _cliente(db, condicion="Consumidor Final")
    afip = FakeAfip({CUIT: RI})

    assert _verificar(db, fila, afip) == corrector.CF_GUARDADO

    assert afip.consultados == []
    assert fila.condicion_fiscal == "Consumidor Final"
    assert _historial(db) == []


def test_a_dni_customer_never_asks_arca(db, clases) -> None:
    fila = _cliente(db, documento="12345678", tipo="DNI", condicion="Responsable Monotributo")
    afip = FakeAfip({})

    assert _verificar(db, fila, afip) == corrector.DNI

    assert afip.consultados == []
    assert fila.condicion_fiscal == "Responsable Monotributo"


def test_a_customer_checked_within_30_days_is_not_asked_again(db, clases) -> None:
    reciente = _cliente(db, 427_001, verificada_el=AHORA - timedelta(days=10))
    vencido = _cliente(db, 427_002, documento=CUIT_2, verificada_el=AHORA - timedelta(days=31))
    afip = FakeAfip({CUIT: RI, CUIT_2: RI})

    assert _verificar(db, reciente, afip) == corrector.RECIENTE
    assert _verificar(db, vencido, afip) == corrector.CORREGIDA

    assert afip.consultados == [CUIT_2]
    assert reciente.condicion_fiscal == "Responsable Monotributo"


class _Sesiones:
    """Hands the test session out as the corrector's session factory and counts how many are open."""

    def __init__(self, db) -> None:
        self.db = db
        self.abiertas = 0

    @contextmanager
    def __call__(self) -> Iterator:
        self.abiertas += 1
        try:
            yield self.db
        finally:
            self.abiertas -= 1


def _sesiones(db) -> _Sesiones:
    return _Sesiones(db)


def _orden(db, tn_order_id: int, cliente_id: int | None, matched_at: datetime | None) -> None:
    db.add(
        TnOrder(
            tn_order_id=tn_order_id,
            tn_updated_at=AHORA,
            raw={},
            cliente_id=cliente_id,
            cliente_matched_at=matched_at,
        )
    )
    db.flush()


def test_customers_of_tn_orders_linked_in_the_last_day_are_checked_bounded(db, clases) -> None:
    usado = _cliente(db, 427_001)
    otro = _cliente(db, 427_002, documento=CUIT_2)
    _cliente(db, 427_003, documento="12345678", tipo="DNI")
    _orden(db, 1, 427_001, AHORA - timedelta(hours=1))
    _orden(db, 2, 427_001, AHORA - timedelta(hours=2))  # same customer twice: asked once
    _orden(db, 3, 427_002, AHORA - timedelta(days=3))  # linked too long ago: not a use of this run
    _orden(db, 4, 427_003, AHORA - timedelta(hours=1))  # DNI customer: never asked
    _orden(db, 5, 999_999, AHORA - timedelta(hours=1))  # customer without a Pricing row: skipped
    afip = FakeAfip({CUIT: RI, CUIT_2: RI})

    contadores = asyncio.run(corrector.verificar_clientes_tn(_sesiones(db), afip=afip, now=AHORA, limite=10))

    assert afip.consultados == [CUIT]
    assert contadores[corrector.CORREGIDA] == 1
    assert usado.condicion_fiscal == "IVA Responsable Inscripto"
    assert otro.condicion_fiscal == "Responsable Monotributo"


def test_the_tn_batch_respects_its_limit(db, clases) -> None:
    _cliente(db, 427_001)
    _cliente(db, 427_002, documento=CUIT_2)
    _orden(db, 1, 427_001, AHORA - timedelta(hours=1))
    _orden(db, 2, 427_002, AHORA - timedelta(hours=1))
    afip = FakeAfip({CUIT: RI, CUIT_2: RI})

    asyncio.run(corrector.verificar_clientes_tn(_sesiones(db), afip=afip, now=AHORA, limite=1))

    assert afip.consultados == [CUIT]


def test_a_cuit_customer_with_an_invalid_check_digit_is_stamped_and_never_asked(db, clases) -> None:
    """Otherwise it would come back into every run of the day and fill the batch (GGA review)."""
    fila = _cliente(db, documento="20999999990", condicion="Responsable Monotributo")
    afip = FakeAfip({})

    assert _verificar(db, fila, afip) == corrector.CUIT_INVALIDO

    assert afip.consultados == []
    assert corrector.como_utc(fila.condicion_iva_verificada_el) == AHORA
    assert fila.condicion_fiscal == "Responsable Monotributo"


def test_no_session_is_open_while_arca_answers(db, clases) -> None:
    """The batch reads, closes its session, asks ARCA, then writes in a new one: no connection sits idle in a
    transaction waiting on ARCA (pool exhaustion incidents)."""
    _cliente(db, 427_001)
    _orden(db, 1, 427_001, AHORA - timedelta(hours=1))
    sesiones = _sesiones(db)
    abiertas_al_consultar: list[int] = []

    class Espia(FakeAfip):
        async def get_persona(self, cuit: str) -> tuple[dict[str, Any], str]:
            abiertas_al_consultar.append(sesiones.abiertas)
            return await super().get_persona(cuit)

    contadores = asyncio.run(corrector.verificar_clientes_tn(sesiones, afip=Espia({CUIT: RI}), now=AHORA))

    assert abiertas_al_consultar == [0]
    assert contadores[corrector.CORREGIDA] == 1


def test_the_tn_batch_stops_asking_when_arca_fails(db, clases) -> None:
    _cliente(db, 427_001)
    _cliente(db, 427_002, documento=CUIT_2)
    _orden(db, 1, 427_001, AHORA - timedelta(hours=1))
    _orden(db, 2, 427_002, AHORA - timedelta(hours=2))
    afip = FakeAfip({CUIT: AfipServiceError("ARCA caída (inventado)"), CUIT_2: RI})

    contadores = asyncio.run(corrector.verificar_clientes_tn(_sesiones(db), afip=afip, now=AHORA))

    assert afip.consultados == [CUIT]
    assert contadores[corrector.ERROR_ARCA] == 1
    assert contadores[corrector.CORREGIDA] == 0


def test_a_consumidor_final_set_while_arca_answered_wins(db, clases) -> None:
    """The guard is checked again on the fresh row before writing (GGA review): CF is always valid."""
    fila = _cliente(db, condicion="Responsable Monotributo")
    respuesta = corrector.Respuesta(corrector.Candidato.de(fila), persona=RI)
    fila.condicion_fiscal = "Consumidor Final"  # changed by someone after the candidate was read

    resultado = corrector.aplicar(db, fila, respuesta, fuente=corrector.FUENTE_TN_PEDIDO, now=AHORA)

    assert resultado == corrector.CF_GUARDADO
    assert fila.condicion_fiscal == "Consumidor Final"
    assert _historial(db) == []
