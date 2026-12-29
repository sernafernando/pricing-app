"""Invoices through Odoo: one per `clave`, and a clear answer when Odoo or ARCA do not give one. Odoo is faked with
the contract of `pricing_bridge_invoice`; every customer, product and number is invented."""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Callable
from dataclasses import asdict, replace
from datetime import date
from decimal import Decimal
from typing import Any, Optional

import pytest
from app.models.trial_product import FIRST_TRIAL_ITEM
from app.services.odoo import facturas
from app.services.odoo.facturas import (
    AmbienteInesperado,
    ClaveReutilizada,
    Factura,
    FacturaIncierta,
    FacturaNoEmitida,
    Receptor,
    Renglon,
)
from app.services.odoo.rpc import (
    Identidad,
    OdooError,
    OdooMetodoInexistente,
    OdooNoResponde,
    OdooPermiso,
    OdooValidacion,
)

M = "account.move"
FACTURA = Factura(
    clave="PED-1",
    receptor=Receptor(501, "CUIT", "20000000001", "IVA Responsable Inscripto"),
    renglones=(
        Renglon(1, "Router demo", Decimal(2), Decimal("100.00"), Decimal(21)),
        Renglon(2, "Switch demo", Decimal(1), Decimal("50.00"), Decimal("10.5")),
    ),
    total=Decimal("297.25"),
)
CATALOGO = {
    ("res.partner", "pricing_cust_id", 501): 40,
    ("l10n_latam.identification.type", "l10n_ar_afip_code", "80"): 4,
    ("l10n_latam.identification.type", "l10n_ar_afip_code", "96"): 6,
    ("l10n_ar.afip.responsibility.type", "code", "1"): 11,
    ("l10n_ar.afip.responsibility.type", "code", "5"): 15,
    ("account.journal", "l10n_ar_afip_pos_number", 1): 8,
    ("res.currency", "name", "ARS"): 19,
    ("res.currency", "name", "USD"): 2,
    ("account.tax", "amount", 21.0): 71,
    ("account.tax", "amount", 10.5): 72,
}
IVA = {71: Decimal(21), 72: Decimal("10.5")}
SISTEMA = 7  # any other user is a person, whose only right is to call the addon


