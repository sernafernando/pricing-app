"""
TDD RED→GREEN — cron scripts use resolver_costos_envio_batch instead of raw producto.envio.

Scripts tested:
  - app.scripts.recalcular_markups_pricing  (main function)

Strategy: source-inspection tests. The scripts are not designed as importable modules
with testable helper functions (they contain top-level __main__ guards and side-effectful
imports). Source-inspection is the established pattern for this type of module
(see test_produtos_listing_envio.py for precedent).

Assertions:
  1. recalcular_markups_pricing delegates to the shared backfill / recompute, which uses the batch resolver.
"""

from __future__ import annotations

import importlib
import inspect

import pytest


def _load_script_source(dotted_name: str) -> str:
    """Load and return the full source of a script module."""
    mod = importlib.import_module(dotted_name)
    return inspect.getsource(mod)


def test_recalcular_markups_pricing_delegates_to_the_shared_recompute():
    """The script no longer computes markups itself: it runs the shared backfill, whose recompute
    (`recalcular_markups_guardados`) resolves shipping with `resolver_costos_envio_batch`."""
    import app.scripts.recalcular_markups_pricing as mod
    import app.services.recalcular_markups_service as rms
    from app.services.markups_backfill import backfill

    assert mod.backfill is backfill
    assert "resolver_costos_envio_batch" in inspect.getsource(rms.recalcular_markups_guardados)


def test_no_script_rewrites_stored_rebate_offer_markups_over_list_cost():
    """The manual `calcular_markups_rebate_oferta` script priced the stored markup_rebate / markup_oferta over the ERP
    list cost and overwrote what Publicaciones ML sorts by. `recalcular_markups_guardados` writes the same columns over
    costo SI, so the script is gone (#2443)."""
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("app.scripts.calcular_markups_rebate_oferta")
