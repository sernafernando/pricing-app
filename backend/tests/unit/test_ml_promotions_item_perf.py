"""
`GET /promociones/item/{mla}` does not hit the database once per promo
(perf/productos-promos-first-load, N+1 PR).

Production profile (item 4293, 50 MLAs, 607 promos): 1,180 statements and 1.8 s,
of which 690 statements / 952 ms were `obtener_constantes_pricing`, called by
`calcular_comision_ml_total` and `calcular_limpio` for EVERY promo because
`_calcular_nuestro_markup` passed `db=db` and no `constantes`.

Layout:
  * characterization — the markups for a set of promos (ARS and USD cost, every
    price tier, co-funding and boost, the shipping-average fallback) are pinned
    from `origin/main` BEFORE the change and must not move.
  * RED structural — pricing constants and the group shipping average are
    resolved at most once per item request, however many promos it lists.

S11 (2026-11-12): the context is now the publication's header unit
(`markup_service.detail_unit`). Its store read (`fetch_inputs`, Postgres SQL) and
the mlwebhook shipping read are stubbed with the same publication (classic list,
no shipping cost of its own); the pricing context is the real
`build_pricing_context` over this world, so the pinned markups still hold.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from datetime import date

import pytest
from sqlalchemy import event

from app.models.comision_config import SubcategoriaGrupo
from app.models.comision_versionada import ComisionBase, ComisionVersion
from app.models.pricing_constants import PricingConstants
from app.models.producto import ProductoERP
from app.models.tipo_cambio import TipoCambio
from app.services import ml_promotions_hay_mejores as hay_mejores
from app.services import ml_promotions_pricing as pricing
from app.services.envio_real_service import CostosEnvio
from app.services.ml_promotions_pricing import (
    _PRICING_CONTEXT_KEY,
    _markup_con_contexto,
    _resolve_pricing_context,
    enriquecer_markup_por_promo,
)
from app.services.ml_publications.view import markup_service
from app.services.ml_publications.view.markup import UnitInputs
from app.services.ml_publications.view.markup_inputs import PublicationInputs

SUBCAT = 77

# MLA1 as the store gives it: the classic list (pricelist 4), product 1 (10 USD, no shipping cost of its own).
UNIT = UnitInputs(
    item_id="MLA1",
    listing_type_id="gold_special",
    tags=(),
    sale_terms_campaign=None,
    sale_price=None,
    item_price=30000.0,
    producto_item_id=1,
    costo=10.0,
    moneda_costo="USD",
    iva=21.0,
    envio=0.0,
    subcategoria_id=SUBCAT,
)


@pytest.fixture(autouse=True)
def header_reads(monkeypatch):
    """The store and mlwebhook reads of the header unit (Postgres-only SQL / another database)."""

    def _fetch(db, item_ids=None, f=None, tp=None):
        # Any asked MLA is a publication of product 1 (the N-MLAs statement test prices many of them).
        return {mla: PublicationInputs(mla, replace(UNIT, item_id=mla), ()) for mla in item_ids or []}

    monkeypatch.setattr(markup_service, "fetch_inputs", _fetch)
    monkeypatch.setattr(markup_service, "resolver_costos_envio_mlas", lambda db, products, mlas: CostosEnvio())


def _promo(kind: str, status: str, price, original, suggested=None, payload=None) -> dict:
    return {
        "mla": "MLA1",
        "promotion_id": f"P-{kind}-{status}-{price}",
        "promotion_type": kind,
        "status": status,
        "price": price,
        "original_price": original,
        "suggested_discounted_price": suggested,
        "payload": payload or {},
    }


# Every price tier of the ML commission (<15k, <24k, <33k, >=33k), a co-funded SMART, a boosted SMART, a
# candidate priced by its suggestion, and one with no usable price (None).
PROMOS = [
    _promo("SELLER_CAMPAIGN", "started", 9000, 10000),
    _promo("DEAL", "candidate", 0, 20000, suggested=18000),
    _promo("SMART", "started", 22000, 28178, payload={"meli_percentage": 1.4}),
    _promo(
        "SMART",
        "candidate",
        30000,
        35000,
        payload={"meli_percentage": 8, "boosted_offer": True, "discount_meli_boost_amount": 555},
    ),
    _promo("PRICE_MATCHING", "started", 41000, 45000, payload={"meli_percentage": 3}),
    _promo("DEAL", "candidate", 0, 1000),
]


@pytest.fixture
def world(db):
    db.add(
        PricingConstants(
            monto_tier1=15000,
            monto_tier2=24000,
            monto_tier3=33000,
            comision_tier1=1095,
            comision_tier2=2190,
            comision_tier3=2628,
            varios_porcentaje=7.5,  # NOT the 6.5 default: a wrong/missing constants lookup would show
            grupo_comision_default=1,
            markup_adicional_cuotas=4.0,
            comision_tienda_nube=1.0,
            fecha_desde=date(2000, 1, 1),
        )
    )
    version = ComisionVersion(nombre="perf", fecha_desde=date(2000, 1, 1), activo=True)
    db.add(version)
    db.flush()
    db.add(ComisionBase(version_id=version.id, grupo_id=5, comision_base=13.0))
    db.add(SubcategoriaGrupo(subcat_id=SUBCAT, grupo_id=5))
    db.add(TipoCambio(moneda="USD", fecha=date(2000, 1, 1), venta=1200.0))
    # The product (no own shipping cost) and a neighbour in the same group that sets the group average.
    db.add(
        ProductoERP(
            item_id=1,
            codigo="P1",
            descripcion="Producto 1",
            costo=10.0,
            moneda_costo="USD",
            iva=21.0,
            subcategoria_id=SUBCAT,
            envio=0,
            activo=True,
        )
    )
    db.add(
        ProductoERP(
            item_id=2,
            codigo="P2",
            descripcion="Vecino",
            costo=100.0,
            moneda_costo="ARS",
            iva=21.0,
            subcategoria_id=SUBCAT,
            envio=2000,
            activo=True,
        )
    )
    db.commit()
    return db


@contextmanager
def _count_statements(db, *needles: str):
    counts = {needle: 0 for needle in needles}

    def _before(conn, cursor, statement, params, context, executemany):
        for needle in needles:
            if needle in statement:
                counts[needle] += 1

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", _before)
    try:
        yield counts
    finally:
        event.remove(engine, "before_cursor_execute", _before)


def _run(db, promos=None):
    """One item request: a fresh session pricing context (`pricing_context_de_sesion`), as each request has."""
    db.info.pop(_PRICING_CONTEXT_KEY, None)
    promos = [dict(p) for p in (PROMOS if promos is None else promos)]
    return enriquecer_markup_por_promo(db, "MLA1", promos)


# USD cost 10 * 1200 = 12000 ARS, IVA 21, commission base 13 %, shipping 0 -> group average 2000, varios 7.5 %.
# Pinned from origin/main before the change (`pytest -k characterization`, values printed with repr).
PINNED_MARKUPS = [
    -58.26446280991735,
    -16.528925619834702,
    7.531826033057865,
    68.85141184573003,
    118.10089531680444,
    None,
]
# The plain-price chain (`markup_para_precio` / catalog competitors) at three tiers, same context.
PINNED_PLAIN = [(5000.0, -80.16528925619835), (20000.0, -5.578512396694224), (40000.0, 105.2341597796143)]


class TestCharacterization:
    def test_markups_are_pinned(self, world) -> None:
        result = _run(world)

        assert [p["nuestro_markup"] for p in result] == [
            pytest.approx(v) if v is not None else None for v in PINNED_MARKUPS
        ]

    def test_plain_price_markups_with_a_resolved_context_are_pinned(self, world) -> None:
        context = _resolve_pricing_context(world, "MLA1")
        assert context is not None

        for price, expected in PINNED_PLAIN:
            assert _markup_con_contexto(world, context, price) == pytest.approx(expected)


class TestStatementsPerItemRequest:
    def test_pricing_constants_are_read_once_for_many_promos(self, world) -> None:
        with _count_statements(world, "pricing_constants") as counts:
            _run(world)

        assert counts["pricing_constants"] <= 1

    def test_group_shipping_average_is_read_at_most_once(self, world) -> None:
        with _count_statements(world, "avg(productos_erp.envio)", "AVG(productos_erp.envio)") as counts:
            _run(world)

        assert sum(counts.values()) <= 1

    def test_statements_do_not_grow_with_the_number_of_promos(self, world) -> None:
        with _count_statements(world, "SELECT") as few:
            _run(world, PROMOS[3:5])
        with _count_statements(world, "SELECT") as many:
            _run(world, PROMOS * 5)

        assert many["SELECT"] == few["SELECT"]

    def test_markup_con_contexto_reuses_the_context_constants(self, world) -> None:
        context = _resolve_pricing_context(world, "MLA1")
        with _count_statements(world, "pricing_constants") as counts:
            for price in (5000.0, 20000.0, 40000.0):
                _markup_con_contexto(world, context, price)

        assert counts["pricing_constants"] == 0


# The reads of `build_pricing_context`: the grupos scan, the active commission version, the group shipping averages.
PRICING_CONTEXT_READS = ("subcategorias_grupos", "comisiones_versiones", "avg(productos_erp.envio)")


def _rank(db, mlas) -> None:
    """hay_mejores over `mlas` in one run (one session), as the recompute script and the promotions sync do."""
    from app.services.ml_catalog_competition_service import prefetch_catalog_snapshots
    from app.services.ml_hay_mejores_criterios_service import prefetch_criterios

    candidate = {"id": "C-1", "type": "SELLER_CAMPAIGN", "status": "candidate", "price": 25000.0}
    # One criterios + one snapshots batch for the whole run — never 1 SELECT/MLA.
    prefetch_criterios(db, mlas)
    prefetch_catalog_snapshots(db, mlas)
    for mla in mlas:
        hay_mejores.listar_mejores_candidatas(
            db, mla, [candidate], 30000.0, sell_in_out_batch=hay_mejores._sin_sell_in_out()
        )


class TestPricingContextOncePerRun:
    """Orchestrator (pool-exhaustion incident): the header's pricing context is built once per run/request, not per
    MLA, and each MLA's header unit is resolved once for the status quo and its candidates."""

    MLAS = [f"MLA{n}" for n in range(1, 11)]

    def test_the_pricing_context_is_built_once_for_many_mlas(self, world) -> None:
        with _count_statements(world, *PRICING_CONTEXT_READS) as counts:
            _rank(world, self.MLAS)

        assert counts == {needle: 1 for needle in PRICING_CONTEXT_READS}

    def test_statements_do_not_grow_with_the_number_of_mlas(self, world) -> None:
        _rank(world, ["MLA0"])  # warms the run's pricing context
        with _count_statements(world, "SELECT") as one:
            _rank(world, self.MLAS[:1])
        with _count_statements(world, "SELECT") as ten:
            _rank(world, self.MLAS)

        # Orchestrator prefetches criterios once per run; SELECT count must stay flat with N MLAs
        # (pool-exhaustion invariant — do not loosen to ×N).
        assert ten["SELECT"] == one["SELECT"]

    def test_statements_stay_flat_with_c2_active(self, world, monkeypatch) -> None:
        """C2 with real snapshots must not reintroduce 1 SELECT/MLA (prefetch path)."""
        from datetime import UTC, datetime

        from app.models.ml_catalog_competition import MLCatalogCompetition
        from app.services.ml_hay_mejores_criterios_service import default_criterios

        monkeypatch.setattr(
            hay_mejores,
            "get_criterios",
            lambda _db, mla: replace(default_criterios(mla), c2_activo=True),
        )
        monkeypatch.setattr(hay_mejores, "_enqueue_catalog_competition_refresh", lambda *_a, **_k: None)
        now = datetime.now(UTC)
        for mla in ["MLA0", *self.MLAS]:
            world.add(
                MLCatalogCompetition(
                    mla=mla,
                    fecha_consulta=now,
                    fetch_status="ok",
                    our_price=30000.0,
                    competitors=[
                        {"item_id": mla, "seller_id": "us", "price_ars": 30000.0, "same_bucket": True},
                        {"item_id": f"{mla}-R", "seller_id": "rival", "price_ars": 28000.0, "same_bucket": True},
                    ],
                    competitor_count=2,
                )
            )
        world.commit()
        _rank(world, ["MLA0"])  # warm pricing context + prefetch caches
        with _count_statements(world, "SELECT") as one:
            _rank(world, self.MLAS[:1])
        with _count_statements(world, "SELECT") as ten:
            _rank(world, self.MLAS)
        assert ten["SELECT"] == one["SELECT"]

    def test_each_mla_resolves_its_header_unit_once(self, world, monkeypatch) -> None:
        calls: list = []
        real = markup_service.detail_unit

        def _counted(*args, **kwargs):
            calls.append(args[2])
            return real(*args, **kwargs)

        monkeypatch.setattr("app.services.ml_promotions_pricing.detail_unit", _counted)
        _rank(world, self.MLAS)

        assert calls == self.MLAS

    def test_a_long_session_rebuilds_it_after_the_ttl(self, world, monkeypatch) -> None:
        clock = [1000.0]
        monkeypatch.setattr(pricing.time, "monotonic", lambda: clock[0])
        with _count_statements(world, "comisiones_versiones") as counts:
            _rank(world, ["MLA1"])
            clock[0] += pricing.PRICING_CONTEXT_TTL_SECONDS - 1
            _rank(world, ["MLA2"])
            clock[0] += 2
            _rank(world, ["MLA3"])

        assert counts["comisiones_versiones"] == 2


