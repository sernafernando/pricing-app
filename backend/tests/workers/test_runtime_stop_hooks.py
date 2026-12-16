"""Verify #2736 (a): at shutdown the worker calls each handler's `on_stop` (the mail IDLE watchers close their
connections and join), one failing never keeping the others from stopping."""

from __future__ import annotations

from datetime import timedelta

from app.workers.runtime import WorkerRuntime


class _Handler:
    def __init__(self, name, falla=False):
        self.name, self.channels, self.interval, self.run_at_local = name, (), timedelta(seconds=5), None
        self.own_thread = True
        self.paradas = []
        self._falla = falla

    def run(self, ctx):
        raise AssertionError("not run here")

    def on_stop(self, timeout):
        self.paradas.append(timeout)
        if self._falla:
            raise RuntimeError("boom")


def test_every_handlers_stop_hook_runs_even_if_one_fails():
    uno, dos = _Handler("a", falla=True), _Handler("b")
    sin_hook = type("H", (), {"name": "c", "channels": (), "interval": None, "run_at_local": None})()
    WorkerRuntime(registry=[uno, sin_hook, dos], direct_url=None).stop_handlers()
    assert uno.paradas and dos.paradas
