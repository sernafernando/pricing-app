"""The pilot push of price and stock to Tienda Nube (tn-vinculaciones S6, S7).

Only pilot rows (`en_piloto`) in "Fallan en GBP" are pushed, and only a field whose value moved on OUR side since its
baseline (`tn_sync_campos.valor_nuestro_base`): TN's value differing alone never pushes, TN's value stays the default.
Our values come only from Pricing's own tables, the ones the app shows (L11); GBP's report 78 is never read:

| TN field            | Our value (Pricing; pushed when it differs from our base) | TN's current value (`valor_tn`)           |
|---------------------|-----------------------------------------------------------|-------------------------------------------|
| `price`             | (1) `precio_tn.precios_tn_items`                          | `tienda_nube_productos.price` (mirror)    |
| `promotional_price` | none: Pricing has no web/TN promo, never pushed (L4)      | `tienda_nube_productos.promotional_price` |
| `stock`             | (2) `stock_pricing`: `max(productos_erp.stock, 0)`        | TN live: `GET /products/{p}/variants/{v}` |

(1) `precio_tn.precio_tn`: `productos_pricing.precio_web_transferencia` x (1 + `tienda_config.valor` where
    `clave = 'porcentaje_tarjeta_tn'` / 100), rounded to a multiple of $10 with Python's `round` (a tie goes to the
    even ten), kept in cents ("1120.00"); only when `productos_pricing.participa_web_transferencia` is true and there
    is a web price, else none (not pushed). Read in bulk with `precios_tn_items` (`precio_tn_item` for one item); the
    TN publisher calls the same function through `GET /tienda-nube-reconcile/precio-tn`.
(2) `productos_erp.stock` of the item: depot 1, the figure every Pricing screen shows, refreshed by `sync_completo`
    every 10 minutes 06-21. Negative is 0; no `productos_erp` row or a NULL stock is unknown (not pushed).
The mirror (`tienda_nube_productos`) is synced every 15 minutes; TN's live `stock` null means "infinite".

GBP keeps pushing to TN on its own (L11), so each run first compares TN's current values with the baseline's
`valor_tn`: a value that moved without us (GBP or a hand edit in TN), and is not the value we last pushed, is logged
once (`tn_push_log.modo='externo'`) and becomes the baseline's `valor_tn`; our base is untouched, so it is never
fought: only a later change of ours pushes. A TN value that cannot be read is unknown: no detection for it that run.
The mirror is not compared within `MARGEN_ESPEJO` of the baseline being set or of our last push (it may predate them).

Every change is logged as a shadow row ("would push", `tn_push_log.modo='sombra'`) whether the flag is on or off,
without repeating the same value run after run. With `TN_PUSH_PILOTO_HABILITADO` the changes go to TN in batches of
at most 50 variants (`PATCH /products/stock-price`): each field gets a real row; a success moves the baseline to the
value sent and is audited (`TN_VINCULO_EMPUJADO`); a rejection or an ambiguous result (5xx, timeout) keeps the
baseline and is not retried in the same run. A 429 backs off like `tn_publish_core.batch` and, once exhausted, ends
the run. The worker (`tienda_nube.vinculaciones_push`) and "Empujar ahora" share `empujar`.

The worker evaluates only items in the push outbox (`tn_push_pendiente`, `encolar.encolar_tn`): every change that
moves one of our values enqueues its items with a new token, and every night all linked items are enqueued
(`tienda_nube.vinculaciones_revision`). `drenar` takes the due rows 50 items at a time (`SKIP LOCKED`, leased), runs
the above for the pilot rows of those items only, then deletes each done row if its token is unchanged (a newer
enqueue keeps it), stamps `token_empujado` on the item's variants, and backs off a failed one (1, 2, 4, 8 ... 60
minutes). There is no scan of the whole pilot: TN changes made without us are noticed when the item is enqueued.
"""

from __future__ import annotations

import asyncio
import logging
import time
from contextlib import contextmanager
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import and_, case, create_engine, func, or_, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.core.config import settings
from app.core.constants import get_system_user_id
from app.core.database import release_connection
from app.models.auditoria import Auditoria, TipoAccion, de_entidad
from app.models.producto import ProductoERP
from app.models.tienda_nube_producto import TiendaNubeProducto
from app.models.tn_vinculaciones import TnPushLog, TnPushPendiente, TnSyncCampo, TnVinculoVariante
from app.services.precio_tn import precios_tn_items
from app.services.tienda_nube_product_client import MAX_STOCK_PRICE_VARIANTS, TnProductLookupError, TnRateLimited
from app.services.tn_publish_core.batch import DEFAULT_BACKOFF_STEPS, MAX_RATE_LIMIT_ATTEMPTS, RETRY_AFTER_CAP_SECONDS
from app.services.tn_vinculaciones.baseline import texto
from app.services.tn_vinculaciones.correcciones import CorreccionError
from app.services.tn_vinculaciones.encolar import PUSH_ERROR, PUSH_PENDIENTE, encolar_tn

logger = logging.getLogger(__name__)

ESTADO_EMPUJABLE = "falla_gbp"
CAMPOS_EMPUJABLES = ("precio", "stock")  # never `precio_promocional` (L4)
MAX_DETALLE = 500
# The mirror syncs every 15 minutes: within this time of a baseline reset or of our push it may still show the
# value from before them, so it is not compared (a real external change is noticed on a later run).
MARGEN_ESPEJO = timedelta(minutes=30)
# The outbox drain: items per batch (each batch's TN pushes still go 50 variants at a time), batches per run.
LOTE_ITEMS = 50
MAX_LOTES = 10
# A claimed row is not due for this long, so no other drain takes it while TN answers; a crashed run's rows come
# back after it. Longer than the job's deadline.
ARRIENDO = timedelta(minutes=10)
ESPERA_MAXIMA = timedelta(minutes=60)
MAX_ERROR = 300
# Failures in a row before a row is given up as 'error' (shown in the window; only "Empujar ahora" re-opens it).
MAX_INTENTOS = 10
# Only one drain at a time (`drenar`): an item re-enqueued while one drain pushes it is never pushed by another.
DRENAJE_LOCK_KEY = 84_217_032
ENVIO_APAGADO = "El envío a Tienda Nube está apagado."
MOTIVO_EMPUJAR_AHORA = "empujar_ahora"
# The bulk "Empujar ahora" (L-bulk): at most this many variants per action, never while a drain runs.
MAX_MASIVO = 200
EN_CURSO = "Hay un envío automático en curso, probá en un minuto."
SIN_CONEXION_DIRECTA = "No se puede enviar ahora: falta la conexión directa a la base de datos."
SIN_VALORES = "No hay precio ni stock nuestro para enviar."


