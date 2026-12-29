"""`odoo.clientes`: retries the Odoo partner of customers created in GBP whose Odoo step failed (cargador-clientes S7:
"Odoo fails -> pending-to-Odoo retry, never duplicated in GBP"), and confirms with a live GBP read the creates whose
GBP answer was lost (S11). GBP and Odoo are faked. Invented customers."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Iterator
from unittest.mock import patch

import pytest

from app.models.cliente_contacto import ClienteVendedor
from app.models.notificacion import Notificacion
from app.models.odoo_cliente import (
    ALTA_EN_CURSO,
    ALTA_INCIERTA,
    ODOO_CREADO,
    ODOO_PENDIENTE,
    AltaClienteEnCurso,
    OdooCliente,
)
from app.models.tb_customer import TBCustomer
from app.core.config import settings
from app.services.odoo import clientes as partner
from app.services.odoo import on_choice, own_key
from app.services.odoo.credenciales import PERMISO_GESTIONAR, SinCredencialOdoo
from app.services.odoo.rpc import Identidad, OdooCredencialesInvalidas
from app.workers.context import WorkerContext
from app.workers.handlers import odoo_clientes
from app.workers.handlers.odoo_clientes import MAX_INTENTOS, OdooClientesHandler
from app.workers.registry import REGISTRY
from app.services.erp_worker_client import ERPWorkerClient
from tests.api.endpoints.test_clientes_alta import FakeErp
from tests.services.odoo.test_odoo_clientes_partner import FakeOdoo, instalar

MODULO = "app.workers.handlers.odoo_clientes.get_background_db"


class _Sesiones:
    """`get_background_db` over the test session: commit on success, roll back on error, like the real one."""

    def __init__(self, db) -> None:
        self.db = db

    @contextmanager
    def __call__(self) -> Iterator:
        try:
            yield self.db
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise


def _ctx(segundos: int = 30) -> WorkerContext:
    return WorkerContext(deadline=datetime.now(UTC) + timedelta(seconds=segundos))


def _pendiente(db, cust_id: int, intentos: int = 0, vence: timedelta = timedelta(minutes=-1)) -> OdooCliente:
    fila = OdooCliente.desde_gbp(
        cust_id,
        origen="alta",
        nombre="Cliente Inventado",
        documento_tipo="DNI",
        documento="12345678",
        email="cliente@example.com",
        odoo_intentos=intentos,
        odoo_proximo_intento_el=datetime.now(UTC) + vence,
    )
    db.add(fila)
    db.commit()
    return fila


def _avisos(db) -> list[Notificacion]:
    return db.query(Notificacion).filter(Notificacion.tipo == partner.TIPO_AVISO).all()


@pytest.fixture()
def admin_odoo(admin_user, rol_admin, grant_permiso):
    grant_permiso(rol_admin, PERMISO_GESTIONAR)
    return admin_user


def test_is_registered_notify_driven_with_a_one_minute_poll() -> None:
    assert odoo_clientes.handler in REGISTRY
    assert odoo_clientes.handler.name == "odoo.clientes"
    assert odoo_clientes.handler.channels == (partner.CANAL,) == ("odoo_clientes",)
    assert odoo_clientes.handler.interval == timedelta(minutes=1)
    assert odoo_clientes.handler.run_at_local is None


def test_drains_a_due_pending_customer(db, monkeypatch) -> None:
    odoo = instalar(monkeypatch, FakeOdoo(nuevo_id=901))
    _pendiente(db, 427_910, intentos=2)

    with patch(MODULO, _Sesiones(db)):
        resultado = OdooClientesHandler().run(_ctx())

    assert resultado.success and resultado.detail == {"created": 1, "failed": 0}
    fila = db.get(OdooCliente, 427_910)
    assert (fila.odoo_estado, fila.odoo_partner_id, fila.odoo_ultimo_error) == (ODOO_CREADO, 901, None)
    assert odoo.metodos() == ["res.partner.search", "res.partner.create"]
    assert odoo.llamadas[1][3][0]["ref"] == "427910"


def test_not_due_created_or_exhausted_rows_are_left_alone(db, monkeypatch) -> None:
    odoo = instalar(monkeypatch)
    _pendiente(db, 427_911, vence=timedelta(minutes=10))
    _pendiente(db, 427_912, intentos=MAX_INTENTOS)
    hecho = _pendiente(db, 427_913)
    hecho.marcar_odoo_creado(50)
    db.commit()

    with patch(MODULO, _Sesiones(db)):
        resultado = OdooClientesHandler().run(_ctx())

    assert resultado.detail == {"created": 0, "failed": 0}
    assert odoo.llamadas == []


def test_failure_backs_off_and_records_only_type_and_operation(db, monkeypatch) -> None:
    instalar(monkeypatch, FakeOdoo(fallar=("create",)))
    _pendiente(db, 427_914, intentos=2)
    antes = datetime.now(UTC)

    with patch(MODULO, _Sesiones(db)):
        resultado = OdooClientesHandler().run(_ctx())

    assert resultado.success and resultado.detail == {"created": 0, "failed": 1}
    fila = db.get(OdooCliente, 427_914)
    assert (fila.odoo_estado, fila.odoo_intentos) == (ODOO_PENDIENTE, 3)
    assert fila.odoo_ultimo_error == "OdooNoResponde res.partner.create"
    proximo = fila.odoo_proximo_intento_el
    proximo = proximo if proximo.tzinfo else proximo.replace(tzinfo=UTC)
    assert proximo >= antes + timedelta(minutes=8) - timedelta(seconds=5)
    assert _avisos(db) == []


def test_the_last_attempt_rings_the_bell_once(db, monkeypatch, admin_odoo) -> None:
    instalar(monkeypatch, FakeOdoo(fallar=("search",)))
    _pendiente(db, 427_915, intentos=MAX_INTENTOS - 1)

    with patch(MODULO, _Sesiones(db)):
        OdooClientesHandler().run(_ctx())
        OdooClientesHandler().run(_ctx())

    fila = db.get(OdooCliente, 427_915)
    assert fila.odoo_intentos == MAX_INTENTOS
    avisos = _avisos(db)
    assert len(avisos) == 1
    assert avisos[0].user_id == admin_odoo.id
    assert "427915" in avisos[0].mensaje
    assert "Cliente Inventado" not in avisos[0].mensaje and "12345678" not in avisos[0].mensaje


def test_skips_when_the_system_operator_is_not_configured(db, monkeypatch) -> None:
    odoo = instalar(monkeypatch, configurado=False)
    _pendiente(db, 427_916)

    with patch(MODULO, _Sesiones(db)):
        resultado = OdooClientesHandler().run(_ctx())

    assert resultado.success and resultado.detail == {"skipped": "not configured"}
    assert odoo.llamadas == []
    assert db.get(OdooCliente, 427_916).odoo_intentos == 0


def test_stops_at_the_deadline(db, monkeypatch) -> None:
    odoo = instalar(monkeypatch)
    _pendiente(db, 427_917)

    with patch(MODULO, _Sesiones(db)):
        resultado = OdooClientesHandler().run(_ctx(segundos=-1))

    assert resultado.detail == {"created": 0, "failed": 0}
    assert odoo.llamadas == []


# --- confirming creates whose GBP answer was lost (S11) ------------------------------------------------------------

NUEVO = 427_930
DOCUMENTO = "12345678"


def _datos() -> dict:
    return {
        "documento_tipo": "DNI",
        "documento": DOCUMENTO,
        "nombre": "Cliente Inventado",
        "condicion_fiscal_id": 2,
        "condicion_fiscal": "Consumidor Final",
        "direccion": "Calle Falsa 123",
        "localidad": None,
        "codigo_postal": None,
        "provincia_id": None,
        "provincia": None,
        "telefono": "11 0000-0000",
        "email": "cliente@example.com",
        # The seller whose GBP web-service user made the create (gbp-ws-vendedores S8).
        "sm_id": 7,
    }


def _reclamo(
    db,
    estado: str = ALTA_INCIERTA,
    hace: timedelta = timedelta(minutes=5),
    vence: timedelta | None = timedelta(minutes=-1),
    usuario_id: int | None = None,
    datos: dict | None = None,
) -> None:
    creado = datetime.now(UTC) - hace
    db.add(
        AltaClienteEnCurso(
            documento=DOCUMENTO,
            estado=estado,
            datos=_datos() if datos is None else datos,
            creado_por_usuario_id=usuario_id,
            creado_el=creado,
            actualizado_el=creado,
            proximo_intento_el=None if vence is None else datetime.now(UTC) + vence,
        )
    )
    db.commit()


def _utc(valor: datetime) -> datetime:
    return valor if valor.tzinfo else valor.replace(tzinfo=UTC)


def _avisos_alta(db) -> list[Notificacion]:
    return db.query(Notificacion).filter(Notificacion.tipo == odoo_clientes.TIPO_AVISO_ALTA).all()


@pytest.fixture()
def erp(monkeypatch, db) -> FakeErp:
    """The live GBP read; records whether a transaction was open while it was awaited (it must never be)."""
    fake = FakeErp()
    fake.transacciones = []
    original = fake.__call__

    async def leer(script_label: str, params: dict | None = None) -> list[dict]:
        fake.transacciones.append(db.in_transaction())
        return await original(script_label, params)

    # A plain function on the class would be bound and get the client as its first argument.
    monkeypatch.setattr(ERPWorkerClient, "_fetch", staticmethod(leer))
    return fake


def _fila_gbp(cust_id: int, documento: str = DOCUMENTO, sm_id: int | None = 7) -> dict:
    return {
        "comp_id": 1,
        "cust_id": cust_id,
        "cust_taxNumber": documento,
        "cust_name": "CLIENTE INVENTADO",
        "sm_id": sm_id,
    }


def test_a_lost_create_found_in_gbp_is_saved_and_its_odoo_partner_made(db, monkeypatch, erp, active_user) -> None:
    odoo = instalar(monkeypatch, FakeOdoo(nuevo_id=902))
    _reclamo(db, usuario_id=active_user.id)
    erp.filas = [_fila_gbp(NUEVO), _fila_gbp(5, "20-99999999-9")]

    with patch(MODULO, _Sesiones(db)):
        resultado = OdooClientesHandler().run(_ctx())

    assert resultado.success
    assert resultado.detail["gbp"] == {"confirmadas": 1, "ausentes": 0, "pendientes": 0, "a_revisar": 0}
    assert resultado.detail["created"] == 1
    assert erp.transacciones == [False]
    script, params = erp.llamadas[0]
    assert script == "scriptCustomer" and set(params) == {"lastUpdate"}
    desde = datetime.strptime(params["lastUpdate"], "%Y-%m-%d %H:%M:%S")
    # From the claim's creation (5 minutes ago) minus a full day of margin (clock skew), in local time.
    assert 24 * 3600 + 4 * 60 <= (datetime.now() - desde).total_seconds() <= 24 * 3600 + 6 * 60
    fila = db.get(OdooCliente, NUEVO)
    assert (fila.origen, fila.creado_por_usuario_id, fila.nombre, fila.documento) == (
        "alta",
        active_user.id,
        "Cliente Inventado",
        DOCUMENTO,
    )
    assert (fila.odoo_estado, fila.odoo_partner_id) == (ODOO_CREADO, 902)
    assert odoo.llamadas[1][3][0]["ref"] == str(NUEVO)
    espejo = db.query(TBCustomer).filter(TBCustomer.comp_id == 1, TBCustomer.cust_id == NUEVO).one()
    assert (espejo.cust_name, espejo.cust_taxnumber, espejo.tnt_id, espejo.cust_address) == (
        "Cliente Inventado",
        DOCUMENTO,
        5,
        "Calle Falsa 123",
    )
    assert db.query(AltaClienteEnCurso).count() == 0


def test_a_claim_saved_before_sellers_is_confirmed_by_document_alone(db, monkeypatch, erp) -> None:
    """A claim left by a create made before gbp-ws-vendedores has no seller: it keeps the old rule."""
    instalar(monkeypatch)
    datos = _datos()
    del datos["sm_id"]
    _reclamo(db, datos=datos)
    erp.filas = [_fila_gbp(NUEVO, sm_id=3)]

    with patch(MODULO, _Sesiones(db)):
        resultado = OdooClientesHandler().run(_ctx())

    assert resultado.detail["gbp"]["confirmadas"] == 1
    assert db.get(OdooCliente, NUEVO) is not None


def test_a_lost_create_keeps_its_real_seller_in_pricing(db, monkeypatch, erp, active_user) -> None:
    """Owner 17/12: GBP gives the customer the webhook base's "Pricing" seller (99 here); the claimed seller (7) is
    kept in Pricing, assigned by whoever made the create."""
    instalar(monkeypatch)
    _reclamo(db, usuario_id=active_user.id)
    erp.filas = [_fila_gbp(NUEVO, sm_id=99)]

    with patch(MODULO, _Sesiones(db)):
        resultado = OdooClientesHandler().run(_ctx())

    assert resultado.detail["gbp"]["confirmadas"] == 1
    vendedor = db.get(ClienteVendedor, NUEVO)
    assert (vendedor.sm_id, vendedor.asignado_por) == (7, active_user.id)
    assert db.query(TBCustomer).filter(TBCustomer.cust_id == NUEVO).one().sm_id is None


def test_a_lost_create_is_saved_pending_to_odoo_when_odoo_is_not_configured(db, monkeypatch, erp) -> None:
    instalar(monkeypatch, configurado=False)
    _reclamo(db)
    erp.filas = [_fila_gbp(NUEVO)]

    with patch(MODULO, _Sesiones(db)):
        resultado = OdooClientesHandler().run(_ctx())

    assert resultado.detail["skipped"] == "not configured"
    assert resultado.detail["gbp"]["confirmadas"] == 1
    assert db.get(OdooCliente, NUEVO).odoo_estado == ODOO_PENDIENTE
    assert db.query(AltaClienteEnCurso).count() == 0


def test_not_found_yet_backs_off_and_keeps_the_document_blocked(db, monkeypatch, erp) -> None:
    instalar(monkeypatch)
    _reclamo(db, hace=timedelta(minutes=5))
    erp.filas = []
    antes = datetime.now(UTC)

    with patch(MODULO, _Sesiones(db)):
        resultado = OdooClientesHandler().run(_ctx())

    assert resultado.detail["gbp"]["pendientes"] == 1
    reclamo = db.query(AltaClienteEnCurso).one()
    assert (reclamo.estado, reclamo.intentos, reclamo.ultimo_error) == (ALTA_INCIERTA, 1, None)
    assert _utc(reclamo.proximo_intento_el) >= antes + timedelta(minutes=2) - timedelta(seconds=5)
    assert db.query(OdooCliente).count() == 0


def test_not_found_after_the_absence_period_releases_the_document(db, monkeypatch, erp) -> None:
    instalar(monkeypatch)
    _reclamo(db, hace=timedelta(minutes=31))
    erp.filas = []

    with patch(MODULO, _Sesiones(db)):
        resultado = OdooClientesHandler().run(_ctx())

    assert resultado.detail["gbp"]["ausentes"] == 1
    assert db.query(AltaClienteEnCurso).count() == 0
    assert db.query(OdooCliente).count() == 0


@pytest.mark.parametrize(
    "fila",
    [
        {"error": "No se encontró el tag result"},  # a SOAP fault or an expired token, with HTTP 200
        {"raw": "<soap:Fault>...</soap:Fault>"},
        {"Column1": "-9"},
        {"cust_id": "", "cust_taxNumber": DOCUMENTO},
        "texto suelto",
    ],
    ids=["error", "raw", "column1", "no-id", "text"],
)
def test_an_answer_that_is_not_gbps_customers_never_releases_the_document(db, monkeypatch, erp, fila) -> None:
    """Review #2829 R4-1: read as "GBP has no such customer", it would free the document for a second GBP customer."""
    instalar(monkeypatch)
    _reclamo(db, hace=timedelta(minutes=31))
    erp.filas = [_fila_gbp(5, "20-99999999-9"), fila]

    with patch(MODULO, _Sesiones(db)):
        resultado = OdooClientesHandler().run(_ctx())

    assert resultado.detail["gbp"] == {"confirmadas": 0, "ausentes": 0, "pendientes": 1, "a_revisar": 0}
    reclamo = db.query(AltaClienteEnCurso).one()
    assert (reclamo.estado, reclamo.intentos, reclamo.ultimo_error) == (ALTA_INCIERTA, 1, "LecturaGbpInvalida")
    assert _utc(reclamo.proximo_intento_el) > datetime.now(UTC)