class FakeOdoo:
    """`antes` / `despues` map `model.method` to an error raised before or after doing the work: the second is an
    answer that got lost. `arca` is what ARCA does with the next requests: aprueba, rechaza or calla."""

    def __init__(self) -> None:
        self.partner = {"l10n_latam_identification_type_id": False, "vat": False}
        self.partner["l10n_ar_afip_responsibility_type_id"] = False
        self.productos = {1: 101, 2: 102, FIRST_TRIAL_ITEM: 103}
        self.movimientos: dict[str, dict[str, Any]] = {}
        self.antes: dict[str, Exception] = {}
        self.despues: dict[str, Exception] = {}
        self.arca, self.ambiente = "aprueba", "homologation"
        self.emitidas = 0
        self.llamadas: list[str] = []
        self.quienes: list[tuple[str, int]] = []
        self.timeouts: dict[str, Optional[float]] = {}
        self.cerradas: set[str] = set()
        self.addon_viejo = self.mandando = False
        self.al_mandar: Optional[Callable[[], None]] = None  # run while it is being sent to ARCA

    def execute_kw(self, identidad, model, method, args=(), kwargs=None, timeout=None) -> Any:
        operacion = f"{model}.{method}"
        self.llamadas.append(operacion)
        quien = identidad.uid if identidad else SISTEMA
        self.quienes.append((method, quien))
        self.timeouts[operacion] = timeout
        if quien != SISTEMA and not method.startswith("pricing_"):
            raise OdooPermiso(operacion, "they have no right over it")
        if operacion in self.antes:
            raise self.antes.pop(operacion)
        if method == "search":
            claves = [(model, campo, valor) for campo, operador, valor in args[0] if operador == "="]
            respuesta = [CATALOGO[clave] for clave in claves if clave in CATALOGO]
        else:
            respuesta = getattr(self, f"_{model.replace('.', '_')}_{method}")(*args)
        if operacion in self.despues:
            raise self.despues.pop(operacion)
        return respuesta

    def _res_partner_read(self, ids) -> list[dict]:
        return [{"id": 40, **{c: [v, "x"] if c != "vat" and v else v for c, v in self.partner.items()}}]

    def _res_partner_write(self, ids, valores) -> bool:
        self.partner.update(valores)
        return True

    def _product_product_search_read(self, dominio) -> list[dict]:
        pedidos = dominio[0][2]
        return [{"id": i, "pricing_item_id": n} for n, i in self.productos.items() if n in pedidos]

    def _account_move_create(self, valores) -> list[int]:
        (nuevo,) = valores
        self._exigir_abierta(nuevo["pricing_clave"])
        if nuevo["pricing_clave"] in self.movimientos:
            raise OdooValidacion("account.move.create", "The operation cannot be completed: repeated key")
        self.movimientos[nuevo["pricing_clave"]] = {**nuevo, "id": len(self.movimientos) + 1, "estado": "borrador"}
        return [len(self.movimientos)]

    def _account_move_write(self, ids, valores) -> bool:
        (movimiento,) = [m for m in self.movimientos.values() if m["id"] in ids]
        borrar, *lineas = valores["invoice_line_ids"]
        assert borrar == [5, 0, 0]
        movimiento.update(valores, invoice_line_ids=lineas)
        return True

    def _exigir_abierta(self, clave) -> None:
        if clave in self.cerradas:
            raise OdooValidacion("account.move", "It was closed from Pricing")

    def _account_move_pricing_cerrar(self, clave, nota) -> str:
        """As the addon: see `pricing_cerrar` and `arca.may_close`."""
        if self.addon_viejo:
            raise OdooMetodoInexistente("account.move.pricing_cerrar", "does not exist")
        m = self.movimientos.get(clave, {"estado": "inexistente"})
        if self.mandando:
            return "ocupada"
        if m["estado"] == "emitida" or (m["estado"] == "incierta" and not m.get("resuelta")):
            return m["estado"]
        self.cerradas.add(clave)
        return "cerrada"

    def _account_move_action_post(self, ids) -> None:
        """The button in Odoo."""
        (clave,) = [c for c, m in self.movimientos.items() if m["id"] in ids]
        self._account_move_pricing_emitir(clave, self.ambiente)

    def _account_move_pricing_estado(self, clave) -> dict:
        m = self.movimientos.get(clave)
        if clave in self.cerradas and (m is None or m["estado"] != "emitida"):
            return {"estado": "cerrada", "ambiente": self.ambiente}
        if m is None:
            return {"estado": "inexistente", "ambiente": self.ambiente}
        lineas = [linea[2] for linea in m["invoice_line_ids"]]
        netos = [
            Decimal(str(li["quantity"]))
            * Decimal(str(li["price_unit"]))
            * (1 - Decimal(str(li.get("discount", 0))) / 100)
            for li in lineas
        ]
        total = sum(n * (1 + IVA[li["tax_ids"][0][2][0]] / 100) for n, li in zip(netos, lineas, strict=True))
        emitida = m["estado"] == "emitida"
        return {
            "estado": m["estado"],
            "ambiente": m.get("ambiente", self.ambiente),
            "id": m["id"],
            "huella": m.get("pricing_huella"),
            "mensaje": m.get("mensaje"),
            "numero": m.get("numero"),
            "tipo": "1",
            "letra": "A",
            "fecha": "2026-12-23",
            "moneda": "ARS",
            "cotizacion": m["pricing_cotizacion"],
            "neto": float(sum(netos)),
            "total": round(float(total), 2),
            "cae": "86000000000001" if emitida else None,
            "cae_vence": "2027-01-02" if emitida else None,
            "qr": "https://www.afip.gob.ar/fe/qr/?p=e30=" if emitida else None,
        }

    def _account_move_pricing_borrador(self, clave, contenido) -> dict:
        estado = self._account_move_pricing_estado(clave)
        if estado["estado"] not in ("inexistente", "borrador", "rechazada") or (
            estado.get("huella") == contenido["huella"]
        ):
            return estado
        impuestos = {float(iva): codigo for codigo, iva in IVA.items()}
        self.partner = {
            "l10n_latam_identification_type_id": CATALOGO[
                "l10n_latam.identification.type", "l10n_ar_afip_code", contenido["documento_tipo"]
            ],
            "vat": contenido["documento"],
            "l10n_ar_afip_responsibility_type_id": CATALOGO[
                "l10n_ar.afip.responsibility.type", "code", contenido["condicion"]
            ],
        }
        valores = {
            "move_type": "out_invoice",
            "journal_id": CATALOGO["account.journal", "l10n_ar_afip_pos_number", contenido["punto_venta"]],
            "partner_id": CATALOGO["res.partner", "pricing_cust_id", contenido["pricing_cust_id"]],
            "currency_id": CATALOGO["res.currency", "name", contenido["moneda"]],
            "invoice_currency_rate": 1 / contenido["cotizacion"],
            "pricing_cotizacion": contenido["cotizacion"],
            "pricing_clave": clave,
            "pricing_huella": contenido["huella"],
            "ref": contenido["referencia"] or False,
            "invoice_line_ids": [
                [
                    0,
                    0,
                    {
                        "product_id": self.productos[r["item_id"]],
                        "name": r["descripcion"],
                        "quantity": r["cantidad"],
                        "price_unit": r["precio"],
                        **({"discount": r["descuento"]} if r["descuento"] else {}),
                        "tax_ids": [[6, 0, [impuestos[r["iva"]]]]],
                    },
                ]
                for r in contenido["renglones"]
            ],
        }
        if estado["estado"] == "inexistente":
            self._account_move_create([valores])
        else:
            self.movimientos[clave].update(valores)
        return self._account_move_pricing_estado(clave)

    def _account_move_pricing_emitir(self, clave, ambiente) -> dict:
        if ambiente != self.ambiente:
            raise OdooValidacion("account.move.pricing_emitir", "Nothing was sent to ARCA")
        self._exigir_abierta(clave)
        m = self.movimientos[clave]
        if self.al_mandar:
            self.mandando = True
            self.al_mandar()
            self.mandando = False
        if m["estado"] == "incierta":  # asks ARCA for the lost one
            m.update(estado="emitida")
        elif m["estado"] != "emitida":
            if self.arca == "rechaza":
                m.update(estado="rechazada", mensaje="10015: DocNro invalido")
                raise OdooValidacion("account.move.pricing_emitir", "AFIP Validation Error. 10015: DocNro invalido")
            self.emitidas += 1
            m.update(numero=f"00001-{self.emitidas:08d}", estado="emitida", mensaje=None, ambiente=self.ambiente)
            if self.arca == "calla":
                m.update(estado="incierta")
                raise OdooValidacion("account.move.pricing_emitir", "AFIP Validation Error. timed out")
        return self._account_move_pricing_estado(clave)

    def _account_move_pricing_acreditar(self, clave, origen, motivo) -> int:
        if clave not in self.movimientos:
            if self.movimientos.get(origen, {}).get("estado") != "emitida":
                raise OdooValidacion("account.move.pricing_acreditar", "Only an issued invoice can be credited.")
            copia = {**self.movimientos[origen], "id": len(self.movimientos) + 1, "estado": "borrador"}
            self.movimientos[clave] = {**copia, "pricing_huella": None, "motivo": motivo}
        return self.movimientos[clave]["id"]

    def _account_move_pricing_pdf(self, clave) -> str:
        if self.movimientos[clave]["estado"] != "emitida":
            raise OdooValidacion("account.move.pricing_pdf", "The invoice was not issued: it has no PDF.")
        return base64.b64encode(b"%PDF-demo").decode()


