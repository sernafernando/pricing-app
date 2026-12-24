"""A customer's contact data corrected in Pricing (Clientes > Editar), field by field. Owner, 23/12: a correction
stands while GBP keeps the value it had then; if GBP changes that field afterwards, the newer one enters.

Same faked GBP as the customer syncs' tests; the edits go through the screen's endpoint. Invented data."""

# ruff: noqa: F811 - the imported fixtures are used as arguments

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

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
    """Customer 100, brought from GBP by the sync, with the rule in force (a full ran)."""
    db.execute(text("INSERT INTO usuarios (id) VALUES (7) ON CONFLICT DO NOTHING"))
    db.commit()
    gbp.alta(100, hace(hours=20), **CONTACTO)
    por_cambios(db)
    completo(db)


def ahora(**atras: int) -> datetime:
    """GBP's date of something done now, or a moment ago: Argentina's clock."""
    return (datetime.now(ZoneInfo("America/Argentina/Buenos_Aires")) - timedelta(**atras)).replace(tzinfo=None)


def despues() -> datetime:
    """A GBP edit made after the corrections of this test."""
    return ahora() + timedelta(minutes=1)


def completo(db: Session) -> dict[str, Any]:
    return asyncio.run(servicio.sincronizar_completo(db, lote=1000))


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
        gbp.editar(
            100, despues() - timedelta(seconds=horas), sm_id=horas, **{c: f"{v}{horas}" for c, v in de_gbp.items()}
        )
        por_cambios(db)
        fila = cliente(db, 100)
        assert getattr(fila, campo) == "corregido"
        assert fila.sm_id == horas
        assert {c: getattr(fila, c.lower()) for c in de_gbp} == {c: f"{v}{horas}" for c, v in de_gbp.items()}
    assert list(correcciones(db)) == [campo]


def test_si_gbp_cambia_el_campo_despues_entra_el_nuevo_y_queda_listado(db: Session, gbp: Gbp, traido: None) -> None:
    editar(db, cust_email="corregido@example.com", cust_zip="9999")
    gbp.editar(100, despues(), cust_email="nuevo@example.com")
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
    gbp.editar(100, despues() + timedelta(minutes=1), sm_id=9)
    por_cambios(db)
    assert cliente(db, 100).cust_email == "otra@example.com"
    assert correcciones(db)["cust_email"].valor_gbp == "nuevo@example.com"


def test_volver_a_corregir_compara_siempre_con_lo_que_tenia_gbp(db: Session, gbp: Gbp, traido: None) -> None:
    editar(db, cust_city="Uno")
    editar(db, cust_city="Dos")
    assert (correcciones(db)["cust_city"].valor, correcciones(db)["cust_city"].valor_gbp) == ("Dos", "Ciudad GBP")
    gbp.editar(100, despues(), sm_id=9)
    por_cambios(db)
    assert cliente(db, 100).cust_city == "Dos"


def test_volver_al_valor_de_gbp_deja_de_ser_una_correccion(db: Session, gbp: Gbp, traido: None) -> None:
    editar(db, cust_city="Uno")
    editar(db, cust_city="Ciudad GBP")
    gbp.editar(100, despues(), cust_city="Nueva")
    por_cambios(db)
    assert cliente(db, 100).cust_city == "Nueva"
    assert db.query(ClienteCorreccion).count() == 0


# --- GBP changed the field before the correction, and the sync had not read it yet ---


@pytest.mark.parametrize("zona", ["America/Argentina/Buenos_Aires", "UTC"])
def test_un_cambio_de_gbp_anterior_a_la_correccion_no_la_reemplaza(
    db: Session, gbp: Gbp, traido: None, monkeypatch, zona: str
) -> None:
    """GBP writes Argentina's time and ours are UTC: three hours apart, both ways."""
    monkeypatch.setenv("TZ", zona)
    time.tzset()
    try:
        gbp.editar(100, ahora(minutes=5), cust_phone1="de GBP, sin leer")
        editar(db, cust_phone1="corregido")
        por_cambios(db)
        assert cliente(db, 100).cust_phone1 == "corregido"
        assert correcciones(db)["cust_phone1"].valor_gbp == "de GBP, sin leer"
        assert correcciones(db, vigentes=False) == {}
        # Then GBP edits something else, and then that field.
        gbp.editar(100, despues(), sm_id=9)
        por_cambios(db)
        assert (cliente(db, 100).cust_phone1, cliente(db, 100).sm_id) == ("corregido", 9)
        gbp.editar(100, despues() + timedelta(minutes=1), cust_phone1="nuevo de GBP")
        por_cambios(db)
        assert cliente(db, 100).cust_phone1 == "nuevo de GBP"
        assert correcciones(db, vigentes=False)["cust_phone1"].valor_gbp == "de GBP, sin leer"
    finally:
        monkeypatch.undo()
        time.tzset()


