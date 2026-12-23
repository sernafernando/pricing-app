"""Mail bulk actions (handoffs/mail-acciones-masivas-tarea.md S1-S5) on the mail selected in the inbox.

Permissions: read / unread needs only `mail.ver` (the view rule); delete and move need `mail.escribir`, because who can
send from a mailbox can delete from it (owner: "si puede escribir puede borrar, pero queda un log con lo borrado");
linking needs the contact permission of the single-mail link. Mail outside the user's mailboxes fails as not found.
"""

from __future__ import annotations

from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permiso
from app.core.database import get_db
from app.core.secretos import SecretoIlegible, SecretosNoConfigurados
from app.models.mail_buzon import MailBuzon
from app.models.usuario import Usuario
from app.services.mail import acciones, bandeja, conversaciones
from app.services.permisos_service import PermisosService

PERMISO_VER = "mail.ver"
PERMISO_ESCRIBIR = "mail.escribir"
PERMISO_CONTACTO_CLIENTE = "clientes.editar_contacto"

router = APIRouter(prefix="/mail", tags=["mail"], dependencies=[Depends(require_permiso(PERMISO_VER))])

Ids = List[int]


class _Seleccion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: Ids = Field(..., min_length=1, max_length=acciones.MAX_SELECCION)


class PedidoLeido(_Seleccion):
    leido: bool


class PedidoBorrar(_Seleccion):
    para_siempre: bool = False  # mail inside the Trash goes for good only with this


class PedidoMover(_Seleccion):
    carpeta: str = Field(..., min_length=1, max_length=255)
    dejar_enviados: bool = False  # a whole conversation: our own mail stays in Enviados


class PedidoVincular(_Seleccion):
    cliente_cust_id: int
    # Only these addresses (the ones ticked for a whole conversation); without it, every mail's.
    direcciones: Optional[List[str]] = Field(None, min_length=1, max_length=acciones.MAX_SELECCION)


class VinculoOut(BaseModel):
    tipo: Literal["cliente", "proveedor"]
    id: int
    nombre: Optional[str]


class DireccionOut(BaseModel):
    direccion: str
    nombre: Optional[str]
    mails: int
    propia: bool  # a mailbox of ours: never linked
    sugerida: bool
    vinculo: Optional[VinculoOut]


class Fallido(BaseModel):
    id: int
    error: str


class ResultadoOut(BaseModel):
    ok: List[int]
    fallidos: List[Fallido]


class CarpetaOut(BaseModel):
    nombre: str
    papelera: bool
    destino: bool  # mail can be moved there: every folder but the Trash (use Delete)


class SeleccionOut(BaseModel):
    ids: List[int]
    total: int


class SeleccionConversacionesOut(SeleccionOut):
    conversaciones: int  # how many are in `ids`, whole; `total` is how many the filter has
    ids_enviados: List[int]  # our own mail among them: a move leaves it in Enviados


def _exigir(db: Session, usuario: Usuario, permiso: str) -> None:
    if not PermisosService(db).tiene_permiso(usuario, permiso):
        raise HTTPException(status_code=403, detail=f"Falta el permiso {permiso}")


def _out(r: acciones.Resultado) -> ResultadoOut:
    return ResultadoOut(ok=r.ok, fallidos=[Fallido(**f) for f in r.fallidos])


@router.post("/acciones/leido", response_model=ResultadoOut)
def marcar(pedido: PedidoLeido, db: Session = Depends(get_db), usuario: Usuario = Depends(get_current_user)):
    return _out(acciones.marcar(db, usuario, pedido.ids, pedido.leido))


def _servidor(funcion, *args):
    try:
        return _out(funcion(*args))
    except (SecretosNoConfigurados, SecretoIlegible):
        raise HTTPException(status_code=503, detail="No se puede leer la contraseña del buzón") from None


@router.post("/acciones/borrar", response_model=ResultadoOut)
def borrar(pedido: PedidoBorrar, db: Session = Depends(get_db), usuario: Usuario = Depends(get_current_user)):
    _exigir(db, usuario, PERMISO_ESCRIBIR)
    return _servidor(acciones.borrar, db, usuario, pedido.ids, pedido.para_siempre)


