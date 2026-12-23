"""The GBP web-service user of each seller (handoffs/odd/tasks/gbp-ws-vendedores.md S2-S6), loaded from a panel by
`gbp.ws_vendedores` (admin only). GBP fixes each new customer's seller through the cliente base of the WS user that
creates it, so Pricing keeps one WS user per seller.

The password is write-only: a Fernet token at rest (`GBP_WS_CREDENTIALS_KEYS`), never answered, never audited, never
logged. "Probar conexión" is a read-only GBP login with that seller's user. Invented data; no real GBP call.
"""

from __future__ import annotations

import secrets
import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException

from app.core import secretos
from app.core.config import settings
from app.models.auditoria import Auditoria, TipoAccion
from app.models.gbp_ws_vendedor import GbpWsVendedor
from app.models.tb_salesman import TBSalesman
from app.services.gbp import ws_vendedores as servicio

PERMISO = "gbp.ws_vendedores"
LISTA = "/api/gbp/ws-vendedores"
UNO = "/api/gbp/ws-vendedores/{}"
PROBAR = "/api/gbp/ws-vendedores/{}/probar"
# Invented passwords, made per run (never a literal in the repository); CLAVE carries XML specials.
XML_ESPECIALES = "&<>"
CLAVE = secrets.token_urlsafe(12) + XML_ESPECIALES
OTRA_CLAVE = secrets.token_urlsafe(12)
ALTA = {"sm_id": 7, "usuario": "ws.vendedor7", "password": CLAVE}


@pytest.fixture(autouse=True)
def claves(monkeypatch) -> None:
    monkeypatch.setattr(settings, "GBP_WS_CREDENTIALS_KEYS", Fernet.generate_key().decode())


@pytest.fixture(autouse=True)
def vendedores(db) -> None:
    db.add_all(
        [
            TBSalesman(comp_id=1, sm_id=7, sm_name="Vendedora Inventada"),
            TBSalesman(comp_id=1, sm_id=8, sm_name="Vendedor Inventado"),
            TBSalesman(comp_id=2, sm_id=9, sm_name="De otra empresa"),
        ]
    )
    db.commit()


@pytest.fixture()
def admin(rol_admin, grant_permiso) -> None:
    grant_permiso(rol_admin, PERMISO)


def _alta(client, headers, **cambios) -> dict:
    r = client.post(LISTA, json={**ALTA, **cambios}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


class TestPermisos:
    def test_without_the_permission_every_endpoint_is_403(self, client, auth_headers):
        assert client.get(LISTA, headers=auth_headers).status_code == 403
        assert client.post(LISTA, json=ALTA, headers=auth_headers).status_code == 403
        assert client.put(UNO.format(1), json={"activo": False}, headers=auth_headers).status_code == 403
        assert client.post(PROBAR.format(1), headers=auth_headers).status_code == 403

    def test_without_a_session_every_endpoint_is_401(self, client):
        assert client.get(LISTA).status_code == 401
        assert client.post(LISTA, json=ALTA).status_code == 401


class TestAlta:
    def test_password_is_encrypted_never_returned_and_never_audited(self, client, db, admin_auth_headers, admin):
        creado = _alta(client, admin_auth_headers)
        assert {k: creado[k] for k in ("sm_id", "sm_nombre", "usuario", "activo", "tiene_password")} == {
            "sm_id": 7,
            "sm_nombre": "Vendedora Inventada",
            "usuario": "ws.vendedor7",
            "activo": True,
            "tiene_password": True,
        }
        assert "password" not in creado and CLAVE not in str(creado)
        (fila,) = db.query(GbpWsVendedor).all()
        assert CLAVE.encode() not in fila.password_cifrada
        assert secretos.cifrador_gbp_ws().descifrar(fila.password_cifrada) == CLAVE
        assert CLAVE not in repr(fila)
        (audit,) = db.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.GBP_WS_VENDEDOR_CREADO).all()
        assert (audit.entidad_tipo, audit.entidad_id) == ("gbp_ws_vendedor", fila.id)
        assert audit.valores_nuevos == {"sm_id": 7, "usuario": "ws.vendedor7", "activo": True}
        listado = client.get(LISTA, headers=admin_auth_headers)
        assert listado.status_code == 200
        assert [v["sm_id"] for v in listado.json()] == [7]
        assert CLAVE not in listado.text

    def test_one_ws_user_per_seller(self, client, admin_auth_headers, admin):
        _alta(client, admin_auth_headers)
        r = client.post(LISTA, json={**ALTA, "usuario": "otro"}, headers=admin_auth_headers)
        assert r.status_code == 409
        assert "vendedor" in r.text.lower()

    def test_one_seller_per_ws_user(self, client, admin_auth_headers, admin):
        """A WS user has ONE cliente base, so it can only stand for one seller."""
        _alta(client, admin_auth_headers)
        r = client.post(LISTA, json={**ALTA, "sm_id": 8}, headers=admin_auth_headers)
        assert r.status_code == 409
        assert "usuario" in r.text.lower()

    @pytest.mark.parametrize("sm_id", [999, 9])
    def test_an_unknown_seller_or_one_of_another_company_is_422(self, client, db, admin_auth_headers, admin, sm_id):
        r = client.post(LISTA, json={**ALTA, "sm_id": sm_id}, headers=admin_auth_headers)
        assert r.status_code == 422
        assert db.query(GbpWsVendedor).count() == 0

    @pytest.mark.parametrize("cambio", [{"usuario": "  "}, {"password": ""}, {"sm_id": 0}, {"extra": 1}])
    def test_invalid_input_is_422(self, client, admin_auth_headers, admin, cambio):
        assert client.post(LISTA, json={**ALTA, **cambio}, headers=admin_auth_headers).status_code == 422

    def test_without_encryption_keys_nothing_is_stored(self, client, db, admin_auth_headers, admin, monkeypatch):
        monkeypatch.setattr(settings, "GBP_WS_CREDENTIALS_KEYS", None)
        r = client.post(LISTA, json=ALTA, headers=admin_auth_headers)
        assert r.status_code == 503
        assert "GBP_WS_CREDENTIALS_KEYS" in r.text
        assert CLAVE not in r.text
        assert db.query(GbpWsVendedor).count() == 0


