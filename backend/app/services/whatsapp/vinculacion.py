"""Link a line's phone from Pricing with WAHA's QR (owner 28/12; plan in handoffs/capturas-whatsapp-qr-editar-contactos).

Who: a shared line (no `sm_id`), whoever reads WhatsApp; a seller's line, its owner or `whatsapp.config`. Never the
WAHA test session nor an inactive line, and never a line without its number: the scanned one could not be checked.

One user at a time per line (`vinculando_usuario_id` / `vinculando_desde`, claimed with one conditional UPDATE). The
session is read before every action, which depends only on it: connected or starting, nothing is touched; stopped, it
is started; failed, restarted. The phone is logged out in ONE case: Pricing showed a QR in the last `VIGENCIA`
(`vinculando_qr_at`, the last one shown) and the number now connected is not the line's. Past that, a phone connected
came from somewhere else: nobody is audited for it and it is never logged out from here.

The QR goes only in the answer to who asked for it: never stored, logged, audited, cached nor sent through the live
events. No database connection is held while WAHA answers."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, List, Optional

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import release_connection
from app.models.auditoria import Auditoria, TipoAccion, de_entidad
from app.models.usuario import Usuario
from app.models.whatsapp import WhatsappPhone
from app.services.whatsapp.numero import mismo_numero, viva
from app.services.whatsapp.waha_client import SesionWaha, WahaError
from app.services.whatsapp.waha_vinculador import WahaVinculador
from app.services.whatsapp_bandeja import SESION_PRUEBA
from app.services.whatsapp_lineas import LineaError

P = WhatsappPhone
TURNO = timedelta(minutes=2)  # since the last step: an attempt whose user left stops holding the line
VIGENCIA = timedelta(minutes=5)  # a phone connected this long after the attempt's last QR or step came from it
TIMEOUT_ESTADO = 5.0
TOTAL_ESTADO = 15.0

CONECTADA, INICIANDO, DESVINCULADA = "conectada", "iniciando", "desvinculada"
OTRO_NUMERO, PASSKEY, SIN_DATO = "otro_numero", "passkey", "sin_dato"
FALTA_NUMERO = "falta_numero"  # connected, and nothing is stored nor sent until its number is loaded
_ESTADOS = {
    "STARTING": INICIANDO,
    "SCAN_QR_CODE": DESVINCULADA,
    "STOPPED": DESVINCULADA,
    "FAILED": DESVINCULADA,
    "PASSKEY_REQUIRED": PASSKEY,
    "PASSKEY_CONFIRMATION_REQUIRED": PASSKEY,
}
_TERMINADO = "Este intento ya terminó: empezá de nuevo"


@dataclass
class LineaVinculable:
    phone_id: int
    linea: str
    compartida: bool
    aviso: bool  # shared or the user's own: the inbox tells him (whoever configures may link others without a notice)
    ultimos4: Optional[str]
    estado: str
    puede: bool  # linking can start now


@dataclass
class Paso:
    """`paso`: conectada | iniciando | qr | vinculada | otro_numero | passkey | vencido."""

    paso: str
    linea: str
    ultimos4: Optional[str]
    qr: Optional[str] = field(default=None, repr=False)
    escaneado4: Optional[str] = None


def _ahora() -> datetime:
    return datetime.now(UTC)


def _cliente(timeout: float = 30.0) -> Any:
    return WahaVinculador(settings.WAHA_URL, settings.WAHA_API_KEY, timeout=timeout)


def _sesion_libre(db: Session, phone: WhatsappPhone) -> str:
    """The line's WAHA session, with the line reloaded and the connection back in the pool: called right before each
    WAHA request, which may take up to 30 s."""
    db.refresh(phone)
    release_connection(db)
    return phone.session


def _utc(momento: datetime) -> datetime:
    return momento.replace(tzinfo=UTC) if momento.tzinfo is None else momento


def _vigente(momento: Optional[datetime]) -> bool:
    return momento is not None and _utc(momento) >= _ahora() - VIGENCIA


def _autor(phone: WhatsappPhone, ultimo: Optional[int]) -> Optional[int]:
    """Who linked a phone found connected now: who was shown the last QR while it is recent, else `ultimo`."""
    return phone.vinculando_qr_usuario_id if _vigente(phone.vinculando_qr_at) else ultimo


def _permitida(phone: WhatsappPhone, usuario: Usuario, ve: bool, es_config: bool) -> bool:
    if es_config:
        return True
    return ve and (phone.sm_id is None or phone.owner_usuario_id == usuario.id)


def _estado(phone: WhatsappPhone, sesion: SesionWaha) -> str:
    if sesion.estado == "WORKING":
        if sesion.numero is None:  # WAHA does not say which number yet
            return INICIANDO
        if phone.numero is None:
            return CONECTADA if viva(phone, _ahora()) else FALTA_NUMERO
        return CONECTADA if mismo_numero(sesion.numero, phone.numero) else OTRO_NUMERO
    return _ESTADOS.get(sesion.estado or "", SIN_DATO)


def _auditar(db: Session, usuario_id: int, phone: WhatsappPhone, resultado: str, escaneado: Optional[str]) -> None:
    db.add(
        Auditoria(
            **de_entidad(TipoAccion.WHATSAPP_LINEA_VINCULADA, phone.id),
            usuario_id=usuario_id,
            tipo_accion=TipoAccion.WHATSAPP_LINEA_VINCULADA,
            valores_anteriores=None,
            valores_nuevos={"resultado": resultado, "linea": phone.label, "ultimos4": (escaneado or "")[-4:] or None},
        )
    )


def _terminar(
    db: Session, phone: WhatsappPhone, usuario_id: int, autor: Optional[int], conectado: Optional[str]
) -> None:
    """The line's own phone is connected: close the attempt of `usuario_id` and audit it to `autor` (whose attempt
    connected it when no QR was shown; None: nobody's), once however many requests saw it."""
    con_qr = _vigente(phone.vinculando_qr_at)
    autor = _autor(phone, autor)
    filas = db.execute(
        update(P)
        .where(P.id == phone.id, P.vinculando_usuario_id == usuario_id)
        .values(vinculando_usuario_id=None, vinculando_desde=None, vinculando_qr_at=None, vinculando_qr_usuario_id=None)
        .execution_options(synchronize_session=False)
    ).rowcount
    if filas and autor is not None:
        _auditar(db, autor, phone, "vinculada" if con_qr else "reconectada", conectado)
    db.commit()
    db.refresh(phone)


