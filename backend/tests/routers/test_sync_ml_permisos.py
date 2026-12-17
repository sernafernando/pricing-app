"""Sync ML: the sync and price-list endpoints ask the backend for a permission (security, same class as #2742).

Before, they only required a login, so any logged-in user could start a full ML sync or a price sync. Now:

- `POST /sync-ml/publicaciones-full`: the button of Items sin MLA → Comparación de listas, behind
  `admin.ver_comparacion_listas_ml`. It streams for minutes, so the permission is checked with a short session of its
  own (never one held across the stream).
- `POST /sync-ml/precios`: no screen or cron calls it; it gets the gate of its sibling sync POSTs (`sync.py`): an admin,
  or an internal script on localhost (`get_admin_or_localhost`). No new permission.
- `GET /sync-ml/listas`: read only by the assistant (MCP) under `admin.ver_panel`.

Nothing is synced: the sync functions are stubs.
"""

from __future__ import annotations

from contextlib import contextmanager
from unittest.mock import patch

import pytest
from sqlalchemy.orm import sessionmaker

import app.api.endpoints.sync_ml as sync_ml


@pytest.fixture(autouse=True)
def _db_de_prueba(db):
    """The transient auth and the stream's permission check open `get_background_db()` sessions: on the test DB."""

    @contextmanager
    def fake():
        session = sessionmaker(bind=db.connection())()
        try:
            yield session
        finally:
            session.close()

    with patch("app.api.deps.get_background_db", fake), patch.object(sync_ml, "get_background_db", fake):
        yield


@pytest.fixture(autouse=True)
def _sin_sync(monkeypatch):
    async def nada(db):
        print("ok")

    monkeypatch.setattr(sync_ml, "sincronizar_precios_ml", lambda pricelist_id: None)
    monkeypatch.setattr("app.scripts.sync_ml_items_publicados_full.sync_items_publicados_full", nada)
    monkeypatch.setattr("app.scripts.sync_ml_publications_incremental.sync_ml_publications_incremental", nada)


ENDPOINTS = [
    ("post", "/api/sync-ml/publicaciones-full"),
    ("post", "/api/sync-ml/precios"),
    ("get", "/api/sync-ml/listas"),
]


@pytest.mark.parametrize("metodo, url", ENDPOINTS)
def test_a_logged_in_user_without_the_permission_gets_403(client, auth_headers, metodo, url):
    r = getattr(client, metodo)(url, headers=auth_headers)
    assert r.status_code == 403, (url, r.status_code, r.text[:200])


def test_the_comparacion_tab_keeps_its_sync(client, auth_headers, rol_ventas, grant_permiso):
    grant_permiso(rol_ventas, "admin.ver_comparacion_listas_ml")
    r = client.post("/api/sync-ml/publicaciones-full", headers=auth_headers)
    assert r.status_code == 200, r.text[:200]
    assert "SINCRONIZACIÓN COMPLETA" in r.text


def test_an_admin_still_starts_the_price_sync(client, admin_auth_headers):
    r = client.post("/api/sync-ml/precios", headers=admin_auth_headers)
    assert r.status_code == 200 and r.json()["message"] == "Sincronización iniciada"


def test_the_assistants_reading_of_the_price_lists_keeps_working(client, auth_headers, rol_ventas, grant_permiso):
    grant_permiso(rol_ventas, "admin.ver_panel")
    r = client.get("/api/sync-ml/listas", headers=auth_headers)
    assert r.status_code == 200 and "listas" in r.json()
