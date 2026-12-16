"""The pilot push of price and stock to Tienda Nube (tn-vinculaciones S6, S7).

Only pilot rows (`en_piloto`) in "Fallan en GBP" are pushed, and only a field whose value moved on OUR side since its
baseline (`tn_sync_campos.valor_nuestro_base`): TN's value differing alone never pushes, TN's value stays the default.
Price is `baseline.precio_tn_nuestro`; stock is GBP report 78's `Stock_Disponible` (unknown = None, never pushed).
Promo is never pushed: Pricing has no promo source (L4).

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
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy.orm import Session

from app.core.constants import get_system_user_id
from app.core.database import release_connection
from app.models.auditoria import Auditoria, TipoAccion, de_entidad
from app.models.tn_vinculaciones import TnPushLog, TnSyncCampo, TnVinculoVariante
from app.services.tienda_nube_product_client import MAX_STOCK_PRICE_VARIANTS, TnRateLimited
from app.services.tn_publish_core.batch import DEFAULT_BACKOFF_STEPS, MAX_RATE_LIMIT_ATTEMPTS, RETRY_AFTER_CAP_SECONDS
from app.services.tn_reconciliation_service import GBPFetchError, _as_optional_int, fetch_gbp_report_78
from app.services.tn_vinculaciones.baseline import precio_tn_nuestro, texto
from app.services.tn_vinculaciones.correcciones import CorreccionError

logger = logging.getLogger(__name__)

ESTADO_EMPUJABLE = "falla_gbp"
CAMPOS_EMPUJABLES = ("precio", "stock")  # never `precio_promocional` (L4)
MAX_DETALLE = 500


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


def stock_por_item(filas: Iterable[Mapping[str, Any]]) -> dict[int, int]:
    """Report 78 rows -> {item: available stock}. Unknown stock is left out (never 0); a negative one (more pending
    than on hand) is 0, nothing to sell. The first row of an item wins."""
    stock: dict[int, int] = {}
    for fila in filas:
        item_id = _as_optional_int(fila.get("Item_ID"))
        disponible = _as_optional_int(fila.get("Stock_Disponible"))
        if item_id is not None and disponible is not None:
            stock.setdefault(item_id, max(disponible, 0))
    return stock


def leer_stock_gbp() -> dict[int, int] | None:
    """Our stock per item from GBP report 78, read once; None when GBP fails (every stock is then unknown)."""
    try:
        filas = asyncio.run(fetch_gbp_report_78())
    except GBPFetchError as exc:
        logger.warning("tn-vinculaciones push: GBP report 78 failed, stock unknown: %s", exc)
        return None
    return stock_por_item(filas)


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
    db: Session, filas: Sequence[TnVinculoVariante], stock: Mapping[int, int] | None, *, forzar: bool = False
) -> list[Cambio]:
    """`decidir` for each row, with our current price and stock and its baseline (read in one query)."""
    bases: dict[int, dict[str, TnSyncCampo]] = {}
    ids = [fila.tn_variant_id for fila in filas]
    for campo in db.query(TnSyncCampo).filter(TnSyncCampo.tn_variant_id.in_(ids)) if ids else []:
        bases.setdefault(campo.tn_variant_id, {})[campo.campo] = campo
    precios: dict[int, Decimal | None] = {}
    cambios = []
    for fila in filas:
        if fila.item_id is not None and fila.item_id not in precios:
            precios[fila.item_id] = precio_tn_nuestro(db, fila.item_id)
        nuestros = {
            "precio": precios.get(fila.item_id),
            "stock": None if stock is None else stock.get(fila.item_id),
        }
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
    stock_conocido: bool = False
    empuje: ResultadoEmpuje | None = None

    def detalle(self) -> dict:
        detalle = {
            "habilitado": self.habilitado,
            "candidatos": self.candidatos,
            "cambios": self.cambios,
            "sombra_nuevas": self.sombra_nuevas,
            "empujados": self.empuje.empujados if self.empuje else 0,
            "fallidos": self.empuje.fallidos if self.empuje else 0,
            "stock_conocido": self.stock_conocido,
        }
        if self.empuje and self.empuje.detenido:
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
    """One worker run: the changed fields of the pilot rows, their shadow rows (always) and, with the flag on, the
    push. GBP's report is read once, and only when the pilot has rows."""
    filas = candidatas(db)
    if not filas:
        return Ronda(habilitado=habilitado, candidatos=0)
    release_connection(db)  # nothing held while GBP answers
    stock = leer_stock_gbp()
    cambios = calcular_cambios(db, filas, stock)
    sombra = registrar_sombra(db, cambios)
    db.commit()
    resultado = None
    if habilitado and cambios and seguir():
        resultado = empujar(db, cambios, cliente=nuevo_cliente(), pacer=pacer, seguir=seguir)
    return Ronda(
        habilitado=habilitado,
        candidatos=len(filas),
        cambios=len(cambios),
        sombra_nuevas=sombra,
        stock_conocido=stock is not None,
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
    release_connection(db)  # nothing held while GBP answers
    cambios = calcular_cambios(db, [fila], leer_stock_gbp(), forzar=True)
    if not cambios:
        raise CorreccionError(409, "No hay precio ni stock nuestro para enviar.")
    return empujar(db, cambios, cliente=cliente, usuario_id=usuario_id, motivo=motivo, max_intentos_429=0)
