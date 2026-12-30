"""Shapes of the WhatsApp inbox (WAHA bandeja B1): one chat of the list, the list with its filter counts and lines."""

from dataclasses import asdict
from datetime import date, datetime
from typing import Annotated, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.cliente_contacto import DatosClienteOut
from app.schemas.whatsapp_vinculos import AltaPendienteChatOut
from app.services.whatsapp_bandeja import ChatBandeja


class UltimoOut(BaseModel):
    """The chat's last message: `texto` is cut for the list and None for media without caption or a deleted one."""

    de_mi: bool
    tipo: Optional[str] = None
    texto: Optional[str] = None
    tiene_media: bool
    eliminado: bool


class VendedorOut(BaseModel):
    """The chat's effective vendedor (owner L9). `fuente`: gbp / pricing (the linked customer's), telefono (the
    phone's owner) or None with no vendedor ("Sin asignar")."""

    sm_id: Optional[int] = None
    nombre: Optional[str] = None
    fuente: Optional[str] = None


class EtiquetaChatOut(BaseModel):
    id: int
    nombre: str
    color: str
    global_: bool = Field(serialization_alias="global")


class ChatOut(BaseModel):
    """A 1:1 chat of the inbox. `estado`: pendiente, vinculado, prospecto, no_cliente or interno;
    `sin_responder_desde`: the customer's last message when it waits an answer for more than an hour."""

    chat_id: int
    telefono: str
    nombre: Optional[str] = None
    phone_id: int
    linea: str
    estado: str
    volvio_a_escribir: bool
    ultimo_mensaje: Optional[datetime] = None
    sin_responder_desde: Optional[datetime] = None
    # "Contactado por mail" (contactado_mail) or "Listo (no requiere respuesta)" (no_correspondia), shared with CRM
    # Mi día, while newer than the customer's last message: the chat is then not "sin responder".
    cierre: Optional[Literal["contactado_mail", "no_correspondia"]] = None
    # The system set that mark: the customer only closed the conversation ("gracias", "ok", a sticker).
    closed_by_system: bool = False
    ultimo: Optional[UltimoOut] = None
    cust_id: Optional[int] = None
    cliente: Optional[str] = None
    vendedor: VendedorOut
    # Carpetas PR 2: my folder (None = the inbox) and the flags I see on it, globals first. Filled by the list.
    carpeta_id: Optional[int] = None
    etiquetas: List[EtiquetaChatOut] = []
    # Mine alone: the customer's messages I have not seen (100 = 100 or more), and my "marcar como no leído". Filled
    # by the list.
    unread: int = 0
    marked_unread: bool = False
    # I cover it for `prestado_de`, until then (None = until it is taken away). Filled by the list.
    prestado: bool = False
    prestado_hasta: Optional[datetime] = None
    prestado_de: Optional[str] = None


class CarpetaConteoOut(BaseModel):
    """A folder of the rail (`carpeta_id` None = the inbox): its chats under every filter but the folder."""

    carpeta_id: Optional[int] = None
    total: int
    sin_responder: int


class ConteosOut(BaseModel):
    """Chats per filter on the chosen line. `mios` is None when the user is no GBP vendedor and never handed a chat
    off (W4); otherwise it counts, on this line, his GBP vendedor's chats plus the chats last handed off to him."""

    todos: int
    mios: Optional[int] = None
    sin_responder: int
    # "Míos" that are also "sin responder" (Inicio's "Mis pendientes"); None exactly when `mios` is.
    mios_sin_responder: Optional[int] = None
    por_vincular: int
    internos: int


class LineaOut(BaseModel):
    phone_id: int
    linea: str


class ChatsListaOut(BaseModel):
    items: List[ChatOut]
    total: int
    conteos: ConteosOut
    lineas: List[LineaOut]
    carpetas: List[CarpetaConteoOut] = []


class UnreadChatsOut(BaseModel):
    """The top bar's WhatsApp icon: `available` False = the user sees no line, so there is no icon. No chat is in
    both `mine` and `shared`."""

    available: bool
    mine: int
    shared: int
    chats: List[ChatOut]


def chat_out(chat: ChatBandeja) -> ChatOut:
    return ChatOut.model_validate(asdict(chat))


class CitaOut(BaseModel):
    """The quoted message of a reply: `texto` None when it is not stored or was deleted; `de_mi` None if unknown."""

    de_mi: Optional[bool] = None
    texto: Optional[str] = None
    media_tipo: Optional[str] = None  # the quoted message's media type (a photo without caption reads "Foto")


