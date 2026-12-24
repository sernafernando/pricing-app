"""A customer created from Pricing with a DNI as Consumidor Final stays so when GBP stores another condition by itself.

23/12: GBP stored the only one there was as Responsable Inscripto. Owner's rule: what Pricing says stands while GBP
keeps the value it had then; a later change in GBP enters. Invented data.
"""

# ruff: noqa: F811 - the imported fixtures are used as arguments

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import BackgroundTasks
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.api.endpoints.clientes import ClienteUpdateRequest, actualizar_cliente, obtener_cliente
from app.models.cliente_condicion_iva import ClienteCondicionIva
from app.models.odoo_cliente import OdooCliente
from app.models.tb_customer import TBCustomer
from app.models.tb_fiscal_class import TBFiscalClass
from app.services import clientes_condicion_iva
from app.services import clientes_gbp_sync as servicio
from app.services.clientes_condicion_iva import condicion_iva_efectiva
from tests.services.test_clientes_gbp_sync_postgres import Gbp, db, engine, gbp, hace  # noqa: F401 - fixtures

pytestmark = pytest.mark.postgres

CLIENTE = 500
RI, CF, MONO = 1, 2, 3
SOLAPE = timedelta(minutes=30)


@pytest.fixture(autouse=True)
def clases(db: Session) -> None:
    for fc_id, nombre in ((RI, "IVA Responsable Inscripto"), (CF, "Consumidor Final"), (MONO, "Monotributista")):
        db.add(TBFiscalClass(fc_id=fc_id, fc_desc=nombre))
    db.commit()


def creado_en_pricing(
    db: Session,
    tipo: str = "DNI",
    condicion: str = "Consumidor Final",
    origen: str = "alta",
    espejo: bool = True,
) -> None:
    """As `clientes_alta.agregar_cliente` leaves it, before the first read of GBP."""
    db.add(
        OdooCliente.desde_gbp(
            CLIENTE,
            origen=origen,
            nombre="Cliente Inventado",
            documento_tipo=tipo,
            documento="12345678" if tipo == "DNI" else "20123456786",
            condicion_fiscal=condicion,
        )
    )
    if espejo:
        db.add(TBCustomer(comp_id=1, cust_id=CLIENTE, cust_name="Cliente Inventado", tnt_id=5, fc_id=CF))
    db.commit()


def leer(db: Session) -> None:
    asyncio.run(servicio.sincronizar_por_cambios(db, SOLAPE))
    db.expire_all()


def ficha(db: Session) -> Any:
    return obtener_cliente(
        CLIENTE, BackgroundTasks(), comp_id=1, db=db, current_user=SimpleNamespace(id=7, es_superadmin=True)
    )


def vale(db: Session) -> tuple[Any, Any, Any]:
    """What an order uses, what the card shows, and GBP's own value when the card warns."""
    carta = ficha(db)
    return condicion_iva_efectiva(db, [CLIENTE])[CLIENTE], carta.fc_desc, carta.condicion_en_gbp


def en_gbp(gbp: Gbp, fc_id: Any = RI, cuando: datetime | None = None) -> None:
    gbp.alta(CLIENTE, cuando or hace(hours=1), fc_id=fc_id, tnt_id=51, cust_taxNumber="12345678")


@pytest.mark.parametrize("espejo", [True, False], ids=["read after the create", "read before it was saved here"])
def test_the_condition_gbp_puts_by_itself_does_not_replace_ours(db: Session, gbp: Gbp, espejo: bool) -> None:
    en_gbp(gbp)
    if not espejo:
        leer(db)
    creado_en_pricing(db, espejo=espejo)
    leer(db)

    assert vale(db) == ("Consumidor Final", "Consumidor Final", "IVA Responsable Inscripto")
    estado = db.get(ClienteCondicionIva, CLIENTE)
    assert (estado.fc_id, estado.condicion_origen) == (CF, "IVA Responsable Inscripto")
    assert db.get(TBCustomer, (1, CLIENTE)).fc_id == RI  # the copy keeps saying what GBP has


def test_it_stands_after_another_edit_in_gbp_and_a_later_change_of_the_condition_enters(
    db: Session,
    gbp: Gbp,
) -> None:
    creado_en_pricing(db)
    en_gbp(gbp)
    leer(db)
    gbp.editar(CLIENTE, hace(minutes=40), cust_city="Otra")
    leer(db)
    assert vale(db)[0] == "Consumidor Final" and vale(db)[2] == "IVA Responsable Inscripto"

    gbp.editar(CLIENTE, hace(minutes=20), fc_id=MONO)
    leer(db)
    assert vale(db) == ("Monotributista", "Monotributista", None)

    # Back to what GBP had put by itself: also a later change, somebody chose it.
    gbp.editar(CLIENTE, hace(minutes=10), fc_id=RI)
    leer(db)
    assert vale(db) == ("IVA Responsable Inscripto", "IVA Responsable Inscripto", None)


def test_corrected_in_gbp_the_notice_goes_away(db: Session, gbp: Gbp) -> None:
    creado_en_pricing(db)
    en_gbp(gbp)
    leer(db)
    gbp.editar(CLIENTE, hace(minutes=20), fc_id=CF)
    leer(db)
    assert vale(db) == ("Consumidor Final", "Consumidor Final", None)


def test_when_gbp_kept_ours_a_later_change_there_is_not_taken_as_its_own_mistake(db: Session, gbp: Gbp) -> None:
    creado_en_pricing(db)
    en_gbp(gbp, CF)
    leer(db)
    gbp.editar(CLIENTE, hace(minutes=20), fc_id=MONO)
    leer(db)
    assert vale(db) == ("Monotributista", "Monotributista", None)
    assert db.get(ClienteCondicionIva, CLIENTE).condicion_fiscal is None


