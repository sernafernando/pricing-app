"""Mail E1 (handoffs/mail-imap-plan.md §2): Configuración → Mail. Only `mail.administrar` (the owner) lists, loads,
edits and assigns the company mailboxes and tests their connection.

The password is write-only: it is accepted on create and edit, never answered (`tiene_password` says one is stored).
Without `MAIL_CREDENTIALS_KEYS` nothing is stored (503)."""

from __future__ import annotations

from typing import Annotated, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, StringConstraints
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permiso
from app.core.database import get_db
from app.core.secretos import SecretoIlegible, SecretosNoConfigurados
from app.models.mail_buzon import MailBuzon
from app.models.usuario import Usuario
from app.services.mail import buzones as servicio
from app.services.mail import bulk_mailboxes

PERMISO_ADMINISTRAR = "mail.administrar"

router = APIRouter(
    prefix="/mail/buzones",
    tags=["mail"],
    dependencies=[Depends(require_permiso(PERMISO_ADMINISTRAR))],
)

Texto = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
Host = Texto
# TLS always: IMAP over implicit TLS, SMTP over implicit TLS (465) or STARTTLS (587). No plain-text port.
PuertoImap = Literal[993]
PuertoSmtp = Literal[465, 587]
Password = Annotated[SecretStr, Field(min_length=1, max_length=500)]  # hidden in repr and logs
SIN_CLAVES = "Falta configurar MAIL_CREDENTIALS_KEYS en el servidor: no se puede guardar la contraseña"


class BuzonAlta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    direccion: EmailStr
    nombre: Annotated[Texto, Field(max_length=100)]
    imap_host: Host
    imap_puerto: PuertoImap = 993
    smtp_host: Host
    smtp_puerto: PuertoSmtp = 465
    usuario: Texto
    password: Password


class BuzonEdicion(BaseModel):
    """Fields left out stay as they are; a password left out keeps the stored one."""

    model_config = ConfigDict(extra="forbid")

    direccion: Optional[EmailStr] = None
    nombre: Optional[Annotated[Texto, Field(max_length=100)]] = None
    imap_host: Optional[Host] = None
    imap_puerto: Optional[PuertoImap] = None
    smtp_host: Optional[Host] = None
    smtp_puerto: Optional[PuertoSmtp] = None
    usuario: Optional[Texto] = None
    password: Optional[Password] = None
    activo: Optional[bool] = None


class Asignaciones(BaseModel):
    model_config = ConfigDict(extra="forbid")

    usuario_ids: List[int] = Field(default_factory=list, max_length=500)
    rol_ids: List[int] = Field(default_factory=list, max_length=100)


class BuzonOut(BaseModel):
    id: int
    direccion: str
    nombre: str
    imap_host: str
    imap_puerto: int
    smtp_host: str
    smtp_puerto: int
    usuario: str
    carpeta_enviados: Optional[str]
    activo: bool
    ultimo_error: Optional[str]
    tiene_password: bool
    usuario_ids: List[int]
    rol_ids: List[int]


class PruebaOut(BaseModel):
    imap_ok: bool
    smtp_ok: bool
    carpeta_enviados: Optional[str]
    error: Optional[str]


def _out(db: Session, buzon: MailBuzon, asignadas: Optional[tuple[list[int], list[int]]] = None) -> BuzonOut:
    usuarios, roles = asignadas if asignadas is not None else servicio.asignaciones(db, buzon.id)
    return BuzonOut(
        id=buzon.id,
        direccion=buzon.direccion,
        nombre=buzon.nombre,
        imap_host=buzon.imap_host,
        imap_puerto=buzon.imap_puerto,
        smtp_host=buzon.smtp_host,
        smtp_puerto=buzon.smtp_puerto,
        usuario=buzon.usuario,
        carpeta_enviados=buzon.carpeta_enviados,
        activo=buzon.activo,
        ultimo_error=buzon.ultimo_error,
        tiene_password=bool(buzon.password_cifrada),
        usuario_ids=usuarios,
        rol_ids=roles,
    )


def _en_claro(datos: dict) -> dict:
    """The password as the service takes it: plain text, only for the encryption call."""
    if isinstance(datos.get("password"), SecretStr):
        datos["password"] = datos["password"].get_secret_value()
    return datos


def _buzon(db: Session, buzon_id: int) -> MailBuzon:
    buzon = db.get(MailBuzon, buzon_id)
    if buzon is None:
        raise HTTPException(status_code=404, detail="Buzón no encontrado")
    return buzon


@router.get("", response_model=List[BuzonOut])
def listar(db: Session = Depends(get_db)) -> List[BuzonOut]:
    buzones = db.query(MailBuzon).order_by(MailBuzon.direccion).all()
    asignadas = servicio.asignaciones_de(db, [b.id for b in buzones])
    return [_out(db, b, asignadas[b.id]) for b in buzones]


