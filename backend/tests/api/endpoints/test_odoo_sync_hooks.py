"""Odoo P2 lifecycle hooks (study §4): every user/permission write enqueues `odoo_sync_usuario` for the users it
affects, and a disable or a permission removal erases the stored key at once. Odoo is NOT configured here: each
endpoint answers exactly as before (a Pricing save never fails because of Odoo) and nothing calls Odoo.
"""

from __future__ import annotations

from datetime import date
from typing import Iterator

import pytest

from app.core.config import settings
from app.models.odoo_credencial import OdooCredencial, OdooSyncPendiente
from app.models.rol import Rol
from app.models.usuario import Usuario
from app.services.odoo import rpc
from app.services.odoo.credenciales import PERMISO_USAR, guardar_credencial
from app.services.odoo.sync import PERMISO_PROYECTOS
from app.services.permisos_service import PermisosService
from tests.services.odoo.test_odoo_p2_sync import CLAVE_FERNET, nuevo_usuario

CLAVE_GEMELO = "twinkey-hook-0123456789abcdef0123456789abcdef"


@pytest.fixture(autouse=True)
def odoo_apagado(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Odoo off (no URL, no provisioning credential); only the at-rest cipher is set, to store a key."""
    monkeypatch.setattr(settings, "ODOO_URL", None)
    monkeypatch.setattr(settings, "ODOO_PROVISION_UID", None)
    monkeypatch.setattr(settings, "ODOO_PROVISION_KEY", None)
    monkeypatch.setattr(settings, "ODOO_CREDENTIALS_KEYS", CLAVE_FERNET)
    monkeypatch.setattr(rpc, "_cliente", None)
    yield


@pytest.fixture
def admin(db, admin_user, rol_admin, grant_permiso) -> Usuario:
    for codigo in ("admin.gestionar_permisos", "admin.gestionar_roles", "rrhh.gestionar"):
        grant_permiso(rol_admin, codigo)
    return admin_user


@pytest.fixture
def con_odoo(db, rol_ventas, grant_permiso) -> Usuario:
    """A VENTAS user (the role holds Odoo) with a stored twin key."""
    grant_permiso(rol_ventas, PERMISO_USAR)
    usuario = nuevo_usuario(db, rol_ventas, "conodoo")
    guardar_credencial(db, usuario.id, 100, CLAVE_GEMELO, None)
    db.commit()
    return usuario


def _encolados(db) -> set[int]:
    db.expire_all()
    return {f.usuario_id for f in db.query(OdooSyncPendiente).all()}


def _clave_borrada(db, usuario_id: int) -> bool:
    db.expire_all()
    fila = db.get(OdooCredencial, usuario_id)
    return fila.key_cifrada is None and fila.revocada_el is not None


def _rol(db, codigo: str) -> Rol:
    rol = Rol(codigo=codigo, nombre=codigo.title(), es_sistema=False, orden=5, activo=True)
    db.add(rol)
    db.flush()
    return rol


class TestUsuarios:
    def test_create_enqueues_the_new_user(self, client, db, admin, admin_auth_headers, rol_ventas, grant_permiso):
        grant_permiso(rol_ventas, PERMISO_USAR)

        r = client.post(
            "/api/usuarios",
            json={"username": "nuevo", "nombre": "Nuevo", "password": "Password123", "rol": "VENTAS"},
            headers=admin_auth_headers,
        )

        assert r.status_code == 200, r.text
        assert r.json()["username"] == "nuevo" and r.json()["activo"] is True
        assert _encolados(db) == {r.json()["id"]}

    def test_create_without_odoo_enqueues_nothing(self, client, db, admin, admin_auth_headers, rol_ventas):
        r = client.post(
            "/api/usuarios",
            json={"username": "nuevo2", "nombre": "Nuevo", "password": "Password123", "rol": "VENTAS"},
            headers=admin_auth_headers,
        )

        assert r.status_code == 200, r.text
        assert _encolados(db) == set()

    def test_disable_erases_the_key_at_once_and_enqueues(self, client, db, admin, admin_auth_headers, con_odoo):
        r = client.patch(f"/api/usuarios/{con_odoo.id}", json={"activo": False}, headers=admin_auth_headers)

        assert r.status_code == 200, r.text
        assert r.json()["activo"] is False
        assert _clave_borrada(db, con_odoo.id)
        assert _encolados(db) == {con_odoo.id}

    def test_role_change_away_from_odoo_erases_the_key(self, client, db, admin, admin_auth_headers, con_odoo):
        _rol(db, "DEPOSITO")
        db.commit()

        r = client.patch(f"/api/usuarios/{con_odoo.id}", json={"rol": "DEPOSITO"}, headers=admin_auth_headers)

        assert r.status_code == 200, r.text
        assert _clave_borrada(db, con_odoo.id)
        assert _encolados(db) == {con_odoo.id}

    def test_a_name_change_enqueues_nothing(self, client, db, admin, admin_auth_headers, con_odoo):
        r = client.patch(f"/api/usuarios/{con_odoo.id}", json={"nombre": "Otro"}, headers=admin_auth_headers)

        assert r.status_code == 200 and r.json()["nombre"] == "Otro"
        assert _encolados(db) == set()

    def test_delete_enqueues_the_deleted_user(self, client, db, admin, admin_auth_headers, con_odoo):
        usuario_id = con_odoo.id

        r = client.delete(f"/api/usuarios/{usuario_id}", headers=admin_auth_headers)

        assert r.status_code == 200 and r.json() == {"message": "Usuario eliminado"}
        assert db.get(Usuario, usuario_id) is None
        assert _encolados(db) == {usuario_id}

    def test_additional_role_with_odoo_enqueues(self, client, db, admin, admin_auth_headers, rol_ventas, grant_permiso):
        extra = _rol(db, "AGENDA")
        grant_permiso(extra, PERMISO_USAR)
        usuario = nuevo_usuario(db, rol_ventas, "conagenda")
        db.commit()

        r = client.put(
            f"/api/usuarios/{usuario.id}/roles-adicionales", json={"rol_ids": [extra.id]}, headers=admin_auth_headers
        )

        assert r.status_code == 200, r.text
        assert _encolados(db) == {usuario.id}


class TestPermisos:
    def test_override_removing_odoo_erases_the_key(self, client, db, admin, admin_auth_headers, con_odoo):
        r = client.post(
            "/api/permisos/override",
            json={"usuario_id": con_odoo.id, "permiso_codigo": PERMISO_USAR, "concedido": False},
            headers=admin_auth_headers,
        )

        assert r.status_code == 200, r.text
        assert r.json()["success"] is True and r.json()["concedido"] is False
        assert _clave_borrada(db, con_odoo.id)
        assert _encolados(db) == {con_odoo.id}

    def test_override_of_another_permission_enqueues_nothing(
        self, client, db, admin, admin_auth_headers, con_odoo, rol_admin, grant_permiso
    ):
        grant_permiso(rol_admin, "productos.ver")

        r = client.post(
            "/api/permisos/override",
            json={"usuario_id": con_odoo.id, "permiso_codigo": "productos.ver", "concedido": True},
            headers=admin_auth_headers,
        )

        assert r.status_code == 200, r.text
        assert _encolados(db) == set()

    def test_granting_odoo_proyectos_by_override_enqueues_a_sync(
        self, client, db, admin, admin_auth_headers, con_odoo, rol_admin, grant_permiso
    ):
        grant_permiso(rol_admin, PERMISO_PROYECTOS)  # creates the permission; VENTAS does not hold it

        r = client.post(
            "/api/permisos/override",
            json={"usuario_id": con_odoo.id, "permiso_codigo": PERMISO_PROYECTOS, "concedido": True},
            headers=admin_auth_headers,
        )

        assert r.status_code == 200, r.text
        assert r.json()["success"] is True and r.json()["concedido"] is True
        assert not _clave_borrada(db, con_odoo.id)  # still holds odoo.calendario_tareas: only a re-sync
        assert _encolados(db) == {con_odoo.id}

    def test_deleting_the_odoo_proyectos_override_enqueues_a_sync(
        self, client, db, admin, admin_auth_headers, con_odoo, rol_admin, grant_permiso
    ):
        grant_permiso(rol_admin, PERMISO_PROYECTOS)
        PermisosService(db).agregar_override(con_odoo.id, PERMISO_PROYECTOS, True, otorgado_por_id=admin.id)
        db.commit()

        r = client.delete(f"/api/permisos/override/{con_odoo.id}/{PERMISO_PROYECTOS}", headers=admin_auth_headers)

        assert r.status_code == 200 and r.json()["success"] is True
        assert not _clave_borrada(db, con_odoo.id)
        assert _encolados(db) == {con_odoo.id}

    def test_deleting_the_odoo_grant_override_erases_the_key(
        self, client, db, admin, admin_auth_headers, rol_ventas, rol_admin, grant_permiso
    ):
        grant_permiso(rol_admin, PERMISO_USAR)  # creates the permission; VENTAS does not hold it
        usuario = nuevo_usuario(db, rol_ventas, "porOverride")
        PermisosService(db).agregar_override(usuario.id, PERMISO_USAR, True, otorgado_por_id=admin.id)
        guardar_credencial(db, usuario.id, 100, CLAVE_GEMELO, None)
        db.commit()

        r = client.delete(f"/api/permisos/override/{usuario.id}/{PERMISO_USAR}", headers=admin_auth_headers)

        assert r.status_code == 200 and r.json()["success"] is True
        assert _clave_borrada(db, usuario.id)
        assert _encolados(db) == {usuario.id}


class TestRoles:
    def test_removing_odoo_from_a_role_reaches_its_users(
        self, client, db, admin, admin_auth_headers, con_odoo, rol_ventas
    ):
        r = client.put(f"/api/roles/{rol_ventas.id}/permisos", json={"permisos": []}, headers=admin_auth_headers)

        assert r.status_code == 200 and r.json()["success"] is True
        assert _clave_borrada(db, con_odoo.id)
        assert _encolados(db) == {con_odoo.id}

    def test_a_role_change_that_keeps_odoo_enqueues_nothing(
        self, client, db, admin, admin_auth_headers, con_odoo, rol_ventas
    ):
        r = client.put(
            f"/api/roles/{rol_ventas.id}/permisos", json={"permisos": [PERMISO_USAR]}, headers=admin_auth_headers
        )

        assert r.status_code == 200 and r.json()["permisos_asignados"] == 1
        assert _encolados(db) == set()

    def test_adding_and_removing_odoo_proyectos_on_a_role_reaches_its_users(
        self, client, db, admin, admin_auth_headers, con_odoo, rol_ventas, rol_admin, grant_permiso
    ):
        grant_permiso(rol_admin, PERMISO_PROYECTOS)  # creates the permission
        db.commit()

        r = client.put(
            f"/api/roles/{rol_ventas.id}/permisos",
            json={"permisos": [PERMISO_USAR, PERMISO_PROYECTOS]},
            headers=admin_auth_headers,
        )
        assert r.status_code == 200 and r.json()["permisos_asignados"] == 2
        assert _encolados(db) == {con_odoo.id}

        db.query(OdooSyncPendiente).delete()
        db.commit()
        r = client.put(
            f"/api/roles/{rol_ventas.id}/permisos", json={"permisos": [PERMISO_USAR]}, headers=admin_auth_headers
        )

        assert r.status_code == 200 and r.json()["permisos_asignados"] == 1
        assert not _clave_borrada(db, con_odoo.id)
        assert _encolados(db) == {con_odoo.id}


class TestAltas:
    def test_register_enqueues_the_new_user(
        self, client, db, rol_ventas, grant_permiso, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(settings, "ENVIRONMENT", "development")
        grant_permiso(rol_ventas, PERMISO_USAR)

        r = client.post(
            "/api/auth/register", json={"username": "registrado", "password": "Password123", "nombre": "Reg"}
        )

        assert r.status_code == 200, r.text
        assert r.json()["message"] == "Usuario creado exitosamente"
        assert _encolados(db) == {r.json()["usuario"]["id"]}

    def test_rrhh_fichaje_user_enqueues_the_new_user(self, client, db, admin, admin_auth_headers, grant_permiso):
        from app.models.rrhh_empleado import RRHHEmpleado

        fichaje = _rol(db, "FICHAJE")
        grant_permiso(fichaje, PERMISO_USAR)
        empleado = RRHHEmpleado(
            nombre="Juana",
            apellido="Perez",
            dni="30111222",
            legajo="L-77",
            fecha_ingreso=date.today(),
            fecha_nacimiento=date.today(),
        )
        db.add(empleado)
        db.commit()

        r = client.post(f"/api/rrhh/empleados/{empleado.id}/crear-usuario-fichaje", json={}, headers=admin_auth_headers)

        assert r.status_code == 201, r.text
        assert r.json()["username"] == "jperez"
        assert _encolados(db) == {r.json()["usuario_id"]}
