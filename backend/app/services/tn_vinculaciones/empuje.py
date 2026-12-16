"""The pilot push of price and stock to Tienda Nube (tn-vinculaciones S6, S7).

Only pilot rows (`en_piloto`) in "Fallan en GBP" are pushed, and only a field whose value moved on OUR side since its
baseline (`tn_sync_campos.valor_nuestro_base`): TN's value differing alone never pushes, TN's value stays the default.
Our values come only from Pricing's own tables, the ones the app shows (L11); GBP's report 78 is never read:

| TN field            | Our value (Pricing; pushed when it differs from our base) | TN's current value (`valor_tn`)           |
|---------------------|-----------------------------------------------------------|-------------------------------------------|
| `price`             | (1) `baseline.precio_tn_nuestro`                          | `tienda_nube_productos.price` (mirror)    |
| `promotional_price` | none: Pricing has no web/TN promo, never pushed (L4)      | `tienda_nube_productos.promotional_price` |
| `stock`             | (2) `stock_pricing`: `max(productos_erp.stock, 0)`        | TN live: `GET /products/{p}/variants/{v}` |

(1) `productos_pricing.precio_web_transferencia` x (1 + `tienda_config.valor` where `clave = 'porcentaje_tarjeta_tn'`
    / 100), ROUND_HALF_UP to 0.01; only when `productos_pricing.participa_web_transferencia` is true, else none (not
    pushed). The same formula as the TN publisher (`usePublishPricing.js`).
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
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.constants import get_system_user_id
from app.core.database import release_connection
from app.models.auditoria import Auditoria, TipoAccion, de_entidad
from app.models.producto import ProductoERP
from app.models.tienda_nube_producto import TiendaNubeProducto
from app.models.tn_vinculaciones import TnPushLog, TnSyncCampo, TnVinculoVariante
from app.services.tienda_nube_product_client import MAX_STOCK_PRICE_VARIANTS, TnProductLookupError, TnRateLimited
from app.services.tn_publish_core.batch import DEFAULT_BACKOFF_STEPS, MAX_RATE_LIMIT_ATTEMPTS, RETRY_AFTER_CAP_SECONDS
from app.services.tn_vinculaciones.baseline import precio_tn_nuestro, texto
from app.services.tn_vinculaciones.correcciones import CorreccionError

logger = logging.getLogger(__name__)

ESTADO_EMPUJABLE = "falla_gbp"
CAMPOS_EMPUJABLES = ("precio", "stock")  # never `precio_promocional` (L4)
MAX_DETALLE = 500
# The mirror syncs every 15 minutes: within this time of a baseline reset or of our push it may still show the
# value from before them, so it is not compared (a real external change is noticed on a later run).
MARGEN_ESPEJO = timedelta(minutes=30)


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


def candidatas(db: Session) -> list[TnVinculoVariante]:
    """The rows the push considers: in the pilot, in falla_gbp, with an item."""
    return (
        db.query(TnVinculoVariante)
        .filter(
            TnVinculoVariante.en_piloto.is_(True),
            TnVinculoVariante.estado == ESTADO_EMPUJABLE,
            TnVinculoVariante.item_id.isnot(None),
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
    (read in one query unless given)."""
    if bases is None:
        bases = _bases(db, [fila.tn_variant_id for fila in filas])
    stock = stock_pricing(db, [fila.item_id for fila in filas])
    precios: dict[int, Decimal | None] = {}
    cambios = []
    for fila in filas:
        if fila.item_id is not None and fila.item_id not in precios:
            precios[fila.item_id] = precio_tn_nuestro(db, fila.item_id)
        nuestros = {"precio": precios.get(fila.item_id), "stock": stock.get(fila.item_id)}
        cambios += decidir(fila, bases.get(fila.tn_variant_id, {}), nuestros, forzar=forzar)
    return cambios