class TestContextsForManyMlas:
    """Tienda's Precio Clásica prices the active promotions of a whole page of Clásica publications: their header
    units are resolved in ONE store read (`resolver_contextos_promos`), with the same markups as one by one."""

    def test_same_markups_as_resolving_each_mla(self, world) -> None:
        mlas = ["MLA1", "MLA2", "MLA3"]
        db = world
        db.info.pop(_PRICING_CONTEXT_KEY, None)
        contextos = pricing.resolver_contextos_promos(db, mlas)

        assert sorted(contextos) == mlas
        for mla in mlas:
            uno = [dict(p) for p in PROMOS]
            pricing.enriquecer_markup_por_promo(db, mla, uno, context=contextos[mla])
            assert [p["nuestro_markup"] for p in uno] == PINNED_MARKUPS

    def test_the_store_is_read_once_for_many_mlas(self, world, monkeypatch) -> None:
        reads = []
        real = markup_service.fetch_inputs

        def _counted(db, item_ids=None, f=None, tp=None):
            reads.append(list(item_ids))
            return real(db, item_ids=item_ids, f=f, tp=tp)

        monkeypatch.setattr(markup_service, "fetch_inputs", _counted)
        pricing.resolver_contextos_promos(world, [f"MLA{i}" for i in range(1, 11)])

        assert len(reads) == 1
        assert sorted(reads[0]) == sorted(f"MLA{i}" for i in range(1, 11))

    def test_a_failed_read_gives_no_context_and_never_raises(self, world, monkeypatch) -> None:
        def _boom(db, item_ids=None, f=None, tp=None):
            raise RuntimeError("store down")

        monkeypatch.setattr(markup_service, "fetch_inputs", _boom)
        assert pricing.resolver_contextos_promos(world, ["MLA1"]) == {"MLA1": None}
