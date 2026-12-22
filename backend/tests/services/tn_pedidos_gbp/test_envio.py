"""One run of "Pricing creates each TN order in GBP" (tn-pedidos-gbp S1-S5), on the SQLite `db` with a fake GBP.

What must hold:
- switch OFF: no GBP call at all (no lookup, no customer, no order);
- the allowlist and the "send from" date decide which orders go;
- never the same TN order twice: GBP's own order (shadow or live lookup) is adopted, the claim survives a crash,
  an unclear V5 is only settled by a lookup, never resent;
- a refusal is retried later, a few times;
- the switch is read again before every send;
- unpaid orders end in 10 (Área Comercial), paid in 20, and a later payment moves 10 → 20.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from app.models.tn_order import TnOrder
from app.models.tn_order_gbp import TnOrderGbp, TnOrderGbpEnvio
from app.services.gbp.pedidos import LineaPedido, PedidoGbp, PedidoIncierto, PedidoRechazado
from app.services.tn_pedidos_gbp import config, envio, lookup
from app.services.tn_pedidos_gbp.cliente_tn import ClienteTnError
from app.services.tn_pedidos_gbp.lookup import EnGbp
from app.services.tn_pedidos_sombra.runner import run_shadow
from tests.services.tn_pedidos_gbp.conftest import CANAL_SM_ID, encender, pedido_sombra, run
from tests.services.tn_pedidos_sombra.conftest import NOW, seed_gbp_order

A, B = 2_153_740_201, 2_153_740_202


def fila(db, tn_order_id: int) -> TnOrderGbpEnvio | None:
    db.expire_all()
    return db.get(TnOrderGbpEnvio, tn_order_id)


class TestApagado:
    def test_off_makes_no_gbp_call_and_writes_nothing(self, db, gbp) -> None:
        pedido_sombra(db, A)

        resumen = run(db, gbp)

        assert resumen.enabled is False
        assert gbp.llamadas() == 0
        assert db.query(TnOrderGbpEnvio).count() == 0

    def test_without_the_tn_channel_user_nothing_is_sent(self, db, gbp, monkeypatch) -> None:
        from app.services.gbp.ws_vendedores import CanalSinCredencial

        def sin_canal(db_, canal):
            raise CanalSinCredencial(canal)

        monkeypatch.setattr(envio, "credencial_de_canal", sin_canal)
        pedido_sombra(db, A)
        encender(db)

        resumen = run(db, gbp)

        assert resumen.skipped == "canal_sin_usuario"
        assert gbp.llamadas() == 0


class TestEnvio:
    def test_a_built_order_is_created_annotated_and_left_in_preparation(self, db, gbp) -> None:
        pedido_sombra(db, A)
        encender(db)

        resumen = run(db, gbp)

        assert resumen.created == 1
        (enviado,) = gbp.cliente.creados
        assert enviado == PedidoGbp(
            bra_id=45,
            cust_id=77,
            st_id=26,
            sm_id=5,
            lineas=(LineaPedido(item_id=10, qty=1, price=Decimal("1000.00")),),
            observacion=f"Orden: 1201  ({A})",
        )
        assert gbp.cliente.credencial.usuario == "ws.tiendanube"
        assert gbp.cliente.anotados == [(7101, f"Orden: 1201  ({A})")]
        assert gbp.cliente.movidos == [(7101, 20)]
        guardada = fila(db, A)
        assert (guardada.state, guardada.soh_id, guardada.ssos_id, guardada.annotation_done, guardada.attempts) == (
            "created",
            7101,
            20,
            True,
            1,
        )

    def test_an_unpaid_order_goes_to_the_commercial_area_and_moves_to_20_once_paid(self, db, gbp) -> None:
        pedido_sombra(db, A, payment_status="pending", paid_at=None)
        encender(db)
        run(db, gbp)
        assert gbp.cliente.movidos == [(7101, 10)]
        assert gbp.cliente.creados[0].st_id == 19

        order = db.get(TnOrder, A)
        order.payment_status, order.paid_at, order.tn_updated_at = "paid", NOW, NOW
        db.flush()
        run_shadow(db, now=NOW)
        run(db, gbp)

        assert gbp.cliente.movidos == [(7101, 10), (7101, 20)]
        assert len(gbp.cliente.creados) == 1
        assert fila(db, A).ssos_id == 20

    def test_the_allowlist_sends_only_its_orders(self, db, gbp) -> None:
        pedido_sombra(db, A)
        pedido_sombra(db, B)
        encender(db, only_orders=[B])

        run(db, gbp)

        assert [p.observacion for p in gbp.cliente.creados] == [f"Orden: 1202  ({B})"]
        assert fila(db, A) is None

    def test_orders_before_send_from_or_too_recent_are_not_sent(self, db, gbp) -> None:
        pedido_sombra(db, A, tn_created_at=NOW - timedelta(days=2))
        pedido_sombra(db, B, tn_created_at=NOW - timedelta(seconds=30))
        encender(db)

        run(db, gbp)

        assert gbp.cliente.creados == []

    def test_old_orders_that_never_go_do_not_crowd_out_new_ones(self, db, gbp, monkeypatch) -> None:
        monkeypatch.setattr(envio, "SCAN_LIMIT", 2)
        for viejo in (2_153_740_301, 2_153_740_302, 2_153_740_303):
            pedido_sombra(db, viejo, tn_created_at=NOW - timedelta(days=5))
        pedido_sombra(db, A)
        encender(db, send_from=NOW - timedelta(days=1))

        run(db, gbp)

        assert [p.observacion for p in gbp.cliente.creados] == [f"Orden: 1201  ({A})"]

    def test_orders_outside_the_allowlist_do_not_crowd_out_its_orders(self, db, gbp, monkeypatch) -> None:
        monkeypatch.setattr(envio, "SCAN_LIMIT", 2)
        for otro in (2_153_740_301, 2_153_740_302, 2_153_740_303):
            pedido_sombra(db, otro, tn_created_at=NOW - timedelta(hours=1))
        pedido_sombra(db, A)
        encender(db, only_orders=[A])

        run(db, gbp)

        assert [p.observacion for p in gbp.cliente.creados] == [f"Orden: 1201  ({A})"]

    def test_review_and_cancelled_orders_are_never_sent(self, db, gbp) -> None:
        pedido_sombra(db, A, lines=((1, 31, "1210.00", 1),))  # variant 31 is `duda`: review
        pedido_sombra(db, B, status="cancelled")
        encender(db)

        run(db, gbp)

        assert gbp.cliente.creados == []
        assert db.get(TnOrderGbp, A).state == "review"

    def test_a_changed_order_waits_for_the_shadow_to_rebuild_it(self, db, gbp) -> None:
        pedido_sombra(db, A)
        db.get(TnOrder, A).tn_updated_at = NOW
        db.flush()
        encender(db)

        run(db, gbp)

        assert gbp.cliente.creados == []

    def test_the_switch_is_read_again_before_each_send(self, db, gbp) -> None:
        pedido_sombra(db, A)
        pedido_sombra(db, B)
        encender(db)
        original = gbp.cliente.crear

        async def crear_y_apagar(pedido):
            soh_id = await original(pedido)
            config.guardar(db, usuario_id=None, enabled=False, only_orders=[], send_from=None, now=NOW)
            return soh_id

        gbp.cliente.crear = crear_y_apagar

        run(db, gbp)

        assert len(gbp.cliente.creados) == 1


class TestNuncaDosVeces:
    def test_an_order_gbps_module_already_created_is_adopted_not_sent(self, db, gbp) -> None:
        pedido_sombra(db, A)
        seed_gbp_order(db, A, soh_id=7001, number=1201, created=NOW - timedelta(minutes=9))
        run_shadow(db, now=NOW)
        encender(db)

        run(db, gbp)

        assert gbp.cliente.creados == []
        assert (fila(db, A).state, fila(db, A).soh_id) == ("gbp_exists", 7001)

    def test_an_order_the_live_lookup_finds_is_adopted_not_sent(self, db, gbp) -> None:
        pedido_sombra(db, A)
        encender(db)
        gbp.encontrados = {A: 7009}

        run(db, gbp)

        assert gbp.cliente.creados == []
        assert (fila(db, A).state, fila(db, A).soh_id) == ("gbp_exists", 7009)

    def test_a_failed_lookup_sends_nothing(self, db, gbp) -> None:
        pedido_sombra(db, A)
        encender(db)
        gbp.lookup_falla = RuntimeError("gbp-parser down")

        resumen = run(db, gbp)

        assert gbp.cliente.creados == []
        assert fila(db, A) is None
        assert resumen.skipped == "lookup_failed"

    def test_a_gbp_parser_error_with_http_200_is_a_failed_lookup_never_no_orders(self, db, gbp) -> None:
        import asyncio

        pedido_sombra(db, A)
        encender(db)

        async def fetch(script, params):
            return [{"error": "No se encontró el tag result"}]

        resumen = asyncio.run(
            envio.run_envio(
                db,
                now=NOW,
                nuevo_cliente=gbp.nuevo_cliente,
                buscar=lambda desde, hasta: lookup.pedidos_en_gbp(desde, hasta, fetch=fetch),
                crear_cliente=gbp.crear_cliente,
            )
        )

        assert gbp.cliente.creados == []
        assert fila(db, A) is None
        assert resumen.skipped == "lookup_failed"

    def test_an_unclear_v5_is_never_resent_and_a_lookup_settles_it(self, db, gbp) -> None:
        pedido_sombra(db, A)
        encender(db)
        gbp.cliente.fallas = [PedidoIncierto("timeout")]

        run(db, gbp)
        assert fila(db, A).state == "uncertain"

        run(db, gbp, now=NOW + timedelta(minutes=10))
        assert len(gbp.cliente.creados) == 1
        assert fila(db, A).state == "uncertain"

        gbp.encontrados = {A: 7055}
        run(db, gbp, now=NOW + timedelta(minutes=20))
        assert len(gbp.cliente.creados) == 1
        guardada = fila(db, A)
        assert (guardada.state, guardada.soh_id) == ("created", 7055)
        assert gbp.cliente.anotados == [(7055, f"Orden: 1201  ({A})")]

    def test_a_claim_left_by_a_dead_run_is_treated_as_uncertain(self, db, gbp) -> None:
        pedido_sombra(db, A)
        encender(db)
        db.add(TnOrderGbpEnvio(tn_order_id=A, state="sending", attempts=1, claimed_at=NOW - timedelta(minutes=30)))
        db.flush()

        run(db, gbp)

        assert gbp.cliente.creados == []
        assert fila(db, A).state == "uncertain"

    def test_an_old_uncertain_order_is_left_for_a_person_and_never_widens_the_lookup(self, db, gbp) -> None:
        pedido_sombra(db, A)
        encender(db, send_from=NOW - timedelta(days=10))
        viejo = NOW - envio.UNCERTAIN_LOOKUP - timedelta(hours=1)
        db.add(TnOrderGbpEnvio(tn_order_id=B, state="uncertain", attempts=1, claimed_at=viejo, error="PedidoIncierto"))
        db.flush()

        run(db, gbp)

        ((desde, _hasta),) = gbp.lookups
        assert desde == NOW - timedelta(minutes=10)  # the new order's date, not the old uncertain one's
        guardada = fila(db, B)
        assert (guardada.state, guardada.error) == ("uncertain", "uncertain_expired")

        gbp.lookups.clear()
        db.query(TnOrderGbpEnvio).filter(TnOrderGbpEnvio.tn_order_id == A).delete()
        db.query(TnOrderGbp).filter(TnOrderGbp.tn_order_id == A).delete()
        db.flush()
        run(db, gbp, now=NOW + timedelta(minutes=5))
        assert gbp.lookups == []  # nothing else open: no GBP read for the expired one

    def test_an_uncertain_order_is_looked_up_from_when_it_was_sent(self, db, gbp) -> None:
        enviado = NOW - timedelta(hours=5)
        db.add(TnOrderGbpEnvio(tn_order_id=B, state="uncertain", attempts=1, claimed_at=enviado))
        db.flush()
        encender(db)

        run(db, gbp)

        assert gbp.lookups == [(enviado, NOW)]

    def test_a_fresh_claim_of_another_run_is_left_alone(self, db, gbp) -> None:
        pedido_sombra(db, A)
        encender(db)
        db.add(TnOrderGbpEnvio(tn_order_id=A, state="sending", attempts=1, claimed_at=NOW - timedelta(minutes=1)))
        db.flush()

        run(db, gbp)

        assert gbp.cliente.creados == []
        assert fila(db, A).state == "sending"

    def test_a_payload_without_lines_is_never_claimed_or_sent(self, db, gbp) -> None:
        pedido_sombra(db, A)
        encender(db)
        sombra = db.get(TnOrderGbp, A)
        sombra.payload = {**sombra.payload, "lines": []}
        db.flush()

        run(db, gbp)

        assert gbp.cliente.creados == []
        guardada = fila(db, A)
        assert (guardada.state, guardada.error) == ("failed", "payload_incomplete")

    def test_a_refusal_is_retried_later_up_to_the_limit(self, db, gbp) -> None:
        pedido_sombra(db, A)
        encender(db)
        gbp.cliente.fallas = [PedidoRechazado("no", codigo=-4)] * envio.MAX_ATTEMPTS

        run(db, gbp)
        guardada = fila(db, A)
        assert (guardada.state, guardada.attempts, guardada.error) == ("failed", 1, "PedidoRechazado -4")

        run(db, gbp, now=NOW + timedelta(minutes=1))
        assert len(gbp.cliente.creados) == 1  # not due yet

        for vuelta in range(1, envio.MAX_ATTEMPTS + 2):
            run(db, gbp, now=NOW + envio.RETRY_AFTER * vuelta + timedelta(minutes=1))
        assert len(gbp.cliente.creados) == envio.MAX_ATTEMPTS
        assert fila(db, A).state == "failed"

    def test_a_failed_annotation_is_retried_without_creating_again(self, db, gbp) -> None:
        pedido_sombra(db, A)
        encender(db)
        gbp.cliente.seguimiento = PedidoRechazado("no")

        run(db, gbp)
        guardada = fila(db, A)
        assert (guardada.state, guardada.annotation_done, guardada.ssos_id) == ("created", False, None)

        gbp.cliente.seguimiento = None
        run(db, gbp, now=NOW + timedelta(minutes=5))
        assert fila(db, A).annotation_done is False  # backing off

        run(db, gbp, now=NOW + envio.RETRY_AFTER + timedelta(minutes=1))
        guardada = fila(db, A)
        assert (guardada.annotation_done, guardada.ssos_id, guardada.follow_up_attempts) == (True, 20, 0)
        assert len(gbp.cliente.creados) == 1


class TestSeguimientos:
    """Review #2829 S1/S2: the state is only moved forward on an order Pricing created, from GBP's current state as the
    live lookup reads it, and a follow-up GBP keeps refusing is backed off and then left for a person."""

    def pagar(self, db) -> None:
        order = db.get(TnOrder, A)
        order.payment_status, order.paid_at, order.tn_updated_at = "paid", NOW, NOW
        db.flush()
        run_shadow(db, now=NOW)

    def test_an_order_a_person_moved_ahead_is_never_moved_back(self, db, gbp) -> None:
        pedido_sombra(db, A, payment_status="pending", paid_at=None)
        encender(db)
        run(db, gbp)
        assert gbp.cliente.movidos == [(7101, 10)]

        gbp.cliente.a_mano(A, 50)  # "Ok para emisión"
        self.pagar(db)
        run(db, gbp, now=NOW + timedelta(minutes=5))

        assert gbp.cliente.movidos == [(7101, 10)]
        assert fila(db, A).ssos_id == 50
        run(db, gbp, now=NOW + timedelta(minutes=10))
        assert gbp.cliente.intentos_seguimiento == 2  # left alone from then on

    def test_an_order_the_lookup_resolved_gets_only_its_missing_annotation_never_a_state(self, db, gbp) -> None:
        pedido_sombra(db, A)
        pedido_sombra(db, B)
        encender(db)
        for tn in (A, B):
            db.add(TnOrderGbpEnvio(tn_order_id=tn, state="uncertain", attempts=1, claimed_at=NOW - timedelta(hours=1)))
        db.flush()
        gbp.encontrados = {A: EnGbp(7055, 50, True), B: EnGbp(7056, 5, False)}

        run(db, gbp)

        assert gbp.cliente.movidos == []
        assert gbp.cliente.anotados == [(7056, f"Orden: {fila_number(db, B)}  ({B})")]
        assert (fila(db, A).state, fila(db, A).ssos_id) == ("created", 50)

    def test_a_follow_up_on_an_order_deleted_in_gbp_backs_off_and_is_then_left_for_a_person(self, db, gbp) -> None:
        pedido_sombra(db, A, payment_status="pending", paid_at=None)
        encender(db)
        run(db, gbp)
        gbp.cliente.borrar(A)
        self.pagar(db)

        momento = NOW
        for _ in range(envio.MAX_FOLLOW_UPS):
            momento += envio.RETRY_AFTER * 2**envio.MAX_FOLLOW_UPS
            run(db, gbp, now=momento)
        run(db, gbp, now=momento + timedelta(days=1))

        assert gbp.cliente.movidos == [(7101, 10)]
        guardada = fila(db, A)
        assert (guardada.follow_up_attempts, guardada.error) == (envio.MAX_FOLLOW_UPS, "follow_up_expired")

    def test_turning_it_off_between_the_annotation_and_the_state_stops_the_state(self, db, gbp, monkeypatch) -> None:
        pedido_sombra(db, A)
        encender(db)
        anotar = gbp.cliente.anotar

        async def anotar_y_apagar(soh_id, anotacion):
            await anotar(soh_id, anotacion)
            config.guardar(db, usuario_id=None, enabled=False, only_orders=[], send_from=None, now=NOW)

        monkeypatch.setattr(gbp.cliente, "anotar", anotar_y_apagar)
        run(db, gbp)

        assert (len(gbp.cliente.anotados), gbp.cliente.movidos) == (1, [])
        monkeypatch.setattr(gbp.cliente, "anotar", anotar)
        encender(db)
        run(db, gbp, now=NOW + timedelta(minutes=5))
        assert (len(gbp.cliente.anotados), len(gbp.cliente.movidos)) == (1, 1)  # only the state was left

    def test_follow_ups_stop_when_the_run_has_no_time_left(self, db, gbp) -> None:
        pedido_sombra(db, A)
        pedido_sombra(db, B)
        encender(db)

        resumen = run(db, gbp, keep_going=lambda: gbp.cliente.intentos_seguimiento == 0)

        assert (resumen.created, resumen.follow_ups) == (2, 1)
        assert run(db, gbp, now=NOW + timedelta(minutes=5)).follow_ups == 1  # the next run takes the other one

    def test_a_follow_up_gbp_refuses_is_retried_with_growing_waits_then_left_for_a_person(self, db, gbp) -> None:
        pedido_sombra(db, A)
        encender(db)
        gbp.cliente.seguimiento = PedidoRechazado("no")
        run(db, gbp)
        assert fila(db, A).follow_up_attempts == 1

        run(db, gbp, now=NOW + envio.RETRY_AFTER + timedelta(minutes=1))
        assert fila(db, A).follow_up_attempts == 2
        run(db, gbp, now=NOW + envio.RETRY_AFTER * 2 + timedelta(minutes=1))
        assert fila(db, A).follow_up_attempts == 2  # the second wait is longer

        for horas in range(1, 48):
            run(db, gbp, now=NOW + timedelta(hours=horas))
        guardada = fila(db, A)
        assert (guardada.follow_up_attempts, guardada.error) == (envio.MAX_FOLLOW_UPS, "follow_up_expired")
        intentos = gbp.cliente.intentos_seguimiento
        run(db, gbp, now=NOW + timedelta(days=5))
        assert gbp.cliente.intentos_seguimiento == intentos


def fila_number(db, tn_order_id: int) -> int:
    return db.get(TnOrder, tn_order_id).number


class TestClienteNuevo:
    def test_a_customer_gbp_refuses_is_counted_then_left_for_a_person_until_it_has_one(self, db, gbp) -> None:
        # Review #2829 S3: `gbp_rechazo` is a real GBP alta call; it is not repeated forever.
        pedido_sombra(db, A, cliente_id=None, cliente_match_source="none", billing_document_type="dni")
        encender(db)
        gbp.alta_resultado = ClienteTnError("gbp_rechazo")

        for vuelta in range(envio.MAX_ATTEMPTS + 2):
            run(db, gbp, now=NOW + vuelta * (envio.RETRY_AFTER + timedelta(minutes=1)))

        assert len(gbp.altas) == envio.MAX_ATTEMPTS
        guardada = fila(db, A)
        assert (guardada.state, guardada.error, guardada.attempts) == ("failed", "customer_gbp_rechazo", 0)

        order = db.get(TnOrder, A)
        order.cliente_id, order.cliente_match_source = 77, "manual"
        order.tn_updated_at = order.tn_updated_at + timedelta(seconds=5)
        db.flush()
        run_shadow(db, now=NOW + timedelta(hours=2))
        run(db, gbp, now=NOW + timedelta(hours=2))

        assert len(gbp.cliente.creados) == 1
        assert fila(db, A).state == "created"

    def test_a_dni_buyer_without_customer_is_created_first_and_its_order_waits_for_the_rebuild(self, db, gbp) -> None:
        pedido_sombra(db, A, cliente_id=None, cliente_match_source="none", billing_document_type="dni")
        encender(db)

        resumen = run(db, gbp)

        assert gbp.altas == [A]
        assert resumen.customers == 1
        assert gbp.cliente.creados == []
        assert gbp.alta_sm == [CANAL_SM_ID]

    def test_a_failed_customer_create_is_recorded_and_retried_later(self, db, gbp) -> None:
        from app.services.tn_pedidos_gbp.cliente_tn import ClienteTnError

        pedido_sombra(db, A, cliente_id=None, cliente_match_source="none", billing_document_type="dni")
        encender(db)
        gbp.alta_resultado = ClienteTnError("customer_alta_disabled")

        run(db, gbp)
        guardada = fila(db, A)
        assert (guardada.state, guardada.error) == ("failed", "customer_alta_disabled")
        assert gbp.cliente.creados == []

        run(db, gbp, now=NOW + timedelta(minutes=1))
        assert gbp.altas == [A]

    def test_an_unexpected_customer_failure_stops_only_its_order(self, db, gbp, caplog) -> None:
        pedido_sombra(db, A, cliente_id=None, cliente_match_source="none", billing_document_type="dni")
        pedido_sombra(db, B, tn_created_at=NOW - timedelta(minutes=5))
        encender(db)
        gbp.alta_resultado = RuntimeError("Persona Inventada")

        resumen = run(db, gbp)

        assert (resumen.failed, resumen.created) == (1, 1)
        guardada = fila(db, A)
        assert (guardada.state, guardada.error, guardada.attempts) == ("failed", "customer_error", 0)
        assert guardada.next_attempt_at is not None
        assert fila(db, B).state == "created"
        assert "Persona Inventada" not in caplog.text

    def test_customer_failures_never_use_up_the_orders_attempts(self, db, gbp) -> None:
        from app.services.tn_pedidos_gbp.cliente_tn import ClienteTnError

        pedido_sombra(db, A, cliente_id=None, cliente_match_source="none", billing_document_type="dni")
        encender(db)
        gbp.alta_resultado = ClienteTnError("customer_alta_disabled")

        for vuelta in range(envio.MAX_ATTEMPTS + 2):
            run(db, gbp, now=NOW + vuelta * (envio.RETRY_AFTER + timedelta(minutes=1)))

        assert len(gbp.altas) == envio.MAX_ATTEMPTS + 2  # still retried while the alta is off
        guardada = fila(db, A)
        assert (guardada.state, guardada.attempts, guardada.error) == ("failed", 0, "customer_alta_disabled")

    def test_a_cuit_buyer_without_customer_is_created_from_arca(self, db, gbp) -> None:
        pedido_sombra(db, A, cliente_id=None, cliente_match_source="none", billing_document_type="cuit")
        encender(db)

        resumen = run(db, gbp)

        assert gbp.altas == [A] and gbp.alta_sm == [CANAL_SM_ID]
        assert resumen.customers == 1 and gbp.cliente.creados == []

    def test_a_cuit_arca_does_not_know_is_left_for_a_person_until_it_has_a_customer(self, db, gbp) -> None:
        from app.services.tn_pedidos_gbp.cliente_tn import ClienteTnError

        pedido_sombra(db, A, cliente_id=None, cliente_match_source="none", billing_document_type="cuit")
        encender(db)
        gbp.alta_resultado = ClienteTnError("sin_persona_arca")

        run(db, gbp)
        run(db, gbp, now=NOW + envio.RETRY_AFTER + timedelta(minutes=1))

        assert gbp.altas == [A]  # asked once: ARCA's answer does not change by asking again
        guardada = fila(db, A)
        assert (guardada.state, guardada.error) == ("failed", "sin_persona_arca")

        # A person loads the customer: the order is linked and the shadow builds it with it.
        order = db.get(TnOrder, A)
        order.cliente_id, order.cliente_match_source = 77, "manual"
        order.tn_updated_at = order.tn_updated_at + timedelta(seconds=5)
        db.flush()
        run_shadow(db, now=NOW + envio.RETRY_AFTER + timedelta(minutes=2))
        run(db, gbp, now=NOW + envio.RETRY_AFTER + timedelta(minutes=3))

        assert len(gbp.cliente.creados) == 1
        assert fila(db, A).state == "created"

    def test_an_arca_outage_is_retried(self, db, gbp) -> None:
        from app.services.tn_pedidos_gbp.cliente_tn import ClienteTnError

        pedido_sombra(db, A, cliente_id=None, cliente_match_source="none", billing_document_type="cuit")
        encender(db)
        gbp.alta_resultado = ClienteTnError("error_arca")

        run(db, gbp)
        run(db, gbp, now=NOW + envio.RETRY_AFTER + timedelta(minutes=1))

        assert gbp.altas == [A, A]