@router.post("/acciones/mover", response_model=ResultadoOut)
def mover(pedido: PedidoMover, db: Session = Depends(get_db), usuario: Usuario = Depends(get_current_user)):
    _exigir(db, usuario, PERMISO_ESCRIBIR)
    return _servidor(acciones.mover, db, usuario, pedido.ids, pedido.carpeta, pedido.dejar_enviados)


@router.post("/acciones/vincular", response_model=ResultadoOut)
def vincular(pedido: PedidoVincular, db: Session = Depends(get_db), usuario: Usuario = Depends(get_current_user)):
    _exigir(db, usuario, PERMISO_CONTACTO_CLIENTE)
    return _out(acciones.vincular(db, usuario, pedido.ids, pedido.cliente_cust_id, pedido.direcciones))


@router.post("/acciones/direcciones", response_model=List[DireccionOut])
def direcciones(pedido: _Seleccion, db: Session = Depends(get_db), usuario: Usuario = Depends(get_current_user)):
    """The addresses linking these mails would link, to choose from before linking. Changes nothing (POST: up to 1000 ids)."""
    _exigir(db, usuario, PERMISO_CONTACTO_CLIENTE)
    return acciones.direcciones(db, usuario, pedido.ids)


@router.get("/buzones/{buzon_id}/carpetas", response_model=List[CarpetaOut])
def carpetas(buzon_id: int, db: Session = Depends(get_db), usuario: Usuario = Depends(get_current_user)):
    """The folders to move to; only for who can move (send) from that mailbox."""
    _exigir(db, usuario, PERMISO_ESCRIBIR)
    if buzon_id not in bandeja.buzon_ids(db, usuario):
        raise HTTPException(status_code=404, detail="Buzón no encontrado")
    buzon = db.get(MailBuzon, buzon_id)
    try:
        return [CarpetaOut(**c) for c in acciones.carpetas_de(db, buzon)]
    except (SecretosNoConfigurados, SecretoIlegible):
        raise HTTPException(status_code=503, detail="No se puede leer la contraseña del buzón") from None
    except Exception:  # noqa: BLE001 - never the server's text (it may hold an address)
        raise HTTPException(status_code=502, detail="No se pudieron leer las carpetas del servidor de mail") from None


@router.get("/seleccion", response_model=SeleccionOut)
def seleccion(
    buzon_id: Optional[int] = None,
    carpeta: Optional[Literal["recibidos", "enviados"]] = None,
    q: Optional[str] = Query(None, max_length=200),
    vinculo: Optional[Literal["sin_vincular"]] = None,
    no_leidos: bool = False,
    carpeta_servidor: Optional[str] = Query(None, max_length=255),
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(get_current_user),
) -> SeleccionOut:
    """Every mail of the inbox's current filter (up to `MAX_SELECCION`), for "select all of this folder"."""
    r = bandeja.seleccion(
        db, usuario, tope=acciones.MAX_SELECCION, buzon_id=buzon_id, carpeta=carpeta, q=q, vinculo=vinculo,
        no_leidos=no_leidos, carpeta_servidor=carpeta_servidor,
    )  # fmt: skip
    if r is None:
        raise HTTPException(status_code=404, detail="Buzón no encontrado")
    total, ids = r
    return SeleccionOut(ids=ids, total=total)


@router.get("/seleccion-conversaciones", response_model=SeleccionConversacionesOut)
def seleccion_conversaciones(
    buzon_id: Optional[int] = None,
    carpeta: Optional[Literal["recibidos", "enviados"]] = None,
    q: Optional[str] = Query(None, max_length=200),
    vinculo: Optional[Literal["sin_vincular"]] = None,
    no_leidos: bool = False,
    carpeta_servidor: Optional[str] = Query(None, max_length=255),
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(get_current_user),
) -> SeleccionConversacionesOut:
    """The same for the grouped list: the mail of its newest whole conversations, up to `MAX_SELECCION` mails."""
    r = conversaciones.seleccion(
        db, usuario, tope=acciones.MAX_SELECCION, buzon_id=buzon_id, carpeta=carpeta, q=q, vinculo=vinculo,
        no_leidos=no_leidos, carpeta_servidor=carpeta_servidor,
    )  # fmt: skip
    if r is None:
        raise HTTPException(status_code=404, detail="Buzón no encontrado")
    total, tomadas, mails = r
    return SeleccionConversacionesOut(
        ids=[m.id for m in mails],
        total=total,
        conversaciones=tomadas,
        ids_enviados=[m.id for m in mails if not m.entrante],
    )
