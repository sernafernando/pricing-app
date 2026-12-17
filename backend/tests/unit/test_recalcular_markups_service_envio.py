"""
TDD RED→GREEN tests — recalcular_markups_service uses the real-shipping batch resolver.

`recalcular_markups` (sync_completo, /sync) rewrites every stored markup through the shared recompute
(`recalcular_markups_guardados`); these pin that its Clásica markup uses the batch-resolved shipping cost.

Sentinel values:
  item_id=1  →  batch resolver returns 9999.0  (sentinel, should be used)
  item_id=2  →  absent from batch dict         (ERP fallback: producto.envio = 500)
  DB down    →  batch dict = {}                (ERP fallback for every product)
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_PATCH_BASE = "app.services.recalcular_markups_service"


def _make_pricing(item_id: int, precio_lista_ml: float | None = 100_000.0) -> MagicMock:
    m = MagicMock()
    m.item_id = item_id
    m.precio_lista_ml = precio_lista_ml
    m.markup_calculado = None
    # Only the Clásica price: no web / PVP price, so no other markup is computed.
    for columna in (
        "precio_web_transferencia",
        "precio_pvp",
        "precio_pvp_3_cuotas",
        "precio_pvp_6_cuotas",
        "precio_pvp_9_cuotas",
        "precio_pvp_12_cuotas",
        "markup_web_real",
        "markup_pvp",
        "markup_pvp_3_cuotas",
        "markup_pvp_6_cuotas",
        "markup_pvp_9_cuotas",
        "markup_pvp_12_cuotas",
    ):
        setattr(m, columna, None)
    return m


def _make_producto(item_id: int, envio: float = 500.0, moneda: str = "ARS") -> MagicMock:
    m = MagicMock()
    m.item_id = item_id
    m.envio = envio
    m.costo = 80_000
    m.moneda_costo = moneda
    m.iva = 21.0
    m.subcategoria_id = 1
    return m


def _run_recalc(pares: list, batch_return: dict) -> tuple[list[Any], MagicMock, dict]:
    """Patches everything around the shared recompute, runs recalcular_markups and returns (envíos given to
    calcular_limpio, the batch resolver mock, the result)."""
    db = MagicMock()

    def _db_query_side_effect(*args: Any) -> MagicMock:
        mock_q = MagicMock()
        # item-ordered ids of the chunked recompute
        mock_q.filter.return_value.order_by.return_value.all.return_value = [(p.item_id,) for p, _ in pares]
        # the shared recompute's (pricing, producto) rows
        mock_q.join.return_value.filter.return_value.all.return_value = pares
        return mock_q

    db.query.side_effect = _db_query_side_effect
    limpio_calls: list[Any] = []

    def capturing_calcular_limpio(precio: float, iva: float, envio: float, comision: float, **kwargs: Any) -> float:
        limpio_calls.append(envio)
        return 70_000.0

    contexto = MagicMock()
    contexto.grupo.return_value = 1
    with (
        patch(f"{_PATCH_BASE}.resolver_costos_envio_batch", return_value=batch_return) as mock_batch,
        patch(f"{_PATCH_BASE}.calcular_limpio", side_effect=capturing_calcular_limpio),
        patch(f"{_PATCH_BASE}.calcular_comision_ml_total", return_value={"comision_total": 5000}),
        patch(f"{_PATCH_BASE}.calcular_markup", return_value=0.25),
        patch(f"{_PATCH_BASE}.calcular_markup_rebate", return_value=None),
        patch(f"{_PATCH_BASE}.calcular_markup_oferta", return_value=None),
        patch(f"{_PATCH_BASE}.obtener_tipo_cambio_actual", return_value=None),
        patch(f"{_PATCH_BASE}.ContextoPricing", return_value=contexto),
        patch(
            "app.services.costo_si.lote.actuales",
            side_effect=lambda db, ids, tipo_cambio=None: {i: SimpleNamespace(costo_ars=80_000.0) for i in ids},
        ),
    ):
        from app.services.recalcular_markups_service import recalcular_markups

        resultado = recalcular_markups(db)
    return limpio_calls, mock_batch, resultado


@pytest.fixture(autouse=True)
def _filas_bloqueadas():
    """The recompute locks each chunk with `web_transferencia.bloquear_filas` (#2420); here it hands back the ids."""
    with patch(
        "app.services.web_transferencia.bloquear_filas",
        side_effect=lambda db, ids: dict.fromkeys(sorted(ids)),
    ):
        yield


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestRecalcularMarkupsServiceUsesResolver:
    """recalcular_markups must call resolver_costos_envio_batch once per chunk and use the result."""

    def test_resolver_called_once_for_all_products(self) -> None:
        """resolver_costos_envio_batch is called ONCE for the chunk, not once per product."""
        pares = [(_make_pricing(1), _make_producto(1)), (_make_pricing(2), _make_producto(2))]

        _, mock_batch, resultado = _run_recalc(pares, {1: 9999.0})

        mock_batch.assert_called_once()
        assert resultado == {"status": "success", "actualizados": 2, "errores": 0}

    def test_sentinel_envio_used_for_product_in_batch_dict(self) -> None:
        """calcular_limpio must receive the sentinel value (9999.0) for item_id=1."""
        pricing = _make_pricing(1)

        limpio_calls, _, _ = _run_recalc([(pricing, _make_producto(1, envio=500.0))], {1: 9999.0})

        assert limpio_calls, "calcular_limpio was never called"
        assert limpio_calls[0] == 9999.0, f"Expected sentinel 9999.0 for item_id=1, got {limpio_calls[0]}"
        assert pricing.markup_calculado == 25.0

    def test_erp_envio_used_for_product_absent_from_batch_dict(self) -> None:
        """calcular_limpio must receive producto.envio (500.0) for item_id=2, absent from the batch dict."""
        limpio_calls, _, _ = _run_recalc([(_make_pricing(2), _make_producto(2, envio=500.0))], {1: 9999.0})

        assert limpio_calls, "calcular_limpio was never called"
        assert limpio_calls[0] == 500.0, f"Expected ERP fallback 500.0 for item_id=2, got {limpio_calls[0]}"

    def test_batch_resolver_down_falls_back_to_erp(self) -> None:
        """When resolver_costos_envio_batch returns {} (DB down), every product falls back to producto.envio."""
        limpio_calls, _, _ = _run_recalc([(_make_pricing(1), _make_producto(1, envio=777.0))], {})

        assert limpio_calls, "calcular_limpio was never called"
        assert limpio_calls[0] == 777.0, (
            f"Expected ERP fallback 777.0 when batch returns empty dict, got {limpio_calls[0]}"
        )