@pytest.mark.parametrize("desfase", [timedelta(hours=-23), timedelta(hours=-3), timedelta(hours=3)])
def test_a_clock_skew_with_gbp_never_releases_a_customer_gbp_created(db, monkeypatch, desfase) -> None:
    """Verify #2717: GBP filters `lastUpdate` on ITS clock. With GBP up to a day behind (or ahead), the customer it
    created must still be found, never released after the absence period (a duplicate on the next create)."""
    instalar(monkeypatch)
    _reclamo(db, hace=timedelta(minutes=31))
    # GBP stamped the customer right after the claim, on its own (skewed) local clock.
    cambiado_en_gbp = (datetime.now() - timedelta(minutes=30) + desfase).replace(microsecond=0)
    pedidos: list[str] = []

    async def leer(script_label: str, params: dict | None = None) -> list[dict]:
        desde = datetime.strptime((params or {})["lastUpdate"], "%Y-%m-%d %H:%M:%S")
        pedidos.append(params["lastUpdate"])
        return [_fila_gbp(NUEVO)] if cambiado_en_gbp >= desde else []

    monkeypatch.setattr(ERPWorkerClient, "_fetch", staticmethod(leer))

    with patch(MODULO, _Sesiones(db)):
        resultado = OdooClientesHandler().run(_ctx())

    assert len(pedidos) == 1
    assert resultado.detail["gbp"]["confirmadas"] == 1
    assert resultado.detail["gbp"]["ausentes"] == 0
    assert db.get(OdooCliente, NUEVO) is not None
    assert db.query(AltaClienteEnCurso).count() == 0


