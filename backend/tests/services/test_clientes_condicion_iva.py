"""AFIP corrector on use (afip-corrector-pricing): when a customer is used, Pricing checks its IVA condition against
ARCA and corrects it in Pricing, with one historial row per correction.

Owner (22/12): "por ahora corrige solo en pricing" -> GBP is never written; and "si el cliente ya está cargado se
corrige antes de pasar el pedido. Tenemos todos los clientes copiados de gbp a pricing" -> a customer that only exists
in the GBP mirror (`tb_customer`, overwritten by every sync) is corrected too; the value lives in
`cliente_condicion_iva`, and in `odoo_clientes.condicion_fiscal` when Pricing has its own record.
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

from app.models.cliente_condicion_iva import ClienteCondicionIva, ClienteCondicionIvaHistorial
from app.models.odoo_cliente import OdooCliente
from app.models.tb_customer import TBCustomer
from app.models.tb_fiscal_class import TBFiscalClass
from app.models.tn_order import TnOrder
from app.services import clientes_condicion_iva as corrector
from app.services.afip_service import canonical_condicion_iva
from app.services.afip_service import AfipService, AfipServiceError, _parse_persona

CUIT = "20999999999"
CUIT_2 = "27888888883"
CUIT_3 = "27777777772"
AHORA = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
FC = {"RI": 1, "CF": 2, "MONO": 3, "EXENTO": 4}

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
            TBFiscalClass(fc_id=FC["RI"], fc_desc="IVA Responsable Inscripto"),
            TBFiscalClass(fc_id=FC["CF"], fc_desc="Consumidor Final"),
            TBFiscalClass(fc_id=FC["MONO"], fc_desc="Responsable Monotributo"),
            TBFiscalClass(fc_id=FC["EXENTO"], fc_desc="IVA Sujeto Exento"),
        ]
    )
    db.flush()


def _espejo(db, cust_id: int = 427_001, *, documento: str = CUIT, tnt_id: int = 1, fc: str = "MONO") -> None:
    """A customer as the GBP mirror holds it (every GBP customer is here)."""
    db.add(
        TBCustomer(
            comp_id=1,
            cust_id=cust_id,
            cust_name="Cliente Inventado",
            cust_taxnumber=documento,
            tnt_id=tnt_id,
            fc_id=FC[fc],
        )
    )
    db.flush()


def _propio(
    db,
    cust_id: int = 427_001,
    *,
    documento: str = CUIT,
    tipo: str = "CUIT",
    condicion: str | None = "Responsable Monotributo",
    en_gbp: bool = True,
) -> OdooCliente:
    """A customer with Pricing's own record (created from the loader); its GBP mirror row is there too, unless
    `en_gbp` is False: the mirror has not read it yet."""
    if en_gbp:
        _espejo(db, cust_id, documento=documento, tnt_id=5 if tipo == "DNI" else 1)
    fila = OdooCliente.desde_gbp(
        cust_id,
        nombre="Cliente Inventado",
        documento_tipo=tipo,
        documento=documento,
        origen="alta",
        condicion_fiscal=condicion,
    )
    db.add(fila)
    db.flush()
    return fila


def _verificada(db, cust_id: int, cuando: datetime) -> None:
    db.add(ClienteCondicionIva(cust_id=cust_id, verificada_el=cuando))
    db.flush()


def _estado(db, cust_id: int = 427_001) -> ClienteCondicionIva | None:
    return db.get(ClienteCondicionIva, cust_id)


def _historial(db) -> list[ClienteCondicionIvaHistorial]:
    return db.query(ClienteCondicionIvaHistorial).order_by(ClienteCondicionIvaHistorial.id).all()


def _verificar(db, afip: FakeAfip, cust_id: int = 427_001) -> str:
    return asyncio.run(
        corrector.verificar_al_usar(db, cust_id, fuente=corrector.FUENTE_TN_PEDIDO, afip=afip, now=AHORA)
    )


def test_a_customer_only_in_the_gbp_mirror_is_corrected_in_pricing_and_gbp_is_never_written(db, clases) -> None:
    _espejo(db, fc="MONO")

    resultado = _verificar(db, FakeAfip({CUIT: RI}))
    db.expire_all()

    assert resultado == corrector.CORREGIDA
    estado = _estado(db)
    assert (estado.condicion_fiscal, estado.fc_id) == ("IVA Responsable Inscripto", FC["RI"])
    assert corrector.como_utc(estado.verificada_el) == AHORA
    assert db.get(TBCustomer, (1, 427_001)).fc_id == FC["MONO"]
    assert db.get(OdooCliente, 427_001) is None  # no Pricing record created (it would be pushed to Odoo)
    assert corrector.condicion_iva_efectiva(db, [427_001]) == {427_001: "IVA Responsable Inscripto"}
    [fila] = _historial(db)
    assert (fila.cust_id, fila.valor_anterior, fila.valor_nuevo) == (
        427_001,
        "Responsable Monotributo",
        "IVA Responsable Inscripto",
    )
    assert (fila.condicion_arca, fila.fuente) == ("Responsable Inscripto", corrector.FUENTE_TN_PEDIDO)


def test_a_customer_with_its_pricing_record_is_corrected_there_too(db, clases) -> None:
    fila = _propio(db, condicion="Responsable Monotributo")

    assert _verificar(db, FakeAfip({CUIT: RI})) == corrector.CORREGIDA

    assert fila.condicion_fiscal == "IVA Responsable Inscripto"
    assert _estado(db).condicion_fiscal == "IVA Responsable Inscripto"
    assert db.get(TBCustomer, (1, 427_001)).fc_id == FC["MONO"]
    assert len(_historial(db)) == 1


def test_an_empty_condition_is_filled_from_a_positive_registration(db, clases) -> None:
    fila = _propio(db, condicion=None, en_gbp=False)

    assert _verificar(db, FakeAfip({CUIT: EXENTO})) == corrector.CORREGIDA

    assert fila.condicion_fiscal == "IVA Sujeto Exento"
    assert [(h.valor_anterior, h.valor_nuevo) for h in _historial(db)] == [(None, "IVA Sujeto Exento")]


def test_a_matching_condition_is_left_alone_and_stamped(db, clases) -> None:
    _espejo(db, fc="MONO")

    assert _verificar(db, FakeAfip({CUIT: MONOTRIBUTO})) == corrector.COINCIDE

    estado = _estado(db)
    assert estado.condicion_fiscal is None
    assert corrector.como_utc(estado.verificada_el) == AHORA
    assert _historial(db) == []


def test_an_empty_constancia_never_corrects(db, clases) -> None:
    """An empty Constancia is ARCA's 'Consumidor Final (sin impuestos activos)', which the 429544 case proved
    unsafe: it is unknown, never a reason to move a monotributista to Consumidor Final."""
    _espejo(db, fc="MONO")

    assert _verificar(db, FakeAfip({CUIT: VACIA})) == corrector.SIN_DATO_ARCA

    assert _estado(db).condicion_fiscal is None
    assert corrector.condicion_iva_efectiva(db, [427_001]) == {427_001: "Responsable Monotributo"}
    assert _historial(db) == []


def test_a_failed_constancia_call_is_no_answer_and_retries_next_use(db, clases) -> None:
    """`get_persona` hands back A13 with `constanciaError` when the Constancia call failed: ARCA did not answer, so
    the customer is not stamped and counts toward the batch's consecutive failures (GGA review)."""
    _espejo(db, fc="MONO")

    assert _verificar(db, FakeAfip({CUIT: CON_ERROR})) == corrector.ERROR_ARCA

    assert _estado(db) is None
    assert _historial(db) == []