@dataclass(frozen=True)
class Cambio:
    """One field to push: TN's baseline value (what TN had, as far as we know) and ours now."""

    tn_variant_id: int
    tn_product_id: int
    item_id: int
    campo: str
    valor_tn: str | None
    valor_nuevo: Decimal | int


@dataclass
class ResultadoEmpuje:
    campos: list[dict] = field(default_factory=list)
    detenido: str | None = None  # "429" (retries exhausted) or "deadline" (stop or time is up)
    retry_after: float | None = None

    @property
    def empujados(self) -> int:
        return sum(1 for campo in self.campos if campo["ok"] is True)

    @property
    def fallidos(self) -> int:
        return sum(1 for campo in self.campos if campo["ok"] is not True)


def _numero(valor: str | None) -> Decimal | None:
    if valor is None:
        return None
    try:
        return Decimal(valor)
    except InvalidOperation:
        return None


def decidir(
    fila: TnVinculoVariante,
    base: Mapping[str, TnSyncCampo],
    nuestros: Mapping[str, Decimal | int | None],
    *,
    forzar: bool = False,
) -> list[Cambio]:
    """The fields of one variant to push. Pure: no database, no TN.

    Only a pilot row in falla_gbp with an item. A field is pushed when our value is known and differs (as a number)
    from our base; without a base of ours nothing is pushed (the row joins the pilot first). `forzar` ("Empujar
    ahora") pushes every known value of ours, changed or not.
    """
    if not (fila.en_piloto and fila.estado == ESTADO_EMPUJABLE and fila.item_id is not None):
        return []
    cambios = []
    for campo in CAMPOS_EMPUJABLES:
        actual = nuestros.get(campo)
        if actual is None:
            continue
        fila_base = base.get(campo)
        if not forzar:
            nuestro_base = _numero(fila_base.valor_nuestro_base) if fila_base is not None else None
            if nuestro_base is None or nuestro_base == Decimal(actual):
                continue
        valor_tn = fila_base.valor_tn if fila_base is not None else None
        cambios.append(Cambio(fila.tn_variant_id, fila.tn_product_id, fila.item_id, campo, valor_tn, actual))
    return cambios


def stock_pricing(db: Session, item_ids: Iterable[int | None]) -> dict[int, int | None]:
    """Our stock per item, in one query: `productos_erp.stock` (depot 1, what Pricing shows), a negative one as 0
    (nothing to sell). An item without a `productos_erp` row, or with a NULL stock, is None: unknown, never pushed."""
    ids = sorted({item_id for item_id in item_ids if item_id is not None})
    stock: dict[int, int | None] = dict.fromkeys(ids)
    if ids:
        for item_id, valor in db.query(ProductoERP.item_id, ProductoERP.stock).filter(ProductoERP.item_id.in_(ids)):
            stock[item_id] = None if valor is None else max(int(valor), 0)
    return stock


def _bases(db: Session, ids: Sequence[int]) -> dict[int, dict[str, TnSyncCampo]]:
    """The baseline rows of the variants, by variant and field, in one query."""
    bases: dict[int, dict[str, TnSyncCampo]] = {}
    for campo in db.query(TnSyncCampo).filter(TnSyncCampo.tn_variant_id.in_(ids)) if ids else []:
        bases.setdefault(campo.tn_variant_id, {})[campo.campo] = campo
    return bases


def precios_espejo(db: Session, ids: Sequence[int]) -> dict[int, dict[str, Decimal | None]]:
    """TN's price and promotional price per variant from our mirror (`tienda_nube_productos`), in one query; an
    active row wins over a duplicate, as `baseline._precios_tn`. A NULL price is unknown (left out); a NULL promo is
    TN's "no promo"."""
    espejo: dict[int, dict[str, Decimal | None]] = {}
    if not ids:
        return espejo
    filas = (
        db.query(TiendaNubeProducto.variant_id, TiendaNubeProducto.price, TiendaNubeProducto.promotional_price)
        .filter(TiendaNubeProducto.variant_id.in_(ids))
        .order_by(
            TiendaNubeProducto.variant_id,
            func.coalesce(TiendaNubeProducto.activo, False).desc(),
            TiendaNubeProducto.id.desc(),
        )
    )
    for variant_id, precio, promo in filas:
        if variant_id in espejo:
            continue
        espejo[variant_id] = {"precio_promocional": promo}
        if precio is not None:
            espejo[variant_id]["precio"] = precio
    return espejo


def _stock_de(datos: Mapping[str, Any]) -> tuple[bool, int | None]:
    """(known, stock) of TN's variant: null is TN's "infinite" (known, None); a missing or unreadable one is unknown."""
    if "stock" not in datos:
        return False, None
    if datos["stock"] is None:
        return True, None
    numero = _numero(str(datos["stock"]))
    return (False, None) if numero is None else (True, int(numero))


