"""The "Vinculaciones TN" window's API (tn-vinculaciones T2: S3, S4, S5, S6).

Reads need `tn.vinculaciones.ver`; corrections and "Releer GBP" need `tn.vinculaciones.corregir`. Every correction
is audited (entity `tn_vinculo`) and resets the variant's baseline in the same transaction. Nothing here writes to
`tienda_nube_productos.item_id` or `producto_tn_vinculos` (L3, L4).

T3 (S6, S7): TN's live values of a variant (`ver`); the pilot and "Empujar ahora" need `admin.gestionar_tn_publicacion`,
the existing TN write gate. "Empujar ahora" is the only write to Tienda Nube here, and only with
`TN_PUSH_PILOTO_HABILITADO`. TN calls from this process are not paced by the worker's pacer (see `piloto`).
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.deps import require_permiso
from app.core.config import settings
from app.core.database import get_async_db, get_db, release_connection
from app.models.tn_vinculaciones import ESTADOS
from app.models.usuario import Usuario
from app.schemas.tn_vinculaciones import (
    CambiarIn,
    CampoEmpujado,
    EmpujarIn,
    EmpujarVariosIn,
    EmpujarVariosOut,
    EstadoVinculo,
    HistorialOut,
    ItemRef,
    MotivoIn,
    PilotoIn,
    PilotoOut,
    ReleerOut,
    ResumenOut,
    ShadowArea,
    ShadowFilter,
    ShadowOrderDetail,
    ShadowPage,
    ShadowSummary,
    TnEnVivoOut,
    VinculoOut,
    VinculosPagina,
)
from app.services.tienda_nube_product_client import TiendaNubeProductClient, TnProductLookupError, TnRateLimited
from app.services.tn_pedidos_sombra import queries as pedidos_queries
from app.services.tn_vinculaciones import consultas, correcciones, empuje, gbp, piloto
from app.services.tn_vinculaciones.importar import ImportEnCurso, ResumenImport, importar_desde_gbp

logger = logging.getLogger(__name__)

VER = "tn.vinculaciones.ver"
CORREGIR = "tn.vinculaciones.corregir"
PUBLICAR = "admin.gestionar_tn_publicacion"
MAX_PAGE_SIZE = 200
ERROR_GBP = "No se pudo leer GBP. Probá de nuevo en un rato."
ERROR_IMPORT_EN_CURSO = "Ya se están releyendo los vínculos de GBP. Probá de nuevo en un rato."
ERROR_TN = "No se pudo leer Tienda Nube. Probá de nuevo en un rato."
ESPERAR_TN = "Tienda Nube pidió esperar. Probá de nuevo en un rato."
ENVIO_APAGADO = empuje.ENVIO_APAGADO
RETRY_AFTER_POR_DEFECTO = 5


def _tn_limitado(retry_after: float | None) -> HTTPException:
    """TN's 429 as a 503 that tells the window when to retry."""
    segundos = math.ceil(retry_after) if retry_after else RETRY_AFTER_POR_DEFECTO
    return HTTPException(status_code=503, detail=ESPERAR_TN, headers={"Retry-After": str(segundos)})


router = APIRouter(prefix="/tn-vinculaciones", tags=["tn-vinculaciones"])


def _corregir(db: Session, accion: Callable[..., Any], *args: Any) -> list[dict]:
    """Run one correction and commit it; return its rows as the window shows them (read before the commit, so no
    reload per row). A refused correction changed nothing: the session's close discards it."""
    try:
        resultado = accion(db, *args)
    except correcciones.CorreccionError as error:
        raise HTTPException(status_code=error.status, detail=error.mensaje) from error
    salida = consultas.describir(db, resultado if isinstance(resultado, list) else [resultado])
    db.commit()
    return salida


@router.get("/resumen", response_model=ResumenOut)
def resumen(_user: Usuario = Depends(require_permiso(VER)), db: Session = Depends(get_db)) -> dict:
    """Rows per tab (state), rows in the pilot and when GBP was last read."""
    return consultas.resumen(db)


@router.get("/items", response_model=list[ItemRef])
def buscar_items(
    q: str | None = Query(None, max_length=100),
    _user: Usuario = Depends(require_permiso(VER)),
    db: Session = Depends(get_db),
) -> list[dict]:
    """Up to 20 ERP items by code or description, for "Cambiar a…" and "Vincular a…". Empty without `q`."""
    return consultas.buscar_items(db, q)


@router.get("", response_model=VinculosPagina)
def listar(
    estado: EstadoVinculo,
    q: str | None = Query(None, max_length=100),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=MAX_PAGE_SIZE),
    _user: Usuario = Depends(require_permiso(VER)),
    db: Session = Depends(get_db),
) -> dict:
    """One tab's rows, by TN product then variant. `q` matches the TN product name, SKU, item code or variant id."""
    filas, total = consultas.listar(db, estado, q, page, page_size)
    return {"filas": filas, "total": total, "page": page, "page_size": page_size}