def test_volver_a_corregir_despues_de_un_cambio_sin_leer_tampoco_se_pierde(db: Session, gbp: Gbp, traido: None) -> None:
    editar(db, cust_city="Uno")
    db.execute(text("UPDATE cliente_correcciones SET editado_el = now() - interval '1 hour'"))
    db.commit()
    gbp.editar(100, ahora(minutes=5), cust_city="de GBP, sin leer")
    editar(db, cust_city="Ciudad GBP")  # back to the value GBP had, after GBP changed it
    por_cambios(db)
    assert cliente(db, 100).cust_city == "Ciudad GBP"


# --- the customers our copy has behind (139 in production) ---


def atrasado(db: Session, gbp: Gbp) -> None:
    db.execute(text("INSERT INTO usuarios (id) VALUES (7) ON CONFLICT DO NOTHING"))
    gbp.alta(100, hace(days=60), cambio=hace(days=30), **CONTACTO)
    tenemos(db, 100, hace(days=60), **({c.lower(): v for c, v in CONTACTO.items()} | {"cust_city": "Vieja"}))


def test_el_completo_pone_al_dia_a_los_atrasados(db: Session, gbp: Gbp) -> None:
    atrasado(db, gbp)
    assert completo(db)["actualizados"] == 1
    assert cliente(db, 100).cust_city == "Ciudad GBP"
    assert db.query(ClienteCorreccion).count() == 0


def test_corregir_a_un_atrasado_antes_del_completo_no_toma_como_nuevo_lo_viejo_de_gbp(db: Session, gbp: Gbp) -> None:
    """The rule starts once a full brought everyone up to date; until then what GBP has is not known."""
    atrasado(db, gbp)
    editar(db, cust_city="Corregida")
    assert correcciones(db)["cust_city"].valor_gbp is None
    gbp.editar(100, despues(), sm_id=9)
    por_cambios(db)
    assert (cliente(db, 100).cust_city, cliente(db, 100).sm_id) == ("Corregida", 9)
    assert correcciones(db)["cust_city"].valor_gbp == "Ciudad GBP"


def test_el_completo_averigua_lo_que_tenia_gbp_de_lo_corregido_antes_de_el(db: Session, gbp: Gbp) -> None:
    gbp.alta(100, hace(hours=20), **CONTACTO)
    db.execute(text("INSERT INTO usuarios (id) VALUES (7) ON CONFLICT DO NOTHING"))
    por_cambios(db)
    editar(db, cust_city="Corregida")
    completo(db)
    assert (cliente(db, 100).cust_city, correcciones(db)["cust_city"].valor_gbp) == ("Corregida", "Ciudad GBP")
    gbp.editar(100, despues(), cust_city="Nueva")
    por_cambios(db)
    assert cliente(db, 100).cust_city == "Nueva"


def test_la_regla_no_empieza_con_un_completo_que_no_leyo_todo(db: Session, gbp: Gbp, monkeypatch) -> None:
    gbp.alta(100, hace(hours=20), **CONTACTO)
    db.execute(text("INSERT INTO usuarios (id) VALUES (7) ON CONFLICT DO NOTHING"))
    por_cambios(db)
    with monkeypatch.context() as m:
        m.setattr(servicio, "_leer", AsyncMock(side_effect=TimeoutError))
        assert completo(db)["error"]
    editar(db, cust_city="Corregida")
    assert correcciones(db)["cust_city"].valor_gbp is None


