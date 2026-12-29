"""Odoo P1 (handoffs/odoo-calendario-tareas-estudio.md §3; owner L4: every user acts in Odoo with his own API key).

- `app.core.secretos`: keys encrypted at rest with MultiFernet from the environment; rotation; a wrong key is refused.
- `odoo_credenciales`: the stored value is not the key and decrypts back; the repr hides it.
- `app.services.odoo.rpc`: execute_kw over https only, CA-verified, pooled; errors name `model.method` only.
- the key is in no log record and no exception text, whatever happens;
- no endpoint returns it (no API schema has a key field; the users list and /auth/me do not carry it);
- a request acts only as the session's user: another user's key is never picked.

Every key here is INVENTED; Odoo is a fake transport (no network).
"""

from __future__ import annotations

import inspect
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterator

import httpx
import pytest
from cryptography.fernet import Fernet

from app.core import secretos
from app.core.config import settings
from app.core.secretos import Cifrador, SecretoIlegible, SecretosNoConfigurados
from app.models.odoo_credencial import OdooCredencial
from app.services.odoo import credenciales, rpc
from app.services.odoo.credenciales import (
    PERMISO_USAR,
    SinCredencialOdoo,
    SinPermisoOdoo,
    ejecutar,
    estado_credencial,
    guardar_credencial,
    revocar_credencial,
)
from app.services.odoo.rpc import Identidad, OdooCredencialesInvalidas, OdooError, OdooNoConfigurado, OdooRpc

KEY_A = "odookey-AAAA-0123456789abcdef0123456789abcdef"
KEY_B = "odookey-BBBB-fedcba9876543210fedcba9876543210"
CLAVE_1, CLAVE_2 = Fernet.generate_key().decode(), Fernet.generate_key().decode()
URL = "https://odoo.interno.test"
VENCE = datetime.now(timezone.utc) + timedelta(days=90)


