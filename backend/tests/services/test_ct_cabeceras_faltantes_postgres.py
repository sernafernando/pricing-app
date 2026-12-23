"""Purchase documents whose lines reached the mirror without their header (`ct_cabeceras_faltantes`).

GBP's header syncs read by document date (`sync_commercial_transactions_guid --days 7`, the incremental from the 1st
of the month), so an invoice dated weeks back but loaded today never gets its `tb_commercial_transactions` row, while
its lines arrive by id. Without the header the purchase is out of the costo SI average and GBP's own list rewrite at
its load looks manual (L23 reset). Shaped like item 1249 on 16/12 (handoffs inbox 17/12); invented data."""

from __future__ import annotations

import asyncio
from datetime import date, datetime
from decimal import Decimal
from typing import Iterator

import httpx
import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import sessionmaker

from app.services import ct_cabeceras_faltantes as faltantes
from app.services.costo_si import recompute
from tests.services.costo_si import _world as w

pytestmark = pytest.mark.postgres

D = Decimal
ITEM = 5301
CARGADA = datetime(2026, 12, 16, 16, 5, 10, 90_000)
HOY = date(2026, 12, 17)


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with w.world("ct_cab") as engine:
        yield engine


@pytest.fixture(autouse=True)
def _clean(engine: Engine) -> Iterator[None]:
    w.run(
        engine,
        "INSERT INTO tb_sale_document (sd_id, sd_desc, sd_ispurchase, sd_plusorminus) VALUES (101, 'Factura', true, 1)",
    )
    yield
    w.clean(engine)


def _registro(ct: int, **cambios: object) -> dict:
    """The header as GBP's `scriptCommercial` returns it."""
    base = {
        "comp_id": 1,
        "bra_id": 1,
        "ct_transaction": ct,
        "ct_pointOfSale": 47,
        "ct_kindOf": "A",
        "ct_docNumber": "00000761",
        "ct_date": "2026-11-06T00:00:00",
        "ct_cd": CARGADA.isoformat(),
        "supp_id": 18,
        "user_id": 50040,
        "sd_id": 101,
        "ct_guid": f"00000000-0000-0000-0000-{ct:012d}",
        # Columns only the 5-minute header sync writes: the sale order, fiscal and web-shop links.
        "ct_soh_id": 7001,
        "ct_soh_bra_id": 3,
        "ct_documentNumber": "A-0047-00000761",
        "ct_FEIdNumber": "75123456789012",
        "ct_CAI": "CAI-761",
        "ws_internalID": "WS-761",
    }
    base.update(cambios)
    return base


def _factura_sin_cabecera(engine: Engine) -> int:
    """List 25 at the start; an invoice dated 11-06, 100 at 20, loaded on 12-16 16:05:10 with GBP's list rewrite at
    that instant, whose header never reached the mirror."""
    w.producto(engine, ITEM)
    w.costo_lista(engine, ITEM, datetime(2026, 10, 21, 9, 0), "25")
    w.factura(engine, ITEM, date(2026, 10, 20), datetime(2026, 10, 20, 10), 50, "30", previo=150)
    ct = w.factura(
        engine,
        ITEM,
        date(2026, 11, 6),
        datetime(2026, 12, 16),
        100,
        "20",
        previo=200,
        cargada=CARGADA,
        usuario=50040,
    )
    w.costo_lista(engine, ITEM, CARGADA, "20", usuario=50040)
    w.run(engine, "DELETE FROM tb_commercial_transactions WHERE ct_transaction = :ct", ct=ct)
    _posterior(engine)
    w.run(engine, "DELETE FROM costo_si_dirty")
    return ct


def _posterior(engine: Engine) -> int:
    """A later document already in the mirror (a sale, no lines): the 5-minute sync's mark is past the gap, as on prod
    (981619 after 981618)."""
    ct = next(w._ids)
    w.run(
        engine,
        "INSERT INTO tb_commercial_transactions (ct_transaction, bra_id, sd_id, ct_date, ct_cd) "
        "VALUES (:ct, 1, 999, :d, :d)",
        ct=ct,
        d=datetime(2026, 12, 16, 16, 10),
    )
    return ct


def _recalcular(engine: Engine) -> None:
    with sessionmaker(bind=engine, autoflush=False)() as db:
        recompute.recalcular(db, ITEM, motivo="test")
        db.commit()


def _sincronizar(engine: Engine, respuesta: object, monkeypatch: pytest.MonkeyPatch) -> dict:
    pedidos: list[int] = []

    async def pedir(ct: int) -> list:
        pedidos.append(ct)
        return respuesta(ct) if callable(respuesta) else respuesta

    monkeypatch.setattr(faltantes, "_pedir_a_gbp", pedir)
    with sessionmaker(bind=engine, autoflush=False)() as db:
        resultado = asyncio.run(faltantes.sincronizar(db, hoy=HOY))
    resultado["pedidos"] = pedidos
    return resultado


