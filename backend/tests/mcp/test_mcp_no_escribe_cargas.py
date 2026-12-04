"""Tacticals approval S6: no MCP tool loads or edits a tactical, a brand bonus, a sell-in purchase or a sell-out
campaign, so no load can skip the approval through the MCP. The MCP writes only through the app's own API
(`app.mcp.write.live.write`) and its write families name their endpoints; none of them, nor any other MCP module,
reaches those routes, engines, models or tables. A new MCP write path to them must start the row `pendiente` and
update this test."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

MCP = Path(__file__).resolve().parents[2] / "app" / "mcp"
PROHIBIDOS = [
    r"/api/tacticals",
    r"/api/sell-in",
    r"/api/sell-out",
    r"\bsell-in/",
    r"\bsell-out/",
    r"app\.services(\.| import )tacticals",
    r"app\.services\.sell_in",
    r"app\.services\.sell_out",
    r"\bSellInBonoMarca\b",
    r"\bSellInCompra\b",
    r"\bSellOutCampana\b",
    r"\bTactical\b",
    r"\b(INSERT INTO|UPDATE|DELETE FROM)\s+(tacticals|sell_in_bonos_marca|sell_in_compras|sell_out_campanas)\b",
]
# The generic READER (mcp-pricing-inventario.md §3) may name these modules: it lists and GETs them as the user, the
# same as their screens. It is read-only by construction (loopback.send_request is a GET), which the test below
# pins; every other MCP module is still scanned.
SOLO_LECTURA = {MCP / "lectura.py", MCP / "lectura_pendientes.py"}
FUENTES = sorted(p for p in MCP.rglob("*.py") if p not in SOLO_LECTURA)


def test_the_mcp_package_is_where_it_was() -> None:
    assert (MCP / "write" / "families.py") in FUENTES  # the scan below reads real files
    assert all(p.exists() for p in SOLO_LECTURA)


@pytest.mark.parametrize("fuente", sorted(SOLO_LECTURA), ids=lambda p: p.name)
def test_the_reader_modules_have_no_write_path(fuente: Path) -> None:
    texto = fuente.read_text(encoding="utf-8")
    assert not re.search(r"send_write|WRITE_ROUTES|app\.mcp\.write|\b(post|put|patch|delete)\(", texto, re.IGNORECASE)
    assert not re.search(r"\b(INSERT INTO|UPDATE|DELETE FROM)\b", texto)


@pytest.mark.parametrize("fuente", FUENTES, ids=lambda p: str(p.relative_to(MCP)))
def test_no_mcp_module_writes_a_load_that_waits_for_approval(fuente: Path) -> None:
    texto = fuente.read_text(encoding="utf-8")

    encontrados = [patron for patron in PROHIBIDOS if re.search(patron, texto, flags=re.IGNORECASE)]

    assert encontrados == [], f"{fuente.relative_to(MCP)} reaches {encontrados}"
