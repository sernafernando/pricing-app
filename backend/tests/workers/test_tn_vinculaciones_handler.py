"""`tienda_nube.vinculaciones` (tn-vinculaciones S1): every hour, read GBP's TN links and import them. A failed or
empty GBP read writes nothing; the next hour retries."""

# ruff: noqa: F811 -- the fixture is imported and used by name

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.services.tn_vinculaciones.gbp import ErrorLecturaGbp, RelacionGbp
from app.services.tn_vinculaciones.importar import IMPORT_LOCK_KEY
from app.workers.context import WorkerContext
from app.workers.handlers import tn_vinculaciones
from app.workers.handlers.tn_vinculaciones import handler
from app.workers.registry import REGISTRY
from tests.services.tn_vinculaciones.conftest import item, variante, vinc_pg  # noqa: F401


def ctx(segundos: int = 60, *, parar: bool = False) -> WorkerContext:
    return WorkerContext(deadline=datetime.now(UTC) + timedelta(seconds=segundos), stop_requested=lambda: parar)


def relacion() -> RelacionGbp:
    return RelacionGbp(
        tn_product_id=1,
        tn_variant_id=11,
        gbp_relation_id=1,
        item_id=10,
        last_price=Decimal("0"),
        last_promo=Decimal("0"),
        last_stock=Decimal("0"),
        last_update=None,
        disabled=False,
    )


def leer_con(relaciones):
    async def _leer(item_id: int | None = None) -> list[RelacionGbp]:
        if isinstance(relaciones, Exception):
            raise relaciones
        return relaciones

    return _leer


def test_it_is_registered_hourly_and_schedule_only() -> None:
    assert handler in REGISTRY
    assert handler.name == "tienda_nube.vinculaciones"
    assert handler.interval == timedelta(hours=1)
    assert handler.channels == ()
    assert handler.run_at_local is None


@pytest.mark.parametrize("contexto", [ctx(1), ctx(parar=True)])
def test_near_the_deadline_or_stopping_it_reads_nothing(monkeypatch: pytest.MonkeyPatch, contexto) -> None:
    monkeypatch.setattr(tn_vinculaciones, "leer_relaciones_gbp", lambda **_: pytest.fail("read GBP"))

    result = handler.run(contexto)

    assert result.success is True and "skipped" in result.detail


@pytest.mark.postgres
def test_it_imports_gbp_links_and_reports_the_counts(vinc_pg, monkeypatch: pytest.MonkeyPatch) -> None:
    with vinc_pg.begin() as conn:
        item(conn, 10, "7790001")
        variante(conn, 1, 11, "7790001", item_id=10)
        variante(conn, 2, 21, "oculto")
    monkeypatch.setattr(tn_vinculaciones, "leer_relaciones_gbp", leer_con([relacion()]))

    result = handler.run(ctx())

    assert result.success is True
    assert result.detail["relaciones"] == 1
    assert result.detail["por_estado"] == {"falla_gbp": 1, "sin_vincular": 1}
    with vinc_pg.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM tn_vinculos_variante")).scalar_one() == 2


@pytest.mark.postgres
def test_an_import_already_running_is_skipped_not_failed(vinc_pg, monkeypatch: pytest.MonkeyPatch) -> None:
    with vinc_pg.begin() as conn:
        variante(conn, 2, 21, "oculto")
    monkeypatch.setattr(tn_vinculaciones, "leer_relaciones_gbp", leer_con([relacion()]))
    otra = vinc_pg.connect()
    tx = otra.begin()
    otra.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": IMPORT_LOCK_KEY})
    try:
        result = handler.run(ctx())
    finally:
        tx.rollback()
        otra.close()

    assert result.success is True and result.detail == {"skipped": "import_en_curso"}
    with vinc_pg.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM tn_vinculos_variante")).scalar_one() == 0


@pytest.mark.postgres
@pytest.mark.parametrize("respuesta", [ErrorLecturaGbp("scriptTiendaNubeItems: sin respuesta"), []])
def test_a_failed_or_empty_gbp_read_writes_nothing(vinc_pg, monkeypatch: pytest.MonkeyPatch, respuesta) -> None:
    with vinc_pg.begin() as conn:
        variante(conn, 2, 21, "oculto")
    monkeypatch.setattr(tn_vinculaciones, "leer_relaciones_gbp", leer_con(respuesta))

    result = handler.run(ctx())

    assert result.success is False and result.error
    with vinc_pg.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM tn_vinculos_variante")).scalar_one() == 0
