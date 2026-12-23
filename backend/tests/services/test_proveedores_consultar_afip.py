"""
`ProveedoresService.consultar_afip` must never overwrite a stored IVA
condition with the one derived from ARCA: it keeps what we have and the
caller gets both values plus a mismatch flag. AFIP is always mocked.
"""

import asyncio
from typing import Any, Optional
from unittest.mock import patch

from app.models.proveedor import OrigenProveedor, Proveedor
from app.models.proveedor_datos_fiscales import ProveedorDatosFiscales
from app.services.afip_service import AfipService, AfipServiceError
from app.services.proveedores_service import ProveedoresService

CUIT = "30712345671"

# Constancia (A5) mapped personas. "Only datosGenerales" (active clave, no
# regimes, no errors) is Consumidor Final by owner decision (21/12).
_PERSONA_SOLO_GENERALES: dict[str, Any] = {
    "estadoClave": "ACTIVO",
    "razonSocial": "ACME SOCIEDAD ANONIMA",
    "tipoPersona": "JURIDICA",
    "impuesto": [],
    "constancia": {"regimenGeneral": False, "monotributo": False, "errores": []},
}
_PERSONA_RI: dict[str, Any] = {
    **_PERSONA_SOLO_GENERALES,
    "impuesto": [{"idImpuesto": 30, "estado": "ACTIVO", "estadoImpuesto": "AC"}],
    "constancia": {"regimenGeneral": True, "monotributo": False, "errores": []},
}


def _proveedor(db, condicion_iva: Optional[str]) -> Proveedor:
    prov = Proveedor(supp_id=9001, comp_id=1, nombre="Proveedor AFIP", cuit=CUIT, origen=OrigenProveedor.ERP)
    db.add(prov)
    db.flush()
    if condicion_iva is not None:
        db.add(ProveedorDatosFiscales(proveedor_id=prov.id, condicion_iva=condicion_iva))
    db.commit()
    return prov


def _consultar(db, proveedor_id: int, persona: dict[str, Any]) -> ProveedorDatosFiscales:
    async def _fake_get_persona(self: AfipService, cuit: str) -> tuple[dict, str]:
        return dict(persona), "ws_sr_constancia_inscripcion"

    with (
        patch.object(AfipService, "__init__", lambda self: None),
        patch.object(AfipService, "get_persona", _fake_get_persona),
    ):
        return asyncio.run(ProveedoresService(db).consultar_afip(proveedor_id))


def test_stored_condition_is_never_overwritten(db) -> None:
    prov = _proveedor(db, "Monotributista")

    datos = _consultar(db, prov.id, _PERSONA_RI)

    assert datos.condicion_iva == "Monotributista"
    assert datos.wsid_consultado == "ws_sr_constancia_inscripcion"
    assert AfipService.comparar_condicion_iva(datos.condicion_iva, datos.padron_a4_raw) == {
        "condicion_iva": "Monotributista",
        "condicion_iva_arca": "Responsable Inscripto",
        "condicion_iva_motivo": None,
        "condicion_iva_mismatch": True,
    }


def test_empty_condition_is_filled_from_arca(db) -> None:
    prov = _proveedor(db, None)

    datos = _consultar(db, prov.id, _PERSONA_RI)

    assert datos.condicion_iva == "Responsable Inscripto"


def test_empty_condition_is_filled_with_consumidor_final(db) -> None:
    prov = _proveedor(db, None)

    datos = _consultar(db, prov.id, _PERSONA_SOLO_GENERALES)

    assert datos.condicion_iva == "Consumidor Final (ARCA: sin impuestos activos)"


def test_stored_monotributo_is_not_overwritten_by_consumidor_final(db) -> None:
    prov = _proveedor(db, "Responsable Monotributo")

    datos = _consultar(db, prov.id, _PERSONA_SOLO_GENERALES)

    assert datos.condicion_iva == "Responsable Monotributo"
    comparacion = AfipService.comparar_condicion_iva(datos.condicion_iva, datos.padron_a4_raw)
    assert comparacion["condicion_iva_arca"] == "Consumidor Final (ARCA: sin impuestos activos)"
    assert comparacion["condicion_iva_mismatch"] is True


def test_consultar_afip_endpoint_returns_both_conditions_and_mismatch(client, auth_headers, db) -> None:
    prov = _proveedor(db, "Responsable Monotributo")

    async def _fake_get_persona(self: AfipService, cuit: str) -> tuple[dict, str]:
        return dict(_PERSONA_RI), "ws_sr_constancia_inscripcion"

    with (
        patch("app.services.permisos_service.PermisosService.tiene_permiso", return_value=True),
        patch.object(AfipService, "__init__", lambda self: None),
        patch.object(AfipService, "get_persona", _fake_get_persona),
    ):
        r = client.post(f"/api/administracion/proveedores/{prov.id}/consultar-afip", headers=auth_headers)
        detalle = client.get(f"/api/administracion/proveedores/{prov.id}/datos-fiscales", headers=auth_headers)

    assert r.status_code == 200
    body = r.json()
    assert body["condicion_iva"] == "Responsable Monotributo"
    assert body["condicion_iva_arca"] == "Responsable Inscripto"
    assert body["condicion_iva_mismatch"] is True
    assert detalle.status_code == 200
    assert detalle.json()["condicion_iva"] == "Responsable Monotributo"
    assert detalle.json()["condicion_iva_arca"] == "Responsable Inscripto"
    assert detalle.json()["condicion_iva_mismatch"] is True


def test_consultar_afip_endpoint_afip_failure_is_424_with_real_message(client, auth_headers, db) -> None:
    """An AFIP/WSAA failure must not answer 502: Cloudflare replaces any origin
    502 with its own page and the user never sees the real cause. 424 (Failed
    Dependency) passes through, and the body carries the message at its root
    (the global handler keeps dict details as the body)."""
    prov = _proveedor(db, None)

    async def _failing_get_persona(self: AfipService, cuit: str) -> tuple[dict, str]:
        raise AfipServiceError(
            "No se pudo firmar el TRA para WSAA",
            detail="Certificado o clave privada inválidos (ValueError)",
        )

    with (
        patch("app.services.permisos_service.PermisosService.tiene_permiso", return_value=True),
        patch.object(AfipService, "__init__", lambda self: None),
        patch.object(AfipService, "get_persona", _failing_get_persona),
    ):
        r = client.post(f"/api/administracion/proveedores/{prov.id}/consultar-afip", headers=auth_headers)

    assert r.status_code == 424
    body = r.json()
    assert body["message"] == "No se pudo firmar el TRA para WSAA"
    assert body["afip_detail"] == "Certificado o clave privada inválidos (ValueError)"
