"""The deploy's OpenAPI document (`app.core.openapi_cache`): used only when it is from the commit that is running."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core import openapi_cache

COMMIT = "a" * 40
OTHER = "b" * 40


def checkout(root: Path, commit: str = COMMIT, *, packed: bool = False) -> Path:
    git = root / ".git"
    (git / "refs" / "heads").mkdir(parents=True, exist_ok=True)
    (git / "HEAD").write_text("ref: refs/heads/main\n")
    if packed:
        (git / "packed-refs").write_text(
            f"# pack-refs with: peeled\n{OTHER} refs/heads/not-main\n{commit} refs/heads/main\n"
        )
    else:
        (git / "refs" / "heads" / "main").write_text(f"{commit}\n")
    return root


def new_app() -> FastAPI:
    app = FastAPI(title="built now")

    @app.get("/thing")
    def thing() -> dict[str, int]:
        return {}

    return app


@pytest.fixture()
def repo(tmp_path) -> Path:
    return checkout(tmp_path)


@pytest.fixture()
def cache(tmp_path) -> Path:
    return tmp_path / "cache.json"


def store(cache: Path, commit: str = COMMIT) -> None:
    cache.write_text(
        json.dumps({"commit": commit, "openapi": {"info": {"title": "from the deploy"}, "paths": {"/x": {}}}})
    )


class TestTheCommit:
    def test_it_is_read_from_the_branch_file(self, repo) -> None:
        assert openapi_cache.current_commit(repo) == COMMIT

    def test_it_is_read_from_packed_refs(self, tmp_path) -> None:
        assert openapi_cache.current_commit(checkout(tmp_path, packed=True)) == COMMIT

    def test_a_detached_head_is_the_commit(self, repo) -> None:
        (repo / ".git" / "HEAD").write_text(f"{OTHER}\n")
        assert openapi_cache.current_commit(repo) == OTHER

    def test_without_a_checkout_it_is_unknown(self, tmp_path) -> None:
        assert openapi_cache.current_commit(tmp_path) is None


class TestTheWorkerReadsIt:
    def test_the_document_of_this_commit_is_used_and_not_rebuilt(self, repo, cache) -> None:
        store(cache)
        app = new_app()

        assert openapi_cache.document(app, path=cache, repo=repo)["info"]["title"] == "from the deploy"
        assert app.openapi()["info"]["title"] == "from the deploy"
        assert TestClient(app).get("/openapi.json").json()["info"]["title"] == "from the deploy"

    def test_the_document_of_another_commit_is_ignored(self, repo, cache) -> None:
        store(cache, OTHER)
        assert openapi_cache.document(new_app(), path=cache, repo=repo)["info"]["title"] == "built now"

    def test_an_unknown_commit_never_matches(self, tmp_path, cache) -> None:
        cache.write_text(json.dumps({"commit": None, "openapi": {"info": {"title": "x"}, "paths": {"/x": {}}}}))
        assert openapi_cache.document(new_app(), path=cache, repo=tmp_path)["info"]["title"] == "built now"

    @pytest.mark.parametrize(
        "body", [None, "", "{half", "[]", '{"commit": "' + COMMIT + '"}', '{"commit": "' + COMMIT + '", "openapi": {}}']
    )
    def test_a_missing_or_broken_file_builds_it_as_before(self, repo, cache, body) -> None:
        if body is not None:
            cache.write_text(body)
        assert openapi_cache.document(new_app(), path=cache, repo=repo)["info"]["title"] == "built now"


class TestTheDeployWritesIt:
    def test_what_is_written_is_what_the_worker_reads(self, repo, cache) -> None:
        assert openapi_cache.write(new_app(), path=cache, repo=repo) == COMMIT

        reader = FastAPI(title="another process")
        assert openapi_cache.document(reader, path=cache, repo=repo) == new_app().openapi()
        assert cache.stat().st_mode & 0o777 == 0o644
        assert list(cache.parent.glob("*.tmp")) == []

    def test_without_a_known_commit_nothing_is_written(self, tmp_path, cache) -> None:
        with pytest.raises(RuntimeError):
            openapi_cache.write(new_app(), path=cache, repo=tmp_path)
        assert not cache.exists()

    def test_a_pull_during_the_build_writes_nothing(self, repo, cache) -> None:
        app = new_app()
        build = app.openapi

        def pulled_meanwhile():
            checkout(repo, OTHER)
            return build()

        app.openapi = pulled_meanwhile  # type: ignore[method-assign]
        with pytest.raises(RuntimeError):
            openapi_cache.write(app, path=cache, repo=repo)
        assert not cache.exists()


def test_the_real_app_and_its_mcp_catalog_are_the_same_through_the_file(repo, cache) -> None:
    """The whole point: the MCP tools a worker lists from the file are the ones it would have built itself."""
    from app.main import app
    from app.mcp import lectura, tools
    from app.mcp.write import tools as write_tools

    def catalog(document):
        return {**tools.build_catalog(document), **write_tools.build_catalog(document), **lectura.build(document)}

    built = app.openapi()
    openapi_cache.write(app, path=cache, repo=repo)
    read = openapi_cache.document(FastAPI(), path=cache, repo=repo)

    assert read == built
    assert catalog(read) == catalog(built)
