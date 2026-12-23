"""Mail E3 (handoffs/mail-imap-plan.md §2): the inbox of `mail.ver`, limited to the user's assigned mailboxes.

A mailbox or message that is not the user's answers 404. Reading a message is audited. The HTML goes out raw and the
frontend sanitizes it (DOMPurify) before showing it."""

from __future__ import annotations

import mimetypes
from datetime import datetime
from typing import Any, List, Literal, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, model_validator
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permiso
from app.core.database import get_db
from app.core.secretos import SecretoIlegible, SecretosNoConfigurados
from app.models.mail_mensaje import MailMensaje, MailPreferencia
from app.models.usuario import Usuario
from app.services.mail import avisos
from app.services.mail import bandeja as servicio
from app.services.mail.sync import UIDVALIDITY_LOCAL, UIDVALIDITY_MOVIENDO
from app.models.proveedor import Proveedor
from app.services import crm_oportunidades
from app.services.cliente_contacto import texto
from app.services.mail import conversaciones, vinculos
from app.services.permisos_service import PermisosService

PERMISO_VER = "mail.ver"
TIPOS_CONOCIDOS = frozenset(
    {
        "application/pdf",
        "image/png",
        "image/jpeg",
        "image/gif",
        "text/plain",
        "text/csv",
        "application/zip",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/vnd.ms-excel",
        "application/msword",
    }
)
PERMISO_CONTACTO_CLIENTE = "clientes.editar_contacto"
PERMISO_PROVEEDORES = "administracion.gestionar_proveedores"

router = APIRouter(prefix="/mail", tags=["mail"], dependencies=[Depends(require_permiso(PERMISO_VER))])


class BuzonPropio(BaseModel):
    id: int
    direccion: str
    nombre: str


class Vinculo(BaseModel):
    tipo: Literal["cliente", "proveedor"]
    id: int
    nombre: Optional[str]


class VincularPedido(BaseModel):
    """Exactly one of the two."""

    model_config = ConfigDict(extra="forbid")

    cliente_cust_id: Optional[int] = None
    proveedor_id: Optional[int] = None

    @model_validator(mode="after")
    def _uno(self) -> "VincularPedido":
        if (self.cliente_cust_id is None) == (self.proveedor_id is None):
            raise ValueError("Elegí un cliente o un proveedor")
        return self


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
    leido: bool = True
    contraparte: Optional[str] = None
    vinculo: Optional[Vinculo] = None
    carpeta: Optional[str] = None  # the server folder it is in


class Carpeta(BaseModel):
    buzon_id: int
    nombre: str
    delimitador: Optional[str]
    papelera: bool
    enviados: bool
    no_leidos: int


class Pagina(BaseModel):
    total: int
    mensajes: List[MensajeResumen]
    no_leidos: int = 0  # received mail not read yet, in the mailbox asked for or all of the user's


class ConversacionResumen(BaseModel):
    """One row of the grouped list: a whole conversation of one mailbox."""

    clave: str
    buzon_id: int
    asunto: Optional[str]  # of its first mail
    participantes: List[str]
    solo_enviados: bool  # nobody wrote to us in it: `participantes` are who we wrote to
    cantidad: int
    ids_no_leidos: List[int]  # received and not read
    fecha: Optional[datetime]  # of its newest mail
    extracto: str
    tiene_adjuntos: bool
    vinculo: Optional[Vinculo] = None
    ids: List[int]  # oldest first
    carpetas: List[Optional[str]]  # the server folder of each of `ids`: the unread circles are per folder
    ids_enviados: List[int]  # our own mail among them: a move leaves it in Enviados
    coincidencias: List[int]  # the mail the search or filter matched


class PaginaConversaciones(BaseModel):
    total: int  # conversations
    no_leidos: int = 0  # the same count as the plain list
    conversaciones: List[ConversacionResumen]


class MensajeDelArbol(MensajeResumen):
    nivel: int  # 0 = the first mail, 1 = an answer to it...


class Posicion(BaseModel):
    offset: Optional[int]  # None: the mail is not in that list


