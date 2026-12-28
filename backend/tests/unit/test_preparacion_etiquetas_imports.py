"""Each entry to the labels code loads by itself, in a process of its own: the worker starts from the registry and never
loads the API, so an import cycle the rest of the suite hides (conftest loads the whole API first) would stop it."""

import subprocess
import sys

import pytest


@pytest.mark.parametrize(
    "modulo",
    [
        "app.workers.registry",
        "app.workers.handlers.preparacion_copias",
        "app.services.preparacion_etiquetas.copias",
        "app.services.preparacion_etiquetas.reimpresion",
        "app.api.endpoints.etiquetas_colecta",
    ],
)
def test_se_carga_solo(modulo):
    r = subprocess.run([sys.executable, "-c", f"import {modulo}"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-600:]
