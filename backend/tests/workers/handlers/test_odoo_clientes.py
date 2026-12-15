"""`odoo.clientes`: retries the Odoo partner of customers created in GBP whose Odoo step failed (cargador-clientes S7:
"Odoo fails -> pending-to-Odoo retry, never duplicated in GBP"). Odoo is faked. Invented customers."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Iterator
from unittest.mock import patch

import pytest

from app.models.notificacion import Notificacion
from app.models.odoo_cliente import ODOO_CREADO, ODOO_PENDIENTE, OdooCliente
from app.services.odoo import clientes as partner
from app.services.odoo.credenciales import PERMISO_GESTIONAR
from app.workers.context import WorkerContext
from app.workers.handlers import odoo_clientes
from app.workers.handlers.odoo_clientes import MAX_INTENTOS, OdooClientesHandler
from app.workers.registry import REGISTRY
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
    return db.query(Notificacion).filter(Notificacion.tipo == odoo_clientes.TIPO_AVISO).all()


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
