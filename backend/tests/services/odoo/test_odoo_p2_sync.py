"""Odoo P2 user sync (handoffs/odoo-calendario-tareas-estudio.md §2.2 bridge methods, §4 lifecycle).

- `provision`: the bridge methods, called only with the provisioning credential; refused when it is unset.
- `sync.sincronizar_usuario`: twin upsert + key issue + encrypted store + partner id + audit (never the key);
  idempotent; re-issue when expiring or forced; disable + erase for users who must not reach Odoo.
- `sync.al_cambiar_usuarios`: revokes at once in the caller's transaction, enqueues, never calls Odoo.
- `sync.encolar`: one row per user, attempts reset.
- `OdooCliente.call`: re-issues the key once on AccessDenied and retries once.
- the keys appear in no log record.

Every key here is INVENTED; Odoo is a fake transport (no network).
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator, Optional

import httpx
import pytest
from cryptography.fernet import Fernet

from app.core.config import settings
from app.core.constants import SYSTEM_USERNAME
from app.core.secretos import cifrador_odoo
from app.models.auditoria import Auditoria, TipoAccion
from app.models.odoo_credencial import OdooCredencial, OdooSyncPendiente
from app.models.usuario import Usuario
from app.services.odoo import credenciales, provision, rpc, sync
from app.services.odoo.credenciales import PERMISO_GESTIONAR, PERMISO_USAR, guardar_credencial
from app.services.odoo.rpc import OdooCredencialesInvalidas, OdooNoConfigurado, OdooRpc

PROV_UID = 2
PROV_KEY = "provkey-PPPP-0123456789abcdef0123456789abcdef"
CLAVE_FERNET = Fernet.generate_key().decode()
URL = "https://odoo.interno.test"


FOREIGN = ("purchase.group_purchase_manager",)


class FakeBridge:
    """Odoo's `/jsonrpc` with the `pricing_bridge` methods on `res.users` and the twins' own data calls.

    Records every call as (uid, key, model, method, args, kwargs). Twins live in `gemelos` by Pricing user id.
    `fallar[method] = odoo exception name` makes that method fail; a data call with a key that is not the twin's
    current one gets AccessDenied, like Odoo.
    """

    def __init__(self) -> None:
        self.llamadas: list[tuple[int, str, str, str, list, dict]] = []
        self.gemelos: dict[int, dict[str, Any]] = {}
        self.emitidas = 0
        self.proximo_uid = 100
        self.fallar: dict[str, str] = {}
        self.not_installed: set[str] = set()
        self.implied = {"project.group_project_manager": ["project.group_project_user"]}
        self.rechazar_datos = 0  # how many upcoming data calls (not res.users) answer AccessDenied whatever the key

    def metodos(self) -> list[str]:
        return [metodo for _, _, _, metodo, _, _ in self.llamadas]

    def _error(self, payload: dict, nombre: str, mensaje: str = "refused") -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": payload["id"],
                "error": {"message": "Odoo Server Error", "data": {"name": nombre, "message": mensaje}},
            },
        )

    def _ok(self, payload: dict, resultado: Any) -> httpx.Response:
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": payload["id"], "result": resultado})

    def __call__(self, request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        _db, uid, key, model, method, args, kw = payload["params"]["args"]
        self.llamadas.append((uid, key, model, method, args, kw))
        if method in self.fallar:
            return self._error(payload, self.fallar[method])
        if method.startswith("pricing_"):
            if (uid, key) != (PROV_UID, PROV_KEY):
                return self._error(payload, "odoo.exceptions.AccessError")
            return self._puente(payload, method, args, kw)
        if (uid, key) == (PROV_UID, PROV_KEY):
            return self._ok(payload, self._groups(model, method, args, kw))
        gemelo = next((g for g in self.gemelos.values() if g["odoo_user_id"] == uid), None)
        if self.rechazar_datos and model != "res.users":
            self.rechazar_datos -= 1
            return self._error(payload, "odoo.exceptions.AccessDenied", "Access Denied")
        if gemelo is None or not gemelo["active"] or gemelo["key"] != key:
            return self._error(payload, "odoo.exceptions.AccessDenied", "Access Denied")
        if model == "res.users" and method == "read":
            return self._ok(payload, [{"id": uid, "partner_id": [uid + 1000, "Twin"]}])
        return self._ok(payload, [{"id": 1}])

    def _groups(self, model: str, method: str, args: list, kw: dict) -> Any:
        """Odoo's own reads of its groups and of who has them. A group brings others, also to its users."""
        names = ["base.group_user", "made by hand", *sorted(sync.MANAGED_GROUPS), *self.implied, *FOREIGN]
        names = list(dict.fromkeys(n for n in names if n not in self.not_installed))
        if (model, method) == ("res.groups", "search_read"):
            implied = {n: [names.index(i) + 1 for i in self.implied.get(n, [])] for n in names}
            return [{"id": i, "implied_ids": implied[n]} for i, n in enumerate(names, 1)]
        if (model, method) == ("res.groups", "get_external_id"):
            return {i: "" if names[i - 1] == "made by hand" else names[i - 1] for i in args[0]}
        assert (model, method, args) == ("res.users", "search_read", [[["pricing_user_id", ">", 0]]])
        rows = []
        for number, twin in self.gemelos.items():
            held = {"base.group_user", *twin.get("groups", []), *twin.get("by_hand", [])}
            held |= {i for n in held for i in self.implied.get(n, [])}
            if twin["active"]:
                rows.append(
                    {
                        "id": twin["odoo_user_id"],
                        "pricing_user_id": number,
                        "groups_id": [names.index(n) + 1 for n in held],
                    }
                )
        return rows

    def _puente(self, payload: dict, method: str, args: list, kw: dict) -> httpx.Response:
        pid = args[0] if args else None
        if method == "pricing_upsert_user":
            gemelo = self.gemelos.get(pid)
            if gemelo is None:
                gemelo = {"odoo_user_id": self.proximo_uid, "key": None, "expiration": None}
                self.proximo_uid += 1
                self.gemelos[pid] = gemelo
            # like the bridge's Command.set: the groups asked for are the twin's whole set (base.group_user aside)
            gemelo.update(
                active=True,
                login=args[1],
                name=args[2],
                email=kw.get("email"),
                groups=kw.get("group_xmlids", []),
                by_hand=[],
            )
            return self._ok(payload, gemelo["odoo_user_id"])
        gemelo = self.gemelos.get(pid)
        if method == "pricing_disable_user":
            # like the addon: no twin is nothing to disable (False), never an error
            if gemelo is None:
                return self._ok(payload, False)
            gemelo.update(active=False, key=None, expiration=None)
            return self._ok(payload, True)
        if method in ("pricing_issue_key", "pricing_revoke_keys") and gemelo is None:
            return self._error(payload, "odoo.exceptions.UserError", f"No Odoo user for Pricing user {pid}.")
        if method == "pricing_issue_key" and not gemelo["active"]:
            return self._error(payload, "odoo.exceptions.UserError", "The Odoo user is disabled.")
        if method == "pricing_issue_key":
            self.emitidas += 1
            vence = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=kw.get("days", 90))
            gemelo["key"] = f"twinkey-{pid}-{self.emitidas}-{'x' * 24}"
            gemelo["expiration"] = vence.strftime("%Y-%m-%d %H:%M:%S")
            return self._ok(payload, {"key": gemelo["key"], "expiration": gemelo["expiration"]})
        if method == "pricing_revoke_keys":
            gemelo["key"] = None
            return self._ok(payload, 1)
        if method == "pricing_list_users":
            return self._ok(
                payload,
                [
                    {
                        "pricing_user_id": p,
                        "odoo_user_id": g["odoo_user_id"],
                        "login": g.get("login"),
                        "active": g["active"],
                        "key_expiration": g["expiration"],
                    }
                    for p, g in self.gemelos.items()
                ],
            )
        return self._error(payload, "odoo.exceptions.UserError", "unknown method")