def lineas(db: Session, usuario: Usuario, ve: bool, es_config: bool) -> List[LineaVinculable]:
    """The active lines this user may link, with their state now: one WAHA GET per line, none after the first one WAHA
    does not answer or past `TOTAL_ESTADO`."""
    phones = [
        p
        for p in db.scalars(select(P).where(P.active.is_(True), func.lower(P.session) != SESION_PRUEBA).order_by(P.id))
        if _permitida(p, usuario, ve, es_config)
    ]
    if not phones or not settings.WAHA_URL or not settings.WAHA_API_KEY:
        return []
    release_connection(db)
    sesiones: dict[int, SesionWaha] = {}
    waha, limite = _cliente(TIMEOUT_ESTADO), time.monotonic() + TOTAL_ESTADO
    try:
        for p in phones:
            if time.monotonic() >= limite:
                break
            try:
                sesiones[p.id] = waha.session_info(p.session)
            except WahaError as error:
                if error.status is None:
                    break
    finally:
        waha.close()
    salida = []
    for p in phones:
        sesion = sesiones.get(p.id, SesionWaha(None, None))
        estado = _estado(p, sesion)
        if estado == CONECTADA and p.vinculando_usuario_id and _utc(p.vinculando_desde) < _ahora() - TURNO:
            # Linked, and its user closed Pricing meanwhile; long after his attempt, by somebody else.
            ultimo = p.vinculando_usuario_id if _vigente(p.vinculando_desde) else None
            _terminar(db, p, p.vinculando_usuario_id, ultimo, sesion.numero)
        if sesion.estado in ("STOPPED", "FAILED") and p.vinculando_qr_at is not None:
            _borrar_marca(db, p)
        compartida = p.sm_id is None
        salida.append(
            LineaVinculable(
                phone_id=p.id,
                linea=p.label,
                compartida=compartida,
                aviso=ve and (compartida or p.owner_usuario_id == usuario.id),
                ultimos4=p.numero[-4:] if p.numero else None,
                estado=estado,
                puede=p.numero is not None
                and (estado == DESVINCULADA or (estado == OTRO_NUMERO and _vigente(p.vinculando_qr_at))),
            )
        )
    return salida


def _linea(db: Session, usuario: Usuario, phone_id: int, ve: bool, es_config: bool) -> WhatsappPhone:
    phone = db.get(P, phone_id)
    if phone is None or phone.session.lower() == SESION_PRUEBA or not _permitida(phone, usuario, ve, es_config):
        raise LineaError("Línea no encontrada", status=404)
    if not phone.active:
        raise LineaError("La línea está inactiva: activala antes de vincular el celular", status=409)
    if phone.numero is None:
        raise LineaError(
            "Falta el número de esta línea: lo carga quien configura WhatsApp", status=409, codigo="falta_numero"
        )
    if not settings.WAHA_URL or not settings.WAHA_API_KEY:
        raise LineaError("WAHA no está configurado en este servidor", status=503)
    return phone