def test_a_constancia_outage_stops_the_tn_batch(db, clases) -> None:
    cuits = [CUIT, CUIT_2, CUIT_3, "20111111112"]
    for i, cuit in enumerate(cuits):
        _espejo(db, 427_001 + i, documento=cuit)
        _orden(db, i + 1, 427_001 + i, AHORA - timedelta(hours=i + 1))
    afip = FakeAfip({cuit: CON_ERROR for cuit in cuits})

    contadores = asyncio.run(corrector.verificar_clientes_tn(_Sesiones(db), afip=afip, now=AHORA))

    assert afip.consultados == cuits[: corrector.FALLOS_PARA_CORTAR]
    assert contadores[corrector.ERROR_ARCA] == corrector.FALLOS_PARA_CORTAR
    assert contadores[corrector.SIN_DATO_ARCA] == 0


def test_arca_failing_changes_nothing_and_retries_next_use(db, clases) -> None:
    _espejo(db)

    assert _verificar(db, FakeAfip({CUIT: AfipServiceError("ARCA caída (inventado)")})) == corrector.ERROR_ARCA

    assert _estado(db) is None
    assert _historial(db) == []


def test_a_stored_consumidor_final_is_never_changed_and_arca_is_not_asked(db, clases) -> None:
    _espejo(db, fc="CF")
    afip = FakeAfip({CUIT: RI})

    assert _verificar(db, afip) == corrector.CF_GUARDADO

    assert afip.consultados == []
    assert corrector.condicion_iva_efectiva(db, [427_001]) == {427_001: "Consumidor Final"}
    assert _historial(db) == []


