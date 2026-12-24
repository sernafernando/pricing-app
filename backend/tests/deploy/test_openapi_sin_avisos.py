"""The deploy step that prepares the OpenAPI document prints no warnings.

The owner reads the deploy's output: a harmless warning there hides a real one.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]

# `deploy.sh` runs `python -m app.scripts.build_openapi_cache`. This is that script without its file, which needs a git
# checkout and would replace the one the API reads.
SCRIPT = """
from app.core import openapi_cache
from app.scripts import build_openapi_cache

openapi_cache.write = lambda app: str(bool(app.openapi()["paths"]))
build_openapi_cache.main()
"""


def test_preparing_the_openapi_document_prints_no_warnings():
    env = {key: value for key, value in os.environ.items() if key != "PYTHONWARNINGS"}
    result = subprocess.run(
        [sys.executable, "-c", SCRIPT], cwd=BACKEND, env=env, capture_output=True, text=True, timeout=180
    )
    assert result.returncode == 0, result.stderr[-2000:]
    assert "OpenAPI True: " in result.stdout
    warnings = [line for line in result.stderr.splitlines() if re.search(r"\w*Warning: ", line)]
    assert warnings == []
