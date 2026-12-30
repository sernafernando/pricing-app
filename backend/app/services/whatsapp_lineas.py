"""WhatsApp lines and their familiar numbers (handoffs/whatsapp-familiar-plan.md F3; owner L10, L12).

- `whatsapp.config` lists and creates lines (a new line is ALWAYS inactive, so nothing is ingested before its familiar
  numbers are loaded), sets their label and owner (`owner_usuario_id`) and activates them. Activating only flips
  `active`: the poller and the webhook already ingest active lines only. Activating a line without any familiar number
  asks for an explicit confirmation.
- The line's owner or `whatsapp.config` pre-loads familiar numbers (also while the line is inactive). Config sees them
  masked to their last 4 digits; only the owner sees them whole; the owner or config removes one.
- The owner marks or unmarks one of his chats as familiar (its number on that line).
- A mark is bound to the owner who made or received it (`duenio_usuario_id`, orchestrator's rule: "familiar marks are
  bound to the owner who made/received them; when a line's owner changes, existing familiar chats stay hidden from
  EVERYONE (new owner included) until the new owner re-marks/unmarks; config can never read them"). A new owner adopts
  or releases each inherited mark, unless he appointed himself (409 `duenio_autoasignado`): otherwise a config user
  could appoint himself, adopt and read.
- A number whose chat on the line is linked to a customer is never pre-loaded (`vinculados`).

Every write is audited with the line, the user, how many numbers and the ids of the chats they hid: never a number
or a name."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, List, Optional

from sqlalchemy import func, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from app.models.auditoria import Auditoria, TipoAccion, de_entidad
from app.models.usuario import Usuario
from app.models.whatsapp import WhatsappChat, WhatsappFamiliar, WhatsappNumeroInterno, WhatsappPhone
from app.services import whatsapp_internos
from app.services.cliente_contacto import ContactoError
from app.services.whatsapp_accesos import Lector, visible
from app.services.whatsapp.numero import mismo_numero
from app.services.whatsapp_bandeja import SESION_PRUEBA, desde_chats

F = WhatsappFamiliar
P = WhatsappPhone
MAX_NUMEROS = 500  # one pre-load
# A chat linked to a customer: its number is among the customer's contacts, so it is never a familiar (pre-load and
# mark alike).
_VINCULADO = WhatsappChat.link_status == "vinculado"


class LineaError(ContactoError):
    """A refusal with a `codigo` the screen handles itself (`{codigo, detail}` at the root)."""

    def __init__(self, mensaje: str, status: int, codigo: Optional[str] = None) -> None:
        super().__init__(mensaje, status=status)
        self.codigo = codigo


@dataclass
class Dueno:
    usuario_id: int
    nombre: str


@dataclass
class Linea:
    phone_id: int
    session: str
    label: str
    activa: bool
    owner: Optional[Dueno]
    familiares: int
    numero: Optional[str] = None


@dataclass
class Familiar:
    id: int
    numero: Optional[str]
    ultimos4: str
    cargado_por: Optional[str]
    creado_en: datetime
    heredado: bool


def _nombre(u: Usuario) -> str:
    return u.nombre or u.username or f"Usuario {u.id}"


def _auditar(db: Session, usuario_id: int, tipo: TipoAccion, phone_id: int, antes: Any, despues: Any) -> None:
    db.add(
        Auditoria(
            **de_entidad(tipo, phone_id),
            usuario_id=usuario_id,
            tipo_accion=tipo,
            valores_anteriores=antes,
            valores_nuevos=despues,
        )
    )


def _linea(db: Session, phone_id: int) -> WhatsappPhone:
    phone = db.get(WhatsappPhone, phone_id)
    if phone is None:
        raise LineaError("Línea no encontrada", status=404)
    return phone


def _es_duenio(phone: WhatsappPhone, usuario: Usuario) -> bool:
    return phone.owner_usuario_id is not None and phone.owner_usuario_id == usuario.id


def _lineas(db: Session, *condiciones) -> List[Linea]:
    """The lines with their owner and how many familiar numbers each has: one query."""
    cuantos = select(F.phone_id, func.count(F.id).label("n")).group_by(F.phone_id).subquery()
    filas = db.execute(
        select(P, Usuario, cuantos.c.n)
        .outerjoin(Usuario, Usuario.id == P.owner_usuario_id)
        .outerjoin(cuantos, cuantos.c.phone_id == P.id)
        .where(*condiciones)
        .order_by(P.id)
    ).all()
    return [
        Linea(p.id, p.session, p.label, bool(p.active), Dueno(u.id, _nombre(u)) if u else None, n or 0, p.numero)
        for p, u, n in filas
    ]


def _salida(db: Session, phone: WhatsappPhone) -> Linea:
    return _lineas(db, P.id == phone.id)[0]


def listar(db: Session) -> List[Linea]:
    """Every line except the WAHA test session, by id."""
    return _lineas(db, func.lower(P.session) != SESION_PRUEBA)


def _owner_valido(db: Session, owner_usuario_id: Optional[int]) -> Optional[int]:
    if owner_usuario_id is None:
        return None
    u = db.get(Usuario, owner_usuario_id)
    if u is None or not u.activo:
        raise LineaError("El dueño tiene que ser un usuario activo", status=422)
    return u.id


def _nombre_libre(db: Session, label: str, propio: Optional[int]) -> None:
    """Two lines never share a display name (the Bandeja, Estado and the line filter tell them apart by it), whatever
    the case: 409 `nombre_existente`. `propio`: the line being renamed, which may keep its own name."""
    otra = select(P.id).where(func.lower(P.label) == label.lower())
    if propio is not None:
        otra = otra.where(P.id != propio)
    if db.scalar(otra.limit(1)) is not None:
        raise LineaError("Ya hay una línea con ese nombre", status=409, codigo="nombre_existente")


def bloquear_lineas(db: Session) -> None:
    """Until the commit, nobody else writes a line's number. Taken before anything of a line is flushed, always in the
    same order, so two of these never wait for each other."""
    with db.no_autoflush:
        db.execute(select(P.id).order_by(P.id).with_for_update()).all()


def exigir_numero_unico(db: Session, phone: WhatsappPhone, numero: str) -> None:
    """409 `numero_existente` when another line (active or not) has this number: that phone could be linked to either."""
    with db.no_autoflush:
        lineas = db.execute(select(P.id, P.session, P.label, P.numero)).all()
    for otra_id, session, label, suyo in lineas:
        if otra_id != phone.id and session.lower() != SESION_PRUEBA and mismo_numero(suyo, numero):
            raise LineaError(
                f"Ese número ya es el de {label}: no puede estar en dos líneas",
                status=409,
                codigo="numero_existente",
            )


def escribir_numero(db: Session, phone: WhatsappPhone, numero: str) -> None:
    """Write the line's number: the only place that does. The caller commits, and audits it."""
    bloquear_lineas(db)
    exigir_numero_unico(db, phone, numero)
    phone.numero = numero
    # A pass cut short would go on at the old phone's place in the new one's list. `reconciled_until` stays: of the new
    # phone, what it received before this line was read until now is not this line's.
    phone.pass_offset = phone.pass_newest = None


