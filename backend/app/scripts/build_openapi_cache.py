"""Write the OpenAPI document of the current commit for the API workers to read when they start.

    python -m app.scripts.build_openapi_cache

`deploy.sh` runs it right before restarting pricing-api (`app.core.openapi_cache`). It touches no database.
"""

from __future__ import annotations

from app.core import openapi_cache


def main() -> None:
    from app.main import app

    commit = openapi_cache.write(app)
    print(f"OpenAPI {commit[:9]}: {len(app.openapi()['paths'])} paths -> {openapi_cache.CACHE_FILE}")


if __name__ == "__main__":
    main()
