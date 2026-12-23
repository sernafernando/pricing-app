"""Configuración → Usuarios de GBP (handoffs/odd/tasks/gbp-ws-vendedores.md S2-S6): only `gbp.ws_vendedores` (admin)
lists, loads, edits and tests the GBP web-service user of each seller.

The password is write-only: accepted on create and edit, never answered (`tiene_password` says one is stored).
Without `GBP_WS_CREDENTIALS_KEYS` nothing is stored (503)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permiso
from app.core.database import get_db
from app.core.secretos import SecretoIlegible, SecretosNoConfigurados
from app.models.gbp_ws_vendedor import GbpWsVendedor
from app.models.usuario import Usuario
from app.services.gbp import ws_vendedores as servicio

PERMISO = "gbp.ws_vendedores"

router = APIRouter(
    prefix="/gbp/ws-vendedores",
    tags=["gbp"],
    dependencies=[Depends(require_permiso(PERMISO))],
)

UsuarioWs = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Password = Annotated[SecretStr, Field(min_length=1, max_length=200)]  # hidden in repr and logs
SmId = Annotated[int, Field(gt=0)]
SIN_CLAVES = "Falta configurar GBP_WS_CREDENTIALS_KEYS en el servidor: no se puede guardar la contraseña"
ILEGIBLE = "La contraseña guardada no se puede leer: volvé a cargarla"


class WsVendedorAlta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sm_id: SmId
    usuario: UsuarioWs
    password: Password
    # tn-pedidos-gbp S6: a sales channel's WS user instead of a seller's; `sm_id` is then the channel's seller.
    canal: Optional[Literal["tiendanube"]] = None


class WsVendedorEdicion(BaseModel):
    """Fields left out stay as they are; a password left out keeps the stored one."""

    model_config = ConfigDict(extra="forbid")

    sm_id: Optional[SmId] = None
    usuario: Optional[UsuarioWs] = None
    password: Optional[Password] = None
    activo: Optional[bool] = None


class WsVendedorOut(BaseModel):
    id: int
    sm_id: int
    sm_nombre: Optional[str]
    usuario: str
    canal: Optional[str]
    activo: bool
    tiene_password: bool
    probado_el: Optional[datetime]
    ultimo_error: Optional[str]


class PruebaOut(BaseModel):
    ok: bool
    error: Optional[str]


def _out(fila: GbpWsVendedor, nombres: dict[int, Optional[str]]) -> WsVendedorOut:
    return WsVendedorOut(
        id=fila.id,
        sm_id=fila.sm_id,
        sm_nombre=nombres.get(fila.sm_id),
        usuario=fila.usuario,
        canal=fila.canal,
        activo=fila.activo,
        tiene_password=bool(fila.password_cifrada),
        probado_el=fila.probado_el,
        ultimo_error=fila.ultimo_error,
    )


def _uno(db: Session, fila: GbpWsVendedor) -> WsVendedorOut:
    return _out(fila, servicio.nombres_vendedores(db, [fila.sm_id]))


def _fila(db: Session, fila_id: int) -> GbpWsVendedor:
    fila = db.get(GbpWsVendedor, fila_id)
    if fila is None:
        raise HTTPException(status_code=404, detail="Usuario de GBP no encontrado")
    return fila


def _error_de_guardado(error: Exception) -> HTTPException:
    if isinstance(error, servicio.VendedorDesconocido):
        return HTTPException(status_code=422, detail="Ese vendedor no existe en GBP")
    if isinstance(error, servicio.VendedorYaCargado):
        return HTTPException(status_code=409, detail="Ese vendedor ya tiene un usuario de GBP cargado")
    if isinstance(error, servicio.CanalYaCargado):
        return HTTPException(status_code=409, detail="Ese canal ya tiene un usuario de GBP cargado")
    if isinstance(error, servicio.CanalDesconocido):
        return HTTPException(status_code=422, detail="Canal desconocido")
    if isinstance(error, servicio.UsuarioYaCargado):
        return HTTPException(status_code=409, detail="Ese usuario de GBP ya está cargado para otro vendedor")
    if isinstance(error, servicio.Duplicado):
        return HTTPException(status_code=409, detail="Ese vendedor o ese usuario de GBP ya está cargado")
    if isinstance(error, servicio.FaltaPassword):
        return HTTPException(status_code=422, detail="Si cambiás el usuario, volvé a cargar la contraseña")
    return HTTPException(status_code=503, detail=SIN_CLAVES)


@router.get("", response_model=List[WsVendedorOut])
def listar(db: Session = Depends(get_db)) -> List[WsVendedorOut]:
    """Every seller's WS user, with the seller's GBP name; never a password."""
    filas = db.query(GbpWsVendedor).order_by(GbpWsVendedor.sm_id).all()
    nombres = servicio.nombres_vendedores(db, [f.sm_id for f in filas])
    return [_out(f, nombres) for f in filas]


@router.post("", response_model=WsVendedorOut, status_code=201)
def crear(
    datos: WsVendedorAlta, db: Session = Depends(get_db), usuario: Usuario = Depends(get_current_user)
) -> WsVendedorOut:
    """Load a seller's WS user. The password is stored encrypted and audited only as present."""
    try:
        fila = servicio.crear(
            db, datos.sm_id, datos.usuario, datos.password.get_secret_value(), usuario.id, canal=datos.canal
        )
    except (ValueError, SecretosNoConfigurados) as error:
        raise _error_de_guardado(error) from None
    return _uno(db, fila)


@router.put("/{fila_id}", response_model=WsVendedorOut)
def editar(
    fila_id: int,
    cambios: WsVendedorEdicion,
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(get_current_user),
) -> WsVendedorOut:
    """Change the seller, the WS user (with its password), the password alone, or turn it on or off."""
    fila = _fila(db, fila_id)
    datos = cambios.model_dump(exclude_none=True)
    if cambios.password is not None:
        datos["password"] = cambios.password.get_secret_value()
    try:
        fila = servicio.editar(db, fila, datos, usuario.id)
    except (ValueError, SecretosNoConfigurados) as error:
        raise _error_de_guardado(error) from None
    return _uno(db, fila)


@router.post("/{fila_id}/probar", response_model=PruebaOut)
async def probar(fila_id: int, db: Session = Depends(get_db)) -> PruebaOut:
    """A read-only GBP login with this seller's WS user."""
    fila = _fila(db, fila_id)
    try:
        return PruebaOut(**await servicio.probar(db, fila))
    except SecretosNoConfigurados:
        raise HTTPException(status_code=503, detail=SIN_CLAVES) from None
    except SecretoIlegible:
        raise HTTPException(status_code=409, detail=ILEGIBLE) from None