@pytest.fixture()
def odoo(monkeypatch: pytest.MonkeyPatch) -> FakeOdoo:
    fake = FakeOdoo()
    monkeypatch.setattr(facturas, "identidad_sistema", lambda: Identidad(7, "clave-de-prueba-no-real"))
    monkeypatch.setattr(facturas, "cliente", lambda: fake)
    return fake


SOLD = [r.item_id for r in FACTURA.renglones]


def _sin_respuesta(metodo: str) -> dict[str, Exception]:
    return {f"{M}.{metodo}": OdooNoResponde(f"{M}.{metodo}", "connection error (ReadTimeout)")}


def test_an_invoice_is_created_issued_and_read(odoo) -> None:
    comprobante = facturas.emitir(FACTURA)

    assert (comprobante.numero, comprobante.cae, comprobante.total) == (
        "00001-00000001",
        "86000000000001",
        Decimal("297.25"),
    )
    assert (comprobante.fecha, comprobante.cae_vence) == (date(2026, 12, 23), date(2027, 1, 2))
    movimiento = odoo.movimientos["PED-1"]
    assert (movimiento["journal_id"], movimiento["partner_id"], movimiento["currency_id"]) == (8, 40, 19)
    assert [linea[2]["product_id"] for linea in movimiento["invoice_line_ids"]] == [101, 102]
    assert [linea[2]["tax_ids"] for linea in movimiento["invoice_line_ids"]] == [[[6, 0, [71]]], [[6, 0, [72]]]]
    assert odoo.partner == {
        "l10n_latam_identification_type_id": 4,
        "vat": "20000000001",
        "l10n_ar_afip_responsibility_type_id": 11,
    }
    assert odoo.timeouts[f"{M}.pricing_emitir"] == facturas.TIMEOUT_ARCA
    assert facturas.consultar("PED-1") == comprobante
    assert facturas.pdf("PED-1") == b"%PDF-demo"