def leer_stock_tn(
    cliente: Any, pares: Sequence[tuple[int, int]], *, pacer: Any = None, seguir: Callable[[], bool] = lambda: True
) -> tuple[dict[int, int | None], bool]:
    """TN's live stock of each (product, variant), paced: ({variant: stock, None = infinite}, TN asked to wait).
    A failed read, TN's 404 or a stock TN does not give is left out (unknown). A 429 stops the reading, like the
    pushes; so does `seguir()` turning false."""

    async def _leer() -> tuple[dict[int, int | None], bool]:
        leidas: dict[int, int | None] = {}
        for tn_product_id, tn_variant_id in pares:
            if not seguir():
                break
            try:
                datos = await cliente.get_variant(tn_product_id, tn_variant_id, pacer=pacer)
            except TnRateLimited:
                logger.warning("tn-vinculaciones push: TN asked to wait (429) while reading stock, reads stopped")
                return leidas, True
            except TnProductLookupError as exc:
                logger.warning("tn-vinculaciones push: TN stock of %s unknown: %s", tn_variant_id, type(exc).__name__)
                continue
            if datos is None:
                continue
            conocido, stock = _stock_de(datos)
            if conocido:
                leidas[tn_variant_id] = stock
        return leidas, False

    return asyncio.run(_leer())


def _igual(guardado: str | None, valor: Decimal | int | None) -> bool:
    """A stored text value and a value, compared as numbers (both None is equal)."""
    if guardado is None or valor is None:
        return guardado is None and valor is None
    numero = _numero(guardado)
    return numero is not None and numero == Decimal(valor)


def _utc(momento: datetime | None) -> datetime | None:
    """A stored time as aware UTC (a naive one is UTC, as the database writes it)."""
    if momento is None or momento.tzinfo is not None:
        return momento
    return momento.replace(tzinfo=UTC)


def _espejo_reciente(base: TnSyncCampo, ahora: datetime) -> bool:
    """Whether the baseline was reset, or we pushed, within `MARGEN_ESPEJO`: the mirror may predate it."""
    momentos = [momento for momento in (_utc(base.base_el), _utc(base.empujado_el)) if momento is not None]
    return any(ahora - momento < MARGEN_ESPEJO for momento in momentos)


def registrar_externos(
    db: Session,
    bases: Mapping[int, Mapping[str, TnSyncCampo]],
    espejo: Mapping[int, Mapping[str, Decimal | None]],
    stock_tn: Mapping[int, int | None],
) -> int:
    """TN values that changed without us (GBP's own push or a hand edit in TN): one 'externo' row each (TN's
    previous value -> its value now) and the baseline's `valor_tn` follows it. Our base is never touched, so nothing
    is pushed for it (L11). TN showing the value we last pushed is ours, not external: `valor_tn` just follows it.
    Only fields with a baseline and a known TN value now are compared. Returns the rows written; the caller commits."""
    ahora = datetime.now(UTC)
    nuevas = 0
    for tn_variant_id, campos in bases.items():
        actuales: dict[str, Decimal | int | None] = {
            campo: valor
            for campo, valor in espejo.get(tn_variant_id, {}).items()
            if campo in campos and not _espejo_reciente(campos[campo], ahora)
        }
        if tn_variant_id in stock_tn:
            actuales["stock"] = stock_tn[tn_variant_id]
        for campo, actual in actuales.items():
            base = campos.get(campo)
            if base is None or _igual(base.valor_tn, actual):
                continue
            if base.empujado_valor is not None and _igual(base.empujado_valor, actual):
                base.valor_tn = base.empujado_valor
                continue
            db.add(
                TnPushLog(
                    tn_variant_id=tn_variant_id,
                    campo=campo,
                    valor_tn=base.valor_tn,
                    valor_nuevo=texto(actual),
                    modo="externo",
                )
            )
            base.valor_tn = texto(actual)
            nuevas += 1
    db.flush()
    return nuevas


def candidatas(db: Session, item_ids: Sequence[int]) -> list[TnVinculoVariante]:
    """The rows of these items the push considers: in the pilot, in falla_gbp. Never a scan of the whole pilot."""
    if not item_ids:
        return []
    return (
        db.query(TnVinculoVariante)
        .filter(
            TnVinculoVariante.en_piloto.is_(True),
            TnVinculoVariante.estado == ESTADO_EMPUJABLE,
            TnVinculoVariante.item_id.in_(list(item_ids)),
        )
        .order_by(TnVinculoVariante.tn_variant_id)
        .all()
    )


def calcular_cambios(
    db: Session,
    filas: Sequence[TnVinculoVariante],
    *,
    forzar: bool = False,
    bases: Mapping[int, Mapping[str, TnSyncCampo]] | None = None,
) -> list[Cambio]:
    """`decidir` for each row, with our current price and stock (Pricing's, see the table above) and its baseline
    (read in one query unless given). A constant number of queries, whatever the number of rows."""
    if bases is None:
        bases = _bases(db, [fila.tn_variant_id for fila in filas])
    stock = stock_pricing(db, [fila.item_id for fila in filas])
    precios = precios_tn_items(db, [fila.item_id for fila in filas])
    cambios = []
    for fila in filas:
        nuestros = {"precio": precios.get(fila.item_id), "stock": stock.get(fila.item_id)}
        cambios += decidir(fila, bases.get(fila.tn_variant_id, {}), nuestros, forzar=forzar)
    return cambios


def _ultimas_sombras(db: Session, cambios: Sequence[Cambio]) -> dict[tuple[int, str], str | None]:
    """The latest shadow `valor_nuevo` of each (variant, field) of the changes, in one query (the highest id per
    pair, joined back); a pair without a shadow row is left out."""
    if not cambios:
        return {}
    ultimos_ids = (
        db.query(func.max(TnPushLog.id).label("id"))
        .filter(
            TnPushLog.modo == "sombra",
            TnPushLog.tn_variant_id.in_(sorted({cambio.tn_variant_id for cambio in cambios})),
            TnPushLog.campo.in_(sorted({cambio.campo for cambio in cambios})),
        )
        .group_by(TnPushLog.tn_variant_id, TnPushLog.campo)
        .subquery()
    )
    filas = db.query(TnPushLog.tn_variant_id, TnPushLog.campo, TnPushLog.valor_nuevo).join(
        ultimos_ids, TnPushLog.id == ultimos_ids.c.id
    )
    return {(tn_variant_id, campo): valor for tn_variant_id, campo, valor in filas}


