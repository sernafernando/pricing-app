"""Migration `20270220_sell_in_invoice_item_amounts` on a real Postgres: a bonus may have no amount only when it is a
per-unit invoice one, no stored bonus changes, and the downgrade refuses while there is one. Invented data."""

from __future__ import annotations

import importlib.util
from datetime import date
from pathlib import Path
from typing import Iterator

import pytest
from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError, InternalError

from tests.services.sell_in import _bono_world as b

_BACKEND = Path(__file__).parents[2]
_REVISION = "20270220_sell_in_invoice_item_amounts"
_CHECK = "ck_sell_in_bonos_marca_monto_segun_tipo"
_DAY = date(2026, 10, 10)


def _step(engine: Engine, step: str) -> None:
    path = _BACKEND / "alembic" / "versions" / f"{_REVISION}.py"
    spec = importlib.util.spec_from_file_location(_REVISION, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with engine.connect() as conn:
        context = MigrationContext.configure(conn)
        with context.begin_transaction(), Operations.context(context):
            getattr(module, step)()


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with b.world("sell_in_invoice_amounts_mig") as engine:
        yield engine


@pytest.fixture(autouse=True)
def _clean(request) -> Iterator[None]:
    yield
    if "engine" in request.fixturenames:
        engine = request.getfixturevalue("engine")
        b.clean(engine)
        _step(engine, "upgrade")


def _check(engine: Engine) -> str:
    with engine.connect() as conn:
        return conn.execute(
            text(
                "SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c JOIN pg_namespace n ON n.oid = c.connamespace "
                "WHERE conname = :n AND n.nspname = current_schema()"
            ),
            {"n": _CHECK},
        ).scalar_one()


def _invoice_bonus(engine: Engine, tipo: str = "por_unidad") -> int:
    pedido = b.pedido(engine, {2964: 10}, _DAY)
    valor = {"monto": "2"} if tipo == "por_unidad" else {"monto": None, "porcentaje": "5"}
    return b.bono_alcance(engine, "factura", pedido_id=pedido, tipo=tipo, moneda="USD", desde=_DAY, hasta=_DAY, **valor)


def test_it_is_in_the_chain_of_the_single_head() -> None:
    config = Config(str(_BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(_BACKEND / "alembic"))
    script = ScriptDirectory.from_config(config)
    [head] = script.get_heads()
    assert _REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_the_upgrade_leaves_the_check_of_the_model_and_every_bonus_as_it_was(engine) -> None:
    of_the_model = _check(engine)
    _step(engine, "downgrade")
    assert _check(engine) != of_the_model
    bono = _invoice_bonus(engine)

    _step(engine, "upgrade")

    assert _check(engine) == of_the_model
    with engine.connect() as conn:
        assert conn.execute(text("SELECT monto_unit FROM sell_in_bonos_marca WHERE id = :b"), {"b": bono}).scalar() == 2


@pytest.mark.postgres
def test_only_a_per_unit_invoice_bonus_may_have_no_amount(engine) -> None:
    b.update_bono(engine, _invoice_bonus(engine), monto_unit=None)

    routers = b.bono_alcance(engine, "categoria", categoria="Routers", monto="2", desde=_DAY, hasta=_DAY)
    for bono, change in (
        (routers, {"monto_unit": None}),
        (_invoice_bonus(engine), {"monto_unit": 0}),
        (_invoice_bonus(engine, "porcentaje"), {"porcentaje": None}),
    ):
        with pytest.raises(IntegrityError, match=_CHECK):
            b.update_bono(engine, bono, **change)


@pytest.mark.postgres
def test_the_downgrade_refuses_while_a_bonus_has_no_amount(engine) -> None:
    b.update_bono(engine, _invoice_bonus(engine), monto_unit=None)
    antes = _check(engine)

    with pytest.raises(InternalError, match="no amount of their own"):
        _step(engine, "downgrade")

    assert _check(engine) == antes
