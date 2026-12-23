"""CRM -> Llamadas: the full log of Anura's calls (owner 23/12). `clientes.ver_registro_llamadas` opens it; listening to
a recording also needs `clientes.escuchar_llamadas`, and the customers' names `clientes.ver` (without it only the
number shows). Logic in `app.services.anura.registro`."""

from __future__ import annotations

import io
from datetime import date, datetime, timedelta
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import require_permiso
from app.core.database import get_db
from app.models.usuario import Usuario
from app.services import crm_oportunidades
from app.services.cliente_contacto import texto
from app.services.anura import registro, reproduccion
from app.services.anura.llamadas import ART
from app.services.permisos_service import verificar_permiso

router = APIRouter(prefix="/crm/llamadas", tags=["crm-llamadas"])

PERMISO = "clientes.ver_registro_llamadas"
PERMISO_CLIENTES = "clientes.ver"
PERMISO_VINCULAR = "clientes.editar_contacto"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DIRECCIONES = {"entrante": "Entrante", "saliente": "Saliente", "interna": "Interna"}
RESULTADOS = {"atendida": "Atendida", "perdida": "Perdida", "buzon": "Buzón", "menu": "Menú/preatendedor"}


class ClienteLlamada(BaseModel):
    cust_id: int
    nombre: str


class LlamadaOut(BaseModel):
    anura_id: int
    fecha: datetime
    direccion: Literal["entrante", "saliente", "interna"]
    resultado: Literal["atendida", "perdida", "buzon", "menu"]
    quien: str
    es_persona: bool  # False: the line's or group's name in Anura
    cuenta_id: Optional[int] = None  # Anura's account, what linking the line to a legajo sends; never shown
    vinculable: bool  # one person's line that no legajo holds
    linea: Optional[str] = None
    recorrido: List[str]  # the lines it went through and who talked at the end
    numero: Optional[str] = None
    otra_punta: Optional[str] = None  # the other side when it has no phone number
    clientes: List[ClienteLlamada]
    hablado_seg: int
    espera_seg: int
    grabada: bool
    suelta: bool  # part of a longer call whose other legs could not be told for sure


class Totales(BaseModel):
    llamadas: int
    atendidas: int
    perdidas: int
    buzon: int
    menu: int
    sueltas: int  # rows of legs that could not be joined: in no other total
    hablado_seg: int
    hablado_promedio_seg: int


class Diferencia(BaseModel):
    dia: date
    anura: int
    pricing: int


class Actualizacion(BaseModel):
    leido_hasta: Optional[datetime] = None
    detenida: bool  # no successful read for three of its runs
    cada_minutos: int
    diferencias: List[Diferencia]


class RegistroOut(BaseModel):
    items: List[LlamadaOut]
    totales: Totales
    actualizacion: Actualizacion


class QuienOpcion(BaseModel):
    valor: str
    nombre: str
    tipo: Literal["persona", "linea"]


def filtro(
    desde: Optional[date] = Query(None, description="First Buenos Aires day (default: 6 days before `hasta`)"),
    hasta: Optional[date] = Query(None, description="Last Buenos Aires day, included (default: today)"),
    direccion: Optional[Literal["entrante", "saliente", "interna"]] = Query(None),
    quien: Optional[str] = Query(None, pattern=r"^[pc]\d{1,18}$", description="A `valor` of /crm/llamadas/quienes"),
    resultado: Optional[Literal["atendida", "perdida", "buzon", "menu"]] = Query(None),
    q: Optional[str] = Query(None, max_length=100, description="A customer or a phone number, 3 characters or more"),
    minimo_seg: int = Query(0, ge=0, le=86_400, description="At least this many seconds of talk"),
    grabada: bool = Query(False, description="Only the recorded calls"),
) -> registro.Filtro:
    hasta = hasta or registro.hoy()
    return registro.Filtro(
        desde or hasta - timedelta(days=6), hasta, direccion, quien, resultado, q, minimo_seg, grabada
    )


