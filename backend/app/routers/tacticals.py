"""Router: tacticals (`/api/tacticals`, tacticals T1); HTTP only over `app.services.tacticals`. The contract T2 and T5
build against is `handoffs/tactical-tarea.md` "Contrato final".

- Permissions follow the tactical's `tipo`: a sell-in one needs `sell_in.ver` to read and `sell_in.gestionar` to load
  or void; a sell-out one `sell_out.ver` / `sell_out.gestionar`. The list returns only the kinds the caller may read
  (403 when none); a tactical of a kind the caller may not read is a 403.
- The author comes from the token, never from the body.
- `GET ""` is paginated, newest start first, filtered by kind, brand, estado (vigentes | vencidos | anulados), a
  period its dates overlap (an inverted one is a 422) and free text over name or reference.
- `PATCH /{id}` changes only what is safe on live money: name, note, end date (never before today nor before the
  start) and the lines' caps (never below what a child already used); a voided tactical is a 409.
- A create stores at most `HIJOS_MAX` (500) campaigns or bonuses (a per-product line counts each product): past it,
  a 422 before anything is stored.
- Collection (tactical cobranza S2): `PUT /{id}/cobranza` saves the one record (only `fecha_cobro` required, 422
  without it), `DELETE /{id}/cobranza` undoes it (204 when there is nothing to undo); both need `<tipo>.gestionar`.
  The list filters by `cobranza` (cobrados | pendientes) and returns `kpis` (Pendientes / Cobrados: count and money
  used per currency) over the other filters, leaving pending tacticals and lines out, and `pendientes_aprobacion`
  (tacticals approval S12): how many loads wait for approval.
- Collection documents (L46): `POST /{id}/cobranza/adjuntos` (multipart `archivos`, up to 10 images or PDFs, told by
  content), `GET /{id}/cobranza/adjuntos`, `GET /{id}/cobranza/adjuntos/{adjunto_id}` (the file, inline or as a
  download, always with its detected type and `nosniff`) and `DELETE` of one; all need `<tipo>.gestionar`, like the
  collection itself. A refused file is a 422 naming it, and nothing of that upload is stored.
- `GET /cargas-pendientes` (tacticals approval S10, S11): the bonuses, purchases, campaigns and profit offsets
  loaded on their own that wait for approval, of the kinds the caller may read, by pages (`page`, `page_size` up to
  200, with `total`): every one is reachable.
- A broken rule is a 422 with one Spanish message ("Línea N: ..." when a line broke it); a campaign being
  recomputed is a 409 (retry; nothing stored); voiding twice is a 409; an unknown tactical is a 404.
"""

from __future__ import annotations

from datetime import date
from typing import Optional, Union

from fastapi import APIRouter, Body, Depends, File, HTTPException, Query, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session, selectinload

from app.api.deps import get_current_user
from app.core.database import get_db
from app.models.tactical import Tactical
from app.models.usuario import Usuario
from app.schemas.tacticals import (
    MARCA_MAX,
    NOMBRE_MAX,
    CargasPendientesOut,
    CobranzaFiltro,
    ContieneFiltro,
    EstadoFiltro,
    Moneda,
    TacticalAnularIn,
    TacticalCobranzaAdjuntoOut,
    TacticalCobranzaIn,
    TacticalEditarIn,
    TacticalIn,
    TacticalListOut,
    TacticalOut,
    TacticalVerificacionIn,
    TipoTactical,
)
from app.services import tacticals as service
from app.services import tacticals_adjuntos as adjuntos
from app.services.sell_in import aprobacion
from app.services.permisos_service import verificar_permiso

router = APIRouter(prefix="/tacticals", tags=["Tacticals"])

TIPOS: tuple[TipoTactical, ...] = ("sell_in", "sell_out")
PAGE_SIZE_MAX = 200


def _exigir(db: Session, user: Usuario, tipo: str, accion: str) -> None:
    codigo = f"{tipo}.{accion}"
    if not verificar_permiso(db, user, codigo):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"Falta el permiso {codigo}")


def _tipos_legibles(db: Session, user: Usuario, tipo: Optional[str]) -> list[str]:
    """The kinds asked for (`tipo`, or both) that the caller may read; a 403 naming the permission when none."""
    pedidos = [tipo] if tipo else list(TIPOS)
    tipos = [t for t in pedidos if verificar_permiso(db, user, f"{t}.ver")]
    if not tipos:
        _exigir(db, user, pedidos[0], "ver")  # raises the 403 naming the missing permission
    return tipos


