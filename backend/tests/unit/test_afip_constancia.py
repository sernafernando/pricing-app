"""
AFIP padrón: A13 for base data + Constancia de Inscripción (ex A5,
`ws_sr_constancia_inscripcion`, `getPersona_v2`) for the IVA condition.

The cert cannot be authorized for A4, and A13 has no taxes, so the IVA
condition only comes from the Constancia. Payload shapes follow the ARCA
manual (WS_SR_constancia_inscripcion v4.1): `personaReturn` holds
`datosGenerales`, `datosRegimenGeneral`, `datosMonotributo`, `errorConstancia`,
`errorRegimenGeneral`, `errorMonotributo` and `metadata`; impuestos carry
`estadoImpuesto` codes (`AC`, `EX`, `BD`, ...).

All data is fake. `httpx.MockTransport` + monkeypatch, no network I/O.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

import httpx
import pytest

from app.services.afip_service import (
    AfipService,
    AfipServiceError,
    _constancia_to_persona,
    _padron_url,
    _parse_constancia,
    _reset_http_client,
)

A5_NS = "http://a5.soap.ws.server.puc.sr/"
A13_NS = "http://a13.soap.ws.server.puc.sr/"
CONSTANCIA = "ws_sr_constancia_inscripcion"
A13 = "ws_sr_padron_a13"

CUIT = "30712345671"


def _envelope(inner: str) -> str:
    return (
        '<?xml version="1.0"?>'
        '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">'
        f"<soap:Body>{inner}</soap:Body></soap:Envelope>"
    )


_A13_BODY = _envelope(
    f"""
<ns:getPersonaResponse xmlns:ns="{A13_NS}">
  <personaReturn>
    <metadata><fechaHora>2026-12-21T08:00:00-03:00</fechaHora><servidor>x</servidor></metadata>
    <persona>
      <estadoClave>ACTIVO</estadoClave>
      <idPersona>30712345671</idPersona>
      <razonSocial>ACME SOCIEDAD ANONIMA</razonSocial>
      <tipoPersona>JURIDICA</tipoPersona>
      <descripcionActividadPrincipal>VENTA DE EQUIPOS</descripcionActividadPrincipal>
      <idActividadPrincipal>465400</idActividadPrincipal>
      <domicilio>
        <codigoPostal>1425</codigoPostal>
        <descripcionProvincia>CIUDAD AUTONOMA BUENOS AIRES</descripcionProvincia>
        <direccion>AV SIEMPRE VIVA 742</direccion>
        <localidad>CABA</localidad>
        <tipoDomicilio>FISCAL</tipoDomicilio>
      </domicilio>
    </persona>
  </personaReturn>
</ns:getPersonaResponse>
"""
)

_DATOS_GENERALES = """
      <datosGenerales>
        <domicilioFiscal>
          <codPostal>1425</codPostal>
          <descripcionProvincia>CIUDAD AUTONOMA BUENOS AIRES</descripcionProvincia>
          <direccion>AV SIEMPRE VIVA 742</direccion>
          <idProvincia>0</idProvincia>
          <localidad>CABA</localidad>
          <tipoDomicilio>FISCAL</tipoDomicilio>
        </domicilioFiscal>
        <estadoClave>{estado_clave}</estadoClave>
        <idPersona>30712345671</idPersona>
        <mesCierre>12</mesCierre>
        <razonSocial>ACME SOCIEDAD ANONIMA</razonSocial>
        <tipoClave>CUIT</tipoClave>
        <tipoPersona>JURIDICA</tipoPersona>
      </datosGenerales>
