"""The switch of "Pricing creates each TN order in GBP" (tn-pedidos-gbp S1, S2). Owner 22/12: "ponele un switch al p3".
OFF by default; every change leaves a history row; turning it on without a "send from" date sets it to now, so the
backlog is never sent by accident; the allowlist limits it to a few orders."""

from __future__ import annotations

from datetime import timedelta

from app.models.tn_order_gbp import TnPedidosGbpConfigHistorial
from app.services.tn_pedidos_gbp import config
from tests.services.tn_pedidos_sombra.conftest import NOW


def test_off_with_no_allowlist_when_nothing_was_saved(db) -> None:
    actual = config.leer(db)

    assert (actual.enabled, actual.only_orders, actual.send_from) == (False, [], None)


def test_a_change_is_saved_with_its_history(db, admin_user) -> None:
    config.guardar(db, usuario_id=admin_user.id, enabled=True, only_orders=[5, 3, 5], send_from=NOW, now=NOW)

    actual = config.leer(db)
    assert (actual.enabled, actual.only_orders, actual.send_from, actual.updated_by_id) == (
        True,
        [3, 5],
        NOW,
        admin_user.id,
    )
    (cambio,) = db.query(TnPedidosGbpConfigHistorial).all()
    assert cambio.usuario_id == admin_user.id
    assert cambio.antes == {"enabled": False, "only_orders": [], "send_from": None}
    assert cambio.despues == {"enabled": True, "only_orders": [3, 5], "send_from": NOW.isoformat()}


def test_turning_it_on_without_a_date_sends_only_from_now(db) -> None:
    config.guardar(db, usuario_id=None, enabled=True, only_orders=[], send_from=None, now=NOW)

    assert config.leer(db).send_from == NOW


def test_saving_the_same_values_leaves_no_history(db) -> None:
    config.guardar(db, usuario_id=None, enabled=False, only_orders=[], send_from=None, now=NOW)

    assert db.query(TnPedidosGbpConfigHistorial).count() == 0


class TestPermite:
    def cfg(self, **over):
        base = {"enabled": True, "only_orders": [], "send_from": NOW - timedelta(hours=1)}
        base.update(over)
        return config.Config(**base)

    def test_off_allows_nothing(self) -> None:
        assert not config.permite(self.cfg(enabled=False), 1, NOW)

    def test_on_allows_every_order_from_send_from(self) -> None:
        assert config.permite(self.cfg(), 1, NOW)
        assert not config.permite(self.cfg(), 1, NOW - timedelta(hours=2))
        assert not config.permite(self.cfg(), 1, None)

    def test_an_allowlist_allows_only_its_orders(self) -> None:
        assert config.permite(self.cfg(only_orders=[1, 2]), 2, NOW)
        assert not config.permite(self.cfg(only_orders=[1, 2]), 3, NOW)