def test_the_same_clave_returns_the_same_invoice(odoo) -> None:
    primera = facturas.emitir(FACTURA)
    odoo.llamadas.clear()
    igual = replace(FACTURA, total=Decimal("297.250"))

    assert facturas.emitir(igual) == primera
    assert odoo.llamadas == [f"{M}.pricing_estado"]


@pytest.mark.parametrize("metodo", ["pricing_estado", "create", "pricing_emitir"])
@pytest.mark.parametrize("cuando", ["antes", "despues"])
def test_a_lost_answer_is_uncertain_and_the_retry_issues_only_one(odoo, metodo, cuando) -> None:
    setattr(odoo, cuando, _sin_respuesta(metodo))
    with pytest.raises(FacturaIncierta):
        facturas.emitir(FACTURA)

    assert facturas.emitir(FACTURA).numero == "00001-00000001"
    assert (len(odoo.movimientos), odoo.emitidas) == (1, 1)


def test_when_arca_does_not_answer_it_is_uncertain_until_it_is_recovered(odoo) -> None:
    odoo.arca = "calla"
    with pytest.raises(FacturaIncierta, match="timed out"):
        facturas.emitir(FACTURA)
    with pytest.raises(FacturaIncierta):
        facturas.consultar("PED-1")
    with pytest.raises(ClaveReutilizada):
        facturas.emitir(replace(FACTURA, referencia="otra cosa"))

    assert facturas.emitir(FACTURA).numero == "00001-00000001"
    assert odoo.emitidas == 1


def test_a_draft_changed_after_its_answer_was_lost_is_uncertain_never_not_issued(odoo) -> None:
    """Somebody changed the amount in Odoo: the addon refuses to go on, but ARCA may have approved it."""
    odoo.arca = "calla"
    with pytest.raises(FacturaIncierta):
        facturas.emitir(FACTURA)
    odoo.movimientos["PED-1"]["invoice_line_ids"][0][2]["price_unit"] = 500.0
    cambiada = OdooValidacion(f"{M}.pricing_emitir", "it was changed since")
    odoo.antes = {f"{M}.pricing_emitir": cambiada}
    with pytest.raises(FacturaIncierta, match="changed since"):
        facturas.emitir(FACTURA)