@pytest.mark.parametrize("como", ["mirror", "pricing"])
def test_a_dni_customer_never_asks_arca(db, clases, como: str) -> None:
    if como == "mirror":
        _espejo(db, documento="12345678", tnt_id=5, fc="MONO")
    else:
        _propio(db, documento="12345678", tipo="DNI")
    afip = FakeAfip({})

    assert _verificar(db, afip) == corrector.DNI

    assert afip.consultados == []
    assert _historial(db) == []


def test_a_cuit_customer_with_an_invalid_check_digit_is_stamped_and_never_asked(db, clases) -> None:
    """Otherwise it would come back into every run of the day and fill the batch (GGA review)."""
    _espejo(db, documento="20-99999999-0")
    afip = FakeAfip({})

    assert _verificar(db, afip) == corrector.CUIT_INVALIDO

    assert afip.consultados == []
    assert corrector.como_utc(_estado(db).verificada_el) == AHORA


def test_a_customer_checked_within_30_days_is_not_asked_again(db, clases) -> None:
    _espejo(db, 427_001)
    _espejo(db, 427_002, documento=CUIT_2)
    _verificada(db, 427_001, AHORA - timedelta(days=10))
    _verificada(db, 427_002, AHORA - timedelta(days=31))
    afip = FakeAfip({CUIT: RI, CUIT_2: RI})

    assert _verificar(db, afip, 427_001) == corrector.RECIENTE
    assert _verificar(db, afip, 427_002) == corrector.CORREGIDA

    assert afip.consultados == [CUIT_2]


def test_an_unknown_customer_is_skipped(db, clases) -> None:
    afip = FakeAfip({})

    assert _verificar(db, afip, 999_999) == corrector.SIN_CLIENTE

    assert afip.consultados == []


def test_a_consumidor_final_set_while_arca_answered_wins(db, clases) -> None:
    """The guard is checked again on the fresh customer before writing (GGA review): CF is always valid."""
    fila = _propio(db, condicion="Responsable Monotributo")
    respuesta = corrector.Respuesta(corrector.candidatos(db, [427_001])[427_001], persona=RI)
    # Changed by someone in GBP after the candidate was read.
    db.query(TBCustomer).update({"fc_id": FC["CF"]})
    db.flush()

    resultado = corrector.aplicar(db, respuesta, fuente=corrector.FUENTE_TN_PEDIDO, now=AHORA)

    assert resultado == corrector.CF_GUARDADO
    assert fila.condicion_fiscal == "Responsable Monotributo"
    assert corrector.condicion_iva_efectiva(db, [427_001]) == {427_001: "Consumidor Final"}
    assert _historial(db) == []