def registrar_sombra(db: Session, cambios: Iterable[Cambio]) -> int:
    """One shadow row per change, unless the latest shadow row of that variant and field already has this value.
    Returns the rows written. The caller commits."""
    cambios = list(cambios)
    ultimas = _ultimas_sombras(db, cambios)
    nuevas = 0
    for cambio in cambios:
        clave = (cambio.tn_variant_id, cambio.campo)
        if clave in ultimas and _igual(ultimas[clave], cambio.valor_nuevo):
            continue
        ultimas[clave] = texto(cambio.valor_nuevo)
        db.add(
            TnPushLog(
                tn_variant_id=cambio.tn_variant_id,
                campo=cambio.campo,
                valor_tn=cambio.valor_tn,
                valor_nuevo=texto(cambio.valor_nuevo),
                modo="sombra",
            )
        )
        nuevas += 1
    db.flush()
    return nuevas


def _lotes(cambios: Sequence[Cambio]) -> list[list[Cambio]]:
    """The changes in batches of at most `MAX_STOCK_PRICE_VARIANTS` variants; a variant's fields stay together."""
    por_variante: dict[int, list[Cambio]] = {}
    for cambio in cambios:
        por_variante.setdefault(cambio.tn_variant_id, []).append(cambio)
    grupos = list(por_variante.values())
    return [
        [cambio for grupo in grupos[i : i + MAX_STOCK_PRICE_VARIANTS] for cambio in grupo]
        for i in range(0, len(grupos), MAX_STOCK_PRICE_VARIANTS)
    ]


def _cuerpo(lote: Sequence[Cambio]) -> list[dict]:
    """TN's body: per product, its variants with only the fields being pushed."""
    productos: dict[int, dict[int, dict]] = {}
    for cambio in lote:
        variante = productos.setdefault(cambio.tn_product_id, {}).setdefault(
            cambio.tn_variant_id, {"id": cambio.tn_variant_id}
        )
        if cambio.campo == "precio":
            variante["price"] = texto(cambio.valor_nuevo)
        else:
            variante["inventory_levels"] = [{"stock": int(cambio.valor_nuevo)}]
    return [{"id": product_id, "variants": list(variantes.values())} for product_id, variantes in productos.items()]


def _dormir(segundos: float) -> None:
    time.sleep(segundos)


def _enviar(
    cliente: Any, lote: Sequence[Cambio], pacer: Any, max_intentos_429: int, seguir: Callable[[], bool]
) -> tuple[dict | None, TnRateLimited | None]:
    """One PATCH, retrying a 429 with `tn_publish_core.batch`'s backoff (Retry-After capped, else 1/2/4/8 s).
    (response, None); (None, the last 429) when the retries ran out; (None, None) when told to stop while waiting."""
    intento = 0
    while True:
        try:
            return asyncio.run(cliente.patch_stock_price(_cuerpo(lote), pacer=pacer)), None
        except TnRateLimited as exc:
            if intento >= max_intentos_429:
                return None, exc
            espera = (
                min(exc.retry_after, RETRY_AFTER_CAP_SECONDS)
                if exc.retry_after
                else DEFAULT_BACKOFF_STEPS[min(intento, len(DEFAULT_BACKOFF_STEPS) - 1)]
            )
            if not seguir():
                return None, None
            _dormir(espera)
            intento += 1


def _resultado_tn(respuesta: dict | None, limitado: TnRateLimited | None) -> tuple[bool | None, int | None, str]:
    """(ok, status, detail) of one batch: ok None when the outcome is unknown (5xx, timeout)."""
    if limitado is not None:
        return False, 429, "Tienda Nube pidió esperar (429) y se agotaron los reintentos"
    status = respuesta["status_code"]
    if respuesta["ok"]:
        return True, status, "ok"
    if respuesta["ambiguous"]:
        return None, status, "Resultado desconocido (sin respuesta o error de Tienda Nube): no se reintenta"
    return False, status, f"Rechazado por Tienda Nube: {respuesta.get('body')}"[:MAX_DETALLE]


def _registrar(
    db: Session,
    lote: Sequence[Cambio],
    resultado_tn: tuple[bool | None, int | None, str],
    *,
    usuario_id: int | None,
    usuario_auditoria: int,
    motivo: str | None,
    resultado: ResultadoEmpuje,
) -> None:
    """Real log rows for the batch; on success, the baseline moves to the value sent and each variant is audited.
    The batch's baselines are read in one query: the session objects `_bases` loaded, refreshed after the commits
    before this batch (a baseline dropped meanwhile, by a link change, is created again rather than failing)."""
    ok, status, detalle = resultado_tn
    ahora = datetime.now(UTC)
    bases = _bases(db, sorted({cambio.tn_variant_id for cambio in lote})) if ok is True else {}
    antes: dict[int, dict[str, str | None]] = {}
    despues: dict[int, dict[str, str | None]] = {}
    for cambio in lote:
        valor = texto(cambio.valor_nuevo)
        db.add(
            TnPushLog(
                tn_variant_id=cambio.tn_variant_id,
                campo=cambio.campo,
                valor_tn=cambio.valor_tn,
                valor_nuevo=valor,
                modo="real",
                ok=ok,
                status_code=status,
                detalle=detalle,
                usuario_id=usuario_id,
            )
        )
        resultado.campos.append(
            {
                "tn_variant_id": cambio.tn_variant_id,
                "campo": cambio.campo,
                "valor_tn": cambio.valor_tn,
                "valor_nuevo": valor,
                "ok": ok,
                "status_code": status,
                "detalle": detalle,
            }
        )
        if ok is not True:
            continue
        base = bases.get(cambio.tn_variant_id, {}).get(cambio.campo)
        if base is None:
            base = TnSyncCampo(tn_variant_id=cambio.tn_variant_id, campo=cambio.campo, base_el=ahora)
            db.add(base)
            bases.setdefault(cambio.tn_variant_id, {})[cambio.campo] = base
        base.valor_tn = base.valor_nuestro_base = base.empujado_valor = valor
        base.empujado_el = ahora
        antes.setdefault(cambio.tn_variant_id, {})[cambio.campo] = cambio.valor_tn
        despues.setdefault(cambio.tn_variant_id, {})[cambio.campo] = valor
    comentario = f"status {status}" + (f" · {motivo}" if motivo else "")
    items = {cambio.tn_variant_id: cambio.item_id for cambio in lote}
    for tn_variant_id, valores in despues.items():
        db.add(
            Auditoria(
                **de_entidad(TipoAccion.TN_VINCULO_EMPUJADO, tn_variant_id, item_id=items[tn_variant_id]),
                usuario_id=usuario_auditoria,
                tipo_accion=TipoAccion.TN_VINCULO_EMPUJADO,
                valores_anteriores=antes[tn_variant_id],
                valores_nuevos=valores,
                comentario=comentario[:MAX_DETALLE],
            )
        )