def test_a_server_failure_while_issuing_is_not_taken_for_a_refusal(odoo) -> None:
    odoo.antes = {f"{M}.pricing_emitir": OdooError(f"{M}.pricing_emitir", "Odoo Server Error")}
    odoo.despues = {}
    estado = odoo._account_move_pricing_estado
    odoo._account_move_pricing_estado = lambda clave: {
        **estado(clave),
        **({"estado": "incierta"} if f"{M}.pricing_emitir" in odoo.llamadas else {}),
    }
    with pytest.raises(FacturaIncierta):
        facturas.emitir(FACTURA)


def test_when_the_outcome_cannot_be_read_either_it_is_uncertain(odoo) -> None:
    odoo.arca = "calla"
    original = odoo._account_move_pricing_emitir

    def emitir(clave, ambiente):
        odoo.antes = _sin_respuesta("pricing_estado")
        return original(clave, ambiente)

    odoo._account_move_pricing_emitir = emitir
    with pytest.raises(FacturaIncierta):
        facturas.emitir(FACTURA)


def test_a_rejected_invoice_is_corrected_with_the_same_clave(odoo) -> None:
    odoo.arca = "rechaza"
    with pytest.raises(FacturaNoEmitida, match="10015") as error:
        facturas.emitir(FACTURA)
    assert error.value.por_arca is True
    assert facturas.consultar("PED-1") is None

    odoo.arca = "aprueba"
    corregida = replace(FACTURA, renglones=FACTURA.renglones[:1], total=Decimal(242))
    assert facturas.emitir(corregida).total == Decimal(242)
    assert (len(odoo.movimientos), odoo.emitidas) == (1, 1)


def test_two_calls_at_once_share_one_draft(odoo) -> None:
    """Both saw no document; the other one created it first."""
    facturas.emitir(FACTURA)
    odoo.movimientos["PED-1"]["estado"] = "borrador"
    odoo.emitidas = 0
    estado, respuestas = odoo._account_move_pricing_estado, [{"estado": "inexistente", "ambiente": "homologation"}]
    odoo._account_move_pricing_estado = lambda clave: respuestas.pop() if respuestas else estado(clave)

    assert facturas.emitir(FACTURA).numero == "00001-00000001"
    assert len(odoo.movimientos) == 1


def test_a_clave_already_issued_is_refused_for_other_content(odoo) -> None:
    facturas.emitir(FACTURA)
    with pytest.raises(ClaveReutilizada):
        facturas.emitir(replace(FACTURA, renglones=FACTURA.renglones[:1], total=Decimal(242)))


def test_a_total_that_differs_from_pricing_is_never_sent(odoo) -> None:
    with pytest.raises(FacturaNoEmitida, match="297.25"):
        facturas.emitir(replace(FACTURA, total=Decimal("300.00")))
    assert f"{M}.pricing_emitir" not in odoo.llamadas


@pytest.mark.parametrize(
    ("cambio", "mensaje"),
    [
        ({"receptor": Receptor(999, "CUIT", "20000000001", "IVA Responsable Inscripto")}, "cliente 999"),
        ({"receptor": Receptor(501, "CUIT", "20000000001", "algo raro")}, "algo raro"),
        ({"renglones": (Renglon(3, "x", Decimal(1), Decimal(1), Decimal(21)),)}, "3"),
        ({"renglones": (Renglon(1, "x", Decimal(1), Decimal(1), Decimal(27)),)}, "27 %"),
        ({"moneda": "EUR", "cotizacion": Decimal(1300)}, "EUR"),
    ],
)
def test_missing_data_is_said_before_creating_anything(odoo, cambio, mensaje) -> None:
    with pytest.raises(FacturaNoEmitida, match=mensaje) as error:
        facturas.emitir(replace(FACTURA, **cambio))
    assert (error.value.por_arca, odoo.movimientos) == (False, {})


def test_a_dollar_invoice_carries_pesos_per_dollar_and_odoo_its_own_rate(odoo) -> None:
    facturas.emitir(replace(FACTURA, moneda="USD", cotizacion=Decimal(1250)))
    movimiento = odoo.movimientos["PED-1"]
    assert (movimiento["currency_id"], movimiento["pricing_cotizacion"]) == (2, 1250.0)
    assert movimiento["invoice_currency_rate"] == pytest.approx(0.0008)