class TestEdicion:
    def test_edit_without_password_keeps_it_and_with_password_replaces_it(self, client, db, admin_auth_headers, admin):
        creado = _alta(client, admin_auth_headers)
        r = client.put(UNO.format(creado["id"]), json={"activo": False}, headers=admin_auth_headers)
        assert r.status_code == 200, r.text
        assert r.json()["activo"] is False
        fila = db.get(GbpWsVendedor, creado["id"])
        assert secretos.cifrador_gbp_ws().descifrar(fila.password_cifrada) == CLAVE
        r = client.put(UNO.format(creado["id"]), json={"password": OTRA_CLAVE}, headers=admin_auth_headers)
        assert r.status_code == 200 and OTRA_CLAVE not in r.text
        db.refresh(fila)
        assert secretos.cifrador_gbp_ws().descifrar(fila.password_cifrada) == OTRA_CLAVE
        audits = (
            db.query(Auditoria)
            .filter(Auditoria.tipo_accion == TipoAccion.GBP_WS_VENDEDOR_EDITADO)
            .order_by(Auditoria.id)
            .all()
        )
        assert [(a.valores_anteriores, a.valores_nuevos) for a in audits] == [
            ({"activo": True}, {"activo": False}),
            ({}, {"password": servicio.MARCA_PASSWORD_CAMBIADA}),
        ]

    def test_changing_the_ws_user_needs_the_password_again(self, client, db, admin_auth_headers, admin):
        """Otherwise one WS user's password would be sent as another's."""
        creado = _alta(client, admin_auth_headers)
        r = client.put(UNO.format(creado["id"]), json={"usuario": "ws.otro"}, headers=admin_auth_headers)
        assert r.status_code == 422
        assert "contraseña" in r.text
        assert db.get(GbpWsVendedor, creado["id"]).usuario == "ws.vendedor7"
        ok = client.put(
            UNO.format(creado["id"]),
            json={"usuario": "ws.otro", "password": secrets.token_urlsafe(12)},
            headers=admin_auth_headers,
        )
        assert ok.status_code == 200, ok.text

    def test_moving_it_to_a_seller_that_already_has_one_is_409(self, client, admin_auth_headers, admin):
        _alta(client, admin_auth_headers)
        otro = _alta(client, admin_auth_headers, sm_id=8, usuario="ws.vendedor8")
        r = client.put(UNO.format(otro["id"]), json={"sm_id": 7}, headers=admin_auth_headers)
        assert r.status_code == 409

    def test_unknown_entry_is_404(self, client, admin_auth_headers, admin):
        assert client.put(UNO.format(999), json={"activo": False}, headers=admin_auth_headers).status_code == 404
        assert client.post(PROBAR.format(999), headers=admin_auth_headers).status_code == 404


class TestProbar:
    def test_a_good_login_is_ok_and_uses_that_sellers_user(self, client, db, admin_auth_headers, admin, monkeypatch):
        vistos = []

        async def login(credencial) -> str:
            vistos.append((credencial.usuario, credencial.password))
            return "token-inventado"

        monkeypatch.setattr(servicio.gbp_parser, "authenticate_user", login)
        creado = _alta(client, admin_auth_headers)
        r = client.post(PROBAR.format(creado["id"]), headers=admin_auth_headers)
        assert r.status_code == 200, r.text
        assert r.json() == {"ok": True, "error": None}
        assert vistos == [("ws.vendedor7", CLAVE)]
        fila = db.get(GbpWsVendedor, creado["id"])
        assert fila.ultimo_error is None and fila.probado_el is not None

    def test_a_failed_login_is_reported_without_the_password(
        self, client, db, admin_auth_headers, admin, monkeypatch, caplog
    ):
        async def login(credencial) -> str:
            raise HTTPException(status_code=500, detail=f"rechazado {credencial.usuario} {credencial.password}")

        monkeypatch.setattr(servicio.gbp_parser, "authenticate_user", login)
        creado = _alta(client, admin_auth_headers)
        with caplog.at_level("DEBUG"):
            r = client.post(PROBAR.format(creado["id"]), headers=admin_auth_headers)
        assert r.status_code == 200
        cuerpo = r.json()
        assert cuerpo["ok"] is False and cuerpo["error"]
        assert CLAVE not in cuerpo["error"] and CLAVE not in caplog.text
        assert db.get(GbpWsVendedor, creado["id"]).ultimo_error == cuerpo["error"]

    def test_a_stored_password_the_keys_cannot_read_is_409(self, client, db, admin_auth_headers, admin, monkeypatch):
        creado = _alta(client, admin_auth_headers)
        monkeypatch.setattr(settings, "GBP_WS_CREDENTIALS_KEYS", Fernet.generate_key().decode())
        r = client.post(PROBAR.format(creado["id"]), headers=admin_auth_headers)
        assert r.status_code == 409
        assert "volvé a cargar" in r.text