@router.get("/pedidos/resumen", response_model=ShadowSummary)
def pedidos_resumen(_user: Usuario = Depends(require_permiso(VER)), db: Session = Depends(get_db)) -> dict:
    """The "Pedidos" tab's counts per filter and per area (10 / 20), and GBP's `st_id` per payment kind."""
    return pedidos_queries.summary(db)


@router.get("/pedidos", response_model=ShadowPage)
def pedidos_listar(
    status: ShadowFilter | None = None,
    area: ShadowArea | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=MAX_PAGE_SIZE),
    _user: Usuario = Depends(require_permiso(VER)),
    db: Session = Depends(get_db),
) -> dict:
    """The shadow of the GBP orders, newest TN order first (tn-pedidos-sombra S6). `status`: a comparison status or
    `review`; `area`: the order's target state, 10 (área comercial) or 20. Read-only; no buyer data."""
    rows, total = pedidos_queries.list_orders(db, status, int(area) if area else None, page, page_size)
    return {"rows": rows, "total": total, "page": page, "page_size": page_size}


@router.get("/pedidos/{tn_order_id}", response_model=ShadowOrderDetail)
def pedidos_detalle(
    tn_order_id: int, _user: Usuario = Depends(require_permiso(VER)), db: Session = Depends(get_db)
) -> dict:
    """One order of the shadow: the GBP order we would send and the field-by-field comparison, ours against GBP's,
    with the expected differences marked. 404 for an order the shadow has not built."""
    detalle = pedidos_queries.get_order(db, tn_order_id)
    if detalle is None:
        raise HTTPException(status_code=404, detail="Ese pedido todavía no está en la sombra.")
    return detalle


@router.get("/{tn_variant_id}/historial", response_model=list[HistorialOut])
def historial(
    tn_variant_id: int, _user: Usuario = Depends(require_permiso(VER)), db: Session = Depends(get_db)
) -> list[dict]:
    """The variant's corrections from the audit, newest first."""
    return consultas.historial(db, tn_variant_id)


@router.post("/releer-gbp", response_model=ReleerOut)
async def releer_gbp(user: Usuario = Depends(require_permiso(CORREGIR)), db: Session = Depends(get_async_db)) -> dict:
    """Read GBP's full list of TN links now and import it (the hourly job's work). 502 when GBP fails or is empty."""
    release_connection(db)  # never hold a transaction open while GBP answers

    def _importar_y_confirmar() -> ResumenImport:
        # The import locks, reads and writes every TN variant: off the event loop, like the reconcile report.
        try:
            resumen = importar_desde_gbp(db, relaciones)
        except ImportEnCurso:
            # The hourly import (or another "Releer GBP") is writing the same links: this one wrote nothing.
            db.rollback()
            raise
        db.commit()
        return resumen

    try:
        relaciones = await gbp.leer_relaciones_gbp()
        resumen_import = await run_in_threadpool(_importar_y_confirmar)
    except ImportEnCurso as error:
        raise HTTPException(status_code=409, detail=ERROR_IMPORT_EN_CURSO) from error
    except (gbp.ErrorLecturaGbp, ValueError) as error:
        logger.warning("tn-vinculaciones: releer GBP by user %s failed: %s", user.id, type(error).__name__)
        raise HTTPException(status_code=502, detail=ERROR_GBP) from error
    por_estado = {estado: resumen_import.por_estado.get(estado, 0) for estado in ESTADOS}
    return {"por_estado": por_estado, "relaciones": resumen_import.relaciones}


@router.post("/productos/{tn_product_id}/vincular", response_model=list[VinculoOut])
def vincular_producto(
    tn_product_id: int,
    datos: CambiarIn,
    user: Usuario = Depends(require_permiso(CORREGIR)),
    db: Session = Depends(get_db),
) -> list[dict]:
    """Link every active variant of the TN product to one item ("Vincular todas las variantes al mismo ítem")."""
    return _corregir(db, correcciones.vincular_producto, tn_product_id, datos.item_id, datos.motivo, user.id)


@router.post("/{tn_variant_id}/confirmar-gbp", response_model=VinculoOut)
def confirmar_gbp(
    tn_variant_id: int,
    datos: MotivoIn | None = None,
    user: Usuario = Depends(require_permiso(CORREGIR)),
    db: Session = Depends(get_db),
) -> dict:
    """Keep GBP's item as a manual link. The reason is optional. 409 when GBP does not link the variant."""
    motivo = datos.motivo if datos else None
    return _corregir(db, correcciones.confirmar_gbp, tn_variant_id, motivo, user.id)[0]


@router.post("/{tn_variant_id}/cambiar", response_model=VinculoOut)
def cambiar(
    tn_variant_id: int,
    datos: CambiarIn,
    user: Usuario = Depends(require_permiso(CORREGIR)),
    db: Session = Depends(get_db),
) -> dict:
    """Link the variant to another item ("Cambiar a…", "Vincular a…"). 404 for an unknown item."""
    return _corregir(db, correcciones.cambiar, tn_variant_id, datos.item_id, datos.motivo, user.id)[0]