def empujar(
    db: Session,
    cambios: Sequence[Cambio],
    *,
    cliente: Any,
    usuario_id: int | None = None,
    motivo: str | None = None,
    pacer: Any = None,
    max_intentos_429: int = MAX_RATE_LIMIT_ATTEMPTS,
    seguir: Callable[[], bool] = lambda: True,
) -> ResultadoEmpuje:
    """Push the changes to TN, batch by batch, committing each batch's log, baseline and audit right after TN
    answers (and the caller's pending writes first), so no transaction stays open while TN answers. Stops before a
    batch when `seguir()` is false, and after a batch whose 429 retries ran out. `usuario_id` None is the worker:
    its audit rows are the system user's."""
    resultado = ResultadoEmpuje()
    if not cambios:
        return resultado
    usuario_auditoria = usuario_id if usuario_id is not None else get_system_user_id(db)
    db.commit()
    for lote in _lotes(cambios):
        if not seguir():
            resultado.detenido = "deadline"
            break
        respuesta, limitado = _enviar(cliente, lote, pacer, max_intentos_429, seguir)
        if respuesta is None and limitado is None:
            resultado.detenido = "deadline"
            break
        _registrar(
            db,
            lote,
            _resultado_tn(respuesta, limitado),
            usuario_id=usuario_id,
            usuario_auditoria=usuario_auditoria,
            motivo=motivo,
            resultado=resultado,
        )
        db.commit()
        if limitado is not None:
            logger.warning("tn-vinculaciones push: 429 retries exhausted, run stopped")
            resultado.detenido, resultado.retry_after = "429", limitado.retry_after
            break
    return resultado


@dataclass(frozen=True)
class Pendiente:
    """One claimed outbox row: the item, the token read and the failures so far."""

    item_id: int
    token: str
    intentos: int


@dataclass
class Ronda:
    """The evaluation of one batch of items."""

    habilitado: bool
    candidatos: int
    cambios: list[Cambio] = field(default_factory=list)
    sombra_nuevas: int = 0
    externos: int = 0
    lectura_limitada: bool = False  # TN answered 429 while reading its stock: nothing was pushed
    empuje: ResultadoEmpuje | None = None


@dataclass
class Drenaje:
    """One drain run (`tienda_nube.vinculaciones_push`): its batches added up."""

    habilitado: bool
    lotes: int = 0
    items: int = 0
    hechos: int = 0  # rows deleted (or kept for a newer token): their values were evaluated, and pushed if due
    reintentos: int = 0  # rows kept with a backoff: a TN rejection, an unknown result or a 429
    errores: int = 0  # rows given up as 'error' on their `MAX_INTENTOS`-th failure
    liberados: int = 0  # rows due again now, untouched: the run stopped before pushing them
    candidatos: int = 0
    cambios: int = 0
    sombra_nuevas: int = 0
    externos: int = 0
    empujados: int = 0
    fallidos: int = 0
    detenido: str | None = None  # "429", "deadline", "drenaje_en_curso" or "sin_conexion_directa"

    def sumar(self, ronda: Ronda, hechos: int, reintentos: int, liberados: int, items: int) -> None:
        self.lotes += 1
        self.items += items
        self.hechos += hechos
        self.reintentos += reintentos
        self.liberados += liberados
        self.candidatos += ronda.candidatos
        self.cambios += len(ronda.cambios)
        self.sombra_nuevas += ronda.sombra_nuevas
        self.externos += ronda.externos
        if ronda.empuje is not None:
            self.empujados += ronda.empuje.empujados
            self.fallidos += ronda.empuje.fallidos
        if ronda.lectura_limitada:
            self.detenido = "429"
        elif ronda.empuje is not None and ronda.empuje.detenido:
            self.detenido = ronda.empuje.detenido

    def detalle(self) -> dict:
        detalle = {
            "habilitado": self.habilitado,
            "lotes": self.lotes,
            "items": self.items,
            "hechos": self.hechos,
            "reintentos": self.reintentos,
            "liberados": self.liberados,
            "candidatos": self.candidatos,
            "cambios": self.cambios,
            "sombra_nuevas": self.sombra_nuevas,
            "externos": self.externos,
            "empujados": self.empujados,
            "fallidos": self.fallidos,
        }
        if self.errores:
            detalle["errores"] = self.errores
        if self.detenido:
            detalle["detenido"] = self.detenido
        return detalle


def espera_reintento(intentos: int) -> timedelta:
    """The backoff after the `intentos`-th failure in a row: 1, 2, 4, 8 ... minutes, at most `ESPERA_MAXIMA`."""
    return min(timedelta(minutes=2 ** min(max(intentos - 1, 0), 10)), ESPERA_MAXIMA)