def test_without_its_header_the_invoice_is_out_of_the_average_and_its_list_rewrite_resets(engine: Engine) -> None:
    """The bug as found on 1249: the purchase is missing and GBP's rewrite at its load counts as a manual reset."""
    _factura_sin_cabecera(engine)

    _recalcular(engine)

    assert [(p[0], p[5]) for p in w.pasos(engine, ITEM)] == [("inicio", D("25.00000")), ("lista", D("20.00000"))]


def test_a_document_with_lines_and_no_header_is_listed(engine: Engine) -> None:
    ct = _factura_sin_cabecera(engine)

    with sessionmaker(bind=engine)() as db:
        assert faltantes.faltantes(db, hoy=HOY) == [ct]


def test_lines_with_their_header_or_older_than_the_window_are_not_listed(engine: Engine) -> None:
    ct = _factura_sin_cabecera(engine)
    vieja = w.factura(engine, ITEM, date(2026, 3, 1), datetime(2026, 3, 2), 5, "25", previo=0)
    w.run(engine, "DELETE FROM tb_commercial_transactions WHERE ct_transaction = :ct", ct=vieja)
    _posterior(engine)

    with sessionmaker(bind=engine)() as db:
        assert faltantes.faltantes(db, hoy=HOY) == [ct]
        assert faltantes.faltantes(db, desde=date(2026, 1, 1), hoy=HOY) == sorted([vieja, ct], reverse=True)


