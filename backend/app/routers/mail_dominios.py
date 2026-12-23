"""Mail domains (handoffs/mail-dominios-servidor-tarea.md): `mail.administrar` loads each domain's IMAP and SMTP
servers once, plus whether its mailboxes log in with their own address, so a new mailbox is filled from it.

A domain is a template: editing or deleting it never touches the mailboxes already loaded. Ports are the TLS ones
the mailboxes take (the port sets the security)."""

from __future__ import annotations

import re
from collections import Counter
from typing import Annotated, List

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import AfterValidator, BaseModel, ConfigDict
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permiso
from app.core.database import get_db
from app.models.mail_buzon import MailBuzon
from app.models.mail_dominio import MailDominio
from app.models.usuario import Usuario
from app.routers.mail_buzones import PERMISO_ADMINISTRAR, Host, PuertoImap, PuertoSmtp

router = APIRouter(
    prefix="/mail/dominios",
    tags=["mail"],
    dependencies=[Depends(require_permiso(PERMISO_ADMINISTRAR))],
)

_DOMINIO = re.compile(r"^(?=.{3,255}$)[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+$")


def _dominio(valor: str) -> str:
    """'@Example.com' → 'example.com'; anything that is not a bare domain is refused."""
    limpio = valor.strip().lower().removeprefix("@")
    if not _DOMINIO.match(limpio):
        raise ValueError("Escribí solo el dominio, por ejemplo empresa.com.ar")
    return limpio


class DominioIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dominio: Annotated[str, AfterValidator(_dominio)]
    imap_host: Host
    imap_puerto: PuertoImap = 993
    smtp_host: Host
    smtp_puerto: PuertoSmtp = 465
    usuario_es_direccion: bool = False


class DominioOut(BaseModel):
    id: int
    dominio: str
    imap_host: str
    imap_puerto: int
    smtp_host: str
    smtp_puerto: int
    usuario_es_direccion: bool
    buzones: int  # mailboxes whose address is of this domain


def _out(d: MailDominio, buzones: int) -> DominioOut:
    return DominioOut(
        id=d.id,
        dominio=d.dominio,
        imap_host=d.imap_host,
        imap_puerto=d.imap_puerto,
        smtp_host=d.smtp_host,
        smtp_puerto=d.smtp_puerto,
        usuario_es_direccion=d.usuario_es_direccion,
        buzones=buzones,
    )


def _cantidades(db: Session) -> dict[str, int]:
    """How many mailboxes each domain has: one query over the addresses (a handful of rows)."""
    return Counter(d.rsplit("@", 1)[-1].lower() for (d,) in db.query(MailBuzon.direccion).all())


def _dominio_o_404(db: Session, dominio_id: int) -> MailDominio:
    d = db.get(MailDominio, dominio_id)
    if d is None:
        raise HTTPException(status_code=404, detail="Dominio no encontrado")
    return d


def _guardar(db: Session, d: MailDominio, datos: DominioIn, quien: int) -> DominioOut:
    for campo, valor in datos.model_dump().items():
        setattr(d, campo, valor)
    d.actualizado_por = quien
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail=f"Ya hay un dominio {datos.dominio}") from None
    db.refresh(d)
    return _out(d, _cantidades(db).get(d.dominio, 0))


@router.get("", response_model=List[DominioOut])
def listar(db: Session = Depends(get_db)) -> List[DominioOut]:
    cantidades = _cantidades(db)
    return [_out(d, cantidades.get(d.dominio, 0)) for d in db.query(MailDominio).order_by(MailDominio.dominio)]


@router.post("", response_model=DominioOut, status_code=201)
def crear(datos: DominioIn, db: Session = Depends(get_db), usuario: Usuario = Depends(get_current_user)) -> DominioOut:
    if db.query(MailDominio.id).filter(MailDominio.dominio == datos.dominio).first():
        raise HTTPException(status_code=409, detail=f"Ya hay un dominio {datos.dominio}")
    d = MailDominio()
    db.add(d)
    return _guardar(db, d, datos, usuario.id)


@router.put("/{dominio_id}", response_model=DominioOut)
def editar(
    dominio_id: int,
    datos: DominioIn,
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(get_current_user),
) -> DominioOut:
    """Only the domain changes: the mailboxes already loaded keep their servers (owner, 17/12)."""
    d = _dominio_o_404(db, dominio_id)
    otro = db.query(MailDominio.id).filter(MailDominio.dominio == datos.dominio, MailDominio.id != d.id).first()
    if otro:
        raise HTTPException(status_code=409, detail=f"Ya hay un dominio {datos.dominio}")
    return _guardar(db, d, datos, usuario.id)


@router.delete("/{dominio_id}", status_code=204)
def borrar(dominio_id: int, db: Session = Depends(get_db)) -> Response:
    """The mailboxes of the domain stay: they keep their own servers."""
    db.delete(_dominio_o_404(db, dominio_id))
    db.commit()
    return Response(status_code=204)
