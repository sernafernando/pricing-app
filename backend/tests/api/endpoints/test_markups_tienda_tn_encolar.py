"""Setup Markups' config PUT (`actualizar_config_valor`) and the TN push outbox (tn-vinculaciones): changing
`porcentaje_tarjeta_tn` moves the TN price of every linked item, so all of them are enqueued (motivo
`porcentaje_tarjeta_tn`) in the same transaction; the same value, or any other key, enqueues nothing. The response and
the stored value are as before. Invented data on the SQLite `db`."""

from __future__ import annotations

import pytest

from app.api.endpoints import markups_tienda as emt
from app.models.markup_tienda import TiendaConfig
from app.models.tn_vinculaciones import TnPushPendiente, TnVinculoVariante

CLAVE = "porcentaje_tarjeta_tn"


@pytest.fixture()
def mundo(db, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(emt, "verificar_permiso", lambda *a, **k: True)
    for variant_id, item_id in ((101, 10), (102, 10), (201, 20), (301, None)):
        db.add(
            TnVinculoVariante(
                tn_variant_id=variant_id,
                tn_product_id=1,
                item_id=item_id,
                origen="gbp",
                estado="ok" if item_id else "sin_vincular",
            )
        )
    db.add(TiendaConfig(clave=CLAVE, valor=10))
    db.flush()
    return db


def _pendientes(db) -> dict[int, str]:
    db.expire_all()
    return {fila.item_id: fila.motivo for fila in db.query(TnPushPendiente).all()}


def _put(db, user, clave: str, valor: float) -> dict:
    return emt.actualizar_config_valor(clave, emt.ConfigUpdate(valor=valor), db=db, current_user=user)


def test_a_changed_card_percentage_enqueues_every_linked_item(mundo, active_user) -> None:
    respuesta = _put(mundo, active_user, CLAVE, 12.5)

    assert respuesta == {"success": True, "clave": CLAVE, "valor": 12.5}
    assert _pendientes(mundo) == {10: CLAVE, 20: CLAVE}
    assert mundo.query(TiendaConfig).filter_by(clave=CLAVE).one().valor == 12.5


def test_the_same_card_percentage_enqueues_nothing(mundo, active_user) -> None:
    respuesta = _put(mundo, active_user, CLAVE, 10)

    assert respuesta == {"success": True, "clave": CLAVE, "valor": 10}
    assert _pendientes(mundo) == {}


def test_a_first_card_percentage_is_a_change(db, active_user, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(emt, "verificar_permiso", lambda *a, **k: True)
    db.add(TnVinculoVariante(tn_variant_id=101, tn_product_id=1, item_id=10, origen="gbp", estado="ok"))
    db.flush()

    _put(db, active_user, CLAVE, 10)

    assert _pendientes(db) == {10: CLAVE}


def test_other_keys_keep_their_behaviour_and_enqueue_nothing(mundo, active_user) -> None:
    respuesta = _put(mundo, active_user, "markup_web_tarjeta", 5)

    assert respuesta == {"success": True, "clave": "markup_web_tarjeta", "valor": 5}
    assert mundo.query(TiendaConfig).filter_by(clave="markup_web_tarjeta").one().valor == 5
    assert mundo.query(TiendaConfig).filter_by(clave=CLAVE).one().valor == 10
    assert _pendientes(mundo) == {}
