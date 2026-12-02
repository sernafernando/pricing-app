"""Shapes of a customer's Pricing-side data (vpf-vendedores-multi PR3): contacts with their source and the effective
vendedor next to GBP's own one."""

from dataclasses import asdict
from typing import TYPE_CHECKING, List, Literal, Optional

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from app.services.cliente_contacto import DatosCliente


class ContactoOut(BaseModel):
    """A phone or email. `fuente`: gbp (our GBP mirror, wins and comes first), manual or whatsapp (ours). `id` is
    ours only: what a removal names."""

    id: Optional[int] = None
    valor: str
    fuente: str


class VendedorClienteOut(BaseModel):
    """The effective vendedor (null = "Sin asignar"), its source (gbp | pricing) and GBP's own one (a generic
    placeholder included); `asignable`: GBP's is generic or empty, so Pricing may assign one."""

    sm_id: Optional[int] = None
    nombre: Optional[str] = None
    fuente: Optional[str] = None
    gbp_sm_id: Optional[int] = None
    gbp_nombre: Optional[str] = None
    asignable: bool = False


class DatosClienteOut(BaseModel):
    telefonos: List[ContactoOut] = []
    emails: List[ContactoOut] = []
    vendedor: Optional[VendedorClienteOut] = None


class VendedorAsignableOut(BaseModel):
    sm_id: int
    nombre: str


class ContactoCrear(BaseModel):
    tipo: Literal["telefono", "email"]
    valor: str = Field(..., min_length=1, max_length=200)


class VendedorAsignar(BaseModel):
    """`sm_id` null removes the Pricing assignment."""

    sm_id: Optional[int] = None


def datos_out(datos: "DatosCliente") -> DatosClienteOut:
    """`services.cliente_contacto.DatosCliente` as the API shape (writes and the Clientes view rows)."""

    def contactos(lista) -> List[ContactoOut]:
        return [ContactoOut(id=c.id, valor=c.valor, fuente=c.fuente) for c in lista]

    return DatosClienteOut(
        telefonos=contactos(datos.telefonos),
        emails=contactos(datos.emails),
        vendedor=VendedorClienteOut(**asdict(datos.vendedor)) if datos.vendedor else None,
    )