def test_si_gbp_llega_al_mismo_valor_no_queda_nada_que_listar(db: Session, gbp: Gbp, traido: None) -> None:
    editar(db, cust_city="Corregida")
    gbp.editar(100, despues(), cust_city="Corregida")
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
    gbp.editar(100, despues(), sm_id=9)
    por_cambios(db)
    assert not cliente(db, 100).cust_phone1


def test_que_gbp_vacie_el_campo_es_un_cambio(db: Session, gbp: Gbp, traido: None) -> None:
    editar(db, cust_phone1="999")
    gbp.editar(100, despues(), cust_phone1=None)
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
    gbp.editar(100, despues(), cust_city="Otra", sm_id="no es un número")
    assert por_cambios(db)["error"]
    assert cliente(db, 100).cust_city == "Corregida"
    assert list(correcciones(db)) == ["cust_city"]


# --- edited before corrections were kept (about 55 customers) ---


def editado_antes(db: Session, cambio: datetime, **campos: Any) -> None:
    alta = datetime.now(timezone.utc) - timedelta(days=30)
    valores = {c.lower(): v for c, v in CONTACTO.items()} | campos
    tenemos(db, 100, cambio, created_at=alta, updated_at=alta + timedelta(days=2), **valores)


def test_el_completo_reconoce_lo_corregido_antes_comparando_con_gbp(db: Session, gbp: Gbp) -> None:
    gbp.alta(100, hace(days=30), **CONTACTO)
    editado_antes(db, hace(days=30), cust_city="Corregida")
    resultado = completo(db)
    assert resultado["correcciones_reconocidas"] == 1
    assert (correcciones(db)["cust_city"].valor, correcciones(db)["cust_city"].valor_gbp) == ("Corregida", "Ciudad GBP")
    assert correcciones(db)["cust_city"].editado_por is None
    # From then on it follows the rule: the other fields enter, and this one when GBP changes it.
    gbp.editar(100, despues(), cust_email="nuevo@example.com")
    por_cambios(db)
    assert (cliente(db, 100).cust_email, cliente(db, 100).cust_city) == ("nuevo@example.com", "Corregida")
    gbp.editar(100, despues() + timedelta(minutes=1), cust_city="Ciudad nueva")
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


def test_uno_corregido_antes_y_otra_vez_ahora_toma_lo_que_gbp_cambie_despues(db: Session, gbp: Gbp) -> None:
    """Before the first full, and without waiting for it."""
    db.execute(text("INSERT INTO usuarios (id) VALUES (7) ON CONFLICT DO NOTHING"))
    gbp.alta(100, hace(days=30), **CONTACTO)
    editado_antes(db, hace(days=30), cust_city="Corregida", cust_zip="9999")
    editar(db, cust_city="Corregida otra vez")
    gbp.editar(100, despues(), sm_id=9)
    por_cambios(db)
    gbp.editar(100, despues() + timedelta(minutes=1), cust_city="Nueva")
    por_cambios(db)
    assert (cliente(db, 100).cust_city, cliente(db, 100).cust_zip) == ("Nueva", "9999")


def test_un_atrasado_corregido_antes_queda_para_revisar(db: Session, gbp: Gbp) -> None:
    gbp.alta(100, hace(days=60), cambio=hace(days=5), **CONTACTO)
    editado_antes(db, hace(days=30), cust_city="Corregida", cust_zip="1000", sm_id=1)
    resultado = completo(db)
    assert resultado["clientes_a_revisar"] == [100]
    assert (cliente(db, 100).cust_city, correcciones(db)["cust_city"].valor_gbp) == ("Corregida", "Ciudad GBP")


def test_la_ficha_muestra_las_correcciones_reemplazadas(db: Session, gbp: Gbp, traido: None) -> None:
    db.execute(text("UPDATE usuarios SET nombre = 'Ana' WHERE id = 7"))
    db.commit()
    assert editar(db, cust_city="Corregida", cust_zip="9999").correcciones_reemplazadas == []
    gbp.editar(100, despues(), cust_city="Nueva")
    por_cambios(db)
    (reemplazada,) = editar(db).correcciones_reemplazadas
    assert reemplazada.model_dump(exclude={"editado_el", "reemplazada_el"}) == {
        "campo": "cust_city",
        "valor": "Corregida",
        "valor_gbp_nuevo": "Nueva",
        "editado_por": "Ana",
    }
