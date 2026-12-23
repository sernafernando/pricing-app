"""A customer's contact data corrected in Pricing (Clientes > Editar), field by field. Owner, 23/12: a correction
stands while GBP keeps the value it had then; if GBP changes that field afterwards, the newer one enters.

Same faked GBP as the customer syncs' tests; the edits go through the screen's endpoint. Invented data."""

# ruff: noqa: F811 - the imported fixtures are used as arguments

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.endpoints.clientes import ClienteUpdateRequest, actualizar_cliente
from app.models.cliente_correccion import CAMPOS_EDITABLES, ClienteCorreccion
from app.models.tb_customer import TBCustomer
from app.services import clientes_gbp_sync as servicio
from tests.services.test_clientes_gbp_sync_postgres import (  # noqa: F401 - fixtures
    Gbp,
    cliente,
    db,
    engine,
    gbp,
    hace,
    por_cambios,
    por_numero,
    tenemos,
)

pytestmark = pytest.mark.postgres

CONTACTO = {
    "cust_name": "Nombre GBP",
    "cust_email": "gbp@example.com",
    "cust_phone1": "111",
    "cust_cellPhone": "222",
    "cust_address": "Calle GBP 1",
    "cust_city": "Ciudad GBP",
    "cust_zip": "1000",
}


@pytest.fixture()
def traido(db: Session, gbp: Gbp) -> None:
    """Customer 100, brought from GBP by the sync."""
    db.execute(text("INSERT INTO usuarios (id) VALUES (7) ON CONFLICT DO NOTHING"))
    db.commit()
    gbp.alta(100, hace(hours=20), **CONTACTO)
    por_cambios(db)


def editar(db: Session, **campos: Any) -> Any:
    return actualizar_cliente(
        100, ClienteUpdateRequest(**campos), comp_id=1, db=db, current_user=SimpleNamespace(id=7, es_superadmin=True)
    )


def correcciones(db: Session, vigentes: bool = True) -> dict[str, ClienteCorreccion]:
    db.expire_all()
    return {
        c.campo: c
        for c in db.query(ClienteCorreccion).order_by(ClienteCorreccion.id)
        if (c.reemplazada_el is None) == vigentes
    }


@pytest.mark.parametrize("campo", CAMPOS_EDITABLES)
def test_la_correccion_queda_mientras_gbp_no_cambie_ese_campo(db: Session, gbp: Gbp, traido: None, campo: str) -> None:
    editar(db, **{campo: "corregido"})
    de_gbp = {c: v for c, v in CONTACTO.items() if c.lower() != campo}
    # GBP edits everything else, twice.
    for horas in (5, 3):
        gbp.editar(100, hace(hours=horas), sm_id=horas, **{c: f"{v}{horas}" for c, v in de_gbp.items()})
        por_cambios(db)
        fila = cliente(db, 100)
        assert getattr(fila, campo) == "corregido"
        assert fila.sm_id == horas
        assert {c: getattr(fila, c.lower()) for c in de_gbp} == {c: f"{v}{horas}" for c, v in de_gbp.items()}
    assert list(correcciones(db)) == [campo]


def test_si_gbp_cambia_el_campo_despues_entra_el_nuevo_y_queda_listado(db: Session, gbp: Gbp, traido: None) -> None:
    editar(db, cust_email="corregido@example.com", cust_zip="9999")
    gbp.editar(100, hace(hours=5), cust_email="nuevo@example.com")
    por_cambios(db)

    fila = cliente(db, 100)
    assert (fila.cust_email, fila.cust_zip) == ("nuevo@example.com", "9999")
    assert list(correcciones(db)) == ["cust_zip"]
    vieja = correcciones(db, vigentes=False)["cust_email"]
    assert (vieja.valor, vieja.valor_gbp, vieja.valor_gbp_nuevo, vieja.editado_por) == (
        "corregido@example.com",
        "gbp@example.com",
        "nuevo@example.com",
        7,
    )
    # A later correction starts from what GBP has now.
    editar(db, cust_email="otra@example.com")
    gbp.editar(100, hace(hours=3), sm_id=9)
    por_cambios(db)
    assert cliente(db, 100).cust_email == "otra@example.com"
    assert correcciones(db)["cust_email"].valor_gbp == "nuevo@example.com"