def test_what_gbp_has_now_wins_over_our_copy(db, clases) -> None:
    """Our record was copied from GBP and people still edit customers there (owner, 23/12)."""
    _propio(db, condicion="Consumidor Final", documento="12345678", tipo="DNI")
    assert corrector.condicion_iva_efectiva(db, [427_001]) == {427_001: "Responsable Monotributo"}

    db.query(TBCustomer).update({"fc_id": FC["RI"], "cust_taxnumber": CUIT, "tnt_id": 1})
    candidato = corrector.candidatos(db, [427_001])[427_001]
    assert canonical_condicion_iva(candidato.condicion_fiscal) == canonical_condicion_iva("Responsable Inscripto")
    assert (candidato.documento_tipo, candidato.documento) == ("CUIT", CUIT)


def test_our_copy_fills_what_the_mirror_does_not_have(db, clases) -> None:
    _propio(db, condicion="Responsable Monotributo", en_gbp=False)
    candidato = corrector.candidatos(db, [427_001])[427_001]
    assert (candidato.documento, candidato.condicion_fiscal) == (CUIT, "Responsable Monotributo")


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


def test_customers_of_tn_orders_linked_in_the_last_day_are_checked(db, clases) -> None:
    _espejo(db, 427_001)  # GBP mirror only
    _propio(db, 427_002, documento=CUIT_2)  # Pricing record
    _espejo(db, 427_003, documento="12345678", tnt_id=5)  # DNI
    _espejo(db, 427_004, documento=CUIT_3)
    _orden(db, 1, 427_001, AHORA - timedelta(hours=1))
    _orden(db, 2, 427_001, AHORA - timedelta(hours=2))  # same customer twice: asked once
    _orden(db, 3, 427_002, AHORA - timedelta(hours=3))
    _orden(db, 4, 427_003, AHORA - timedelta(hours=1))  # DNI: never asked
    _orden(db, 5, 427_004, AHORA - timedelta(days=3))  # linked too long ago: not a use of this run
    _orden(db, 6, 999_999, AHORA - timedelta(hours=1))  # customer Pricing does not hold: skipped
    afip = FakeAfip({CUIT: RI, CUIT_2: RI, CUIT_3: RI})

    contadores = asyncio.run(corrector.verificar_clientes_tn(_Sesiones(db), afip=afip, now=AHORA, limite=10))

    assert afip.consultados == [CUIT, CUIT_2]
    assert contadores[corrector.CORREGIDA] == 2
    assert corrector.condicion_iva_efectiva(db, [427_001, 427_002]) == {
        427_001: "IVA Responsable Inscripto",
        427_002: "IVA Responsable Inscripto",
    }


def test_dni_customers_never_take_a_place_of_the_batch(db, clases) -> None:
    _espejo(db, 427_003, documento="12345678", tnt_id=5)
    _espejo(db, 427_001)
    _orden(db, 1, 427_003, AHORA - timedelta(minutes=5))  # most recent use, but DNI
    _orden(db, 2, 427_001, AHORA - timedelta(hours=1))
    afip = FakeAfip({CUIT: RI})

    asyncio.run(corrector.verificar_clientes_tn(_Sesiones(db), afip=afip, now=AHORA, limite=1))

    assert afip.consultados == [CUIT]


def test_the_tn_batch_respects_its_limit(db, clases) -> None:
    _espejo(db, 427_001)
    _espejo(db, 427_002, documento=CUIT_2)
    _orden(db, 1, 427_001, AHORA - timedelta(hours=1))
    _orden(db, 2, 427_002, AHORA - timedelta(hours=2))
    afip = FakeAfip({CUIT: RI, CUIT_2: RI})

    asyncio.run(corrector.verificar_clientes_tn(_Sesiones(db), afip=afip, now=AHORA, limite=1))

    assert afip.consultados == [CUIT]