@pytest.mark.parametrize(
    "cambio",
    [
        {"moneda": "USD"},
        {"cotizacion": Decimal(1250)},
        {"moneda": "USD", "cotizacion": Decimal(0)},
        {"renglones": ()},
        {"clave": " "},
        {"renglones": (Renglon(1, "x", Decimal(0), Decimal(1), Decimal(21)),)},
    ],
)
def test_an_impossible_invoice_cannot_be_built(cambio) -> None:
    with pytest.raises(ValueError):
        replace(FACTURA, **cambio)


def test_a_credit_note_is_issued_once(odoo) -> None:
    facturas.emitir(FACTURA)
    odoo.despues = _sin_respuesta("pricing_acreditar")
    with pytest.raises(FacturaIncierta):
        facturas.acreditar("NC-1", "PED-1", "Devolución", SOLD)

    nota = facturas.acreditar("NC-1", "PED-1", "Devolución", SOLD)

    assert nota == facturas.acreditar("NC-1", "PED-1", "Devolución", SOLD)
    assert (nota.clave, nota.numero, odoo.emitidas) == ("NC-1", "00001-00000002", 2)


def test_the_clave_of_an_invoice_is_not_used_for_its_credit_note(odoo) -> None:
    facturas.emitir(FACTURA)
    with pytest.raises(ClaveReutilizada):
        facturas.acreditar("PED-1", "PED-1", "Devolución", SOLD)


def test_two_credit_calls_at_once_share_one_note(odoo) -> None:
    facturas.emitir(FACTURA)
    odoo.despues = {f"{M}.pricing_acreditar": OdooValidacion(f"{M}.pricing_acreditar", "repeated key")}
    assert facturas.acreditar("NC-1", "PED-1", "Devolución", SOLD).numero == "00001-00000002"
    assert odoo.emitidas == 2


def test_only_an_issued_invoice_is_credited(odoo) -> None:
    with pytest.raises(FacturaNoEmitida, match="issued"):
        facturas.acreditar("NC-1", "PED-1", "Devolución", SOLD)


@pytest.mark.parametrize("ambiente", ["production", None])
def test_nothing_is_done_while_odoo_is_in_another_arca(odoo, ambiente) -> None:
    facturas.emitir(FACTURA)
    odoo.ambiente = ambiente
    otra = replace(FACTURA, clave="PED-2")
    odoo.llamadas.clear()
    for llamada in (lambda: facturas.emitir(otra), lambda: facturas.acreditar("NC-1", "PED-1", "Devolución", SOLD)):
        with pytest.raises(AmbienteInesperado, match="homologation"):
            llamada()
    assert set(odoo.llamadas) == {f"{M}.pricing_estado"}
    assert (list(odoo.movimientos), odoo.emitidas) == (["PED-1"], 1)


def test_an_invoice_of_the_other_arca_is_never_taken_for_issued(odoo, monkeypatch) -> None:
    """A test CAE, once Pricing and Odoo are in production."""
    facturas.emitir(FACTURA)
    odoo.ambiente = "production"
    monkeypatch.setattr(facturas.settings, "ODOO_ARCA_AMBIENTE", "production")
    for llamada in (
        lambda: facturas.emitir(FACTURA),
        lambda: facturas.consultar("PED-1"),
        lambda: facturas.pdf("PED-1"),
    ):
        with pytest.raises(AmbienteInesperado):
            llamada()


def test_a_trial_product_is_never_credited_in_the_real_arca(odoo, monkeypatch) -> None:
    odoo.ambiente = "production"
    monkeypatch.setattr(facturas.settings, "ODOO_ARCA_AMBIENTE", "production")
    facturas.emitir(FACTURA)
    with pytest.raises(FacturaNoEmitida, match="producto de prueba"):
        facturas.acreditar("NC-1", "PED-1", "Devolución", [*SOLD, FIRST_TRIAL_ITEM])
    assert (list(odoo.movimientos), odoo.emitidas) == (["PED-1"], 1)
    assert facturas.acreditar("NC-1", "PED-1", "Devolución", SOLD).ambiente == "production"