def instalar_puente(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeBridge]:
    """Point the Odoo client at a `FakeBridge` with an invented provisioning credential (shared with other tests)."""
    fake = FakeBridge()
    monkeypatch.setattr(settings, "ODOO_CREDENTIALS_KEYS", CLAVE_FERNET)
    monkeypatch.setattr(settings, "ODOO_PROVISION_UID", PROV_UID)
    monkeypatch.setattr(settings, "ODOO_PROVISION_KEY", PROV_KEY)
    cliente = OdooRpc(URL, "erp", transport=httpx.MockTransport(fake))
    monkeypatch.setattr(rpc, "_cliente", cliente)
    yield fake
    cliente.close()


def crear_sistema(db) -> Usuario:
    """The system user `get_system_user_id` resolves (the worker's audit actor)."""
    usuario = Usuario(username=SYSTEM_USERNAME, nombre="Sistema", activo=True)
    db.add(usuario)
    db.flush()
    return usuario


@pytest.fixture
def bridge(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeBridge]:
    yield from instalar_puente(monkeypatch)


@pytest.fixture
def sistema(db) -> Usuario:
    return crear_sistema(db)


@pytest.fixture
def con_permiso(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, PERMISO_USAR)


def nuevo_usuario(db, rol, username: str, activo: bool = True) -> Usuario:
    from app.core.security import get_password_hash
    from app.models.usuario import AuthProvider

    usuario = Usuario(
        username=username,
        email=f"{username}@example.com",
        nombre=username.title(),
        password_hash=get_password_hash("x"),
        rol=None,
        rol_id=rol.id,
        auth_provider=AuthProvider.LOCAL,
        activo=activo,
    )
    db.add(usuario)
    db.flush()
    return usuario


def auditoria(db, usuario_id: int) -> list[Auditoria]:
    return (
        db.query(Auditoria)
        .filter(Auditoria.entidad_tipo == "usuario", Auditoria.entidad_id == usuario_id)
        .order_by(Auditoria.id)
        .all()
    )