def test_volver_a_corregir_compara_siempre_con_lo_que_tenia_gbp(db: Session, gbp: Gbp, traido: None) -> None:
    editar(db, cust_city="Uno")
    editar(db, cust_city="Dos")
    assert (correcciones(db)["cust_city"].valor, correcciones(db)["cust_city"].valor_gbp) == ("Dos", "Ciudad GBP")
    gbp.editar(100, hace(hours=5), sm_id=9)
    por_cambios(db)
    assert cliente(db, 100).cust_city == "Dos"


def test_volver_al_valor_de_gbp_deja_de_ser_una_correccion(db: Session, gbp: Gbp, traido: None) -> None:
    editar(db, cust_city="Uno")
    editar(db, cust_city="Ciudad GBP")
    assert correcciones(db) == {}


def test_si_gbp_llega_al_mismo_valor_no_queda_nada_que_listar(db: Session, gbp: Gbp, traido: None) -> None:
    editar(db, cust_city="Corregida")
    gbp.editar(100, hace(hours=5), cust_city="Corregida")
    por_cambios(db)
    assert cliente(db, 100).cust_city == "Corregida"
    assert db.query(ClienteCorreccion).count() == 0


def test_guardar_sin_cambios_no_crea_correcciones(db: Session, gbp: Gbp, traido: None) -> None:
    gbp.alta(100, hace(hours=19), **{**CONTACTO, "cust_phone1": None})
    por_cambios(db)
    editar(db, cust_name="Nombre GBP", cust_phone1="")  # the form sends '' for an empty one
    assert db.query(ClienteCorreccion).count() == 0


@pytest.mark.parametrize("vacio", ["", None])
def test_vaciar_un_campo_tambien_es_una_correccion(db: Session, gbp: Gbp, traido: None, vacio: Any) -> None:
    editar(db, cust_phone1=vacio)
    gbp.editar(100, hace(hours=5), sm_id=9)
    por_cambios(db)
    assert not cliente(db, 100).cust_phone1


def test_que_gbp_vacie_el_campo_es_un_cambio(db: Session, gbp: Gbp, traido: None) -> None:
    editar(db, cust_phone1="999")
    gbp.editar(100, hace(hours=5), cust_phone1=None)
    por_cambios(db)
    assert cliente(db, 100).cust_phone1 is None
    assert correcciones(db, vigentes=False)["cust_phone1"].valor_gbp_nuevo == ""


def test_un_cliente_dado_de_alta_en_pricing_y_corregido_antes_de_leerlo_de_gbp(db: Session, gbp: Gbp) -> None:
    """Until the first read, what GBP has is not known: GBP may have stored the name its own way."""
    tenemos(db, 100, hace(minutes=9), cust_name="Juan Perez", cust_lastupdate=None)
    db.execute(text("INSERT INTO usuarios (id) VALUES (7) ON CONFLICT DO NOTHING"))
    editar(db, cust_name="Juan Pérez")
    assert correcciones(db)["cust_name"].valor_gbp is None
    gbp.alta(100, hace(minutes=9), cust_name="JUAN PEREZ")
    por_cambios(db)
    assert cliente(db, 100).cust_name == "Juan Pérez"
    assert correcciones(db)["cust_name"].valor_gbp == "JUAN PEREZ"


def test_un_cliente_que_postgres_rechaza_no_pierde_su_correccion(db: Session, gbp: Gbp, traido: None) -> None:
    editar(db, cust_city="Corregida")
    gbp.editar(100, hace(hours=5), cust_city="Otra", sm_id="no es un número")
    assert por_cambios(db)["error"]
    assert cliente(db, 100).cust_city == "Corregida"
    assert list(correcciones(db)) == ["cust_city"]


# --- edited before corrections were kept (about 55 customers) ---


