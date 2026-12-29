"""Transfers of the company's Mercado Pago account, for users with `mercadopago.ver_transferencias`
(handoffs/mercadopago-transferencias-plan.md). Today only the MCP tool `mercadopago_transferencias` uses it."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import require_permiso
from app.core.database import get_db
from app.models.usuario import Usuario
from app.services.mercadopago import informes, pending_releases, transferencias
from app.services.mercadopago.cliente import MpError

router = APIRouter(prefix="/mercadopago", tags=["mercadopago"])

PERMISO = "mercadopago.ver_transferencias"


class Movimiento(BaseModel):
    sentido: str
    fecha: datetime
    importe: Decimal
    moneda: str
    mp_id: str
    estado: str
    contraparte: str
    referencias: dict[str, str]
    cuenta_destino: str | None
    otros: dict[str, str] = {}  # the extra columns the account chose for its report, by Mercado Pago's name


class Total(BaseModel):
    sentido: str
    estado: str
    moneda: str
    cantidad: int
    importe: Decimal


class Tramo(BaseModel):
    desde: date
    hasta: date
    estado: str
    motivo: str | None
    reintentar_desde: datetime | None
    pedido_at: datetime | None  # being made: when it was asked for


class Recibidas(BaseModel):
    estado: str
    motivo: str | None
    datos_desde: datetime | None
    datos_hasta: datetime | None


class Enviadas(BaseModel):
    completas: bool
    completables: bool  # some days lack account or reference, and asking for them again would bring those
    datos_hasta: date | None
    tramos: list[Tramo]


class TransferenciasResponse(BaseModel):
    desde: date
    hasta: date
    movimientos: list[Movimiento]
    total: int
    limit: int
    offset: int
    totales: list[Total]
    recibidas: Recibidas | None
    enviadas: Enviadas | None
    avisos: list[str]


class InformeRequest(BaseModel):
    desde: date
    hasta: date


class InformeResponse(BaseModel):
    completando: bool  # days we already held were asked for again, to get their account and reference
    tramos: list[Tramo]


class Parte(BaseModel):
    cantidad: int
    importe: Decimal


class Suma(Parte):
    ventas: Parte
    bonificaciones: Parte
    otros: Parte


class Aparte(BaseModel):
    motivo: str
    cantidad: int


class DiaLiberacion(BaseModel):
    fecha: date
    estado: str  # completo | incompleto: an incomplete day has no amounts
    motivo: str | None
    leido_at: datetime | None  # when it was read whole
    acreditado: Suma | None  # today only
    pendiente: Suma | None
    aparte: list[Aparte]


class SaldoDisponible(BaseModel):
    estado: str
    importe: Decimal | None
    motivo: str


class PendientesResponse(BaseModel):
    consultado_at: datetime
    moneda: str
    saldo_disponible: SaldoDisponible
    hoy: DiaLiberacion
    proximos: list[DiaLiberacion]
    total_pendiente: Suma | None  # today's pending plus the next days; None while any day is incomplete
    dias_incompletos: list[date]
    leido_desde: datetime | None
    avisos: list[str]


@router.get("/pendientes", response_model=PendientesResponse)
def ver_pendientes(
    _usuario: Usuario = Depends(require_permiso(PERMISO)), db: Session = Depends(get_db)
) -> PendientesResponse:
    """What Mercado Pago still has to release, by day, from the copy the worker keeps."""
    return pending_releases.summary(db)


@router.get("/transferencias", response_model=TransferenciasResponse)
def listar_transferencias(
    desde: date = Query(..., description="First day, Argentina time"),
    hasta: date = Query(..., description="Last day, included"),
    sentido: Literal["recibidas", "enviadas", "ambas"] = Query("ambas"),
    importe: Decimal | None = Query(None, gt=0, description="Exact amount"),
    operacion: str | None = Query(None, max_length=100, description="Mercado Pago id or bank reference, exact"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    _usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> TransferenciasResponse:
    """The received ones are read live from Mercado Pago; the sent ones, from the reports we hold. A day without its
    report is told in `enviadas.tramos`: it is never a day with no transfers."""
    try:
        return transferencias.consultar(db, desde, hasta, sentido, importe, operacion, limit, offset)
    except informes.RangoInvalido as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except MpError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/informes", response_model=InformeResponse, status_code=202)
def pedir_informe(
    pedido: InformeRequest,
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> InformeResponse:
    """Asks Mercado Pago (through the worker) for the days of transfers sent that we do not hold yet."""
    try:
        completando = informes.pedir(db, pedido.desde, pedido.hasta, usuario.id)
    except informes.RangoInvalido as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except informes.SinCupo as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    return InformeResponse(
        completando=completando, tramos=informes.tramos(informes.dias(db, pedido.desde, pedido.hasta))
    )
