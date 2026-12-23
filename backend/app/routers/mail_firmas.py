"""Mail signatures (handoffs/mail-firmas-tarea.md).

Each mail user (`mail.ver`) reads and edits their own signature, prefilled from their data until saved (S2, S9). The
composer asks which signatures a mailbox offers: from a general one the user's and the mailbox's, from a personal one
only the user's (S3). `mail.administrar` sees and changes everyone's and the mailboxes' (S2, S4). Every signature is
sanitized by the server (`app.services.mail.firmas`).
"""

from __future__ import annotations

from typing import Annotated, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permiso
from app.core.config import settings
from app.core.database import get_db
from app.models.mail_buzon import MailBuzon
from app.models.mail_firma import MailFirma
from app.models.usuario import Usuario
from app.routers.mail_envio import FirmaMail, mi_buzon
from app.services.mail import firmas

PERMISO_VER = "mail.ver"
PERMISO_ADMINISTRAR = "mail.administrar"

router = APIRouter(prefix="/mail/firmas", tags=["mail"])


class FirmaIn(FirmaMail):
    cargo: Optional[Annotated[str, StringConstraints(max_length=100)]] = None
    telefono: Optional[Annotated[str, StringConstraints(max_length=50)]] = None


class FirmaOut(BaseModel):
    logo_url: Optional[str]
    contenido: str
    cargo: Optional[str]
    telefono: Optional[str]
    html: str
    guardada: bool


class PlantillaIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nombre: Annotated[str, StringConstraints(max_length=255)] = ""
    cargo: Annotated[str, StringConstraints(max_length=100)] = ""
    email: Annotated[str, StringConstraints(max_length=255)] = ""
    telefono: Annotated[str, StringConstraints(max_length=50)] = ""


class Opciones(BaseModel):
    general: bool
    propia: FirmaMail
    buzon: Optional[FirmaMail]
    predeterminada: Literal["propia", "buzon"]


class UsuarioFirma(BaseModel):
    usuario_id: int
    nombre: str
    email: Optional[str]
    firma: Optional[FirmaOut]


class BuzonFirma(BaseModel):
    buzon_id: int
    direccion: str
    nombre: str
    general: bool
    firma: Optional[FirmaOut]


class Listado(BaseModel):
    usuarios: List[UsuarioFirma]
    buzones: List[BuzonFirma]


def _out(datos: dict, guardada: bool) -> FirmaOut:
    return FirmaOut(**datos, html=firmas.componer(datos["logo_url"], datos["contenido"]), guardada=guardada)


def _guardada(f: MailFirma) -> FirmaOut:
    datos = {"logo_url": f.logo_url, "contenido": f.contenido, "cargo": f.cargo, "telefono": f.telefono}
    return _out(datos, guardada=True)


def _datos_de_usuario(db: Session, usuario: Usuario) -> tuple[dict, bool]:
    """A user's signature fields, and whether they saved it (else the template with their data, S9)."""
    f = firmas.de_usuario(db, usuario.id)
    if f is None:
        return firmas.plantilla_de_usuario(usuario), False
    return {"logo_url": f.logo_url, "contenido": f.contenido, "cargo": f.cargo, "telefono": f.telefono}, True


def _de_usuario(db: Session, usuario: Usuario) -> FirmaOut:
    datos, guardada = _datos_de_usuario(db, usuario)
    return _out(datos, guardada=guardada)


def _de_buzon(db: Session, buzon: MailBuzon) -> FirmaOut:
    f = firmas.de_buzon(db, buzon.id)
    if f is not None:
        return _guardada(f)
    datos = {
        "logo_url": settings.MAIL_FIRMA_LOGO_URL,
        "contenido": firmas.plantilla(nombre=buzon.nombre, cargo="", email=buzon.direccion, telefono=""),
        "cargo": None,
        "telefono": None,
    }
    return _out(datos, guardada=False)


def _guardar(db: Session, datos: FirmaIn, por: int, **duenio: int) -> MailFirma:
    f = firmas.guardar(
        db,
        logo_url=datos.logo_url,
        contenido=datos.contenido,
        cargo=datos.cargo,
        telefono=datos.telefono,
        por=por,
        **duenio,
    )
    db.commit()
    db.refresh(f)
    return f


# --- mine ---------------------------------------------------------------------------------------------------------


@router.get("/mia", response_model=FirmaOut, dependencies=[Depends(require_permiso(PERMISO_VER))])
def mi_firma(db: Session = Depends(get_db), usuario: Usuario = Depends(get_current_user)) -> FirmaOut:
    return _de_usuario(db, usuario)


@router.put("/mia", response_model=FirmaOut, dependencies=[Depends(require_permiso(PERMISO_VER))])
def guardar_mi_firma(
    datos: FirmaIn, db: Session = Depends(get_db), usuario: Usuario = Depends(get_current_user)
) -> FirmaOut:
    return _guardada(_guardar(db, datos, usuario.id, usuario_id=usuario.id))