def test_a_trial_product_is_credited_in_homologation(odoo) -> None:
    facturas.emitir(_with_a_trial_product("PED-9"))
    assert facturas.acreditar("NC-9", "PED-9", "Devolución", [FIRST_TRIAL_ITEM]).ambiente == "homologation"


def _with_a_trial_product(clave: str) -> Factura:
    trial = replace(FACTURA.renglones[0], item_id=FIRST_TRIAL_ITEM)
    return replace(FACTURA, clave=clave, renglones=(trial, FACTURA.renglones[1]))


def test_a_trial_product_never_reaches_the_real_arca(odoo, monkeypatch) -> None:
    odoo.ambiente = "production"
    monkeypatch.setattr(facturas.settings, "ODOO_ARCA_AMBIENTE", "production")
    with pytest.raises(FacturaNoEmitida, match="producto de prueba"):
        facturas.emitir(_with_a_trial_product("PED-9"))
    assert (odoo.movimientos, odoo.emitidas) == ({}, 0)
    assert facturas.emitir(FACTURA).ambiente == "production"


def test_a_draft_with_a_trial_product_made_before_production_is_not_sent(odoo, monkeypatch) -> None:
    trial = _with_a_trial_product("PED-9")
    odoo.arca = "rechaza"
    with pytest.raises(FacturaNoEmitida):
        facturas.emitir(trial)
    odoo.arca, odoo.ambiente = "aprueba", "production"
    monkeypatch.setattr(facturas.settings, "ODOO_ARCA_AMBIENTE", "production")
    with pytest.raises(FacturaNoEmitida, match="producto de prueba"):
        facturas.emitir(trial)
    assert odoo.emitidas == 0


def test_a_trial_product_is_invoiced_in_homologation(odoo) -> None:
    assert facturas.emitir(_with_a_trial_product("PED-9")).ambiente == "homologation"


def test_odoo_changing_of_arca_in_the_middle_sends_nothing(odoo) -> None:
    crear = odoo._account_move_create

    def create(valores):
        odoo.ambiente = "production"
        return crear(valores)

    odoo._account_move_create = create
    with pytest.raises(AmbienteInesperado):
        facturas.emitir(FACTURA)
    assert odoo.emitidas == 0


@pytest.mark.parametrize("metodo", ["res.partner.write", f"{M}.write"])
def test_a_datum_odoo_refuses_is_not_issued_and_says_why(odoo, metodo) -> None:
    odoo.arca = "rechaza"
    with pytest.raises(FacturaNoEmitida):
        facturas.emitir(FACTURA)
    odoo.antes = {metodo: OdooValidacion(metodo, "The CUIT is not valid")}
    otra = replace(FACTURA, receptor=replace(FACTURA.receptor, documento="20000000002"))
    with pytest.raises(FacturaNoEmitida, match="CUIT is not valid") as error:
        facturas.emitir(otra)
    assert (error.value.por_arca, odoo.emitidas) == (False, 0)


def test_the_operators_own_problem_is_not_the_invoices(odoo) -> None:
    odoo.antes = {f"{M}.pricing_emitir": OdooPermiso(f"{M}.pricing_emitir", "no access")}
    with pytest.raises(OdooPermiso):
        facturas.emitir(FACTURA)


def test_no_pdf_before_it_is_issued(odoo) -> None:
    odoo.arca = "rechaza"
    with pytest.raises(FacturaNoEmitida):
        facturas.emitir(FACTURA)
    with pytest.raises(FacturaNoEmitida, match="PDF"):
        facturas.pdf("PED-1")


def test_one_given_for_free_goes_with_its_price_and_100_off(odoo) -> None:
    free = Renglon(2, "Gastos de envío", Decimal(1), Decimal(0), Decimal(21), Decimal("7024.79"))
    factura = replace(FACTURA, renglones=(FACTURA.renglones[0], free), total=Decimal("242.00"))
    assert facturas.emitir(factura).total == Decimal("242.00")
    lines = [ln for _, _, ln in odoo.movimientos[factura.clave]["invoice_line_ids"]]
    assert [(ln["price_unit"], ln.get("discount")) for ln in lines] == [(100.0, None), (7024.79, 100.0)]
    charged = replace(free, precio_neto=Decimal(1))
    with pytest.raises(ValueError):
        replace(factura, renglones=(charged,))