def test_a_read_failure_backs_off_with_the_error_type_only(db, monkeypatch, erp) -> None:
    instalar(monkeypatch)
    _reclamo(db)
    erp.filas = RuntimeError("gbp-parser caído con datos 12345678")

    with patch(MODULO, _Sesiones(db)):
        resultado = OdooClientesHandler().run(_ctx())

    assert resultado.success and resultado.detail["gbp"]["pendientes"] == 1
    reclamo = db.query(AltaClienteEnCurso).one()
    assert (reclamo.estado, reclamo.intentos, reclamo.ultimo_error) == (ALTA_INCIERTA, 1, "RuntimeError")
    assert _utc(reclamo.proximo_intento_el) > datetime.now(UTC)


@pytest.mark.parametrize(
    "filas",
    [
        [_fila_gbp(NUEVO), _fila_gbp(NUEVO + 1, "12.345.678")],
        # The one match is a number Pricing already holds.
        [_fila_gbp(427_940)],
    ],
    ids=["several", "held"],
)
def test_ambiguous_matches_ring_the_bell_once_and_stop(db, monkeypatch, erp, admin_odoo, filas) -> None:
    instalar(monkeypatch)
    db.add(OdooCliente.desde_gbp(427_940, origen="backfill", nombre="Otro", documento_tipo="DNI", documento="1"))
    db.commit()
    _reclamo(db)
    erp.filas = filas

    with patch(MODULO, _Sesiones(db)):
        resultado = OdooClientesHandler().run(_ctx())
        OdooClientesHandler().run(_ctx())

    assert resultado.detail["gbp"]["a_revisar"] == 1
    assert len(erp.llamadas) == 1
    reclamo = db.query(AltaClienteEnCurso).one()
    assert (reclamo.estado, reclamo.proximo_intento_el) == (ALTA_INCIERTA, None)
    assert db.query(OdooCliente).count() == 1
    avisos = _avisos_alta(db)
    assert len(avisos) == 1
    assert avisos[0].user_id == admin_odoo.id
    for fila in filas:
        assert str(fila["cust_id"]) in avisos[0].mensaje
    assert "DNI" in avisos[0].mensaje
    for dato in (DOCUMENTO, "12.345.678", "Cliente Inventado", "CLIENTE INVENTADO"):
        assert dato not in avisos[0].mensaje