class EnviadoPorOut(BaseModel):
    """Who sent a message from Pricing (owner L4)."""

    usuario_id: int
    nombre: str


class TarjetaOut(BaseModel):
    """A contact of a contact card. A phone is WhatsApp's full digits, or as the card had it when not on WhatsApp."""

    nombre: Optional[str] = None
    telefonos: List[str]


class ContactoOut(BaseModel):
    """A contact of a line's phone: the name saved there, else the one of its WhatsApp profile."""

    nombre: str
    telefono: str


class ContactosOut(BaseModel):
    linea: str
    items: List[ContactoOut]


class MensajeOut(BaseModel):
    """A stored message. `ack` (WAHA, ours only): 0 pending, 1 sent, 2 delivered, 3 read, 4 played.
    `texto` is None for media without caption or a deleted message. Media is described only (type, size): the file
    is not stored."""

    id: int
    de_mi: bool
    ts: datetime
    tipo: Optional[str] = None
    texto: Optional[str] = None
    ack: Optional[int] = None
    tiene_media: bool
    media_tipo: Optional[str] = None
    media_bytes: Optional[int] = None
    editado: bool
    eliminado: bool
    cita: Optional[CitaOut] = None
    # Sent from Pricing: by whom (owner L4). None for the customer's messages and those sent from the phone.
    enviado_por: Optional[EnviadoPorOut] = None
    # The line it left by when it was not this chat's own: the chat was lent and answered by another line.
    via_linea: Optional[str] = None
    # Ours only: when the customer's phone received and read it. None = not yet, or not known (never made up).
    delivered_at: Optional[datetime] = None
    read_at: Optional[datetime] = None
    editado_at: Optional[datetime] = None  # the last edit: which of two copies of the message is the newer
    # A text of ours: WhatsApp lets it be edited until then. None = never.
    editable_hasta: Optional[datetime] = None
    contactos: Optional[List[TarjetaOut]] = None  # a contact card (one or several), sent or received


class ProductoMencionadoOut(BaseModel):
    """One of our products a chat mentions (WhatsApp <-> producto): by a linked listing or by its EAN."""

    item_id: int
    codigo: Optional[str]
    descripcion: Optional[str]
    precio_lista_ml: Optional[float]
    stock: Optional[int]
    mlas: List[str]  # the listings of ours the chat named, if it named any
    menciones: int  # messages that named it, among the latest ones read
    ultima_mencion: datetime


class ProductosMencionadosOut(BaseModel):
    items: List[ProductoMencionadoOut]


class MensajesOut(BaseModel):
    """A page of a chat's messages, oldest first; `hay_mas`: older ones exist (ask again with `antes_de` = the first
    id)."""

    items: List[MensajeOut]
    hay_mas: bool


class DerivacionOut(BaseModel):
    """A chat's hand-off to a seller's own WhatsApp (W4): to whom and when."""

    vendedor: str
    usuario_id: int
    fecha: datetime
    incierta: bool = False  # its text may not have gone out: WhatsApp did not confirm the send


class DerivarEstadoOut(BaseModel):
    """Whether the user may hand this chat off now; `motivo` says why not (database only, WAHA is not asked)."""

    puede: bool = False
    motivo: Optional[str] = None


class PrestamoChatOut(BaseModel):
    """The loan by which the user covers this chat. `responde` False = read-only. `responde_linea` and
    `responde_numero`: the line and number the answers leave by (the lent one or the other line chosen), where the
    customer's answer will come in; `otra_linea`: it is not the chat's own; `problema`: why nothing can be sent now."""

    id: int
    linea_entera: bool
    otorgado_por: Optional[str] = None
    vendedor: Optional[str] = None
    linea: str
    motivo: Optional[str] = None
    desde: datetime
    hasta: Optional[datetime] = None
    responde: bool
    otra_linea: bool = False
    responde_linea: Optional[str] = None
    responde_numero: Optional[str] = None
    problema: Optional[str] = None