class TestCredencialDeVendedor:
    """What the customer create uses: the active WS user of exactly that seller, or nothing (S7)."""

    def test_the_active_entry_of_the_seller(self, client, db, admin_auth_headers, admin):
        _alta(client, admin_auth_headers)
        credencial = servicio.credencial_de_vendedor(db, 7)
        assert (credencial.usuario, credencial.password) == ("ws.vendedor7", CLAVE)
        assert CLAVE not in repr(credencial)

    def test_no_entry_or_an_inactive_one_is_no_credential(self, client, db, admin_auth_headers, admin):
        creado = _alta(client, admin_auth_headers)
        with pytest.raises(servicio.VendedorSinCredencial):
            servicio.credencial_de_vendedor(db, 8)
        client.put(UNO.format(creado["id"]), json={"activo": False}, headers=admin_auth_headers)
        with pytest.raises(servicio.VendedorSinCredencial):
            servicio.credencial_de_vendedor(db, 7)

    def test_configured_sellers_lists_only_active_entries(self, client, db, admin_auth_headers, admin):
        _alta(client, admin_auth_headers)
        otro = _alta(client, admin_auth_headers, sm_id=8, usuario="ws.vendedor8")
        client.put(UNO.format(otro["id"]), json={"activo": False}, headers=admin_auth_headers)
        assert servicio.vendedores_configurados(db) == {7}


class TestCanalTiendaNube:
    """tn-pedidos-gbp S6: the TN channel's WS user (the one Pricing creates TN orders with) is one more row of the
    panel, `canal = tiendanube`. Its `sm_id` is the channel's seller and may also have a seller row of its own."""

    def test_a_channel_row_shares_a_seller_and_is_listed_with_its_channel(self, client, db, admin_auth_headers, admin):
        _alta(client, admin_auth_headers)
        canal = _alta(client, admin_auth_headers, usuario="ws.tiendanube", canal="tiendanube")

        assert (canal["sm_id"], canal["canal"]) == (7, "tiendanube")
        listado = client.get(LISTA, headers=admin_auth_headers).json()
        assert sorted((f["usuario"], f["canal"]) for f in listado) == [
            ("ws.tiendanube", "tiendanube"),
            ("ws.vendedor7", None),
        ]

    def test_one_row_per_channel(self, client, admin_auth_headers, admin):
        _alta(client, admin_auth_headers, usuario="ws.tiendanube", canal="tiendanube")

        otro = {**ALTA, "sm_id": 8, "usuario": "ws.otro", "canal": "tiendanube"}
        r = client.post(LISTA, json=otro, headers=admin_auth_headers)

        assert r.status_code == 409, r.text
        assert "canal" in r.text.lower()

    def test_an_unknown_channel_is_refused(self, client, admin_auth_headers, admin):
        r = client.post(LISTA, json={**ALTA, "canal": "mercadolibre"}, headers=admin_auth_headers)

        assert r.status_code == 422, r.text

    def test_the_channel_credential_is_never_a_seller_credential_and_vice_versa(
        self, client, db, admin_auth_headers, admin
    ):
        _alta(client, admin_auth_headers, usuario="ws.tiendanube", canal="tiendanube")

        with pytest.raises(servicio.VendedorSinCredencial):
            servicio.credencial_de_vendedor(db, 7)
        assert servicio.vendedores_configurados(db) == set()
        credencial, sm_id = servicio.credencial_de_canal(db, "tiendanube")
        assert (credencial.usuario, credencial.password, sm_id) == ("ws.tiendanube", CLAVE, 7)

        _alta(client, admin_auth_headers)
        assert servicio.credencial_de_vendedor(db, 7).usuario == "ws.vendedor7"

    def test_without_an_active_channel_row_there_is_no_channel_credential(self, client, db, admin_auth_headers, admin):
        _alta(client, admin_auth_headers)
        with pytest.raises(servicio.CanalSinCredencial):
            servicio.credencial_de_canal(db, "tiendanube")

        canal = _alta(client, admin_auth_headers, usuario="ws.tiendanube", canal="tiendanube")
        client.put(UNO.format(canal["id"]), json={"activo": False}, headers=admin_auth_headers)
        with pytest.raises(servicio.CanalSinCredencial):
            servicio.credencial_de_canal(db, "tiendanube")
