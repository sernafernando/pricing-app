"""`reparar_clientes_faltantes`: adds only the GBP customers we do not have, asking GBP only for the missing numbers;
dry-run by default, with a copy and an undo. Invented customers, with the fields and formats of `scriptCustomer`."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Iterator

import httpx
import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import sessionmaker

from app.models.tb_customer import TBCustomer
from app.scripts import reparar_clientes_faltantes as reparar
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

STUBS = [f"CREATE TABLE {tabla} ({columna} BIGINT)" for tabla, columna in reparar._USOS.items()]


def gbp(cust_id: int, **extra: Any) -> dict[str, Any]:
    return {
        "comp_id": 1,
        "cust_id": cust_id,
        "bra_id": 1,
        "cust_name": f"Cliente {cust_id}",
        "cust_taxNumber": "20000000001",
        "cust_cellPhone": None,
        "cust_inactive": False,
        "cust_MercadoLibreNickName": "DEMO",
        "cust_cd": "2026-11-20T23:10:00",
        "cust_LastUpdate": "11/20/2026 11:10:00 PM",
    } | extra


class Gbp:
    """Answers `scriptCustomer` by number range and keeps what was asked."""

    def __init__(self, *clientes: dict[str, Any]) -> None:
        self.clientes, self.pedidos, self.fallan, self.vacio = clientes, [], set(), False

    def get(self, _url: str, params: dict[str, Any], timeout: float) -> httpx.Response:
        a, b = params["fromCustID"], params["toCustID"]
        self.pedidos.append((a, b))
        request = httpx.Request("GET", "http://gbp.test")
        if a in self.fallan:
            return httpx.Response(500, request=request)
        filas = [c for c in self.clientes if a <= c["cust_id"] <= b and not self.vacio]
        return httpx.Response(200, json=filas or [{"Column1": "-9"}], request=request)


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema("rep_cust", [TBCustomer.__table__], STUBS) as engine:
        yield engine


@pytest.fixture(autouse=True)
def clean(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    with engine.begin() as conn:
        nombres = conn.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname = current_schema()")).all()
        for nombre in nombres:
            conn.execute(text(f"DROP TABLE {nombre}" if "_backup_" in nombre else f"TRUNCATE {nombre}"))
    monkeypatch.setattr(reparar.time, "sleep", lambda _s: None)


def tenemos(engine: Engine, *ids: int) -> None:
    with engine.begin() as conn:
        for cust_id in ids:
            conn.execute(
                text("INSERT INTO tb_customer (comp_id, cust_id, cust_name) VALUES (1, :c, 'Corregido acá')"),
                {"c": cust_id},
            )


def clientes(engine: Engine) -> dict[int, str]:
    with engine.connect() as conn:
        return {f[0]: f[1] for f in conn.execute(text("SELECT cust_id, cust_name FROM tb_customer ORDER BY 1"))}


def backups(engine: Engine) -> list[str]:
    with engine.connect() as conn:
        return list(
            conn.scalars(
                text(
                    "SELECT tablename FROM pg_tables WHERE schemaname = current_schema() AND tablename LIKE '%backup%'"
                )
            )
        )


def correr(engine: Engine, servidor: Gbp, monkeypatch: pytest.MonkeyPatch, *argv: str) -> None:
    monkeypatch.setattr(reparar.httpx, "get", servidor.get)
    reparar.main([*argv], sesion=sessionmaker(bind=engine, autoflush=False))


def test_the_dry_run_counts_by_month_and_writes_nothing(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tenemos(engine, 1, 4)

    correr(engine, Gbp(gbp(2), gbp(3, cust_cd="2026-10-02T10:00:00")), monkeypatch)

    salida = capsys.readouterr().out
    assert "PRUEBA EN SECO" in salida
    assert "alta 2026-10: 1" in salida and "alta 2026-11: 1" in salida
    assert "Clientes que faltan: 2" in salida
    assert "Cliente 2" not in salida  # no personal data on screen
    assert list(clientes(engine)) == [1, 4]
    assert backups(engine) == []


def test_apply_adds_the_missing_ones_and_leaves_ours_as_they_are(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenemos(engine, 1, 4)
    servidor = Gbp(gbp(1), gbp(2, cust_inactive="true"), gbp(4), gbp(5))

    correr(engine, servidor, monkeypatch, "--apply")

    assert servidor.pedidos == [(2, 3)]  # only the hole; above our highest is the sync's
    assert clientes(engine) == {1: "Corregido acá", 2: "Cliente 2", 4: "Corregido acá"}
    with engine.connect() as conn:
        fila = conn.execute(
            text(
                "SELECT bra_id, cust_taxnumber, cust_mercadolibrenickname, cust_inactive, cust_cd, cust_lastupdate,"
                " created_at IS NOT NULL FROM tb_customer WHERE cust_id = 2"
            )
        ).one()
    alta = datetime(2026, 11, 20, 23, 10)
    assert tuple(fila) == (1, "20000000001", "DEMO", True, alta, alta, True)


def test_the_range_asked_for_is_never_exceeded(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    tenemos(engine, 1, 5000)
    servidor = Gbp(gbp(4), gbp(5), gbp(10), gbp(11), gbp(4000))

    correr(engine, servidor, monkeypatch, "--apply", "--desde-id", "5", "--hasta-id", "10")

    assert servidor.pedidos == [(5, 10)]
    assert list(clientes(engine)) == [1, 5, 10, 5000]


def test_close_holes_share_a_read_and_a_long_one_takes_several() -> None:
    assert list(reparar.tramos([(2, 3), (6, 6), (50, 51)], maximo=10)) == [(2, 6), (50, 51)]
    assert list(reparar.tramos([(1, 25)], maximo=10)) == [(1, 10), (11, 20), (21, 25)]
    assert list(reparar.tramos([(1, 2), (9, 14)], maximo=10)) == [(1, 10), (11, 14)]
    assert list(reparar.tramos([])) == []


def test_a_customer_another_job_adds_meanwhile_is_not_touched(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    tenemos(engine, 1, 4)
    servidor = Gbp(gbp(2), gbp(3))
    pedir = servidor.get

    def while_gbp_answers(*args: Any, **kwargs: Any) -> httpx.Response:
        tenemos(engine, 2)
        return pedir(*args, **kwargs)

    servidor.get = while_gbp_answers
    correr(engine, servidor, monkeypatch, "--apply")

    assert clientes(engine)[2] == "Corregido acá" and clientes(engine)[3] == "Cliente 3"


def test_a_range_gbp_does_not_answer_is_said_and_the_rest_goes_on(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tenemos(engine, 1, 5000, 9000)
    monkeypatch.setattr(reparar, "MAX_NUMEROS", 100000)
    servidor = Gbp(gbp(2), gbp(6000))
    servidor.fallan = {2}
    monkeypatch.setattr(reparar, "tramos", lambda faltan: iter(faltan))

    with pytest.raises(SystemExit) as salida:
        correr(engine, servidor, monkeypatch, "--apply")

    assert salida.value.code == 1
    assert 6000 in clientes(engine) and 2 not in clientes(engine)
    dicho = capsys.readouterr().out
    assert "sin respuesta de GBP, para repetir: 2-4999" in dicho and "Rango completo" not in dicho


def test_a_run_that_is_cut_says_how_to_undo_it_and_where_to_go_on(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tenemos(engine, 1, 4)
    monkeypatch.setattr(reparar, "_agregar", lambda *_a: 1 / 0)

    with pytest.raises(ZeroDivisionError):
        correr(engine, Gbp(gbp(2)), monkeypatch, "--apply")

    dicho = capsys.readouterr().out
    assert f"--rollback {backups(engine)[0]}" in dicho
    assert "--desde-id 2" in dicho


def test_it_stops_when_time_is_up_and_says_where_to_go_on(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tenemos(engine, 1, 4)

    correr(engine, Gbp(gbp(2)), monkeypatch, "--apply", "--segundos", "-1")

    assert list(clientes(engine)) == [1, 4]
    assert "Falta seguir: --desde-id 2" in capsys.readouterr().out


def test_a_refused_customer_does_not_drop_the_others(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tenemos(engine, 1, 4)

    correr(engine, Gbp(gbp(2, fc_id=2**40), gbp(3)), monkeypatch, "--apply")

    assert list(clientes(engine)) == [1, 3, 4]
    dicho = capsys.readouterr().out
    assert "Agregados: 1" in dicho and "Rechazados por la base: 1 (números 2)" in dicho


def test_a_text_longer_than_its_column_is_cut_not_refused(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    tenemos(engine, 1, 3)

    correr(engine, Gbp(gbp(2, cust_zip="1234567890" * 5)), monkeypatch, "--apply")

    with engine.connect() as conn:
        assert conn.scalar(text("SELECT cust_zip FROM tb_customer WHERE cust_id = 2")) == "1234567890" * 2


@pytest.mark.parametrize("ids", [(1, 4), (1, 3, 6)], ids=["a hole alone", "a read that has ours inside"])
def test_an_empty_gbp_stops_the_run_instead_of_saying_nobody_is_missing(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], ids: tuple[int, ...]
) -> None:
    tenemos(engine, *ids)
    servidor = Gbp(*(gbp(i) for i in range(1, 7)))
    servidor.vacio = True

    with pytest.raises(SystemExit) as salida:
        correr(engine, servidor, monkeypatch)

    assert salida.value.code == 1
    dicho = capsys.readouterr().out
    assert "Falta seguir: --desde-id 2" in dicho
    assert "Rango completo" not in dicho


def test_numbers_gbp_never_used_are_not_an_error(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tenemos(engine, 1, 4)

    correr(engine, Gbp(gbp(1), gbp(4)), monkeypatch)

    dicho = capsys.readouterr().out
    assert "Clientes que faltan: 0" in dicho and "Rango completo" in dicho


def test_the_undo_removes_the_added_ones_except_changed_or_in_use(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tenemos(engine, 1, 6)
    servidor = Gbp(gbp(2), gbp(3), gbp(4))
    correr(engine, servidor, monkeypatch, "--apply")
    with engine.begin() as conn:
        conn.execute(text("UPDATE tb_customer SET cust_email = 'x@example.com' WHERE cust_id = 3"))
        conn.execute(text("INSERT INTO cliente_condicion_iva (cust_id) VALUES (4)"))

    correr(engine, servidor, monkeypatch, "--rollback", backups(engine)[0])

    assert list(clientes(engine)) == [1, 3, 4, 6]
    assert "Clientes quitados: 1" in capsys.readouterr().out
    with pytest.raises(ValueError, match="not a backup"):
        correr(engine, servidor, monkeypatch, "--rollback", "tb_customer")