def test_no_session_is_open_while_arca_answers(db, clases) -> None:
    """The batch reads, closes its session, asks ARCA, then writes in a new one: no connection sits idle in a
    transaction waiting on ARCA (pool exhaustion incidents)."""
    _espejo(db, 427_001)
    _orden(db, 1, 427_001, AHORA - timedelta(hours=1))
    sesiones = _Sesiones(db)
    abiertas_al_consultar: list[int] = []

    class Espia(FakeAfip):
        async def get_persona(self, cuit: str) -> tuple[dict[str, Any], str]:
            abiertas_al_consultar.append(sesiones.abiertas)
            return await super().get_persona(cuit)

    contadores = asyncio.run(corrector.verificar_clientes_tn(sesiones, afip=Espia({CUIT: RI}), now=AHORA))

    assert abiertas_al_consultar == [0]
    assert contadores[corrector.CORREGIDA] == 1


def test_one_customer_failing_never_stops_the_others(db, clases) -> None:
    """A CUIT ARCA does not know, or one failed call, is about that customer only (GGA review)."""
    _espejo(db, 427_001)
    _espejo(db, 427_002, documento=CUIT_2)
    _espejo(db, 427_003, documento=CUIT_3)
    _orden(db, 1, 427_001, AHORA - timedelta(hours=1))
    _orden(db, 2, 427_002, AHORA - timedelta(hours=2))
    _orden(db, 3, 427_003, AHORA - timedelta(hours=3))
    afip = FakeAfip(
        {
            CUIT: AfipServiceError("No se encontró persona en AFIP"),
            CUIT_2: AfipServiceError("ARCA no respondió (inventado)"),
            CUIT_3: RI,
        }
    )

    contadores = asyncio.run(corrector.verificar_clientes_tn(_Sesiones(db), afip=afip, now=AHORA))

    assert afip.consultados == [CUIT, CUIT_2, CUIT_3]
    assert (contadores[corrector.SIN_PERSONA_ARCA], contadores[corrector.ERROR_ARCA]) == (1, 1)
    assert contadores[corrector.CORREGIDA] == 1
    assert corrector.como_utc(_estado(db, 427_001).verificada_el) == AHORA  # settled: not asked again today
    assert _estado(db, 427_002) is None  # no answer: asked again next run


def test_the_tn_batch_stops_after_consecutive_arca_failures(db, clases) -> None:
    cuits = [CUIT, CUIT_2, CUIT_3, "20111111112"]
    for i, cuit in enumerate(cuits):
        _espejo(db, 427_001 + i, documento=cuit)
        _orden(db, i + 1, 427_001 + i, AHORA - timedelta(hours=i + 1))
    afip = FakeAfip({cuit: AfipServiceError("ARCA caída (inventado)") for cuit in cuits})

    contadores = asyncio.run(corrector.verificar_clientes_tn(_Sesiones(db), afip=afip, now=AHORA))

    assert afip.consultados == cuits[: corrector.FALLOS_PARA_CORTAR]
    assert contadores[corrector.ERROR_ARCA] == corrector.FALLOS_PARA_CORTAR


def _origen(db, cust_id: int, fc: str) -> None:
    """A later change in the source: someone set the customer in GBP and the mirror synced it."""
    db.get(TBCustomer, (1, cust_id)).fc_id = FC[fc]
    db.flush()


def test_a_later_consumidor_final_in_the_source_wins_over_a_previous_correction(db, clases) -> None:
    """Review M1: CF is always a valid choice. A CF that arrives in the source after a correction is a later decision:
    it must be the effective condition, and ARCA must not be asked to undo it."""
    _espejo(db, fc="MONO")
    assert _verificar(db, FakeAfip({CUIT: RI})) == corrector.CORREGIDA

    _origen(db, 427_001, "CF")
    afip = FakeAfip({CUIT: RI})
    db.get(ClienteCondicionIva, 427_001).verificada_el = AHORA - timedelta(days=31)
    db.flush()

    assert corrector.condicion_iva_efectiva(db, [427_001]) == {427_001: "Consumidor Final"}
    assert _verificar(db, afip) == corrector.CF_GUARDADO
    assert afip.consultados == []
    assert len(_historial(db)) == 1


