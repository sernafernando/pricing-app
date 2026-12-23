"""Web Transferencia recompute under concurrency (odd/tasks/web-transf-congruente.md S2, S10; verifier B1/B2).

- A recompute locks the product rows it rewrites: while another transaction is changing a product's Clásica price,
  the recompute waits and then computes from the NEW Clásica, never writing a web price from the old one.
- The worker's full pass commits in chunks: rows are locked a chunk at a time, a failure keeps the chunks already
  done, and the signature is saved only after the last chunk (the next pass retries everything).

The pricing inputs (cost, Clásica markup, commission) are stubbed: what this pins is locking and commits.
Invented data.
"""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import Iterator

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.markup_tienda import TiendaConfig
from app.models.producto import ProductoERP, ProductoPricing
from app.models.producto_precio_origen import ProductoPrecioOrigen
from app.models.web_transferencia import WebTransferenciaCambio, WebTransferenciaEstado
from app.services import recalcular_markups_service as rms
from app.services import web_transferencia as wt
from app.services.costo_si import lote
from app.services.pricing_calculator import calcular_precio_web_transferencia
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

COSTO = 1000.0
COMISION_TN, VARIOS = 1.0, 6.5
STUBS = ["CREATE TABLE usuarios (id INTEGER PRIMARY KEY, nombre TEXT)"]
TABLES = [
    ProductoERP.__table__,
    ProductoPricing.__table__,
    ProductoPrecioOrigen.__table__,
    TiendaConfig.__table__,
    WebTransferenciaCambio.__table__,
    WebTransferenciaEstado.__table__,
]


@pytest.fixture(scope="module")
def pg() -> Iterator[Engine]:
    with throwaway_schema("web_transf_conc", TABLES, STUBS) as engine:
        yield engine