"""


def _impuesto(id_impuesto: int, estado: str, descripcion: str = "X") -> str:
    return (
        "<impuesto>"
        f"<descripcionImpuesto>{descripcion}</descripcionImpuesto>"
        f"<estadoImpuesto>{estado}</estadoImpuesto>"
        f"<idImpuesto>{id_impuesto}</idImpuesto>"
        "<motivo>INSCRIPCION</motivo><periodo>201501</periodo>"
        "</impuesto>"
    )


def _a5_body(*blocks: str, estado_clave: str = "ACTIVO", datos_generales: bool = True) -> str:
    generales = _DATOS_GENERALES.format(estado_clave=estado_clave) if datos_generales else ""
    return _envelope(
        f'<ns2:getPersona_v2Response xmlns:ns2="{A5_NS}"><personaReturn>'
        f"{generales}{''.join(blocks)}"
        "<metadata><fechaHora>2026-12-21T08:00:00-03:00</fechaHora><servidor>x</servidor></metadata>"
        "</personaReturn></ns2:getPersona_v2Response>"
    )


def _regimen_general(*impuestos: str) -> str:
    return (
        "<datosRegimenGeneral>"
        "<actividad><descripcionActividad>VENTA DE EQUIPOS</descripcionActividad>"
        "<idActividad>465400</idActividad><nomenclador>883</nomenclador><orden>1</orden>"
        "<periodo>201811</periodo></actividad>"
        f"{''.join(impuestos)}"
        "</datosRegimenGeneral>"
    )


def _monotributo(*impuestos: str, categoria: bool = True) -> str:
    cat = (
        "<categoriaMonotributo><descripcionCategoria>B LOCACIONES</descripcionCategoria>"
        "<idCategoria>36</idCategoria><idImpuesto>20</idImpuesto><periodo>201804</periodo>"
        "</categoriaMonotributo>"
        if categoria
        else ""
    )
    return f"<datosMonotributo>{cat}{''.join(impuestos)}</datosMonotributo>"


_ERROR_REGIMEN_GENERAL = (
    "<errorRegimenGeneral><error>El contribuyente registra inconsistencias</error>"
    "<mensaje>No cumple con las condiciones para enviar datos del regimen general</mensaje>"
    "</errorRegimenGeneral>"
)
_ERROR_MONOTRIBUTO = (
    "<errorMonotributo><error>Registra deuda</error>"
    "<mensaje>No cumple con las condiciones para enviar datos monotributo</mensaje></errorMonotributo>"
)
_ERROR_CONSTANCIA = (
    "<errorConstancia><error>La clave se encuentra inactiva</error><idPersona>30712345671</idPersona></errorConstancia>"
)


def _persona_from_a5(body: str) -> dict:
    return _constancia_to_persona(_parse_constancia(body))


class TestConstanciaEndpoint:
    def test_prod_url_is_the_arca_host(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("app.core.config.settings.AFIP_ENVIRONMENT", "prod")
        assert _padron_url(CONSTANCIA) == "https://aws.arca.gob.ar/sr-padron/webservices/personaServiceA5"

    def test_homologacion_url(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("app.core.config.settings.AFIP_ENVIRONMENT", "dev")
        assert _padron_url(CONSTANCIA) == "https://awshomo.arca.gob.ar/sr-padron/webservices/personaServiceA5"


class TestConstanciaMapping:
    def test_maps_to_extractor_input(self) -> None:
        persona = _persona_from_a5(_a5_body(_regimen_general(_impuesto(30, "AC"), _impuesto(10, "AC"))))

        assert persona["estadoClave"] == "ACTIVO"
        assert persona["razonSocial"] == "ACME SOCIEDAD ANONIMA"
        assert [i["idImpuesto"] for i in persona["impuesto"]] == [30, 10]
        assert all(i["estado"] == "ACTIVO" for i in persona["impuesto"])
        assert AfipService.extraer_inscripto_ganancias(persona) is True
        assert AfipService.extraer_actividad_principal(persona) == ("VENTA DE EQUIPOS", 465400)
        assert AfipService.extraer_domicilio_fiscal(persona) == {
            "direccion": "AV SIEMPRE VIVA 742",
            "cp": "1425",
            "provincia": "CIUDAD AUTONOMA BUENOS AIRES",
            "localidad": "CABA",
        }

    def test_soap_fault_raises_afip_error(self) -> None:
        fault = _envelope("<soap:Fault><faultcode>soap:Server</faultcode><faultstring>boom</faultstring></soap:Fault>")
        with pytest.raises(AfipServiceError) as exc:
            _parse_constancia(fault)
        assert exc.value.detail == "boom"

    @pytest.mark.parametrize("body", ["", "<html>502</html>", _envelope("<x/>")])
    def test_malformed_body_raises_afip_error(self, body: str) -> None:
        with pytest.raises(AfipServiceError):
            _parse_constancia(body)


class TestIvaConditionFromConstancia:
    @pytest.mark.parametrize(
        ("blocks", "expected"),
        [
            ((_regimen_general(_impuesto(30, "AC")),), "Responsable Inscripto"),
            ((_regimen_general(_impuesto(30, "ACTIVO")),), "Responsable Inscripto"),
            ((_regimen_general(_impuesto(30, "EX")),), "IVA Exento"),
            ((_regimen_general(_impuesto(30, "EXENTO")),), "IVA Exento"),
            # 429152 shape: Exento via impuesto 32, with Ganancias 10 EX (not IVA).
            ((_regimen_general(_impuesto(32, "AC"), _impuesto(10, "EX")),), "IVA Exento"),
            ((_monotributo(_impuesto(20, "AC")),), "Monotributista"),
            ((_monotributo(categoria=True),), "Monotributista"),
            # 429342 shape: monotributista that also has a regimen general without 30.
            (
                (_monotributo(_impuesto(20, "AC")), _regimen_general(_impuesto(5095, "AC"), _impuesto(5096, "NA"))),
                "Monotributista",
            ),
            ((_regimen_general(_impuesto(34, "AC")),), "IVA No Alcanzado"),
        ],
    )
    def test_mapping(self, blocks: tuple[str, ...], expected: str) -> None:
        persona = _persona_from_a5(_a5_body(*blocks))
        assert AfipService.extraer_condicion_iva(persona) == expected

    @pytest.mark.parametrize(
        "blocks",
        [
            (_regimen_general(_impuesto(30, "BD")),),
            (_regimen_general(_impuesto(30, "BAJA DEFINITIVA")),),
            (_regimen_general(_impuesto(30, "NO APORTANTE")),),
            (_monotributo(_impuesto(20, "BD"), categoria=False),),
            # Regimen general without any IVA tax: not consumidor final, unknown.
            (_regimen_general(_impuesto(11, "AC")),),
        ],
    )
    def test_inactive_or_unrelated_taxes_are_unknown(self, blocks: tuple[str, ...]) -> None:
        persona = _persona_from_a5(_a5_body(*blocks))
        condicion, motivo = AfipService.derivar_condicion_iva(persona)
        assert condicion is None
        assert motivo

    @pytest.mark.parametrize("error_block", [_ERROR_CONSTANCIA, _ERROR_REGIMEN_GENERAL, _ERROR_MONOTRIBUTO])
    def test_error_blocks_are_data_and_give_unknown_never_cf(self, error_block: str) -> None:
        persona = _persona_from_a5(_a5_body(error_block))

        condicion, motivo = AfipService.derivar_condicion_iva(persona)

        assert condicion is None
        assert motivo is not None and "ARCA" in motivo
        assert persona["constancia"]["errores"]

    def test_inactive_clave_is_unknown_never_cf(self) -> None:
        persona = _persona_from_a5(_a5_body(estado_clave="INACTIVO"))
        condicion, motivo = AfipService.derivar_condicion_iva(persona)
        assert condicion is None
        assert "INACTIVO" in (motivo or "")

    def test_a13_alone_is_unknown(self) -> None:
        from app.services.afip_service import _parse_persona

        persona = _parse_persona(_A13_BODY)
        condicion, motivo = AfipService.derivar_condicion_iva(persona)
        assert condicion is None
        assert motivo


@pytest.fixture
def wired_service(monkeypatch: pytest.MonkeyPatch, cert_and_key: tuple[str, str]):
    def _build(handler: Callable[[httpx.Request], httpx.Response]) -> AfipService:
        cert_pem, key_pem = cert_and_key
        monkeypatch.setattr("app.core.config.settings.AFIP_CUIT", CUIT)
        monkeypatch.setattr("app.core.config.settings.AFIP_ENVIRONMENT", "prod")
        monkeypatch.setattr("app.core.config.settings.AFIP_CERT", cert_pem)
        monkeypatch.setattr("app.core.config.settings.AFIP_KEY", key_pem)
        _reset_http_client()
        monkeypatch.setattr(
            "app.services.afip_service._http_client",
            lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        from app.services.afip_service import _ta_cache

        _ta_cache.clear()
        return AfipService()

    return _build


def _wsaa_ok() -> str:
    import xml.etree.ElementTree as ET

    exp = datetime.now(timezone.utc) + timedelta(hours=12)
    inner = (
        '<loginTicketResponse version="1.0">'
        f"<header><expirationTime>{exp.isoformat()}</expirationTime></header>"
        "<credentials><token>TK</token><sign>SG</sign></credentials>"
        "</loginTicketResponse>"
    )
    wsaa_ns = "http://wsaa.view.sua.dvadac.desein.afip.gov"
    resp = ET.Element(f"{{{wsaa_ns}}}loginCmsResponse")
    ET.SubElement(resp, f"{{{wsaa_ns}}}loginCmsReturn").text = inner
    return _envelope(ET.tostring(resp, encoding="unicode"))


def _handler(
    calls: list[httpx.Request], a13: Optional[httpx.Response], a5: Optional[httpx.Response]
) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        url = str(request.url)
        if "LoginCms" in url:
            return httpx.Response(200, text=_wsaa_ok())
        if url.endswith("personaServiceA13") and a13 is not None:
            return a13
        if url.endswith("personaServiceA5") and a5 is not None:
            return a5
        raise httpx.ConnectError("unreachable")

    return handler


class TestGetPersonaFlow:
    def test_a13_then_constancia_merged(self, wired_service) -> None:
        calls: list[httpx.Request] = []
        a5 = httpx.Response(200, text=_a5_body(_regimen_general(_impuesto(30, "AC"))))
        service = wired_service(_handler(calls, httpx.Response(200, text=_A13_BODY), a5))

        persona, wsid = asyncio.run(service.get_persona(CUIT))

        assert wsid == CONSTANCIA
        assert persona["razonSocial"] == "ACME SOCIEDAD ANONIMA"
        assert persona["descripcionActividadPrincipal"] == "VENTA DE EQUIPOS"
        assert AfipService.extraer_condicion_iva(persona) == "Responsable Inscripto"
        padron = [str(c.url) for c in calls if "personaService" in str(c.url)]
        assert padron == [
            "https://aws.afip.gov.ar/sr-padron/webservices/personaServiceA13",
            "https://aws.arca.gob.ar/sr-padron/webservices/personaServiceA5",
        ]
        a5_call = calls[-1].content.decode()
        assert "getPersona_v2" in a5_call and CUIT in a5_call and "TK" in a5_call
        assert not any("personaServiceA4" in u for u in padron)

    def test_a13_only_when_constancia_unreachable_is_unknown_with_reason(self, wired_service) -> None:
        calls: list[httpx.Request] = []
        service = wired_service(_handler(calls, httpx.Response(200, text=_A13_BODY), None))

        persona, wsid = asyncio.run(service.get_persona(CUIT))

        assert wsid == A13
        condicion, motivo = AfipService.derivar_condicion_iva(persona)
        assert condicion is None
        assert "Constancia" in (motivo or "")
        datos = AfipService.build_datos_fiscales_from_persona(persona, CUIT, wsid)
        assert datos["condicion_iva"] is None
        assert datos["inscripto_ganancias"] is None

    def test_constancia_fault_falls_back_to_a13_unknown(self, wired_service) -> None:
        calls: list[httpx.Request] = []
        fault = httpx.Response(
            200,
            text=_envelope("<soap:Fault><faultcode>s</faultcode><faultstring>notAuthorized</faultstring></soap:Fault>"),
        )
        service = wired_service(_handler(calls, httpx.Response(200, text=_A13_BODY), fault))

        persona, wsid = asyncio.run(service.get_persona(CUIT))

        assert wsid == A13
        assert AfipService.extraer_condicion_iva(persona) is None

    def test_datos_generales_only_end_to_end_is_consumidor_final(self, wired_service) -> None:
        calls: list[httpx.Request] = []
        service = wired_service(
            _handler(calls, httpx.Response(200, text=_A13_BODY), httpx.Response(200, text=_a5_body()))
        )

        persona, wsid = asyncio.run(service.get_persona(CUIT))

        assert wsid == CONSTANCIA
        datos = AfipService.build_datos_fiscales_from_persona(persona, CUIT, wsid)
        assert datos["condicion_iva"] == "Consumidor Final (ARCA: sin impuestos activos)"
        assert datos["wsid_consultado"] == CONSTANCIA

    def test_a13_failure_uses_constancia_alone(self, wired_service) -> None:
        calls: list[httpx.Request] = []
        a5 = httpx.Response(200, text=_a5_body(_monotributo(_impuesto(20, "AC"))))
        service = wired_service(_handler(calls, httpx.Response(500, text="down"), a5))

        persona, wsid = asyncio.run(service.get_persona(CUIT))

        assert wsid == CONSTANCIA
        assert persona["razonSocial"] == "ACME SOCIEDAD ANONIMA"
        assert AfipService.extraer_condicion_iva(persona) == "Monotributista"

    def test_both_failing_raises_afip_error(self, wired_service) -> None:
        calls: list[httpx.Request] = []
        service = wired_service(_handler(calls, httpx.Response(500, text="down"), None))

        with pytest.raises(AfipServiceError):
            asyncio.run(service.get_persona(CUIT))


class TestTheFullCuitNeverLeavesInAnErrorText:
    """ARCA's own error text can repeat the CUIT it was asked for; that text reaches logs and stored errors."""

    @pytest.mark.parametrize("escrito", [CUIT, "30-71234567-1", "30 71234567 1", "30.71234567.1"])
    def test_an_afip_error_masks_it_in_message_and_detail(self, escrito: str) -> None:
        error = AfipServiceError(f"Falló la consulta de {escrito}", detail=f"CUIT {escrito}: sin autorización")

        assert error.message == str(error) == "Falló la consulta de 30********1"
        assert error.detail == "CUIT 30********1: sin autorización"

    def test_other_numbers_are_kept(self) -> None:
        texto = "HTTP 500, uniqueId 1766413200, ref 1766413200123, 2026-12-22T15:00:00"
        assert AfipServiceError(texto).message == texto

    def test_an_http_error_body_cut_in_the_middle_of_the_cuit(self, wired_service) -> None:
        cuerpo = httpx.Response(500, text="x" * 490 + f" {CUIT} no autorizado")
        service = wired_service(_handler([], cuerpo, None))

        with pytest.raises(AfipServiceError) as error:
            asyncio.run(service.get_persona(CUIT))

        assert CUIT[2:9] not in (error.value.detail or "")

    def test_the_constancia_reason_when_its_call_faults(self, wired_service) -> None:
        fault = _envelope(f"<soap:Fault><faultstring>{CUIT} no autorizado</faultstring></soap:Fault>")
        service = wired_service(
            _handler([], httpx.Response(200, text=_A13_BODY), httpx.Response(200, text=fault)),
        )

        persona, _ = asyncio.run(service.get_persona(CUIT))
        _, motivo = AfipService.derivar_condicion_iva(persona)

        assert "no autorizado" in (motivo or "")
        assert CUIT not in persona["constanciaError"] + (motivo or "")

    def test_the_reason_when_the_constancia_answers_an_error_block(self) -> None:
        bloque = f"<errorConstancia><error>La clave {CUIT} se encuentra inactiva</error></errorConstancia>"
        persona = _persona_from_a5(_a5_body(bloque))

        _, motivo = AfipService.derivar_condicion_iva(persona)

        assert "se encuentra inactiva" in (motivo or "")
        assert CUIT not in str(persona["constancia"]["errores"]) + (motivo or "")


