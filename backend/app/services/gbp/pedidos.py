"""Create a sale order in GBP through `wsSaleOrder.asmx` (tn-pedidos-gbp S3). Pricing's first order write to GBP; GBP
has no sandbox, so every successful call creates a real order.

The order is a stateful transaction (GBP docs, `~/GBP/RESUMEN.md` §12):
1. `Identifier_funGetData()` gives the GUID of the transaction.
2. `Item_funInsertData_withPrice` once per line (store, item, price list, qty, price without IVA, currency).
3. `SaleOrder_updateIsEditing(pGuid)` keeps the lines alive: without a call every ~30 s GBP drops them. It is sent
   before a call when `KEEPALIVE_SEGUNDOS` passed since the last one.
4. `wsSaleOrder_funInsertSaleOrderV5` closes it with branch, customer, sale condition, seller and the 4 observations,
   and answers the new `soh_id`.
Then, on the saved order: `wsSaleOrder_funUpdateDeliveryAddressAndInternalAnnotation` (the annotation GBP's TN module
writes) and `wsSaleOrder_funUpdateSSOS_ID` (the order state).

Outcomes the caller must keep apart, so an order is never created twice:
- `PedidoRechazado`: nothing was created. Any failure before V5 (an unclosed GUID transaction expires in GBP), or V5
  answering 0 or less (`codigo`).
- `PedidoIncierto`: V5 was sent but its answer is unclear (transport error, SOAP fault, no numeric result). GBP may
  have created the order: the caller looks it up in GBP and never resends it blindly.

The WSDL of wsSaleOrder was not saved (the return values of the item and V5 calls come from GBP's docs), so anything
not clearly a success before V5 counts as a refusal, and anything not clearly a number on V5 as uncertain.

Logins use the WS user given (the TN channel's, from the WS panel), through wsBasicQuery's `AuthenticateUser`, as every
GBP login in Pricing. Logs carry ids only, never the credential.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from xml.sax.saxutils import escape as xml_escape

import httpx

from app.api.endpoints import gbp_parser
from app.services.gbp.credencial import CredencialGbp

logger = logging.getLogger(__name__)

SOAP_URL = gbp_parser.SOAP_URL.rsplit("/", 1)[0] + "/wsSaleOrder.asmx"
NAMESPACE = "http://microsoft.com/webservices/"
TIMEOUT_SEGUNDOS = 60.0
# GBP drops the lines of a transaction not touched for ~30 s.
KEEPALIVE_SEGUNDOS = 25.0

STOR_ID = 1
PRLI_ID = 10
CURR_ID = 1

_FAULT = re.compile(r"<(?:\w+:)?Fault[\s>]")

# (method, ordered parameters) -> GBP's raw answer
Enviar = Callable[[str, Sequence[tuple[str, object]]], Awaitable[str]]


class PedidoRechazado(RuntimeError):
    """GBP did not create the order (or refused a follow-up call). `codigo` is GBP's answer when it gave one."""

    def __init__(self, mensaje: str, codigo: int | None = None):
        super().__init__(mensaje)
        self.codigo = codigo


class PedidoIncierto(RuntimeError):
    """V5 was sent and its outcome is unknown: look the order up in GBP before anything else."""


@dataclass(frozen=True)
class LineaPedido:
    item_id: int
    qty: int
    price: Decimal  # without IVA, as GBP's TN module sends it
    stor_id: int = STOR_ID
    prli_id: int = PRLI_ID
    curr_id: int = CURR_ID


@dataclass(frozen=True)
class PedidoGbp:
    bra_id: int
    cust_id: int
    st_id: int
    sm_id: int
    lineas: tuple[LineaPedido, ...]
    # Observation 1: the TN order's marker, so a lookup finds the order even if the annotation call never ran.
    observacion: str


def _texto(valor: object) -> str:
    if valor is None:
        return ""
    if isinstance(valor, bool):
        return "true" if valor else "false"
    return xml_escape(str(valor))


def _resultado(metodo: str, respuesta: str) -> str | None:
    """The text of `<metodo>Result>`, or None when there is none (or GBP answered a SOAP fault)."""
    if _FAULT.search(respuesta):
        return None
    encontrado = re.search(rf"<{metodo}Result>\s*(.*?)\s*</{metodo}Result>", respuesta, re.S)
    return encontrado.group(1) if encontrado else None


def _entero(texto: str | None) -> int | None:
    return int(texto) if texto is not None and re.fullmatch(r"-?\d+", texto) else None


async def _post(url: str, cuerpo: str, accion: str, timeout: float) -> str:
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            url, content=cuerpo, headers={"Content-Type": "text/xml; charset=utf-8", "SOAPAction": accion}
        )
    return response.text


def _sobre(credencial: CredencialGbp, token: str, metodo: str, parametros: Sequence[tuple[str, object]]) -> str:
    campos = "".join(f"<{nombre}>{_texto(valor)}</{nombre}>" for nombre, valor in parametros)
    return f"""<?xml version="1.0" encoding="utf-8"?>
<soap:Envelope xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:xsd="http://www.w3.org/2001/XMLSchema"
               xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
  <soap:Header>
    <wsSaleOrderHeader xmlns="{NAMESPACE}">
      {gbp_parser._encabezado_login(credencial)}
      <pCompany>{gbp_parser.P_COMPANY}</pCompany>
      <pWebWervice>{gbp_parser.P_WEBWS}</pWebWervice>
      <pAuthenticatedToken>{xml_escape(token)}</pAuthenticatedToken>
    </wsSaleOrderHeader>
  </soap:Header>
  <soap:Body><{metodo} xmlns="{NAMESPACE}">{campos}</{metodo}></soap:Body>
</soap:Envelope>"""


