"""The GBP sale-order client (tn-pedidos-gbp S3): GUID, one item call per line with keep-alive, V5, then annotation and
state. GBP is never called: the transport is a fake that answers per method. Every value is invented.

What the caller relies on:
- anything that fails BEFORE V5 is `PedidoRechazado`: nothing was created (a GUID transaction that is never closed
  expires in GBP), so it may be tried again;
- V5 without a clear answer (transport error, fault, no numeric result) is `PedidoIncierto`: never resent blindly;
- V5 answering 0 or less is `PedidoRechazado` with GBP's code.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal

import httpx
import pytest

from app.api.endpoints import gbp_parser
from app.services.gbp import pedidos
from app.services.gbp.credencial import CredencialGbp
from app.services.gbp.pedidos import (
    ClientePedidosGbp,
    LineaPedido,
    PedidoGbp,
    PedidoIncierto,
    PedidoRechazado,
)

GUID = "4f1c2a90-0000-4000-8000-000000000001"


def credencial() -> CredencialGbp:
    # Built at runtime: no literal beside a password (GitGuardian, #2733).
    return CredencialGbp("ws_tienda_nube", "x" * 12)


def respuesta(metodo: str, valor: object) -> str:
    return (
        '<?xml version="1.0"?><soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body>'
        f'<{metodo}Response xmlns="http://microsoft.com/webservices/"><{metodo}Result>{valor}</{metodo}Result>'
        f"</{metodo}Response></soap:Body></soap:Envelope>"
    )


FAULT = (
    '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body><soap:Fault>'
    "<faultstring>Server was unable to process request.</faultstring></soap:Fault></soap:Body></soap:Envelope>"
)


class FakeGbp:
    """Answers each method with `answers[method]` (a value, an exception to raise, or a callable)."""

    def __init__(self, **answers):
        self.answers = {
            "Identifier_funGetData": GUID,
            "Item_funInsertData_withPrice": 1,
            "SaleOrder_updateIsEditing": 1,
            "wsSaleOrder_funInsertSaleOrderV5": 7001,
            "wsSaleOrder_funUpdateDeliveryAddressAndInternalAnnotation": 1,
            "wsSaleOrder_funUpdateSSOS_ID": 1,
        }
        self.answers.update(answers)
        self.calls: list[tuple[str, dict[str, str]]] = []

    async def __call__(self, metodo: str, parametros: list[tuple[str, object]]) -> str:
        self.calls.append((metodo, {nombre: pedidos._texto(valor) for nombre, valor in parametros}))
        answer = self.answers[metodo]
        if isinstance(answer, BaseException):
            raise answer
        if callable(answer):
            answer = answer()
        if isinstance(answer, str) and answer.startswith("<"):
            return answer
        return respuesta(metodo, answer)

    def methods(self) -> list[str]:
        return [metodo for metodo, _ in self.calls]


def pedido(**over) -> PedidoGbp:
    base = {
        "bra_id": 45,
        "cust_id": 77,
        "st_id": 26,
        "sm_id": 5,
        "lineas": (
            LineaPedido(item_id=10, qty=2, price=Decimal("826.45")),
            LineaPedido(item_id=2954, qty=-1, price=Decimal("82.64")),
        ),
        "observacion": "Orden: 1001  (2153740153)",
    }
    base.update(over)
    return PedidoGbp(**base)


class Reloj:
    """A clock that moves `paso` seconds on every read."""

    def __init__(self, paso: float = 0.0):
        self.ahora, self.paso = 0.0, paso

    def __call__(self) -> float:
        self.ahora += self.paso
        return self.ahora


class TestCrear:
    def test_guid_then_one_item_call_per_line_then_v5_and_the_new_soh_id(self) -> None:
        gbp = FakeGbp()

        soh_id = asyncio.run(ClientePedidosGbp(credencial(), enviar=gbp, reloj=Reloj()).crear(pedido()))

        assert soh_id == 7001
        assert gbp.methods() == [
            "Identifier_funGetData",
            "Item_funInsertData_withPrice",
            "Item_funInsertData_withPrice",
            "wsSaleOrder_funInsertSaleOrderV5",
        ]
        assert gbp.calls[1][1] == {
            "pGuid": GUID,
            "pStor": "1",
            "pItem": "10",
            "pPrli": "10",
            "pQty": "2",
            "pPrice": "826.45",
            "pCurrID": "1",
        }
        assert gbp.calls[2][1]["pQty"] == "-1" and gbp.calls[2][1]["pItem"] == "2954"
        assert gbp.calls[3][1] == {
            "pGuid": GUID,
            "intBra_ID": "45",
            "intCust_Id": "77",
            "intSt_ID": "26",
            "intSm_ID": "5",
            "intDL_Id": "0",
            "intDisc_Id": "0",
            "intCcp_id": "0",
            "strSOH_Observation1": "Orden: 1001  (2153740153)",
            "strSOH_Observation2": "",
            "strSOH_Observation3": "",
            "strSOH_Observation4": "",
            "bolIsCreditNote": "false",
        }

    def test_keep_alive_when_25_seconds_passed_since_the_last_call(self) -> None:
        gbp = FakeGbp()

        asyncio.run(ClientePedidosGbp(credencial(), enviar=gbp, reloj=Reloj(paso=30)).crear(pedido()))

        assert gbp.methods() == [
            "Identifier_funGetData",
            "SaleOrder_updateIsEditing",
            "Item_funInsertData_withPrice",
            "SaleOrder_updateIsEditing",
            "Item_funInsertData_withPrice",
            "SaleOrder_updateIsEditing",
            "wsSaleOrder_funInsertSaleOrderV5",
        ]
        assert {params["pGuid"] for metodo, params in gbp.calls if metodo == "SaleOrder_updateIsEditing"} == {GUID}

    @pytest.mark.parametrize("guid", ["", "-1", FAULT])
    def test_no_guid_is_a_refusal_and_nothing_else_is_called(self, guid) -> None:
        gbp = FakeGbp(Identifier_funGetData=guid)

        with pytest.raises(PedidoRechazado):
            asyncio.run(ClientePedidosGbp(credencial(), enviar=gbp, reloj=Reloj()).crear(pedido()))

        assert gbp.methods() == ["Identifier_funGetData"]

    @pytest.mark.parametrize("falla", [httpx.ReadTimeout("t"), "-2", FAULT])
    def test_a_failed_item_is_a_refusal_and_v5_is_never_called(self, falla) -> None:
        gbp = FakeGbp(Item_funInsertData_withPrice=falla)

        with pytest.raises(PedidoRechazado):
            asyncio.run(ClientePedidosGbp(credencial(), enviar=gbp, reloj=Reloj()).crear(pedido()))

        assert "wsSaleOrder_funInsertSaleOrderV5" not in gbp.methods()

    @pytest.mark.parametrize("falla", [httpx.ReadTimeout("t"), httpx.ConnectError("c"), FAULT, "", "OK"])
    def test_v5_without_a_clear_answer_is_uncertain(self, falla) -> None:
        gbp = FakeGbp(wsSaleOrder_funInsertSaleOrderV5=falla)

        with pytest.raises(PedidoIncierto):
            asyncio.run(ClientePedidosGbp(credencial(), enviar=gbp, reloj=Reloj()).crear(pedido()))

    @pytest.mark.parametrize("codigo", [0, -3])
    def test_v5_answering_zero_or_less_is_a_refusal_with_the_code(self, codigo) -> None:
        gbp = FakeGbp(wsSaleOrder_funInsertSaleOrderV5=codigo)

        with pytest.raises(PedidoRechazado) as error:
            asyncio.run(ClientePedidosGbp(credencial(), enviar=gbp, reloj=Reloj()).crear(pedido()))

        assert error.value.codigo == codigo

    def test_an_order_without_lines_is_never_sent(self) -> None:
        gbp = FakeGbp()

        with pytest.raises(ValueError):
            asyncio.run(ClientePedidosGbp(credencial(), enviar=gbp, reloj=Reloj()).crear(pedido(lineas=())))

        assert gbp.calls == []


class TestDespues:
    def test_annotation_goes_to_the_saved_order(self) -> None:
        gbp = FakeGbp()

        asyncio.run(ClientePedidosGbp(credencial(), enviar=gbp).anotar(7001, "Orden: 1001  (2153740153)"))

        assert gbp.calls == [
            (
                "wsSaleOrder_funUpdateDeliveryAddressAndInternalAnnotation",
                {"intSOH_ID": "7001", "strDeliveryAddress": "", "strInternalAnnotation": "Orden: 1001  (2153740153)"},
            )
        ]

    def test_state_change(self) -> None:
        gbp = FakeGbp()

        asyncio.run(ClientePedidosGbp(credencial(), enviar=gbp).mover_estado(7001, 10))

        assert gbp.calls == [("wsSaleOrder_funUpdateSSOS_ID", {"intSOH_ID": "7001", "intSSOS_ID": "10"})]

    @pytest.mark.parametrize("falla", [httpx.ReadTimeout("t"), "-1", FAULT])
    def test_a_failed_follow_up_raises_a_refusal(self, falla) -> None:
        gbp = FakeGbp(wsSaleOrder_funUpdateSSOS_ID=falla)

        with pytest.raises(PedidoRechazado):
            asyncio.run(ClientePedidosGbp(credencial(), enviar=gbp).mover_estado(7001, 20))


class TestTransporte:
    """The default transport: the channel's WS user logs in (through wsBasicQuery, as every GBP login), and each call
    goes to wsSaleOrder.asmx with that user's token in a `wsSaleOrderHeader`."""

    @pytest.fixture()
    def http(self, monkeypatch):
        enviados: list[dict] = []
        respuestas: list[str] = []

        async def post(url, cuerpo, accion, timeout):
            enviados.append({"url": url, "cuerpo": cuerpo, "accion": accion})
            return respuestas.pop(0)

        logins: list[CredencialGbp] = []

        async def login(cred=None):
            logins.append(cred)
            return f"token-{len(logins)}"

        monkeypatch.setattr(pedidos, "_post", post)
        monkeypatch.setattr(gbp_parser, "authenticate_user", login)
        monkeypatch.setattr(gbp_parser, "token_de", lambda cred: None)
        return enviados, respuestas, logins

    def test_envelope_url_action_and_escaped_text(self, http) -> None:
        enviados, respuestas, logins = http
        respuestas.append(respuesta("wsSaleOrder_funUpdateDeliveryAddressAndInternalAnnotation", 1))

        asyncio.run(ClientePedidosGbp(credencial()).anotar(7001, "Orden: <1> & (2)"))

        (envio,) = enviados
        assert envio["url"].endswith("/wsSaleOrder.asmx")
        assert (
            envio["accion"]
            == "http://microsoft.com/webservices/wsSaleOrder_funUpdateDeliveryAddressAndInternalAnnotation"
        )
        assert "<wsSaleOrderHeader" in envio["cuerpo"] and "<pAuthenticatedToken>token-1<" in envio["cuerpo"]
        assert "<pUsername>ws_tienda_nube</pUsername>" in envio["cuerpo"]
        assert "Orden: &lt;1&gt; &amp; (2)" in envio["cuerpo"]
        assert logins == [credencial()]

    def test_an_expired_token_logs_in_again_once(self, http) -> None:
        enviados, respuestas, logins = http
        respuestas += ["TOKEN Expired", respuesta("wsSaleOrder_funUpdateSSOS_ID", 1)]

        asyncio.run(ClientePedidosGbp(credencial()).mover_estado(7001, 20))

        assert len(enviados) == 2 and len(logins) == 2
        assert "<pAuthenticatedToken>token-2<" in enviados[1]["cuerpo"]
