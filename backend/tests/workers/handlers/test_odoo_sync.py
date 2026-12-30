"""`odoo_sync_usuario` (queue drain with backoff and one bell notice) and `odoo_reconcile` (nightly drift)."""

from __future__ import annotations

import json
import logging
from contextlib import contextmanager
from datetime import UTC, datetime, time, timedelta
from typing import Iterator
from unittest.mock import patch

import pytest

from app.core.config import settings
from app.models.notificacion import Notificacion, SeveridadNotificacion
from app.models.odoo_credencial import OdooCredencial, OdooSyncPendiente
from app.services.odoo import sync
from app.services.odoo.credenciales import PERMISO_GESTIONAR, PERMISO_USAR
from app.workers.context import WorkerContext
from app.workers.handlers import odoo_sync
from app.workers.handlers.odoo_sync import MAX_INTENTOS, OdooReconcileHandler, OdooSyncUsuarioHandler
from app.workers.registry import REGISTRY
from app.models.usuario import Usuario
from tests.services.odoo.test_odoo_p2_sync import (
    PROV_KEY,
    FakeBridge,
    crear_sistema,
    instalar_puente,
    nuevo_usuario,
    sin_claves,
)

MODULO = "app.workers.handlers.odoo_sync.get_background_db"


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


@pytest.fixture
def bridge(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeBridge]:
    yield from instalar_puente(monkeypatch)


@pytest.fixture
def sistema(db) -> Usuario:
    return crear_sistema(db)


@pytest.fixture
def con_permiso(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, PERMISO_USAR)


def _ctx() -> WorkerContext:
    return WorkerContext(deadline=datetime.now(UTC) + timedelta(seconds=30))


@pytest.fixture
def admin_odoo(db, admin_user, rol_admin, grant_permiso):
    grant_permiso(rol_admin, PERMISO_GESTIONAR)
    return admin_user


def _avisos(db, tipo: str) -> list[Notificacion]:
    return db.query(Notificacion).filter(Notificacion.tipo == tipo).all()


def test_both_handlers_are_registered() -> None:
    assert odoo_sync.sync_usuario in REGISTRY and odoo_sync.reconcile in REGISTRY
    assert odoo_sync.sync_usuario.name == "odoo_sync_usuario"
    assert odoo_sync.sync_usuario.channels == ("odoo_sync",)
    assert odoo_sync.sync_usuario.interval == timedelta(minutes=1)
    assert odoo_sync.sync_usuario.run_at_local is None
    assert odoo_sync.reconcile.name == "odoo_reconcile"
    assert odoo_sync.reconcile.channels == () and odoo_sync.reconcile.interval is None
    assert odoo_sync.reconcile.run_at_local == time(3, 20)


def test_the_stored_error_fits_the_300_char_column() -> None:
    """#2578 verify follow-up: odoo_sync_pendientes.ultimo_error is String(300); a long operation never overflows it."""
    largo = type("ErrorDeNombreLargo", (Exception,), {"operacion": "x" * 1000})()

    descripcion = odoo_sync._descripcion_error(largo)

    assert odoo_sync.ERROR_MAX == OdooSyncPendiente.__table__.c.ultimo_error.type.length == 300
    assert len(descripcion) == 300 and descripcion.startswith("ErrorDeNombreLargo x")