def _error(exc: service.TacticalError) -> HTTPException:
    if isinstance(
        exc,
        (
            service.TacticalOcupado,
            service.TacticalYaAnulado,
            service.TacticalCobrado,
            service.TacticalYaAprobado,
            service.TacticalPendienteDeCobro,
        ),
    ):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, service.CobranzaInexistente):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc))


def _serializar(db: Session, tacticals: list) -> list[dict]:
    return service.con_aprobadores(db, service.serializar(db, tacticals))


def _buscar(db: Session, user: Usuario, tactical_id: int, accion: str) -> Tactical:
    tactical = db.query(Tactical).options(selectinload(Tactical.tiendas)).filter(Tactical.id == tactical_id).first()
    if tactical is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"El tactical {tactical_id} no existe")
    _exigir(db, user, tactical.tipo, accion)
    return tactical


@router.post("", response_model=TacticalOut, status_code=status.HTTP_201_CREATED)
def crear_tactical(data: TacticalIn, user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    _exigir(db, user, data.tipo, "gestionar")
    try:
        tactical = service.crear(db, data, user.id)
    except service.TacticalError as exc:
        raise _error(exc) from exc
    return _serializar(db, [tactical])[0]


@router.get("", response_model=TacticalListOut)
def listar_tacticals(
    tipo: Optional[TipoTactical] = None,
    marca: Optional[str] = Query(None, max_length=MARCA_MAX),
    moneda: Optional[Moneda] = None,
    estado: Optional[EstadoFiltro] = None,
    desde: Optional[date] = None,
    hasta: Optional[date] = None,
    q: Optional[str] = Query(None, max_length=NOMBRE_MAX),
    cobranza: Optional[CobranzaFiltro] = None,
    contiene: Optional[ContieneFiltro] = None,
    producto: Optional[str] = Query(None, max_length=NOMBRE_MAX),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=PAGE_SIZE_MAX),
    user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    tipos = _tipos_legibles(db, user, tipo)
    if desde is not None and hasta is not None and hasta < desde:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="La fecha hasta no puede ser anterior a desde"
        )
    filtros = service.Filtros(
        tipos=tipos,
        marca=marca,
        moneda=moneda,
        estado=estado,
        desde=desde,
        hasta=hasta,
        q=q,
        cobranza=cobranza,
        contiene=contiene,
        producto=producto,
    )
    total, filas = service.listar(db, filtros, page, page_size)
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": _serializar(db, filas),
        "kpis": service.kpis(db, filtros),
        "pendientes_aprobacion": service.contar_pendientes_aprobacion(db, filtros),
    }


@router.get("/cargas-pendientes", response_model=CargasPendientesOut)
def listar_cargas_pendientes(
    tipo: Optional[TipoTactical] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=service.CARGAS_PENDIENTES_MAX),
    user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """The bonuses, purchases and campaigns loaded on their own that wait for approval (tacticals approval S11), of
    the kinds the caller may read (403 when none): the "Pendientes de aprobación" filter lists them under the pending
    tacticals, and each opens its record's panel, where it is approved."""
    tipos = _tipos_legibles(db, user, tipo)
    cargas = service.cargas_pendientes(db, tipos, page, page_size)
    return {
        "items": service.con_autores(db, cargas),
        "total": service.contar_cargas_pendientes(db, tipos),
        "page": page,
        "page_size": page_size,
    }