def crear(
    db: Session,
    usuario: Usuario,
    session: str,
    label: str,
    owner_usuario_id: Optional[int],
    numero: Optional[str] = None,
) -> Linea:
    """A new line, always inactive: nothing is ingested until it is activated. 409 `sesion_existente`,
    `nombre_existente` or `numero_existente`."""
    session, label = session.strip(), label.strip()
    if not session or not label:
        raise LineaError("Faltan la sesión o el nombre", status=422)
    if session.lower() == SESION_PRUEBA:
        raise LineaError("La sesión de prueba de WAHA no es una línea", status=422)
    if db.scalar(select(P.id).where(func.lower(P.session) == session.lower())) is not None:
        raise LineaError("Ya hay una línea con esa sesión", status=409, codigo="sesion_existente")
    _nombre_libre(db, label, None)
    owner = _owner_valido(db, owner_usuario_id)
    phone = WhatsappPhone(
        session=session,
        label=label,
        owner_usuario_id=owner,
        owner_asignado_por=usuario.id if owner is not None else None,
        active=False,
    )
    if numero:
        escribir_numero(db, phone, whatsapp_internos.telefono(numero))
    db.add(phone)
    db.flush()
    _auditar(
        db, usuario.id, TipoAccion.WHATSAPP_LINEA_CREADA, phone.id, None, {"owner_usuario_id": phone.owner_usuario_id}
    )
    db.commit()
    return _salida(db, phone)


