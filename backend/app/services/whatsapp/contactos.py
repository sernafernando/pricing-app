"""Share a contact from the inbox (owner 28/12): the contacts of the phone of the chat's line, and sending one or several
as contact cards.

They are asked to WAHA each time and never stored. Only who may answer the chat gets them (`envios`' own check), and
only while the phone connected is the line's: another phone's contacts are somebody else's. A familiar number of the
line is left out for everybody but its owner. What is sent is looked up again by its number, so a name or a number that
is not in that phone never goes out. Neither the audit nor a log carries a name or a phone."""

from __future__ import annotations

from typing import Any, Optional, Sequence

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import release_connection
from app.models.whatsapp import WhatsappPhone
from app.services.cliente_contacto import ContactoError
from app.services.whatsapp import envios
from app.services.whatsapp.messages import PHONE_SUFFIXES
from app.services.whatsapp.waha_client import WahaClient, WahaError
from app.services.whatsapp_accesos import Lector, familiares_ocultos

_SIN_LEER = {
    "otro_numero": "El celular conectado a esta línea tiene otro número: no se leyeron sus contactos",
    "falta_numero": "No se leyeron los contactos: falta el número de esta línea. Escribilo en Vincular celular, en el aviso de la Bandeja o en Estado de WhatsApp",
    "sin_conectado": "WhatsApp todavía no confirmó qué celular está conectado: probá de nuevo para ver sus contactos",
    "desconectada": "La línea está desconectada: no se pueden leer sus contactos",
}
_ESPERA = 15.0  # seconds per WAHA call: a user is waiting
_NO_CONTESTA = "No se pudieron leer los contactos del celular; probá de nuevo"


def _leer(linea: WhatsappPhone, ocultos: set[str], buscados: Optional[Sequence[str]] = None) -> dict[str, str]:
    """Phone (digits) -> name of the line's contacts, by name: the one saved in the phone, else the contact's own
    WhatsApp profile name. Left out: one with no name, and one WhatsApp knows only by its LID (no phone to share).
    `buscados`: only these phones matter, so the LID map is not read when none of them needs it."""
    if not settings.WAHA_URL or not settings.WAHA_API_KEY:
        raise ContactoError("WhatsApp no está configurado en este servidor", status=503)
    agenda: dict[str, str] = {}

    def sumar(telefono: Optional[str], nombre: str) -> None:
        if telefono and telefono not in ocultos:
            agenda.setdefault(telefono, " ".join(nombre.split()))

    waha = WahaClient(settings.WAHA_URL, settings.WAHA_API_KEY, transport=envios._transporte(), timeout=_ESPERA)
    try:
        envios.comprobar_linea(waha, linea)
        nombres = waha.contacts(linea.session)
        # The same person may come by phone and by LID: the phone first, it is the one with the saved name.
        for contacto_id, nombre in nombres.items():
            if contacto_id.endswith(PHONE_SUFFIXES):
                sumar(contacto_id.split("@")[0], nombre)
        por_lid = {i: nombre for i, nombre in nombres.items() if i.endswith("@lid")}
        if por_lid and (buscados is None or any(t not in agenda for t in buscados)):
            lids = waha.lids(linea.session)
            for contacto_id, nombre in por_lid.items():
                sumar(lids.get(contacto_id), nombre)
    except envios.LineaNoLista as error:
        raise ContactoError(_SIN_LEER.get(error.codigo, _NO_CONTESTA), status=error.status) from error
    except WahaError as error:
        raise ContactoError(_NO_CONTESTA, status=504 if error.kind in envios._TIMEOUTS else 502) from error
    finally:
        waha.close()
    return dict(sorted(agenda.items(), key=lambda x: x[1].casefold()))


_SIN_AGENDA = "Cubrís solo a este cliente: los contactos del celular de esta línea no se comparten"


def _linea(db: Session, usuario: Any, lector: Lector, chat_id: int) -> WhatsappPhone:
    """The line whose contacts this user picks from: the one the chat is answered by. 403 with a loan of one customer
    answered from the lent line: that phone's contacts are the seller's other customers."""
    _, received, way = envios.chat_and_route(db, usuario, lector, chat_id)
    if way.loan is not None and way.loan.cust_id is not None and way.phone.id == received.id:
        raise ContactoError(_SIN_AGENDA, status=403)
    return way.phone


def listar(db: Session, usuario: Any, lector: Lector, chat_id: int) -> tuple[str, dict[str, str]]:
    """The line's label and its contacts, for the user to choose from. `ContactoError`: 404/403/409 as a send, or
    502/504 when WhatsApp does not answer."""
    phone = _linea(db, usuario, lector, chat_id)
    ocultos, linea, etiqueta = familiares_ocultos(db, phone, usuario.id), envios.copia_de_linea(phone), phone.label
    release_connection(db)  # no pooled connection held while WAHA answers
    return etiqueta, _leer(linea, ocultos)


def enviar(
    db: Session,
    usuario: Any,
    lector: Lector,
    chat_id: int,
    telefonos: Sequence[str],
    client_id: str,
    *,
    cita_id: Optional[int] = None,
    confirmar_cliente_ajeno: bool = False,
) -> envios.Resultado:
    """Send the contacts with those phones, in that order, as one message (`envios.enviar_texto`: its rules, replay and
    refusals). 422: one of them is not among the line's contacts this user sees; nothing is sent."""
    phone = _linea(db, usuario, lector, chat_id)
    ocultos = familiares_ocultos(db, phone, usuario.id)
    elegidos = tuple(dict.fromkeys(telefonos))

    def buscar(linea: WhatsappPhone) -> list[tuple[str, str]]:
        agenda = _leer(linea, ocultos, elegidos)
        if any(t not in agenda for t in elegidos):
            raise ContactoError("Un contacto elegido ya no está en el celular de esta línea: no se envió nada", 422)
        return [(agenda[t], t) for t in elegidos]

    return envios.enviar_texto(
        db,
        usuario,
        lector,
        chat_id,
        "",
        client_id,
        cita_id=cita_id,
        confirmar_cliente_ajeno=confirmar_cliente_ajeno,
        tarjetas=envios.Tarjetas(elegidos, buscar),
    )