class TestCompareWithStored:
    def _persona(self, *blocks: str) -> dict:
        return _persona_from_a5(_a5_body(*blocks))

    def test_disagreement_returns_both_and_mismatch(self) -> None:
        # 429304 shape: stored Monotributo, ARCA reports IVA 30 active.
        result = AfipService.comparar_condicion_iva(
            "Responsable Monotributo", self._persona(_regimen_general(_impuesto(30, "AC")))
        )
        assert result == {
            "condicion_iva": "Responsable Monotributo",
            "condicion_iva_arca": "Responsable Inscripto",
            "condicion_iva_motivo": None,
            "condicion_iva_mismatch": True,
        }

    @pytest.mark.parametrize(
        ("stored", "blocks"),
        [
            ("IVA Responsable Inscripto", (_regimen_general(_impuesto(30, "AC")),)),
            ("Responsable Inscripto", (_regimen_general(_impuesto(30, "AC")),)),
            ("IVA Sujeto Exento", (_regimen_general(_impuesto(32, "AC")),)),
            ("Responsable Monotributo", (_monotributo(_impuesto(20, "AC")),)),
        ],
    )
    def test_equivalent_labels_do_not_mismatch(self, stored: str, blocks: tuple[str, ...]) -> None:
        result = AfipService.comparar_condicion_iva(stored, self._persona(*blocks))
        assert result["condicion_iva_mismatch"] is False
        assert result["condicion_iva"] == stored

    def test_unknown_arca_never_flags_mismatch(self) -> None:
        result = AfipService.comparar_condicion_iva("Responsable Monotributo", self._persona(_ERROR_MONOTRIBUTO))
        assert result["condicion_iva_arca"] is None
        assert result["condicion_iva_motivo"]
        assert result["condicion_iva_mismatch"] is False

    def test_nothing_stored_is_not_a_mismatch(self) -> None:
        result = AfipService.comparar_condicion_iva(None, self._persona(_regimen_general(_impuesto(30, "AC"))))
        assert result["condicion_iva"] is None
        assert result["condicion_iva_arca"] == "Responsable Inscripto"
        assert result["condicion_iva_mismatch"] is False