@pytest.fixture(autouse=True)
def _entradas(pg: Engine, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Cost 1000 for everyone; the Clásica markup is read off the Clásica price (2000 -> 100 %, 3000 -> 200 %)."""
    monkeypatch.setattr(wt, "obtener_tipo_cambio_actual", lambda db, moneda="USD": 1000.0)
    monkeypatch.setattr(wt, "resolver_costos_envio_batch", lambda db, ids: {})
    monkeypatch.setattr(
        wt, "obtener_constantes_pricing", lambda db: {"comision_tienda_nube": COMISION_TN, "varios": VARIOS}
    )
    monkeypatch.setattr(wt, "obtener_grupo_subcategoria", lambda db, sub: 1)
    # The worker pass's markup half has its own tests (test_web_transferencia_congruente.py); this schema has no
    # rate or commission tables, so the web-price chunks are what these tests exercise.
    monkeypatch.setattr(wt, "_recalcular_markups_guardados", lambda db, tamano_lote: None)
    monkeypatch.setattr(
        lote, "actuales", lambda db, ids, tipo_cambio=None: {i: SimpleNamespace(costo_ars=COSTO) for i in ids}
    )
    monkeypatch.setattr(
        rms, "markup_clasica_vivo", lambda db, p, e, costo, envio, grupo: (float(p.precio_lista_ml) / costo - 1) * 100
    )
    yield
    with pg.begin() as conn:
        for tabla in ("web_transferencia_cambios", "web_transferencia_estado", "productos_pricing", "productos_erp"):
            conn.execute(text(f"DELETE FROM {tabla}"))


def _sembrar(engine: Engine, item_ids: list[int], clasica: float = 2000.0) -> None:
    with sessionmaker(bind=engine)() as db:
        for item_id in item_ids:
            db.add(ProductoERP(item_id=item_id, codigo=str(item_id), descripcion=f"P{item_id}", iva=21.0))
        db.flush()
        for item_id in item_ids:
            db.add(
                ProductoPricing(
                    item_id=item_id,
                    precio_lista_ml=clasica,
                    participa_web_transferencia=True,
                    porcentaje_markup_web=10.0,
                    precio_web_transferencia=1.0,
                )
            )
        db.commit()


def _precio_esperado(markup_clasica: float) -> float:
    r = calcular_precio_web_transferencia(COSTO, 21.0, (markup_clasica + 10.0) / 100, COMISION_TN, VARIOS)
    return round(float(r["precio"]), 2)


def _precio_con_n(markup_clasica: float, n: float) -> float:
    r = calcular_precio_web_transferencia(COSTO, 21.0, (markup_clasica + n) / 100, COMISION_TN, VARIOS)
    return round(float(r["precio"]), 2)


def _precio_web(engine: Engine, item_id: int) -> float:
    with engine.connect() as conn:
        return float(
            conn.execute(
                text("SELECT precio_web_transferencia FROM productos_pricing WHERE item_id = :i"), {"i": item_id}
            ).scalar_one()
        )


def test_recompute_waits_for_a_clasica_edit_and_uses_the_new_clasica(pg: Engine) -> None:
    engine = pg
    _sembrar(engine, [101])
    Sesion = sessionmaker(bind=engine)
    editor: Session = Sesion()
    editor.execute(text("UPDATE productos_pricing SET precio_lista_ml = 3000 WHERE item_id = 101"))  # holds the row

    errores: list[BaseException] = []

    def recalcular() -> None:
        with Sesion() as db:
            try:
                db.execute(text("SET lock_timeout = '15s'"))
                wt.recalcular_precios_web(db, [101], wt.MOTIVO_TC)
                db.commit()
            except BaseException as exc:  # noqa: BLE001 -- surfaced by the assertion below
                errores.append(exc)

    hilo = threading.Thread(target=recalcular)
    hilo.start()
    time.sleep(1.0)
    esperaba = hilo.is_alive()
    editor.commit()
    editor.close()
    hilo.join(20)

    assert not errores
    assert esperaba, "the recompute did not wait for the row being edited"
    assert _precio_web(engine, 101) == _precio_esperado(200.0)


def test_a_product_that_breaks_the_transaction_is_isolated_and_the_pass_completes(
    pg: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#2420 review: a product whose computation hits a database error (which aborts a Postgres transaction) is
    rolled back alone, reported, and the pass goes on and saves its signature."""
    engine = pg
    _sembrar(engine, [201, 202, 203, 204, 205])
    original = rms.markup_clasica_vivo

    def rompe_en_203(db, p, e, costo, envio, grupo):
        if p.item_id == 203:
            db.execute(text("SELECT 1 / 0"))
        return original(db, p, e, costo, envio, grupo)

    monkeypatch.setattr(rms, "markup_clasica_vivo", rompe_en_203)

    with sessionmaker(bind=engine)() as db:
        resumen = wt.recalcular_si_cambio_global(db, tamano_lote=2)

    assert resumen.omitidos == [(203, wt.ERROR_CALCULO)] and resumen.cambiados == [201, 202, 204, 205]
    assert _precio_web(engine, 203) == 1.0
    assert [_precio_web(engine, i) for i in (201, 202, 204, 205)] == [_precio_esperado(100.0)] * 4
    with sessionmaker(bind=engine)() as db:
        assert wt.firma_aplicada(db) == wt.firma_global(db)


def test_worker_pass_commits_by_chunks_and_saves_the_signature_last(
    pg: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A chunk that fails as a whole (not one product) keeps the chunks already committed and saves no signature;
    the next pass redoes only what changed."""
    engine = pg
    _sembrar(engine, [201, 202, 203, 204, 205])
    original = wt.recalcular_precios_web
    llamadas = []

    def falla_el_tercer_lote(db, ids, *a, **k):
        llamadas.append(ids)
        if len(llamadas) == 3:
            raise RuntimeError("boom")
        return original(db, ids, *a, **k)

    monkeypatch.setattr(wt, "recalcular_precios_web", falla_el_tercer_lote)

    with sessionmaker(bind=engine)() as db, pytest.raises(RuntimeError):
        wt.recalcular_si_cambio_global(db, tamano_lote=2)

    esperado = _precio_esperado(100.0)
    assert [_precio_web(engine, i) for i in (201, 202, 203, 204)] == [esperado] * 4
    assert _precio_web(engine, 205) == 1.0
    with sessionmaker(bind=engine)() as db:
        assert wt.firma_aplicada(db) is None

    monkeypatch.setattr(wt, "recalcular_precios_web", original)
    with sessionmaker(bind=engine)() as db:
        resumen = wt.recalcular_si_cambio_global(db, tamano_lote=2)
        assert resumen is not None and resumen.cambiados == [205] and resumen.sin_cambio == 4
    with sessionmaker(bind=engine)() as db:
        assert wt.firma_aplicada(db) == wt.firma_global(db)
        assert {r.lote_id for r in db.query(WebTransferenciaCambio).filter_by(item_id=205)} == {resumen.lote_id}


def test_bulk_n_edit_and_a_worker_chunk_do_not_deadlock(pg: Engine) -> None:
    """Verifier #2420 B2: rows whose PK order is the reverse of their item order (1,856 such pairs in prod). The worker
    locks by item; the bulk tool must too, BEFORE changing n, or each holds one row the other one waits for."""
    engine = pg
    _sembrar(engine, [302])  # lower PK, higher item_id
    _sembrar(engine, [301])
    Sesion = sessionmaker(bind=engine)
    worker_tiene_301 = threading.Event()
    errores: list[BaseException] = []

    def worker() -> None:
        with Sesion() as db:
            try:
                db.execute(text("SET lock_timeout = '15s'"))
                db.execute(text("SELECT 1 FROM productos_pricing WHERE item_id = 301 FOR UPDATE"))
                worker_tiene_301.set()
                time.sleep(1.0)  # the bulk run starts meanwhile
                wt.recalcular_precios_web(db, [301, 302], wt.MOTIVO_TC)
                db.commit()
            except BaseException as exc:  # noqa: BLE001 -- surfaced by the assertion below
                errores.append(exc)

    def masivo() -> None:
        worker_tiene_301.wait(10)
        with Sesion() as db:
            try:
                db.execute(text("SET lock_timeout = '15s'"))
                filas = wt.bloquear_filas(db, [302, 301])
                for fila in filas.values():
                    fila.porcentaje_markup_web = 20.0
                wt.recalcular_precios_web(db, [301, 302], wt.MOTIVO_MASIVO, forzar=True)
                db.commit()
            except BaseException as exc:  # noqa: BLE001
                errores.append(exc)

    hilos = [threading.Thread(target=worker), threading.Thread(target=masivo)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join(30)

    assert not errores, errores
    assert [_precio_web(engine, i) for i in (301, 302)] == [_precio_con_n(100.0, 20.0)] * 2


def test_sync_markup_recompute_and_a_worker_chunk_do_not_deadlock(pg: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifier #2420 note: the admin /sync `recalcular_markups` rewrote `markup_calculado` on every row in one
    transaction, flushed in PK order, while the worker (now on every dollar change) locks in item order. It now locks
    and commits in item-ordered chunks like the worker."""
    engine = pg
    _sembrar(engine, [402])  # lower PK, higher item_id
    _sembrar(engine, [401])
    monkeypatch.setattr(rms, "obtener_tipo_cambio_actual", lambda db, moneda="USD": 1000.0)
    monkeypatch.setattr(rms, "resolver_costos_envio_batch", lambda db, ids: {})
    # The sync rewrites every stored markup through the shared recompute (the cost comes from `lote.actuales`, stubbed
    # above); the commission tables do not exist in this schema, so every figure but the Clásica one is stubbed.
    monkeypatch.setattr(
        rms,
        "ContextoPricing",
        lambda db: SimpleNamespace(
            constantes={"comision_tienda_nube": COMISION_TN, "varios": VARIOS},
            grupo=lambda s: 1,
            precargar_ofertas=lambda ids, **k: None,  # no offer tables here; the offer markup is stubbed below
        ),
    )
    monkeypatch.setattr(rms, "calcular_markup_rebate", lambda *a, **k: None)
    monkeypatch.setattr(rms, "calcular_markup_oferta", lambda *a, **k: None)
    monkeypatch.setattr(rms, "_markup_clasica", lambda db, p, e, costo, envio, grupo, contexto=None: 55.0)
    Sesion = sessionmaker(bind=engine)
    worker_tiene_401 = threading.Event()
    errores: list[BaseException] = []
    resultado: dict = {}

    def worker() -> None:
        with Sesion() as db:
            try:
                db.execute(text("SET lock_timeout = '15s'"))
                db.execute(text("SELECT 1 FROM productos_pricing WHERE item_id = 401 FOR UPDATE"))
                worker_tiene_401.set()
                time.sleep(1.0)  # the sync starts meanwhile
                wt.recalcular_precios_web(db, [401, 402], wt.MOTIVO_TC)
                db.commit()
            except BaseException as exc:  # noqa: BLE001 -- surfaced by the assertion below
                errores.append(exc)

    def sync() -> None:
        worker_tiene_401.wait(10)
        with Sesion() as db:
            try:
                db.execute(text("SET lock_timeout = '15s'"))
                resultado.update(rms.recalcular_markups(db))
            except BaseException as exc:  # noqa: BLE001
                errores.append(exc)

    hilos = [threading.Thread(target=worker), threading.Thread(target=sync)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join(30)

    assert not errores, errores
    assert resultado == {"status": "success", "actualizados": 2, "errores": 0}
    with engine.connect() as conn:
        markups = conn.execute(
            text("SELECT markup_calculado FROM productos_pricing WHERE item_id IN (401, 402) ORDER BY item_id")
        ).scalars()
        assert [float(m) for m in markups] == [55.0, 55.0]
