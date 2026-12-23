"""Prefill for a new customer from ARCA's Padrón A13 (cargador-dni-consumidor-final).

Owner (21/12): "si se pone un DNI no te cargue como monotributista sino com cons. final" and "si consultás A13 pero
no A5 en DNI?". With a DNI the fiscal condition stays Consumidor Final (`clientes_alta.CONSUMIDOR_FINAL`): this
answers name and address only, never a condition, and never calls the Constancia (A5) or A4.

1. A13 search by document -> the CUIT/CUIL list (several: the user picks one).
2. A13 `getPersona` on each -> name and address.
A CUIT/CUIL goes straight to 2 (owner 23/12, from WhatsApp: its legal name); its fiscal condition is chosen by the user.
3. Nothing found, or ARCA failing or not configured -> an empty list and a reason: the user loads the data by hand.

No DB connection is held during the ARCA calls (S12). Logs never carry the document or the CUIT.
"""

from __future__ import annotations

import logging
import unicodedata
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.core.database import release_connection
from app.models.tb_state import TBState
from app.services import afip_padron_dni
from app.services.afip_service import AfipService, AfipServiceError, validar_cuit
from app.services.gbp.clientes import PAIS_ARGENTINA

logger = logging.getLogger(__name__)

NOMBRE_MAX = 100
MOTIVO_SIN_DATOS = "ARCA no tiene datos para ese DNI. Cargalos a mano."
MOTIVO_SIN_DATOS_CUIT = "ARCA no tiene datos para ese CUIT/CUIL. Cargalos a mano."
MOTIVO_CUIT_INVALIDO = "El CUIT/CUIL no es válido: revisá el número."
MOTIVO_ERROR = "No se pudo consultar ARCA. Cargá los datos a mano."
# Words that do not tell provinces apart ("Ciudad Autónoma de Buenos Aires" vs ARCA's "CIUDAD AUTONOMA BUENOS AIRES").
_VACIAS = {"DE", "DEL", "LA", "PROVINCIA"}
_ALIAS_PROVINCIA = {"CAPITAL FEDERAL": "CIUDAD AUTONOMA BUENOS AIRES"}


def _clave_provincia(texto: Optional[str]) -> str:
    sin_tildes = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode().upper()
    palabras = " ".join(p for p in sin_tildes.replace(".", " ").split() if p not in _VACIAS)
    return _ALIAS_PROVINCIA.get(palabras, palabras)


def _provincias(db: Session) -> dict[str, int]:
    filas = db.query(TBState.state_id, TBState.state_desc).filter(TBState.country_id == PAIS_ARGENTINA).all()
    return {_clave_provincia(f.state_desc): f.state_id for f in filas}


def _texto(valor: Any) -> Optional[str]:
    limpio = " ".join(str(valor).split()) if valor is not None else ""
    return limpio or None


def _nombre(persona: dict[str, Any]) -> Optional[str]:
    razon = _texto(persona.get("razonSocial"))
    nombre = razon or _texto(" ".join(filter(None, [_texto(persona.get("apellido")), _texto(persona.get("nombre"))])))
    return nombre[:NOMBRE_MAX] if nombre else None


def _persona(cuit: str, persona: dict[str, Any], provincias: dict[str, int]) -> dict[str, Any]:
    domicilio = AfipService.extraer_domicilio_fiscal(persona)
    return {
        "cuit": cuit,
        "nombre": _nombre(persona),
        "direccion": _texto(domicilio["direccion"]),
        "localidad": _texto(domicilio["localidad"]),
        "codigo_postal": _texto(domicilio["cp"]),
        "provincia_id": provincias.get(_clave_provincia(domicilio["provincia"])) if domicilio["provincia"] else None,
    }


async def datos_dni(db: Session, documento: str) -> dict[str, Any]:
    """`{documento, personas: [{cuit, nombre, direccion, localidad, codigo_postal, provincia_id}], motivo}`. Never a
    fiscal condition: a DNI customer is Consumidor Final."""
    provincias = _provincias(db)
    release_connection(db)
    try:
        service = AfipService()
        cuits = await afip_padron_dni.cuits_por_documento(service, documento)
        personas = []
        for cuit in cuits:
            try:
                personas.append(_persona(cuit, await afip_padron_dni.persona_a13(service, cuit), provincias))
            except AfipServiceError as error:
                logger.warning("clientes.alta.padron: A13 getPersona failed (%s)", error.message)
    except AfipServiceError as error:
        logger.warning("clientes.alta.padron: A13 search failed (%s)", error.message)
        return {"documento": documento, "personas": [], "motivo": MOTIVO_ERROR}
    if not personas:
        return {"documento": documento, "personas": [], "motivo": MOTIVO_ERROR if cuits else MOTIVO_SIN_DATOS}
    return {"documento": documento, "personas": personas, "motivo": None}


async def datos_cuit(db: Session, cuit: str) -> dict[str, Any]:
    """The `datos_dni` answer for an 11-digit CUIT/CUIL: that one persona, or none and why."""
    if not validar_cuit(cuit):
        return {"documento": cuit, "personas": [], "motivo": MOTIVO_CUIT_INVALIDO}
    provincias = _provincias(db)
    release_connection(db)
    try:
        persona = _persona(cuit, await afip_padron_dni.persona_a13(AfipService(), cuit), provincias)
    except AfipServiceError as error:
        logger.warning("clientes.alta.padron: A13 getPersona failed (%s)", error.message)
        inexistente = "inexistente" in (error.detail or "").lower()
        return {"documento": cuit, "personas": [], "motivo": MOTIVO_SIN_DATOS_CUIT if inexistente else MOTIVO_ERROR}
    return {"documento": cuit, "personas": [persona], "motivo": None}


def provincia_id(db: Session, nombre: Optional[str]) -> Optional[int]:
    """The `tb_state` id of an Argentine province written any way (accents, "Provincia de", CABA aliases), or None."""
    if not nombre:
        return None
    return _provincias(db).get(_clave_provincia(nombre))


def datos_persona(db: Session, cuit: str, persona: dict[str, Any]) -> dict[str, Any]:
    """Name and fiscal address of an ARCA persona (`AfipService.get_persona`), as the DNI prefill gives them:
    `{cuit, nombre, direccion, localidad, codigo_postal, provincia_id}`. Never a fiscal condition."""
    return _persona(cuit, persona, _provincias(db))