@router.post("/{tn_variant_id}/no-vincular", response_model=VinculoOut)
def no_vincular(
    tn_variant_id: int,
    datos: MotivoIn,
    user: Usuario = Depends(require_permiso(CORREGIR)),
    db: Session = Depends(get_db),
) -> dict:
    """Mark the variant "do not link": no item, out of the pilot, never pushed."""
    return _corregir(db, correcciones.no_vincular, tn_variant_id, datos.motivo, user.id)[0]


@router.post("/{tn_variant_id}/marcar-duda", response_model=VinculoOut)
def marcar_duda(
    tn_variant_id: int,
    datos: MotivoIn,
    user: Usuario = Depends(require_permiso(CORREGIR)),
    db: Session = Depends(get_db),
) -> dict:
    """Send an OK row back to Dudas until a correction. 409 when the row is not OK."""
    return _corregir(db, correcciones.marcar_duda, tn_variant_id, datos.motivo, user.id)[0]


@router.get("/{tn_variant_id}/tn-en-vivo", response_model=TnEnVivoOut)
def tn_en_vivo(
    tn_variant_id: int, _user: Usuario = Depends(require_permiso(VER)), db: Session = Depends(get_db)
) -> dict:
    """TN's current price, promotional price and stock of the variant, read live when a row is opened. 502 when TN
    fails, 503 with Retry-After when TN asks to wait."""
    try:
        return piloto.leer_en_vivo(db, tn_variant_id)
    except correcciones.CorreccionError as error:
        raise HTTPException(status_code=error.status, detail=error.mensaje) from error
    except TnRateLimited as error:
        raise _tn_limitado(error.retry_after) from error
    except TnProductLookupError as error:
        logger.warning("tn-vinculaciones: live TN read of %s failed: %s", tn_variant_id, type(error).__name__)
        raise HTTPException(status_code=502, detail=ERROR_TN) from error


@router.post("/piloto", response_model=PilotoOut)
def cambiar_piloto(
    datos: PilotoIn, user: Usuario = Depends(require_permiso(PUBLICAR)), db: Session = Depends(get_db)
) -> dict:
    """Include "Fallan en GBP" variants in the pilot (TN's live values become their baseline: nothing is pushed for
    being different) or take them out (the baseline stays). Variants that cannot change are listed with the reason."""
    try:
        resultado = piloto.cambiar_piloto(
            db, datos.tn_variant_ids, incluir=datos.incluir, motivo=datos.motivo, usuario_id=user.id
        )
    except correcciones.CorreccionError as error:
        raise HTTPException(status_code=error.status, detail=error.mensaje) from error
    db.commit()
    return resultado


@router.post("/empujar", response_model=EmpujarVariosOut)
def empujar_varios(
    datos: EmpujarVariosIn,
    user: Usuario = Depends(require_permiso(PUBLICAR)),
    db: Session = Depends(get_db),
) -> dict:
    """The bulk "Empujar ahora" (L-bulk): the ticked variants or every pilot row, one reason for all. 409 while
    `TN_PUSH_PILOTO_HABILITADO` is off or a drain is running (nothing is sent). Returns the variants sent and the
    others with the reason (a 429 is listed, not waited on)."""
    try:
        motivo = correcciones.motivo_requerido(datos.motivo)
        resultado = empuje.empujar_varios(
            db,
            None if datos.todos else datos.tn_variant_ids,
            motivo=motivo,
            usuario_id=user.id,
            cliente=TiendaNubeProductClient(),
        )
    except correcciones.CorreccionError as error:
        raise HTTPException(status_code=error.status, detail=error.mensaje) from error
    db.commit()
    return {
        "enviadas": resultado.enviadas,
        "fallidas": [{"tn_variant_id": i, "motivo": m} for i, m in resultado.fallidas],
    }


@router.post("/{tn_variant_id}/empujar-ahora", response_model=list[CampoEmpujado])
def empujar_ahora(
    tn_variant_id: int,
    datos: EmpujarIn,
    user: Usuario = Depends(require_permiso(PUBLICAR)),
    db: Session = Depends(get_db),
) -> list[dict]:
    """Send our current price and stock (stock only when known) of one pilot variant to TN now, with a reason.
    409 while `TN_PUSH_PILOTO_HABILITADO` is off (nothing is written). Each field's TN result comes back; a 429 is a
    503 with Retry-After (logged)."""
    if not settings.TN_PUSH_PILOTO_HABILITADO:
        raise HTTPException(status_code=409, detail=ENVIO_APAGADO)
    try:
        motivo = correcciones.motivo_requerido(datos.motivo)
        resultado = empuje.empujar_ahora(
            db, tn_variant_id, motivo=motivo, usuario_id=user.id, cliente=TiendaNubeProductClient()
        )
    except correcciones.CorreccionError as error:
        raise HTTPException(status_code=error.status, detail=error.mensaje) from error
    db.commit()
    if resultado.detenido == "429":
        raise _tn_limitado(resultado.retry_after)
    return resultado.campos