@router.post("", response_model=BuzonOut, status_code=201)
def crear(datos: BuzonAlta, db: Session = Depends(get_db), usuario: Usuario = Depends(get_current_user)) -> BuzonOut:
    try:
        buzon = servicio.crear(db, _en_claro(datos.model_dump()), usuario.id)
    except servicio.DireccionDuplicada:
        raise HTTPException(status_code=409, detail="Ya hay un buzón con esa dirección") from None
    except SecretosNoConfigurados:
        raise HTTPException(status_code=503, detail=SIN_CLAVES) from None
    return _out(db, buzon)


class BulkIn(BaseModel):
    """Rows pasted from the owner's Sheet (tab-separated) or a CSV's text, header first (S1)."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=500_000)


class BulkRowOut(BaseModel):
    """One row's outcome. Never the password."""

    line: int
    address: str
    name: str
    status: bulk_mailboxes.Status
    reason: Optional[bulk_mailboxes.Reason]


class BulkPreviewOut(BaseModel):
    rows: List[BulkRowOut]
    ready: int


class BulkCreateOut(BaseModel):
    rows: List[BulkRowOut]
    created: int


@router.post("/bulk/preview", response_model=BulkPreviewOut)
def bulk_preview(datos: BulkIn, db: Session = Depends(get_db)) -> BulkPreviewOut:
    """S1-S3: reads the rows by header and flags the ones that cannot be created (invalid email, existing address,
    repeated in the list, missing password, domain not in Mail Dominios). Stores nothing."""
    try:
        rows = bulk_mailboxes.check(db, datos.text)
    except bulk_mailboxes.InvalidSheet as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    return BulkPreviewOut(rows=[BulkRowOut(**r.public()) for r in rows], ready=sum(r.status == "ready" for r in rows))


@router.post("/bulk", response_model=BulkCreateOut)
def bulk_create(
    datos: BulkIn, db: Session = Depends(get_db), usuario: Usuario = Depends(get_current_user)
) -> BulkCreateOut:
    """S2, S4, S5: creates every row the preview lets through, each on its own and unassigned, with the servers of
    its domain and the password encrypted; reports each row created or skipped with its reason. No login test."""
    try:
        rows = bulk_mailboxes.create(db, datos.text, usuario.id)
    except bulk_mailboxes.InvalidSheet as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    except SecretosNoConfigurados:
        raise HTTPException(status_code=503, detail=SIN_CLAVES) from None
    return BulkCreateOut(
        rows=[BulkRowOut(**r.public()) for r in rows], created=sum(r.status == "created" for r in rows)
    )


@router.put("/{buzon_id}", response_model=BuzonOut)
def editar(
    buzon_id: int,
    cambios: BuzonEdicion,
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(get_current_user),
) -> BuzonOut:
    buzon = _buzon(db, buzon_id)
    try:
        buzon = servicio.editar(db, buzon, _en_claro(cambios.model_dump(exclude_none=True)), usuario.id)
    except servicio.FaltaPassword:
        raise HTTPException(
            status_code=422, detail="Si cambiás host, puerto o usuario, volvé a cargar la contraseña"
        ) from None
    except servicio.DireccionDuplicada:
        raise HTTPException(status_code=409, detail="Ya hay un buzón con esa dirección") from None
    except SecretosNoConfigurados:
        raise HTTPException(status_code=503, detail=SIN_CLAVES) from None
    return _out(db, buzon)


@router.put("/{buzon_id}/asignaciones", response_model=BuzonOut)
def asignar(
    buzon_id: int,
    datos: Asignaciones,
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(get_current_user),
) -> BuzonOut:
    buzon = _buzon(db, buzon_id)
    try:
        servicio.asignar(db, buzon, datos.usuario_ids, datos.rol_ids, usuario.id)
    except servicio.AsignacionInvalida:
        raise HTTPException(status_code=422, detail="Algún usuario o rol no existe") from None
    except servicio.AsignacionConcurrente:
        raise HTTPException(status_code=409, detail="Otro cambio de asignaciones se guardó a la vez: recargá") from None
    return _out(db, buzon)


@router.post("/{buzon_id}/probar", response_model=PruebaOut)
def probar(buzon_id: int, db: Session = Depends(get_db)) -> PruebaOut:
    buzon = _buzon(db, buzon_id)
    try:
        return PruebaOut(**servicio.probar(db, buzon))
    except SecretosNoConfigurados:
        raise HTTPException(status_code=503, detail=SIN_CLAVES) from None
    except SecretoIlegible:
        raise HTTPException(
            status_code=409, detail="La contraseña guardada no se puede leer: volvé a cargarla"
        ) from None
