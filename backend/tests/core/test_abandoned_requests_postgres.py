"""A heavy read whose client left stops in the database (owner 29/12: Métricas took a minute after a few quick clicks:
each click dropped the previous request in the browser, and the server went on with it).

Real uvicorn, real PostgreSQL and the app's rate limit middleware, a `BaseHTTPMiddleware` that hides the disconnection
from `Request.is_disconnected`."""

from __future__ import annotations

import asyncio
import socket
import threading
import time
from types import SimpleNamespace
from typing import Iterator

import httpx
import pytest
import uvicorn
from fastapi import Depends, FastAPI, Response
from fastapi.routing import APIRoute
from slowapi.middleware import SlowAPIMiddleware
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.core import abandoned_requests
from app.core.abandoned_requests import stop_when_client_leaves
from app.core.database import get_db
from app.core.rate_limit import limiter
from app.routers import ml_metricas
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable

pytestmark = pytest.mark.postgres

NAME = "abandoned_requests_test"
SLEEP_S = 15


@pytest.fixture()
def server() -> Iterator[SimpleNamespace]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    # One pooled connection: whatever an abandoned request does to it, the next request finds.
    engine = create_engine(
        POSTGRES_TEST_URL, pool_size=1, max_overflow=0, connect_args={"application_name": NAME, "connect_timeout": 5}
    )
    factory = sessionmaker(bind=engine)
    reached: list[str] = []
    app = FastAPI()
    app.state.limiter = limiter
    app.add_middleware(SlowAPIMiddleware)

    def session() -> Iterator[Session]:
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = session

    @app.get("/slow", dependencies=[Depends(stop_when_client_leaves)])
    def slow(db: Session = Depends(get_db)) -> dict:
        db.execute(text(f"SELECT pg_sleep({SLEEP_S})"))
        reached.append("after the slow statement")
        return {}

    @app.get("/many", dependencies=[Depends(stop_when_client_leaves)])
    def many(db: Session = Depends(get_db)) -> dict:
        for i in range(100):
            db.execute(text("SELECT 1"))
            time.sleep(0.05)
            reached.append(str(i))
        return {}

    @app.get("/quick", dependencies=[Depends(stop_when_client_leaves)])
    def quick(db: Session = Depends(get_db)) -> dict:
        return {"value": db.execute(text("SELECT 7")).scalar()}

    @app.get("/broken", dependencies=[Depends(stop_when_client_leaves)])
    def broken(response: Response, db: Session = Depends(get_db)) -> dict:
        db.execute(text("SELECT 1 / 0"))
        return {}

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    running = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=running.run, daemon=True)
    thread.start()
    limit = time.monotonic() + 10
    while not running.started and time.monotonic() < limit:
        time.sleep(0.05)
    yield SimpleNamespace(url=f"http://127.0.0.1:{port}", reached=reached)
    running.should_exit = True
    thread.join(timeout=20)
    engine.dispose()


def _abandon(url: str, after: float) -> None:
    with pytest.raises(httpx.ReadTimeout):
        httpx.get(url, timeout=httpx.Timeout(5, read=after))


def test_the_running_query_is_cancelled_and_the_connection_still_serves(server):
    _abandon(f"{server.url}/slow", after=0.7)
    started = time.monotonic()

    # The only pooled connection: this answer needs the abandoned query to be over.
    answer = httpx.get(f"{server.url}/quick", timeout=SLEEP_S + 5)

    assert answer.json() == {"value": 7}
    assert time.monotonic() - started < SLEEP_S / 3
    assert server.reached == []


def test_no_other_statement_starts_once_the_client_left(server):
    _abandon(f"{server.url}/many", after=0.5)
    httpx.get(f"{server.url}/quick", timeout=20)

    assert 0 < len(server.reached) < 60


def test_a_client_that_waits_gets_its_answers_and_its_errors(server):
    for _ in range(20):
        assert httpx.get(f"{server.url}/quick", timeout=5).json() == {"value": 7}
    assert httpx.get(f"{server.url}/broken", timeout=5).status_code == 500
    assert httpx.get(f"{server.url}/quick", timeout=5).json() == {"value": 7}


def test_the_heavy_reads_of_metricas_stop_when_abandoned():
    guarded = {
        route.path.removeprefix("/ml-metricas")
        for route in ml_metricas.router.routes
        if isinstance(route, APIRoute) and any(d.call is stop_when_client_leaves for d in route.dependant.dependencies)
    }
    assert guarded == {
        "/board",
        "/board/ranking-marcas",
        "/board/find",
        "/board/products/{product_item_id}/publications",
        "/board/envios",
        "/board/vendedores",
        "/board/clientes",
        "/board/group-nodes",
    }


def test_a_cancel_that_arrives_before_the_statement_is_sent_again(monkeypatch):
    """Postgres ignores a cancel with nothing running: it goes on until the statement ends, and not after."""
    monkeypatch.setattr(abandoned_requests, "CANCEL_AGAIN_SECONDS", 0)
    work = abandoned_requests._Work()
    cancels: list[int] = []

    def cancel() -> None:
        cancels.append(1)
        if len(cancels) == 3:
            work._running = None  # the statement ended, as `_after` and `finish` tell

    work._before(SimpleNamespace(connection=SimpleNamespace(dbapi_connection=SimpleNamespace(cancel=cancel))))

    async def left() -> dict:
        return {"type": "http.disconnect"}

    asyncio.run(asyncio.wait_for(abandoned_requests._until_client_leaves(SimpleNamespace(receive=left), work), 5))

    assert len(cancels) == 3
    assert work.left
