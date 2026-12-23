"""The API of the "Envío a GBP" panel in the "Pedidos" tab (tn-pedidos-gbp S1, S2, S7).

- Reading (switch, send rows, history, backlog comparison) needs `tn.vinculaciones.ver`, like the tab.
- Changing the switch or its allowlist needs `tienda_nube.enviar_pedidos_gbp` (owner 22/12: "ponele un switch al p3");
  every change is audited with who did it.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.models.tn_order_gbp import TnOrderGbpEnvio, TnPedidosGbpConfigHistorial
from app.services.tn_pedidos_gbp import config
from tests.services.tn_pedidos_sombra.conftest import NOW, seed_order

URL = "/api/tn-pedidos-gbp"
VER = "tn.vinculaciones.ver"
ENVIAR = "tienda_nube.enviar_pedidos_gbp"


@pytest.fixture()
def puede_ver(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, VER)


@pytest.fixture()
def puede_enviar(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, VER)
    grant_permiso(rol_ventas, ENVIAR)


class TestPermisos:
    @pytest.mark.parametrize("path", ["", "/cambios", "/comparacion-backlog"])
    def test_reading_needs_ver(self, client, auth_headers, path) -> None:
        r = client.get(URL + path, headers=auth_headers)

        assert r.status_code == 403, r.text

    def test_changing_the_switch_needs_its_own_permission(self, client, db, auth_headers, puede_ver) -> None:
        r = client.put(f"{URL}/config", json={"enabled": True, "only_orders": []}, headers=auth_headers)

        assert r.status_code == 403, r.text
        assert ENVIAR in r.text
        assert config.leer(db).enabled is False
        assert client.get(URL, headers=auth_headers).json()["puede_cambiar"] is False


class TestSwitch:
    def test_off_by_default_with_no_rows(self, client, auth_headers, puede_ver) -> None:
        r = client.get(URL, headers=auth_headers)

        assert r.status_code == 200, r.text
        cuerpo = r.json()
        assert cuerpo["config"] == {
            "enabled": False,
            "only_orders": [],
            "send_from": None,
            "updated_at": None,
            "updated_by": None,
        }
        assert cuerpo["canal_configurado"] is False
        assert cuerpo["counts"] == {"sending": 0, "created": 0, "uncertain": 0, "failed": 0, "gbp_exists": 0}
        assert cuerpo["filas"] == []

    def test_turning_it_on_with_an_allowlist_is_audited_with_the_user(
        self, client, db, auth_headers, active_user, puede_enviar
    ) -> None:
        r = client.put(
            f"{URL}/config", json={"enabled": True, "only_orders": [2153740202, 2153740201]}, headers=auth_headers
        )

        assert r.status_code == 200, r.text
        guardada = r.json()
        assert guardada["enabled"] is True and guardada["only_orders"] == [2153740201, 2153740202]
        assert guardada["send_from"] is not None  # turned on without a date: from now on
        assert guardada["updated_by"] == active_user.nombre
        (cambio,) = db.query(TnPedidosGbpConfigHistorial).all()
        assert cambio.usuario_id == active_user.id and cambio.despues["enabled"] is True

        historial = client.get(f"{URL}/cambios", headers=auth_headers).json()
        assert [(h["usuario"], h["antes"]["enabled"], h["despues"]["enabled"]) for h in historial] == [
            (active_user.nombre, False, True)
        ]
        assert client.get(URL, headers=auth_headers).json()["puede_cambiar"] is True

    def test_too_many_orders_in_the_allowlist_is_refused(self, client, auth_headers, puede_enviar) -> None:
        r = client.put(
            f"{URL}/config", json={"enabled": True, "only_orders": list(range(1, 300))}, headers=auth_headers
        )

        assert r.status_code == 422, r.text


class TestFilas:
    def test_the_send_rows_with_their_tn_number_newest_first(self, client, db, auth_headers, puede_ver) -> None:
        for tn_id, number in ((11, 501), (12, 502)):
            seed_order(db, tn_id, lines=(), number=number)
        db.add_all(
            [
                TnOrderGbpEnvio(
                    tn_order_id=11,
                    state="created",
                    soh_id=7101,
                    ssos_id=20,
                    annotation_done=True,
                    attempts=1,
                    claimed_at=NOW - timedelta(hours=1),
                    sent_at=NOW - timedelta(hours=1),
                ),
                TnOrderGbpEnvio(tn_order_id=12, state="uncertain", attempts=1, claimed_at=NOW, error="PedidoIncierto"),
            ]
        )
        db.flush()

        cuerpo = client.get(URL, headers=auth_headers).json()

        assert cuerpo["counts"]["created"] == 1 and cuerpo["counts"]["uncertain"] == 1
        assert [(f["tn_order_id"], f["number"], f["state"], f["soh_id"], f["error"]) for f in cuerpo["filas"]] == [
            (12, 502, "uncertain", None, "PedidoIncierto"),
            (11, 501, "created", 7101, None),
        ]


def test_the_backlog_comparison_is_served(client, auth_headers, puede_ver) -> None:
    r = client.get(f"{URL}/comparacion-backlog", headers=auth_headers)

    assert r.status_code == 200, r.text
    assert r.json()["total"] == 0 and [p["nombre"] for p in r.json()["periodos"]] == ["antes_30_11", "desde_30_11"]