def reclamar(db: Session, limite: int) -> list[Pendiente]:
    """Take up to `limite` due outbox rows (oldest due first), skipping rows another drain holds (`SKIP LOCKED` on
    Postgres), and lease them for `ARRIENDO` so no other drain takes them while TN answers (a crashed run's rows come
    back after it). Commits, so no lock is held while TN answers."""
    ahora = datetime.now(UTC)
    query = (
        db.query(TnPushPendiente.item_id, TnPushPendiente.token, TnPushPendiente.intentos)
        .filter(TnPushPendiente.estado == PUSH_PENDIENTE, TnPushPendiente.proximo_intento_at <= ahora)
        .order_by(TnPushPendiente.proximo_intento_at, TnPushPendiente.item_id)
        .limit(limite)
    )
    if db.get_bind().dialect.name == "postgresql":
        query = query.with_for_update(skip_locked=True)
    pendientes = [Pendiente(int(item_id), token, int(intentos or 0)) for item_id, token, intentos in query.all()]
    if pendientes:
        db.query(TnPushPendiente).filter(TnPushPendiente.item_id.in_([p.item_id for p in pendientes])).update(
            {TnPushPendiente.proximo_intento_at: ahora + ARRIENDO}, synchronize_session=False
        )
    db.commit()
    return pendientes


def evaluar(
    db: Session,
    item_ids: Sequence[int],
    *,
    habilitado: bool,
    cliente: Callable[[], Any],
    pacer: Any = None,
    seguir: Callable[[], bool] = lambda: True,
) -> Ronda:
    """The pilot rows of these items only, flag on or off: TN's current values (mirror for price and promo, live for
    stock, only of the variants with that baseline field) and their external changes ('externo' rows,
    `registrar_externos`), then the changed fields of ours and their shadow rows; with the flag on, the push. TN is
    asked nothing (and `cliente()` is not called) when there is nothing to read or push. After a 429 while reading,
    nothing is pushed (TN asked to wait)."""
    filas = candidatas(db, item_ids)
    if not filas:
        return Ronda(habilitado=habilitado, candidatos=0)
    bases = _bases(db, [fila.tn_variant_id for fila in filas])
    espejo = precios_espejo(db, [fila.tn_variant_id for fila in filas])
    pares = [(fila.tn_product_id, fila.tn_variant_id) for fila in filas if "stock" in bases.get(fila.tn_variant_id, {})]
    release_connection(db)  # nothing held while TN answers
    stock_tn, limitado = leer_stock_tn(cliente(), pares, pacer=pacer, seguir=seguir) if pares else ({}, False)
    externos = registrar_externos(db, bases, espejo, stock_tn)
    cambios = calcular_cambios(db, filas, bases=bases)
    sombra = registrar_sombra(db, cambios)
    db.commit()
    resultado = None
    if habilitado and cambios and not limitado and seguir():
        resultado = empujar(db, cambios, cliente=cliente(), pacer=pacer, seguir=seguir)
    return Ronda(
        habilitado=habilitado,
        candidatos=len(filas),
        cambios=cambios,
        sombra_nuevas=sombra,
        externos=externos,
        lectura_limitada=limitado,
        empuje=resultado,
    )


def _desenlace(
    pendientes: Sequence[Pendiente], ronda: Ronda
) -> tuple[list[Pendiente], list[tuple[Pendiente, str]], list[Pendiente]]:
    """(done, failed with their reason, released) items of an evaluated batch. Done: nothing of it to push, the flag
    off (the shadow log is the work), or every field of it pushed. Failed: a field TN rejected or answered unknown,
    a 429 that stopped the run before its push, or a 429 while reading TN's stock. Released: the run stopped
    (deadline or stopping) before its push."""
    if ronda.lectura_limitada:
        error = "Tienda Nube pidió esperar (429) al leer el stock"
        return [], [(p, error) for p in pendientes], []
    por_item: dict[int, list[Cambio]] = {}
    for cambio in ronda.cambios:
        por_item.setdefault(cambio.item_id, []).append(cambio)
    enviados = (
        {(campo["tn_variant_id"], campo["campo"]): campo for campo in ronda.empuje.campos} if ronda.empuje else {}
    )
    detenido_429 = ronda.empuje is not None and ronda.empuje.detenido == "429"
    hechos: list[Pendiente] = []
    fallidos: list[tuple[Pendiente, str]] = []
    liberados: list[Pendiente] = []
    for pendiente in pendientes:
        propios = por_item.get(pendiente.item_id, [])
        if not ronda.habilitado or not propios:
            hechos.append(pendiente)
            continue
        resultados = [enviados.get((cambio.tn_variant_id, cambio.campo)) for cambio in propios]
        malos = [r for r in resultados if r is not None and r["ok"] is not True]
        if malos:
            fallidos.append((pendiente, f"status {malos[0]['status_code']}: {malos[0]['detalle']}"))
        elif all(r is not None for r in resultados):
            hechos.append(pendiente)
        elif detenido_429:
            fallidos.append((pendiente, "Tienda Nube pidió esperar (429): no se envió"))
        else:
            liberados.append(pendiente)
    return hechos, fallidos, liberados


def _mismo_token(pendiente: Pendiente) -> Any:
    return and_(TnPushPendiente.item_id == pendiente.item_id, TnPushPendiente.token == pendiente.token)


