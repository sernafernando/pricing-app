"""Two people creating the customer of the same WhatsApp number at once, with different documents (review B1): the number
is locked until the first claim is committed, so the second one is refused and GBP is never asked twice. The lock is
PostgreSQL's, so this runs there. Invented data."""

from __future__ import annotations

import threading
from typing import Iterator

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import sessionmaker

from app.models.odoo_cliente import AltaClienteEnCurso
from app.services import clientes_alta, whatsapp_alta
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

STUBS = [
    "CREATE TABLE usuarios (id INTEGER PRIMARY KEY, nombre TEXT)",
    "CREATE TABLE whatsapp_chats (id BIGINT PRIMARY KEY, peer_phone TEXT, cust_id INTEGER)",
    "INSERT INTO usuarios VALUES (1, 'Ana Prueba'), (2, 'Beto Prueba')",
    # The same number on two of our lines, and another number.
    "INSERT INTO whatsapp_chats VALUES (10, '5491100000004', NULL), (11, '5491100000004', NULL), (12, '5491100000005', NULL)",
]


@pytest.fixture()
def pg(monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    monkeypatch.setattr(clientes_alta, "_puede_saber", lambda db, chat_id, usuario_id: True)
    with throwaway_schema("wa_alta_conc", [AltaClienteEnCurso.__table__], STUBS) as engine:
        yield engine


def _alta(documento: str) -> clientes_alta.AltaValida:
    campos = dict.fromkeys(clientes_alta.AltaValida.__dataclass_fields__)
    return clientes_alta.AltaValida(**{**campos, "documento_tipo": "DNI", "documento": documento, "nombre": "X"})


@pytest.mark.parametrize("chat_segundo,espera", [(10, True), (11, True), (12, False)])
def test_only_one_of_two_simultaneous_creates_claims_the_number(pg: Engine, chat_segundo: int, espera: bool) -> None:
    Sesion = sessionmaker(bind=pg)
    resultado: list = []

    def segundo() -> None:
        with Sesion() as db:
            try:
                resultado.append(clientes_alta.reclamar(db, _alta("20123456786"), 2, chat_segundo))
            except clientes_alta.AltaError as error:
                resultado.append(error)

    with Sesion() as db:
        whatsapp_alta.bloquear_numero(db, 10)
        hilo = threading.Thread(target=segundo)
        hilo.start()
        hilo.join(1)
        assert hilo.is_alive() is espera
        clientes_alta.reclamar(db, _alta("12345678"), 1, 10)
    hilo.join(10)

    assert not hilo.is_alive()
    with pg.connect() as conn:
        total = conn.execute(text("SELECT count(*) FROM clientes_altas_en_curso")).scalar_one()
    if espera:
        assert resultado[0].codigo == "chat_con_alta_pendiente" and "Ana Prueba" in resultado[0].detail
        assert total == 1
    else:
        assert total == 2