def tipos(filas: list[Auditoria]) -> list[TipoAccion]:
    return [f.tipo_accion for f in filas]


def sin_claves(texto: str, bridge: FakeBridge) -> bool:
    claves = [PROV_KEY] + [g["key"] for g in bridge.gemelos.values() if g.get("key")]
    claves += [k for _, k, _, _, _, _ in bridge.llamadas if k and k.startswith("twinkey-")]
    return all(k not in texto for k in claves)


class TestProvision:
    def test_bridge_calls_use_the_provisioning_identity_only(self, bridge: FakeBridge) -> None:
        uid = provision.pricing_upsert_user(7, "pricing-7", "Ana", "ana@example.com")
        emitida = provision.pricing_issue_key(7, 90)
        lista = provision.pricing_list_users()
        assert provision.pricing_revoke_keys(7) == 1
        assert provision.pricing_disable_user(7) is True

        assert uid == 100 and emitida["key"].startswith("twinkey-7-")
        assert lista[0]["pricing_user_id"] == 7 and "key" not in lista[0]
        assert {(u, k, m) for u, k, m, _, _, _ in bridge.llamadas} == {(PROV_UID, PROV_KEY, "res.users")}
        assert bridge.llamadas[0][4:] == ([7, "pricing-7", "Ana"], {"email": "ana@example.com"})
        assert bridge.llamadas[1][5] == {"days": 90}

    def test_disabling_a_user_without_twin_is_false_not_an_error(self, bridge: FakeBridge) -> None:
        assert provision.pricing_disable_user(7) is False

        assert bridge.metodos() == ["pricing_disable_user"] and bridge.gemelos == {}

    @pytest.mark.parametrize("campo", ["ODOO_PROVISION_UID", "ODOO_PROVISION_KEY"])
    def test_unset_provisioning_credential_is_not_configured(
        self, bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch, campo: str
    ) -> None:
        monkeypatch.setattr(settings, campo, None)

        with pytest.raises(OdooNoConfigurado) as exc:
            provision.pricing_list_users()

        assert bridge.llamadas == [] and PROV_KEY not in str(exc.value)