@router.get("/{tactical_id}", response_model=TacticalOut)
def detalle_tactical(
    tactical_id: int, user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    return _serializar(db, [_buscar(db, user, tactical_id, "ver")])[0]


@router.patch("/{tactical_id}", response_model=TacticalOut)
def editar_tactical(
    tactical_id: int,
    data: TacticalEditarIn,
    user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Change the name, note, end date or the lines' caps (only those: the rest is Anular + Renovar); every active
    child takes it through its engine's edit step. Same permission as the create."""
    _buscar(db, user, tactical_id, "gestionar")
    try:
        tactical = service.editar(db, tactical_id, data, user.id)
    except service.TacticalError as exc:
        raise _error(exc) from exc
    if tactical is None:  # gone between the check and the lock
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"El tactical {tactical_id} no existe")
    return _serializar(db, [tactical])[0]


@router.put("/{tactical_id}", response_model=TacticalOut)
def reemplazar_tactical(
    tactical_id: int,
    data: TacticalIn,
    user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Replace the whole definition as if it were loaded again (S8): its children are voided and created again, so
    what it applied is recomputed. Needs the manage permission of its current kind and of the new one. 409 when it is
    voided, collected (undo the collection first) or a campaign is being recomputed."""
    _buscar(db, user, tactical_id, "gestionar")
    _exigir(db, user, data.tipo, "gestionar")
    try:
        tactical = service.reemplazar(db, tactical_id, data, user.id)
    except service.TacticalError as exc:
        raise _error(exc) from exc
    if tactical is None:  # gone between the check and the lock
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"El tactical {tactical_id} no existe")
    return _serializar(db, [tactical])[0]


@router.post("/{tactical_id}/anular", response_model=TacticalOut)
def anular_tactical(
    tactical_id: int,
    data: Optional[TacticalAnularIn] = Body(None),
    user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Void the tactical and every active child (the reason goes to the audit rows)."""
    _buscar(db, user, tactical_id, "gestionar")
    try:
        tactical = service.anular(db, tactical_id, user.id, data.motivo if data else None)
    except service.TacticalError as exc:
        raise _error(exc) from exc
    if tactical is None:  # gone between the check and the lock
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"El tactical {tactical_id} no existe")
    return _serializar(db, [tactical])[0]


@router.post("/{tactical_id}/aprobar", response_model=TacticalOut)
def aprobar_tactical(
    tactical_id: int,
    user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Approve a pending tactical (tacticals approval S3): it and its lines start applying, with who approved and
    when. Only with `tacticals.aprobar` (opt-in: a SUPERADMIN needs it as a per-user override too); its author may
    approve it (L31). 409 when it is already approved or voided."""
    tactical = db.get(Tactical, tactical_id)
    if tactical is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"El tactical {tactical_id} no existe")
    if not verificar_permiso(db, user, aprobacion.PERMISO):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="No tenés permiso para aprobar tacticals")
    try:
        tactical = service.aprobar(db, tactical_id, user.id)
    except service.TacticalError as exc:
        raise _error(exc) from exc
    if tactical is None:  # gone between the check and the lock
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"El tactical {tactical_id} no existe")
    return _serializar(db, [tactical])[0]


@router.put("/{tactical_id}/cobranza", response_model=TacticalOut)
def cobrar_tactical(
    tactical_id: int,
    data: TacticalCobranzaIn,
    user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Save (create or replace) the tactical's collection record: it reads "Cobrado" (tactical cobranza S2). Only
    `fecha_cobro` is required (422 without it). A tactical waiting for approval is a 409 «Se aprueba antes de cobrar»
    (tacticals approval S16). `tipo_cambio`, the rate the brand paid at, is optional (sell-in-costo-si T5 PR A, L24:
    nothing converts per sale any more) and only a sell in USD `al_cobro` with a USD cost line takes it; any other
    tactical refuses it (422, tactical sell in USD S8). Same permission as
    editing the tactical: `<tipo>.gestionar`."""
    _buscar(db, user, tactical_id, "gestionar")
    try:
        tactical = service.cobrar(db, tactical_id, data, user.id)
    except service.TacticalError as exc:
        raise _error(exc) from exc
    if tactical is None:  # gone between the check and the lock
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"El tactical {tactical_id} no existe")
    return _serializar(db, [tactical])[0]


@router.put("/{tactical_id}/cobranza/verificacion", response_model=TacticalOut)
def verificar_cobro_tactical(
    tactical_id: int,
    data: TacticalVerificacionIn,
    user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Check (`verificado: true`) or uncheck the tactical's payment as verified (siso-pago-verificado S1): checking
    stores who and when, unchecking clears them, each change audited. Needs `<tipo>.ver` to see the tactical and
    `tacticals.verificar_pagos` (ADMIN) to change it; 404 when it has no payment loaded."""
    _buscar(db, user, tactical_id, "ver")
    _exigir(db, user, "tacticals", "verificar_pagos")
    try:
        tactical = service.verificar(db, tactical_id, data.verificado, user.id)
    except service.TacticalError as exc:
        raise _error(exc) from exc
    if tactical is None:  # gone between the check and the lock
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"El tactical {tactical_id} no existe")
    return _serializar(db, [tactical])[0]


@router.delete(
    "/{tactical_id}/cobranza",
    response_model=TacticalOut,
    responses={status.HTTP_204_NO_CONTENT: {"description": "The tactical had no collection record: nothing to undo"}},
)
def deshacer_cobro_tactical(
    tactical_id: int, user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)
) -> Union[dict, Response]:
    """Undo the collection: the record is deleted and the tactical reads "Pendiente" again (200 with the tactical).
    Idempotent: a tactical without a record is a 204 with no body. Permission `<tipo>.gestionar`."""
    tactical = _buscar(db, user, tactical_id, "gestionar")
    if not service.deshacer_cobro(db, tactical_id, user.id):
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    return _serializar(db, [tactical])[0]


def _adjunto(db: Session, tactical_id: int, adjunto_id: int):
    adjunto = adjuntos.obtener(db, tactical_id, adjunto_id)
    if adjunto is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"El documento {adjunto_id} no existe")
    return adjunto


@router.post(
    "/{tactical_id}/cobranza/adjuntos",
    response_model=list[TacticalCobranzaAdjuntoOut],
    status_code=status.HTTP_201_CREATED,
)
def subir_adjuntos_cobranza(
    tactical_id: int,
    archivos: list[UploadFile] = File(..., description="Imágenes (JPG, PNG, WebP) o PDF"),
    user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list:
    """Upload documents to the tactical's collection (the credit note or any proof, every medio, L46): images or PDFs
    told by their content, up to `TACTICALS_MAX_FILE_SIZE_MB` each and 10 at a time. All or nothing: one refused file
    is a 422 naming it and none is stored. Permission `<tipo>.gestionar`, as saving the collection. A verified payment is
    unchecked with it (S6, reason "documento")."""
    _buscar(db, user, tactical_id, "gestionar")
    try:
        creados, escritos = adjuntos.subir(db, tactical_id, archivos, user.id)
    except adjuntos.AdjuntoInvalido as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    try:
        service.desverificar_por_documento(db, tactical_id, user.id)  # only once the files are accepted
        db.commit()
    except Exception:
        db.rollback()
        adjuntos.borrar_archivos(escritos)
        raise
    return creados


@router.get("/{tactical_id}/cobranza/adjuntos", response_model=list[TacticalCobranzaAdjuntoOut])
def listar_adjuntos_cobranza(
    tactical_id: int, user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)
) -> list:
    """The documents of the tactical's collection, in upload order. Permission `<tipo>.gestionar`."""
    _buscar(db, user, tactical_id, "gestionar")
    return adjuntos.listar(db, tactical_id)


@router.get(
    "/{tactical_id}/cobranza/adjuntos/{adjunto_id}",
    response_class=FileResponse,
    responses={status.HTTP_200_OK: {"content": {"application/pdf": {}, "image/*": {}}}},
)
def descargar_adjunto_cobranza(
    tactical_id: int,
    adjunto_id: int,
    descargar: bool = Query(False, description="true: as a download; false: shown in the browser"),
    user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FileResponse:
    """One document's file, with the type detected on upload (PDF or image, never HTML) and `nosniff`; a document of
    another tactical is a 404. Permission `<tipo>.gestionar`."""
    _buscar(db, user, tactical_id, "gestionar")
    adjunto = _adjunto(db, tactical_id, adjunto_id)
    try:
        ruta = adjuntos.ruta_de(adjunto)
    except adjuntos.AdjuntoInvalido as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if not ruta.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="El archivo ya no está en el servidor")
    return FileResponse(
        ruta,
        media_type=adjunto.mime_type,
        filename=adjunto.nombre_archivo,
        content_disposition_type="attachment" if descargar else "inline",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"},
    )


@router.delete(
    "/{tactical_id}/cobranza/adjuntos/{adjunto_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
def eliminar_adjunto_cobranza(
    tactical_id: int, adjunto_id: int, user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)
) -> Response:
    """Delete one document (its row, then its file once committed); another tactical's is a 404. Permission
    `<tipo>.gestionar`. A verified payment is unchecked with it (S6, reason "documento")."""
    _buscar(db, user, tactical_id, "gestionar")
    adjunto = _adjunto(db, tactical_id, adjunto_id)
    service.desverificar_por_documento(db, tactical_id, user.id)
    ruta = adjuntos.eliminar(db, adjunto)
    db.commit()
    if ruta is not None:
        adjuntos.borrar_archivos([ruta])
    return Response(status_code=status.HTTP_204_NO_CONTENT)
