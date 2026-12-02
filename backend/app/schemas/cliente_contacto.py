"""Shapes of a customer's Pricing-side data (vpf-vendedores-multi PR3): contacts with their source."""

from typing import List, Literal, Optional

from pydantic import BaseModel, Field


class ContactoOut(BaseModel):
    """A phone or email. `fuente`: gbp (our GBP mirror, wins and comes first), manual or whatsapp (ours). `id` is
    ours only: what a removal names."""

    id: Optional[int] = None
    valor: str
    fuente: str


class DatosClienteOut(BaseModel):
    telefonos: List[ContactoOut] = []
    emails: List[ContactoOut] = []


class ContactoCrear(BaseModel):
    tipo: Literal["telefono", "email"]
    valor: str = Field(..., min_length=1, max_length=200)


def datos_out(datos) -> DatosClienteOut:
    """`services.cliente_contacto.DatosCliente` as the API shape (writes and the Clientes view rows)."""

    def contactos(lista) -> List[ContactoOut]:
        return [ContactoOut(id=c.id, valor=c.valor, fuente=c.fuente) for c in lista]

    return DatosClienteOut(
        telefonos=contactos(datos.telefonos),
        emails=contactos(datos.emails),
    )
