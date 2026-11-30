"""Migration `20261130_catalog_competition_c2_eligible`: whether a side-panel list may decide C2 / Auto-aplicación
(vpfdiseno: a list never checked against ML's base winner, or older than a rejected one, may not)."""

from __future__ import annotations

import importlib.util
import os
from unittest.mock import MagicMock, patch

from alembic.config import Config
from alembic.script import ScriptDirectory

_BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_REVISION = "20261130_catalog_competition_c2_eligible"


def _script() -> ScriptDirectory:
    config = Config(os.path.join(_BACKEND_ROOT, "alembic.ini"))
    config.set_main_option("script_location", os.path.join(_BACKEND_ROOT, "alembic"))
    return ScriptDirectory.from_config(config)


def test_it_chains_on_tn_orders_and_the_graph_has_one_head() -> None:
    script = _script()
    assert script.get_revision(_REVISION).down_revision == "20261201_tn_orders_clientes"
    # Not `get_heads() == [this]`: later revisions chain on top.
    (head,) = script.get_heads()
    assert _REVISION in {rev.revision for rev in script.iterate_revisions(head, "base")}


def test_it_adds_a_nullable_column_without_default_and_drops_it_on_downgrade() -> None:
    path = _script().get_revision(_REVISION).path
    spec = importlib.util.spec_from_file_location("c2_eligible_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    op = MagicMock()
    with patch.object(module, "op", op):
        module.upgrade()
        column = op.add_column.call_args.args[1]
        assert op.add_column.call_args.args[0] == "ml_catalog_competition"
        # NULL means "not eligible": only a list that passed the base check is marked True (fail-closed).
        assert (column.name, column.nullable, column.server_default) == ("c2_eligible", True, None)
        module.downgrade()
        op.drop_column.assert_called_once_with("ml_catalog_competition", "c2_eligible")
