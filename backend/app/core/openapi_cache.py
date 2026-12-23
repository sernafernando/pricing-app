"""The OpenAPI document of the deployed commit, generated once per deploy instead of once per worker.

Building it takes about 15 s (~900 paths) and every uvicorn worker did it before serving its first request, because
the MCP tool catalog is derived from it (`app.mcp.runtime`): half of the time the API was down after each restart.
`deploy.sh` writes it before the restart (`python -m app.scripts.build_openapi_cache`) and the workers read it.

The file names the commit it was built from. A missing or unreadable file, or one from another commit, is ignored and
the document is built as before: this can only make a start faster, never wrong.
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI

logger = logging.getLogger(__name__)

REPO_DIR = Path(__file__).resolve().parents[3]
CACHE_FILE = REPO_DIR / "backend" / ".openapi-cache.json"
_SHA = re.compile(r"[0-9a-f]{40}")


def current_commit(repo: Path = REPO_DIR) -> Optional[str]:
    """The checked-out commit, read from `.git` itself: the service user is not the owner of the checkout, so the
    `git` command could refuse to answer. None when it cannot be told (e.g. a linked worktree)."""
    git = repo / ".git"
    try:
        head = (git / "HEAD").read_text().strip()
        if head.startswith("ref: "):
            ref = head.removeprefix("ref: ")
            if (git / ref).is_file():
                head = (git / ref).read_text().strip()
            else:
                lines = (git / "packed-refs").read_text().splitlines()
                head = next((line.split(" ", 1)[0] for line in lines if line.endswith(f" {ref}")), "")
    except OSError:
        return None
    return head if _SHA.fullmatch(head) else None


def write(app: FastAPI, *, path: Path = CACHE_FILE, repo: Path = REPO_DIR) -> str:
    """Build the document and store it with its commit (whole or not at all). Returns the commit."""
    commit = current_commit(repo)
    if commit is None:
        raise RuntimeError("the current commit could not be read")
    body = json.dumps({"commit": commit, "openapi": app.openapi()})
    if current_commit(repo) != commit:
        raise RuntimeError("the checkout changed while the document was being built")
    temporary = path.with_name(f"{path.name}.tmp")
    temporary.write_text(body, encoding="utf-8")
    temporary.chmod(0o644)  # written by the deploy's user, read by the service's
    os.replace(temporary, path)
    return commit


def _stored(path: Path, repo: Path) -> Optional[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        logger.warning("OpenAPI cache unreadable (%s): building the document", type(exc).__name__)
        return None
    if not isinstance(data, dict) or not isinstance(data.get("openapi"), dict) or not data["openapi"].get("paths"):
        logger.warning("OpenAPI cache malformed: building the document")
        return None
    commit = current_commit(repo)
    if commit is None or data.get("commit") != commit:
        logger.info("OpenAPI cache is from another commit: building the document")
        return None
    return data["openapi"]


def document(app: FastAPI, *, path: Path = CACHE_FILE, repo: Path = REPO_DIR) -> dict[str, Any]:
    """The app's OpenAPI document: the deploy's one when it is from this very commit, else built now. The deploy's one
    also becomes `app.openapi` (FastAPI's documented way to replace it; filling `app.openapi_schema` is not enough, it
    is rebuilt), so `/openapi.json` answers it too instead of building it inside a request."""
    stored = _stored(path, repo)
    if stored is None:
        return app.openapi()
    app.openapi = lambda: stored  # type: ignore[method-assign]
    return stored