@router.post("/plantilla", response_model=FirmaMail, dependencies=[Depends(require_permiso(PERMISO_VER))])
def plantilla(datos: PlantillaIn) -> FirmaMail:
    """The template prefilled from the given data (S9); the phone is optional (S8). Nothing is stored."""
    contenido = firmas.plantilla(nombre=datos.nombre, cargo=datos.cargo, email=datos.email, telefono=datos.telefono)
    return FirmaMail(logo_url=settings.MAIL_FIRMA_LOGO_URL, contenido=contenido)


@router.get("/opciones", response_model=Opciones, dependencies=[Depends(require_permiso(PERMISO_VER))])
def opciones(buzon_id: int, db: Session = Depends(get_db), usuario: Usuario = Depends(get_current_user)) -> Opciones:
    """The signatures the composer offers for one of my mailboxes (S3). Mine always (prefilled until I save it); the
    mailbox's only when it is general and an admin saved one."""
    buzon = mi_buzon(db, usuario, buzon_id)
    mia, _ = _datos_de_usuario(db, usuario)
    general = firmas.es_general(db, buzon)
    propia_del_buzon = firmas.de_buzon(db, buzon.id) if general else None
    return Opciones(
        general=general,
        propia=FirmaMail(logo_url=mia["logo_url"], contenido=mia["contenido"]),
        buzon=(
            FirmaMail(logo_url=propia_del_buzon.logo_url, contenido=propia_del_buzon.contenido)
            if propia_del_buzon is not None
            else None
        ),
        predeterminada="propia",
    )


# --- admin --------------------------------------------------------------------------------------------------------

_admin = [Depends(require_permiso(PERMISO_ADMINISTRAR))]


def _usuario(db: Session, usuario_id: int) -> Usuario:
    u = db.get(Usuario, usuario_id)
    if u is None:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    return u


def _buzon(db: Session, buzon_id: int) -> MailBuzon:
    b = db.get(MailBuzon, buzon_id)
    if b is None:
        raise HTTPException(status_code=404, detail="Buzón no encontrado")
    return b


@router.get("", response_model=Listado, dependencies=_admin)
def listar(db: Session = Depends(get_db)) -> Listado:
    """Every active user and every mailbox, with the signature each one saved (None when not yet)."""
    guardadas = db.query(MailFirma).all()
    por_usuario = {f.usuario_id: f for f in guardadas if f.usuario_id is not None}
    por_buzon = {f.buzon_id: f for f in guardadas if f.buzon_id is not None}
    usuarios = db.query(Usuario).filter(Usuario.activo.is_(True)).order_by(Usuario.nombre, Usuario.id).all()
    buzones = db.query(MailBuzon).order_by(MailBuzon.direccion).all()
    correos = firmas.correos_de_usuarios(db)
    return Listado(
        usuarios=[
            UsuarioFirma(
                usuario_id=u.id,
                nombre=u.nombre,
                email=u.email,
                firma=_guardada(por_usuario[u.id]) if u.id in por_usuario else None,
            )
            for u in usuarios
        ],
        buzones=[
            BuzonFirma(
                buzon_id=b.id,
                direccion=b.direccion,
                nombre=b.nombre,
                general=firmas.general_para(b.direccion, correos),
                firma=_guardada(por_buzon[b.id]) if b.id in por_buzon else None,
            )
            for b in buzones
        ],
    )


@router.get("/usuarios/{usuario_id}", response_model=FirmaOut, dependencies=_admin)
def firma_de_usuario(usuario_id: int, db: Session = Depends(get_db)) -> FirmaOut:
    return _de_usuario(db, _usuario(db, usuario_id))


@router.put("/usuarios/{usuario_id}", response_model=FirmaOut, dependencies=_admin)
def guardar_firma_de_usuario(
    usuario_id: int, datos: FirmaIn, db: Session = Depends(get_db), admin: Usuario = Depends(get_current_user)
) -> FirmaOut:
    u = _usuario(db, usuario_id)
    return _guardada(_guardar(db, datos, admin.id, usuario_id=u.id))


@router.get("/buzones/{buzon_id}", response_model=FirmaOut, dependencies=_admin)
def firma_de_buzon(buzon_id: int, db: Session = Depends(get_db)) -> FirmaOut:
    return _de_buzon(db, _buzon(db, buzon_id))


@router.put("/buzones/{buzon_id}", response_model=FirmaOut, dependencies=_admin)
def guardar_firma_de_buzon(
    buzon_id: int, datos: FirmaIn, db: Session = Depends(get_db), admin: Usuario = Depends(get_current_user)
) -> FirmaOut:
    b = _buzon(db, buzon_id)
    return _guardada(_guardar(db, datos, admin.id, buzon_id=b.id))