def editado_antes(db: Session, cambio: datetime, **campos: Any) -> None:
    alta = datetime.now(timezone.utc) - timedelta(days=30)
    valores = {c.lower(): v for c, v in CONTACTO.items()} | campos
    tenemos(db, 100, cambio, created_at=alta, updated_at=alta + timedelta(days=2), **valores)


def completo(db: Session) -> dict[str, Any]:
    return asyncio.run(servicio.sincronizar_completo(db, lote=1000))


def test_el_completo_reconoce_lo_corregido_antes_comparando_con_gbp(db: Session, gbp: Gbp) -> None:
    gbp.alta(100, hace(days=30), **CONTACTO)
    editado_antes(db, hace(days=30), cust_city="Corregida")
    resultado = completo(db)
    assert resultado["correcciones_reconocidas"] == 1
    assert (correcciones(db)["cust_city"].valor, correcciones(db)["cust_city"].valor_gbp) == ("Corregida", "Ciudad GBP")
    assert correcciones(db)["cust_city"].editado_por is None
    # From then on it follows the rule: the other fields enter, and this one when GBP changes it.
    gbp.editar(100, hace(hours=5), cust_email="nuevo@example.com")
    por_cambios(db)
    assert (cliente(db, 100).cust_email, cliente(db, 100).cust_city) == ("nuevo@example.com", "Corregida")
    gbp.editar(100, hace(hours=3), cust_city="Ciudad nueva")
    por_cambios(db)
    assert cliente(db, 100).cust_city == "Ciudad nueva"
    assert completo(db)["correcciones_reconocidas"] == 0


def test_antes_del_completo_no_se_pisa_nada_de_lo_corregido_antes(db: Session, gbp: Gbp) -> None:
    gbp.alta(100, hace(days=30), **CONTACTO)
    editado_antes(db, hace(days=30), cust_city="Corregida")
    gbp.editar(100, hace(hours=5), sm_id=9)
    por_cambios(db)
    assert (cliente(db, 100).cust_city, cliente(db, 100).sm_id) == ("Corregida", 9)


def test_volver_a_editar_a_uno_corregido_antes_no_da_por_bueno_un_valor_viejo(db: Session, gbp: Gbp) -> None:
    db.execute(text("INSERT INTO usuarios (id) VALUES (7) ON CONFLICT DO NOTHING"))
    gbp.alta(100, hace(days=30), **CONTACTO)
    editado_antes(db, hace(days=30), cust_city="Corregida")
    editar(db, cust_city="Corregida otra vez")
    assert correcciones(db)["cust_city"].valor_gbp is None
    completo(db)
    assert correcciones(db)["cust_city"].valor_gbp == "Ciudad GBP"
    assert cliente(db, 100).cust_city == "Corregida otra vez"


def test_los_que_toco_el_sync_viejo_no_quedan_como_corregidos(db: Session, gbp: Gbp) -> None:
    """It completed the GUID up to 30 minutes after the creation: 228 customers in production, none corrected."""
    alta = datetime.now(timezone.utc) - timedelta(days=30)
    gbp.alta(100, hace(days=30), **CONTACTO)
    tenemos(
        db,
        100,
        hace(days=30),
        created_at=alta,
        updated_at=alta + timedelta(minutes=30, seconds=20),
        **{c.lower(): v for c, v in CONTACTO.items()},
    )
    gbp.editar(100, hace(hours=5), cust_city="Ciudad nueva")
    por_cambios(db)
    assert cliente(db, 100).cust_city == "Ciudad nueva"


def test_editar_en_pricing_no_mueve_la_marca_vieja(db: Session, gbp: Gbp, traido: None) -> None:
    antes = db.scalar(text("SELECT updated_at FROM tb_customer"))
    editar(db, cust_city="Corregida")
    assert db.scalar(text("SELECT updated_at FROM tb_customer")) == antes


def test_la_ficha_devuelve_lo_guardado(db: Session, gbp: Gbp, traido: None) -> None:
    respuesta = editar(db, cust_city="Corregida")
    assert (respuesta.cust_city, respuesta.cust_name) == ("Corregida", "Nombre GBP")
    assert db.query(TBCustomer).count() == 1