class TestSincronizar:
    def test_user_with_permission_gets_twin_key_partner_and_audit(
        self, db, active_user, con_permiso, sistema, bridge: FakeBridge
    ) -> None:
        resultado = sync.sincronizar_usuario(db, active_user.id)

        gemelo = bridge.gemelos[active_user.id]
        fila = db.get(OdooCredencial, active_user.id)
        assert resultado == "clave_emitida"
        assert (gemelo["login"], gemelo["name"], gemelo["email"]) == (
            f"pricing-{active_user.id}",
            active_user.nombre,
            active_user.email,
        )
        assert fila.odoo_user_id == gemelo["odoo_user_id"]
        assert fila.odoo_partner_id == gemelo["odoo_user_id"] + 1000
        assert gemelo["key"].encode() not in bytes(fila.key_cifrada)
        assert cifrador_odoo().descifrar(fila.key_cifrada) == gemelo["key"]
        assert fila.vence_el is not None and fila.revocada_el is None
        # the partner is read with the twin's OWN new key, never the provisioning one
        lectura = [c for c in bridge.llamadas if c[3] == "read"]
        assert [(u, k) for u, k, _, _, _, _ in lectura] == [(gemelo["odoo_user_id"], gemelo["key"])]
        filas = auditoria(db, active_user.id)
        assert tipos(filas) == [TipoAccion.ODOO_CUENTA_SINCRONIZADA, TipoAccion.ODOO_CLAVE_EMITIDA]
        assert {f.usuario_id for f in filas} == {sistema.id}
        assert sin_claves(json.dumps([f.valores_nuevos for f in filas]), bridge)

    def test_the_twin_gets_the_project_user_group_on_every_sync(
        self, db, active_user, con_permiso, sistema, bridge: FakeBridge
    ) -> None:
        # e2e smoke D1: without project.group_project_user Odoo refuses project.task.create (POST /odoo/tareas -> 403).
        # The bridge SETS the groups, so every run must ask for them again or a rotation/reconcile would strip them.
        sync.sincronizar_usuario(db, active_user.id)
        sync.sincronizar_usuario(db, active_user.id, forzar_clave=True)

        upserts = [kw for _, _, _, method, _, kw in bridge.llamadas if method == "pricing_upsert_user"]
        assert [kw.get("group_xmlids") for kw in upserts] == [["project.group_project_user"]] * 2
        assert bridge.gemelos[active_user.id]["groups"] == ["project.group_project_user"]

    def test_odoo_proyectos_adds_the_project_manager_group_and_losing_it_takes_it_away(
        self, db, active_user, rol_ventas, con_permiso, grant_permiso, sistema, bridge: FakeBridge
    ) -> None:
        # A project administrator creates projects with his own key: Odoo needs project.group_project_manager.
        grant_permiso(rol_ventas, sync.PERMISO_PROYECTOS)
        sync.sincronizar_usuario(db, active_user.id)
        assert bridge.gemelos[active_user.id]["groups"] == [
            "project.group_project_manager",
            "project.group_project_user",
        ]

        from app.models.permiso import Permiso, RolPermisoBase

        proyectos = db.query(Permiso).filter(Permiso.codigo == sync.PERMISO_PROYECTOS).one()
        db.query(RolPermisoBase).filter(
            RolPermisoBase.rol_id == rol_ventas.id, RolPermisoBase.permiso_id == proyectos.id
        ).delete(synchronize_session=False)
        db.flush()
        sync.sincronizar_usuario(db, active_user.id)

        assert bridge.gemelos[active_user.id]["groups"] == ["project.group_project_user"]

    def test_a_role_level_grant_outside_the_hooks_reaches_the_twin_once_holders_are_resynced(
        self, db, active_user, rol_ventas, con_permiso, grant_permiso, sistema, bridge: FakeBridge
    ) -> None:
        # The 20270137 case: the twin exists with the base group, then a migration gives the ROLE odoo.proyectos
        # straight in the DB (no hook, nothing enqueued). `encolar_titulares` (app/scripts/odoo_resync_gemelos.py)
        # queues every twin holder, and the worker's sync gives the project manager group.
        sync.sincronizar_usuario(db, active_user.id)
        assert bridge.gemelos[active_user.id]["groups"] == ["project.group_project_user"]
        nuevo_usuario(db, rol_ventas, "inactivo", activo=False)  # never enqueued

        grant_permiso(rol_ventas, sync.PERMISO_PROYECTOS)
        assert db.query(OdooSyncPendiente).count() == 0
        encolados = sync.encolar_titulares(db)

        assert encolados == [active_user.id]
        assert [f.usuario_id for f in db.query(OdooSyncPendiente).all()] == [active_user.id]
        sync.sincronizar_usuario(db, active_user.id)
        assert bridge.gemelos[active_user.id]["groups"] == [
            "project.group_project_manager",
            "project.group_project_user",
        ]

    def test_the_purchases_group_comes_with_its_permission_and_only_with_the_switch_on(
        self, db, active_user, rol_ventas, con_permiso, grant_permiso, monkeypatch
    ) -> None:
        # Before the addon is ready in Odoo the group would be refused there, and with it the person's whole sync.
        base = ["project.group_project_user"]
        monkeypatch.setattr(settings, "ODOO_PURCHASES_ON", True)
        assert sync.grupos_odoo(db, active_user) == base
        grant_permiso(rol_ventas, sync.PERMISO_COMPRAS)
        assert sync.grupos_odoo(db, active_user) == ["pricing_bridge_purchases.group_purchases", *base]
        monkeypatch.setattr(settings, "ODOO_PURCHASES_ON", False)
        assert sync.grupos_odoo(db, active_user) == base

    @pytest.mark.parametrize(
        ("permiso", "grupo"),
        [
            ("ventas_fuera.issue_invoices", "pricing_bridge_invoice.group_invoices"),
            (PERMISO_GESTIONAR, "pricing_bridge_invoice.group_invoices"),  # they close the ones without an answer
            ("clientes.crear", "pricing_bridge_links.group_new_customers"),
        ],
    )
    def test_the_sales_groups_come_with_their_permission_and_only_with_the_switch_on(
        self, db, active_user, rol_ventas, con_permiso, grant_permiso, monkeypatch, permiso, grupo
    ) -> None:
        base = ["project.group_project_user"]
        monkeypatch.setattr(settings, "ODOO_SALES_OWN_KEYS_ON", True)
        assert sync.grupos_odoo(db, active_user) == base
        grant_permiso(rol_ventas, permiso)
        assert sync.grupos_odoo(db, active_user) == [grupo, *base]
        monkeypatch.setattr(settings, "ODOO_SALES_OWN_KEYS_ON", False)
        assert sync.grupos_odoo(db, active_user) == base

    def test_the_twin_permissions_are_the_base_one_and_every_group_permission(self) -> None:
        assert sync.PERMISOS_DEL_GEMELO == {
            PERMISO_USAR,
            sync.PERMISO_PROYECTOS,
            sync.PERMISO_COMPRAS,
            PERMISO_GESTIONAR,
            "ventas_fuera.issue_invoices",
            "clientes.crear",
            "clientes.editar",
            "clientes.editar_contacto",
            "whatsapp.vincular",
        }
        assert sync.GRUPOS_POR_PERMISO[sync.PERMISO_PROYECTOS] == ("project.group_project_manager",)

    def test_groups_follow_the_pricing_permissions_and_a_lost_one_is_taken_away(
        self, db, active_user, rol_ventas, con_permiso, grant_permiso, sistema, bridge: FakeBridge, monkeypatch
    ) -> None:
        monkeypatch.setitem(sync.GRUPOS_POR_PERMISO, "odoo.ver_equipo", ("grupo_demo.equipo",))
        grant_permiso(rol_ventas, "odoo.ver_equipo")
        sync.sincronizar_usuario(db, active_user.id)
        assert bridge.gemelos[active_user.id]["groups"] == ["grupo_demo.equipo", "project.group_project_user"]

        from app.models.permiso import Permiso, RolPermisoBase

        equipo = db.query(Permiso).filter(Permiso.codigo == "odoo.ver_equipo").one()
        db.query(RolPermisoBase).filter(
            RolPermisoBase.rol_id == rol_ventas.id, RolPermisoBase.permiso_id == equipo.id
        ).delete(synchronize_session=False)
        db.flush()
        sync.sincronizar_usuario(db, active_user.id)  # the permission hooks enqueue exactly this re-sync

        assert bridge.gemelos[active_user.id]["groups"] == ["project.group_project_user"]

    def test_second_run_is_idempotent(self, db, active_user, con_permiso, sistema, bridge: FakeBridge) -> None:
        sync.sincronizar_usuario(db, active_user.id)
        token = bytes(db.get(OdooCredencial, active_user.id).key_cifrada)

        resultado = sync.sincronizar_usuario(db, active_user.id)

        assert resultado == "sincronizado"
        assert bridge.emitidas == 1
        assert bytes(db.get(OdooCredencial, active_user.id).key_cifrada) == token
        assert len(auditoria(db, active_user.id)) == 2

    @pytest.mark.parametrize(("dias", "reemite"), [(10, True), (20, False)])
    def test_key_expiring_within_15_days_is_reissued(
        self, db, active_user, con_permiso, sistema, bridge: FakeBridge, dias: int, reemite: bool
    ) -> None:
        sync.sincronizar_usuario(db, active_user.id)
        fila = db.get(OdooCredencial, active_user.id)
        fila.vence_el = datetime.now(timezone.utc) + timedelta(days=dias)
        db.flush()

        sync.sincronizar_usuario(db, active_user.id)

        assert bridge.emitidas == (2 if reemite else 1)
        if reemite:
            assert auditoria(db, active_user.id)[-1].valores_nuevos["motivo"] == "rotacion"

    def test_forced_key_is_reissued(self, db, active_user, con_permiso, sistema, bridge: FakeBridge) -> None:
        sync.sincronizar_usuario(db, active_user.id)

        resultado = sync.sincronizar_usuario(db, active_user.id, forzar_clave=True)

        gemelo = bridge.gemelos[active_user.id]
        assert resultado == "clave_emitida" and bridge.emitidas == 2
        assert cifrador_odoo().descifrar(db.get(OdooCredencial, active_user.id).key_cifrada) == gemelo["key"]
        assert auditoria(db, active_user.id)[-1].valores_nuevos["motivo"] == "forzada"

    def test_a_user_disabled_while_the_key_was_issued_gets_no_live_key(
        self, db, active_user, con_permiso, sistema, bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        emitir = sync.provision.pricing_issue_key

        def emitir_y_desactivar(usuario_id: int, dias: int = 90) -> dict:
            emitida = emitir(usuario_id, dias)
            active_user.activo = False  # an admin disables the user while Odoo answers
            db.flush()
            return emitida

        monkeypatch.setattr(sync.provision, "pricing_issue_key", emitir_y_desactivar)

        resultado = sync.sincronizar_usuario(db, active_user.id)

        assert resultado == "deshabilitado"
        assert bridge.gemelos[active_user.id]["active"] is False
        fila = db.get(OdooCredencial, active_user.id)
        assert fila is None or fila.key_cifrada is None
        assert "pricing_disable_user" in bridge.metodos()

    def test_a_key_revoked_while_a_new_one_was_issued_is_not_stored(
        self, db, active_user, con_permiso, sistema, bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sync.sincronizar_usuario(db, active_user.id)
        emitir = sync.provision.pricing_issue_key

        def emitir_y_revocar(usuario_id: int, dias: int = 90) -> dict:
            emitida = emitir(usuario_id, dias)
            credenciales.revocar_credencial(db, usuario_id)  # e.g. "revocar todas" meanwhile
            return emitida

        monkeypatch.setattr(sync.provision, "pricing_issue_key", emitir_y_revocar)

        resultado = sync.sincronizar_usuario(db, active_user.id, forzar_clave=True)

        assert resultado == "deshabilitado"
        assert db.get(OdooCredencial, active_user.id).key_cifrada is None
        assert bridge.gemelos[active_user.id]["active"] is False

    def test_the_key_is_stored_even_when_reading_the_partner_fails(
        self, db, active_user, con_permiso, sistema, bridge: FakeBridge
    ) -> None:
        bridge.fallar["read"] = "odoo.exceptions.AccessError"

        resultado = sync.sincronizar_usuario(db, active_user.id)

        fila = db.get(OdooCredencial, active_user.id)
        assert resultado == "clave_emitida"
        assert cifrador_odoo().descifrar(fila.key_cifrada) == bridge.gemelos[active_user.id]["key"]
        assert fila.odoo_partner_id is None

    def test_an_unreadable_stored_key_is_reissued(
        self, db, active_user, con_permiso, sistema, bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sync.sincronizar_usuario(db, active_user.id)
        monkeypatch.setattr(settings, "ODOO_CREDENTIALS_KEYS", Fernet.generate_key().decode())  # old key dropped

        resultado = sync.sincronizar_usuario(db, active_user.id)

        assert resultado == "clave_emitida" and bridge.emitidas == 2
        fila = db.get(OdooCredencial, active_user.id)
        assert cifrador_odoo().descifrar(fila.key_cifrada) == bridge.gemelos[active_user.id]["key"]

    @pytest.mark.parametrize("caso", ["sin_permiso", "inactivo"])
    def test_user_who_must_not_reach_odoo_is_disabled_and_erased(
        self, db, active_user, rol_ventas, grant_permiso, sistema, bridge: FakeBridge, caso: str
    ) -> None:
        provision.pricing_upsert_user(active_user.id, "pricing-x", "X")
        emitida = provision.pricing_issue_key(active_user.id)
        guardar_credencial(db, active_user.id, 100, emitida["key"], None)
        if caso == "inactivo":
            grant_permiso(rol_ventas, PERMISO_USAR)
            active_user.activo = False
            db.flush()

        resultado = sync.sincronizar_usuario(db, active_user.id)

        fila = db.get(OdooCredencial, active_user.id)
        assert resultado == "deshabilitado"
        assert bridge.metodos()[-1] == "pricing_disable_user"
        assert bridge.gemelos[active_user.id]["active"] is False
        assert fila.key_cifrada is None and fila.revocada_el is not None
        filas = auditoria(db, active_user.id)
        assert tipos(filas) == [TipoAccion.ODOO_ACCESO_REVOCADO]
        assert filas[0].valores_nuevos == {"odoo_user_id": 100, "gemelo_deshabilitado": True}

    def test_deleted_user_twin_is_disabled(self, db, sistema, bridge: FakeBridge) -> None:
        provision.pricing_upsert_user(9999, "pricing-9999", "Gone")

        resultado = sync.sincronizar_usuario(db, 9999)

        assert resultado == "deshabilitado"
        assert bridge.gemelos[9999]["active"] is False
        assert tipos(auditoria(db, 9999)) == [TipoAccion.ODOO_ACCESO_REVOCADO]

    def test_deleted_user_without_twin_is_done(self, db, sistema, bridge: FakeBridge) -> None:
        assert sync.sincronizar_usuario(db, 9998) == "nada"

        assert bridge.metodos() == ["pricing_disable_user"]
        assert auditoria(db, 9998) == []

    def test_user_without_permission_or_twin_only_asks_odoo_to_disable(
        self, db, active_user, sistema, bridge: FakeBridge
    ) -> None:
        assert sync.sincronizar_usuario(db, active_user.id) == "nada"

        assert bridge.metodos() == ["pricing_disable_user"]  # the bridge answers False: no twin, nothing to do
        assert auditoria(db, active_user.id) == []
        assert db.get(OdooCredencial, active_user.id) is None

    def test_live_user_with_twin_but_no_row_is_disabled(self, db, active_user, sistema, bridge: FakeBridge) -> None:
        # the twin exists in Odoo but the key was never stored (issue/save failed earlier), and the user has no access
        provision.pricing_upsert_user(active_user.id, f"pricing-{active_user.id}", "X")

        resultado = sync.sincronizar_usuario(db, active_user.id)

        assert resultado == "deshabilitado"
        assert bridge.metodos()[-1] == "pricing_disable_user"
        assert bridge.gemelos[active_user.id]["active"] is False
        assert db.get(OdooCredencial, active_user.id) is None
        filas = auditoria(db, active_user.id)
        assert tipos(filas) == [TipoAccion.ODOO_ACCESO_REVOCADO]
        assert filas[0].valores_nuevos == {"odoo_user_id": None, "gemelo_deshabilitado": True}

    def test_twin_held_live_by_another_user_is_refused_before_minting_a_key(
        self, db, active_user, admin_user, con_permiso, sistema, bridge: FakeBridge
    ) -> None:
        guardar_credencial(db, admin_user.id, bridge.proximo_uid, "twinkey-of-another-user", None)

        with pytest.raises(credenciales.TwinDeOtroUsuario):
            sync.sincronizar_usuario(db, active_user.id)

        assert bridge.metodos() == ["pricing_upsert_user"]
        assert bridge.emitidas == 0
        assert db.get(OdooCredencial, active_user.id) is None
        assert cifrador_odoo().descifrar(db.get(OdooCredencial, admin_user.id).key_cifrada) == "twinkey-of-another-user"


class TestAlCambiarUsuarios:
    def test_revokes_at_once_enqueues_and_calls_nothing(self, db, active_user, admin_user, bridge: FakeBridge) -> None:
        guardar_credencial(db, active_user.id, 100, "twinkey-local-only", None)
        active_user.activo = False
        db.flush()

        encolados = sync.al_cambiar_usuarios(db, [active_user.id], admin_user.id)

        fila = db.get(OdooCredencial, active_user.id)
        assert encolados == [active_user.id]
        assert fila.key_cifrada is None and fila.revocada_el is not None
        assert db.get(OdooSyncPendiente, active_user.id) is not None
        assert bridge.llamadas == []
        filas = auditoria(db, active_user.id)
        assert tipos(filas) == [TipoAccion.ODOO_ACCESO_REVOCADO]
        assert filas[0].usuario_id == admin_user.id
        assert filas[0].valores_nuevos == {"clave_borrada": True}

    def test_user_with_permission_is_enqueued_without_revoking(
        self, db, active_user, admin_user, con_permiso, bridge: FakeBridge
    ) -> None:
        assert sync.al_cambiar_usuarios(db, [active_user.id], admin_user.id) == [active_user.id]

        assert db.get(OdooSyncPendiente, active_user.id) is not None
        assert auditoria(db, active_user.id) == [] and bridge.llamadas == []

    def test_user_who_never_had_odoo_is_not_enqueued(self, db, active_user, admin_user) -> None:
        assert sync.al_cambiar_usuarios(db, [active_user.id], admin_user.id) == []

        assert db.query(OdooSyncPendiente).count() == 0

    def test_works_when_odoo_is_not_configured(
        self, db, active_user, admin_user, con_permiso, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "ODOO_URL", None)
        monkeypatch.setattr(settings, "ODOO_PROVISION_KEY", None)
        monkeypatch.setattr(rpc, "_cliente", None)

        assert sync.al_cambiar_usuarios(db, [active_user.id], admin_user.id) == [active_user.id]


class TestEncolar:
    def test_enqueue_twice_keeps_one_row_and_resets_attempts(self, db) -> None:
        sync.encolar(db, [5, 5])
        fila = db.get(OdooSyncPendiente, 5)
        fila.intentos, fila.ultimo_error = 4, "OdooNoResponde res.users.pricing_issue_key"
        db.flush()

        sync.encolar(db, [5])

        db.expire_all()
        filas = db.query(OdooSyncPendiente).all()
        assert [(f.usuario_id, f.intentos, f.ultimo_error) for f in filas] == [(5, 0, None)]


class TestReemisionUnaVez:
    def _cliente(self, db, active_user, bridge: FakeBridge) -> credenciales.OdooCliente:
        sync.sincronizar_usuario(db, active_user.id)
        return credenciales.cliente_para(db, active_user)

    def test_access_denied_reissues_once_and_retries_with_the_new_key(
        self, db, active_user, con_permiso, sistema, bridge: FakeBridge
    ) -> None:
        cliente = self._cliente(db, active_user, bridge)
        vieja = bridge.gemelos[active_user.id]["key"]
        bridge.gemelos[active_user.id]["key"] = "twinkey-killed-in-odoo"  # Odoo no longer accepts the stored key

        resultado = cliente.call("calendar.event", "search_read", [])

        nueva = bridge.gemelos[active_user.id]["key"]
        assert resultado == [{"id": 1}]
        assert bridge.emitidas == 2 and nueva != vieja
        datos = [(k, m) for _, k, model, m, _, _ in bridge.llamadas if model == "calendar.event"]
        assert datos == [(vieja, "search_read"), (nueva, "search_read")]
        assert cifrador_odoo().descifrar(db.get(OdooCredencial, active_user.id).key_cifrada) == nueva
        assert auditoria(db, active_user.id)[-1].usuario_id == active_user.id

    def test_a_second_refusal_raises_after_one_reissue(
        self, db, active_user, con_permiso, sistema, bridge: FakeBridge
    ) -> None:
        cliente = self._cliente(db, active_user, bridge)
        bridge.rechazar_datos = 2

        with pytest.raises(OdooCredencialesInvalidas):
            cliente.call("calendar.event", "search_read", [])

        assert bridge.emitidas == 2
        assert [m for _, _, model, m, _, _ in bridge.llamadas if model == "calendar.event"] == ["search_read"] * 2

    def test_a_failed_reissue_raises_the_refusal_and_queues_the_user(
        self, db, active_user, con_permiso, sistema, bridge: FakeBridge
    ) -> None:
        cliente = self._cliente(db, active_user, bridge)
        bridge.rechazar_datos = 1
        bridge.fallar["pricing_issue_key"] = "odoo.exceptions.UserError"

        with pytest.raises(OdooCredencialesInvalidas):
            cliente.call("calendar.event", "search_read", [])

        assert bridge.emitidas == 1
        assert db.get(OdooSyncPendiente, active_user.id) is not None
        assert db.get(OdooCredencial, active_user.id).key_cifrada is not None

    def test_a_reissue_onto_another_users_live_twin_queues_the_user_instead_of_a_500(
        self, db, active_user, admin_user, con_permiso, sistema, bridge: FakeBridge
    ) -> None:
        cliente = self._cliente(db, active_user, bridge)
        guardar_credencial(db, admin_user.id, 555, "twinkey-of-another-user", None)
        bridge.gemelos[active_user.id]["odoo_user_id"] = 555  # Odoo now maps this user onto the other one's twin
        bridge.rechazar_datos = 1

        with pytest.raises(OdooCredencialesInvalidas):
            cliente.call("calendar.event", "search_read", [])

        assert bridge.emitidas == 1  # only the first key: none minted for a twin someone else holds
        assert db.get(OdooSyncPendiente, active_user.id) is not None
        assert db.get(OdooCredencial, active_user.id).odoo_user_id == 100
        assert db.get(OdooCredencial, admin_user.id).key_cifrada is not None

    def test_a_reissue_that_ends_in_a_disable_does_not_retry(
        self, db, active_user, con_permiso, sistema, bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cliente = self._cliente(db, active_user, bridge)
        bridge.rechazar_datos = 1
        emitir = sync.provision.pricing_issue_key

        def emitir_y_desactivar(usuario_id: int, dias: int = 90) -> dict:
            emitida = emitir(usuario_id, dias)
            active_user.activo = False
            db.flush()
            return emitida

        monkeypatch.setattr(sync.provision, "pricing_issue_key", emitir_y_desactivar)

        with pytest.raises(OdooCredencialesInvalidas):
            cliente.call("calendar.event", "search_read", [])

        assert [m for _, _, model, m, _, _ in bridge.llamadas if model == "calendar.event"] == ["search_read"]
        assert db.get(OdooCredencial, active_user.id).key_cifrada is None


class TestNuncaEnLosLogs:
    def test_no_key_in_any_log_record_or_error(
        self,
        db,
        active_user,
        admin_user,
        con_permiso,
        sistema,
        bridge: FakeBridge,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        caplog.set_level(logging.DEBUG)
        textos: list[str] = []

        sync.sincronizar_usuario(db, active_user.id)
        sync.sincronizar_usuario(db, active_user.id, forzar_clave=True)
        cliente = credenciales.cliente_para(db, active_user)
        bridge.rechazar_datos = 2
        error: Optional[Exception] = None
        try:
            cliente.call("calendar.event", "search_read", [])
        except OdooCredencialesInvalidas as exc:
            error = exc
        textos += [str(error), repr(error)]
        bridge.fallar["pricing_issue_key"] = "odoo.exceptions.UserError"
        with pytest.raises(rpc.OdooError) as exc:
            sync.sincronizar_usuario(db, active_user.id, forzar_clave=True)
        textos += [str(exc.value), repr(exc.value)]
        active_user.activo = False
        db.flush()
        sync.al_cambiar_usuarios(db, [active_user.id], admin_user.id)
        sync.sincronizar_usuario(db, active_user.id)

        textos += [r.getMessage() for r in caplog.records] + [str(r.args) for r in caplog.records]
        textos += [json.dumps(f.valores_nuevos) for f in auditoria(db, active_user.id)]
        assert caplog.records
        assert all(sin_claves(t, bridge) for t in textos)


@pytest.mark.postgres
class TestColaPostgres:
    """The postgres branch: `INSERT ... ON CONFLICT` + `pg_notify('odoo_sync')`, and the worker's SKIP LOCKED claim."""

    @pytest.fixture
    def pg(self, pg_db):
        OdooSyncPendiente.__table__.create(bind=pg_db.connection(), checkfirst=True)
        return pg_db

    def test_enqueue_twice_keeps_one_row_and_resets_attempts(self, pg) -> None:
        sync.encolar(pg, [5, 6])
        pg.query(OdooSyncPendiente).filter(OdooSyncPendiente.usuario_id == 5).update(
            {OdooSyncPendiente.intentos: 3, OdooSyncPendiente.ultimo_error: "OdooNoResponde"}
        )

        sync.encolar(pg, [5])

        pg.expire_all()
        filas = pg.query(OdooSyncPendiente).order_by(OdooSyncPendiente.usuario_id).all()
        assert [(f.usuario_id, f.intentos, f.ultimo_error) for f in filas] == [(5, 0, None), (6, 0, None)]

    def test_the_worker_claims_due_rows(self, pg) -> None:
        from contextlib import contextmanager
        from unittest.mock import patch

        from app.workers.handlers import odoo_sync

        @contextmanager
        def sesion():
            yield pg

        sync.encolar(pg, [7])
        with patch("app.workers.handlers.odoo_sync.get_background_db", sesion):
            reclamadas = odoo_sync._reclamar(datetime.now(timezone.utc) + timedelta(seconds=1), set())

        assert [usuario_id for usuario_id, _ in reclamadas] == [7]


def test_odoo_bell_notices_are_technical() -> None:
    from app.services.notificacion_familias import familia_de_tipo

    assert familia_de_tipo("odoo.sync_error") == "tecnicas"
    assert familia_de_tipo("odoo.reconcile_drift") == "tecnicas"
