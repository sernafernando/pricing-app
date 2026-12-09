"""Pricing user <-> GBP vendedor (usuario-vendedor S1, S2): an admin with `usuarios.vincular_vendedor` links each
Pricing user to at most one company 1 vendedor (`tb_salesman`), or unlinks them, audited; GBP is never written.
`GET /auth/me` and `GET /usuarios` expose the linked `sm_id` and its name. Invented data."""

from __future__ import annotations

import pytest

from app.models.auditoria import Auditoria, TipoAccion
from app.models.tb_salesman import TBSalesman
from tests.conftest import make_access_token

PERMISO = "usuarios.vincular_vendedor"
VEND = "/api/usuarios/{}/vendedor"
OPCIONES = "/api/usuarios/vendedores"


@pytest.fixture()
def vendedores(db):
    db.add_all(
        [
            TBSalesman(comp_id=1, sm_id=10, sm_name="Vendedor ML"),
            TBSalesman(comp_id=1, sm_id=5, sm_name="Vendedora Uno"),
            TBSalesman(comp_id=1, sm_id=6, sm_name="Vendedor Dos"),
            TBSalesman(comp_id=1, sm_id=7, sm_name="Vendedor Baja", sm_disabled=True),
            TBSalesman(comp_id=2, sm_id=8, sm_name="Otra Empresa"),
        ]
    )
    db.flush()


@pytest.fixture()
def vincular(rol_admin, grant_permiso) -> None:
    grant_permiso(rol_admin, PERMISO)


def _auditorias(db):
    return (
        db.query(Auditoria)
        .filter(Auditoria.tipo_accion == TipoAccion.USUARIO_VENDEDOR_VINCULADO)
        .order_by(Auditoria.id)
        .all()
    )


class TestVincular:
    def test_links_a_user_to_a_vendedor_audited(
        self, client, db, admin_auth_headers, admin_user, active_user, vendedores, vincular
    ):
        r = client.put(VEND.format(active_user.id), json={"sm_id": 5}, headers=admin_auth_headers)
        assert r.status_code == 200, r.text
        assert (r.json()["id"], r.json()["sm_id"], r.json()["vendedor"]) == (active_user.id, 5, "Vendedora Uno")
        db.refresh(active_user)
        assert active_user.sm_id == 5
        (a,) = _auditorias(db)
        assert (a.item_id, a.entidad_tipo, a.entidad_id, a.usuario_id) == (
            None,
            "usuario",
            active_user.id,
            admin_user.id,
        )
        assert (a.valores_anteriores, a.valores_nuevos) == ({"sm_id": None}, {"sm_id": 5})
        # GBP is never written.
        assert db.get(TBSalesman, (1, 5)).sm_name == "Vendedora Uno"

    def test_changes_and_unlinks_each_audited_with_the_previous(
        self, client, db, admin_auth_headers, active_user, vendedores, vincular
    ):
        client.put(VEND.format(active_user.id), json={"sm_id": 5}, headers=admin_auth_headers)
        cambio = client.put(VEND.format(active_user.id), json={"sm_id": 6}, headers=admin_auth_headers)
        assert (cambio.json()["sm_id"], cambio.json()["vendedor"]) == (6, "Vendedor Dos")
        sin = client.put(VEND.format(active_user.id), json={"sm_id": None}, headers=admin_auth_headers)
        assert sin.status_code == 200
        assert (sin.json()["sm_id"], sin.json()["vendedor"]) == (None, None)
        db.refresh(active_user)
        assert active_user.sm_id is None
        assert [(a.valores_anteriores, a.valores_nuevos) for a in _auditorias(db)] == [
            ({"sm_id": None}, {"sm_id": 5}),
            ({"sm_id": 5}, {"sm_id": 6}),
            ({"sm_id": 6}, {"sm_id": None}),
        ]

    def test_the_same_vendedor_again_changes_nothing(
        self, client, db, admin_auth_headers, active_user, vendedores, vincular
    ):
        client.put(VEND.format(active_user.id), json={"sm_id": 5}, headers=admin_auth_headers)
        again = client.put(VEND.format(active_user.id), json={"sm_id": 5}, headers=admin_auth_headers)
        assert again.status_code == 200
        assert len(_auditorias(db)) == 1

    @pytest.mark.parametrize("sm_id", [10, 7, 8, 999])
    def test_refuses_a_generic_disabled_other_company_or_unknown_vendedor(
        self, client, db, admin_auth_headers, active_user, vendedores, vincular, sm_id
    ):
        r = client.put(VEND.format(active_user.id), json={"sm_id": sm_id}, headers=admin_auth_headers)
        assert r.status_code == 422
        db.refresh(active_user)
        assert active_user.sm_id is None
        assert _auditorias(db) == []

    def test_only_a_superadmin_changes_a_superadmin_s_vendedor(
        self, client, db, admin_auth_headers, rma_superadmin_user, vendedores, vincular
    ):
        r = client.put(VEND.format(rma_superadmin_user.id), json={"sm_id": 5}, headers=admin_auth_headers)
        assert r.status_code == 403
        db.refresh(rma_superadmin_user)
        assert rma_superadmin_user.sm_id is None
        assert _auditorias(db) == []
        token = make_access_token(rma_superadmin_user)
        propio = client.put(
            VEND.format(rma_superadmin_user.id), json={"sm_id": 5}, headers={"Authorization": f"Bearer {token}"}
        )
        assert propio.status_code == 200

    def test_an_unknown_user_is_404(self, client, admin_auth_headers, vendedores, vincular):
        assert client.put(VEND.format(99999), json={"sm_id": 5}, headers=admin_auth_headers).status_code == 404

    def test_without_the_permission_is_403_even_for_an_admin(
        self, client, db, admin_auth_headers, active_user, vendedores
    ):
        r = client.put(VEND.format(active_user.id), json={"sm_id": 5}, headers=admin_auth_headers)
        assert r.status_code == 403
        assert client.get(OPCIONES, headers=admin_auth_headers).status_code == 403
        assert _auditorias(db) == []

    def test_the_choices_are_company_1_enabled_people_by_name(self, client, admin_auth_headers, vendedores, vincular):
        r = client.get(OPCIONES, headers=admin_auth_headers)
        assert r.status_code == 200
        assert r.json() == [{"sm_id": 6, "nombre": "Vendedor Dos"}, {"sm_id": 5, "nombre": "Vendedora Uno"}]


class TestExpuesto:
    def test_me_exposes_the_linked_vendedor(self, client, db, auth_headers, active_user, vendedores):
        sin = client.get("/api/auth/me", headers=auth_headers).json()
        assert (sin["sm_id"], sin["vendedor"]) == (None, None)
        active_user.sm_id = 5
        db.flush()
        con = client.get("/api/auth/me", headers=auth_headers).json()
        assert (con["sm_id"], con["vendedor"]) == (5, "Vendedora Uno")
        # The rest of the payload is unchanged.
        assert (con["id"], con["username"], con["rol"]) == (active_user.id, "testuser", "VENTAS")

    def test_the_users_list_carries_each_vendedor(self, client, db, admin_auth_headers, active_user, vendedores):
        active_user.sm_id = 6
        db.flush()
        rows = {u["id"]: u for u in client.get("/api/usuarios", headers=admin_auth_headers).json()}
        assert (rows[active_user.id]["sm_id"], rows[active_user.id]["vendedor"]) == (6, "Vendedor Dos")
        otro = next(u for i, u in rows.items() if i != active_user.id)
        assert (otro["sm_id"], otro["vendedor"]) == (None, None)