def test_any_later_change_in_the_source_replaces_a_previous_correction(db, clases) -> None:
    """The correction stands only while the source still holds what it held when corrected."""
    _espejo(db, fc="MONO")
    assert _verificar(db, FakeAfip({CUIT: RI})) == corrector.CORREGIDA
    assert corrector.condicion_iva_efectiva(db, [427_001]) == {427_001: "IVA Responsable Inscripto"}

    _origen(db, 427_001, "EXENTO")

    assert corrector.condicion_iva_efectiva(db, [427_001]) == {427_001: "IVA Sujeto Exento"}


# The padrón's real answer for an id it does not know (captured; same fixture as tests/unit/test_afip_padron.py).
_PADRON_NO_EXISTE = (
    '<?xml version="1.0"?>'
    '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body>'
    "<soap:Fault><faultcode>soap:Server</faultcode><faultstring>No existe persona con ese Id</faultstring></soap:Fault>"
    "</soap:Body></soap:Envelope>"
)


def _afip_que_no_conoce_a(cuits: set[str]) -> AfipService:
    """The real `get_persona` (A13, then the Constancia) over a padrón that answers the captured fault for `cuits`
    and a Responsable Inscripto for anyone else. No certificate: `_query_ws` is the only part that needs one."""
    servicio = object.__new__(AfipService)
    consultados: list[str] = []

    async def _query_ws(wsid: str, cuit_persona: str) -> dict[str, Any]:
        consultados.append(cuit_persona)
        if cuit_persona in cuits:
            return _parse_persona(_PADRON_NO_EXISTE)
        if wsid == "ws_sr_padron_a13":
            return {"estadoClave": "ACTIVO"}
        return {
            "datosGenerales": {"estadoClave": "ACTIVO"},
            "datosRegimenGeneral": {"impuesto": [{"idImpuesto": 30, "estadoImpuesto": "AC"}]},
        }

    servicio._query_ws = _query_ws  # type: ignore[method-assign]
    servicio.consultados = consultados  # type: ignore[attr-defined]
    return servicio


def test_a_cuit_the_padron_does_not_know_is_settled_and_never_stops_the_batch(db, clases) -> None:
    """GGA review: the padrón answers an unknown id with a SOAP Fault, not an empty persona. That is an answer about
    this customer: stamped, not asked again today, and never counted as ARCA being down."""
    cuits = [CUIT, CUIT_2, CUIT_3, "20111111112"]
    for i, cuit in enumerate(cuits):
        _espejo(db, 427_001 + i, documento=cuit)
        _orden(db, i + 1, 427_001 + i, AHORA - timedelta(hours=i + 1))
    afip = _afip_que_no_conoce_a(set(cuits[:3]))

    contadores = asyncio.run(corrector.verificar_clientes_tn(_Sesiones(db), afip=afip, now=AHORA))

    assert contadores[corrector.SIN_PERSONA_ARCA] == 3
    assert contadores[corrector.ERROR_ARCA] == 0
    assert "20111111112" in afip.consultados  # the fourth customer is still asked
    assert corrector.como_utc(_estado(db, 427_001).verificada_el) == AHORA


@pytest.mark.parametrize(
    "columna",
    [
        ClienteCondicionIva.__table__.c.condicion_fiscal,
        ClienteCondicionIva.__table__.c.condicion_origen,
        ClienteCondicionIvaHistorial.__table__.c.valor_anterior,
        ClienteCondicionIvaHistorial.__table__.c.valor_nuevo,
    ],
    ids=lambda c: f"{c.table.name}.{c.name}",
)
def test_every_column_fed_from_the_source_holds_any_fiscal_class_label(columna) -> None:
    """GGA review: a mirror customer's condition is `tb_fiscal_class.fc_desc`. A label longer than the column would
    fail the flush on Postgres (SQLite here does not check lengths), losing the whole batch's work every run."""
    assert columna.type.length >= TBFiscalClass.__table__.c.fc_desc.type.length


