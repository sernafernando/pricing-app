"""Hand a chat off to the seller's own WhatsApp (W4; handoffs/whatsapp-vendedores-plan.md §2-§3).

Owner L1: "Por default debería responder con el número al cuál le llegó el mensaje, y si aprieta un botón le avise al
cliente y le hable con su whatsapp." The seller's number hangs off his legajo (`rrhh_empleados.whatsapp`, linked by
`usuario_id`): a user hands off only to his own number, never one typed in.

The text goes out from the line that received the chat through W1's send (`envios.enviar_texto`): the same rules,
`client_id` idempotency, WORKING check, envío row and audit. The `whatsapp_derivaciones` row is written only once the
text was sent, in the same transaction; a replay never adds another."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models.auditoria import Auditoria, TipoAccion, de_entidad
from app.models.rrhh_empleado import EstadoEmpleado, RRHHEmpleado
from app.models.tb_customer import TBCustomer
from app.models.usuario import Usuario
from app.models.whatsapp import WhatsappChat, WhatsappDerivacion, WhatsappEnvio, WhatsappPhone
from app.services import cliente_contacto
from app.services.cliente_contacto import ContactoError
from app.services.whatsapp import envios
from app.services.whatsapp_accesos import Lector, es_familiar

# Owner to confirm the wording (plan §2, open question 2).
TEXTO = (
    "Hola{cliente}, soy {vendedor} de Gauss. Sigo tu consulta desde mi WhatsApp: https://wa.me/{numero}. "
    "Si preferís, escribime ahí."
)
SIN_WHATSAPP = "Cargá tu WhatsApp en tu legajo"
ES_FAMILIAR = "Es un chat familiar"


class SinWhatsappLegajo(ContactoError):
    """The user has no WhatsApp in his legajo: there is nowhere to hand the customer off to."""

    def __init__(self) -> None:
        super().__init__(SIN_WHATSAPP, status=422)


def normalizar_whatsapp(crudo: Optional[str]) -> Optional[str]:
    """A WhatsApp number as digits with the country code (Argentina: 549 + area code + number), or None when it is not
    one. Accepts +54 9 11..., 54 11... (adds the mobile 9), 011... / 11... (national, 10 digits after the trunk 0),
    00 as the international prefix, and other countries written with + (8 to 15 digits). The old local "15" after the
    area code is refused: it cannot be told apart reliably."""
    if not crudo or not crudo.strip():
        return None
    texto = crudo.strip()
    internacional = texto.startswith("+")
    digitos = re.sub(r"\D", "", texto)
    if digitos.startswith("00"):
        digitos, internacional = digitos[2:], True
    if internacional or (digitos.startswith("54") and len(digitos) in (12, 13)):
        if digitos.startswith("549") and len(digitos) == 13:
            return digitos
        if digitos.startswith("54") and len(digitos) == 12:
            return "549" + digitos[2:]
        if digitos.startswith("54"):
            return None
        return digitos if 8 <= len(digitos) <= 15 else None
    if digitos.startswith("0"):
        digitos = digitos[1:]
    return "549" + digitos if len(digitos) == 10 else None


@dataclass(frozen=True)
class Destino:
    empleado_id: int
    vendedor: str  # the name the customer reads
    numero: str


def destino(db: Session, usuario_id: int) -> Optional[Destino]:
    """The user's own WhatsApp from his active legajo; None without one or without a valid number. A legajo given
    baja or deactivated frees its number (plan §3), which another legajo may hold now: it hands off to nobody."""
    emp = (
        db.query(RRHHEmpleado)
        .filter(
            RRHHEmpleado.usuario_id == usuario_id,
            RRHHEmpleado.activo.is_(True),
            RRHHEmpleado.estado != EstadoEmpleado.BAJA.value,
        )
        .first()
    )
    numero = normalizar_whatsapp(emp.whatsapp) if emp is not None else None
    if numero is None:
        return None
    return Destino(emp.id, f"{emp.nombre} {emp.apellido}".strip(), numero)


def _nombre_cliente(db: Session, chat: WhatsappChat) -> Optional[str]:
    """The linked customer's name, else the chat's WhatsApp contact name, else None."""
    if chat.cust_id is not None:
        nombre = (
            db.query(TBCustomer.cust_name)
            .filter(TBCustomer.comp_id == cliente_contacto.COMP_ID, TBCustomer.cust_id == chat.cust_id)
            .scalar()
        )
        if cliente_contacto.texto(nombre):
            return cliente_contacto.texto(nombre)
    return cliente_contacto.texto(chat.contact_name)


class EsFamiliar(ContactoError):
    """A familiar chat (family, not a customer): never handed off, not even by its line's owner."""

    def __init__(self) -> None:
        super().__init__(ES_FAMILIAR, status=409)