def _tomar_turno(db: Session, phone: WhatsappPhone, usuario: Usuario) -> None:
    ahora = _ahora()
    filas = db.execute(
        update(P)
        .where(
            P.id == phone.id,
            or_(
                P.vinculando_usuario_id.is_(None),
                P.vinculando_usuario_id == usuario.id,
                P.vinculando_desde < ahora - TURNO,
            ),
        )
        .values(vinculando_usuario_id=usuario.id, vinculando_desde=ahora)
        .execution_options(synchronize_session=False)
    ).rowcount
    db.commit()
    db.refresh(phone)
    if not filas:
        otro = db.get(Usuario, phone.vinculando_usuario_id) if phone.vinculando_usuario_id else None
        quien = (otro.nombre or otro.username) if otro else "Otra persona"
        raise LineaError(f"{quien} está vinculando esta línea ahora. Probá en unos minutos.", status=409)


def _soltar(db: Session, phone: WhatsappPhone, usuario: Usuario) -> None:
    """Free the turn. An attempt that showed a QR leaves its mark: a wrong phone may still be scanned with it."""
    sin_marca = phone.vinculando_qr_at is None
    db.execute(
        update(P)
        .where(P.id == phone.id, P.vinculando_usuario_id == usuario.id)
        .values(
            vinculando_usuario_id=None if sin_marca else usuario.id,
            vinculando_desde=None if sin_marca else _ahora() - TURNO - timedelta(seconds=1),
        )
        .execution_options(synchronize_session=False)
    )
    db.commit()


def _borrar_marca(db: Session, phone: WhatsappPhone) -> None:
    """The session stopped or failed with nobody connected: whatever connects from now on was not scanned with the QR
    shown before. Only that mark: one written meanwhile, by a new QR, stays."""
    db.execute(
        update(P)
        .where(P.id == phone.id, P.vinculando_qr_at == phone.vinculando_qr_at)
        .values(vinculando_qr_at=None, vinculando_qr_usuario_id=None)
        .execution_options(synchronize_session=False)
    )
    db.commit()
    db.refresh(phone)


def _desvincular_ajeno(db: Session, waha: Any, phone: WhatsappPhone, usuario: Usuario, conectado: str) -> None:
    """Log out the wrong phone scanned with the last QR, audited to who was shown it. The mark is taken first, so one
    request does it; it is put back when WAHA fails (also when the window was closed meanwhile), and the next step or
    the next user tries again."""
    marca, autor, numero = phone.vinculando_qr_at, _autor(phone, usuario.id), phone.numero
    tomada = db.execute(
        update(P)
        .where(P.id == phone.id, P.vinculando_usuario_id == usuario.id, P.vinculando_qr_at.is_not(None))
        .values(vinculando_qr_at=None, vinculando_qr_usuario_id=None)
        .execution_options(synchronize_session=False)
    ).rowcount
    db.commit()
    if not tomada:
        return
    try:
        waha.logout(_sesion_libre(db, phone))
    except WahaError:
        db.execute(
            update(P)
            .where(P.id == phone.id, P.numero == numero, P.vinculando_qr_at.is_(None))
            .values(vinculando_qr_at=marca, vinculando_qr_usuario_id=autor)
        )
        db.commit()
        raise
    _auditar(db, autor or usuario.id, phone, "otro_numero", conectado)
    db.execute(
        update(P)
        .where(P.id == phone.id, P.vinculando_usuario_id == usuario.id)
        .values(vinculando_usuario_id=None, vinculando_desde=None)
    )
    db.commit()


def _paso(phone: WhatsappPhone, paso: str, **extra: Any) -> Paso:
    return Paso(paso=paso, linea=phone.label, ultimos4=(phone.numero or "")[-4:] or None, **extra)


def _marcar_qr(db: Session, phone: WhatsappPhone, usuario: Usuario, numero: str) -> None:
    """Record that this attempt shows a QR now. Without its row (the attempt was closed, or the line's number is no
    longer the `numero` it started with) there is no QR to show: 409 `sin_turno`."""
    filas = db.execute(
        update(P)
        .where(P.id == phone.id, P.vinculando_usuario_id == usuario.id, P.numero == numero)
        .values(vinculando_qr_at=_ahora(), vinculando_qr_usuario_id=usuario.id)
        .execution_options(synchronize_session=False)
    ).rowcount
    db.commit()
    if not filas:
        raise LineaError(_TERMINADO, status=409, codigo="sin_turno")


