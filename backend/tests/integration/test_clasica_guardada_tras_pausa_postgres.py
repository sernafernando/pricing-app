"""`producto_precio_origen.fecha` has no time zone: PostgreSQL stores it in the session's zone. The paused rule of the
automatic Clásica deletion compares it with the pause by the minute, so the saved moment must come back exact whatever
the session's zone is. Invented data."""

from datetime import UTC, datetime
from typing import Iterator

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.models.producto_precio_origen import ProductoPrecioOrigen, upsert_origen_manual
from app.services import clasica_auto_delete as service
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

SAVED = datetime(2026, 12, 20, 15, 30, tzinfo=UTC)


@pytest.fixture()
def session() -> Iterator[Session]:
    stubs = [
        "CREATE TABLE productos_erp (item_id INTEGER PRIMARY KEY)",
        "CREATE TABLE productos_pricing (id INTEGER PRIMARY KEY, item_id INTEGER, precio_lista_ml FLOAT)",
        "CREATE TABLE historial_precios (id INTEGER PRIMARY KEY, producto_pricing_id INTEGER, precio_anterior FLOAT, "
        "precio_nuevo FLOAT, usuario_id INTEGER, motivo TEXT, timestamp TIMESTAMPTZ)",
    ]
    with throwaway_schema("clasica_pausa", [ProductoPrecioOrigen.__table__], stubs) as engine:
        with sessionmaker(bind=engine)() as db:
            yield db


@pytest.mark.parametrize("zone", ["UTC", "America/Argentina/Buenos_Aires"])
def test_the_saved_moment_is_exact_in_any_session_zone(session: Session, zone: str) -> None:
    session.execute(text(f"SET TIME ZONE '{zone}'"))
    session.execute(text("INSERT INTO productos_erp VALUES (1)"))
    upsert_origen_manual(session, 1, ["precio_lista_ml"], fecha=SAVED)
    session.flush()

    assert service.clasica_saved_at(session, [1, 2]) == {1: SAVED}