class Preferencias(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agrupar: bool = False  # "Agrupar por conversación"


class Adjunto(BaseModel):
    indice: int
    nombre: Optional[str]
    tipo: Optional[str]
    tamano: Optional[int]


class MensajeCompleto(MensajeResumen):
    cc: List[str]
    bcc: List[str]  # hidden recipients: only a sent mail has them
    texto: Optional[str]
    texto_visible: Optional[str]
    html: Optional[str]
    adjuntos: List[Adjunto]
    hilo: List[MensajeResumen]


Nombres = tuple[dict[int, str], dict[int, str]]


def _vinculo(m: MailMensaje, nombres: Nombres) -> Optional[Vinculo]:
    if m.cliente_cust_id:
        return Vinculo(tipo="cliente", id=m.cliente_cust_id, nombre=nombres[0].get(m.cliente_cust_id))
    if m.proveedor_id:
        return Vinculo(tipo="proveedor", id=m.proveedor_id, nombre=nombres[1].get(m.proveedor_id))
    return None


def _resumen(m: MailMensaje, nombres: Nombres = ({}, {})) -> MensajeResumen:
    return MensajeResumen(**_datos(m, nombres, servicio.extracto(m.texto)))


def _datos(m: Any, nombres: Nombres, extracto: str) -> dict[str, Any]:
    return dict(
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
        extracto=extracto,
        leido=bool(m.leido) or not m.entrante,
        contraparte=m.contraparte,
        vinculo=_vinculo(m, nombres),
        carpeta=m.carpeta,
    )


def _mensaje(db: Session, usuario: Usuario, mensaje_id: int) -> MailMensaje:
    m = servicio.mensaje_visible(db, usuario, mensaje_id)
    if m is None:
        raise HTTPException(status_code=404, detail="Mail no encontrado")
    return m


@router.get("/mis-buzones", response_model=List[BuzonPropio])
def mis_buzones(db: Session = Depends(get_db), usuario: Usuario = Depends(get_current_user)) -> List[BuzonPropio]:
    return [BuzonPropio(id=b.id, direccion=b.direccion, nombre=b.nombre) for b in servicio.mis_buzones(db, usuario)]


@router.get("/carpetas", response_model=List[Carpeta])
def carpetas(db: Session = Depends(get_db), usuario: Usuario = Depends(get_current_user)) -> List[Carpeta]:
    """The folder tree of my mailboxes (every folder the server has), with each one's unread mail."""
    return [Carpeta(**c) for c in servicio.carpetas(db, usuario)]


@router.get("/mensajes", response_model=Pagina)
def listar(
    buzon_id: Optional[int] = None,
    carpeta: Optional[Literal["recibidos", "enviados"]] = None,
    q: Optional[str] = Query(None, max_length=200),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    vinculo: Optional[Literal["sin_vincular"]] = None,
    cliente_cust_id: Optional[int] = None,
    proveedor_id: Optional[int] = None,
    no_leidos: bool = False,
    carpeta_servidor: Optional[str] = Query(None, max_length=255),
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(get_current_user),
) -> Pagina:
    """Also the fichas: a customer's or supplier's linked mail (only of the user's mailboxes), and "Sin vincular"."""
    resultado = servicio.listar(
        db,
        usuario,
        buzon_id=buzon_id,
        carpeta=carpeta,
        q=q,
        offset=offset,
        limit=limit,
        vinculo=vinculo,
        cliente_cust_id=cliente_cust_id,
        proveedor_id=proveedor_id,
        no_leidos=no_leidos,
        carpeta_servidor=carpeta_servidor,
    )
    if resultado is None:
        raise HTTPException(status_code=404, detail="Buzón no encontrado")
    total, pagina = resultado
    nombres = vinculos.nombres(db, pagina)
    sin_leer = servicio.no_leidos(db, usuario, buzon_id)
    return Pagina(total=total, mensajes=[_resumen(m, nombres) for m in pagina], no_leidos=sin_leer)


def _conversacion(c: conversaciones.Conversacion, nombres: Nombres) -> ConversacionResumen:
    recibidos = [m for m in c.mensajes if m.entrante]
    if recibidos:
        participantes = [m.de_nombre or m.de or "" for m in c.mensajes]
    else:
        participantes = [d for m in c.mensajes for d in m.para or []]
    vinculado = next((m for m in reversed(c.mensajes) if m.cliente_cust_id or m.proveedor_id), None)
    return ConversacionResumen(
        clave=c.clave,
        buzon_id=c.buzon_id,
        asunto=c.mensajes[0].asunto,
        participantes=[p for p in dict.fromkeys(participantes) if p],
        solo_enviados=not recibidos,
        cantidad=len(c.mensajes),
        ids_no_leidos=[m.id for m in recibidos if not m.leido],
        fecha=c.mensajes[-1].fecha,
        extracto=c.extracto,
        tiene_adjuntos=any(m.tiene_adjuntos for m in c.mensajes),
        vinculo=_vinculo(vinculado, nombres) if vinculado else None,
        ids=[m.id for m in c.mensajes],
        carpetas=[m.carpeta for m in c.mensajes],
        ids_enviados=[m.id for m in c.mensajes if not m.entrante],
        coincidencias=c.coincidencias,
    )


@router.get("/conversaciones", response_model=PaginaConversaciones)
def listar_conversaciones(
    buzon_id: Optional[int] = None,
    carpeta: Optional[Literal["recibidos", "enviados"]] = None,
    q: Optional[str] = Query(None, max_length=200),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    vinculo: Optional[Literal["sin_vincular"]] = None,
    no_leidos: bool = False,
    carpeta_servidor: Optional[str] = Query(None, max_length=255),
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(get_current_user),
) -> PaginaConversaciones:
    """The list grouped by conversation, under the same filters: a conversation shows when any of its mail matches."""
    resultado = conversaciones.listar(
        db,
        usuario,
        offset=offset,
        limit=limit,
        buzon_id=buzon_id,
        carpeta=carpeta,
        q=q,
        vinculo=vinculo,
        no_leidos=no_leidos,
        carpeta_servidor=carpeta_servidor,
    )
    if resultado is None:
        raise HTTPException(status_code=404, detail="Buzón no encontrado")
    total, pagina = resultado
    nombres = vinculos.nombres(db, [m for c in pagina for m in c.mensajes])
    return PaginaConversaciones(
        total=total,
        no_leidos=servicio.no_leidos(db, usuario, buzon_id),
        conversaciones=[_conversacion(c, nombres) for c in pagina],
    )


@router.get("/mensajes/{mensaje_id}/conversacion", response_model=List[MensajeDelArbol])
def conversacion(
    mensaje_id: int, db: Session = Depends(get_db), usuario: Usuario = Depends(get_current_user)
) -> List[MensajeDelArbol]:
    """The conversation of a mail as a tree in reading order. Only the summaries: nothing is marked read."""
    arbol = conversaciones.arbol(db, _mensaje(db, usuario, mensaje_id))
    nombres = vinculos.nombres(db, [m for m, _, _ in arbol])
    return [MensajeDelArbol(**_datos(m, nombres, extracto), nivel=nivel) for m, nivel, extracto in arbol]


@router.get("/posicion", response_model=Posicion)
def posicion(
    mensaje_id: int,
    agrupar: bool,
    buzon_id: Optional[int] = None,
    carpeta: Optional[Literal["recibidos", "enviados"]] = None,
    q: Optional[str] = Query(None, max_length=200),
    vinculo: Optional[Literal["sin_vincular"]] = None,
    no_leidos: bool = False,
    carpeta_servidor: Optional[str] = Query(None, max_length=255),
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(get_current_user),
) -> Posicion:
    """Where a mail is in the plain or the grouped list: switching views stays at the same mail."""
    return Posicion(
        offset=conversaciones.posicion(
            db,
            usuario,
            mensaje_id,
            agrupar=agrupar,
            buzon_id=buzon_id,
            carpeta=carpeta,
            q=q,
            vinculo=vinculo,
            no_leidos=no_leidos,
            carpeta_servidor=carpeta_servidor,
        )
    )


@router.get("/preferencias", response_model=Preferencias)
def preferencias(db: Session = Depends(get_db), usuario: Usuario = Depends(get_current_user)) -> Preferencias:
    """My own choices for this screen, on any computer."""
    fila = db.get(MailPreferencia, usuario.id)
    return Preferencias(agrupar=bool(fila and fila.agrupar))


@router.put("/preferencias", response_model=Preferencias)
def guardar_preferencias(
    pedido: Preferencias, db: Session = Depends(get_db), usuario: Usuario = Depends(get_current_user)
) -> Preferencias:
    # One statement: two tabs saving for the first time at once never clash.
    fila = insert(MailPreferencia).values(usuario_id=usuario.id, agrupar=pedido.agrupar)
    db.execute(fila.on_conflict_do_update(index_elements=["usuario_id"], set_={"agrupar": pedido.agrupar}))
    db.commit()
    return pedido


@router.get("/mensajes/{mensaje_id}", response_model=MensajeCompleto)
def leer(
    mensaje_id: int, db: Session = Depends(get_db), usuario: Usuario = Depends(get_current_user)
) -> MensajeCompleto:
    m = _mensaje(db, usuario, mensaje_id)
    sin_leer = m.entrante and not m.leido
    servicio.marcar_leido(db, m)  # never waits for the mail server: mail.sync flags it \Seen there
    respuesta = _completo(db, m)
    servicio.auditar_lectura(db, usuario, m)  # commits
    if sin_leer:
        avisos.avisar_leido(db, m)
    return respuesta


def _completo(db: Session, m: MailMensaje) -> MensajeCompleto:
    hilo = servicio.hilo(db, m)
    nombres = vinculos.nombres(db, hilo + [m])
    return MensajeCompleto(
        **_resumen(m, nombres).model_dump(),
        cc=m.cc or [],
        bcc=m.bcc or [],
        texto=m.texto,
        texto_visible=servicio.visible(m.texto),
        html=m.html,
        adjuntos=[
            Adjunto(indice=a.indice, nombre=a.nombre, tipo=a.tipo, tamano=a.tamano) for a in servicio.adjuntos(db, m.id)
        ],
        hilo=[_resumen(h, nombres) for h in hilo],
    )


class Opcion(BaseModel):
    id: int
    nombre: Optional[str]


def _exigir(db: Session, usuario: Usuario, permiso: str) -> None:
    if not PermisosService(db).tiene_permiso(usuario, permiso):
        raise HTTPException(status_code=403, detail=f"Falta el permiso {permiso}")


@router.get("/vincular/clientes", response_model=List[Opcion])
def buscar_clientes(
    q: str = Query(..., min_length=2, max_length=100),
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(get_current_user),
) -> List[Opcion]:
    """The customer picker of "Vincular": the same search as the Clientes list, by name."""
    _exigir(db, usuario, PERMISO_CONTACTO_CLIENTE)
    return [Opcion(id=c.cust_id, nombre=texto(c.cust_name)) for c in crm_oportunidades.buscar_clientes(db, q, 20)]


@router.get("/vincular/proveedores", response_model=List[Opcion])
def buscar_proveedores(
    q: str = Query(..., min_length=2, max_length=100),
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(get_current_user),
) -> List[Opcion]:
    _exigir(db, usuario, PERMISO_PROVEEDORES)
    literal = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    filas = (
        db.query(Proveedor.id, Proveedor.nombre)
        .filter(Proveedor.activo.is_(True), Proveedor.nombre.ilike(f"%{literal}%", escape="\\"))
        .order_by(Proveedor.nombre)
        .limit(20)
        .all()
    )
    return [Opcion(id=i, nombre=n) for i, n in filas]


@router.post("/mensajes/{mensaje_id}/vincular", response_model=MensajeCompleto)
def vincular(
    mensaje_id: int,
    pedido: VincularPedido,
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(get_current_user),
) -> MensajeCompleto:
    """Link a mail by hand: its address is added to the customer's contacts (or the supplier's), so it needs the
    permission that edits that ABM too."""
    _exigir(db, usuario, PERMISO_CONTACTO_CLIENTE if pedido.cliente_cust_id is not None else PERMISO_PROVEEDORES)
    m = _mensaje(db, usuario, mensaje_id)
    try:
        if pedido.cliente_cust_id is not None:
            vinculos.vincular_a_cliente(db, m, pedido.cliente_cust_id, usuario.id)
        else:
            vinculos.vincular_a_proveedor(db, m, pedido.proveedor_id, usuario.id)
    except vinculos.VinculoError as e:
        db.rollback()
        raise HTTPException(status_code=e.status, detail=str(e)) from None
    db.refresh(m)
    return _completo(db, m)


# Python's built-in table only: the host's mime.types must not change the names a download gets.
_EXTENSIONES = mimetypes.MimeTypes()


def _sin_nombre(indice: int, tipo: Optional[str]) -> str:
    """The name of a part sent without one (an inline image, a forwarded mail): numbered as the reader lists it, with
    the extension of its declared type so the OS can open it (`.eml` for a forwarded mail)."""
    return f"adjunto-{indice + 1}{_EXTENSIONES.guess_extension((tipo or '').lower()) or ''}"


@router.get("/mensajes/{mensaje_id}/adjuntos/{indice}")
def adjunto(
    mensaje_id: int, indice: int, db: Session = Depends(get_db), usuario: Usuario = Depends(get_current_user)
) -> Response:
    m = _mensaje(db, usuario, mensaje_id)
    meta = next((a for a in servicio.adjuntos(db, m.id) if a.indice == indice), None)
    if meta is None:
        raise HTTPException(status_code=404, detail="Adjunto no encontrado")
    if m.uidvalidity == UIDVALIDITY_MOVIENDO:  # moved in Pricing, its new UID not known yet
        raise HTTPException(
            status_code=409,
            detail="El mail se está moviendo de carpeta: el adjunto se puede bajar en un par de minutos",
        )
    if m.uidvalidity == UIDVALIDITY_LOCAL:  # a sent copy the server has not numbered yet: nothing to ask it for
        raise HTTPException(
            status_code=409,
            detail="Es la copia que guardó Pricing al enviar: el adjunto se puede bajar cuando el mail aparece en "
            "Enviados del servidor de mail",
        )
    nombre = meta.nombre or _sin_nombre(indice, meta.tipo)
    # The type the mail declares only when it is a plain document or image; anything else downloads as bytes.
    tipo = meta.tipo if (meta.tipo or "").lower() in TIPOS_CONOCIDOS else "application/octet-stream"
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
