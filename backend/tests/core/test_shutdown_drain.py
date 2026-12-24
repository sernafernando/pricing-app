"""The API stops in seconds with a long ML activity drain in progress, and a request in progress still finishes.

Diagnosis 23/12, 16:38 deploy: with the live streams already ending by themselves, three of the four processes stopped
in 1 s and the fourth took 37: it was draining ML's activity behind a `POST /activity/ping` already answered, and
uvicorn waits for that work too."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import httpx
import pytest

from app.core import shutdown

BACKEND = Path(__file__).resolve().parents[2]


@pytest.fixture()
def senales():
    """This process's own handlers, put back afterwards."""
    originales = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    yield
    for s, handler in originales.items():
        signal.signal(s, handler)


def test_the_stop_signal_is_noted_and_still_reaches_uvicorns_handler(senales):
    recibidas = []
    signal.signal(signal.SIGTERM, lambda *_: recibidas.append("uvicorn"))
    with shutdown.noting_stop_signal():
        assert not shutdown.is_stopping()
        os.kill(os.getpid(), signal.SIGTERM)
        assert shutdown.is_stopping()
    assert recibidas == ["uvicorn"]
    assert not shutdown.is_stopping()  # another app in this process (the tests) starts clean


APP = """
    import time
    from contextlib import asynccontextmanager
    import uvicorn
    from fastapi import BackgroundTasks, FastAPI
    from app.core import shutdown

    @asynccontextmanager
    async def lifespan(app):
        with shutdown.noting_stop_signal():
            yield

    app = FastAPI(lifespan=lifespan)

    def drain():
        try:
            while True:
                shutdown.raise_if_stopping()
                time.sleep(0.1)
        except shutdown.ProcessStopping:
            print("drain ended cleanly", flush=True)

    @app.post("/ping", status_code=202)
    def ping(background: BackgroundTasks):
        background.add_task(drain)

    @app.post("/save")
    def save():
        print("saving", flush=True)
        time.sleep(2)
        print("saved", flush=True)
        return {"saved": True}

    uvicorn.run(app, host="127.0.0.1", port={port}, log_level="warning")
"""


def test_a_real_server_ends_the_drain_and_lets_the_request_in_progress_finish():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    proceso = subprocess.Popen(
        [sys.executable, "-c", textwrap.dedent(APP).replace("{port}", str(port))],
        cwd=BACKEND,
        env={**os.environ, "PYTHONPATH": str(BACKEND)},
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        limite = time.monotonic() + 60
        while True:
            try:
                httpx.get(f"{base}/nada", timeout=1)
                break
            except httpx.TransportError:
                assert proceso.poll() is None and time.monotonic() < limite, "the server did not start"
                time.sleep(0.2)
        assert httpx.post(f"{base}/ping", timeout=5).status_code == 202
        respuestas = []
        guardado = threading.Thread(target=lambda: respuestas.append(httpx.post(f"{base}/save", timeout=20)))
        guardado.start()
        assert proceso.stdout.readline() == "saving\n"
        desde = time.monotonic()
        proceso.send_signal(signal.SIGTERM)
        salida, _ = proceso.communicate(timeout=15)
        assert time.monotonic() - desde < 6
        guardado.join(timeout=5)
        assert respuestas[0].json() == {"saved": True}
        assert sorted(salida.split("\n")) == ["", "drain ended cleanly", "saved"]
    finally:
        proceso.kill()
        proceso.wait()