class ChatDetalleOut(BaseModel):
    """One chat, the linked customer's effective contacts and vendedor, and the customer's other chats (same
    customer on any line, or the same number on another line)."""

    chat: ChatOut
    cliente: Optional[DatosClienteOut] = None
    otros_chats: List[ChatOut]
    # W1: whatsapp.responder and a line the user may write on (the send's own check): the composer is enabled.
    puede_responder: bool = False
    # Covering a colleague (owner 30/12): the loan that brings me here, and whether I may lend this chat's line.
    prestamo: Optional[PrestamoChatOut] = None
    puede_prestar: bool = False
    # The largest file the composer may attach (WHATSAPP_ADJUNTO_MAX_MB, under the proxy's body cap): checked in the
    # browser before uploading.
    adjunto_max_mb: int = 14
    # The other seller's name when this customer is not the user's (owner L3): the composer asks before sending.
    cliente_de_otro_vendedor: Optional[str] = None
    # Familiar chats (whatsapp-familiar-plan): only the line's owner ever reads one, so `familiar` is true only for him;
    # `puede_marcar_familiar`: the user owns this chat's line (a line without an owner has no one to mark).
    familiar: bool = False
    puede_marcar_familiar: bool = False
    # W4: "Pasar a mi WhatsApp" (whether the user may, and why not) and the chat's latest hand-off.
    derivar: DerivarEstadoOut = DerivarEstadoOut()
    derivacion: Optional[DerivacionOut] = None
    # "Crear cliente" still going on for this unlinked chat's number, for who may link chats.
    alta_pendiente: Optional[AltaPendienteChatOut] = None


MAX_CLIENTES_CHATS = 5000  # customers asked at once: a long period of the Clientes ranking


class ChatsDeClientesIn(BaseModel):
    """The customers (GBP `cust_id`, company 1) whose inbox chat to find."""

    cust_ids: List[Annotated[int, Field(ge=1)]] = Field(..., max_length=MAX_CLIENTES_CHATS)


class ChatsDeClientesOut(BaseModel):
    """`{cust_id: chat_id}`: each customer's newest chat the user may read; customers without one are absent."""

    chats: Dict[int, int]


class AccesoIn(BaseModel):
    """A loan: `usuario_id` reads and answers customer `cust_id`'s chats on line `phone_id` (`alcance` cliente), or
    the whole line (linea), from day `desde` (empty = now) to `hasta`, that day included (empty = until it is taken
    away). `responder_phone_id`: the other line the answers leave by (empty = the lent one). `reemplazar`: end
    the read-only loan they already have of the same thing, if any (without it that is a 409)."""

    model_config = ConfigDict(extra="forbid")

    usuario_id: int = Field(..., ge=1)
    alcance: Literal["cliente", "linea"] = "cliente"
    cust_id: Optional[int] = Field(None, ge=1)
    phone_id: int = Field(..., ge=1)
    responder_phone_id: Optional[int] = Field(None, ge=1)
    motivo: Optional[str] = Field(None, max_length=200)
    desde: Optional[date] = None
    hasta: Optional[date] = None
    reemplazar: bool = False

    @model_validator(mode="after")
    def _customer_and_scope(self) -> "AccesoIn":
        # A forgotten customer must never lend the whole line.
        if (self.alcance == "cliente") != (self.cust_id is not None):
            raise ValueError("Elegí un cliente, o la línea entera sin cliente")
        return self


class AccesoOut(BaseModel):
    """A loan. `cust_id` None = the whole line; `responde` False = read-only (from before loans could answer);
    `responde_linea`/`responde_numero`: the other line the answers leave by, if any."""

    id: int
    usuario_id: int
    usuario: Optional[str] = None
    cust_id: Optional[int] = None
    cliente: Optional[str] = None
    phone_id: int
    linea: str
    vendedor: Optional[str] = None
    responde: bool
    responder_phone_id: Optional[int] = None
    responde_linea: Optional[str] = None
    responde_numero: Optional[str] = None
    motivo: Optional[str] = None
    otorgado_por: Optional[str] = None
    desde: datetime
    hasta: Optional[datetime] = None
    estado: Literal["activo", "por_empezar"]


class LineaPrestableOut(BaseModel):
    phone_id: int
    linea: str
    vendedor: Optional[str] = None
    numero: Optional[str] = None


class PersonaPrestamoOut(BaseModel):
    """`puede_responder`: has `whatsapp.responder`, without which nobody can cover. `responder_con`: the lines they
    already write on (one of them may be the lent one's answer line)."""

    usuario_id: int
    nombre: str
    puede_responder: bool
    responder_con: List[LineaPrestableOut]


