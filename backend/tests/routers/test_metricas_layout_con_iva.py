# ruff: noqa: F811 -- the imported pytest fixtures are test parameters
"""metricas-fuera-iva (B): the Por fuera "Con IVA" button is remembered per user on the server, in the board's layout
(`/ml-publications/layouts/metricas`), as `columns.opciones.con_iva`. Additive: a layout without `opciones` reads and
saves exactly as before, and nothing else accepts unknown keys."""

from __future__ import annotations

import pytest

from tests.routers.test_ml_publications_presets import (  # noqa: F401 -- fixtures
    COLUMNS,
    LAYOUTS,
    METRICAS_COLUMNS,
    _layout,
    cast,
    metricas_cast,
)


class TestConIva:
    @pytest.mark.parametrize("con_iva", [True, False])
    def test_the_choice_roundtrips_with_the_layout(self, client, db, metricas_cast, con_iva):
        columns = {**METRICAS_COLUMNS, "opciones": {"con_iva": con_iva}}
        body = {"columns": columns, "preset_activo_id": None}

        response = client.put(f"{LAYOUTS}/metricas", headers=metricas_cast["fede"], json=body)

        assert response.status_code == 200, response.text
        assert response.json() == body
        assert client.get(f"{LAYOUTS}/metricas", headers=metricas_cast["fede"]).json() == body

    def test_the_choice_alone_is_a_layout_with_the_default_columns(self, client, db, metricas_cast):
        """Nothing dragged yet: empty visibility and order (the defaults) carry the choice."""
        columns = {"visibility": {}, "order": [], "opciones": {"con_iva": True}}

        response = client.put(
            f"{LAYOUTS}/metricas", headers=metricas_cast["mila"], json={"columns": columns, "preset_activo_id": None}
        )

        assert response.status_code == 200, response.text
        assert _layout(db, metricas_cast["mila_id"], "metricas").column_layout == columns

    def test_a_layout_without_options_reads_back_unchanged(self, client, db, metricas_cast):
        body = {"columns": METRICAS_COLUMNS, "preset_activo_id": None}

        client.put(f"{LAYOUTS}/metricas", headers=metricas_cast["mila"], json=body)

        assert client.get(f"{LAYOUTS}/metricas", headers=metricas_cast["mila"]).json() == body
        assert "opciones" not in _layout(db, metricas_cast["mila_id"], "metricas").column_layout

    @pytest.mark.parametrize("opciones", [{"con_iva": "si"}, {"otra": True}, {"con_iva": 1}])
    def test_an_unknown_or_invalid_option_is_422(self, client, db, cast, opciones):
        columns = {**COLUMNS, "opciones": opciones}

        response = client.put(
            f"{LAYOUTS}/publicacion", headers=cast["ana"], json={"columns": columns, "preset_activo_id": None}
        )

        assert response.status_code == 422