def test_a_second_correction_keeps_what_the_source_had_and_the_gbp_sync_does_not_delete_it(db, clases) -> None:
    """The first correction is written on Pricing's record too: the second must not take it for the source's value."""
    propio = _propio(db, condicion="IVA Responsable Inscripto")
    espejo = db.get(TBCustomer, (1, 427_001))
    espejo.fc_id, espejo.cust_lastupdate = FC["RI"], AHORA.replace(tzinfo=None)
    for persona, corregida in ((MONOTRIBUTO, "Responsable Monotributo"), (EXENTO, "IVA Sujeto Exento")):
        assert _verificar(db, FakeAfip({CUIT: persona})) == corrector.CORREGIDA
        assert (_estado(db).condicion_fiscal, _estado(db).condicion_origen) == (corregida, "IVA Responsable Inscripto")
        _estado(db).verificada_el = AHORA - timedelta(days=31)

    propio.documento_tipo = "DNI"  # only these are compared with GBP
    db.flush()
    corrector.comparar_con_gbp(db)
    assert corrector.condicion_iva_efectiva(db, [427_001]) == {427_001: "IVA Sujeto Exento"}

    espejo.fc_id = FC["MONO"]  # GBP did change it: it enters
    db.flush()
    corrector.comparar_con_gbp(db)
    assert corrector.condicion_iva_efectiva(db, [427_001]) == {427_001: "Responsable Monotributo"}


def test_a_second_correction_after_the_source_changed_notes_the_new_value(db, clases) -> None:
    """Pricing's record still holds the first correction: GBP's value is the one to note, or this one has no effect."""
    _propio(db, condicion="IVA Responsable Inscripto")
    espejo = db.get(TBCustomer, (1, 427_001))
    espejo.fc_id = FC["RI"]
    assert _verificar(db, FakeAfip({CUIT: MONOTRIBUTO})) == corrector.CORREGIDA
    espejo.fc_id = FC["EXENTO"]  # somebody changes it in GBP: it enters
    _estado(db).verificada_el = AHORA - timedelta(days=31)
    db.flush()
    assert corrector.condicion_iva_efectiva(db, [427_001]) == {427_001: "IVA Sujeto Exento"}

    assert _verificar(db, FakeAfip({CUIT: MONOTRIBUTO})) == corrector.CORREGIDA
    assert _estado(db).condicion_origen == "IVA Sujeto Exento"
    assert corrector.condicion_iva_efectiva(db, [427_001]) == {427_001: "Responsable Monotributo"}


def test_second_corrections_of_a_customer_gbp_does_not_have_yet(db, clases) -> None:
    """There the source is Pricing's record, which holds our correction until somebody changes it."""
    propio = _propio(db, condicion="IVA Responsable Inscripto", en_gbp=False)
    for persona, corregida in ((MONOTRIBUTO, "Responsable Monotributo"), (EXENTO, "IVA Sujeto Exento")):
        assert _verificar(db, FakeAfip({CUIT: persona})) == corrector.CORREGIDA
        assert _estado(db).condicion_origen == "IVA Responsable Inscripto"
        assert corrector.condicion_iva_efectiva(db, [427_001]) == {427_001: corregida}
        _estado(db).verificada_el = AHORA - timedelta(days=31)

    propio.condicion_fiscal = "Responsable Monotributo"  # a later decision, not our correction
    db.flush()
    assert _verificar(db, FakeAfip({CUIT: EXENTO})) == corrector.CORREGIDA
    assert _estado(db).condicion_origen == "Responsable Monotributo"