class OpcionesPrestamoOut(BaseModel):
    """What the user may lend and who to; both empty for who lends nothing."""

    lineas: List[LineaPrestableOut]
    personas: List[PersonaPrestamoOut]


class EstadoWahaOut(BaseModel):
    """WAHA's session status (WORKING, STOPPED, SCAN_QR_CODE...) or why it is unknown."""

    estado: Optional[str] = None
    error: Optional[str] = None


class EstadoLineaOut(BaseModel):
    """One line on the "Estado de WhatsApp" panel. `sondeo`: webhook (polled every 30 min, the webhook feeds it),
    cada_5_min (no webhook event in the last 30 min) or apagada (inactive, never polled)."""

    phone_id: int
    linea: str
    sesion: str
    activa: bool
    vendedor: Optional[str] = None
    waha: EstadoWahaOut
    sondeo: str
    # whether a webhook event came in the last 30 minutes; never its time (a familiar chat's event stamps it too)
    webhook_reciente: bool = False
    ultimo_sondeo: Optional[datetime] = None
    ultimo_mensaje: Optional[datetime] = None


class EstadoOut(BaseModel):
    lineas: List[EstadoLineaOut]


class ReenvioIn(BaseModel):
    """Forward one message to these chats (owner 22/12: "no se puede reenviar msj"). `client_id`: generated by the
    browser once per forward; each chat's send replays by `{client_id}-{chat_id}`. `confirmar_cliente_ajeno`: the
    chats of another seller's customer the user confirmed writing to anyway."""

    chat_ids: List[int] = Field(..., min_length=1, max_length=20)
    client_id: str = Field(..., min_length=8, max_length=40, pattern=r"^[A-Za-z0-9_-]+$")
    confirmar_cliente_ajeno: List[int] = Field(default_factory=list, max_length=20)


class ReenvioResultadoOut(BaseModel):
    """One chat of a forward. `estado`: enviado (`mensaje`, the stored copy), aceptado (WhatsApp took it, the copy
    comes with the reconcile), incierto (it may have gone out: never resent by itself) or error (`status`, `detail`,
    and `codigo`/`vendedor` for another seller's customer, `cliente_de_otro_vendedor`)."""

    chat_id: int
    estado: Literal["enviado", "aceptado", "incierto", "error"]
    status: Optional[int] = None
    codigo: Optional[str] = None
    vendedor: Optional[str] = None
    detail: Optional[str] = None
    mensaje: Optional[MensajeOut] = None


class ReenvioOut(BaseModel):
    resultados: List[ReenvioResultadoOut]


class TextoIn(BaseModel):
    """The text of a message to a customer."""

    texto: str = Field(..., min_length=1, max_length=4096)
    # Another seller's customer on the shared line: write anyway (after the 409 `cliente_de_otro_vendedor`).
    confirmar_cliente_ajeno: bool = False

    @field_validator("texto")
    @classmethod
    def _no_vacio(cls, texto: str) -> str:
        if not texto.strip():
            raise ValueError("El mensaje está vacío")
        return texto


class EdicionIn(TextoIn):
    """The new text of a message we sent."""


class EnvioIn(TextoIn):
    """A text to send from the chat's own line (W1). `client_id`: generated by the browser once per message; a retry
    with the same id never sends twice."""

    client_id: str = Field(..., min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    # The quoted message: a MensajeOut.id of this same chat (422 otherwise).
    cita_id: Optional[int] = Field(None, ge=1)


class ContactosIn(BaseModel):
    """Contacts of the line's phone to send as cards, by phone (`ContactoOut.telefono`). `client_id`: as in a send."""

    telefonos: List[Annotated[str, Field(pattern=r"^\d{6,20}$")]] = Field(..., min_length=1, max_length=20)
    client_id: str = Field(..., min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    cita_id: Optional[int] = Field(None, ge=1)
    confirmar_cliente_ajeno: bool = False


class DerivarIn(BaseModel):
    """Hand the chat off to the user's own WhatsApp (W4). `client_id`: as in a send, one per hand-off."""

    client_id: str = Field(..., min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    confirmar_cliente_ajeno: bool = False


class DerivarOut(BaseModel):
    """The hand-off and the message the customer got (None while its copy is not stored: the reconcile brings it)."""

    derivacion: Optional[DerivacionOut] = None
    mensaje: Optional[MensajeOut] = None


class VistaPreviaOut(BaseModel):
    """The exact text a hand-off sends now."""

    texto: str
