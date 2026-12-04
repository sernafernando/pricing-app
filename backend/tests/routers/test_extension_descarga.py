"""
The ML Side Panel extension served by Pricing (handoffs/extension-descarga-tarea.md S2-S3):

- `GET /api/extension/ml-sidepanel/version` -> `{version}` from the extension's manifest.
- `GET /api/extension/ml-sidepanel/descargar` -> the extension folder zipped in memory, files at the zip's root,
  `ml-sidepanel-<version>.zip`, without tests, screenshots or dotfiles; cached per manifest version.

Both need a login. Driven through the HTTP client against a throwaway extension folder, plus one check on the real
`extensions/ml-sidepanel/` of the repo.
"""

from __future__ import annotations

import json
import zipfile
from io import BytesIO
from pathlib import Path

import pytest

from app.services import extension_descarga

VERSION_URL = "/api/extension/ml-sidepanel/version"
DESCARGAR_URL = "/api/extension/ml-sidepanel/descargar"
REPO_EXTENSION = Path(__file__).resolve().parents[3] / "extensions" / "ml-sidepanel"


def _write(base: Path, rel: str, text: str) -> None:
    path = base / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _manifest(base: Path, version: str) -> None:
    _write(base, "manifest.json", json.dumps({"manifest_version": 3, "name": "ML Side Panel", "version": version}))


@pytest.fixture()
def extension(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    base = tmp_path / "ml-sidepanel"
    _manifest(base, "1.2.3")
    _write(base, "background.js", "// background")
    _write(base, "panel.html", "<html></html>")
    _write(base, "lib/util.js", "// nested file")
    _write(base, "tests/sellers.test.mjs", "// a test")
    _write(base, "tests/fixtures/page.html", "<html></html>")
    _write(base, "screenshots/panel.png", "png")
    _write(base, ".gitignore", "_metadata/")
    _write(base, ".hidden/secret.txt", "x")
    _write(base, "lib/.DS_Store", "x")
    _write(base, "_metadata/verified_contents.json", "{}")
    monkeypatch.setattr(extension_descarga, "EXTENSION_DIR", base)
    extension_descarga.limpiar_cache()
    yield base
    extension_descarga.limpiar_cache()


def _zip_names(content: bytes) -> set[str]:
    return set(zipfile.ZipFile(BytesIO(content)).namelist())


class TestLogin:
    @pytest.mark.parametrize("url", [VERSION_URL, DESCARGAR_URL])
    def test_without_a_login_is_401(self, client, extension, url) -> None:
        assert client.get(url).status_code == 401


class TestVersion:
    def test_returns_the_manifest_version(self, client, auth_headers, extension) -> None:
        resp = client.get(VERSION_URL, headers=auth_headers)

        assert resp.status_code == 200
        assert resp.json() == {"version": "1.2.3"}

    def test_the_repo_extension_is_served(self, client, auth_headers, monkeypatch) -> None:
        # The default folder is the repo's own extensions/ml-sidepanel (what each deploy publishes).
        monkeypatch.setattr(extension_descarga, "EXTENSION_DIR", REPO_EXTENSION)
        extension_descarga.limpiar_cache()
        esperada = json.loads((REPO_EXTENSION / "manifest.json").read_text(encoding="utf-8"))["version"]

        assert client.get(VERSION_URL, headers=auth_headers).json() == {"version": esperada}
        resp = client.get(DESCARGAR_URL, headers=auth_headers)
        assert resp.status_code == 200
        assert {"manifest.json", "background.js", "content.js", "panel.html"} <= _zip_names(resp.content)
        assert not any(n.startswith("tests/") for n in _zip_names(resp.content))
        extension_descarga.limpiar_cache()

    def test_default_folder_is_the_repo_extension(self) -> None:
        assert extension_descarga.EXTENSION_DIR_REPO == REPO_EXTENSION

    def test_without_the_extension_folder_is_404(self, client, auth_headers, tmp_path, monkeypatch) -> None:
        monkeypatch.setattr(extension_descarga, "EXTENSION_DIR", tmp_path / "missing")
        extension_descarga.limpiar_cache()

        assert client.get(VERSION_URL, headers=auth_headers).status_code == 404
        assert client.get(DESCARGAR_URL, headers=auth_headers).status_code == 404


class TestDescargar:
    def test_zips_the_extension_at_the_root_without_tests_screenshots_or_dotfiles(
        self, client, auth_headers, extension
    ) -> None:
        resp = client.get(DESCARGAR_URL, headers=auth_headers)

        assert resp.status_code == 200
        assert resp.headers["content-type"] == "application/zip"
        assert 'filename="ml-sidepanel-1.2.3.zip"' in resp.headers["content-disposition"]
        assert resp.headers["cache-control"] == "no-store"
        assert _zip_names(resp.content) == {"manifest.json", "background.js", "panel.html", "lib/util.js"}
        manifest = json.loads(zipfile.ZipFile(BytesIO(resp.content)).read("manifest.json"))
        assert manifest["version"] == "1.2.3"

    def test_cached_per_manifest_version(self, client, auth_headers, extension) -> None:
        primera = client.get(DESCARGAR_URL, headers=auth_headers).content
        # A file change without a version bump is not a release: the cached zip is served.
        _write(extension, "background.js", "// changed, same version")
        assert client.get(DESCARGAR_URL, headers=auth_headers).content == primera

        # A version bump is: the next download zips the folder again, with the new name.
        _manifest(extension, "1.2.4")
        resp = client.get(DESCARGAR_URL, headers=auth_headers)

        assert 'filename="ml-sidepanel-1.2.4.zip"' in resp.headers["content-disposition"]
        zf = zipfile.ZipFile(BytesIO(resp.content))
        assert json.loads(zf.read("manifest.json"))["version"] == "1.2.4"
        assert zf.read("background.js") == b"// changed, same version"
        assert client.get(VERSION_URL, headers=auth_headers).json() == {"version": "1.2.4"}

    def test_symlinks_are_never_followed(self, client, auth_headers, extension, tmp_path) -> None:
        """A committed symlink (to a file or a folder) must not pull files from outside the extension into the zip."""
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "secret.env").write_text("TOKEN=nope")
        (extension / "link.env").symlink_to(outside / "secret.env")
        (extension / "lib" / "afuera").symlink_to(outside, target_is_directory=True)

        response = client.get("/api/extension/ml-sidepanel/descargar", headers=auth_headers)

        assert response.status_code == 200
        assert _zip_names(response.content) == {"manifest.json", "background.js", "panel.html", "lib/util.js"}
