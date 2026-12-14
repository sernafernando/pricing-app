"""Mail E3 (handoffs/mail-imap-plan.md §2): the inbox of `mail.ver`, limited to the user's assigned mailboxes.

A mailbox or message that is not the user's answers 404. Reading a message is audited. The HTML goes out raw and the
frontend sanitizes it (DOMPurify) before showing it."""

from __future__ import annotations

from datetime import datetime
from typing import List, Literal, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permiso
from app.core.database import get_db
from app.core.secretos import SecretoIlegible, SecretosNoConfigurados
from app.models.mail_mensaje import MailMensaje
from app.models.usuario import Usuario
from app.services.mail import bandeja as servicio

PERMISO_VER = "mail.ver"

router = APIRouter(prefix="/mail", tags=["mail"], dependencies=[Depends(require_permiso(PERMISO_VER))])


class BuzonPropio(BaseModel):
    id: int
    direccion: str
    nombre: str


class MensajeResumen(BaseModel):
    id: int
    buzon_id: int
    entrante: bool
    de: Optional[str]
    de_nombre: Optional[str]
    para: List[str]
    asunto: Optional[str]
    fecha: Optional[datetime]
    tiene_adjuntos: bool
    hilo_id: Optional[str]
    extracto: str


class Pagina(BaseModel):
    total: int
    mensajes: List[MensajeResumen]


class Adjunto(BaseModel):
    indice: int
    nombre: Optional[str]
    tipo: Optional[str]
    tamano: Optional[int]


class MensajeCompleto(MensajeResumen):
    cc: List[str]
    texto: Optional[str]
    texto_visible: Optional[str]
    html: Optional[str]
    adjuntos: List[Adjunto]
    hilo: List[MensajeResumen]


def _resumen(m: MailMensaje) -> MensajeResumen:
    return MensajeResumen(
        id=m.id,
        buzon_id=m.buzon_id,
        entrante=m.entrante,
        de=m.de,
        de_nombre=m.de_nombre,
        para=m.para or [],
        asunto=m.asunto,
        fecha=m.fecha,
        tiene_adjuntos=m.tiene_adjuntos,
        hilo_id=m.hilo_id,
        extracto=servicio.extracto(m.texto),
    )


def _mensaje(db: Session, usuario: Usuario, mensaje_id: int) -> MailMensaje:
    m = servicio.mensaje_visible(db, usuario, mensaje_id)
    if m is None:
        raise HTTPException(status_code=404, detail="Mail no encontrado")
    return m


@router.get("/mis-buzones", response_model=List[BuzonPropio])
def mis_buzones(db: Session = Depends(get_db), usuario: Usuario = Depends(get_current_user)) -> List[BuzonPropio]:
    return [BuzonPropio(id=b.id, direccion=b.direccion, nombre=b.nombre) for b in servicio.mis_buzones(db, usuario)]


@router.get("/mensajes", response_model=Pagina)
def listar(
    buzon_id: Optional[int] = None,
    carpeta: Optional[Literal["recibidos", "enviados"]] = None,
    q: Optional[str] = Query(None, max_length=200),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(get_current_user),
) -> Pagina:
    resultado = servicio.listar(db, usuario, buzon_id=buzon_id, carpeta=carpeta, q=q, offset=offset, limit=limit)
    if resultado is None:
        raise HTTPException(status_code=404, detail="Buzón no encontrado")
    total, pagina = resultado
    return Pagina(total=total, mensajes=[_resumen(m) for m in pagina])


@router.get("/mensajes/{mensaje_id}", response_model=MensajeCompleto)
def leer(
    mensaje_id: int, db: Session = Depends(get_db), usuario: Usuario = Depends(get_current_user)
) -> MensajeCompleto:
    m = _mensaje(db, usuario, mensaje_id)
    respuesta = MensajeCompleto(
        **_resumen(m).model_dump(),
        cc=m.cc or [],
        texto=m.texto,
        texto_visible=servicio.visible(m.texto),
        html=m.html,
        adjuntos=[
            Adjunto(indice=a.indice, nombre=a.nombre, tipo=a.tipo, tamano=a.tamano) for a in servicio.adjuntos(db, m.id)
        ],
        hilo=[_resumen(h) for h in servicio.hilo(db, m)],
    )
    servicio.auditar_lectura(db, usuario, m)
    return respuesta


@router.get("/mensajes/{mensaje_id}/adjuntos/{indice}")
def adjunto(
    mensaje_id: int, indice: int, db: Session = Depends(get_db), usuario: Usuario = Depends(get_current_user)
) -> Response:
    m = _mensaje(db, usuario, mensaje_id)
    meta = next((a for a in servicio.adjuntos(db, m.id) if a.indice == indice), None)
    if meta is None:
        raise HTTPException(status_code=404, detail="Adjunto no encontrado")
    nombre, tipo = meta.nombre or f"adjunto-{indice}", meta.tipo or "application/octet-stream"
    try:
        contenido = servicio.contenido_adjunto(db, m, indice)
    except servicio.AdjuntoNoDisponible:
        raise HTTPException(status_code=410, detail="El servidor de mail ya no tiene ese adjunto") from None
    except (SecretosNoConfigurados, SecretoIlegible):
        raise HTTPException(status_code=503, detail="No se puede leer la contraseña del buzón") from None
    except Exception:  # noqa: BLE001 - the server failed: never its text (it may hold an address)
        raise HTTPException(status_code=502, detail="No se pudo bajar el adjunto del servidor de mail") from None
    # `filename` must be ASCII (headers are latin-1); the real name travels in `filename*`.
    seguro = nombre.encode("ascii", "replace").decode().replace('"', "").replace("\r", "").replace("\n", "")
    return Response(
        content=contenido,
        media_type=tipo,
        headers={
            "Content-Disposition": f"attachment; filename=\"{seguro}\"; filename*=UTF-8''{quote(nombre)}",
            "X-Content-Type-Options": "nosniff",
        },
    )