def _editable(phone: WhatsappPhone) -> dict:
    """What an edit may change, as the audit keeps it: of the line's number, its last 4 digits."""
    return {
        "label": phone.label,
        "owner_usuario_id": phone.owner_usuario_id,
        "activa": bool(phone.active),
        "numero": phone.numero[-4:] if phone.numero else None,
    }


def editar(db: Session, usuario: Usuario, phone_id: int, cambios: dict, confirmar_sin_familiares: bool) -> Linea:
    """Change the label, the owner (None = no owner) or `activa`. Activating a line without familiar numbers is 409
    `sin_familiares` unless confirmed. The number can be changed, never emptied; a line without it is
    asked for it when its phone is linked."""
    phone = _linea(db, phone_id)
    antes, numero_antes = _editable(phone), phone.numero
    if "label" in cambios and cambios["label"] is not None:
        label = cambios["label"].strip()
        if not label:
            raise LineaError("Falta el nombre", status=422)
        _nombre_libre(db, label, phone.id)
        phone.label = label
    if "numero" in cambios:
        nuevo_numero = whatsapp_internos.telefono(cambios["numero"]) if cambios["numero"] else None
        if nuevo_numero is None and phone.numero is not None:  # without it the line stores nothing
            raise LineaError("El número de la línea no se puede borrar: cambialo por el nuevo", status=422)
        if nuevo_numero != phone.numero:
            escribir_numero(db, phone, nuevo_numero)
            # The phone connected now was judged by the old number: never one "scanned with another number" to log out.
            phone.vinculando_usuario_id = phone.vinculando_desde = None
            phone.vinculando_qr_at = phone.vinculando_qr_usuario_id = None
    if "owner_usuario_id" in cambios:
        nuevo = _owner_valido(db, cambios["owner_usuario_id"])
        if nuevo != phone.owner_usuario_id:
            # The marks keep their owner: the new one inherits them, hidden, until he adopts or releases each.
            phone.owner_usuario_id = nuevo
            phone.owner_asignado_por = usuario.id
    if cambios.get("activa") is not None:
        if cambios["activa"] and not phone.active and not confirmar_sin_familiares:
            if not db.scalar(select(F.id).where(F.phone_id == phone.id).limit(1)):
                raise LineaError(
                    "La línea no tiene números familiares cargados: si la activás, sus chats los ve todo el que tenga "
                    "acceso a la línea.",
                    status=409,
                    codigo="sin_familiares",
                )
        phone.active = bool(cambios["activa"])
    despues = _editable(phone)
    if despues != antes or phone.numero != numero_antes:  # another number may end in the same 4 digits
        _auditar(db, usuario.id, TipoAccion.WHATSAPP_LINEA_EDITADA, phone.id, antes, despues)
    db.commit()
    return _salida(db, phone)


def duenios_posibles(db: Session) -> List[Dueno]:
    usuarios = db.scalars(select(Usuario).where(Usuario.activo.is_(True)))
    return sorted((Dueno(u.id, _nombre(u)) for u in usuarios), key=lambda d: (d.nombre.lower(), d.usuario_id))