def test_a_stale_create_in_progress_is_checked_and_a_fresh_one_is_left_alone(db, monkeypatch, erp) -> None:
    instalar(monkeypatch)
    _reclamo(db, estado=ALTA_EN_CURSO, hace=timedelta(minutes=2), vence=None)

    with patch(MODULO, _Sesiones(db)):
        OdooClientesHandler().run(_ctx())

    assert erp.llamadas == []
    assert db.query(AltaClienteEnCurso).one().estado == ALTA_EN_CURSO

    db.query(AltaClienteEnCurso).update({"creado_el": datetime.now(UTC) - timedelta(minutes=11)})
    db.commit()
    erp.filas = [_fila_gbp(NUEVO)]

    with patch(MODULO, _Sesiones(db)):
        resultado = OdooClientesHandler().run(_ctx())

    assert resultado.detail["gbp"]["confirmadas"] == 1
    assert len(erp.llamadas) == 1
    assert db.get(OdooCliente, NUEVO) is not None
    assert db.query(AltaClienteEnCurso).count() == 0


def test_a_claim_not_due_yet_is_left_alone(db, monkeypatch, erp) -> None:
    instalar(monkeypatch)
    _reclamo(db, vence=timedelta(minutes=10))

    with patch(MODULO, _Sesiones(db)):
        resultado = OdooClientesHandler().run(_ctx())

    assert "gbp" not in resultado.detail
    assert erp.llamadas == []
    assert db.query(AltaClienteEnCurso).one().intentos == 0


