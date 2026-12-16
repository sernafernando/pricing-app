"""Pilot membership and TN's live values of a variant (tn-vinculaciones S6, S7).

Including a "Fallan en GBP" row reads TN's live price, promo and stock and makes them the baseline, with ours now as
"our base" (`baseline.fijar_base_en_vivo`): nothing is pushed for merely being different. A variant TN cannot read is
rejected, never half-enrolled. Excluding keeps the baseline. Each change is audited (`TN_VINCULO_PILOTO`).

TN is read from the API process here, so not through the worker's module pacer (`tn_api_pacer.pacer` is per process
and the worker's by design): a bulk inclusion uses its own `TnPacer` with no fixed interval, which only holds back
when TN reports an almost empty bucket, and a 429 stops the reading.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy.orm import Session

from app.core.database import release_connection
from app.models.auditoria import Auditoria, TipoAccion, de_entidad
from app.models.tn_vinculaciones import TnVinculoVariante
from app.services.tienda_nube_product_client import TiendaNubeProductClient, TnProductLookupError, TnRateLimited
from app.services.tn_api_pacer import TnPacer
from app.services.tn_vinculaciones import empuje
from app.services.tn_vinculaciones.baseline import fijar_base_en_vivo
from app.services.tn_vinculaciones.correcciones import CorreccionError

ERROR_TN = "No se pudo leer Tienda Nube"
NO_EN_TN = "Tienda Nube no tiene esa variante."
NO_EXISTE = "No existe esa variante."
SOLO_FALLA_GBP = "Solo se pueden incluir variantes de Fallan en GBP."
SIN_ITEM = "La variante no tiene ítem vinculado."
NO_ESTABA = "No estaba en el piloto."
CAMBIO_AL_LEER = "La variante cambió mientras se leía Tienda Nube."
ERROR_GBP_STOCK = "No se pudo leer el stock de GBP. Probá de nuevo en un rato."
INCLUIDA = "Incluida en el piloto"
EXCLUIDA = "Sacada del piloto"


def _decimal(valor: Any) -> Decimal | None:
    if valor is None or valor == "":
        return None
    try:
        return Decimal(str(valor))
    except InvalidOperation:
        return None


def valores_tn(datos: dict) -> dict:
    """TN's variant as the window shows it. TN's `null` stock is "infinite": `stock` None and `stock_ilimitado`."""
    stock = datos.get("stock")
    numero = _decimal(stock)
    return {
        "precio": _decimal(datos.get("price")),
        "precio_promocional": _decimal(datos.get("promotional_price")),
        "stock": None if numero is None else int(numero),
        "stock_ilimitado": "stock" in datos and stock is None,
    }


def leer_en_vivo(db: Session, tn_variant_id: int) -> dict:
    """TN's live price, promo and stock of one variant. 404 when it is not ours or TN does not have it; TN's errors
    (`TnProductLookupError`, `TnRateLimited`) reach the caller."""
    fila = db.get(TnVinculoVariante, tn_variant_id)
    if fila is None:
        raise CorreccionError(404, NO_EXISTE)
    tn_product_id = fila.tn_product_id
    release_connection(db)  # nothing held while TN answers
    datos = asyncio.run(TiendaNubeProductClient().get_variant(tn_product_id, tn_variant_id))
    if datos is None:
        raise CorreccionError(404, NO_EN_TN)
    return {"tn_variant_id": tn_variant_id, **valores_tn(datos)}


def leer_variantes_tn(pares: Sequence[tuple[int, int]]) -> dict[int, dict | str]:
    """TN's live variant for each (product, variant), in order: its data, or the reason it could not be read. After
    a 429 the rest is not read."""

    async def _leer() -> dict[int, dict | str]:
        cliente = TiendaNubeProductClient()
        pacer = TnPacer(min_interval=0)
        leidas: dict[int, dict | str] = {}
        for posicion, (tn_product_id, tn_variant_id) in enumerate(pares):
            try:
                datos = await cliente.get_variant(tn_product_id, tn_variant_id, pacer=pacer)
            except TnRateLimited:
                leidas.update({variante: ERROR_TN for _, variante in pares[posicion:]})
                break
            except TnProductLookupError:
                leidas[tn_variant_id] = ERROR_TN
                continue
            leidas[tn_variant_id] = NO_EN_TN if datos is None else datos
        return leidas

    return asyncio.run(_leer())


def _auditar(db: Session, fila: TnVinculoVariante, antes: bool, motivo: str, usuario_id: int) -> None:
    db.add(
        Auditoria(
            **de_entidad(TipoAccion.TN_VINCULO_PILOTO, fila.tn_variant_id, item_id=fila.item_id),
            usuario_id=usuario_id,
            tipo_accion=TipoAccion.TN_VINCULO_PILOTO,
            valores_anteriores={"en_piloto": antes},
            valores_nuevos={"en_piloto": bool(fila.en_piloto)},
            comentario=motivo,
        )
    )


def _filas(db: Session, ids: Sequence[int], *, bloquear: bool) -> dict[int, TnVinculoVariante]:
    consulta = db.query(TnVinculoVariante).filter(TnVinculoVariante.tn_variant_id.in_(ids))
    if bloquear:
        consulta = consulta.with_for_update()
    return {fila.tn_variant_id: fila for fila in consulta}


def cambiar_piloto(
    db: Session, ids: Sequence[int], *, incluir: bool, motivo: str | None, usuario_id: int
) -> dict[str, list]:
    """Include (only falla_gbp rows, after reading TN live and GBP's stock) or exclude variants. Rows that cannot
    change are listed as rejected with the reason; the rest change. GBP's report failing is a 502 for the whole
    request. The caller commits."""
    ids = list(dict.fromkeys(ids))
    texto = (motivo or "").strip() or (INCLUIDA if incluir else EXCLUIDA)
    rechazadas: list[dict] = []
    actualizadas: list[int] = []

    def rechazar(tn_variant_id: int, razon: str) -> None:
        rechazadas.append({"tn_variant_id": tn_variant_id, "motivo": razon})

    if not incluir:
        filas = _filas(db, ids, bloquear=True)
        for tn_variant_id in ids:
            fila = filas.get(tn_variant_id)
            if fila is None:
                rechazar(tn_variant_id, NO_EXISTE)
            elif not fila.en_piloto:
                rechazar(tn_variant_id, NO_ESTABA)
            else:
                fila.en_piloto = False
                _auditar(db, fila, True, texto, usuario_id)
                actualizadas.append(tn_variant_id)
        db.flush()
        return {"actualizadas": actualizadas, "rechazadas": rechazadas}

    filas = _filas(db, ids, bloquear=False)
    elegibles: list[tuple[int, int, int]] = []  # (variant, product, item) as read
    for tn_variant_id in ids:
        fila = filas.get(tn_variant_id)
        if fila is None:
            rechazar(tn_variant_id, NO_EXISTE)
        elif fila.estado != empuje.ESTADO_EMPUJABLE:
            rechazar(tn_variant_id, SOLO_FALLA_GBP)
        elif fila.item_id is None:
            rechazar(tn_variant_id, SIN_ITEM)
        else:
            elegibles.append((tn_variant_id, fila.tn_product_id, fila.item_id))
    if not elegibles:
        return {"actualizadas": actualizadas, "rechazadas": rechazadas}

    release_connection(db)  # nothing held while GBP and TN answer
    stock = empuje.leer_stock_gbp()
    if stock is None:
        raise CorreccionError(502, ERROR_GBP_STOCK)
    vivas = leer_variantes_tn([(tn_product_id, tn_variant_id) for tn_variant_id, tn_product_id, _ in elegibles])

    filas = _filas(db, [tn_variant_id for tn_variant_id, _, _ in elegibles], bloquear=True)
    for tn_variant_id, _, item_id in elegibles:
        viva = vivas.get(tn_variant_id, ERROR_TN)
        fila = filas.get(tn_variant_id)
        if isinstance(viva, str):
            rechazar(tn_variant_id, viva)
            continue
        if fila is None or fila.estado != empuje.ESTADO_EMPUJABLE or fila.item_id != item_id:
            rechazar(tn_variant_id, CAMBIO_AL_LEER)
            continue
        tn = valores_tn(viva)
        fijar_base_en_vivo(
            db,
            tn_variant_id,
            item_id,
            precio_tn=tn["precio"],
            promo_tn=tn["precio_promocional"],
            stock_tn=tn["stock"],
            stock_nuestro=stock.get(item_id),
        )
        antes = bool(fila.en_piloto)
        fila.en_piloto = True
        _auditar(db, fila, antes, texto, usuario_id)
        actualizadas.append(tn_variant_id)
    db.flush()
    return {"actualizadas": actualizadas, "rechazadas": rechazadas}
