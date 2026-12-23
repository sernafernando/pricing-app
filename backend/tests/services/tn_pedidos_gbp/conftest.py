"""Shared fakes of the TN → GBP send tests (tn-pedidos-gbp). GBP is never called: the order client, the live lookup and
the customer create are fakes that record what they were asked. Every value is invented."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.services.gbp.credencial import CredencialGbp
from app.services.gbp.pedidos import PedidoIncierto, PedidoRechazado
from app.services.tn_pedidos_gbp import config, envio
from app.services.tn_pedidos_gbp.lookup import EnGbp
from app.services.tn_pedidos_sombra.gbp_lookup import tn_id_of
from app.services.tn_pedidos_sombra.runner import run_shadow
from tests.services.tn_pedidos_sombra.conftest import NOW, seed_catalog, seed_order

CANAL_SM_ID = 22
INICIAL_V5 = 2  # GBP's state of a fresh V5 order, in these fakes (invented)


class FakeCliente:
    """The order client: `crear` answers `soh_ids` in order (or raises what `fallas` says for that call)."""

    instancias: list["FakeCliente"] = []

    def __init__(self, credencial, *, soh_ids=(7101, 7102, 7103), fallas=(), seguimiento=None):
        self.credencial = credencial
        self.soh_ids = list(soh_ids)
        self.fallas = list(fallas)
        self.seguimiento = seguimiento  # exception raised by anotar / mover_estado
        self.creados: list = []
        self.anotados: list[tuple[int, str]] = []
        self.movidos: list[tuple[int, int]] = []
        self.intentos_seguimiento = 0  # anotar / mover_estado calls, failed ones included
        # What GBP holds of the orders this client created: tn order id -> [soh_id, ssos_id, annotated]. The live
        # lookup reads it, as the real one finds Pricing's orders by their observation-1 marker.
        self.en_gbp: dict[int, list] = {}

    def _orden(self, soh_id) -> list | None:
        return next((o for o in self.en_gbp.values() if o[0] == soh_id), None)

    async def crear(self, pedido):
        self.creados.append(pedido)
        falla = self.fallas.pop(0) if self.fallas else None
        if falla is not None:
            raise falla
        soh_id = self.soh_ids.pop(0)
        self.en_gbp[tn_id_of(pedido.observacion)] = [soh_id, INICIAL_V5, False]
        return soh_id

    async def anotar(self, soh_id, anotacion):
        self.intentos_seguimiento += 1
        if self.seguimiento is not None:
            raise self.seguimiento
        self.anotados.append((soh_id, anotacion))
        if (orden := self._orden(soh_id)) is not None:
            orden[2] = True

    async def mover_estado(self, soh_id, ssos_id):
        self.intentos_seguimiento += 1
        if self.seguimiento is not None:
            raise self.seguimiento
        self.movidos.append((soh_id, ssos_id))
        if (orden := self._orden(soh_id)) is not None:
            orden[1] = ssos_id

    def a_mano(self, tn_order_id, ssos_id) -> None:
        """A person moves the order in GBP."""
        self.en_gbp[tn_order_id][1] = ssos_id

    def borrar(self, tn_order_id) -> None:
        """A person deletes the order in GBP (user 50007, the normal path for a cancellation)."""
        del self.en_gbp[tn_order_id]


class Gbp:
    """Everything the send run can call, recorded."""

    def __init__(self):
        self.cliente = FakeCliente(None)
        # tn order id -> what GBP already has that Pricing did not create here: a soh_id (unknown state, no annotation)
        # or an `EnGbp`.
        self.encontrados: dict[int, int | EnGbp] = {}
        self.lookup_falla: Exception | None = None
        self.lookups: list[tuple] = []
        self.altas: list[int] = []
        self.alta_sm: list[int] = []
        self.alta_resultado = 501  # cust_id the fake customer create links
        self.al_buscar = None  # called on every lookup (to turn the switch off mid-run)

    def nuevo_cliente(self, credencial):
        self.cliente.credencial = credencial
        return self.cliente

    async def buscar(self, desde, hasta):
        self.lookups.append((desde, hasta))
        if self.al_buscar is not None:
            self.al_buscar()
        if self.lookup_falla is not None:
            raise self.lookup_falla
        vistos = {tn: EnGbp(*orden) for tn, orden in self.cliente.en_gbp.items()}
        for tn, valor in self.encontrados.items():
            vistos[tn] = valor if isinstance(valor, EnGbp) else EnGbp(valor, None, False)
        return vistos

    async def crear_cliente(self, db, order, sm_id, now):
        self.altas.append(order.tn_order_id)
        self.alta_sm.append(sm_id)
        if isinstance(self.alta_resultado, Exception):
            raise self.alta_resultado
        order.cliente_id = self.alta_resultado
        return self.alta_resultado

    def llamadas(self) -> int:
        return len(self.cliente.creados) + len(self.lookups) + len(self.altas)


@pytest.fixture()
def gbp(db, monkeypatch) -> Gbp:
    seed_catalog(db)
    fake = Gbp()
    monkeypatch.setattr(
        envio, "credencial_de_canal", lambda db_, canal: (CredencialGbp("ws.tiendanube", "x" * 8), CANAL_SM_ID)
    )
    return fake


def run(db, gbp: Gbp, *, now=NOW, keep_going=lambda: True):
    import asyncio

    return asyncio.run(
        envio.run_envio(
            db,
            now=now,
            nuevo_cliente=gbp.nuevo_cliente,
            buscar=gbp.buscar,
            crear_cliente=gbp.crear_cliente,
            keep_going=keep_going,
        )
    )


def encender(db, *, only_orders=(), send_from=NOW - timedelta(days=1)):
    return config.guardar(
        db, usuario_id=None, enabled=True, only_orders=list(only_orders), send_from=send_from, now=NOW
    )


def pedido_sombra(db, tn_order_id: int, **over):
    """A TN order created 10 minutes before NOW, and its shadow row (built by the real shadow job)."""
    over.setdefault("tn_created_at", NOW - timedelta(minutes=10))
    over.setdefault("number", 1000 + tn_order_id % 1000)
    seed_order(db, tn_order_id, **over)
    run_shadow(db, now=NOW)
    db.flush()


__all__ = ["PedidoIncierto", "PedidoRechazado", "NOW", "CANAL_SM_ID"]
