import asyncio
import re
import httpx
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Optional, List, Union
import logging

from app.core.config import settings

logger = logging.getLogger(__name__)


def _ml_datetime(value: datetime) -> str:
    """Formats a tz-aware datetime the way MercadoLibre's order search
    accepts it: milliseconds and a `Z` suffix.

    `datetime.isoformat()` produces `2026-08-31T12:00:00+00:00` for a UTC
    value, and ML answers that with `invalid_date_format`. Verified against
    the live API: the offset form is rejected, the `Z` form is accepted.
    """
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{value.microsecond // 1000:03d}Z"


@dataclass(frozen=True)
class RefreshOutcome:
    """The result of a promo refresh, WITH the reason when it failed.

    It used to be a bare `bool`. The panel turned that into "No se pudo
    actualizar desde MercadoLibre" and the reason stayed in the server log
    -- so an operator seeing the notice had no way to tell a proxy 502 from
    an expired token from a timeout, and neither did anyone helping them.
    Finding one real 502 this way took about an hour of narrowing down
    infrastructure that turned out to be healthy.

    `motivo` is UI copy, in Spanish, because it is shown to the operator.
    """

    ok: bool
    motivo: Optional[str] = None
    # Whether retrying could ever help. A CLOSED item is closed forever, so
    # a caller that retries it is burning calls on something that cannot
    # change; a proxy 502 or a timeout is worth another go. Collapsing the
    # two is how a drain ends up retrying dead items indefinitely.
    reintentable: bool = True


def _motivo_desde_el_cuerpo(exc: httpx.HTTPStatusError) -> Optional[str]:
    """The proxy's own explanation, when it reaches us.

    ml-webhook answers a per-item failure with `{"reason": "...",
    "ml_status": 400}`. That body only ARRIVES on a 4xx: Cloudflare
    replaces the body of any 5xx from the origin with its own error page,
    so an explanation shipped inside a 502 is lost in transit. That is not
    a detail -- it is why a 400 from ML reading a closed item reached this
    side as a bare "502" and cost an hour of narrowing down healthy
    infrastructure.
    """
    try:
        cuerpo = exc.response.json()
    except Exception:  # noqa: BLE001 -- a non-JSON body is simply no reason
        return None
    if not isinstance(cuerpo, dict):
        return None
    razon = cuerpo.get("reason")
    return str(razon) if razon else None


# The ONLY statuses that mean "this item, permanently". Everything else in
# the 4xx range is transient in disguise and MUST be retried:
#   429  the ML throttle, shared with sales-webhook processing -- the single
#        most retryable thing there is
#   401/403  an expired token: fixable, and the queue must survive it
#   404  a route the proxy has not deployed yet -- the old contract said
#        this "degrades gracefully back to the existing backfill cadence"
#
# Classifying the whole 4xx range as permanent looked reasonable and would
# have emptied the pending queue on the first pass of a half-finished
# deploy: a hundred rows deleted, nothing refreshed, one warning in a log.
_ESTADOS_NO_REINTENTABLES = frozenset({400, 409, 422})

# ML's own wording for the conditions an operator can actually recognise.
# ORDER MATTERS: the first needle found wins, and ML's real message --
# "Item status is not allowed (closed)" -- contains BOTH `not_allowed` and
# `closed`. `closed` is the actual cause and must be matched first.
_MOTIVOS_CONOCIDOS = (
    ("closed", "La publicación está cerrada"),
    ("not_allowed", "MercadoLibre no permite promociones en esta publicación"),
    ("not_found", "MercadoLibre no encuentra esta publicación"),
)


def _motivo_para_operador(exc: BaseException) -> str:
    """The failure, said in a way the person reading the screen can act on.

    An HTTP status from the proxy is named as such: a 502 is the proxy
    failing on ITS side, and telling the operator that is the difference
    between "retry later" and "call someone". Anything else falls back to
    the exception class, which at least distinguishes a timeout from a
    refusal -- never a bare "no se pudo".
    """
    if isinstance(exc, httpx.HTTPStatusError):
        razon = _motivo_desde_el_cuerpo(exc)
        if razon:
            # Translated when we recognise it, passed through verbatim when
            # we do not -- a reason we cannot name is still worth more on
            # screen than the status code alone.
            for aguja, legible in _MOTIVOS_CONOCIDOS:
                if aguja in razon.lower():
                    return legible
            return razon
        return f"MercadoLibre respondió {exc.response.status_code}"
    # The PARENT class, not three of its four children: `WriteTimeout` is
    # also a `TimeoutException`, and leaving it out sent a timeout to the
    # screen as "no se pudo conectar". A list of siblings is a list that
    # drifts out of sync.
    if isinstance(exc, httpx.TimeoutException):
        return "Se agotó el tiempo de espera"
    if isinstance(exc, httpx.HTTPError):
        return "No se pudo conectar con MercadoLibre"
    # NOT `type(exc).__name__`. A class name is gold in the log -- where
    # `_describe_exc` already puts it -- and noise on screen: an operator
    # reading "RuntimeError" cannot tell it from a bug in the page. Shipping
    # that would have been this very PR committing the sin it exists to fix.
    return "Error inesperado al consultar MercadoLibre"


def _describe_exc(exc: BaseException) -> str:
    """Renders an exception for a log line without losing timeouts.

    `httpx.ReadTimeout` and friends carry an EMPTY message, so the usual
    `f"...: {e}"` produced `Error obteniendo shipment 47869534985:` and
    nothing after the colon -- a timeout was indistinguishable from an
    error with no cause. That cost real diagnosis time when the proxy
    started hanging. Always lead with the class name.
    """
    detail = str(exc)
    return f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__


class MLRateLimited(Exception):
    """ML (through the proxy) answered 429: the caller asked to know, to stop and back off instead of a plain None."""


class ActivityCursorRejected(Exception):
    """The bridge rejected the stored `activity_cursor` (HTTP 400 from
    `GET /api/ml/activity`), body `{"error": "cursor invalido"}` (verified
    live, obs #2008).

    `get_activity()` is the ONE method in this file that raises instead
    of swallowing the error into a `None` return -- deliberately, and it
    must stay that way. Every other read method treats an error as
    retryable and returns `None`; a 400 here is NOT retryable, and an
    invalid cursor must never be silently reset to zero or null (spec
    "Invalid cursor is a visible error, never a silent reset"). If this
    method is ever "simplified" to match the neighbouring None-returning
    convention, an unrecoverable 400 becomes indistinguishable from a
    timeout, and the drain silently retries forever against a cursor the
    bridge will keep rejecting. Let it propagate to
    `release_lock_as_error` instead.
    """


_BILLING_GROUPS = frozenset({"ML", "MP"})
_PERIOD_KEY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_BILLING_DOCUMENT_TYPES = frozenset({"BILL", "CREDIT_NOTE"})
_FROM_ID_RE = re.compile(r"^\d{1,20}$")


def _validate_from_id(from_id: int | str) -> str:
    """Valida el cursor de paginación de facturación.

    `from_id` viaja dentro del `resource` que el proxy reenvía a ML, así
    que un valor arbitrario acá es una inyección en la query de ML. Los
    `detail_id` de ML son enteros (ej. 70714313961), y el arranque es 0:
    cualquier otra cosa es un dato que no entendemos, y ante eso el
    programador falla fuerte -- devolver None lo haría indistinguible de
    un timeout, y el barrido seguiría creyendo que el período vino vacío.
    """
    texto = str(from_id).strip()
    if not _FROM_ID_RE.match(texto):
        raise ValueError(f"from_id inválido: {from_id!r}")
    return texto


def _validate_billing_group(group: str) -> str:
    """`group` termina en el PATH del resource, no en un query param.

    Un valor como `"ML/details?document_type=BILL&"` reescribiría qué
    recurso de ML consulta el proxy. Conjunto cerrado, y levanta ANTES de
    cualquier HTTP.
    """
    if group not in _BILLING_GROUPS:
        raise ValueError(f"group de facturación inválido: {group!r} (esperado ML o MP)")
    return group


def _validate_period_key(period_key: str) -> str:
    """Misma razón que `_validate_billing_group`: va en el path. Un
    `period_key` con `../` cambiaría el recurso consultado."""
    if not isinstance(period_key, str) or not _PERIOD_KEY_RE.match(period_key):
        raise ValueError(f"period_key inválido: {period_key!r} (esperado YYYY-MM-DD)")
    return period_key


def _validate_billing_document_type(document_type: str) -> str:
    """`document_type` goes into the query string the proxy forwards to ML.
    Closed set, raised BEFORE any HTTP call, like `group` and `period_key`."""
    if document_type not in _BILLING_DOCUMENT_TYPES:
        raise ValueError(f"document_type de facturación inválido: {document_type!r} (esperado BILL o CREDIT_NOTE)")
    return document_type


FLEX_PAGE_LIMIT = 500


def _validate_flex_paging(limit: int, offset: int) -> tuple[int, int]:
    """Both go into the query string. Plain ints only (a float or a bool is
    refused, never truncated): `limit` 1..500 (the page size ML serves for flex)
    and `offset` >= 0. Raised BEFORE any HTTP call."""
    for value in (limit, offset):
        if isinstance(value, bool) or not (isinstance(value, int) or re.fullmatch(r"\d+", str(value).strip())):
            raise ValueError(f"limit/offset flex inválidos: {limit!r}, {offset!r}")
    limit, offset = int(limit), int(offset)
    if not 1 <= limit <= FLEX_PAGE_LIMIT or offset < 0:
        raise ValueError(f"limit/offset flex fuera de rango: {limit}, {offset}")
    return limit, offset


@dataclass(frozen=True)
class BillingFetch:
    """Outcome of one billing request with its status kept (PR 4a-iii).

    `status` is None when no response arrived (timeout, connection error).
    """

    status: Optional[int]
    body: Optional[dict]
    error: Optional[str]

    @property
    def ok(self) -> bool:
        return self.status == 200 and self.body is not None

    @property
    def is_bare_400(self) -> bool:
        """ML's poison-row answer: 400, `type: BAD_REQUEST_ERROR` and no cause.

        A 400 that names an `error`/`cause` is a request ML rejected for a
        reason (a bug of ours), and is never skipped as a poison row.
        """
        body = self.body
        return (
            self.status == 400
            and isinstance(body, dict)
            and body.get("type") == "BAD_REQUEST_ERROR"
            and "error" not in body
            and "cause" not in body
        )


def _billing_fetch_from_response(response: httpx.Response, what: str) -> BillingFetch:
    """The outcome of a billing request that DID get an answer: its status kept,
    its body when it is a JSON object."""
    try:
        parsed = response.json()
    except ValueError:
        parsed = None
    body = parsed if isinstance(parsed, dict) else None
    if response.is_success:
        return BillingFetch(status=response.status_code, body=body, error=None)
    logger.warning(f"Detalle de facturación rechazado ({what}): HTTP {response.status_code}")
    return BillingFetch(status=response.status_code, body=body, error=f"HTTP {response.status_code}")


# ML's error code for an order that does not exist (its items say `not_found`).
ML_ORDER_NOT_FOUND = "order_not_found"


@dataclass(frozen=True)
class OrderFetch:
    """Outcome of one `fetch_order` (remove-ml-divergences D2c).

    `status` is "ok" (with `payload`), "not_found" or "error". "not_found" is
    ML's own answer that the order does not exist -- a 404 whose JSON body
    names `error: order_not_found` (captured 2026-10-28,
    tests/fixtures/ml_orders/order_errors_capture_20261028.json), which the
    proxy passes through. A 404 without that body (a proxy route not
    deployed, a non-JSON answer from ML, the items' `not_found`) is an
    "error", and so is another seller's order (403 `not_owned_order`): the
    caller deletes data on "not_found", so it must be the one answer that
    cannot be a failed read in disguise.
    """

    status: str
    payload: Optional[Dict] = None


# Catalog ids reach the proxy's `resource=` path: only a plain MLA id is ever interpolated.
_ML_ID_RE = re.compile(r"MLA\d+", re.ASCII)
_UPSTREAM_CODE_RE = re.compile(r'"code"\s*:\s*"([A-Za-z0-9_]+)"')


def upstream_code(body: Optional[str]) -> Optional[str]:
    """ML's error `code` inside a proxy error body (HTML wrapping ML's JSON), or None."""
    match = _UPSTREAM_CODE_RE.search(body or "")
    return match.group(1) if match else None


class MLWebhookClient:
    """Cliente para el servicio ml-webhook que consulta la API de MercadoLibre"""

    def __init__(self):
        self.base_url = settings.ML_WEBHOOK_BASE_URL

    async def get_item_preview(self, mla_id: str, include_price_to_win: bool = False) -> Optional[Dict]:
        """Obtiene preview de un item de MercadoLibre

        Args:
            mla_id: El ID del item (ej: MLA2361127120)
            include_price_to_win: Si es True, consulta también price_to_win

        Returns:
            Dict con: title, price, currency_id, thumbnail, brand, status, etc.
            Si include_price_to_win=True, incluye también status, price_to_win, winner info
            None si hay error
        """
        try:
            resource = f"/items/{mla_id}"
            if include_price_to_win:
                resource = f"/items/{mla_id}/price_to_win?version=v2"

            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(f"{self.base_url}/api/ml/preview", params={"resource": resource})

                if response.status_code == 404:
                    logger.warning(f"Item {mla_id} no encontrado en ML")
                    return None

                response.raise_for_status()
                return response.json()

        except Exception as e:
            logger.error(f"Error obteniendo preview de {mla_id}: {_describe_exc(e)}")
            return None

    async def get_item_full(self, mla_id: str) -> Optional[Dict]:
        """Obtiene el item COMPLETO de MercadoLibre vía el proxy `render`.

        A diferencia de `get_item_preview` (que usa `/api/ml/preview` y NO
        trae los campos de vinculación entre publicaciones), este método
        usa `/api/ml/render?format=json`, el único recurso que expone
        `family_id`, `user_product_id`, `inventory_id`, `catalog_listing`,
        `catalog_product_id` e `item_relations` (productos-catalog-family-tree,
        PR1b — antes este método descartaba el render y volvía a pedir el
        preview recortado, perdiendo justamente esos campos).

        Args:
            mla_id: El ID del item (ej: MLA2361127120).

        Returns:
            Dict con el payload completo del item (incluye los campos de
            vinculación arriba), o None si hay error/timeout/404. Nunca
            levanta (mismo shape de error-swallow que el resto del cliente).
        """
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(
                    f"{self.base_url}/api/ml/render", params={"resource": f"/items/{mla_id}", "format": "json"}
                )

                if response.status_code == 404:
                    return None

                response.raise_for_status()
                return response.json()

        except Exception as e:
            logger.error(f"Error obteniendo item completo {mla_id}: {_describe_exc(e)}")
            return None

    async def get_seller(self, seller_id: Any) -> Optional[Dict]:
        """Seller public profile via the ml-webhook `render` proxy.

        Used to enrich catalog-competition snapshots with reputation
        (`seller_reputation.level_id` / `power_seller_status`) without
        scraping. Fail-closed: returns None on any transport/HTTP/parse
        error so a single seller never aborts a refresh batch.
        """
        if seller_id is None or seller_id == "" or isinstance(seller_id, bool):
            return None
        try:
            sid = int(seller_id)
        except (TypeError, ValueError):
            return None
        if sid <= 0:
            return None
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(
                    f"{self.base_url}/api/ml/render",
                    params={"resource": f"/users/{sid}", "format": "json"},
                )
                if response.status_code == 404:
                    return None
                response.raise_for_status()
                data = response.json()
                return data if isinstance(data, dict) else None
        except Exception as e:
            logger.error(f"Error obteniendo vendedor {seller_id}: {_describe_exc(e)}")
            return None

    async def get_catalog_competition(self, mla_id: str) -> Dict:
        """Catalog competitor listing for `mla_id` via the ml-webhook proxy.

        UNLIKE every other read method in this client, this one does NOT
        collapse errors to None. The caller must distinguish two outcomes
        that look identical from a None:
          - the MLA is simply not a catalog publication (proxy answers
            400) — a legitimate, cacheable business fact the UI renders
            as "no aplica";
          - the proxy/network failed — a transient condition the UI must
            render as an error with a retry.
        Collapsing both to None would make it impossible to store an
        honest `fetch_status`, so this method returns a structured
        outcome instead (same reasoning as `_classify_write_response`).

        The proxy returns HTML on error even with `format=processed`, so
        the status code AND the content-type are both checked before
        `.json()`.

        Args:
            mla_id: The item ID (e.g. MLA2361127120).

        Returns:
            {"status": "ok", "payload": <dict>}          on 200 + JSON body
            {"status": "not_catalog", "detail": <str>}   on 400
            {"status": "error", "detail": <str>}         on anything else:
                404, other 4xx, 5xx, timeout, non-JSON content-type, or a
                body that fails to parse.
        NEVER raises.
        """
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                response = await client.get(
                    f"{self.base_url}/catalogCompetition",
                    params={"input": mla_id, "format": "processed"},
                )
        except Exception as e:
            logger.error(f"Error (transporte) obteniendo competencia de catálogo para {mla_id}: {_describe_exc(e)}")
            return {"status": "error", "detail": str(e)[:200]}

        if response.status_code == 400:
            logger.info(f"{mla_id} no es publicación de catálogo (400): {response.text[:200]}")
            return {"status": "not_catalog", "detail": response.text[:200]}

        if response.status_code != 200:
            logger.warning(
                f"Error obteniendo competencia de catálogo para {mla_id}: "
                f"HTTP {response.status_code}: {response.text[:200]}"
            )
            # ML's own error code (e.g. PA_UNAUTHORIZED_RESULT_FROM_POLICIES) is kept: the catalog
            # competition breaker and the panel key on it.
            code = upstream_code(response.text)
            detail = f"HTTP {response.status_code} {code}" if code else f"HTTP {response.status_code}"
            return {"status": "error", "detail": detail}

        content_type = response.headers.get("content-type") or ""
        if "application/json" not in content_type:
            logger.warning(
                f"Respuesta no-JSON para competencia de catálogo de {mla_id} "
                f"(content-type={content_type!r}): {response.text[:200]}"
            )
            return {"status": "error", "detail": "non-json response"}

        try:
            payload = response.json()
        except Exception as e:
            logger.warning(
                f"No se pudo parsear la respuesta de competencia de catálogo para {mla_id}: "
                f"{e} — body: {response.text[:200]}"
            )
            return {"status": "error", "detail": "unparseable json"}

        return {"status": "ok", "payload": payload}

    async def _render_json(self, resource: str, what: str) -> Optional[Dict]:
        """GET `resource` through the `render` proxy as JSON. None on any failure."""
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(
                    f"{self.base_url}/api/ml/render", params={"resource": resource, "format": "json"}
                )
            if response.status_code != 200:
                logger.warning(f"{what}: HTTP {response.status_code}")
                return None
            data = response.json()
            return data if isinstance(data, dict) else None
        except Exception as e:
            logger.error(f"{what}: {_describe_exc(e)}")
            return None

    async def get_price_to_win(self, mla_id: str) -> Optional[Dict]:
        """`/items/{id}/price_to_win` (the proxy asks ML for `version=v2`). Catalog base data
        while ML blocks the competitor list.

        The proxy answers ML's own errors with a 200 JSON body, so only a body that carries a
        `status` is a price_to_win answer. None otherwise, or for an id that is not an MLA.
        """
        if not isinstance(mla_id, str) or not _ML_ID_RE.fullmatch(mla_id):
            return None
        data = await self._render_json(f"/items/{mla_id}/price_to_win", f"price_to_win de {mla_id}")
        if data is None or not isinstance(data.get("status"), str) or "item_id" not in data:
            return None
        return data

    async def get_catalog_product(self, product_id: str) -> Optional[Dict]:
        """`/products/{id}`: the catalog product, whose `buy_box_winner` names the winning
        item and its seller. None on any failure, or for an id that is not an MLA catalog id."""
        if not isinstance(product_id, str) or not _ML_ID_RE.fullmatch(product_id):
            return None
        data = await self._render_json(f"/products/{product_id}", f"producto de catálogo {product_id}")
        if data is None or data.get("id") != product_id:
            return None
        return data

    async def get_items_full_batch(self, mla_ids: List[str]) -> Dict[str, Dict]:
        """Obtiene el item COMPLETO (`get_item_full`) para múltiples MLAs.

        Mirrors `get_items_batch`'s batch-of-50 + 0.5s-pause pattern (ver
        `scripts/refresh_and_sync_catalog.py`), pero llamando a
        `get_item_full` (render) en vez de preview, y extrayendo solo los
        campos de vinculación que persiste `ml_publication_link_service`.

        Graceful degradation: un MLA para el que el proxy no devuelve nada
        (404/timeout/error) queda simplemente AUSENTE del dict resultado —
        nunca levanta, nunca aborta el resto del batch.

        Args:
            mla_ids: Lista de IDs de items.

        Returns:
            Dict `{mla_id: {family_id, user_product_id, inventory_id,
            catalog_listing, catalog_product_id, item_relations}}` — solo
            para los MLAs encontrados.
        """
        results: Dict[str, Dict] = {}

        if not mla_ids:
            return results

        batch_size = 50
        for start in range(0, len(mla_ids), batch_size):
            batch = mla_ids[start : start + batch_size]

            for mla_id in batch:
                try:
                    item = await self.get_item_full(mla_id)
                except Exception as e:
                    logger.error(f"Error obteniendo item completo en batch {mla_id}: {_describe_exc(e)}")
                    continue

                if item is None:
                    continue

                results[mla_id] = {
                    "family_id": item.get("family_id"),
                    "user_product_id": item.get("user_product_id"),
                    "inventory_id": item.get("inventory_id"),
                    "catalog_listing": item.get("catalog_listing"),
                    "catalog_product_id": item.get("catalog_product_id"),
                    "item_relations": item.get("item_relations") or [],
                }

            # Pequeña pausa entre batches (mirrors refresh_and_sync_catalog.py)
            # para no saturar la API de ML vía el proxy.
            await asyncio.sleep(0.5)

        return results

    async def get_items_batch(self, mla_ids: List[str]) -> Dict[str, Dict]:
        """Obtiene múltiples items en batch

        Args:
            mla_ids: Lista de IDs de items

        Returns:
            Dict con {mla_id: data} para cada item encontrado
        """
        results = {}

        if not mla_ids:
            return results

        # El servicio no tiene endpoint batch, así que hacemos requests en paralelo
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                tasks = []
                for mla_id in mla_ids:
                    task = client.get(f"{self.base_url}/api/ml/preview", params={"resource": f"/items/{mla_id}"})
                    tasks.append((mla_id, task))

                # Ejecutar todas las requests en paralelo
                for mla_id, task in tasks:
                    try:
                        response = await task
                        if response.status_code == 200:
                            data = response.json()
                            results[mla_id] = data
                    except Exception as e:
                        logger.error(f"Error obteniendo {mla_id}: {_describe_exc(e)}")
                        continue

        except Exception as e:
            logger.error(f"Error en batch de items: {_describe_exc(e)}")

        return results

    # ── ML Orders/Shipments ops (ml-ventas-fuente-de-verdad, slice 2) ─
    # Additive read-only methods for the ML-API-sourced operations layer
    # (see design obs #1823). Same error-swallow shape as every other
    # read method: never raises for HTTP/network errors, always None.
    # Ids ARE validated (coerced to int) BEFORE any HTTP call — the
    # Threat Matrix SSRF row: no caller-supplied string can ever reach
    # the proxy `resource=` path.

    async def get_order(self, order_id: Union[int, str]) -> Optional[Dict]:
        """Obtiene una orden de MercadoLibre vía el proxy `preview`.

        Args:
            order_id: El id numérico de la orden ML (natural key, NUNCA
                el `mlo_id` interno del ERP).

        Returns:
            Dict con el payload crudo de la orden, o None si hay
            error/timeout/404.

        Raises:
            ValueError: si `order_id` no es coercionable a `int` — se
                levanta ANTES de cualquier llamada HTTP (SSRF-safe).
        """
        try:
            order_id_int = int(order_id)
        except (TypeError, ValueError) as e:
            raise ValueError(f"order_id no coercionable a int: {order_id!r}") from e

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(
                    f"{self.base_url}/api/ml/orders", params={"resource": f"/orders/{order_id_int}"}
                )

                if response.status_code == 404:
                    logger.warning(f"Orden {order_id_int} no encontrada en ML")
                    return None

                response.raise_for_status()
                return response.json()

        except Exception as e:
            logger.error(f"Error obteniendo orden {order_id_int}: {_describe_exc(e)}")
            return None

    async def fetch_order(self, order_id: Union[int, str]) -> OrderFetch:
        """Like `get_order`, but tells "ML has no such order" apart from a
        failed read (`OrderFetch`). Never raises for HTTP/network errors.

        Raises:
            ValueError: si `order_id` no es coercionable a `int` — antes de
                cualquier llamada HTTP (SSRF-safe, igual que `get_order`).
        """
        try:
            order_id_int = int(order_id)
        except (TypeError, ValueError) as e:
            raise ValueError(f"order_id no coercionable a int: {order_id!r}") from e

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(
                    f"{self.base_url}/api/ml/orders", params={"resource": f"/orders/{order_id_int}"}
                )
        except Exception as e:
            logger.error(f"Error obteniendo orden {order_id_int}: {_describe_exc(e)}")
            return OrderFetch("error")

        try:
            body = response.json()
        except ValueError:
            body = None
        if response.status_code == 200 and isinstance(body, dict):
            return OrderFetch("ok", body)
        if response.status_code == 404 and isinstance(body, dict) and body.get("error") == ML_ORDER_NOT_FOUND:
            return OrderFetch("not_found")
        logger.warning(f"Orden {order_id_int}: respuesta inesperada de ML (HTTP {response.status_code})")
        return OrderFetch("error")

    async def get_shipment(self, shipment_id: Union[int, str], raise_on_429: bool = False) -> Optional[Dict]:
        """Obtiene un envío de MercadoLibre vía el proxy `preview`.

        Args:
            shipment_id: El id numérico del shipment ML.
            raise_on_429: con True, un 429 levanta `MLRateLimited` en vez de devolver None (para frenar y esperar).

        Returns:
            Dict con el payload crudo del shipment, o None si hay
            error/timeout/404.

        Raises:
            ValueError: si `shipment_id` no es coercionable a `int` —
                se levanta ANTES de cualquier llamada HTTP (SSRF-safe).
        """
        try:
            shipment_id_int = int(shipment_id)
        except (TypeError, ValueError) as e:
            raise ValueError(f"shipment_id no coercionable a int: {shipment_id!r}") from e

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(
                    f"{self.base_url}/api/ml/orders", params={"resource": f"/shipments/{shipment_id_int}"}
                )

                if response.status_code == 404:
                    logger.warning(f"Shipment {shipment_id_int} no encontrado en ML")
                    return None
                if response.status_code == 429 and raise_on_429:
                    raise MLRateLimited(f"429 obteniendo shipment {shipment_id_int}")

                response.raise_for_status()
                return response.json()

        except MLRateLimited:
            raise
        except Exception as e:
            logger.error(f"Error obteniendo shipment {shipment_id_int}: {_describe_exc(e)}")
            return None

    async def search_orders(
        self,
        seller_id: Union[int, str],
        date_from: datetime,
        date_to: datetime,
        offset: int = 0,
        created_from: Optional[datetime] = None,
        created_to: Optional[datetime] = None,
    ) -> Optional[Dict]:
        """Busca órdenes de MercadoLibre por ventana de `date_last_updated`
        vía el proxy `preview`, usado por el sweep de reconciliación
        (`sync_ml_orders_ops`, slice 3).

        Args:
            seller_id: Id numérico del vendedor ML.
            date_from: Límite inferior (inclusive) de `date_last_updated`.
                DEBE ser timezone-aware.
            date_to: Última hora de `date_last_updated`, incluida entera.
                DEBE ser timezone-aware.
            offset: Offset de paginación (ML cap ~1000; el sweep bisecta
                la ventana en vez de profundizar el offset, ver design).
            created_from / created_to: además, solo las creadas en ese rango
                (`date_created`). Van juntos, timezone-aware.

        ML filtra por hora entera (medido el 29/12/2026): `from` baja a su
        hora; `to` sube a la siguiente y la INCLUYE. 19:00 a 19:59 trae las
        horas 19 y 20; una hora sola es from = to = 19:00:00.

        Returns:
            Dict crudo `{results, paging}`, o None si hay error/timeout.

        Raises:
            ValueError: si `seller_id` no es coercionable a `int`, o si
                `date_from`/`date_to` son naive (sin tzinfo) — se levanta
                ANTES de cualquier llamada HTTP.
        """
        try:
            seller_id_int = int(seller_id)
        except (TypeError, ValueError) as e:
            raise ValueError(f"seller_id no coercionable a int: {seller_id!r}") from e

        if not isinstance(date_from, datetime) or not isinstance(date_to, datetime):
            raise ValueError(f"date_from/date_to must be datetimes: {date_from!r}, {date_to!r}")
        if date_from.tzinfo is None or date_to.tzinfo is None:
            raise ValueError("date_from/date_to must be timezone-aware")
        created = ""
        if created_from is not None or created_to is not None:
            if created_from is None or created_to is None:
                raise ValueError("created_from and created_to go together")
            if created_from.tzinfo is None or created_to.tzinfo is None:
                raise ValueError("created_from/created_to must be timezone-aware")
            created = (
                f"&order.date_created.from={_ml_datetime(created_from)}"
                f"&order.date_created.to={_ml_datetime(created_to)}"
            )

        resource = (
            f"/orders/search?seller={seller_id_int}"
            f"&order.date_last_updated.from={_ml_datetime(date_from)}"
            f"&order.date_last_updated.to={_ml_datetime(date_to)}"
            f"{created}&offset={offset}"
        )

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.get(f"{self.base_url}/api/ml/orders", params={"resource": resource})
                response.raise_for_status()
                return response.json()

        except Exception as e:
            logger.error(f"Error buscando órdenes (seller={seller_id_int}, offset={offset}): {_describe_exc(e)}")
            return None

    # ── ML Billing (ml-ventas-desglose-costos, corte 2) ──────────────
    # Additive read-only methods over the billing/shipment-costs proxy
    # resources. Same error-swallow shape as every other read method:
    # timeout/error -> None.
    #
    # OJO, y es una diferencia con el resto del cliente: estos tres métodos
    # SÍ levantan `ValueError` ante un parámetro inválido, antes de tocar la
    # red. No es una inconsistencia: un `group` o un `period_key` mal
    # formado es un bug del llamador, no una falla de ML, y devolver `None`
    # lo haría indistinguible de un timeout -- el barrido del corte 3
    # seguiría de largo creyendo que el período vino vacío. La red falla
    # blando; el programador falla fuerte.
    #
    # EVERY value interpolated into `resource` is validated BEFORE any HTTP
    # call (Threat Matrix SSRF row): ids coerced to `int`, `group` checked
    # against a closed set, `period_key` against a date shape. `params=`
    # url-encodes the resource on the hop to the proxy, but the proxy
    # decodes it and uses it as a path -- encoding is transport, not
    # validation. These methods are called by the sweep with parameters it
    # derives, so the check belongs here and not at each call site.
    #
    # Rate limit (verified live, see investigation doc §3): billing is
    # 5 requests/minute PER ACCOUNT, not per endpoint. These methods do
    # NOT retry or throttle themselves -- the caller (a once-daily sweep,
    # corte 3) owns the pacing. Calling `get_billing_details` per-order
    # would exhaust the account's budget and starve every other billing
    # consumer (promos, PxQ); it must only ever be called per PERIOD.

    async def get_billing_periods(self, group: str) -> Optional[Dict]:
        """Lista los períodos de facturación de ML vía el proxy `billing`.

        Args:
            group: `"ML"` o `"MP"` (grupo de facturación de ML).

        Returns:
            Dict crudo `{periods: [...]}`, o None si hay error/timeout.
        """
        group = _validate_billing_group(group)
        resource = f"/billing/integration/monthly/periods?group={group}&document_type=BILL"
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.get(f"{self.base_url}/api/ml/billing", params={"resource": resource})
                response.raise_for_status()
                return response.json()
        except Exception as e:
            logger.error(f"Error obteniendo períodos de facturación (group={group}): {_describe_exc(e)}")
            return None

    async def get_billing_details(
        self, period_key: str, group: str, limit: int = 1000, from_id: int | str = 0, document_type: str = "BILL"
    ) -> Optional[Dict]:
        """Obtiene una página de cargos de facturación de un período vía el
        proxy `billing`.

        Args:
            period_key: Clave del período (ej: "2026-09-01").
            group: `"ML"` o `"MP"`.
            limit: Tamaño de página (ML acepta hasta 1000).
            from_id: Cursor de paginación. Empieza en 0 y después lleva el
                `last_id` de la página anterior.
            document_type: `"BILL"` (por defecto) o `"CREDIT_NOTE"`.

        NO USAR `offset`: ML rechaza `offset + limit > 10_000` con un 422
        y el período abierto tuvo 22.538 cargos. Como el orden es
        ascendente, lo que `offset` no alcanza es lo MÁS RECIENTE, que es
        justo lo que sirve. La guía de ML es explícita: `from_id` es el
        único método que garantiza integridad en listados largos, y se
        combina con `sort_by=ID`.

        Returns:
            Dict crudo `{results: [...], total, limit, offset, last_id}`,
            o None si hay error/timeout. `total` y `last_id` vienen en el
            NIVEL SUPERIOR; ML no manda ningún objeto `paging`. Quien necesite
            distinguir un 400 de un 429 usa `fetch_billing_details`.
        """
        fetch = await self.fetch_billing_details(period_key, group, document_type, limit, from_id)
        return fetch.body if fetch.ok else None

    async def fetch_billing_details(
        self, period_key: str, group: str, document_type: str, limit: int, from_id: int | str
    ) -> BillingFetch:
        """Same request as `get_billing_details`, but the outcome keeps its status.

        A bare 400 (a poison row), a 429 (proxy throttle) and a timeout call
        for different moves, and `None` hides which one happened. Never
        raises on the network: only the arguments raise `ValueError`, before
        any request, like every billing method.
        """
        group = _validate_billing_group(group)
        period_key = _validate_period_key(period_key)
        document_type = _validate_billing_document_type(document_type)
        limit = int(limit)
        from_id = _validate_from_id(from_id)
        resource = (
            f"/billing/integration/periods/key/{period_key}/group/{group}/details"
            f"?document_type={document_type}&limit={limit}&from_id={from_id}&sort_by=ID&order_by=ASC"
        )
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.get(f"{self.base_url}/api/ml/billing", params={"resource": resource})
        except Exception as e:
            error = _describe_exc(e)
            logger.error(
                f"Error obteniendo detalle de facturación (period={period_key}, group={group}, from_id={from_id}): {error}"
            )
            return BillingFetch(status=None, body=None, error=error)

        return _billing_fetch_from_response(
            response, f"period={period_key}, group={group}, from_id={from_id}, limit={limit}"
        )

    async def fetch_billing_flex_details(
        self, period_key: str, group: str, document_type: str, limit: int = 500, offset: int = 0
    ) -> BillingFetch:
        """One page of the FLEX billing details (`/flex/details`), status kept.

        Flex pages by `offset` (limit 500), not by `from_id`, and ML answers 422
        when `document_type` is missing, so it is always sent. Like the general
        fetch it never raises on the network: only the arguments raise
        `ValueError`, before any request.
        """
        group = _validate_billing_group(group)
        period_key = _validate_period_key(period_key)
        document_type = _validate_billing_document_type(document_type)
        limit, offset = _validate_flex_paging(limit, offset)
        resource = (
            f"/billing/integration/periods/key/{period_key}/group/{group}/flex/details"
            f"?document_type={document_type}&limit={limit}&offset={offset}"
        )
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.get(f"{self.base_url}/api/ml/billing", params={"resource": resource})
        except Exception as e:
            error = _describe_exc(e)
            logger.error(
                f"Error obteniendo detalle flex de facturación (period={period_key}, group={group}, "
                f"offset={offset}): {error}"
            )
            return BillingFetch(status=None, body=None, error=error)
        return _billing_fetch_from_response(response, f"flex period={period_key}, group={group}, offset={offset}")

    async def get_billing_documents(self, period_key: str, group: str, document_type: str = "BILL") -> Optional[Dict]:
        """Lists the billing documents of a period through the `billing` proxy.

        The request carries `group` and `document_type` as the real captures
        did (`/documents?group=ML&document_type=CREDIT_NOTE`). Each document's
        own `count_details` and `amount` are the reference the per-document
        completeness query compares the persisted detail rows against (BS-3);
        they are never compared with the details `total`, which is the rows
        REMAINING after the cursor.

        Args:
            period_key: Period key (e.g. "2026-09-01").
            group: `"ML"` or `"MP"`.
            document_type: `"BILL"` (default, the pre-2b behaviour) or
                `"CREDIT_NOTE"`.

        Returns:
            The raw dict, or None on error/timeout.
        """
        group = _validate_billing_group(group)
        period_key = _validate_period_key(period_key)
        document_type = _validate_billing_document_type(document_type)
        resource = (
            f"/billing/integration/periods/key/{period_key}/documents?group={group}&document_type={document_type}"
        )
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.get(f"{self.base_url}/api/ml/billing", params={"resource": resource})
                response.raise_for_status()
                return response.json()
        except Exception as e:
            logger.error(
                f"Error obteniendo documentos de facturación (period={period_key}, group={group}, "
                f"document_type={document_type}): {_describe_exc(e)}"
            )
            return None

    async def get_shipment_costs(self, shipment_id: Union[int, str]) -> Optional[Dict]:
        """Obtiene el desglose de costos de un envío de MercadoLibre vía el
        proxy `orders`.

        El costo real del vendedor es `senders[0].cost`, tomado TAL CUAL
        viene de ML -- NUNCA derivado de `base_cost/2` u otro cálculo. Ver
        investigación §1: `base_cost` puede no reflejar un descuento
        (`senders[0].discounts[]`) que ML aplica y puede cambiar.

        Args:
            shipment_id: El id numérico del shipment ML.

        Returns:
            Dict con el payload crudo de costos, o None si hay
            error/timeout/404.

        Raises:
            ValueError: si `shipment_id` no es coercionable a `int` — se
                levanta ANTES de cualquier llamada HTTP (SSRF-safe).
        """
        try:
            shipment_id_int = int(shipment_id)
        except (TypeError, ValueError) as e:
            raise ValueError(f"shipment_id no coercionable a int: {shipment_id!r}") from e

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(
                    f"{self.base_url}/api/ml/orders", params={"resource": f"/shipments/{shipment_id_int}/costs"}
                )

                if response.status_code == 404:
                    logger.warning(f"Costos de envío {shipment_id_int} no encontrados en ML")
                    return None

                response.raise_for_status()
                return response.json()

        except Exception as e:
            logger.error(f"Error obteniendo costos de envío {shipment_id_int}: {_describe_exc(e)}")
            return None

    # ── ML Payments (ml-ventas-desglose-costos, corte 5) ─────────────
    # Different proxy resource than orders/shipments: `/api/ml/payment`,
    # NOT `/api/ml/orders`, and NOT via `resource=` -- it takes a plain
    # `payment_id` query param. Same error-swallow shape as every other
    # read method: timeout/error/404 -> None, never raises for those.

    async def get_payment(self, payment_id: Union[int, str]) -> Optional[Dict]:
        """Obtiene un pago de Mercado Pago vía el proxy `payment`.

        Args:
            payment_id: El id numérico del pago MP.

        Returns:
            Dict con el payload crudo del pago, o None si hay
            error/timeout/404.

        Raises:
            ValueError: si `payment_id` no es coercionable a `int` — se
                levanta ANTES de cualquier llamada HTTP (SSRF-safe).
        """
        try:
            payment_id_int = int(payment_id)
        except (TypeError, ValueError) as e:
            raise ValueError(f"payment_id no coercionable a int: {payment_id!r}") from e

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(f"{self.base_url}/api/ml/payment", params={"payment_id": payment_id_int})

                if response.status_code == 404:
                    logger.warning(f"Pago {payment_id_int} no encontrado en ML")
                    return None

                response.raise_for_status()
                return response.json()

        except Exception as e:
            logger.error(f"Error obteniendo pago {payment_id_int}: {_describe_exc(e)}")
            return None

    # ── ML Seller Promotions (READ-ONLY, PR1) ───────────────────────
    # Write methods (enroll/remove) are added in PR2. No retry on any
    # of these: timeout/error -> None, mirroring the existing read
    # convention in this client.

    async def get_promotions(self) -> Optional[List[Dict]]:
        """Lista las promociones del vendedor vía el proxy ml-webhook.

        Returns:
            Lista de promociones (payload crudo del proxy), o None si hay
            error/timeout.
        """
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(f"{self.base_url}/api/promociones")
                response.raise_for_status()
                return response.json()
        except Exception as e:
            logger.error(f"Error obteniendo promociones: {_describe_exc(e)}")
            return None

    async def get_promotion_items(
        self,
        promotion_id: str,
        promotion_type: str,
    ) -> Optional[Dict]:
        """Lista TODOS los items de una promoción vía el proxy ml-webhook.

        `promotion_type` es obligatorio (ML lo requiere para resolver el
        recurso correcto). Pagina internamente vía `paging.searchAfter`
        hasta agotar el cursor (los items pueden ser miles), agregando
        todas las páginas en un único resultado. Se corta el loop si el
        cursor viene vacío/None o si no cambia entre llamadas (guarda
        contra un loop infinito si el proxy se comporta mal).

        Args:
            promotion_id: ID de la promoción (o promotion_type para PRICE_DISCOUNT).
            promotion_type: Tipo de promoción (requerido).

        Returns:
            Dict con `items` (todas las páginas agregadas) y `count`, o
            None si hay error/timeout en cualquier página. La respuesta
            real del proxy trae la clave `results`; se acepta `items`
            también por compatibilidad hacia atrás.

        Raises:
            ValueError: si promotion_type no se pasa.
        """
        if not promotion_type:
            raise ValueError("promotion_type es requerido para listar items de una promoción")

        all_items: List[Dict] = []
        search_after: Optional[str] = None

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                while True:
                    params: Dict[str, str] = {"promotion_type": promotion_type}
                    if search_after is not None:
                        params["searchAfter"] = search_after

                    response = await client.get(f"{self.base_url}/api/promociones/{promotion_id}/items", params=params)
                    response.raise_for_status()
                    page = response.json()

                    all_items.extend(page.get("results") or page.get("items") or [])

                    next_cursor = (page.get("paging") or {}).get("searchAfter")
                    if not next_cursor or next_cursor == search_after:
                        break
                    search_after = next_cursor

            return {"items": all_items, "count": len(all_items)}
        except Exception as e:
            logger.error(f"Error obteniendo items de la promoción {promotion_id}: {_describe_exc(e)}")
            return None

    async def get_promotion_item(
        self,
        promotion_id: str,
        promotion_type: str,
        item_id: str,
        timeout: Optional[float] = None,
    ) -> Optional[Dict]:
        """Reads ONE item's entry in a promotion's item list: a single page of
        `/seller-promotions/promotions/{id}/items` filtered by `item_id`
        (the proxy forwards every query param but `app_version`), never a
        walk of the whole promotion like `get_promotion_items`.

        Args:
            promotion_id: The promotion ID.
            promotion_type: Its type (ML requires it).
            item_id: The MLA to filter by.
            timeout: Optional hard overall deadline in seconds.

        Returns:
            The raw page `{paging, results}`, or None on error/timeout.
        """

        async def _fetch() -> Dict:
            async with httpx.AsyncClient(timeout=timeout or 10.0) as client:
                response = await client.get(
                    f"{self.base_url}/api/promociones/{promotion_id}/items",
                    params={"promotion_type": promotion_type, "item_id": item_id},
                )
                response.raise_for_status()
                return response.json()

        try:
            if timeout is None:
                return await _fetch()
            return await asyncio.wait_for(_fetch(), timeout=timeout)
        except Exception as e:
            logger.error(f"Error obteniendo el item {item_id} de la promoción {promotion_id}: {_describe_exc(e)}")
            return None

    # ── ML Seller Promotions (WRITE, PR2) ────────────────────────────
    # Unlike the read methods above, write methods NEVER collapse errors
    # to None: they always return a structured outcome
    # {ok, status_code, ambiguous, body} so the write-orchestration
    # service can classify timeout/5xx as ambiguous (needs reconciliation)
    # vs. a definitive rejection (400). Single-shot: NO retry here — a
    # blind retry on an ambiguous write could double-apply it.

    async def enroll_item(
        self,
        mla_id: str,
        promotion_id: Optional[str],
        promotion_type: str,
        deal_price: Optional[float] = None,
        top_deal_price: Optional[float] = None,
        offer_id: Optional[str] = None,
        stock: Optional[int] = None,
    ) -> Dict:
        """Inscribe un item en una promoción vía el proxy ml-webhook (POST).

        Args:
            mla_id: El ID del item (ej: MLA2361127120).
            promotion_id: ID de la promoción.
            promotion_type: Tipo de promoción (SELLER_CAMPAIGN, DEAL o SMART).
            deal_price: Precio con descuento a aplicar. Opcional: la doc de
                ML solo documenta `deal_price` en el body para
                SELLER_CAMPAIGN/DEAL; para SMART/PRE_NEGOTIATED/
                PRICE_MATCHING se omite (None) y no se envía en el payload.
            top_deal_price: Precio tope opcional (solo algunos tipos lo usan).
            offer_id: Requerido por SMART (el `ref_id` de la entrada SMART
                candidata en la lectura live); ignorado/omitido para
                SELLER_CAMPAIGN/DEAL, que no lo usan.
            stock: Unidades a reservar (solo LIGHTNING). LIGHTNING pasa
                `promotion_id=None`: el body documentado por ML es
                `{deal_price, stock, promotion_type}`, sin promotion_id.

        Returns:
            Dict `{ok, status_code, ambiguous, body}`. `ambiguous=True`
            solo en timeout/5xx (no se puede saber si la escritura se
            aplicó del lado de ML); 400 es un rechazo definitivo
            (`ok=False, ambiguous=False`); 201 es éxito (`ok=True`). Para
            SMART, el body del 201 trae el `offer_id` autoritativo nuevo
            (forma "OFFER-...") — se propaga sin modificar en `body`.
        """
        payload: Dict = {"promotion_type": promotion_type}
        if promotion_id is not None:
            payload = {"promotion_id": promotion_id, **payload}
        if deal_price is not None:
            payload["deal_price"] = deal_price
        if top_deal_price is not None:
            payload["top_deal_price"] = top_deal_price
        if offer_id is not None:
            payload["offer_id"] = offer_id
        if stock is not None:
            payload["stock"] = stock

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.post(f"{self.base_url}/api/promociones/item/{mla_id}", json=payload)
        except Exception as e:
            logger.error(f"Error (ambiguo) inscribiendo item {mla_id} en promoción {promotion_id}: {_describe_exc(e)}")
            return {"ok": False, "status_code": None, "ambiguous": True, "body": None}

        return self._classify_write_response(response)

    async def remove_item(
        self,
        mla_id: str,
        promotion_type: str,
        promotion_id: Optional[str],
        offer_id: Optional[str] = None,
    ) -> Dict:
        """Remueve un item de una promoción vía el proxy ml-webhook (DELETE).

        Args:
            mla_id: El ID del item.
            promotion_type: Tipo de promoción (SELLER_CAMPAIGN, DEAL o SMART).
            promotion_id: ID de la promoción.
            offer_id: Requerido por SMART (el `ref_id` CURRENT/OFFER- leído
                fresco antes del delete — el ref_id muta de CANDIDATE- a
                OFFER- al iniciar); ignorado/omitido para SELLER_CAMPAIGN/DEAL.

        LIGHTNING pasa `promotion_id=None`: ML documenta solo
        `promotion_type=LIGHTNING` en la query del DELETE.

        Returns:
            Dict `{ok, status_code, ambiguous, body}` (mismo contrato que
            `enroll_item`).
        """
        params: Dict[str, str] = {"promotion_type": promotion_type}
        if promotion_id is not None:
            params["promotion_id"] = promotion_id
        if offer_id is not None:
            params["offer_id"] = offer_id

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.delete(f"{self.base_url}/api/promociones/item/{mla_id}", params=params)
        except Exception as e:
            logger.error(f"Error (ambiguo) removiendo item {mla_id} de promoción {promotion_id}: {_describe_exc(e)}")
            return {"ok": False, "status_code": None, "ambiguous": True, "body": None}

        return self._classify_write_response(response)

    @staticmethod
    def _classify_write_response(response: httpx.Response) -> Dict:
        """Clasifica la respuesta de un POST/DELETE de escritura.

        2xx -> ok=True. 5xx -> ambiguous=True (no se sabe si aplicó del
        lado de ML). 4xx -> rechazo definitivo, no ambiguo.
        """
        try:
            body = response.json()
        except Exception:
            body = None

        if 200 <= response.status_code < 300:
            return {"ok": True, "status_code": response.status_code, "ambiguous": False, "body": body}

        if response.status_code >= 500:
            return {"ok": False, "status_code": response.status_code, "ambiguous": True, "body": body}

        result = {"ok": False, "status_code": response.status_code, "ambiguous": False, "body": body}
        # Surface Retry-After so callers (e.g. publicacion_repair SKU under the shared Pacer) can AIMD.
        if response.status_code == 429:
            result["retry_after"] = response.headers.get("Retry-After")
        return result

    async def get_item_promotions(self, mla_id: str, timeout: Optional[float] = None) -> Optional[List[Dict]]:
        """Obtiene las promociones de un item puntual vía el proxy ml-webhook.

        Args:
            mla_id: El ID del item (ej: MLA2361127120).
            timeout: Si se pasa, deadline duro total en segundos (las lecturas
                que acompañan una pantalla, como confirmar un espejo vacío,
                pasan uno corto para no colgar la UI). Sin él, rige el
                timeout por fase de httpx (10s), sin deadline total.

        Returns:
            LISTA de promos del item (payload crudo del proxy: el endpoint
            `/api/promociones/item/<MLA>` devuelve un array de entradas, cada
            una con `id` (=promotion_id), `type`, `status`, precios, etc.), o
            None si hay error/timeout.
        """

        async def _fetch() -> Optional[List[Dict]]:
            async with httpx.AsyncClient(timeout=timeout or 10.0) as client:
                response = await client.get(f"{self.base_url}/api/promociones/item/{mla_id}")
                response.raise_for_status()
                return response.json()

        try:
            if timeout is None:
                return await _fetch()
            # httpx's timeout bounds each phase (connect, each read), not the
            # whole call; an explicit `timeout` opts into a hard overall deadline.
            return await asyncio.wait_for(_fetch(), timeout=timeout)
        except Exception as e:
            logger.error(f"Error obteniendo promociones del item {mla_id}: {_describe_exc(e)}")
            return None

    async def refresh_item_promotions(self, mla_id: str) -> "RefreshOutcome":
        """Triggers a server-side point-refresh of the ml-webhook mirror
        for a single item, right after our own enroll/remove write, so
        dependent consumers (panel/L1 badges, list filters, price sync)
        stop showing stale state until the next webhook/backfill cycle.

        Args:
            mla_id: The item ID (e.g. MLA2361127120).

        Returns:
            A `RefreshOutcome`, never a bool and never an exception:
              - `ok`: True on 2xx.
              - `motivo`: WHY it failed, in Spanish, ready to show. Taken
                from the proxy's own `reason` when it reaches us, which is
                only on a 4xx -- Cloudflare replaces the body of any 5xx
                from the origin with its own page.
              - `reintentable`: False ONLY for the statuses that mean "this
                item, permanently" (see `_ESTADOS_NO_REINTENTABLES`). A 429,
                a 401 or a route-absent 404 are all 4xx and all worth
                retrying -- treating the whole range as permanent would
                empty a pending queue on a half-finished deploy.
        """
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.post(f"{self.base_url}/api/promociones/item/{mla_id}/refresh")
                response.raise_for_status()
                return RefreshOutcome(ok=True)
        except Exception as e:
            logger.error(f"Error refrescando promociones del item {mla_id}: {_describe_exc(e)}")
            # By EXPLICIT status, never by range -- see
            # `_ESTADOS_NO_REINTENTABLES` for why the range was wrong.
            reintentable = not (
                isinstance(e, httpx.HTTPStatusError) and e.response.status_code in _ESTADOS_NO_REINTENTABLES
            )
            return RefreshOutcome(ok=False, motivo=_motivo_para_operador(e), reintentable=reintentable)

    # ── PxQ (wholesale price-by-quantity, PR3) ───────────────────────
    # Mirrors the promotions read/write shapes above: reads collapse errors
    # to None, writes always return the structured {ok, status_code,
    # ambiguous, body} outcome so the orchestrator (ml_pxq_write_service)
    # can distinguish a definitive rejection from a genuinely ambiguous
    # timeout/5xx. `POST /items/{item_id}/prices/standard/quantity`
    # REPLACES the whole array -- see pxq_diff.py.

    async def get_pxq_prices(self, item_id: str) -> Optional[List[Dict]]:
        """Fresh, never-cached read of an item's live PxQ tiers.

        Returns:
            The raw `prices` array from ML (each entry carries `id`,
            `quantity`, `amount`), or None on error/timeout -- the write
            path treats None as `rejected_read_unavailable`.
        """
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(f"{self.base_url}/api/pxq/item/{item_id}")
                response.raise_for_status()
                return response.json()
        except Exception as e:
            logger.error(f"Error obteniendo precios PxQ del item {item_id}: {_describe_exc(e)}")
            return None

    async def post_pxq_prices(self, item_id: str, prices: List[Dict]) -> Dict:
        """Replaces the FULL PxQ prices array for an item (single-shot, no
        retry -- a blind retry on an ambiguous write could double-apply
        it, same contract as `enroll_item`/`remove_item`).

        Returns:
            `{ok, status_code, ambiguous, body}` -- see
            `_classify_pxq_write_response`.
        """
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.post(f"{self.base_url}/api/pxq/item/{item_id}", json={"prices": prices})
        except Exception as e:
            logger.error(f"Error (ambiguo) escribiendo precios PxQ del item {item_id}: {_describe_exc(e)}")
            return {"ok": False, "status_code": None, "ambiguous": True, "body": None}

        return self._classify_pxq_write_response(response)

    @classmethod
    def _classify_pxq_write_response(cls, response: httpx.Response) -> Dict:
        """Classifies a PxQ write, refining the shared status-only verdict
        with the `pxq_write` field the proxy stamps on the responses IT
        generates.

        Status code alone cannot separate "the write never left" from "the
        write may have landed": a 502 the proxy raises because its own
        pre-write read failed is byte-identical to a 502 relayed from ML,
        and the two mean opposite things. Hence the field, and hence its
        ABSENCE being meaningful -- no field means the response is an ML
        passthrough, untouched by the proxy.

            2xx     / absent          -> written (ML passthrough)
            400     / not_attempted   -> not written (payload refused by proxy)
            502     / not_attempted   -> not written (pre-write read failed)
            504     / ambiguous       -> maybe written (POST to ML timed out)
            500     / ambiguous       -> maybe written (handler exception)
            non-2xx / absent          -> ML error relayed as-is

        DELIBERATE DEVIATION from the provider's stated rule. Theirs reads:
        `not_attempted` means not written, ANY other non-2xx (`ambiguous`,
        or field absent) is ambiguous. We follow it except for a 4xx with
        no field, which we keep as a definitive rejection.

        Why: on our side `ambiguous=True` is not merely a retry gate. In
        `ml_pxq_write_service.sync_pxq_tiers` it writes `estado =
        desconocido` across the mirror rows and commits, forcing a manual
        reconciliation. A 4xx relayed from ML (e.g. "You can just send a
        maximum of 5 prices per quantity") is ML refusing the payload after
        looking at it -- we KNOW nothing was applied. Marking those tiers
        `desconocido` would not be conservative, it would persist a
        falsehood and send someone to reconcile a write that never
        happened. The provider wrote their rule without knowing our flag
        mutates state. The deviation was declared to them so they can veto
        it; do not "fix" it back without that conversation.

        Kept SEPARATE from `_classify_write_response` on purpose: that one
        is shared with `enroll_item` / `remove_item` (promotions), whose
        responses have no `pxq_write` field. Folding this rule in there
        would turn every promotions non-2xx into an ambiguous write.
        """
        return cls._classify_proxy_stamped_write(response, "pxq_write")

    @classmethod
    def _classify_proxy_stamped_write(cls, response: httpx.Response, field: str) -> Dict:
        """The shared status-only verdict, refined by the `field` the proxy
        stamps on the responses IT generates (`not_attempted` / `ambiguous`).
        See `_classify_pxq_write_response` for why the field exists and why a
        4xx without it stays a definitive rejection."""
        result = cls._classify_write_response(response)
        if result["ok"]:
            return result

        body = result["body"]
        # Guarded: an error body is whatever the proxy or ML happened to
        # emit -- a list, a string, or nothing parseable at all.
        stamp = body.get(field) if isinstance(body, dict) else None

        if stamp == "not_attempted":
            result["ambiguous"] = False
        elif stamp == "ambiguous":
            result["ambiguous"] = True
        # Field absent: the shared status-only verdict already says the
        # right thing (5xx unknown, 4xx definitive), including the
        # deviation documented above.
        return result

    # ── Item status (pause / activate) ───────────────────────────────
    # `PUT /api/items/{item_id}/status` on the proxy, which stamps
    # `status_write` the way the PxQ route stamps `pxq_write`.

    async def put_item_status(self, item_id: str, status: str) -> Dict:
        """Pauses or activates a publication (`status` is "paused" or
        "active"). Single-shot, no retry, same contract as `post_pxq_prices`.

        Returns:
            `{ok, status_code, ambiguous, body}`.
        """
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.put(f"{self.base_url}/api/items/{item_id}/status", json={"status": status})
        except Exception as e:
            logger.error(f"Error (ambiguo) cambiando el estado del item {item_id}: {_describe_exc(e)}")
            return {"ok": False, "status_code": None, "ambiguous": True, "body": None}

        return self._classify_proxy_stamped_write(response, "status_write")

    # ── Item data (the publication override, Publicaciones ML T8c) ─────
    # `PUT /api/items/{item_id}/data` (title / pictures / attributes, only the keys sent) and
    # `PUT /api/items/{item_id}/description` on the proxy, stamped `data_write` / `description_write`.

    async def put_item_data(self, item_id: str, body: Dict) -> Dict:
        """Writes `body` (any of `title`, `pictures: [{id}]`, `attributes: [{id, value_name}]`) to the item.
        Single-shot, no retry, same contract as `put_item_status`: `{ok, status_code, ambiguous, body}`."""
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.put(f"{self.base_url}/api/items/{item_id}/data", json=body)
        except Exception as e:
            logger.error(f"Error (ambiguo) actualizando los datos del item {item_id}: {_describe_exc(e)}")
            return {"ok": False, "status_code": None, "ambiguous": True, "body": None}

        return self._classify_proxy_stamped_write(response, "data_write")

    async def put_item_description(self, item_id: str, plain_text: str) -> Dict:
        """Replaces the item's description. Single-shot, no retry: `{ok, status_code, ambiguous, body}`."""
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.put(
                    f"{self.base_url}/api/items/{item_id}/description", json={"plain_text": plain_text}
                )
        except Exception as e:
            logger.error(f"Error (ambiguo) actualizando la descripción del item {item_id}: {_describe_exc(e)}")
            return {"ok": False, "status_code": None, "ambiguous": True, "body": None}

        return self._classify_proxy_stamped_write(response, "description_write")

    async def get_pxq_seller_shipping_cost(self, item_id: str, quantity: int, tier_price: float) -> Optional[float]:
        """Fetches the whole-shipment shipping cost for an N-unit PxQ tier
        order, via the proxy route `GET /api/shipping/seller-cost`.

        NOTE: this route does not exist on the ml-webhook proxy yet. A 404
        is the CURRENT real-world response and is treated identically to
        every other failure mode -- there is no special-casing "route
        absent" as distinct from "server error." Callers (`refresh_tier_shipping`
        in `pxq_markup_service.py`) treat None as `shipping_unavailable` and
        MUST NOT fabricate a 0 or a markup from it.

        Same None-on-anything collapse shape as `get_item_full`
        (:479-494) / `post_pxq_prices` classification (:574-599): 404,
        any other non-2xx, a timeout, or a body that does not carry a
        numeric `amount` field all collapse to None. Only a 2xx body with
        a numeric `amount` returns a value.

        Args:
            item_id: The item ID (e.g. MLA2361127120).
            quantity: The tier's `cantidad_minima`.
            tier_price: The tier's `precio_unitario`.

        Returns:
            The whole-shipment cost as a float, or None on any error.
        """
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(
                    f"{self.base_url}/api/shipping/seller-cost",
                    params={"item_id": item_id, "quantity": quantity, "tier_price": tier_price},
                )
                response.raise_for_status()
                body = response.json()
        except Exception as e:
            logger.error(f"Error obteniendo costo de envío PxQ del item {item_id}: {_describe_exc(e)}")
            return None

        if not isinstance(body, dict):
            return None
        amount = body.get("amount")
        if isinstance(amount, bool) or not isinstance(amount, (int, float)):
            return None
        return float(amount)

    async def get_pxq_eligibility(self, item_id: str) -> Optional[Dict]:
        """Fetches the eligibility facts for a PxQ sync: the item's own
        `tags` (must include `standard_price_by_quantity`) and the
        seller's `tags` (must include `business`).

        Returns:
            `{"item_tags": [...], "seller_tags": [...]}`, or None if
            either the item or the seller could not be read -- the
            write path treats None as ineligible (fail-closed).
        """
        item = await self.get_item_full(item_id)
        if item is None:
            return None
        seller_id = item.get("seller_id")
        if seller_id is None:
            return None
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(
                    f"{self.base_url}/api/ml/render", params={"resource": f"/users/{seller_id}", "format": "json"}
                )
                response.raise_for_status()
                seller = response.json()
        except Exception as e:
            logger.error(
                f"Error obteniendo vendedor {seller_id} para elegibilidad PxQ de {item_id}: {_describe_exc(e)}"
            )
            return None
        return {"item_tags": item.get("tags") or [], "seller_tags": seller.get("tags") or []}

    # ── ML Activity bridge (ml-activity-receiver, slice 2) ───────────
    # `GET /api/ml/activity` is a DIFFERENT bridge resource: it is not a
    # `/api/ml/orders?resource=` proxy passthrough, it is ml-webhook's own
    # activity-ping endpoint, hit directly against `self.base_url` and
    # live-verified against it (obs #2008). Response shape, exact:
    # `{"events": [...], "has_more": bool, "next_cursor": str}` -- there
    # is NO `paging` object here, unlike `search_orders`.

    async def get_activity(
        self,
        since: str,
        topics: Optional[List[str]] = None,
        limit: Optional[int] = None,
    ) -> Optional[Dict]:
        """Obtiene una página de actividad (eventos de órdenes/envíos) del
        bridge ml-webhook.

        Args:
            since: El cursor OPAQUO devuelto por la página anterior
                (`next_cursor`), o el valor persistido en
                `MlOpsSyncCursor.activity_cursor`. Nunca se interpreta ni
                se parsea -- es base64 con estructura interna
                (`YTF8Mg==` -> `a1|2`, verificado en vivo), pero acá es
                un string opaco de punta a punta.
            topics: Lista de topics a filtrar (ej. `["orders_v2",
                "shipments"]`). Si es None, no se manda el parámetro y el
                bridge decide el default.
            limit: Tamaño de página pedido. Se reenvía TAL CUAL -- el
                bridge ya lo clampea en 500 del lado del servidor
                (verificado en vivo, obs #2008); reimplementar el mismo
                clamp acá sería una segunda fuente de verdad que puede
                desincronizarse de la del bridge.

        Returns:
            Dict con `events`, `has_more`, `next_cursor`, o None si hay
            timeout/error de red/5xx (retryable).

        Raises:
            ActivityCursorRejected: si el bridge devuelve HTTP 400 (cursor
                inválido). A DIFERENCIA de todo otro método de este
                archivo, esto NO devuelve None -- ver el docstring de
                `ActivityCursorRejected`.
        """
        params: Dict[str, Union[str, int]] = {"since": since}
        if topics:
            params["topics"] = ",".join(topics)
        if limit is not None:
            params["limit"] = limit

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(f"{self.base_url}/api/ml/activity", params=params)

                if response.status_code == 400:
                    raise ActivityCursorRejected(f"Bridge rechazó el cursor de actividad: {response.text}")

                response.raise_for_status()
                return response.json()

        except ActivityCursorRejected:
            raise
        except Exception as e:
            logger.error(f"Error obteniendo actividad ML (since={since!r}): {_describe_exc(e)}")
            return None


# Instancia global del cliente
ml_webhook_client = MLWebhookClient()