def _puede_cargar(phone: WhatsappPhone, usuario: Usuario, es_config: bool) -> None:
    if not (es_config or _es_duenio(phone, usuario)):
        raise LineaError("Solo el dueño de la línea o quien configura WhatsApp", status=403)


def precargar(db: Session, usuario: Usuario, phone_id: int, numeros: List[str], *, es_config: bool) -> dict:
    """Add familiar numbers to a line (active or not): the owner or `whatsapp.config`. Each is normalized like the
    internal numbers (549 + area code + number). Every number not loaded is listed in `rechazados` with its last 4
    digits and why: `invalido` (not a phone), `interno` (one of our staff's numbers) or `vinculado` (its chat on the
    line is linked to a customer); numbers already loaded only count as `ya_estaban`."""
    phone = _linea(db, phone_id)
    _puede_cargar(phone, usuario, es_config)
    if len(numeros) > MAX_NUMEROS:
        raise LineaError(f"Hasta {MAX_NUMEROS} números por vez", status=422)
    validos: List[str] = []
    rechazados: List[dict] = []
    for crudo in numeros:
        try:
            validos.append(whatsapp_internos.telefono(crudo or ""))
        except ContactoError:
            rechazados.append(_rechazo_de(re.sub(r"\D", "", crudo or "") or (crudo or "").strip(), "invalido"))
    pedidos = set(validos)
    # Our staff's numbers (the global internos list, whose labels config reads) are never familiares.
    internos = set(
        db.scalars(
            select(WhatsappNumeroInterno.phone).where(
                WhatsappNumeroInterno.active.is_(True), WhatsappNumeroInterno.phone.in_(pedidos)
            )
        )
    )
    existentes = _ya_cargados(db, phone.id, pedidos)
    vinculados = set(
        db.scalars(
            select(WhatsappChat.peer_phone).where(
                WhatsappChat.phone_id == phone.id,
                WhatsappChat.peer_phone.in_(pedidos),
                _VINCULADO,
            )
        )
    )
    candidatos: List[str] = []
    ya_estaban = 0
    for numero in validos:
        if numero in internos:
            rechazados.append(_rechazo_de(numero, "interno"))
        elif numero in existentes:
            ya_estaban += 1
        elif numero in vinculados:  # its number is already among a customer's contacts: unlink first
            rechazados.append(_rechazo_de(numero, "vinculado"))
        else:
            existentes.add(numero)
            candidatos.append(numero)
    guardados = _insertar(db, phone, candidatos, usuario.id)
    nuevos = [n for n in candidatos if n in guardados]
    ya_estaban += len(candidatos) - len(nuevos)  # another pre-load or mark stored them meanwhile
    cuantos = {
        motivo: sum(1 for r in rechazados if r["motivo"] == motivo) for motivo in ("invalido", "interno", "vinculado")
    }
    resultado = {
        "agregados": len(nuevos),
        "ya_estaban": ya_estaban,
        "invalidos": cuantos["invalido"],
        "internos": cuantos["interno"],
        "vinculados": cuantos["vinculado"],
        "rechazados": rechazados,
    }
    if nuevos:
        _auditar(db, usuario.id, TipoAccion.WHATSAPP_FAMILIARES_CARGADOS, phone.id, None, _rastro(db, phone.id, nuevos))
    db.commit()
    return resultado


def _rechazo_de(numero: str, motivo: str) -> dict:
    """One number not loaded: only its last 4 characters travel back, like everywhere else a familiar is listed."""
    return {"ultimos4": numero[-4:], "motivo": motivo}


def _ya_cargados(db: Session, phone_id: int, numeros: set) -> set:
    return set(db.scalars(select(F.numero).where(F.phone_id == phone_id, F.numero.in_(numeros))))


