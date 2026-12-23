"""Schemas of the customer create flow (cargador-clientes S10: `/api/clientes/alta/...`)."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel


class CondicionFiscalOut(BaseModel):
    fc_id: int
    fc_desc: Optional[str] = None


class ProvinciaOut(BaseModel):
    state_id: int
    state_desc: Optional[str] = None


class VendedorOut(BaseModel):
    sm_id: int
    nombre: Optional[str] = None


class OpcionesAltaOut(BaseModel):
    tipos_documento: list[str]
    condiciones_fiscales: list[CondicionFiscalOut]
    provincias: list[ProvinciaOut]
    condicion_fiscal_dni: int
    habilitada: bool
    # gbp-ws-vendedores S1: the sellers with an active GBP WS user, the creator's default and whether they may change it.
    vendedores: list[VendedorOut]
    vendedor: Optional[VendedorOut] = None
    vendedor_editable: bool


class ClienteExistenteOut(BaseModel):
    cust_id: int
    nombre: Optional[str] = None
    documento: str


class BuscarDocumentoOut(BaseModel):
    documento: str
    existentes: list[ClienteExistenteOut]


class PersonaPadronOut(BaseModel):
    cuit: str
    nombre: Optional[str] = None
    direccion: Optional[str] = None
    localidad: Optional[str] = None
    codigo_postal: Optional[str] = None
    provincia_id: Optional[int] = None


class PadronDniOut(BaseModel):
    """ARCA A13 prefill for a DNI: identity and address only, never a fiscal condition (a DNI is Consumidor Final).
    `motivo` says why `personas` is empty (nothing found, or ARCA failed): the data is then loaded by hand."""

    documento: str
    personas: list[PersonaPadronOut]
    motivo: Optional[str] = None


class AltaClienteIn(BaseModel):
    """Every field is optional here on purpose: the rules (S2, S10) are checked by the service, which answers 400 with
    a Spanish message instead of FastAPI's 422."""

    documento_tipo: Optional[str] = None
    documento: Optional[str] = None
    nombre: Optional[str] = None
    condicion_fiscal_id: Optional[int] = None
    para_envio: bool = False
    direccion: Optional[str] = None
    localidad: Optional[str] = None
    codigo_postal: Optional[str] = None
    provincia_id: Optional[int] = None
    telefono: Optional[str] = None
    email: Optional[str] = None
    # The seller (`tb_salesman.sm_id`); left out, the creator's own (gbp-ws-vendedores S1).
    sm_id: Optional[int] = None


class AltaClienteOut(BaseModel):
    cust_id: int
    nombre: str
    documento: str
    odoo_estado: Literal["creado", "pendiente"]