def registrar_sombra(db: Session, cambios: Iterable[Cambio]) -> int:
    """One shadow row per change, unless the latest shadow row of that variant and field already has this value.
    Returns the rows written. The caller commits."""
    nuevas = 0
    for cambio in cambios:
        ultima = (
            db.query(TnPushLog.valor_nuevo)
            .filter(
                TnPushLog.tn_variant_id == cambio.tn_variant_id,
                TnPushLog.campo == cambio.campo,
                TnPushLog.modo == "sombra",
            )
            .order_by(TnPushLog.id.desc())
            .first()
        )
        if ultima is not None and _numero(ultima.valor_nuevo) == Decimal(cambio.valor_nuevo):
            continue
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
    """Real log rows for the batch; on success, the baseline moves to the value sent and each variant is audited."""
    ok, status, detalle = resultado_tn
    ahora = datetime.now(UTC)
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
        base = db.get(TnSyncCampo, (cambio.tn_variant_id, cambio.campo))
        if base is None:
            base = TnSyncCampo(tn_variant_id=cambio.tn_variant_id, campo=cambio.campo, base_el=ahora)
            db.add(base)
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


@dataclass
class Ronda:
    habilitado: bool
    candidatos: int
    cambios: int = 0
    sombra_nuevas: int = 0
    externos: int = 0
    lectura_limitada: bool = False  # TN answered 429 while reading its stock: nothing was pushed this run
    empuje: ResultadoEmpuje | None = None

    def detalle(self) -> dict:
        detalle = {
            "habilitado": self.habilitado,
            "candidatos": self.candidatos,
            "cambios": self.cambios,
            "sombra_nuevas": self.sombra_nuevas,
            "externos": self.externos,
            "empujados": self.empuje.empujados if self.empuje else 0,
            "fallidos": self.empuje.fallidos if self.empuje else 0,
        }
        if self.lectura_limitada:
            detalle["detenido"] = "429"
        elif self.empuje and self.empuje.detenido:
            detalle["detenido"] = self.empuje.detenido
        return detalle


def ronda(
    db: Session,
    *,
    habilitado: bool,
    nuevo_cliente: Callable[[], Any],
    pacer: Any = None,
    seguir: Callable[[], bool] = lambda: True,
) -> Ronda:
    """One worker run, flag on or off: TN's current values (mirror for price and promo, live for stock, only of the
    variants with that baseline field) and their external changes ('externo' rows, `registrar_externos`), then the
    changed fields of ours and their shadow rows; with the flag on, the push. Nothing is read when the pilot is
    empty. After a 429 while reading, the run pushes nothing (TN asked to wait; the next run goes on)."""
    filas = candidatas(db)
    if not filas:
        return Ronda(habilitado=habilitado, candidatos=0)
    bases = _bases(db, [fila.tn_variant_id for fila in filas])
    espejo = precios_espejo(db, [fila.tn_variant_id for fila in filas])
    pares = [(fila.tn_product_id, fila.tn_variant_id) for fila in filas if "stock" in bases.get(fila.tn_variant_id, {})]
    release_connection(db)  # nothing held while TN answers
    cliente = nuevo_cliente()
    stock_tn, limitado = leer_stock_tn(cliente, pares, pacer=pacer, seguir=seguir)
    externos = registrar_externos(db, bases, espejo, stock_tn)
    cambios = calcular_cambios(db, filas, bases=bases)
    sombra = registrar_sombra(db, cambios)
    db.commit()
    resultado = None
    if habilitado and cambios and not limitado and seguir():
        resultado = empujar(db, cambios, cliente=cliente, pacer=pacer, seguir=seguir)
    return Ronda(
        habilitado=habilitado,
        candidatos=len(filas),
        cambios=len(cambios),
        sombra_nuevas=sombra,
        externos=externos,
        lectura_limitada=limitado,
        empuje=resultado,
    )


def empujar_ahora(db: Session, tn_variant_id: int, *, motivo: str, usuario_id: int, cliente: Any) -> ResultadoEmpuje:
    """ "Empujar ahora": push our current price and stock (stock only when known) of one pilot row in falla_gbp,
    changed or not, through `empujar`. A 429 is not waited on: the user sees it at once."""
    fila = db.get(TnVinculoVariante, tn_variant_id)
    if fila is None:
        raise CorreccionError(404, "No existe esa variante.")
    if not fila.en_piloto:
        raise CorreccionError(409, "La variante no está en el piloto.")
    if fila.estado != ESTADO_EMPUJABLE or fila.item_id is None:
        raise CorreccionError(409, "Solo se envían a Tienda Nube las variantes de Fallan en GBP.")
    cambios = calcular_cambios(db, [fila], forzar=True)
    if not cambios:
        raise CorreccionError(409, "No hay precio ni stock nuestro para enviar.")
    return empujar(db, cambios, cliente=cliente, usuario_id=usuario_id, motivo=motivo, max_intentos_429=0)