@router.get("", response_model=RegistroOut)
def listar(
    f: registro.Filtro = Depends(filtro),
    orden: Literal["fecha", "hablado", "espera"] = Query("fecha", description="Start, talk or wait seconds"),
    descendente: bool = Query(True, description="Newest or longest first"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> RegistroOut:
    """One page of every call (incoming, outgoing, internal, missed, voicemail; with or without a customer), the
    totals of the whole filter, and up to when Anura was read. One row per real call: Anura writes 2 or 3
    records for an internal or a transferred one. 422 for an inverted period."""
    try:
        filas, totales = registro.listar(
            db,
            f,
            orden=orden,
            descendente=descendente,
            limit=limit,
            offset=offset,
            ver_clientes=verificar_permiso(db, user, PERMISO_CLIENTES),
        )
    except registro.RegistroError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return RegistroOut(items=[vars(fila) for fila in filas], totales=totales, actualizacion=registro.actualizacion(db))


@router.get("/quienes", response_model=List[QuienOpcion])
def quienes(_: Usuario = Depends(require_permiso(PERMISO)), db: Session = Depends(get_db)) -> List[QuienOpcion]:
    """The "Quién" filter's choices: people with an interno, and the lines and groups nobody holds."""
    return [QuienOpcion(**opcion) for opcion in registro.opciones_quien(db)]


@router.get("/clientes", response_model=List[ClienteLlamada])
def buscar_clientes(
    q: str = Query(..., min_length=2, max_length=100, description="The customer's name, CUIT, code or any other data"),
    _ver: Usuario = Depends(require_permiso(PERMISO)),
    _clientes: Usuario = Depends(require_permiso(PERMISO_CLIENTES)),
    _vincular: Usuario = Depends(require_permiso(PERMISO_VINCULAR)),
    db: Session = Depends(get_db),
) -> List[ClienteLlamada]:
    """The picker of "Vincular a un cliente" (the Clientes list search). It asks for what linking needs."""
    return [
        ClienteLlamada(cust_id=c.cust_id, nombre=texto(c.cust_name) or "")
        for c in crm_oportunidades.buscar_clientes(db, q, 20)
    ]


def _celda(valor: str) -> str:
    """Text that starts like a formula (a customer's name) stays text in Excel."""
    return f"'{valor}" if valor[:1] in ("=", "+", "-", "@") else valor


@router.get("/exportar", response_class=StreamingResponse)
def exportar(
    f: registro.Filtro = Depends(filtro),
    user: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    """Every call of the filter as an Excel file, newest first, without recordings. 422 for an inverted period."""
    try:
        filas = registro.exportar(db, f, ver_clientes=verificar_permiso(db, user, PERMISO_CLIENTES))
    except registro.RegistroError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    db.close()  # the file takes a moment to write: no connection held meanwhile
    libro = Workbook(write_only=True)
    hoja = libro.create_sheet("Llamadas")
    hoja.append(
        [
            "Fecha y hora",
            "Dirección",
            "Quién",
            "Línea",
            "Cliente",
            "Código de cliente",
            "Número o interno",
            "Resultado",
            "Recorrido",
        ]
        + ["Hablado (seg)", "Espera (seg)", "Grabada", "Tramo sin unir"]
    )
    for fila in filas:
        hoja.append(
            [
                fila.fecha.astimezone(ART).replace(tzinfo=None),
                DIRECCIONES[fila.direccion],
                _celda(fila.quien),
                _celda(fila.linea or ""),
                _celda(" / ".join(c["nombre"] for c in fila.clientes)),
                " / ".join(str(c["cust_id"]) for c in fila.clientes),
                _celda(fila.numero or fila.otra_punta or ""),
                RESULTADOS[fila.resultado],
                _celda(" → ".join(fila.recorrido)),
                fila.hablado_seg,
                fila.espera_seg,
                "Sí" if fila.grabada else "No",
                "Sí" if fila.suelta else "",
            ]
        )
    salida = io.BytesIO()
    libro.save(salida)
    salida.seek(0)
    nombre = f"llamadas_{f.desde}_{f.hasta}.xlsx"
    return StreamingResponse(
        salida,
        media_type=XLSX,
        headers={"Content-Disposition": f'attachment; filename="{nombre}"', "Cache-Control": "no-store"},
    )


@router.get(
    "/{anura_id}/grabacion",
    response_class=StreamingResponse,
    responses={200: {"content": {"audio/mpeg": {}}, "description": "The recording's audio, streamed"}},
)
def grabacion(
    anura_id: int = Path(..., ge=1),
    user: Usuario = Depends(require_permiso(PERMISO)),
    _escuchar: Usuario = Depends(require_permiso(reproduccion.PERMISO_ESCUCHAR)),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    """Play a recorded call of the log. Needs the log's permission and `clientes.escuchar_llamadas`; every play is
    audited. 404 when the call has no recording, 502 when Anura fails, 503 when it is not configured."""
    clientes = registro.grabada(db, anura_id)
    if clientes is None:
        raise HTTPException(status_code=404, detail="Grabación no encontrada")
    return reproduccion.reproducir(
        db,
        anura_id,
        usuario_id=user.id,
        entidad=reproduccion.entidad(anura_id, clientes),
        valores={"desde": "registro", **({"cust_ids": clientes} if clientes else {})},
    )