class TestReviewFixes:
    """menu's review of #2793."""

    @pytest.mark.parametrize("estado", ["BD", "BAJA DEFINITIVA", "BAJA PROVISORIA", "NO APORTANTE"])
    def test_monotributo_category_does_not_count_when_impuesto_20_is_not_active(self, estado: str) -> None:
        persona = _persona_from_a5(_a5_body(_monotributo(_impuesto(20, estado), categoria=True)))

        condicion, motivo = AfipService.derivar_condicion_iva(persona)

        assert condicion is None
        assert motivo

    def test_monotributo_category_without_impuesto_20_still_counts(self) -> None:
        persona = _persona_from_a5(_a5_body(_monotributo(categoria=True)))
        assert AfipService.extraer_condicion_iva(persona) == "Monotributista"

    @pytest.mark.parametrize("stored", ["Responsable No Inscripto", "IVA Responsable No Inscripto"])
    def test_responsable_no_inscripto_is_not_responsable_inscripto(self, stored: str) -> None:
        from app.services.afip_service import _canonical_condicion_iva

        assert _canonical_condicion_iva(stored) != "Responsable Inscripto"

        result = AfipService.comparar_condicion_iva(
            stored, _persona_from_a5(_a5_body(_regimen_general(_impuesto(30, "AC"))))
        )
        assert result["condicion_iva"] == stored
        assert result["condicion_iva_arca"] == "Responsable Inscripto"
        assert result["condicion_iva_mismatch"] is True


