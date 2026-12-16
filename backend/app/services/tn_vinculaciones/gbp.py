"""Read GBP's Tienda Nube links (`tbTiendaNube_ItemsRelations`) with the JSON-format script `scriptTiendaNubeItems`.

Calls the script directly through `gbp_parser`'s SOAP helpers (the way `app.services.gbp.clientes` and
`fetch_gbp_report_78` do), never through the HTTP endpoint. Parameters go as JSON: `{"itemID": n}` or `{}`.

Field meanings (confirmed on prod, 16/12): `tnr_id` = TN product, `tnr_variationID` = TN variant, `tnr_relationID` =
GBP's own row id, `item_id` = GBP item, `tnr_last*` = the last values GBP pushed to TN. `tnr_lastExchange`,
`tnr_LastErrorDescription` (TN's response body, not an error) and `item_id4ABM` are ignored.

Values may arrive as native JSON types or as strings ("True", "1", "237252.07"). Any other answer raises
`ErrorLecturaGbp`; nothing is ever logged from the SOAP exchange (it carries the credentials).
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from xml.sax.saxutils import escape as xml_escape

import httpx
from fastapi import HTTPException

from app.api.endpoints import gbp_parser

logger = logging.getLogger(__name__)

SCRIPT = "scriptTiendaNubeItems"
TIMEOUT_SEGUNDOS = 120.0
_VERDADERO = {"true", "1"}
_FALSO = {"false", "0", ""}


class ErrorLecturaGbp(Exception):
    """GBP did not answer, or answered something that is not the list of TN links."""


@dataclass(frozen=True)
class RelacionGbp:
    """One GBP TN link: a TN variant and the GBP item GBP pushes to it."""

    tn_product_id: int
    tn_variant_id: int
    gbp_relation_id: int | None
    item_id: int
    last_price: Decimal | None
    last_promo: Decimal | None
    last_stock: Decimal | None
    last_update: datetime | None
    disabled: bool


def _error(detalle: str) -> ErrorLecturaGbp:
    return ErrorLecturaGbp(f"{SCRIPT}: {detalle}")


def _entero(fila: dict, campo: str, *, requerido: bool = True) -> int | None:
    valor = fila.get(campo)
    if valor is None or valor == "":
        if requerido:
            raise _error(f"falta {campo}")
        return None
    if isinstance(valor, int) and not isinstance(valor, bool):
        return valor
    if isinstance(valor, float) and valor.is_integer():
        return int(valor)
    if isinstance(valor, str) and re.fullmatch(r"-?\d+", valor.strip()):
        return int(valor.strip())
    raise _error(f"{campo} no es un entero")


def _decimal(fila: dict, campo: str) -> Decimal | None:
    valor = fila.get(campo)
    if valor is None or valor == "":
        return None
    if isinstance(valor, bool):
        raise _error(f"{campo} no es un número")
    try:
        numero = Decimal(str(valor).strip())
    except InvalidOperation as exc:
        raise _error(f"{campo} no es un número") from exc
    if not numero.is_finite():
        raise _error(f"{campo} no es un número")
    return numero


def _booleano(fila: dict, campo: str) -> bool:
    valor = fila.get(campo)
    if valor is None or isinstance(valor, bool):
        return bool(valor)
    texto = str(valor).strip().lower()
    if texto in _VERDADERO:
        return True
    if texto in _FALSO:
        return False
    raise _error(f"{campo} no es un booleano")


def _fecha(fila: dict, campo: str) -> datetime | None:
    valor = fila.get(campo)
    if valor is None or valor == "":
        return None
    try:
        fecha = datetime.fromisoformat(str(valor).strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise _error(f"{campo} no es una fecha") from exc
    # Stored naive, as GBP writes it; an explicit offset is normalized to UTC first.
    return fecha.astimezone(UTC).replace(tzinfo=None) if fecha.tzinfo else fecha


def _relacion(fila: Any) -> RelacionGbp:
    if not isinstance(fila, dict):
        raise _error("una fila no es un objeto")
    return RelacionGbp(
        tn_product_id=_entero(fila, "tnr_id"),
        tn_variant_id=_entero(fila, "tnr_variationID"),
        gbp_relation_id=_entero(fila, "tnr_relationID", requerido=False),
        item_id=_entero(fila, "item_id"),
        last_price=_decimal(fila, "tnr_lastPrice"),
        last_promo=_decimal(fila, "tnr_lastPromotionalPrice"),
        last_stock=_decimal(fila, "tnr_lastStock"),
        last_update=_fecha(fila, "tnr_LastUpdate"),
        disabled=_booleano(fila, "tnr_disabled"),
    )


def _filas(datos: Any) -> list:
    """The rows of `parse_soap_response`'s answer, or an error for any other shape."""
    if not isinstance(datos, list):
        raise _error("la respuesta no es una lista")
    if len(datos) == 1 and isinstance(datos[0], dict) and set(datos[0]) <= {"raw", "error"}:
        # parse_soap_response's fallbacks: an empty result (FOR JSON of no rows) or something it could not read.
        if "raw" in datos[0] and not str(datos[0]["raw"]).strip():
            return []
        raise _error("respuesta inesperada de GBP")
    return datos


async def _llamar(cuerpo: str, accion: str, token: str) -> str:
    try:
        return await gbp_parser.call_soap_service(cuerpo, accion, token, timeout=TIMEOUT_SEGUNDOS)
    except httpx.HTTPError as exc:
        raise _error(f"GBP no respondió ({type(exc).__name__})") from exc


async def leer_relaciones_gbp(item_id: int | None = None) -> list[RelacionGbp]:
    """GBP's TN links, all of them or only `item_id`'s."""
    parametros = {} if item_id is None else {"itemID": item_id}
    conf = gbp_parser.OPERATION_CONFIG["wsGBPScriptExecute4Dataset"]
    cuerpo = conf["template"].format(strScriptLabel=SCRIPT, strJSonParameters=xml_escape(json.dumps(parametros)))
    try:
        token = gbp_parser._token_cache.get("token") or await gbp_parser.authenticate_user()
        respuesta = await _llamar(cuerpo, conf["soapAction"], token)
        if "TOKEN Expired" in respuesta:
            token = await gbp_parser.authenticate_user()
            respuesta = await _llamar(cuerpo, conf["soapAction"], token)
    except (HTTPException, httpx.HTTPError) as exc:
        raise _error(f"no se pudo autenticar en GBP ({type(exc).__name__})") from exc

    relaciones = [_relacion(fila) for fila in _filas(gbp_parser.parse_soap_response(respuesta))]
    logger.info("%s: %d relaciones leídas", SCRIPT, len(relaciones))
    return relaciones
