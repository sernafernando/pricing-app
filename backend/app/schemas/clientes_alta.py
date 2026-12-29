"""Schemas of the customer create flow (cargador-clientes S10: `/api/clientes/alta/...`)."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


class CondicionFiscalOut(BaseModel):
    fc_id: int
    fc_desc: Optional[str] = None


class ProvinciaOut(BaseModel):
    state_id: int
    state_desc: Optional[str] = None


class VendedorOut(BaseModel):
    sm_id: int
    nombre: Optional[str] = None


class AccessProblemOut(BaseModel):
    problem: Literal["no_key", "no_permission", "not_configured"]
    message: str


class OpcionesAltaOut(BaseModel):
    tipos_documento: list[str]
    condiciones_fiscales: list[CondicionFiscalOut]
    provincias: list[ProvinciaOut]
    condicion_fiscal_dni: int
    habilitada: bool
    # Why this person cannot create one: with each one's own key in Odoo, it takes a valid one. None: they can.
    access_problem: Optional[AccessProblemOut] = None
    # The most characters each free text takes (Pricing's columns).
    largos: dict[str, int]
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
    # An earlier create of this document whose GBP outcome is unknown: it is resolved, never created again.
    alta_pendiente: bool


class PersonaPadronOut(BaseModel):
    cuit: str
    nombre: Optional[str] = None
    direccion: Optional[str] = None
    localidad: Optional[str] = None
    codigo_postal: Optional[str] = None
    provincia_id: Optional[int] = None


class PadronOut(BaseModel):
    """ARCA A13 prefill for a DNI or a CUIT/CUIL: identity and address only, never a fiscal condition.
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
    # The WhatsApp chat it is created from: linked to the customer once created, now or when GBP confirms it.
    whatsapp_chat_id: Optional[int] = None


class AltaClienteOut(BaseModel):
    cust_id: int
    nombre: str
    documento: str
    odoo_estado: Literal["creado", "pendiente"]
    # The WhatsApp chat now linked to this customer; None: not created from one, or it could not be linked.
    chat_vinculado: Optional[int] = None


class RevisarPendienteIn(BaseModel):
    # In the body, never in the URL: a document does not go to the access logs.
    documento: str = Field("", max_length=100)


class ResolverPendienteIn(RevisarPendienteIn):
    accion: Literal["vincular", "liberar"]
    # The GBP customer to link (`vincular`).
    cust_id: Optional[int] = None


class CoincidenciaGbpOut(BaseModel):
    cust_id: int
    nombre: Optional[str] = None
    # Pricing already holds this customer: linking only closes the pending create.
    en_pricing: bool


class RevisarPendienteOut(BaseModel):
    documento: str
    coincidencias: list[CoincidenciaGbpOut]
    puede_liberar: bool
    # Minutes left before GBP's "not found" can be trusted (0: none).
    minutos_para_liberar: int
    # The number GBP gave this create, when only saving it in Pricing failed: it is never released.
    cust_id_gbp: Optional[int] = None


class ResolverPendienteOut(BaseModel):
    resultado: Literal["vinculado", "liberado"]
    cliente: Optional[AltaClienteOut] = None