@pytest.mark.parametrize(
    "caso",
    [{"tipo": "CUIT"}, {"condicion": "Monotributista"}, {"origen": "backfill"}],
    ids=["a CUIT", "another condition chosen", "not created here"],
)
def test_only_a_dni_created_here_as_consumidor_final(db: Session, gbp: Gbp, caso: dict[str, str]) -> None:
    creado_en_pricing(db, **caso)
    en_gbp(gbp)
    leer(db)
    assert db.scalars(select(ClienteCondicionIva)).all() == []
    assert vale(db)[1:] == ("IVA Responsable Inscripto", None)


def test_a_failure_here_never_stops_the_customers_and_the_next_read_does_it(
    db: Session,
    gbp: Gbp,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    creado_en_pricing(db)
    en_gbp(gbp)
    with monkeypatch.context() as m:
        m.setattr(clientes_condicion_iva, "etiquetas_fiscales", lambda _db: 1 / 0)
        leer(db)
    assert db.get(TBCustomer, (1, CLIENTE)).fc_id == RI
    leer(db)
    assert vale(db)[0] == "Consumidor Final" and vale(db)[2] == "IVA Responsable Inscripto"


def test_a_new_customer_with_a_nameless_condition_is_not_compared_yet(db: Session, gbp: Gbp) -> None:
    """A condition nobody can read would stop the comparison of every customer."""
    db.add(TBFiscalClass(fc_id=99, fc_desc=None))
    creado_en_pricing(db)
    en_gbp(gbp, 99)
    leer(db)
    assert db.get(ClienteCondicionIva, CLIENTE) is None


CUIT = "30-12345678-1"


def test_a_cuit_put_in_gbp_drops_our_consumidor_final(db: Session, gbp: Gbp) -> None:
    """It is a company now: invoiced as Consumidor Final it would be wrong, with GBP's condition unchanged too."""
    creado_en_pricing(db)
    en_gbp(gbp)
    leer(db)
    assert vale(db)[0] == "Consumidor Final"
    gbp.editar(CLIENTE, hace(minutes=20), cust_taxNumber=CUIT)
    leer(db)
    assert vale(db) == ("IVA Responsable Inscripto", "IVA Responsable Inscripto", None)
    leer(db)  # and it stays dropped
    assert vale(db) == ("IVA Responsable Inscripto", "IVA Responsable Inscripto", None)


def test_a_cuit_already_there_in_the_first_read_leaves_gbps_condition(db: Session, gbp: Gbp) -> None:
    creado_en_pricing(db)
    en_gbp(gbp)
    gbp.editar(CLIENTE, hace(minutes=50), cust_taxNumber=CUIT)
    leer(db)
    assert vale(db) == ("IVA Responsable Inscripto", "IVA Responsable Inscripto", None)


def test_another_dni_or_none_in_gbp_keeps_ours(db: Session, gbp: Gbp) -> None:
    creado_en_pricing(db)
    en_gbp(gbp)
    leer(db)
    for minutos, documento in ((20, "12.345.679"), (10, None)):
        gbp.editar(CLIENTE, hace(minutes=minutos), cust_taxNumber=documento)
        leer(db)
        assert vale(db) == ("Consumidor Final", "Consumidor Final", "IVA Responsable Inscripto")


def test_an_old_arca_correction_of_a_customer_not_created_here_is_not_shown(db: Session, gbp: Gbp) -> None:
    """ARCA corrected it when it had a CUIT; now it has a DNI, and every GBP customer has its row in odoo_clientes."""
    creado_en_pricing(db, origen="backfill")
    db.add(
        ClienteCondicionIva(
            cust_id=CLIENTE, condicion_fiscal="Monotributista", fc_id=MONO, condicion_origen="IVA Responsable Inscripto"
        )
    )
    db.commit()
    en_gbp(gbp, CF)
    leer(db)
    carta = ficha(db)
    assert (carta.fc_id, carta.fc_desc, carta.condicion_en_gbp) == (CF, "Consumidor Final", None)


def test_saving_an_edit_answers_the_same_condition_as_opening_the_card(db: Session, gbp: Gbp) -> None:
    db.execute(text("INSERT INTO usuarios (id) VALUES (7) ON CONFLICT DO NOTHING"))
    creado_en_pricing(db)
    en_gbp(gbp)
    leer(db)
    usuario = SimpleNamespace(id=7, es_superadmin=True)
    carta = actualizar_cliente(CLIENTE, ClienteUpdateRequest(cust_phone1="111"), comp_id=1, db=db, current_user=usuario)
    assert carta.cust_phone1 == "111"
    assert (carta.fc_id, carta.fc_desc, carta.condicion_en_gbp) == (CF, "Consumidor Final", "IVA Responsable Inscripto")


def test_a_condition_corrected_with_arca_for_the_cuit_stands(db: Session, gbp: Gbp) -> None:
    """Only our Consumidor Final goes with the DNI; ARCA's answer is about the CUIT."""
    creado_en_pricing(db)
    en_gbp(gbp)
    gbp.editar(CLIENTE, hace(minutes=50), cust_taxNumber=CUIT)
    leer(db)
    estado, propio = db.get(ClienteCondicionIva, CLIENTE), db.get(OdooCliente, CLIENTE)
    estado.condicion_fiscal, estado.fc_id = "Monotributista", MONO  # as `aplicar` leaves it
    propio.condicion_fiscal = "Monotributista"
    db.commit()
    for minutos in (20, 10):
        gbp.editar(CLIENTE, hace(minutes=minutos), cust_city=f"Ciudad {minutos}")
        leer(db)
    assert vale(db) == ("Monotributista", "Monotributista", "IVA Responsable Inscripto")
    assert db.get(ClienteCondicionIva, CLIENTE).fc_id == MONO
