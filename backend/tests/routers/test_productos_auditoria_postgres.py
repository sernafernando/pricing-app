"""The product audit endpoint's tests on Postgres, production's engine: the `mla` filter reads a JSON column
(`valores_nuevos ->> 'mla'`), which SQLite only emulates."""

# ruff: noqa: F401, F403, F811 -- the fixtures and tests are reused by name

import pytest

from tests.routers._pg_app import engine
from tests.routers.test_productos_auditoria import *

pytestmark = pytest.mark.postgres
