"""The Odoo partner of a customer Pricing created (cargador-clientes S7): made as the system operator, idempotent by
`pricing_cust_id`, with `ref` = the same number GBP gave. Odoo is faked; no real call is made. Invented customers."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.models.odoo_cliente import ODOO_PENDIENTE, OdooCliente
from app.services.odoo import clientes as partner
from app.services.odoo.cumpleanos import SistemaNoConfigurado
from app.services.odoo.rpc import Identidad, OdooNoConfigurado, OdooNoResponde

IDENTIDAD = Identidad(7, "clave-de-prueba-no-real")


class FakeOdoo:
    """`execute_kw` recorder: `search` answers `existentes`, `create` answers `nuevo_id`; `fallar` names the methods
    that raise an Odoo transport error."""

    def __init__(self, existentes: list[int] | None = None, nuevo_id: int = 900, fallar: tuple[str, ...] = ()):
        self.existentes = list(existentes or [])
        self.nuevo_id = nuevo_id
        self.fallar = fallar
        self.llamadas: list[tuple[Identidad, str, str, list, dict]] = []

    def execute_kw(self, identidad, model, method, args=(), kwargs=None) -> Any:
        self.llamadas.append((identidad, model, method, list(args), dict(kwargs or {})))
        if method in self.fallar:
            raise OdooNoResponde(f"{model}.{method}", "connection error (ConnectTimeout)")
        if method == "search":
            return list(self.existentes)
        if method in ("create", "pricing_new_customer"):
            return self.nuevo_id
        raise AssertionError(f"unexpected Odoo call {model}.{method}")

    def metodos(self) -> list[str]:
        return [f"{model}.{method}" for _, model, method, _, _ in self.llamadas]


def instalar(monkeypatch: pytest.MonkeyPatch, fake: FakeOdoo | None = None, configurado: bool = True) -> FakeOdoo:
    """Points the partner service at `fake` as the system operator (or at an unconfigured Odoo)."""
    fake = fake or FakeOdoo()
    if configurado:
        monkeypatch.setattr(partner, "identidad_sistema", lambda: IDENTIDAD)
        monkeypatch.setattr(partner, "cliente", lambda: fake)
    else:

        def _sin_sistema() -> Identidad:
            raise SistemaNoConfigurado("ODOO_SISTEMA_UID / ODOO_SISTEMA_KEY are not set")

        monkeypatch.setattr(partner, "identidad_sistema", _sin_sistema)
        monkeypatch.setattr(partner, "cliente", lambda: fake)
    return fake


def _fila(**cambios) -> OdooCliente:
    datos = {
        "origen": "alta",
        "nombre": "Cliente Inventado",
        "documento_tipo": "DNI",
        "documento": "12345678",
        "email": "cliente@example.com",
        "telefono": "1100000000",
        "direccion": "Calle Falsa 123",
        "localidad": "Ciudad Inventada",
        "codigo_postal": "1000",
    }
    datos.update(cambios)
    return OdooCliente.desde_gbp(427_900, **datos)


def test_partner_values_carry_the_same_number_and_only_base_fields() -> None:
    valores = partner.valores_partner(_fila())

    assert valores == {
        "name": "Cliente Inventado",
        "ref": "427900",
        "pricing_cust_id": 427_900,
        "email": "cliente@example.com",
        "phone": "1100000000",
        "street": "Calle Falsa 123",
        "city": "Ciudad Inventada",
        "zip": "1000",
    }


def test_partner_values_leave_out_empty_optional_fields() -> None:
    valores = partner.valores_partner(
        _fila(email=None, telefono=None, direccion=None, localidad=None, codigo_postal=None)
    )

    assert valores == {"name": "Cliente Inventado", "ref": "427900", "pricing_cust_id": 427_900}


def test_creates_the_partner_as_the_system_operator_without_mails(monkeypatch) -> None:
    odoo = instalar(monkeypatch, FakeOdoo(nuevo_id=555))
    valores = partner.valores_partner(_fila())

    assert partner.asegurar_partner(valores) == 555

    assert odoo.metodos() == ["res.partner.search", "res.partner.create"]
    identidad, _, _, args, kwargs = odoo.llamadas[0]
    assert identidad == IDENTIDAD
    assert args == [[("pricing_cust_id", "=", 427_900)]]
    assert kwargs["limit"] == 1 and kwargs["context"] == {"active_test": False}
    _, _, _, args, kwargs = odoo.llamadas[1]
    assert args == [valores]
    assert kwargs == {"context": partner.SIN_MAILS}
    assert "vat" not in args[0] and not [k for k in args[0] if k.startswith("l10n")]


def test_an_existing_partner_is_reused_never_created_twice(monkeypatch) -> None:
    odoo = instalar(monkeypatch, FakeOdoo(existentes=[321]))

    assert partner.asegurar_partner(partner.valores_partner(_fila())) == 321

    assert odoo.metodos() == ["res.partner.search"]


def test_unconfigured_system_operator_raises_odoo_no_configurado(monkeypatch) -> None:
    odoo = instalar(monkeypatch, configurado=False)

    with pytest.raises(OdooNoConfigurado):
        partner.asegurar_partner(partner.valores_partner(_fila()))

    assert odoo.llamadas == []
    assert partner.configurado() is False


def test_configured_when_the_operator_and_the_client_exist(monkeypatch) -> None:
    instalar(monkeypatch)

    assert partner.configurado() is True


def test_a_failure_is_recorded_by_type_and_operation_only_with_backoff() -> None:
    fila = _fila(odoo_estado=ODOO_PENDIENTE)
    error = OdooNoResponde("res.partner.create", "connection error with secret detail 20123456789")
    antes = datetime.now(UTC)

    partner.registrar_fallo(None, fila, error)

    assert fila.odoo_estado == ODOO_PENDIENTE
    assert fila.odoo_intentos == 1
    assert fila.odoo_ultimo_error == "OdooNoResponde res.partner.create"
    assert antes + timedelta(minutes=2) <= fila.odoo_proximo_intento_el <= datetime.now(UTC) + timedelta(minutes=2)