def cerrar(
    db: Session,
    hechos: Sequence[Pendiente],
    fallidos: Sequence[tuple[Pendiente, str]],
    liberados: Sequence[Pendiente],
) -> None:
    """Settle a batch and commit. A done row is deleted only if its token is still the one read (compare-and-delete:
    a newer enqueue keeps it due), and the read token goes to its item's variants as `token_empujado`. A failed row
    gets `intentos + 1`, `espera_reintento` and the reason, and on its `MAX_INTENTOS`-th failure becomes 'error'
    (never taken again until a person re-opens it); a released row is due again now, its retries untouched.
    A row whose token changed meanwhile is left as the new enqueue set it."""
    ahora = datetime.now(UTC)
    if hechos:
        tokens = {p.item_id: p.token for p in hechos}
        db.query(TnVinculoVariante).filter(TnVinculoVariante.item_id.in_(list(tokens))).update(
            {TnVinculoVariante.token_empujado: case(tokens, value=TnVinculoVariante.item_id)},
            synchronize_session=False,
        )
        db.query(TnPushPendiente).filter(or_(*(_mismo_token(p) for p in hechos))).delete(synchronize_session=False)
    for pendiente, error in fallidos:
        intentos = pendiente.intentos + 1
        db.query(TnPushPendiente).filter(_mismo_token(pendiente)).update(
            {
                TnPushPendiente.intentos: intentos,
                TnPushPendiente.proximo_intento_at: ahora + espera_reintento(intentos),
                TnPushPendiente.ultimo_error: error[:MAX_ERROR],
                TnPushPendiente.estado: PUSH_ERROR if intentos >= MAX_INTENTOS else PUSH_PENDIENTE,
            },
            synchronize_session=False,
        )
        if intentos >= MAX_INTENTOS:
            logger.warning("TN push: item %s given up after %d failures: %s", pendiente.item_id, intentos, error)
    if liberados:
        db.query(TnPushPendiente).filter(or_(*(_mismo_token(p) for p in liberados))).update(
            {TnPushPendiente.proximo_intento_at: ahora}, synchronize_session=False
        )
    db.commit()