class TestCola:
    def test_success_syncs_and_removes_the_row(self, db, active_user, con_permiso, sistema, bridge: FakeBridge) -> None:
        sync.encolar(db, [active_user.id])
        db.commit()

        with patch(MODULO, _Sesiones(db)):
            resultado = OdooSyncUsuarioHandler().run(_ctx())

        assert resultado.success and resultado.detail == {"synced": 1, "failed": 0}
        assert db.get(OdooSyncPendiente, active_user.id) is None
        assert db.get(OdooCredencial, active_user.id).key_cifrada is not None

    def test_failure_counts_backs_off_and_stores_only_the_error_type(
        self, db, active_user, con_permiso, sistema, bridge: FakeBridge
    ) -> None:
        bridge.fallar["pricing_upsert_user"] = "odoo.exceptions.UserError"
        sync.encolar(db, [active_user.id])
        db.commit()
        antes = datetime.now(UTC)

        with patch(MODULO, _Sesiones(db)):
            resultado = OdooSyncUsuarioHandler().run(_ctx())

        db.expire_all()
        fila = db.get(OdooSyncPendiente, active_user.id)
        proximo = fila.proximo_intento_el.replace(tzinfo=UTC)
        assert resultado.detail == {"synced": 0, "failed": 1}
        assert fila.intentos == 1
        assert fila.ultimo_error == "OdooValidacion res.users.pricing_upsert_user"
        assert (
            antes + timedelta(minutes=2) - timedelta(seconds=5) <= proximo <= datetime.now(UTC) + timedelta(minutes=2)
        )
        assert db.get(OdooCredencial, active_user.id) is None
        assert _avisos(db, "odoo.sync_error") == []

    def test_backoff_is_capped_at_six_hours(self) -> None:
        assert odoo_sync.backoff(1) == timedelta(minutes=2)
        assert odoo_sync.backoff(7) == timedelta(minutes=128)
        assert odoo_sync.backoff(12) == timedelta(hours=6)

    def test_the_last_failure_sends_exactly_one_bell_notice(
        self, db, active_user, con_permiso, sistema, admin_odoo, bridge: FakeBridge
    ) -> None:
        bridge.fallar["pricing_upsert_user"] = "odoo.exceptions.UserError"
        sync.encolar(db, [active_user.id])
        db.query(OdooSyncPendiente).update({OdooSyncPendiente.intentos: MAX_INTENTOS - 1})
        db.commit()

        with patch(MODULO, _Sesiones(db)):
            OdooSyncUsuarioHandler().run(_ctx())
            db.query(OdooSyncPendiente).update({OdooSyncPendiente.proximo_intento_el: datetime.now(UTC)})
            db.commit()
            segunda = OdooSyncUsuarioHandler().run(_ctx())

        avisos = _avisos(db, "odoo.sync_error")
        assert [(a.user_id, a.severidad) for a in avisos] == [(admin_odoo.id, SeveridadNotificacion.CRITICAL)]
        assert active_user.username in avisos[0].mensaje and "OdooValidacion" in avisos[0].mensaje
        assert sin_claves(avisos[0].mensaje, bridge)
        assert segunda.detail == {"synced": 0, "failed": 0}  # the exhausted row is no longer claimed
        assert db.get(OdooSyncPendiente, active_user.id).intentos == MAX_INTENTOS

    def test_a_row_enqueued_again_during_processing_is_kept(
        self, db, active_user, con_permiso, sistema, bridge: FakeBridge
    ) -> None:
        sync.encolar(db, [active_user.id])
        db.commit()
        original = sync.sincronizar_usuario

        def y_reencolar(sesion, usuario_id: int, **kwargs) -> str:
            resultado = original(sesion, usuario_id, **kwargs)
            sesion.query(OdooSyncPendiente).update(
                {OdooSyncPendiente.encolado_el: datetime.now(UTC) + timedelta(seconds=1)}
            )
            return resultado

        with patch(MODULO, _Sesiones(db)), patch.object(odoo_sync.sync, "sincronizar_usuario", y_reencolar):
            OdooSyncUsuarioHandler().run(_ctx())

        assert db.get(OdooSyncPendiente, active_user.id) is not None

    def test_not_configured_skips_and_touches_nothing(
        self, db, active_user, con_permiso, bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "ODOO_PROVISION_KEY", None)
        sync.encolar(db, [active_user.id])
        db.commit()

        with patch(MODULO, _Sesiones(db)):
            resultado = OdooSyncUsuarioHandler().run(_ctx())

        assert resultado.success and resultado.detail == {"skipped": "not configured"}
        assert db.get(OdooSyncPendiente, active_user.id).intentos == 0
        assert bridge.llamadas == []

    def test_no_key_in_any_log_record(
        self,
        db,
        active_user,
        con_permiso,
        sistema,
        admin_odoo,
        bridge: FakeBridge,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        caplog.set_level(logging.DEBUG)
        sync.encolar(db, [active_user.id])
        db.commit()
        with patch(MODULO, _Sesiones(db)):
            OdooSyncUsuarioHandler().run(_ctx())
            bridge.fallar["pricing_issue_key"] = "odoo.exceptions.UserError"
            db.get(OdooCredencial, active_user.id).vence_el = datetime.now(UTC)
            sync.encolar(db, [active_user.id])
            db.commit()
            OdooSyncUsuarioHandler().run(_ctx())

        textos = [r.getMessage() for r in caplog.records] + [str(r.args) for r in caplog.records]
        textos += [str(f.ultimo_error) for f in db.query(OdooSyncPendiente).all()]
        assert caplog.records and PROV_KEY not in json.dumps(textos)
        assert all(sin_claves(t, bridge) for t in textos)


class TestConciliacion:
    def test_drift_is_enqueued_with_a_counts_only_notice(
        self, db, rol_ventas, con_permiso, sistema, admin_odoo, bridge: FakeBridge
    ) -> None:
        sin_gemelo = nuevo_usuario(db, rol_ventas, "singemelo")
        al_dia = nuevo_usuario(db, rol_ventas, "aldia")
        inactivo = nuevo_usuario(db, rol_ventas, "gemeloinactivo")
        por_vencer = nuevo_usuario(db, rol_ventas, "porvencer")
        dado_de_baja = nuevo_usuario(db, rol_ventas, "debaja")
        for usuario in (al_dia, inactivo, por_vencer, dado_de_baja):
            sync.sincronizar_usuario(db, usuario.id)
        dado_de_baja.activo = False  # disabled in Pricing, twin still active in Odoo
        bridge.gemelos[inactivo.id]["active"] = False
        db.get(OdooCredencial, por_vencer.id).vence_el = datetime.now(UTC) + timedelta(days=3)
        bridge.gemelos[4242] = {"odoo_user_id": 999, "active": True, "key": None, "expiration": None}
        db.commit()

        with patch(MODULO, _Sesiones(db)):
            resultado = OdooReconcileHandler().run(_ctx())

        encolados = {f.usuario_id for f in db.query(OdooSyncPendiente).all()}
        assert encolados == {sin_gemelo.id, inactivo.id, por_vencer.id, dado_de_baja.id, 4242}
        assert resultado.detail == {
            "twins": 5,
            "enqueued": 5,
            "sin_gemelo": 1,
            "gemelo_inactivo": 1,
            "clave": 1,
            "gemelo_sobrante": 2,
            "groups": 0,
        }
        avisos = _avisos(db, "odoo.reconcile_drift")
        assert [(a.user_id, a.severidad) for a in avisos] == [(admin_odoo.id, SeveridadNotificacion.WARNING)]
        assert "singemelo" not in avisos[0].mensaje and "1 sin cuenta en Odoo" in avisos[0].mensaje

    def test_no_drift_no_notice(self, db, active_user, con_permiso, sistema, admin_odoo, bridge: FakeBridge) -> None:
        sync.sincronizar_usuario(db, active_user.id)
        db.commit()

        with patch(MODULO, _Sesiones(db)):
            resultado = OdooReconcileHandler().run(_ctx())

        assert resultado.detail["enqueued"] == 0
        assert db.query(OdooSyncPendiente).count() == 0
        assert _avisos(db, "odoo.reconcile_drift") == []

    def test_groups_that_are_not_those_of_the_permissions_are_enqueued(
        self, db, rol_ventas, con_permiso, sistema, admin_odoo, bridge: FakeBridge
    ) -> None:
        right, less, more, foreign = (nuevo_usuario(db, rol_ventas, n) for n in ("right", "less", "more", "foreign"))
        for user in (right, less, more, foreign):
            sync.sincronizar_usuario(db, user.id)
        bridge.gemelos[less.id]["groups"] = []
        bridge.gemelos[more.id]["by_hand"] = ["pricing_bridge_invoice.group_invoices"]
        bridge.gemelos[foreign.id]["by_hand"] = ["purchase.group_purchase_manager"]
        db.commit()

        with patch(MODULO, _Sesiones(db)):
            result = OdooReconcileHandler().run(_ctx())

        # What Pricing never gives is told by the check, not corrected here.
        assert {row.usuario_id for row in db.query(OdooSyncPendiente)} == {less.id, more.id}
        assert result.detail["groups"] == 2
        assert "2 con otros grupos" in _avisos(db, "odoo.reconcile_drift")[0].mensaje

    def test_when_odoo_does_not_give_the_groups_the_rest_is_still_reconciled(
        self, db, rol_ventas, con_permiso, sistema, bridge: FakeBridge, caplog: pytest.LogCaptureFixture
    ) -> None:
        without_twin = nuevo_usuario(db, rol_ventas, "withouttwin")
        db.commit()
        bridge.fallar["get_external_id"] = "odoo.exceptions.AccessError"

        with patch(MODULO, _Sesiones(db)), caplog.at_level(logging.ERROR):
            result = OdooReconcileHandler().run(_ctx())

        assert result.success and [row.usuario_id for row in db.query(OdooSyncPendiente)] == [without_twin.id]
        assert "groups not read" in caplog.text

    def test_not_configured_skips(self, db, monkeypatch: pytest.MonkeyPatch, bridge: FakeBridge) -> None:
        monkeypatch.setattr(settings, "ODOO_PROVISION_UID", None)

        resultado = OdooReconcileHandler().run(_ctx())

        assert resultado.detail == {"skipped": "not configured"} and bridge.llamadas == []


class TestAtStart:
    """Owner, 30/12: who ALREADY has the permission must get the group, not only who gets it from now on."""

    def _run(self, db, handler: OdooSyncUsuarioHandler) -> dict:
        with patch(MODULO, _Sesiones(db)):
            return handler.run(_ctx()).detail

    @pytest.mark.parametrize(
        ("switch", "permission", "group"),
        [
            ("ODOO_SALES_OWN_KEYS_ON", "clientes.crear", "pricing_bridge_links.group_new_customers"),
            ("ODOO_CUSTOMER_EDITS_OWN_KEYS_ON", "clientes.editar", "pricing_bridge_links.group_edit_customers"),
        ],
    )
    def test_the_switch_reaches_who_already_had_the_permission(
        self,
        db,
        active_user,
        rol_ventas,
        con_permiso,
        grant_permiso,
        sistema,
        bridge: FakeBridge,
        monkeypatch,
        switch,
        permission,
        group,
    ) -> None:
        if switch != "ODOO_SALES_OWN_KEYS_ON":
            monkeypatch.setattr(settings, "ODOO_SALES_OWN_KEYS_ON", True)  # it needs that one
        grant_permiso(rol_ventas, permission)
        sync.sincronizar_usuario(db, active_user.id)
        db.commit()
        base = bridge.gemelos[active_user.id]["groups"]
        assert group not in base
        handler = OdooSyncUsuarioHandler()
        assert self._run(db, handler) == {"synced": 0, "failed": 0}

        monkeypatch.setattr(settings, switch, True)
        assert self._run(db, handler)["synced"] == 0  # only when it starts, not each minute
        assert self._run(db, OdooSyncUsuarioHandler()) == {"synced": 1, "failed": 0}
        assert bridge.gemelos[active_user.id]["groups"] == sorted([*base, group])
        assert self._run(db, OdooSyncUsuarioHandler())["synced"] == 0  # nothing left to correct

        monkeypatch.setattr(settings, switch, False)
        assert self._run(db, OdooSyncUsuarioHandler())["synced"] == 1
        assert bridge.gemelos[active_user.id]["groups"] == base

    def test_a_permission_given_by_a_migration_reaches_who_has_the_role(
        self, db, active_user, rol_ventas, con_permiso, grant_permiso, sistema, bridge: FakeBridge
    ) -> None:
        sync.sincronizar_usuario(db, active_user.id)
        grant_permiso(rol_ventas, sync.PERMISO_PROYECTOS)  # straight in the database: no screen, nothing enqueued
        db.commit()

        assert self._run(db, OdooSyncUsuarioHandler())["synced"] == 1
        assert "project.group_project_manager" in bridge.gemelos[active_user.id]["groups"]

    def test_it_is_tried_again_until_odoo_answers_and_never_stops_the_queue(
        self, db, active_user, con_permiso, sistema, bridge: FakeBridge
    ) -> None:
        sync.sincronizar_usuario(db, active_user.id)
        bridge.gemelos[active_user.id]["groups"] = []
        sync.encolar(db, [active_user.id])
        db.commit()
        bridge.fallar["pricing_list_users"] = "odoo.exceptions.AccessError"
        handler = OdooSyncUsuarioHandler()

        assert self._run(db, handler)["synced"] == 1  # the one that was waiting
        bridge.gemelos[active_user.id]["groups"] = []
        bridge.fallar.clear()
        assert self._run(db, handler)["synced"] == 1


def test_permission_codes_are_the_odoo_ones() -> None:
    assert PERMISO_USAR == "odoo.calendario_tareas" and PERMISO_GESTIONAR == "usuarios.gestionar_odoo"