def test_a_claim_with_text_longer_than_pricings_columns_is_saved_cut(db, monkeypatch, erp) -> None:
    """Claims taken before the form limited the lengths (review #2829 R5-2): GBP has the whole text."""
    instalar(monkeypatch)
    _reclamo(db, datos={**_datos(), "codigo_postal": "1" * 30, "telefono": "2" * 130})
    erp.filas = [_fila_gbp(NUEVO)]

    with patch(MODULO, _Sesiones(db)):
        resultado = OdooClientesHandler().run(_ctx())

    assert resultado.detail["gbp"]["confirmadas"] == 1
    fila = db.get(OdooCliente, NUEVO)
    assert (fila.codigo_postal, fila.telefono) == ("1" * 20, "2" * 100)


def test_a_customer_that_cannot_be_saved_backs_off_and_rings_the_bell_once(db, monkeypatch, erp, admin_odoo) -> None:
    """GBP has the customer but saving it here always fails: never a silent retry every five minutes."""
    instalar(monkeypatch)
    _reclamo(db)
    db.query(AltaClienteEnCurso).update({"intentos": odoo_clientes.MAX_INTENTOS - 1})
    db.commit()
    erp.filas = [_fila_gbp(NUEVO)]

    def falla(*_args, **_kwargs):
        raise ValueError("Cliente Inventado")

    monkeypatch.setattr(odoo_clientes.servicio_alta, "agregar_cliente", falla)

    for _ in range(2):
        with patch(MODULO, _Sesiones(db)):
            OdooClientesHandler().run(_ctx())
        db.query(AltaClienteEnCurso).update({"proximo_intento_el": datetime.now(UTC) - timedelta(minutes=1)})
        db.commit()

    reclamo = db.query(AltaClienteEnCurso).one()
    assert (reclamo.estado, reclamo.ultimo_error) == (ALTA_INCIERTA, "ValueError")
    assert reclamo.intentos == odoo_clientes.MAX_INTENTOS + 1
    assert reclamo.datos["gbp_cust_id"] == NUEVO
    (aviso,) = _avisos_alta(db)
    assert "ValueError" in aviso.mensaje
    assert DOCUMENTO not in aviso.mensaje and "Cliente Inventado" not in aviso.mensaje