class FakeOdoo:
    """Answers `/jsonrpc` like Odoo and records every call's (uid, key, model, method)."""

    def __init__(self) -> None:
        self.llamadas: list[tuple[int, str, str, str]] = []
        self.responder: Callable[[dict], httpx.Response] = lambda payload: httpx.Response(
            200, json={"jsonrpc": "2.0", "id": payload["id"], "result": [{"id": 1}]}
        )

    def __call__(self, request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        _db, uid, key, model, method, _args, _kw = payload["params"]["args"]
        self.llamadas.append((uid, key, model, method))
        return self.responder(payload)


def _error(nombre: str, mensaje: str) -> Callable[[dict], httpx.Response]:
    return lambda payload: httpx.Response(
        200,
        json={
            "jsonrpc": "2.0",
            "id": payload["id"],
            "error": {"message": "Odoo Server Error", "data": {"name": nombre, "message": mensaje}},
        },
    )


@pytest.fixture
def odoo(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeOdoo]:
    fake = FakeOdoo()
    monkeypatch.setattr(settings, "ODOO_CREDENTIALS_KEYS", f"{CLAVE_1}")
    cliente = OdooRpc(URL, "erp", transport=httpx.MockTransport(fake))
    monkeypatch.setattr(rpc, "_cliente", cliente)
    yield fake
    cliente.close()


@pytest.fixture
def con_permiso(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, PERMISO_USAR)


def _otro_usuario(db, rol, username: str):
    from app.core.security import get_password_hash
    from app.models.usuario import AuthProvider, RolUsuario, Usuario

    usuario = Usuario(
        username=username,
        email=f"{username}@example.com",
        nombre=username,
        password_hash=get_password_hash("x"),
        rol=RolUsuario.VENTAS,
        rol_id=rol.id,
        auth_provider=AuthProvider.LOCAL,
        activo=True,
    )
    db.add(usuario)
    db.flush()
    return usuario


class TestSecretos:
    def test_round_trip_and_the_token_is_not_the_secret(self) -> None:
        cifrador = Cifrador(CLAVE_1)

        token = cifrador.cifrar(KEY_A)

        assert KEY_A.encode() not in token
        assert cifrador.descifrar(token) == KEY_A

    def test_a_token_from_another_key_is_refused_without_echoing_it(self) -> None:
        token = Cifrador(CLAVE_1).cifrar(KEY_A)

        with pytest.raises(SecretoIlegible) as exc:
            Cifrador(CLAVE_2).descifrar(token)

        assert KEY_A not in str(exc.value) and token.decode() not in str(exc.value)

    def test_rotation_new_key_first_then_the_old_one_can_go(self) -> None:
        viejo = Cifrador(CLAVE_1).cifrar(KEY_A)

        rotado = Cifrador(f"{CLAVE_2},{CLAVE_1}").rotar(viejo)

        assert Cifrador(CLAVE_2).descifrar(rotado) == KEY_A

    def test_no_keys_configured_refuses(self) -> None:
        for vacio in (None, "", " , "):
            with pytest.raises(SecretosNoConfigurados):
                Cifrador(vacio)
        with pytest.raises(SecretosNoConfigurados) as exc:
            Cifrador("not-a-fernet-key")
        assert "not-a-fernet-key" not in str(exc.value)

    def test_the_repr_shows_no_key(self) -> None:
        assert CLAVE_1 not in repr(Cifrador(CLAVE_1))

    def test_the_odoo_cipher_reads_its_own_environment_variable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(settings, "ODOO_CREDENTIALS_KEYS", None)
        with pytest.raises(SecretosNoConfigurados):
            secretos.cifrador_odoo()
        monkeypatch.setattr(settings, "ODOO_CREDENTIALS_KEYS", CLAVE_1)
        assert secretos.cifrador_odoo().descifrar(Cifrador(CLAVE_1).cifrar("x")) == "x"


class TestAlmacenamiento:
    def test_the_stored_value_is_encrypted_and_decrypts_back(self, db, active_user, odoo) -> None:
        guardar_credencial(db, active_user.id, 41, KEY_A, VENCE)

        fila = db.get(OdooCredencial, active_user.id)
        assert KEY_A.encode() not in bytes(fila.key_cifrada)
        assert Cifrador(CLAVE_1).descifrar(fila.key_cifrada) == KEY_A
        assert KEY_A not in repr(fila) and "key_cifrada" not in repr(fila)

    def test_the_status_never_carries_the_key(self, db, active_user, odoo) -> None:
        guardar_credencial(db, active_user.id, 41, KEY_A, VENCE)

        estado = estado_credencial(db, active_user.id)

        assert (estado.tiene_clave, estado.odoo_user_id, estado.revocada_el) == (True, 41, None)
        assert KEY_A not in repr(estado)

    def test_a_new_twin_without_a_partner_drops_the_old_partner(self, db, active_user, odoo) -> None:
        """menu pre-review S1: re-keying onto another Odoo user must not keep inviting the previous twin's partner."""
        guardar_credencial(db, active_user.id, 41, KEY_A, VENCE, odoo_partner_id=141)
        guardar_credencial(db, active_user.id, 41, KEY_B, VENCE)  # same twin, re-keyed: the partner stays

        assert credenciales.partners_de(db, [active_user.id]) == {active_user.id: 141}

        guardar_credencial(db, active_user.id, 51, KEY_A, VENCE)  # another twin, partner unknown yet

        assert db.get(OdooCredencial, active_user.id).odoo_partner_id is None
        assert credenciales.partners_de(db, [active_user.id]) == {}

    def test_a_revoked_twin_can_be_issued_to_another_user(self, db, active_user, rol_ventas, odoo) -> None:
        """menu pre-review S2: the unique odoo_user_id of a revoked credential does not block a later reassignment."""
        otro = _otro_usuario(db, rol_ventas, "heredero")
        guardar_credencial(db, active_user.id, 41, KEY_A, VENCE, odoo_partner_id=141)
        revocar_credencial(db, active_user.id)

        guardar_credencial(db, otro.id, 41, KEY_B, VENCE, odoo_partner_id=141)

        assert db.get(OdooCredencial, active_user.id) is None
        assert estado_credencial(db, otro.id).odoo_user_id == 41

    def test_a_live_twin_of_another_user_is_a_typed_refusal(self, db, active_user, rol_ventas, odoo) -> None:
        otro = _otro_usuario(db, rol_ventas, "intruso")
        guardar_credencial(db, active_user.id, 41, KEY_A, VENCE)

        with pytest.raises(credenciales.TwinDeOtroUsuario):
            guardar_credencial(db, otro.id, 41, KEY_B, VENCE)
        assert db.get(OdooCredencial, otro.id) is None
        assert estado_credencial(db, active_user.id).usable is True

    def test_both_twin_maps_skip_revoked_credentials(self, db, active_user, odoo) -> None:
        """#2578 verify follow-up: usuarios_de_partners filters revoked twins like partners_de."""
        guardar_credencial(db, active_user.id, 41, KEY_A, VENCE, odoo_partner_id=141)

        assert credenciales.usuarios_de_partners(db, [141]) == {141: active_user.id}

        revocar_credencial(db, active_user.id)

        assert credenciales.usuarios_de_partners(db, [141]) == {}
        assert credenciales.partners_de(db, [active_user.id]) == {}

    def test_an_expired_key_is_kept_but_not_usable(self, db, active_user, odoo) -> None:
        guardar_credencial(db, active_user.id, 41, KEY_A, datetime.now(timezone.utc) - timedelta(minutes=1))

        estado = estado_credencial(db, active_user.id)

        assert (estado.tiene_clave, estado.usable) == (True, False)
        assert estado_credencial(db, 999_999).usable is False

    def test_revoking_erases_the_key(self, db, active_user, odoo) -> None:
        guardar_credencial(db, active_user.id, 41, KEY_A, VENCE)

        assert revocar_credencial(db, active_user.id) is True

        fila = db.get(OdooCredencial, active_user.id)
        assert fila.key_cifrada is None and fila.revocada_el is not None
        assert revocar_credencial(db, active_user.id) is False


class TestRpc:
    def test_only_https(self) -> None:
        for url in ("http://odoo.interno.test", "", "odoo.interno.test"):
            with pytest.raises(OdooNoConfigurado):
                OdooRpc(url, "erp")
        with pytest.raises(OdooNoConfigurado):
            OdooRpc(URL, "")

    def test_no_internal_ca_fails_closed_instead_of_trusting_the_system_store(self, tmp_path) -> None:
        with pytest.raises(OdooNoConfigurado, match="ODOO_CA_BUNDLE is not set"):
            OdooRpc(URL, "erp")
        with pytest.raises(OdooNoConfigurado, match="cannot be loaded"):
            OdooRpc(URL, "erp", ca_bundle=str(tmp_path / "missing-ca.pem"))
        roto = tmp_path / "broken-ca.pem"
        roto.write_text("not a certificate")
        with pytest.raises(OdooNoConfigurado, match="cannot be loaded"):
            OdooRpc(URL, "erp", ca_bundle=str(roto))

    def test_a_non_object_error_is_odoo_no_responde(self, odoo: FakeOdoo) -> None:
        odoo.responder = lambda payload: httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "error": "boom"})

        with pytest.raises(rpc.OdooNoResponde):
            rpc.cliente().execute_kw(Identidad(41, KEY_A), "res.users", "read", [[41]])

    def test_an_unreadable_stored_key_is_no_key(
        self, db, active_user, con_permiso, odoo: FakeOdoo, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        guardar_credencial(db, active_user.id, 41, KEY_A, VENCE)
        monkeypatch.setattr(settings, "ODOO_CREDENTIALS_KEYS", CLAVE_2)  # the old key was dropped

        with pytest.raises(SinCredencialOdoo):
            ejecutar(db, active_user, "calendar.event", "search_read", [[]])
        assert odoo.llamadas == []

    def test_the_internal_ca_verifies_the_server(self, monkeypatch: pytest.MonkeyPatch) -> None:
        cafiles: list[Any] = []
        original = rpc.ssl.create_default_context

        def capturar(*args: Any, **kwargs: Any):
            cafiles.append(kwargs.get("cafile"))
            return original()

        monkeypatch.setattr(rpc.ssl, "create_default_context", capturar)

        OdooRpc(URL, "erp", ca_bundle="/etc/pricing/odoo-ca.pem").close()

        assert cafiles == ["/etc/pricing/odoo-ca.pem"]

    def test_execute_kw_sends_the_identity_and_returns_the_result(self, odoo: FakeOdoo) -> None:
        resultado = rpc.cliente().execute_kw(Identidad(41, KEY_A), "calendar.event", "search_read", [[]], {"limit": 1})

        assert resultado == [{"id": 1}]
        assert odoo.llamadas == [(41, KEY_A, "calendar.event", "search_read")]

    def test_an_odoo_error_names_the_operation_only(self, odoo: FakeOdoo) -> None:
        odoo.responder = _error("odoo.exceptions.UserError", f"bad value near {KEY_A}")

        with pytest.raises(OdooError) as exc:
            rpc.cliente().execute_kw(Identidad(41, KEY_A), "project.task", "write", [[7], {"secret_arg": "S3"}])

        assert str(exc.value).startswith("project.task.write: ")
        assert KEY_A not in str(exc.value) and "S3" not in str(exc.value)

    def test_a_refused_key_is_its_own_error(self, odoo: FakeOdoo) -> None:
        odoo.responder = _error("odoo.exceptions.AccessDenied", "Access Denied")

        with pytest.raises(OdooCredencialesInvalidas):
            rpc.cliente().execute_kw(Identidad(41, KEY_A), "res.users", "read", [[41]])

    @pytest.mark.parametrize(
        ("nombre", "tipo"),
        [
            ("odoo.exceptions.AccessError", rpc.OdooPermiso),
            ("odoo.exceptions.MissingError", rpc.OdooNoExiste),
            ("odoo.exceptions.UserError", rpc.OdooValidacion),
            ("odoo.exceptions.ValidationError", rpc.OdooValidacion),
        ],
    )
    def test_each_odoo_exception_has_its_own_type(self, odoo: FakeOdoo, nombre: str, tipo: type) -> None:
        odoo.responder = _error(nombre, "La fecha de fin es anterior al inicio")

        with pytest.raises(tipo) as exc:
            rpc.cliente().execute_kw(Identidad(41, KEY_A), "calendar.event", "write", [[1], {}])

        assert type(exc.value) is tipo
        if tipo is rpc.OdooValidacion:
            assert exc.value.mensaje_odoo == "La fecha de fin es anterior al inicio"

    def test_an_unknown_odoo_exception_is_a_plain_odoo_error(self, odoo: FakeOdoo) -> None:
        odoo.responder = _error("builtins.KeyError", "x")

        with pytest.raises(OdooError) as exc:
            rpc.cliente().execute_kw(Identidad(41, KEY_A), "calendar.event", "read", [[1]])

        assert type(exc.value) is OdooError

    def test_a_method_the_installed_addon_does_not_have(self, odoo: FakeOdoo) -> None:
        odoo.responder = _error("builtins.AttributeError", "The method 'account.move.pricing_x' does not exist")
        with pytest.raises(rpc.OdooMetodoInexistente):
            rpc.cliente().execute_kw(Identidad(41, KEY_A), "account.move", "pricing_x", ["k"])
        # Any other one is a failure inside Odoo.
        odoo.responder = _error("builtins.AttributeError", "'NoneType' object has no attribute 'id'")
        with pytest.raises(OdooError) as exc:
            rpc.cliente().execute_kw(Identidad(41, KEY_A), "account.move", "pricing_x", ["k"])
        assert type(exc.value) is OdooError

    def test_no_answer_is_odoo_no_responde(self, odoo: FakeOdoo) -> None:
        odoo.responder = lambda payload: httpx.Response(502, text="bad gateway")
        with pytest.raises(rpc.OdooNoResponde):
            rpc.cliente().execute_kw(Identidad(41, KEY_A), "calendar.event", "read", [[1]])

        def caida(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("slow")

        rpc._cliente._client._transport = httpx.MockTransport(caida)
        with pytest.raises(rpc.OdooNoResponde):
            rpc.cliente().execute_kw(Identidad(41, KEY_A), "calendar.event", "read", [[1]])

    def test_a_call_can_wait_longer_than_the_others(self, odoo: FakeOdoo) -> None:
        esperas: list[float] = []

        def contestar(request: httpx.Request) -> httpx.Response:
            esperas.append(request.extensions["timeout"]["read"])
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": True})

        rpc._cliente._client._transport = httpx.MockTransport(contestar)
        rpc.cliente().execute_kw(Identidad(41, KEY_A), "account.move", "read", [[1]], timeout=90.0)
        rpc.cliente().execute_kw(Identidad(41, KEY_A), "account.move", "read", [[1]])
        assert esperas == [90.0, 15.0]

    def test_a_response_that_is_not_a_json_rpc_object_is_an_odoo_error(self, odoo: FakeOdoo) -> None:
        for respuesta in (httpx.Response(200, json=[1, 2]), httpx.Response(200, text="<html>")):
            odoo.responder = lambda payload, r=respuesta: r
            with pytest.raises(OdooError, match="invalid JSON-RPC response"):
                rpc.cliente().execute_kw(Identidad(41, KEY_A), "res.users", "read", [[41]])

    def test_the_identity_repr_hides_the_key(self) -> None:
        assert KEY_A not in repr(Identidad(41, KEY_A))


class TestNuncaEnLosLogs:
    def test_the_key_is_in_no_log_record_and_no_exception(
        self, db, active_user, con_permiso, odoo: FakeOdoo, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        textos: list[str] = []

        guardar_credencial(db, active_user.id, 41, KEY_A, VENCE)
        ejecutar(db, active_user, "calendar.event", "search_read", [[]])
        for responder in (
            _error("odoo.exceptions.UserError", f"echo {KEY_A}"),
            _error("odoo.exceptions.AccessDenied", "Access Denied"),
            lambda payload: httpx.Response(500, text=json.dumps(payload)),
        ):
            odoo.responder = responder
            with pytest.raises(OdooError) as exc:
                ejecutar(db, active_user, "project.task", "write", [[1], {"name": "x"}])
            textos += [str(exc.value), repr(exc.value)]

        def caida(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError(f"boom {request.content!r}")

        rpc._cliente._client._transport = httpx.MockTransport(caida)
        with pytest.raises(OdooError) as exc:
            ejecutar(db, active_user, "project.task", "read", [[1]])
        textos += [str(exc.value), repr(exc.value), repr(exc.value.__cause__), repr(exc.value.__context__)]

        textos += [r.getMessage() for r in caplog.records] + [str(r.args) for r in caplog.records]
        assert caplog.records  # the calls were logged, just never with the key
        assert all(KEY_A not in t for t in textos)


class TestNingunEndpointLaDevuelve:
    def test_no_api_schema_has_a_key_field(self) -> None:
        from app.main import app

        # Named, reviewed exceptions: fields with "odoo" in the name that can never hold a key.
        no_son_claves = {"AltaClienteOut.odoo_estado"}  # "creado" | "pendiente" (cargador de clientes)
        sospechosos = []
        for nombre, schema in app.openapi().get("components", {}).get("schemas", {}).items():
            for campo in schema.get("properties", {}):
                if f"{nombre}.{campo}" in no_son_claves:
                    continue
                if "odoo" in nombre.lower() or "odoo" in campo.lower() or campo in {"key_cifrada", "api_key"}:
                    sospechosos.append(f"{nombre}.{campo}")
        assert sospechosos == []

    def test_the_users_list_and_me_do_not_carry_it(self, client, db, admin_user, admin_auth_headers, odoo) -> None:
        guardar_credencial(db, admin_user.id, 41, KEY_A, VENCE)
        token = bytes(db.get(OdooCredencial, admin_user.id).key_cifrada).decode()

        for ruta in ("/api/usuarios", "/api/auth/me"):
            respuesta = client.get(ruta, headers=admin_auth_headers)
            assert respuesta.status_code == 200, ruta
            assert KEY_A not in respuesta.text and token not in respuesta.text, ruta


class TestComoOtroUsuario:
    def test_each_user_acts_with_his_own_key(self, db, active_user, rol_ventas, con_permiso, odoo: FakeOdoo) -> None:
        otro = _otro_usuario(db, rol_ventas, "otro")
        guardar_credencial(db, active_user.id, 41, KEY_A, VENCE)
        guardar_credencial(db, otro.id, 42, KEY_B, VENCE)

        ejecutar(db, active_user, "calendar.event", "search_read", [[]])
        ejecutar(db, otro, "calendar.event", "search_read", [[]])

        assert [(uid, key) for uid, key, _, _ in odoo.llamadas] == [(41, KEY_A), (42, KEY_B)]

    def test_a_user_without_a_key_never_borrows_another(
        self, db, active_user, rol_ventas, con_permiso, odoo: FakeOdoo
    ) -> None:
        sin_clave = _otro_usuario(db, rol_ventas, "sinclave")
        guardar_credencial(db, active_user.id, 41, KEY_A, VENCE)

        with pytest.raises(SinCredencialOdoo):
            ejecutar(db, sin_clave, "calendar.event", "search_read", [[]])
        assert odoo.llamadas == []

    def test_the_client_acts_as_its_own_user_and_exposes_the_twin_ids(
        self, db, active_user, rol_ventas, con_permiso, odoo: FakeOdoo
    ) -> None:
        otro = _otro_usuario(db, rol_ventas, "otro2")
        guardar_credencial(db, active_user.id, 41, KEY_A, VENCE, odoo_partner_id=141)
        guardar_credencial(db, otro.id, 42, KEY_B, VENCE, odoo_partner_id=142)

        mio = credenciales.cliente_para(db, active_user)
        mio.call("calendar.event", "search_read", [], fields=["name"])

        assert (mio.uid, mio.partner_id) == (41, 141)
        assert odoo.llamadas == [(41, KEY_A, "calendar.event", "search_read")]
        assert KEY_A not in repr(mio)
        assert credenciales.partners_de(db, [active_user.id, otro.id, 999]) == {active_user.id: 141, otro.id: 142}
        assert credenciales.usuarios_de_partners(db, [142, 7]) == {142: otro.id}

    def test_usuario_ids_map_to_live_twin_uids_and_back(self, db, active_user, rol_ventas, odoo: FakeOdoo) -> None:
        otro = _otro_usuario(db, rol_ventas, "otro3")
        revocado = _otro_usuario(db, rol_ventas, "revocado")
        guardar_credencial(db, active_user.id, 41, KEY_A, VENCE)
        guardar_credencial(db, otro.id, 42, KEY_B, VENCE)
        guardar_credencial(db, revocado.id, 43, KEY_B, VENCE)
        revocar_credencial(db, revocado.id)

        assert credenciales.uids_de(db, [active_user.id, otro.id, revocado.id, 999]) == {
            active_user.id: 41,
            otro.id: 42,
        }
        assert credenciales.uids_de(db, []) == {}
        # like usuarios_de_partners: only live twins are shown as Pricing users; a revoked one keeps Odoo's name
        assert credenciales.usuarios_de_uids(db, [42, 43, 7]) == {42: otro.id}
        assert credenciales.usuarios_de_uids(db, []) == {}
        assert odoo.llamadas == []

    def test_the_client_is_refused_without_access(self, db, active_user, odoo: FakeOdoo) -> None:
        guardar_credencial(db, active_user.id, 41, KEY_A, VENCE)

        with pytest.raises(credenciales.OdooSinAcceso):
            credenciales.cliente_para(db, active_user)

    def test_the_api_has_no_way_to_name_another_user(self) -> None:
        for funcion in (ejecutar, credenciales.identidad_de, credenciales.cliente_para):
            parametros = set(inspect.signature(funcion).parameters)
            assert parametros & {"usuario_id", "user_id", "uid", "odoo_user_id", "key"} == set(), funcion.__name__

    def test_without_the_permission_or_with_a_revoked_or_expired_key_nothing_is_called(
        self, db, active_user, rol_ventas, grant_permiso, odoo: FakeOdoo
    ) -> None:
        guardar_credencial(db, active_user.id, 41, KEY_A, VENCE)
        with pytest.raises(SinPermisoOdoo):
            ejecutar(db, active_user, "calendar.event", "search_read", [[]])

        grant_permiso(rol_ventas, PERMISO_USAR)
        guardar_credencial(db, active_user.id, 41, KEY_A, datetime.now(timezone.utc) - timedelta(minutes=1))
        with pytest.raises(SinCredencialOdoo):
            ejecutar(db, active_user, "calendar.event", "search_read", [[]])

        guardar_credencial(db, active_user.id, 41, KEY_A, VENCE)
        revocar_credencial(db, active_user.id)
        with pytest.raises(SinCredencialOdoo):
            ejecutar(db, active_user, "calendar.event", "search_read", [[]])
        assert odoo.llamadas == []
