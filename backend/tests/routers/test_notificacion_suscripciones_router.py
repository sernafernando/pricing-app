"""`/api/notificaciones/suscripciones/...`: who may change which notifications a user receives.

Owner L48: a user changes his own only with `notificaciones.gestionar_propias`; an admin changes
anyone's with `notificaciones.gestionar`; without either the screen is read-only and every change is 403.
"""

from __future__ import annotations

import pytest

from app.models.notificacion import Notificacion
from app.models.notificacion_suscripcion import NotificacionSuscripcion
from app.services import notificacion_suscripciones as suscripciones

TIPO = "compras.factura_cargada"
ME = "/api/notificaciones/suscripciones/me"


def _url(user_id: int) -> str:
    return f"/api/notificaciones/suscripciones/usuarios/{user_id}"


@pytest.fixture(autouse=True)
def _no_sse(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _noop(*_args, **_kwargs) -> None:
        return None

    from app.api.endpoints import notificacion_suscripciones as router_module

    monkeypatch.setattr(router_module, "sse_publish", _noop)


@pytest.fixture(autouse=True)
def _both_receive_factura_by_default(rol_ventas, rol_admin, grant_permiso) -> None:
    """Muting only stores a row when it differs from the default, so both users receive TIPO today."""
    grant_permiso(rol_ventas, "administracion.ver_alertas_factura")
    grant_permiso(rol_admin, "administracion.ver_alertas_factura")


@pytest.fixture(autouse=True)
def _both_hold_notificaciones_ver(rol_ventas, rol_admin, grant_permiso) -> None:
    """The own-subscription endpoints need the module's own permission on top of the ones each test grants."""
    grant_permiso(rol_ventas, "notificaciones.ver")
    grant_permiso(rol_admin, "notificaciones.ver")


def _rows(db) -> set[tuple[int, str, bool]]:
    return {(r.user_id, r.tipo, r.recibir) for r in db.query(NotificacionSuscripcion).all()}


class TestWithoutPermissions:
    def test_sees_his_subscriptions_read_only(self, client, auth_headers) -> None:
        res = client.get(ME, headers=auth_headers)
        assert res.status_code == 200
        body = res.json()
        assert body["puede_editar"] is False
        assert {t["tipo"] for t in body["tipos"]} == set(suscripciones.TIPOS)

    @pytest.mark.parametrize("recibir", [False, True, None])
    def test_changing_his_own_is_403_and_writes_nothing(self, client, db, auth_headers, recibir) -> None:
        res = client.put(ME, json={"tipo": TIPO, "recibir": recibir}, headers=auth_headers)
        assert res.status_code == 403
        assert _rows(db) == set()

    def test_reading_or_changing_another_user_is_403(self, client, db, auth_headers, admin_user) -> None:
        assert client.get(_url(admin_user.id), headers=auth_headers).status_code == 403
        res = client.put(_url(admin_user.id), json={"tipo": TIPO, "recibir": False}, headers=auth_headers)
        assert res.status_code == 403
        assert _rows(db) == set()


class TestGestionarPropias:
    @pytest.fixture
    def headers(self, rol_ventas, grant_permiso, auth_headers) -> dict:
        grant_permiso(rol_ventas, suscripciones.PERMISO_GESTIONAR_PROPIAS)
        return auth_headers

    def test_mutes_his_own_and_his_unread_rows_go_read(self, client, db, headers, active_user) -> None:
        db.add(Notificacion(user_id=active_user.id, tipo=TIPO, mensaje="m", leida=False))
        db.commit()
        assert client.get(ME, headers=headers).json()["puede_editar"] is True
        res = client.put(ME, json={"tipo": TIPO, "recibir": False}, headers=headers)
        assert res.status_code == 200
        assert res.json()["marcadas_leidas"] == 1
        assert _rows(db) == {(active_user.id, TIPO, False)}
        tipo = next(t for t in res.json()["suscripciones"]["tipos"] if t["tipo"] == TIPO)
        assert tipo["recibe"] is False

    def test_cannot_touch_another_user(self, client, db, headers, admin_user) -> None:
        assert client.get(_url(admin_user.id), headers=headers).status_code == 403
        res = client.put(_url(admin_user.id), json={"tipo": TIPO, "recibir": False}, headers=headers)
        assert res.status_code == 403
        assert _rows(db) == set()

    def test_unknown_tipo_is_422(self, client, headers) -> None:
        assert client.put(ME, json={"tipo": "nope", "recibir": False}, headers=headers).status_code == 422


class TestGestionar:
    @pytest.fixture
    def headers(self, rol_admin, grant_permiso, admin_auth_headers) -> dict:
        grant_permiso(rol_admin, suscripciones.PERMISO_GESTIONAR)
        return admin_auth_headers

    def test_mutes_another_user_and_records_who(self, client, db, headers, active_user, admin_user) -> None:
        res = client.put(_url(active_user.id), json={"tipo": TIPO, "recibir": False}, headers=headers)
        assert res.status_code == 200
        row = db.get(NotificacionSuscripcion, (active_user.id, TIPO))
        assert row.recibir is False and row.actualizado_por_id == admin_user.id
        body = client.get(_url(active_user.id), headers=headers).json()
        assert body["usuario_id"] == active_user.id and body["puede_editar"] is True

    def test_reset_removes_the_override(self, client, db, headers, active_user) -> None:
        client.put(_url(active_user.id), json={"tipo": TIPO, "recibir": False}, headers=headers)
        res = client.put(_url(active_user.id), json={"tipo": TIPO, "recibir": None}, headers=headers)
        assert res.status_code == 200
        assert _rows(db) == set()

    def test_also_changes_his_own(self, client, db, headers, admin_user) -> None:
        assert client.put(ME, json={"tipo": TIPO, "recibir": False}, headers=headers).status_code == 200
        assert _rows(db) == {(admin_user.id, TIPO, False)}

    def test_unknown_user_is_404(self, client, headers) -> None:
        assert client.put(_url(999999), json={"tipo": TIPO, "recibir": False}, headers=headers).status_code == 404
