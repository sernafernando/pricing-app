"""The matrix "Zonas por logística" (Preparación → Códigos Postales): which postal codes each logistics does.

A click on a cordón, a barrio or a postal code arrives as the list of its postal codes. Only what is turned off is
stored (`logistica_cp_apagado`); every click that changes something leaves a row in `logistica_zona_cambios`.
Read with the tab's permission; written by whoever manages the logísticas.
"""

from collections import Counter
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import String, cast, delete, func, literal, select
from sqlalchemy.dialects.postgresql import ARRAY, insert
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_algun_permiso, require_permiso
from app.api.endpoints._permisos_preparacion import PERMISO_CODIGOS_POSTALES, PERMISOS_LOGISTICAS_ESCRITURA
from app.core.database import get_db
from app.models.codigo_postal_cordon import CodigoPostalCordon
from app.models.logistica import Logistica
from app.models.logistica_cp_apagado import LogisticaCpApagado, LogisticaZonaCambio
from app.models.usuario import Usuario
from app.services.etiquetas.logistica_a_designar import es_a_designar
from app.services.logisticas_zonas import barrio_de, cps_de_flex, zonas_de_cps

router = APIRouter(prefix="/logisticas-zonas")

DESCRIPCION_MAX = LogisticaZonaCambio.descripcion.type.length


class CpZona(BaseModel):
    codigo_postal: str
    barrio: Optional[str] = None
    cordon: Optional[str] = None
    cantidad_envios: int = 0


class LogisticaZonas(BaseModel):
    id: int
    nombre: str
    color: Optional[str] = None
    # What it does NOT do. Empty = everything.
    apagados: List[str] = []


class MatrizZonas(BaseModel):
    logisticas: List[LogisticaZonas]
    codigos_postales: List[CpZona]


class CambiarZonasRequest(BaseModel):
    codigos_postales: List[str] = Field(..., min_length=1, max_length=20000)
    hace: bool = Field(..., description="True: la logística hace estos CP. False: no los hace")

    @field_validator("codigos_postales")
    @classmethod
    def _limpios(cls, valores: List[str]) -> List[str]:
        # Sorted: two clicks over the same rows wait for each other instead of deadlocking.
        limpios = sorted({v.strip() for v in valores})
        if any(not v or len(v) > 50 for v in limpios):
            raise ValueError("Hay un código postal vacío o demasiado largo")
        return limpios


class CambiarZonasResponse(BaseModel):
    # What this change really turned on or off: undoing it must touch only these.
    cambiados: List[str]
    # What the logistics does not do after the change.
    apagados: List[str]


class CambioZona(BaseModel):
    id: int
    logistica: str
    hace: bool
    descripcion: str
    usuario: Optional[str] = None
    fecha: datetime


@router.get(
    "",
    response_model=MatrizZonas,
    dependencies=[Depends(require_permiso(PERMISO_CODIGOS_POSTALES))],
    summary="Matriz de logísticas y zonas",
)
def obtener_matriz(db: Session = Depends(get_db)) -> MatrizZonas:
    """The active logísticas with what they do not do, and every postal code we know: the ones of Flex shipments and
    the ones of the cordones' table that never had one."""
    envios: Counter[str] = Counter()
    localidades: dict[str, Optional[str]] = {}
    for fila in db.query(cps_de_flex(db)):
        cp = fila.cp.strip()
        if cp:
            envios[cp] += fila.cantidad_envios
            localidades.setdefault(cp, fila.localidad_frecuente)
    registrados = {r.codigo_postal.strip(): r for r in db.query(CodigoPostalCordon)}
    codigos = []
    for cp in sorted(envios.keys() | registrados.keys()):
        registro = registrados.get(cp)
        localidad = (registro.localidad if registro else None) or localidades.get(cp)
        codigos.append(
            CpZona(
                codigo_postal=cp,
                barrio=barrio_de(registro.barrio if registro else None, localidad),
                cordon=registro.cordon if registro else None,
                cantidad_envios=envios[cp],
            )
        )

    apagados: dict[int, List[str]] = {}
    for logistica_id, cp in db.query(LogisticaCpApagado.logistica_id, LogisticaCpApagado.codigo_postal).order_by(
        LogisticaCpApagado.codigo_postal
    ):
        apagados.setdefault(logistica_id, []).append(cp)
    logisticas = db.query(Logistica).filter(Logistica.activa.is_(True)).order_by(Logistica.nombre).all()
    return MatrizZonas(
        logisticas=[
            LogisticaZonas(id=lo.id, nombre=lo.nombre, color=lo.color, apagados=apagados.get(lo.id, []))
            for lo in logisticas
            if not es_a_designar(lo.nombre)
        ],
        codigos_postales=codigos,
    )