def test_a_long_failing_claim_keeps_its_six_hour_backoff() -> None:
    assert odoo_clientes.backoff(5000) == timedelta(hours=6)


@pytest.mark.parametrize("filas", [[], [_fila_gbp(777)]], ids=["empty", "another-customer"])
def test_a_create_gbp_confirmed_is_never_released_nor_taken_for_another(db, monkeypatch, erp, filas) -> None:
    """The local save failed after GBP gave the number (review #2834 A1): a valid read without it settles nothing."""
    instalar(monkeypatch)
    _reclamo(db, hace=timedelta(hours=2), datos={**_datos(), "gbp_cust_id": NUEVO})
    erp.filas = filas

    with patch(MODULO, _Sesiones(db)):
        resultado = OdooClientesHandler().run(_ctx())

    assert resultado.detail["gbp"]["pendientes"] == 1
    reclamo = db.query(AltaClienteEnCurso).one()
    assert (reclamo.estado, reclamo.intentos, reclamo.ultimo_error) == (ALTA_INCIERTA, 1, "ClienteNoVisibleEnGbp")
    assert _utc(reclamo.proximo_intento_el) > datetime.now(UTC)
    assert db.query(OdooCliente).count() == 0


def test_a_create_gbp_confirmed_is_saved_with_its_number_among_several(db, monkeypatch, erp) -> None:
    instalar(monkeypatch)
    _reclamo(db, datos={**_datos(), "gbp_cust_id": NUEVO})
    erp.filas = [_fila_gbp(777), _fila_gbp(NUEVO)]

    with patch(MODULO, _Sesiones(db)):
        resultado = OdooClientesHandler().run(_ctx())

    assert resultado.detail["gbp"]["confirmadas"] == 1
    assert [c.pricing_cust_id for c in db.query(OdooCliente)] == [NUEVO]
    assert db.query(AltaClienteEnCurso).count() == 0