def _insertar(db: Session, phone: WhatsappPhone, numeros: List[str], usuario_id: int) -> set:
    """Store marks bound to the line's owner now (none = bound to nobody, hidden from everyone until an owner adopts
    them), in one statement. ON CONFLICT DO NOTHING on (phone_id, numero): returns the numbers stored, without the ones
    a concurrent pre-load or mark stored first."""
    if not numeros:
        return set()
    dialecto = postgresql if db.get_bind().dialect.name == "postgresql" else sqlite
    valores = [
        {"phone_id": phone.id, "numero": n, "created_by": usuario_id, "duenio_usuario_id": phone.owner_usuario_id}
        for n in numeros
    ]
    sentencia = (
        dialecto.insert(F)
        .values(valores)
        .on_conflict_do_nothing(index_elements=["phone_id", "numero"])
        .returning(F.numero)
    )
    return set(db.scalars(sentencia))


def _rastro(db: Session, phone_id: int, numeros: List[str]) -> dict:
    """What an audit row records of marks: how many numbers and the chats they hid on the line, never a number."""
    chat_ids = sorted(
        db.scalars(
            select(WhatsappChat.id).where(WhatsappChat.phone_id == phone_id, WhatsappChat.peer_phone.in_(numeros))
        )
    )
    return {"numeros": len(numeros), "chats": len(chat_ids), "chat_ids": chat_ids}


def familiares(db: Session, usuario: Usuario, phone_id: int, *, es_config: bool) -> List[Familiar]:
    """The line's familiar numbers, newest first. `heredado`: not bound to the current owner. Whole only for the owner
    and only on his own marks; else only the last 4 digits."""
    phone = _linea(db, phone_id)
    _puede_cargar(phone, usuario, es_config)
    duenio = _es_duenio(phone, usuario)
    filas = db.execute(
        select(F, Usuario)
        .outerjoin(Usuario, Usuario.id == F.created_by)
        .where(F.phone_id == phone.id)
        .order_by(F.created_at.desc(), F.id.desc())
    ).all()
    salida = []
    for f, u in filas:
        heredado = _heredado(phone, f)
        numero = f.numero if duenio and not heredado else None
        salida.append(Familiar(f.id, numero, f.numero[-4:], _nombre(u) if u else None, f.created_at, heredado))
    return salida


def _heredado(phone: WhatsappPhone, fila: WhatsappFamiliar) -> bool:
    return fila.duenio_usuario_id is None or fila.duenio_usuario_id != phone.owner_usuario_id


def _marca_del_duenio(db: Session, usuario: Usuario, phone_id: int, familiar_id: int):
    """The line and one of its marks, for its owner (403 otherwise). An inherited mark needs an owner someone else
    appointed: 409 `duenio_autoasignado`."""
    phone = _linea(db, phone_id)
    if not _es_duenio(phone, usuario):
        raise LineaError("Solo el dueño de la línea", status=403)
    fila = db.scalar(select(F).where(F.id == familiar_id, F.phone_id == phone.id))
    if fila is None:
        raise LineaError("Número no encontrado", status=404)
    heredado = _heredado(phone, fila)
    if heredado and phone.owner_asignado_por == phone.owner_usuario_id:
        raise LineaError(
            "Te asignaste la línea vos: otra persona con whatsapp.config tiene que asignártela para que puedas revisar "
            "los familiares heredados.",
            status=409,
            codigo="duenio_autoasignado",
        )
    return phone, fila, heredado


def adoptar(db: Session, usuario: Usuario, phone_id: int, familiar_id: int) -> bool:
    """Bind an inherited mark to the line's owner: from now on he sees its chat (and nobody else). Idempotent."""
    phone, fila, heredado = _marca_del_duenio(db, usuario, phone_id, familiar_id)
    if heredado:
        fila.duenio_usuario_id = usuario.id
        _auditar(db, usuario.id, TipoAccion.WHATSAPP_FAMILIAR_ADOPTADO, phone.id, None, {"numeros": 1})
    db.commit()
    return True


