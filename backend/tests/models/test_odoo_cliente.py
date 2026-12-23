"""`OdooCliente`, the customer record Pricing owns (cargador-clientes S5, orchestrator guards 15/12).

- The document is stored and searched as digits only (guard 4).
- One continuous numbering (owner): while GBP exists GBP mints the number and Pricing never does; minting a
  Pricing id before the cutover fails loudly.
- The document is NOT unique: GBP has duplicates, so the search returns every match (guard 3 is the create flow's job).

Every name and document here is invented.
"""

from __future__ import annotations

import pytest
from sqlalchemy.exc import IntegrityError

from app.models.configuracion import Configuracion
from app.models.odoo_cliente import (
    ALTA_EN_CURSO,
    CLAVE_NUMERACION_PROPIA,
    ODOO_CREADO,
    ODOO_PENDIENTE,
    AltaClienteEnCurso,
    DocumentoInvalido,
    NumeracionPropiaInactiva,
    OdooCliente,
    normalizar_documento,
    nuevo_pricing_cust_id,
    numeracion_propia_activa,
)


@pytest.mark.parametrize(
    ("crudo", "normalizado"),
    [("20-12345678-9", "20123456789"), (" 12.345.678 ", "12345678"), ("12 345 678", "12345678"), ("30111", "30111")],
)
def test_normalizar_documento_keeps_digits_only(crudo: str, normalizado: str) -> None:
    assert normalizar_documento(crudo) == normalizado


@pytest.mark.parametrize("crudo", ["", "   ", "--.", None])
def test_normalizar_documento_rejects_a_document_without_digits(crudo) -> None:
    with pytest.raises(DocumentoInvalido):
        normalizar_documento(crudo)


def test_the_document_is_stored_as_digits_only(db) -> None:
    cliente = OdooCliente.desde_gbp(
        427_001, nombre="Cliente Inventado", documento_tipo="CUIT", documento="20-1234-5", origen="backfill"
    )
    db.add(cliente)
    db.commit()
    db.expire_all()

    guardado = db.get(OdooCliente, 427_001)
    assert guardado.documento == "2012345"


def test_assigning_a_document_without_digits_fails() -> None:
    with pytest.raises(DocumentoInvalido):
        OdooCliente(nombre="Cliente Inventado", documento_tipo="DNI", documento="sin numero")


def test_desde_gbp_keeps_the_gbp_id_as_the_pricing_id() -> None:
    cliente = OdooCliente.desde_gbp(427_773, nombre="Cliente Inventado", documento_tipo="DNI", documento="12345678")
    assert (cliente.pricing_cust_id, cliente.gbp_cust_id) == (427_773, 427_773)


def test_minting_a_pricing_id_while_gbp_is_the_erp_fails_loudly(db) -> None:
    """While GBP exists, GBP mints the number (S7); Pricing's own numbering stays off until the cutover."""
    with pytest.raises(NumeracionPropiaInactiva):
        nuevo_pricing_cust_id(db)
    assert numeracion_propia_activa(db) is False


def test_a_setting_other_than_activa_keeps_the_own_numbering_off(db) -> None:
    db.add(Configuracion(clave=CLAVE_NUMERACION_PROPIA, valor="inactiva", tipo="string"))
    db.flush()
    assert numeracion_propia_activa(db) is False
    with pytest.raises(NumeracionPropiaInactiva):
        nuevo_pricing_cust_id(db)


@pytest.mark.parametrize("pricing_id", [0, -1])
def test_an_explicit_pricing_id_must_be_positive(pricing_id: int) -> None:
    with pytest.raises(ValueError):
        OdooCliente(pricing_cust_id=pricing_id, nombre="Cliente Inventado", documento_tipo="DNI", documento="1")