def transporte(credencial: CredencialGbp) -> Enviar:
    """The real wsSaleOrder transport for this WS user: login (its cached token first), the call, and one new login
    when GBP answers that the token expired (GBP did not run the call then)."""

    async def enviar(metodo: str, parametros: Sequence[tuple[str, object]]) -> str:
        token = gbp_parser.token_de(credencial) or await gbp_parser.authenticate_user(credencial)
        accion = NAMESPACE + metodo
        respuesta = await _post(SOAP_URL, _sobre(credencial, token, metodo, parametros), accion, TIMEOUT_SEGUNDOS)
        if "TOKEN Expired" in respuesta:
            token = await gbp_parser.authenticate_user(credencial)
            respuesta = await _post(SOAP_URL, _sobre(credencial, token, metodo, parametros), accion, TIMEOUT_SEGUNDOS)
        return respuesta

    return enviar


class ClientePedidosGbp:
    """One WS user's sale-order calls. `enviar` and `reloj` are replaceable for tests."""

    def __init__(
        self, credencial: CredencialGbp, *, enviar: Enviar | None = None, reloj: Callable[[], float] = time.monotonic
    ):
        self._enviar = enviar or transporte(credencial)
        self._reloj = reloj
        self._ultimo = 0.0

    async def _llamar(self, metodo: str, parametros: Sequence[tuple[str, object]]) -> str:
        try:
            return await self._enviar(metodo, parametros)
        finally:
            self._ultimo = self._reloj()

    async def _antes_de_rechazo(self, metodo: str, parametros: Sequence[tuple[str, object]]) -> str:
        """A call before V5 (or a follow-up on a saved order): any failure means nothing was done."""
        try:
            respuesta = await self._llamar(metodo, parametros)
        except (httpx.HTTPError, gbp_parser.GbpLoginFallido) as error:
            raise PedidoRechazado(f"GBP no respondió a {metodo} ({type(error).__name__}).") from error
        resultado = _resultado(metodo, respuesta)
        codigo = _entero(resultado)
        if resultado in (None, "") or (codigo is not None and codigo < 0):
            raise PedidoRechazado(f"GBP rechazó {metodo}.", codigo=codigo)
        return resultado

    async def _seguir_vivo(self, guid: str) -> None:
        if self._reloj() - self._ultimo >= KEEPALIVE_SEGUNDOS:
            await self._antes_de_rechazo("SaleOrder_updateIsEditing", [("pGuid", guid)])

    async def crear(self, pedido: PedidoGbp) -> int:
        """Create the order and return its `soh_id`. See the module docstring for the outcomes."""
        if not pedido.lineas:
            raise ValueError("Un pedido sin líneas no se manda a GBP.")
        guid = await self._antes_de_rechazo("Identifier_funGetData", [])
        for linea in pedido.lineas:
            await self._seguir_vivo(guid)
            await self._antes_de_rechazo(
                "Item_funInsertData_withPrice",
                [
                    ("pGuid", guid),
                    ("pStor", linea.stor_id),
                    ("pItem", linea.item_id),
                    ("pPrli", linea.prli_id),
                    ("pQty", linea.qty),
                    ("pPrice", format(linea.price, "f")),
                    ("pCurrID", linea.curr_id),
                ],
            )
        await self._seguir_vivo(guid)
        metodo = "wsSaleOrder_funInsertSaleOrderV5"
        try:
            respuesta = await self._llamar(
                metodo,
                [
                    ("pGuid", guid),
                    ("intBra_ID", pedido.bra_id),
                    ("intCust_Id", pedido.cust_id),
                    ("intSt_ID", pedido.st_id),
                    ("intSm_ID", pedido.sm_id),
                    ("intDL_Id", 0),
                    ("intDisc_Id", 0),
                    ("intCcp_id", 0),
                    ("strSOH_Observation1", pedido.observacion),
                    ("strSOH_Observation2", None),
                    ("strSOH_Observation3", None),
                    ("strSOH_Observation4", None),
                    ("bolIsCreditNote", False),
                ],
            )
        except (httpx.HTTPError, gbp_parser.GbpLoginFallido) as error:
            raise PedidoIncierto(f"GBP no respondió al grabar el pedido ({type(error).__name__}).") from error
        codigo = _entero(_resultado(metodo, respuesta))
        if codigo is None:
            raise PedidoIncierto("GBP respondió sin número de pedido: no se sabe si lo grabó.")
        if codigo <= 0:
            logger.warning("GBP pedido: V5 refused with code %s (bra %s)", codigo, pedido.bra_id)
            raise PedidoRechazado(f"GBP no grabó el pedido (código {codigo}).", codigo=codigo)
        logger.info("GBP pedido: created soh_id %s (bra %s)", codigo, pedido.bra_id)
        return codigo

    async def anotar(self, soh_id: int, anotacion: str) -> None:
        """The internal annotation of a saved order (the delivery address is left empty, as for a new order)."""
        await self._antes_de_rechazo(
            "wsSaleOrder_funUpdateDeliveryAddressAndInternalAnnotation",
            [("intSOH_ID", soh_id), ("strDeliveryAddress", None), ("strInternalAnnotation", anotacion)],
        )

    async def mover_estado(self, soh_id: int, ssos_id: int) -> None:
        """Set the state of a saved order (10 Área Comercial, 20 En Preparación)."""
        await self._antes_de_rechazo("wsSaleOrder_funUpdateSSOS_ID", [("intSOH_ID", soh_id), ("intSSOS_ID", ssos_id)])