def _preparar(db: Session, usuario: Any, lector: Lector, chat_id: int) -> tuple[WhatsappChat, Destino, str]:
    """W1's chat and line checks (404/403/409), a familiar chat (409), then the legajo's number (422), then the text."""
    chat, _ = envios._chat_y_linea(db, usuario, lector, chat_id)
    if es_familiar(db, chat.phone_id, chat.peer_phone):
        raise EsFamiliar()
    a = destino(db, usuario.id)
    if a is None:
        raise SinWhatsappLegajo()
    nombre = _nombre_cliente(db, chat)
    texto = TEXTO.format(cliente=f" {nombre}" if nombre else "", vendedor=a.vendedor, numero=a.numero)
    return chat, a, texto


def vista_previa(db: Session, usuario: Any, lector: Lector, chat_id: int) -> str:
    """The exact text a hand-off would send now. Never calls WAHA."""
    return _preparar(db, usuario, lector, chat_id)[2]


@dataclass(frozen=True)
class Derivacion:
    usuario_id: int
    vendedor: str
    fecha: datetime
    incierta: bool = False  # its text may not have gone out (the send is `incierto`)


def _derivacion(db: Session, *condiciones) -> Optional[Derivacion]:
    D = WhatsappDerivacion
    fila = (
        db.query(D.usuario_id, Usuario.nombre, Usuario.username, D.created_at, WhatsappEnvio.estado)
        .join(Usuario, Usuario.id == D.usuario_id)
        .join(WhatsappEnvio, WhatsappEnvio.id == D.envio_id)
        .filter(*condiciones)
        .order_by(D.created_at.desc(), D.id.desc())
        .first()
    )
    if fila is None:
        return None
    usuario_id, nombre, username, fecha, estado = fila
    return Derivacion(usuario_id, nombre or username or f"Usuario {usuario_id}", fecha, estado != "enviado")


def ultima(db: Session, chat_id: int) -> Optional[Derivacion]:
    """The chat's latest hand-off: to whom (the user's Pricing name) and when."""
    return _derivacion(db, WhatsappDerivacion.chat_id == chat_id)


def motivo_sin_derivar(
    db: Session, usuario: Any, puede_responder: bool, motivo_linea: Optional[str], familiar: bool = False
) -> Optional[str]:
    """Why the user may not hand this chat off (None = he may): the line's own W1 reason, a familiar chat, else no
    WhatsApp in his legajo. Database only: never calls WAHA."""
    if motivo_linea:
        return motivo_linea
    if familiar:
        return ES_FAMILIAR
    if not puede_responder:
        return "No tenés permiso para responder por WhatsApp"
    return None if destino(db, usuario.id) is not None else SIN_WHATSAPP


@dataclass(frozen=True)
class Resultado:
    envio: envios.Resultado
    derivacion: Optional[Derivacion]


def derivar(
    db: Session,
    usuario: Any,
    lector: Lector,
    chat_id: int,
    client_id: str,
    *,
    confirmar_cliente_ajeno: bool = False,
    sender: Optional[envios.Sender] = None,
) -> Resultado:
    """Send the hand-off text from the chat's own line (W1's send) and record the hand-off once it went out."""
    chat, a, texto = _preparar(db, usuario, lector, chat_id)
    # Another seller's customer taken with the confirm (owner L3): whose, on the hand-off's audit row.
    ajeno = envios.cliente_de_otro_vendedor(db, usuario.sm_id, chat.cust_id, db.get(WhatsappPhone, chat.phone_id))

    def registrar(envio: WhatsappEnvio) -> None:
        db.add(
            WhatsappDerivacion(
                chat_id=chat.id,
                usuario_id=usuario.id,
                empleado_id=a.empleado_id,
                numero_destino=a.numero,
                phone_destino_id=None,  # W6: the seller's number as one of our lines
                envio_id=envio.id,
            )
        )
        db.add(
            Auditoria(
                **de_entidad(TipoAccion.WHATSAPP_CHAT_DERIVADO, chat.id),
                usuario_id=usuario.id,
                tipo_accion=TipoAccion.WHATSAPP_CHAT_DERIVADO,
                valores_anteriores=None,
                valores_nuevos={
                    "envio_id": envio.id,
                    "empleado_id": a.empleado_id,
                    "numero_destino": a.numero,
                    "cliente_ajeno": ajeno,  # the other seller's name, or None: the customer was the user's or nobody's
                },
            )
        )

    try:
        r = envios.enviar_texto(
            db,
            usuario,
            lector,
            chat_id,
            texto,
            client_id,
            sender=sender,
            confirmar_cliente_ajeno=confirmar_cliente_ajeno,
            al_enviar=registrar,
        )
    except envios.EnvioIncierto:
        # It may have gone out: record the hand-off now (once per send), so the chat is the user's and the detail
        # shows it, uncertain, instead of a reopened composer sending the customer a second text.
        envio = db.query(WhatsappEnvio).filter(WhatsappEnvio.client_id == client_id).first()
        sin_registrar = envio is not None and (
            db.query(WhatsappDerivacion.id).filter(WhatsappDerivacion.envio_id == envio.id).first() is None
        )
        if sin_registrar and envio.estado == "incierto" and envio.usuario_id == usuario.id:
            registrar(envio)
            db.commit()
        raise
    return Resultado(r, _derivacion(db, WhatsappDerivacion.envio_id == r.envio_id))