def test_what_was_already_sent_keeps_its_fingerprint() -> None:
    """The invoices in Odoo were marked before `waived_price` existed: another one would refuse to go on with them."""
    content = asdict(FACTURA)
    for line in content["renglones"]:
        assert line.pop("waived_price") is None

    def simple(value: object) -> str:
        return f"{value.normalize():f}" if isinstance(value, Decimal) else str(value)

    before = hashlib.sha256(json.dumps(content, sort_keys=True, default=simple).encode()).hexdigest()
    assert FACTURA.huella() == before


# --- With the key of the person who asked for it ------------------------------------------------------------------

PERSONA = Identidad(31, "clave-de-persona-no-real")


@pytest.mark.parametrize("moneda", [{}, {"moneda": "USD", "cotizacion": Decimal(1200)}])
def test_a_person_makes_the_same_draft_as_the_system_operator(odoo, moneda) -> None:
    regalado = Renglon(1, "Envío demo", Decimal(1), Decimal(0), Decimal(21), waived_price=Decimal("80"))
    pedida = replace(FACTURA, renglones=(*FACTURA.renglones, regalado), referencia="Venta demo", **moneda)
    facturas.emitir(pedida)
    del_sistema, cliente_del_sistema = odoo.movimientos.pop("PED-1"), dict(odoo.partner)
    odoo.quienes.clear()

    facturas.emitir(pedida, PERSONA)

    de_la_persona = odoo.movimientos["PED-1"]
    assert de_la_persona == {**del_sistema, "numero": de_la_persona["numero"]}
    assert odoo.partner == cliente_del_sistema
    assert odoo.quienes == [("pricing_estado", 31), ("pricing_borrador", 31), ("pricing_emitir", 31)]


def test_whoever_repeats_it_gets_the_same_one(odoo) -> None:
    odoo.despues = _sin_respuesta("pricing_emitir")
    with pytest.raises(FacturaIncierta):
        facturas.emitir(FACTURA, PERSONA)
    otra = facturas.emitir(FACTURA, Identidad(32, "otra-no-real"))
    assert facturas.emitir(FACTURA) == otra == facturas.emitir(FACTURA, PERSONA)
    assert odoo.emitidas == 1


@pytest.mark.parametrize("cuando", ["antes", "despues"])
def test_a_person_whose_draft_got_no_answer_does_not_repeat_it(odoo, cuando) -> None:
    setattr(odoo, cuando, _sin_respuesta("pricing_borrador"))
    with pytest.raises(FacturaIncierta):
        facturas.emitir(FACTURA, PERSONA)
    facturas.emitir(FACTURA, PERSONA)
    assert (len(odoo.movimientos), odoo.emitidas) == (1, 1)


def test_a_person_corrects_a_refused_one_with_the_same_clave(odoo) -> None:
    odoo.arca = "rechaza"
    with pytest.raises(FacturaNoEmitida) as rechazo:
        facturas.emitir(FACTURA, PERSONA)
    assert rechazo.value.por_arca
    odoo.arca = "aprueba"
    corregida = replace(FACTURA, renglones=FACTURA.renglones[:1], total=Decimal("242"))
    assert facturas.emitir(corregida, PERSONA).total == Decimal("242")
    assert len(odoo.movimientos) == 1


def test_a_person_credits_and_closes(odoo) -> None:
    facturas.emitir(FACTURA, PERSONA)
    facturas.acreditar("NC-1", "PED-1", "Demo", SOLD, PERSONA)
    assert facturas.cerrar("PED-9", "Demo", PERSONA) is None
    assert facturas.consultar("PED-1", PERSONA) is not None
    assert {uid for _, uid in odoo.quienes} == {31}
    with pytest.raises(facturas.FacturaCerrada):
        facturas.emitir(replace(FACTURA, clave="PED-9"), PERSONA)