def test_a_claim_renewed_while_gbp_was_read_is_left_alone(db, monkeypatch, erp) -> None:
    """A person released the document and a new create took it during the worker's read (review #2834 A2)."""
    instalar(monkeypatch)
    _reclamo(db, hace=timedelta(hours=2))
    original = odoo_clientes._leer_gbp

    def leer(documento, creado_el):
        encontrados = original(documento, creado_el)
        db.query(AltaClienteEnCurso).delete()
        _reclamo(db, hace=timedelta(hours=1))
        return encontrados

    monkeypatch.setattr(odoo_clientes, "_leer_gbp", leer)

    with patch(MODULO, _Sesiones(db)):
        resultado = OdooClientesHandler().run(_ctx())

    assert "gbp" not in resultado.detail
    assert db.query(AltaClienteEnCurso).count() == 1


# --- With the key of who created it ---------------------------------------------------------------------------------


def _con_claves(monkeypatch, claves: dict[int, int]) -> None:
    def identidad(db, usuario) -> Identidad:
        if usuario.id not in claves:
            raise SinCredencialOdoo("no Odoo key")
        return Identidad(claves[usuario.id], "clave-de-prueba-no-real")

    monkeypatch.setattr(own_key, "identidad_de", identidad)
    monkeypatch.setattr(settings, "ODOO_SALES_OWN_KEYS_ON", True)


@pytest.mark.parametrize(
    ("created_by_a_person", "calls"),
    # Those of Tienda Nube have no person.
    [(True, [(31, "pricing_new_customer")]), (False, [(7, "search"), (7, "create")])],
)
def test_it_goes_with_the_key_of_who_created_it(db, monkeypatch, active_user, created_by_a_person, calls) -> None:
    odoo = instalar(monkeypatch, FakeOdoo(nuevo_id=901))
    _con_claves(monkeypatch, {active_user.id: 31})
    monkeypatch.setattr(partner, "get_background_db", _Sesiones(db))
    fila = _pendiente(db, 427_990)
    fila.creado_por_usuario_id = active_user.id if created_by_a_person else None

    with patch(MODULO, _Sesiones(db)):
        assert OdooClientesHandler().run(_ctx()).detail == {"created": 1, "failed": 0}

    assert [(quien.uid, metodo) for quien, _, metodo, _, _ in odoo.llamadas] == calls
    assert fila.odoo_partner_id == 901


