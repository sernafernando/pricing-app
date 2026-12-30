"""Shapes of the WhatsApp linkers (WAHA stage 1 PR3): a chat number as linker A and B show it, and the writes."""

from datetime import datetime
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field

from app.schemas.cliente_contacto import DatosClienteOut


class NumeroOut(BaseModel):
    """A 1:1 chat's number. `estado`: pendiente, vinculado, prospecto, no_cliente or interno (our own number);
    `volvio_a_escribir`: it was discarded and wrote again (owner L17). `telefono_whatsapp` is our phone it came to."""

    chat_id: int
    telefono: str
    nombre: Optional[str] = None
    telefono_whatsapp: str
    estado: str
    volvio_a_escribir: bool
    nota: Optional[str] = None
    ultimo_mensaje: Optional[datetime] = None
    # Our lines this number wrote to (its chats the user may see); the row is its latest chat and every action
    # applies to all of them.
    lineas: int = 1


class NumeroListaOut(NumeroOut):
    """Linker B adds the internal number's label (`interno`) and the "¿interno?" name suggestion."""

    interno: Optional[str] = None
    sugerido_interno: bool = False


class VinculoOut(BaseModel):
    """A link answers the chat and the customer's effective contact data (the chat's phone now among them)."""

    numero: NumeroOut
    cliente: DatosClienteOut


class NumerosListaOut(BaseModel):
    items: List[NumeroListaOut]
    total: int
    conteos: Dict[str, int]


class ClienteBuscadoOut(BaseModel):
    """One customer found by linker B: only what the picker shows."""

    cust_id: int
    cust_name: Optional[str]
    cust_taxnumber: Optional[str]
    cust_address: Optional[str]
    cust_city: Optional[str]


class CoincidenciaOut(BaseModel):
    dato: Literal["TELEFONO", "CUIT", "DNI"]
    valor: str


class ClienteSugeridoOut(ClienteBuscadoOut):
    """A customer the chat's number may be, and every data it matches by. A person decides."""

    por: List[CoincidenciaOut]


class ClienteDelTelefonoOut(BaseModel):
    cust_id: int
    nombre: str


class DocumentoSugeridoOut(BaseModel):
    tipo: Literal["DNI", "CUIT"]
    numero: str


class AltaPendienteChatOut(BaseModel):
    """A customer create still going on for the chat's number: `en_curso` while its request runs, `por_confirmar` while
    GBP's answer is unknown. No other create is taken meanwhile."""

    documento_tipo: Optional[str] = None
    documento: str
    estado: Literal["en_curso", "por_confirmar"]
    creado_por: Optional[str] = None
    creado_el: datetime


class SugerenciasAltaOut(BaseModel):
    """What a chat offers to create its customer: the customers that already have its phone, and the documents and
    emails the customer wrote. Suggestions a person accepts, never confirmed data."""

    clientes: List[ClienteDelTelefonoOut]
    documentos: List[DocumentoSugeridoOut]
    emails: List[str]
    alta_pendiente: Optional[AltaPendienteChatOut] = None


class VincularIn(BaseModel):
    cust_id: int = Field(..., ge=1)


class EstadoIn(BaseModel):
    estado: Literal["pendiente", "prospecto", "no_cliente"]
    nota: Optional[str] = Field(None, max_length=200)


class InternoOut(BaseModel):
    """An internal number: its comparable digits and its label (person or area)."""

    id: int
    telefono: str
    etiqueta: str


class InternoIn(BaseModel):
    telefono: str = Field(..., min_length=1, max_length=40)
    etiqueta: str = Field(..., max_length=100)


class InternoEditar(BaseModel):
    etiqueta: str = Field(..., max_length=100)


class MarcarInternoIn(BaseModel):
    """`etiqueta` defaults to the chat's WhatsApp contact name."""

    etiqueta: Optional[str] = Field(None, max_length=100)


def interno_out(fila) -> InternoOut:
    return InternoOut(id=fila.id, telefono=fila.phone, etiqueta=fila.label)


def numero_out(numero, cls=NumeroOut):
    """`services.whatsapp_vinculos.Numero` as the API shape."""
    return cls(**{name: getattr(numero, name) for name in cls.model_fields})