@pytest.mark.parametrize("gbp_id", [0, -4])
def test_a_gbp_id_that_is_not_positive_is_rejected(gbp_id: int) -> None:
    """GBP's Customers_setNEWCustomer answers -4 when it cannot create: that is an error, never an id."""
    with pytest.raises(ValueError):
        OdooCliente.desde_gbp(gbp_id, nombre="Cliente Inventado", documento_tipo="DNI", documento="12345678")


def test_buscar_por_documento_normalizes_the_search_and_returns_every_match(db) -> None:
    db.add_all(
        [
            OdooCliente.desde_gbp(
                427_010, nombre="Duplicado B", documento_tipo="DNI", documento="12345678", origen="backfill"
            ),
            OdooCliente.desde_gbp(
                427_002, nombre="Duplicado A", documento_tipo="DNI", documento="12.345.678", origen="backfill"
            ),
            OdooCliente.desde_gbp(
                427_003, nombre="Otro", documento_tipo="DNI", documento="87654321", origen="backfill"
            ),
        ]
    )
    db.commit()

    encontrados = OdooCliente.buscar_por_documento(db, " 12 345 678 ")

    assert [c.pricing_cust_id for c in encontrados] == [427_002, 427_010]
    assert OdooCliente.buscar_por_documento(db, "11111111") == []


def test_buscar_por_documento_rejects_a_search_without_digits(db) -> None:
    with pytest.raises(DocumentoInvalido):
        OdooCliente.buscar_por_documento(db, "abc")


def test_a_new_customer_starts_pending_to_odoo(db) -> None:
    """S7: GBP first, then Odoo. Until the Odoo partner exists the row is pending and the retry picks it up."""
    cliente = OdooCliente.desde_gbp(
        427_020, nombre="Cliente Inventado", documento_tipo="DNI", documento="1", origen="alta"
    )
    db.add(cliente)
    db.commit()
    db.expire_all()

    guardado = db.get(OdooCliente, 427_020)
    assert (guardado.odoo_estado, guardado.odoo_partner_id, guardado.odoo_intentos) == (ODOO_PENDIENTE, None, 0)


def test_marcar_odoo_creado_sets_the_partner_and_the_state_together(db) -> None:
    cliente = OdooCliente.desde_gbp(
        427_021, nombre="Cliente Inventado", documento_tipo="DNI", documento="1", origen="alta"
    )
    cliente.odoo_ultimo_error = "timeout"
    db.add(cliente)
    db.commit()

    cliente.marcar_odoo_creado(55)
    db.commit()
    db.expire_all()

    guardado = db.get(OdooCliente, 427_021)
    assert (guardado.odoo_estado, guardado.odoo_partner_id, guardado.odoo_ultimo_error) == (ODOO_CREADO, 55, None)


@pytest.mark.parametrize("partner_id", [0, -1, None, True, "55"])
def test_marcar_odoo_creado_needs_a_real_partner(partner_id) -> None:
    cliente = OdooCliente.desde_gbp(427_022, nombre="Cliente Inventado", documento_tipo="DNI", documento="1")
    with pytest.raises(ValueError):
        cliente.marcar_odoo_creado(partner_id)
    assert cliente.odoo_partner_id is None


def test_a_create_claim_is_one_row_per_document_starting_en_curso(db) -> None:
    """S11/S12: the claim's primary key is the normalized document, so a second claim of it cannot be inserted."""
    db.add(AltaClienteEnCurso(documento="20-12345678-9", datos={"nombre": "Cliente Inventado"}))
    db.commit()
    db.expire_all()

    reclamo = db.get(AltaClienteEnCurso, "20123456789")
    assert (reclamo.estado, reclamo.intentos, reclamo.proximo_intento_el) == (ALTA_EN_CURSO, 0, None)
    assert reclamo.datos == {"nombre": "Cliente Inventado"}

    db.add(AltaClienteEnCurso(documento="20123456789", datos={}))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_a_create_claim_only_takes_its_two_states(db) -> None:
    db.add(AltaClienteEnCurso(documento="12345678", estado="listo", datos={}))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
