"""The open SSE streams end as soon as the API is told to stop (diagnosis 23/12: they kept pricing-api 90 s in "waiting
for connections to close" on every deploy), and a lost Redis subscription comes back by itself."""

from __future__ import annotations

import asyncio
import os
import signal
import socket
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import httpx
import pytest

from app.core import sse
from app.core.sse import SSEConnectionManager, close_streams_on_sigterm

BACKEND = Path(__file__).resolve().parents[2]


def test_sigterm_ends_every_stream_and_still_reaches_uvicorns_handler():
    recibidas = []
    original = signal.signal(signal.SIGTERM, lambda *_: recibidas.append("uvicorn"))
    try:

        async def escenario():
            manager = SSEConnectionManager(redis=None)
            _, cola = manager.register(["mail:nuevo"])
            _, llena = manager.register(["mail:nuevo"])
            while not llena.full():
                llena.put_nowait("evento")
            deshacer = close_streams_on_sigterm(manager, asyncio.get_running_loop())
            os.kill(os.getpid(), signal.SIGTERM)
            assert await asyncio.wait_for(cola.get(), timeout=2) is None
            pendientes = [llena.get_nowait() for _ in range(llena.qsize())]
            assert pendientes[-1] is None  # a full queue still gets its end
            assert manager.closing
            deshacer()

        asyncio.run(escenario())
        assert recibidas == ["uvicorn"]
    finally:
        signal.signal(signal.SIGTERM, original)


APP = """
    from contextlib import asynccontextmanager
    import fakeredis.aioredis
    import uvicorn
    from fastapi import FastAPI
    from types import SimpleNamespace
    from app.api.deps import get_current_user_transient
    from app.core.sse import SSEConnectionManager
    from app.routers import sse

    @asynccontextmanager
    async def lifespan(app):
        manager = SSEConnectionManager(fakeredis.aioredis.FakeRedis())
        await manager.start()
        app.state.sse_manager, app.state.sse_heartbeat_seconds = manager, 30
        yield
        await manager.stop()

    app = FastAPI(lifespan=lifespan)
    app.include_router(sse.router)
    app.dependency_overrides[get_current_user_transient] = lambda: SimpleNamespace(id=1, username="x")
    uvicorn.run(app, host="127.0.0.1", port={port}, log_level="warning")
"""


def test_a_real_server_with_an_open_stream_stops_in_seconds():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proceso = subprocess.Popen(
        [sys.executable, "-c", textwrap.dedent(APP).replace("{port}", str(port))],
        cwd=BACKEND,
        env={**os.environ, "PYTHONPATH": str(BACKEND)},
    )
    try:
        url = f"http://127.0.0.1:{port}/sse/stream?channels=mail:nuevo"
        limite = time.monotonic() + 60
        while True:
            try:
                httpx.get(f"http://127.0.0.1:{port}/nada", timeout=1)
                break
            except httpx.TransportError:
                assert proceso.poll() is None and time.monotonic() < limite, "the server did not start"
                time.sleep(0.2)
        with httpx.stream("GET", url, timeout=20) as respuesta:
            lineas = respuesta.iter_lines()
            assert next(lineas) == ": connected"
            desde = time.monotonic()
            proceso.send_signal(signal.SIGTERM)
            proceso.wait(timeout=10)
            assert time.monotonic() - desde < 5
    finally:
        proceso.kill()
        proceso.wait()


def test_a_client_that_fell_behind_is_ended_so_it_catches_up_instead_of_missing_events():
    async def escenario():
        manager = SSEConnectionManager(redis=None)
        _, lenta = manager.register(["mail:nuevo"])
        _, al_dia = manager.register(["mail:nuevo"])
        for _ in range(lenta.maxsize):
            manager._repartir("mail:nuevo", "{}")
            al_dia.get_nowait()
        manager._repartir("mail:nuevo", "{}")
        manager._repartir("mail:nuevo", "{}")
        assert [lenta.get_nowait() for _ in range(lenta.qsize())][-1] is None
        assert al_dia.qsize() == 2 and None not in [al_dia.get_nowait(), al_dia.get_nowait()]

    asyncio.run(escenario())


class _PubSub:
    def __init__(self, redis):
        self.redis = redis

    async def psubscribe(self, _patron):
        self.redis.intentos += 1
        if self.redis.intentos in self.redis.fallan:
            raise ConnectionError("redis is down")

    async def listen(self):
        if self.redis.intentos == 1:
            raise ConnectionError("redis went away")
        yield {"type": "pmessage", "channel": b"sse:etiquetas:changed", "data": b"{}"}
        await asyncio.Event().wait()

    async def punsubscribe(self, _patron):
        pass

    async def aclose(self):
        pass


class _Redis:
    def __init__(self, fallan):
        self.intentos, self.fallan = 0, fallan

    def pubsub(self):
        return _PubSub(self)


@pytest.mark.parametrize("fallan", [set(), {2, 3}])
def test_a_lost_redis_subscription_is_retried_and_the_clients_reconnect_to_catch_up(monkeypatch, fallan):
    monkeypatch.setattr(sse, "RESUBSCRIBE_BASE_SECONDS", 0.01)

    async def escenario():
        manager = SSEConnectionManager(_Redis(fallan))
        _, antes = manager.register(["etiquetas:changed"])
        await manager.start()
        # the client connected during the outage is closed: it reconnects and asks for what it missed
        assert await asyncio.wait_for(antes.get(), timeout=2) is None
        assert not manager.closing
        await manager.stop()

    asyncio.run(escenario())