@contextmanager
def _un_drenaje(db: Session) -> Iterator[str | None]:
    """None when this drain may run, else why not. The lock is a session-level `pg_try_advisory_lock(DRENAJE_LOCK_KEY)`
    on a connection of its own to `DATABASE_URL_DIRECT` (no pool), held for the whole drain with no transaction open,
    unlocked and closed in `finally`. Never on the app engine: it goes through PgBouncer in transaction mode, where a
    session lock stays on whatever server connection ran it (it leaks after a commit, and the unlock can land on
    another one). A transaction lock does not fit either: the drain commits after every phase, and a connection idle
    in a transaction is killed after 120 s. Closing a no-pool connection ends its server session, so a failure, even
    of the unlock, never leaves the lock held. Without `DATABASE_URL_DIRECT` nothing is drained (no exclusion is
    possible); other dialects (SQLite tests) always run."""
    if db.get_bind().dialect.name != "postgresql":
        yield None
        return
    if not settings.DATABASE_URL_DIRECT:
        logger.error("TN push drain: DATABASE_URL_DIRECT is not set, nothing drained (no safe single-drain lock)")
        yield "sin_conexion_directa"
        return
    motor = create_engine(settings.DATABASE_URL_DIRECT, poolclass=NullPool)
    try:
        with motor.connect() as conn:
            tomado = bool(conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": DRENAJE_LOCK_KEY}).scalar())
            conn.commit()  # no transaction stays open while the drain runs
            try:
                yield None if tomado else "drenaje_en_curso"
            finally:
                if tomado:
                    conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": DRENAJE_LOCK_KEY})
                    conn.commit()
    finally:
        motor.dispose()


def drenar(
    db: Session,
    *,
    habilitado: bool,
    nuevo_cliente: Callable[[], Any],
    pacer: Any = None,
    seguir: Callable[[], bool] = lambda: True,
) -> Drenaje:
    """One drain run: due outbox rows, `LOTE_ITEMS` items per batch, at most `MAX_LOTES` batches; each batch is
    claimed (`reclamar`), evaluated for those items only (`evaluar`) and settled (`cerrar`). Only enqueued items are
    ever read or pushed. Stops when nothing is due, when `seguir()` turns false, or after a batch TN stopped with a
    429. A re-run with nothing due does nothing. The TN client is built once, on first use. Only one drain runs at a
    time (`_un_drenaje`): while another holds it, or without a direct connection to hold it on, this one touches
    nothing and reports why in `detenido` ('drenaje_en_curso', 'sin_conexion_directa')."""
    with _un_drenaje(db) as impedimento:
        if impedimento:
            return Drenaje(habilitado=habilitado, detenido=impedimento)
        return _drenar(db, habilitado=habilitado, nuevo_cliente=nuevo_cliente, pacer=pacer, seguir=seguir)


def _drenar(
    db: Session,
    *,
    habilitado: bool,
    nuevo_cliente: Callable[[], Any],
    pacer: Any,
    seguir: Callable[[], bool],
) -> Drenaje:
    drenaje = Drenaje(habilitado=habilitado)
    clientes: list[Any] = []

    def cliente() -> Any:
        if not clientes:
            clientes.append(nuevo_cliente())
        return clientes[0]

    for _ in range(MAX_LOTES):
        if not seguir():
            break
        pendientes = reclamar(db, LOTE_ITEMS)
        if not pendientes:
            break
        ronda = evaluar(
            db, [p.item_id for p in pendientes], habilitado=habilitado, cliente=cliente, pacer=pacer, seguir=seguir
        )
        hechos, fallidos, liberados = _desenlace(pendientes, ronda)
        cerrar(db, hechos, fallidos, liberados)
        drenaje.sumar(ronda, len(hechos), len(fallidos), len(liberados), len(pendientes))
        drenaje.errores += sum(1 for p, _ in fallidos if p.intentos + 1 >= MAX_INTENTOS)
        if drenaje.detenido or len(pendientes) < LOTE_ITEMS:
            break
    return drenaje


def empujar_ahora(db: Session, tn_variant_id: int, *, motivo: str, usuario_id: int, cliente: Any) -> ResultadoEmpuje:
    """ "Empujar ahora": push our current price and stock (stock only when known) of one pilot row in falla_gbp,
    changed or not, through `empujar`. A 429 is not waited on: the user sees it at once. Refused (409, nothing sent
    or written) while `TN_PUSH_PILOTO_HABILITADO` is off, whoever calls it. A person pushing it re-opens its item's
    outbox row if it was given up ('error'), so the drain evaluates every variant of the item again."""
    if not settings.TN_PUSH_PILOTO_HABILITADO:
        raise CorreccionError(409, ENVIO_APAGADO)
    fila = db.get(TnVinculoVariante, tn_variant_id)
    rechazo = _no_empujable(fila)
    if rechazo:
        raise CorreccionError(*rechazo)
    cambios = calcular_cambios(db, [fila], forzar=True)
    if not cambios:
        raise CorreccionError(409, SIN_VALORES)
    resultado = empujar(db, cambios, cliente=cliente, usuario_id=usuario_id, motivo=motivo, max_intentos_429=0)
    _reabrir_errores(db, [fila.item_id])
    return resultado


def _no_empujable(fila: TnVinculoVariante | None) -> tuple[int, str] | None:
    """Why a variant cannot be pushed by hand (status, message), or None: only pilot rows in Fallan en GBP."""
    if fila is None:
        return 404, "No existe esa variante."
    if not fila.en_piloto:
        return 409, "La variante no está en el piloto."
    if fila.estado != ESTADO_EMPUJABLE or fila.item_id is None:
        return 409, "Solo se envían a Tienda Nube las variantes de Fallan en GBP."
    return None


def _reabrir_errores(db: Session, item_ids: Sequence[int]) -> None:
    """A person pushing these items re-opens their given-up outbox rows ('error'), so the drain evaluates every
    variant of each item again."""
    caidos = [
        item_id
        for (item_id,) in db.query(TnPushPendiente.item_id).filter(
            TnPushPendiente.item_id.in_(sorted(set(item_ids))), TnPushPendiente.estado == PUSH_ERROR
        )
    ]
    if caidos:
        encolar_tn(db, caidos, MOTIVO_EMPUJAR_AHORA, reabrir_errores=True)


@dataclass
class ResultadoMasivo:
    """The bulk push: the variants every field of which TN took, and the others with the reason."""

    enviadas: list[int] = field(default_factory=list)
    fallidas: list[tuple[int, str]] = field(default_factory=list)


def _motivo_fallo(campo: dict) -> str:
    detalle = f": {campo['detalle']}" if campo.get("detalle") else ""
    if campo["ok"] is None:
        return f"{campo['campo']}: Tienda Nube no confirmó el resultado (status {campo['status_code']}){detalle}"
    return f"{campo['campo']}: status {campo['status_code']}{detalle}"


def empujar_varios(
    db: Session, tn_variant_ids: Sequence[int] | None, *, motivo: str, usuario_id: int, cliente: Any
) -> ResultadoMasivo:
    """The bulk "Empujar ahora" (L-bulk): our current price and stock of the given variants (None: every pilot row in
    Fallan en GBP, at most `MAX_MASIVO`), changed or not, in TN batches, one reason for all. The single push's rules:
    the flag, pilot rows in Fallan en GBP only (the others are listed with the reason), never the promo, a given-up
    item back to the queue. It holds the drain's lock (`_un_drenaje`) while it pushes, so a drain and a bulk push
    never run at the same time; when one is running it refuses (409) without sending anything. A 429 is not waited
    on: the variants not sent are listed with it."""
    if not settings.TN_PUSH_PILOTO_HABILITADO:
        raise CorreccionError(409, ENVIO_APAGADO)
    with _un_drenaje(db) as impedimento:
        if impedimento == "drenaje_en_curso":
            raise CorreccionError(409, EN_CURSO)
        if impedimento:
            raise CorreccionError(503, SIN_CONEXION_DIRECTA)
        return _empujar_varios(db, tn_variant_ids, motivo=motivo, usuario_id=usuario_id, cliente=cliente)


def _empujar_varios(
    db: Session, tn_variant_ids: Sequence[int] | None, *, motivo: str, usuario_id: int, cliente: Any
) -> ResultadoMasivo:
    resultado = ResultadoMasivo()
    if tn_variant_ids is None:
        filas = (
            db.query(TnVinculoVariante)
            .filter(
                TnVinculoVariante.en_piloto.is_(True),
                TnVinculoVariante.estado == ESTADO_EMPUJABLE,
                TnVinculoVariante.item_id.isnot(None),
            )
            .order_by(TnVinculoVariante.tn_variant_id)
            .all()
        )
        if len(filas) > MAX_MASIVO:
            raise CorreccionError(
                422,
                f"Hay {len(filas)} variantes en el piloto: se envían hasta {MAX_MASIVO} por vez. Tildá las que quieras enviar.",
            )
    else:
        ids = list(dict.fromkeys(tn_variant_ids))
        por_id = {
            f.tn_variant_id: f for f in db.query(TnVinculoVariante).filter(TnVinculoVariante.tn_variant_id.in_(ids))
        }
        filas = []
        for tn_variant_id in ids:
            rechazo = _no_empujable(por_id.get(tn_variant_id))
            if rechazo:
                resultado.fallidas.append((tn_variant_id, rechazo[1]))
            else:
                filas.append(por_id[tn_variant_id])
    cambios = calcular_cambios(db, filas, forzar=True)
    con_valores = {cambio.tn_variant_id for cambio in cambios}
    envio = empujar(db, cambios, cliente=cliente, usuario_id=usuario_id, motivo=motivo, max_intentos_429=0)
    por_variante: dict[int, list[dict]] = {}
    for campo in envio.campos:
        por_variante.setdefault(campo["tn_variant_id"], []).append(campo)
    for fila in filas:
        if fila.tn_variant_id not in con_valores:
            resultado.fallidas.append((fila.tn_variant_id, SIN_VALORES))
            continue
        campos = por_variante.get(fila.tn_variant_id)
        if not campos:
            no_enviado = "Tienda Nube pidió esperar (429): no se envió" if envio.detenido == "429" else "No se envió."
            resultado.fallidas.append((fila.tn_variant_id, no_enviado))
            continue
        malos = [campo for campo in campos if campo["ok"] is not True]
        if malos:
            resultado.fallidas.append((fila.tn_variant_id, _motivo_fallo(malos[0])))
        else:
            resultado.enviadas.append(fila.tn_variant_id)
    _reabrir_errores(db, [fila.item_id for fila in filas])
    return resultado