def _avanzar(
    db: Session, waha: Any, phone: WhatsappPhone, usuario: Usuario, autor: Optional[int], inicio: bool
) -> Paso:
    """One step from the session's state, read now. `inicio`: the user asked to link, so a stopped or failed session is
    started; otherwise the QR expired and nothing starts by itself. `autor`: whose attempt a phone found connected
    without a QR belongs to."""
    numero = phone.numero  # read before WAHA answers: the row is reloaded after each answer
    sesion = waha.session_info(_sesion_libre(db, phone))
    if sesion.estado == "WORKING":
        if sesion.numero is None:  # connected a moment ago: WAHA does not say which number yet
            return _paso(phone, INICIANDO)
        if mismo_numero(sesion.numero, phone.numero):
            _terminar(db, phone, usuario.id, autor, sesion.numero)
            return _paso(phone, "vinculada")
        if not _vigente(phone.vinculando_qr_at):  # linked before, or from elsewhere: never logged out from here
            _soltar(db, phone, usuario)
            raise LineaError(
                "Esta línea tiene conectado un celular con otro número, que no se vinculó desde acá. "
                "Avisale a quien configura WhatsApp.",
                status=409,
                codigo="otro_numero_externo",
            )
        _desvincular_ajeno(db, waha, phone, usuario, sesion.numero)
        return _paso(phone, OTRO_NUMERO, escaneado4=sesion.numero[-4:])
    if sesion.estado == "SCAN_QR_CODE":
        # Marked before and after: a QR somebody may scan always has its attempt recorded, until its last second.
        _marcar_qr(db, phone, usuario, numero)
        try:
            imagen = waha.qr(_sesion_libre(db, phone))
        except WahaError as error:
            if error.status is None:
                raise
            return _paso(phone, INICIANDO)  # the session moved on between the two reads
        _marcar_qr(db, phone, usuario, numero)
        return _paso(phone, "qr", qr=imagen)
    if sesion.estado in ("STOPPED", "FAILED"):
        _borrar_marca(db, phone)
        if not inicio:
            _soltar(db, phone, usuario)
            return _paso(phone, "vencido")
        (waha.start if sesion.estado == "STOPPED" else waha.restart)(_sesion_libre(db, phone))
        return _paso(phone, INICIANDO)
    if _ESTADOS.get(sesion.estado or "") == PASSKEY:
        return _paso(phone, PASSKEY)
    return _paso(phone, INICIANDO)


def _con_waha(db: Session, phone: WhatsappPhone, usuario: Usuario, autor: Optional[int], inicio: bool) -> Paso:
    waha = _cliente()
    try:
        return _avanzar(db, waha, phone, usuario, autor, inicio)
    except WahaError as error:
        raise LineaError("WhatsApp no respondió; probá de nuevo", status=504 if error.status is None else 502) from None
    finally:
        waha.close()


def iniciar(db: Session, usuario: Usuario, phone_id: int, *, ve: bool, es_config: bool) -> Paso:
    """Take the turn on the line and give the first step."""
    phone = _linea(db, usuario, phone_id, ve, es_config)
    # A phone found connected by this first step was linked by the attempt before it, if any.
    autor = phone.vinculando_usuario_id if _vigente(phone.vinculando_desde) else None
    _tomar_turno(db, phone, usuario)
    return _con_waha(db, phone, usuario, autor, inicio=True)


def paso(db: Session, usuario: Usuario, phone_id: int, *, ve: bool, es_config: bool) -> Paso:
    """The attempt's next step; 409 `sin_turno` when the line is not (or no longer) this user's to link."""
    phone = _linea(db, usuario, phone_id, ve, es_config)
    if phone.vinculando_usuario_id != usuario.id:
        raise LineaError(_TERMINADO, status=409, codigo="sin_turno")
    _tomar_turno(db, phone, usuario)  # still here: the turn is kept
    return _con_waha(db, phone, usuario, usuario.id, inicio=False)


def cancelar(db: Session, usuario: Usuario, phone_id: int, *, ve: bool, es_config: bool) -> None:
    """The user closed the window. A phone scanned in the meantime is settled first (linked, or logged out when it is
    another one), then the turn is freed."""
    phone = _linea(db, usuario, phone_id, ve, es_config)
    if phone.vinculando_usuario_id != usuario.id:
        return
    waha = _cliente()
    try:
        sesion = waha.session_info(_sesion_libre(db, phone))
        if sesion.estado == "WORKING" and sesion.numero is not None:
            if mismo_numero(sesion.numero, phone.numero):
                _terminar(db, phone, usuario.id, usuario.id, sesion.numero)
            elif _vigente(phone.vinculando_qr_at):
                _desvincular_ajeno(db, waha, phone, usuario, sesion.numero)
    except WahaError:
        pass  # the mark stays: the notice offers to link again and that settles it
    finally:
        waha.close()
    db.refresh(phone)
    if phone.vinculando_usuario_id == usuario.id:
        _soltar(db, phone, usuario)