def test_the_sync_brings_the_header_and_the_costo_si_takes_the_purchase_without_a_reset(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the header back: GBP's list rewrite at its load is automatic again (no reset) and the purchase enters the
    average; the header's insert queues the product (`costo_si_erp_ct`)."""
    ct = _factura_sin_cabecera(engine)

    resultado = _sincronizar(engine, lambda pedido: [_registro(pedido)], monkeypatch)

    assert (resultado["faltantes"], resultado["insertadas"], resultado["pedidos"]) == (1, 1, [ct])
    cabecera = w.rows(
        engine,
        "SELECT ct_date, ct_cd, user_id, supp_id, ct_docnumber, ct_guid::text FROM tb_commercial_transactions "
        "WHERE ct_transaction = :ct",
        ct=ct,
    )
    assert cabecera == [
        (
            datetime(2026, 11, 6),
            CARGADA,
            50040,
            18,
            "00000761",
            f"00000000-0000-0000-0000-{ct:012d}",
        )
    ]
    assert [fila[0] for fila in w.encolados(engine)] == [ITEM]

    _recalcular(engine)

    pasos = w.pasos(engine, ITEM)
    assert [(p[0], p[1], p[2]) for p in pasos] == [
        ("inicio", date(2026, 11, 1), 200),
        ("compra", date(2026, 11, 6), 100),
    ]
    assert D("20") < pasos[-1][5] < D("25")


def test_only_the_asked_document_is_kept_when_gbp_answers_with_others(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    ct = _factura_sin_cabecera(engine)

    resultado = _sincronizar(engine, lambda pedido: [_registro(pedido + 1), _registro(pedido)], monkeypatch)

    assert resultado["insertadas"] == 1
    assert w.rows(
        engine,
        "SELECT ct_transaction FROM tb_commercial_transactions WHERE ct_transaction >= :ct AND sd_id = 101",
        ct=ct,
    ) == [(ct,)]


def test_a_gbp_answer_that_ignored_the_document_filter_writes_nothing(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A whole window back means GBP did not filter by `ctTransaction`: stop rather than trust it."""
    ct = _factura_sin_cabecera(engine)
    ventana = [_registro(ct + n) for n in range(1, faltantes.MAX_FILAS_POR_PEDIDO + 2)]

    with pytest.raises(faltantes.FiltroIgnorado):
        _sincronizar(engine, ventana, monkeypatch)

    assert w.rows(
        engine, "SELECT count(*) FROM tb_commercial_transactions WHERE ct_transaction >= :ct AND sd_id = 101", ct=ct
    ) == [(0,)]


def test_a_document_gbp_no_longer_returns_is_reported_and_not_invented(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    ct = _factura_sin_cabecera(engine)

    resultado = _sincronizar(engine, [], monkeypatch)

    assert (resultado["insertadas"], resultado["sin_respuesta"]) == (0, [ct])
    assert w.rows(engine, "SELECT count(*) FROM tb_commercial_transactions WHERE ct_transaction = :ct", ct=ct) == [(0,)]


def _script(engine: Engine, monkeypatch: pytest.MonkeyPatch, *args: str) -> None:
    from app.scripts import costo_si_cabeceras_faltantes as script

    async def pedir(ct: int) -> list:
        return [_registro(ct)]

    monkeypatch.setattr(faltantes, "_pedir_a_gbp", pedir)
    monkeypatch.setattr(script, "SessionLocal", sessionmaker(bind=engine, autoflush=False))
    assert script.main(["--desde", "2026-12-01", *args]) == 0


def test_the_backfill_dry_run_prints_the_header_and_the_cost_before_and_after_and_keeps_nothing(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ct = _factura_sin_cabecera(engine)
    _recalcular(engine)
    pasos = w.pasos(engine, ITEM)

    _script(engine, monkeypatch)

    salida = capsys.readouterr().out
    assert (
        f"  {ct}: doc A 47-00000761 supp 18 dated 2026-11-06T00:00:00 loaded {CARGADA.isoformat()} by 50040" in salida
    )
    fila = next(linea for linea in salida.splitlines() if linea.startswith(f"  {ITEM} | "))
    antes, despues = (D(x) for x in fila.split(" | ")[4:6])
    assert antes == D("20.00000") and D("20") < despues < D("25")
    assert "current costo SI changes for 1" in salida and "DRY-RUN" in salida
    assert w.rows(engine, "SELECT count(*) FROM tb_commercial_transactions WHERE ct_transaction = :ct", ct=ct) == [(0,)]
    assert w.pasos(engine, ITEM) == pasos


def test_the_backfill_applied_prints_the_cost_before_and_after_inserts_the_header_and_queues_its_products(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ct = _factura_sin_cabecera(engine)

    _recalcular(engine)

    _script(engine, monkeypatch, "--aplicar")

    salida = capsys.readouterr().out
    assert "APPLIED: 1 headers inserted" in salida
    fila = next(linea for linea in salida.splitlines() if linea.startswith(f"  {ITEM} | "))
    assert D(fila.split(" | ")[4]) == D("20.00000") and D("20") < D(fila.split(" | ")[5]) < D("25")
    assert w.rows(engine, "SELECT count(*) FROM tb_commercial_transactions WHERE ct_transaction = :ct", ct=ct) == [(1,)]
    assert [fila[0] for fila in w.encolados(engine)] == [ITEM]


def _otra_sin_cabecera(engine: Engine) -> int:
    """A second old-dated invoice of the same product, loaded later, whose header is missing too."""
    ct = w.factura(engine, ITEM, date(2026, 11, 8), datetime(2026, 12, 16), 10, "21", previo=300)
    w.run(engine, "DELETE FROM tb_commercial_transactions WHERE ct_transaction = :ct", ct=ct)
    _posterior(engine)
    return ct


def test_the_newest_documents_are_asked_first_so_stuck_old_ones_never_crowd_them_out(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A document GBP never answers for stays missing; with the per-run cap the newest ones must still be asked."""
    vieja = _factura_sin_cabecera(engine)
    nueva = _otra_sin_cabecera(engine)
    monkeypatch.setattr(faltantes, "MAX_POR_CORRIDA", 1)

    resultado = _sincronizar(engine, lambda pedido: [_registro(pedido)], monkeypatch)

    assert (resultado["pedidos"], resultado["insertadas"]) == ([nueva], 1)
    assert vieja < nueva


def test_a_gbp_error_on_one_document_is_reported_and_the_others_still_land(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    falla = _factura_sin_cabecera(engine)
    bien = _otra_sin_cabecera(engine)

    def respuesta(pedido: int) -> list:
        if pedido == falla:
            raise httpx.ConnectTimeout("GBP timed out")
        return [_registro(pedido)]

    resultado = _sincronizar(engine, respuesta, monkeypatch)

    assert (resultado["insertadas"], resultado["errores"]) == (1, [falla])
    assert w.rows(
        engine,
        "SELECT ct_transaction FROM tb_commercial_transactions WHERE ct_transaction >= :ct AND sd_id = 101",
        ct=falla,
    ) == [(bien,)]


def test_a_gbp_down_stops_the_run_after_a_few_failed_requests_in_a_row(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Inside the 5-minute sync: with GBP down, a few timeouts in a row end the step instead of one per document."""
    _factura_sin_cabecera(engine)
    for _ in range(faltantes.MAX_ERRORES_SEGUIDOS + 2):
        _otra_sin_cabecera(engine)

    def respuesta(pedido: int) -> list:
        raise httpx.ConnectTimeout("GBP timed out")

    resultado = _sincronizar(engine, respuesta, monkeypatch)

    assert len(resultado["pedidos"]) == faltantes.MAX_ERRORES_SEGUIDOS
    assert (resultado["insertadas"], resultado["errores"]) == (0, resultado["pedidos"])


def test_the_header_gets_every_column_the_5_minute_sync_writes(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify #2769 blocker 1: nothing fills a header's sale order, fiscal or web-shop columns later, so the step writes
    the same row as `sync_commercial_transactions_incremental` (a sale caught here keeps its `ct_soh_id`)."""
    ct = _factura_sin_cabecera(engine)

    _sincronizar(engine, lambda pedido: [_registro(pedido)], monkeypatch)

    assert w.rows(
        engine,
        "SELECT ct_soh_id, ct_soh_bra_id, ct_documentnumber, ct_feidnumber, ct_cai, ws_internalid, ct_pointofsale "
        "FROM tb_commercial_transactions WHERE ct_transaction = :ct",
        ct=ct,
    ) == [(7001, 3, "A-0047-00000761", "75123456789012", "CAI-761", "WS-761", 47)]


def test_a_document_above_the_sync_mark_is_left_to_the_5_minute_sync(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify #2769 blocker 2: the 5-minute sync takes only ids above its `max(ct_transaction)`. Inserting a header
    above it would move that mark past the documents without lines in between (receipts, payments), never synced."""
    hueco = _factura_sin_cabecera(engine)
    marca = w.rows(engine, "SELECT max(ct_transaction) FROM tb_commercial_transactions")[0][0]
    arriba = w.factura(engine, ITEM, date(2026, 11, 9), datetime(2026, 12, 17), 5, "21", previo=300)
    w.run(engine, "DELETE FROM tb_commercial_transactions WHERE ct_transaction = :ct", ct=arriba)

    resultado = _sincronizar(engine, lambda pedido: [_registro(pedido)], monkeypatch)

    assert resultado["pedidos"] == [hueco]
    assert w.rows(engine, "SELECT max(ct_transaction) FROM tb_commercial_transactions") == [(marca,)]


def test_after_the_step_the_5_minute_sync_still_brings_the_documents_in_the_gap(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Blocker 2 end to end: a receipt (no lines) loaded between the mark and a document with lines is still fetched
    by `sync_transacciones_incrementales` after the step ran."""
    from unittest.mock import AsyncMock, MagicMock

    from app.scripts import sync_commercial_transactions_incremental as incremental

    _factura_sin_cabecera(engine)
    marca = w.rows(engine, "SELECT max(ct_transaction) FROM tb_commercial_transactions")[0][0]
    recibo = next(w._ids)
    arriba = w.factura(engine, ITEM, date(2026, 11, 9), datetime(2026, 12, 17), 5, "21", previo=300)
    w.run(engine, "DELETE FROM tb_commercial_transactions WHERE ct_transaction = :ct", ct=arriba)
    _sincronizar(engine, lambda pedido: [_registro(pedido)], monkeypatch)

    async def get(*args: object, **kwargs: object) -> MagicMock:
        respuesta = MagicMock()
        respuesta.raise_for_status = MagicMock()
        respuesta.json = MagicMock(return_value=[_registro(recibo, sd_id=999), _registro(arriba)])
        return respuesta

    cliente = MagicMock()
    cliente.get = AsyncMock(side_effect=get)
    contexto = MagicMock()
    contexto.__aenter__ = AsyncMock(return_value=cliente)
    contexto.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(incremental.httpx, "AsyncClient", MagicMock(return_value=contexto))
    with sessionmaker(bind=engine, autoflush=False)() as db:
        asyncio.run(incremental.sync_transacciones_incrementales(db))

    assert marca < recibo < arriba
    assert w.rows(
        engine,
        "SELECT ct_transaction FROM tb_commercial_transactions WHERE ct_transaction > :m ORDER BY 1",
        m=marca,
    ) == [(recibo,), (arriba,)]


def test_the_step_stops_asking_gbp_once_its_time_budget_is_spent(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Advisory: a slow GBP never overruns the 5-minute interval; what is left waits for the next run."""
    _factura_sin_cabecera(engine)
    _otra_sin_cabecera(engine)
    monkeypatch.setattr(faltantes, "MAX_SEGUNDOS_GBP", 0)

    resultado = _sincronizar(engine, lambda pedido: [_registro(pedido)], monkeypatch)

    assert len(resultado["pedidos"]) == 1


def test_a_header_the_database_refuses_does_not_drop_the_others(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    refused = _factura_sin_cabecera(engine)
    good = w.factura(engine, ITEM, date(2026, 11, 10), datetime(2026, 12, 16), 5, "21", previo=300)
    w.run(engine, "DELETE FROM tb_commercial_transactions WHERE ct_transaction = :ct", ct=good)
    _posterior(engine)

    resultado = _sincronizar(
        engine, lambda ct: [_registro(ct) | ({"ct_CAI": "x" * 500} if ct == refused else {})], monkeypatch
    )

    assert sorted(resultado["pedidos"]) == sorted([refused, good])
    assert resultado["insertadas"] == 1
    assert w.rows(
        engine,
        "SELECT ct_transaction FROM tb_commercial_transactions WHERE ct_transaction = ANY(:c)",
        c=[refused, good],
    ) == [(good,)]