def borrar(db: Session, usuario: Usuario, phone_id: int, familiar_id: int, *, es_config: bool) -> None:
    """Remove one familiar number (or release an inherited one): the line's owner or `whatsapp.config` (owner decision
    2026-12-11: config sees only the last 4 digits and removes it by id); anyone else 403. Removing it shows its chat to
    everyone who reads the line. The audit row never carries the number. Config removes any mark, an inherited one
    included; the line's own owner goes through the owner rules even with config, so a self-appointed owner still gets
    409 on an inherited mark. That asymmetry is deliberate: removing only releases the chat to everyone."""
    phone = _linea(db, phone_id)
    if _es_duenio(phone, usuario) or not es_config:
        phone, fila, heredado = _marca_del_duenio(db, usuario, phone_id, familiar_id)
    else:
        fila = db.scalar(select(F).where(F.id == familiar_id, F.phone_id == phone.id))
        if fila is None:
            raise LineaError("Número no encontrado", status=404)
        heredado = _heredado(phone, fila)
    db.delete(fila)
    _auditar(db, usuario.id, TipoAccion.WHATSAPP_FAMILIAR_BORRADO, phone.id, {"numeros": 1, "heredado": heredado}, None)
    db.commit()


def _chat_propio(db: Session, usuario: Usuario, lector: Lector, chat_id: int) -> tuple[WhatsappChat, WhatsappPhone]:
    """The inbox chat (one the user reads) and its line, if the user owns that line. 404: not a chat he reads or not
    his line; 409 `linea_sin_duenio`: nobody owns the line."""
    fila = db.execute(
        desde_chats(con_ultimo=False)(select(WhatsappChat, P)).where(WhatsappChat.id == chat_id, visible(lector))
    ).first()
    if fila is None:
        raise LineaError("Chat no encontrado", status=404)
    chat, phone = fila
    if phone.owner_usuario_id is None:
        raise LineaError(
            "La línea no tiene dueño: nadie puede marcar familiares", status=409, codigo="linea_sin_duenio"
        )
    if phone.owner_usuario_id != usuario.id:
        raise LineaError("Chat no encontrado", status=404)
    return chat, phone


def line_of_chat(db: Session, chat_id: int) -> int:
    """The line a chat is on."""
    return db.scalar(select(WhatsappChat.phone_id).where(WhatsappChat.id == chat_id))


def marcar(db: Session, usuario: Usuario, lector: Lector, chat_id: int, familiar: bool) -> bool:
    """Mark (or unmark) the chat's number as a familiar of its line: only the line's owner. Idempotent. A chat linked
    to a customer is 409 `chat_vinculado` (its number is already among the customer's contacts)."""
    chat, phone = _chat_propio(db, usuario, lector, chat_id)
    fila = db.scalar(select(F).where(F.phone_id == phone.id, F.numero == chat.peer_phone))
    if familiar and fila is None:
        if db.scalar(select(WhatsappChat.id).where(WhatsappChat.id == chat.id, _VINCULADO)) is not None:
            raise LineaError(
                "Desvinculalo primero: el chat está vinculado a un cliente.", status=409, codigo="chat_vinculado"
            )
        # The line's owner is the user (checked above): the mark is bound to him. A concurrent pre-load or mark of
        # the same number leaves it stored once, already familiar.
        if _insertar(db, phone, [chat.peer_phone], usuario.id):
            _auditar(
                db,
                usuario.id,
                TipoAccion.WHATSAPP_FAMILIAR_MARCADO,
                phone.id,
                None,
                _rastro(db, phone.id, [chat.peer_phone]),
            )
    elif not familiar and fila is not None:
        db.delete(fila)
        _auditar(db, usuario.id, TipoAccion.WHATSAPP_FAMILIAR_BORRADO, phone.id, {"numeros": 1}, None)
    db.commit()
    return familiar