def _run(db, monkeypatch, fila) -> dict:
    monkeypatch.setattr(partner, "get_background_db", _Sesiones(db))
    with patch(MODULO, _Sesiones(db)):
        detail = OdooClientesHandler().run(_ctx()).detail
    db.refresh(fila)
    return detail


def _due(db, fila) -> None:
    fila.odoo_proximo_intento_el = datetime.now(UTC) - timedelta(minutes=1)
    db.flush()


def test_a_key_that_stops_working_meanwhile_waits_for_the_same_person(db, monkeypatch, active_user, admin_odoo) -> None:
    odoo = instalar(monkeypatch, FakeOdoo(nuevo_id=901))
    keys: dict[int, int] = {}
    _con_claves(monkeypatch, keys)
    fila = _pendiente(db, 427_990, intentos=MAX_INTENTOS - 1)
    fila.creado_por_usuario_id = active_user.id

    for _ in range(3):  # it never gives up, and is told once
        assert _run(db, monkeypatch, fila) == {"created": 0, "failed": 1}
        wait = fila.odoo_proximo_intento_el.replace(tzinfo=UTC) - datetime.now(UTC)
        assert timedelta(minutes=9) < wait <= partner.WITHOUT_KEY_WAIT
        _due(db, fila)
    assert (odoo.llamadas, fila.odoo_intentos, len(_avisos(db))) == ([], MAX_INTENTOS - 1, 1)
    assert "a su nombre" in on_choice._REASONS[fila.odoo_ultimo_error]

    keys[active_user.id] = 31
    assert _run(db, monkeypatch, fila) == {"created": 1, "failed": 0}
    assert [(quien.uid, metodo) for quien, _, metodo, _, _ in odoo.llamadas] == [(31, "pricing_new_customer")]
    assert fila.odoo_partner_id == 901


def test_a_key_that_odoo_refuses_and_cannot_be_renewed_waits_too(db, monkeypatch, active_user, admin_odoo) -> None:
    odoo = instalar(monkeypatch)
    _con_claves(monkeypatch, {active_user.id: 31})
    used: list[int] = []

    def refuse(identidad, *args, **kwargs) -> None:
        used.append(identidad.uid)
        raise OdooCredencialesInvalidas("res.partner.pricing_new_customer", "demo")

    monkeypatch.setattr(odoo, "execute_kw", refuse)
    monkeypatch.setattr(own_key, "renovar_clave", lambda db, usuario: False)
    fila = _pendiente(db, 427_990)
    fila.creado_por_usuario_id = active_user.id

    assert _run(db, monkeypatch, fila) == {"created": 0, "failed": 1}
    assert (used, fila.odoo_estado, fila.odoo_intentos, len(_avisos(db))) == ([31], ODOO_PENDIENTE, 0, 1)


def test_one_of_a_person_is_tried_after_the_bell_because_the_load_leaves_it(
    db, monkeypatch, active_user, admin_odoo
) -> None:
    odoo = instalar(monkeypatch, FakeOdoo(nuevo_id=901, fallar=("pricing_new_customer",)))
    _con_claves(monkeypatch, {active_user.id: 31})
    fila = _pendiente(db, 427_990, intentos=MAX_INTENTOS - 1)
    fila.creado_por_usuario_id = active_user.id
    for _ in range(2):
        assert _run(db, monkeypatch, fila) == {"created": 0, "failed": 1}
        _due(db, fila)
    (notice,) = _avisos(db)
    assert "Se sigue intentando" in notice.mensaje
    odoo.fallar = ()
    assert _run(db, monkeypatch, fila) == {"created": 1, "failed": 0}
