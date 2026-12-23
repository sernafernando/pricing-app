"""The backend's catalog of hideable sidebar entries matches the sidebar itself.

`PUT /api/menu-personal` refuses hidden entries outside `RUTAS_SIDEBAR`. If an entry is added to the menu (`registry/sidebarMenu.js`)
without adding it here, users could not hide it (the save would be a 422), so the two lists must stay equal.
"""

from __future__ import annotations

import re
from pathlib import Path

from app.schemas.menu_personal import RUTAS_SIDEBAR

SIDEBAR = Path(__file__).resolve().parents[3] / "frontend" / "src" / "registry" / "sidebarMenu.js"


def test_catalog_equals_the_sidebar_entries() -> None:
    rutas = set(re.findall(r"""\bpath:\s*['"](/[^'"]*)['"]""", SIDEBAR.read_text(encoding="utf-8")))
    assert rutas, "no sidebar paths found: did registry/sidebarMenu.js change shape?"
    assert set(RUTAS_SIDEBAR) == rutas


def test_the_cumpleanos_entry_is_hideable_again() -> None:
    # The owner brought the Cumpleaños screen back (2026-12-15): hiding it is a normal save again.
    from app.schemas.menu_personal import MenuPersonal

    assert "/cumpleanos" in RUTAS_SIDEBAR
    menu = MenuPersonal(ocultos=["/cumpleanos", "/calendario"], inicio=None)
    assert menu.ocultos == ["/cumpleanos", "/calendario"]