class TestConsumidorFinalSinImpuestos:
    """Owner decision (21/12, 5 cases checked against official ARCA
    constancias): active clave and NEITHER datosRegimenGeneral NOR
    datosMonotributo and no error block = "Consumidor Final (ARCA: sin impuestos activos)".
    Errors, faults, no answer and an inactive clave stay unknown."""

    def test_shape_is_consumidor_final(self) -> None:
        persona = _persona_from_a5(_a5_body())

        assert AfipService.derivar_condicion_iva(persona) == ("Consumidor Final (ARCA: sin impuestos activos)", None)

    @pytest.mark.parametrize("estado_clave", ["INACTIVO", "LIMITADO"])
    def test_inactive_clave_stays_unknown(self, estado_clave: str) -> None:
        persona = _persona_from_a5(_a5_body(estado_clave=estado_clave))

        condicion, motivo = AfipService.derivar_condicion_iva(persona)

        assert condicion is None
        assert estado_clave in (motivo or "")

    def test_missing_estado_clave_stays_unknown(self) -> None:
        persona = _persona_from_a5(_a5_body())
        persona.pop("estadoClave")

        assert AfipService.derivar_condicion_iva(persona)[0] is None

    @pytest.mark.parametrize("error_block", [_ERROR_CONSTANCIA, _ERROR_REGIMEN_GENERAL, _ERROR_MONOTRIBUTO])
    def test_error_block_without_regimes_stays_unknown(self, error_block: str) -> None:
        persona = _persona_from_a5(_a5_body(error_block))

        assert AfipService.derivar_condicion_iva(persona)[0] is None

    def test_stored_monotributo_is_kept_and_flagged(self) -> None:
        # 429544 shape: stored Monotributo, A5 answers datosGenerales only.
        result = AfipService.comparar_condicion_iva("Responsable Monotributo", _persona_from_a5(_a5_body()))

        assert result == {
            "condicion_iva": "Responsable Monotributo",
            "condicion_iva_arca": "Consumidor Final (ARCA: sin impuestos activos)",
            "condicion_iva_motivo": None,
            "condicion_iva_mismatch": True,
        }

    def test_stored_consumidor_final_matches(self) -> None:
        result = AfipService.comparar_condicion_iva("Consumidor Final", _persona_from_a5(_a5_body()))

        assert result["condicion_iva_mismatch"] is False