def _describir(db: Session, cps: List[str]) -> str:
    """The changed zone in words, for the history: 'Cañuelas (Cordón 3), 2 CP'."""
    zonas = zonas_de_cps(db, cps)
    cordones = {cordon for cordon, _ in zonas.values()}
    barrios = {barrio for _, barrio in zonas.values()}
    if len(cordones) > 1:
        return f"Varios cordones, {len(cps)} CP"
    cordon = cordones.pop() or "Sin cordón"
    barrio = barrios.pop() if len(barrios) == 1 else None
    cuales = f"CP {cps[0]}" if len(cps) == 1 else f"{len(cps)} CP"
    resto = f" ({cordon}), {cuales}"
    # ML's city can be longer than the column.
    lugar = barrio and barrio[: DESCRIPCION_MAX - len(resto)]
    return f"{lugar}{resto}" if lugar else f"{cordon}, {cuales}"


@router.put(
    "/{logistica_id}",
    response_model=CambiarZonasResponse,
    dependencies=[Depends(require_algun_permiso(PERMISOS_LOGISTICAS_ESCRITURA))],
    summary="Prender o apagar códigos postales de una logística",
)
def cambiar_zonas(
    logistica_id: int,
    payload: CambiarZonasRequest,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> CambiarZonasResponse:
    """Labels already assigned to the logistics keep it: this only says what it does from now on."""
    logistica = db.query(Logistica).filter(Logistica.id == logistica_id, Logistica.activa.is_(True)).first()
    if logistica is None:
        raise HTTPException(404, "Logística no encontrada o inactiva")

    if payload.hace:
        sentencia = (
            delete(LogisticaCpApagado)
            .where(
                LogisticaCpApagado.logistica_id == logistica_id,
                LogisticaCpApagado.codigo_postal.in_(payload.codigos_postales),
            )
            .returning(LogisticaCpApagado.codigo_postal)
            .execution_options(synchronize_session=False)
        )
    else:
        # One array parameter, not three per row; a postal code already off is not a change.
        cp = func.unnest(cast(payload.codigos_postales, ARRAY(String))).column_valued("cp")
        sentencia = (
            insert(LogisticaCpApagado)
            .from_select(
                ["logistica_id", "codigo_postal", "usuario_id"],
                select(literal(logistica_id), cp, literal(current_user.id)),
            )
            .on_conflict_do_nothing()
            .returning(LogisticaCpApagado.codigo_postal)
        )
    cambiados = sorted(db.execute(sentencia).scalars())
    if cambiados:
        db.add(
            LogisticaZonaCambio(
                logistica_id=logistica_id,
                hace=payload.hace,
                descripcion=_describir(db, cambiados),
                codigos_postales=cambiados,
                usuario_id=current_user.id,
            )
        )
    db.commit()
    apagados = (
        db.query(LogisticaCpApagado.codigo_postal)
        .filter(LogisticaCpApagado.logistica_id == logistica_id)
        .order_by(LogisticaCpApagado.codigo_postal)
    )
    return CambiarZonasResponse(cambiados=cambiados, apagados=[cp for (cp,) in apagados])


@router.get(
    "/historial",
    response_model=List[CambioZona],
    dependencies=[Depends(require_permiso(PERMISO_CODIGOS_POSTALES))],
    summary="Últimos cambios de zonas",
)
def historial_zonas(
    logistica_id: Optional[int] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> List[CambioZona]:
    """Who turned what on or off, newest first."""
    filas = (
        db.query(LogisticaZonaCambio, Logistica.nombre, Usuario.nombre)
        .join(Logistica, Logistica.id == LogisticaZonaCambio.logistica_id)
        .outerjoin(Usuario, Usuario.id == LogisticaZonaCambio.usuario_id)
    )
    if logistica_id is not None:
        filas = filas.filter(LogisticaZonaCambio.logistica_id == logistica_id)
    return [
        CambioZona(
            id=c.id, logistica=logistica, hace=c.hace, descripcion=c.descripcion, usuario=usuario, fecha=c.created_at
        )
        for c, logistica, usuario in filas.order_by(LogisticaZonaCambio.id.desc()).limit(limit)
    ]
