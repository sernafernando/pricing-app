"""The backend's catalog of hideable sidebar entries matches the sidebar itself.

`PUT /api/menu-personal` refuses hidden entries outside `RUTAS_SIDEBAR`. If an entry is added to `Sidebar.jsx`
without adding it here, users could not hide it (the save would be a 422), so the two lists must stay equal.
"""

from __future__ import annotations

import re
from pathlib import Path

from app.schemas.menu_personal import RUTAS_SIDEBAR

SIDEBAR = Path(__file__).resolve().parents[3] / "frontend" / "src" / "components" / "Sidebar.jsx"


def test_catalog_equals_the_sidebar_entries() -> None:
    rutas = set(re.findall(r"""\bpath:\s*['"](/[^'"]*)['"]""", SIDEBAR.read_text(encoding="utf-8")))
    assert rutas, "no sidebar paths found: did Sidebar.jsx change shape?"
    assert set(RUTAS_SIDEBAR) == rutas


def test_a_retired_entry_still_stored_as_hidden_is_dropped_on_save() -> None:
    # L-cumple: the Cumpleaños entry left the sidebar (the birthdays are in the calendar). Someone who had hidden it
    # must still be able to save the menu; the retired path is dropped instead of a 422.
    from app.schemas.menu_personal import MenuPersonal

    assert "/cumpleanos" not in RUTAS_SIDEBAR
    menu = MenuPersonal(ocultos=["/cumpleanos", "/calendario"], inicio=None)
    assert menu.ocultos == ["/calendario"]
