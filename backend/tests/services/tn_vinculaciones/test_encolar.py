"""`encolar.encolar_tn` (tn-vinculaciones, the TN push outbox): the ONE helper every change that moves a TN value
calls. A NEW token per enqueued item with a TN link, the retry fields reset; other items are ignored. It runs in the
caller's transaction and never commits. Invented data on the SQLite `db`."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.models.tn_vinculaciones import TnPushPendiente, TnVinculoVariante
from app.services import web_transferencia
from app.services.tn_vinculaciones import encolar as encolar_modulo
from app.services.tn_vinculaciones.encolar import MOTIVO_PRECIO, encolar_tn, encolar_tn_sin_frenar


def _vinculo(db, variant_id: int, item_id: int | None, estado: str = "ok") -> None:
    db.add(TnVinculoVariante(tn_variant_id=variant_id, tn_product_id=1, item_id=item_id, origen="gbp", estado=estado))


@pytest.fixture()
def vinculos(db):
    _vinculo(db, 101, 10)
    _vinculo(db, 102, 10)  # a second variant of the same item: one row per item
    _vinculo(db, 201, 20, estado="falla_gbp")
    _vinculo(db, 301, None, estado="sin_vincular")
    db.flush()
    return db


def _filas(db) -> dict[int, TnPushPendiente]:
    db.expire_all()
    return {fila.item_id: fila for fila in db.query(TnPushPendiente).all()}


def test_only_linked_items_get_a_row(vinculos) -> None:
    encolados = encolar_tn(vinculos, [10, 20, 30, 10], "porcentaje_tarjeta_tn")

    filas = _filas(vinculos)
    assert encolados == 2
    assert sorted(filas) == [10, 20]
    for fila in filas.values():
        assert uuid.UUID(fila.token).version == 4
        assert fila.motivo == "porcentaje_tarjeta_tn"
        assert fila.intentos == 0 and fila.ultimo_error is None
        assert fila.proximo_intento_at is not None and fila.encolado_at is not None
    assert filas[10].token != filas[20].token


def test_none_enqueues_every_linked_item(vinculos) -> None:
    assert encolar_tn(vinculos, None, "revision_nocturna") == 2
    assert sorted(_filas(vinculos)) == [10, 20]


def test_a_second_enqueue_bumps_the_token_and_resets_the_retry_fields(vinculos) -> None:
    encolar_tn(vinculos, [10], "porcentaje_tarjeta_tn")
    primero = _filas(vinculos)[10].token
    despues = datetime.now(UTC) + timedelta(minutes=30)
    vinculos.query(TnPushPendiente).update({"intentos": 3, "proximo_intento_at": despues, "ultimo_error": "status 422"})
    vinculos.flush()

    encolar_tn(vinculos, [10], "stock")

    fila = _filas(vinculos)[10]
    assert fila.token != primero
    assert (fila.intentos, fila.ultimo_error, fila.motivo) == (0, None, "stock")
    proximo = fila.proximo_intento_at.replace(tzinfo=fila.proximo_intento_at.tzinfo or UTC)
    assert proximo <= datetime.now(UTC)


@pytest.mark.parametrize("vacio", [[], (), set(), [None]])
def test_an_empty_list_makes_no_query(db, query_counter, vacio) -> None:
    with query_counter() as counter:
        assert encolar_tn(db, vacio, "stock") == 0

    assert counter.statements == []


def test_items_without_a_link_write_nothing(vinculos, query_counter) -> None:
    with query_counter() as counter:
        assert encolar_tn(vinculos, [30, 40], "stock") == 0

    assert len(counter.statements) == 1  # the linked-ids read only
    assert _filas(vinculos) == {}


def test_it_is_one_read_and_one_upsert(vinculos, query_counter) -> None:
    with query_counter() as counter:
        encolar_tn(vinculos, [10, 20], "stock")

    assert len(counter.statements) == 2
    assert counter.statements[1].startswith("insert into tn_push_pendiente")


def test_it_never_commits(vinculos, monkeypatch: pytest.MonkeyPatch) -> None:
    def _commit() -> None:
        raise AssertionError("encolar_tn must run in the caller's transaction")

    monkeypatch.setattr(vinculos, "commit", _commit)

    encolar_tn(vinculos, [10], "stock")

    assert list(_filas(vinculos)) == [10]


def test_a_failing_enqueue_without_stopping_is_logged_and_keeps_the_callers_writes(vinculos, monkeypatch) -> None:
    """The outbox is secondary: the change that triggered it (a price, a stock) must still be saved."""
    vinculos.add(TnVinculoVariante(tn_variant_id=401, tn_product_id=1, item_id=40, origen="gbp", estado="ok"))

    def roto(*_args, **_kwargs):
        raise RuntimeError("tn_push_pendiente no existe")

    monkeypatch.setattr(encolar_modulo, "encolar_tn", roto)

    encolar_tn_sin_frenar(vinculos, [10], "stock")

    vinculos.flush()
    assert vinculos.get(TnVinculoVariante, 401) is not None
    assert _filas(vinculos) == {}


@pytest.mark.parametrize("web", [True, False])
def test_the_shared_price_hook_enqueues_its_linked_items(vinculos, monkeypatch, web) -> None:
    """recalcular_tras_cambio_de_precio, the one hook every price writer calls (#2737), enqueues its items."""
    monkeypatch.setattr("app.services.recalcular_markups_service.recalcular_markups_guardados", lambda *_a, **_k: [])
    monkeypatch.setattr(web_transferencia, "bloquear_filas", lambda *_a, **_k: {})
    monkeypatch.setattr(web_transferencia, "ContextoPricing", lambda *_a, **_k: object())
    monkeypatch.setattr(web_transferencia, "recalcular_precios_web", lambda *_a, **_k: None)

    web_transferencia.recalcular_tras_cambio_de_precio(vinculos, [10, 20, 99], "clasica", web=web)

    assert {item: fila.motivo for item, fila in _filas(vinculos).items()} == {10: MOTIVO_PRECIO, 20: MOTIVO_PRECIO}
