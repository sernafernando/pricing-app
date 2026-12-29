"""Electronic invoices and credit notes issued through Odoo (odoo-roadmap track C, slice P2).

The caller gives each document its own `clave`, and the same `clave` never issues two:

    comprobante = emitir(factura)                          # or acreditar(clave, clave_origen, motivo, item_ids)
    comprobante = consultar(clave)                         # None while it has not been issued
    contenido = pdf(clave)
    cerrar(clave, nota)                                    # a person found that it was not issued: never sent again

Two ways to fail, and what each one means:
- `FacturaIncierta`: Odoo or ARCA did not answer, so it MAY have been issued. Call again later with the same `clave` and
  the same content: it is recovered if it was issued, and issued if it was not. Never use another `clave`, and never
  invoice it elsewhere.
- `FacturaNoEmitida`: it was not issued, and the message says why (`por_arca`: ARCA refused it). It can be corrected
  and sent again with the same `clave`.

How "never twice" holds: Odoo keeps the `clave` unique, and our addon `pricing_bridge_invoice` writes each request to
ARCA down before sending it. When ARCA's answer is lost, the next attempt first asks ARCA for that number.

Which ARCA: `ODOO_ARCA_AMBIENTE`, homologation unless it is set. Odoo says in every answer which one it is in, and with
any other nothing is created, sent or returned (`AmbienteInesperado`).
A trial product (`trial_products`) is never invoiced by production's ARCA.
Foreign currency: `cotizacion` is pesos per unit and goes both to ARCA and to Odoo's accounting.
"""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal
from typing import Any, NoReturn, Optional

from app.core.config import settings
from app.models.venta_pedido import AMBIENTES_ARCA, PRODUCCION
from app.services.afip_service import (
    CONDICION_CONSUMIDOR_FINAL,
    CONDICION_EXENTO,
    CONDICION_MONOTRIBUTISTA,
    CONDICION_NO_ALCANZADO,
    CONDICION_RESPONSABLE_INSCRIPTO,
    canonical_condicion_iva,
)
from app.services.odoo.cumpleanos import identidad_sistema
from app.services.odoo.rpc import (
    Identidad,
    OdooCredencialesInvalidas,
    OdooError,
    OdooNoResponde,
    OdooPermiso,
    OdooValidacion,
    cliente,
)
from app.services.trial_products import is_trial

MOVIMIENTO = "account.move"
# Odoo asks ARCA up to three things in this call, and ARCA may be slow.
TIMEOUT_ARCA = 90.0
PESOS = "ARS"

# ARCA's codes, as Odoo's Argentine localization has them.
CODIGO_DOCUMENTO = {"CUIT": "80", "CUIL": "86", "DNI": "96"}
CODIGO_CONDICION = {
    CONDICION_RESPONSABLE_INSCRIPTO: "1",
    CONDICION_EXENTO: "4",
    CONDICION_CONSUMIDOR_FINAL: "5",
    CONDICION_MONOTRIBUTISTA: "6",
    CONDICION_NO_ALCANZADO: "15",
}
# 10.5, 21 and 27 %: the only ones the addon sends until the rest is tried with ARCA.
CODIGOS_IVA = ["4", "5", "6"]


class FacturaIncierta(RuntimeError):
    """It may have been issued: call again with the same `clave`."""


class FacturaNoEmitida(RuntimeError):
    """It was not issued. `por_arca` tells ARCA's refusal from a missing or wrong datum."""

    def __init__(self, mensaje: str, por_arca: bool = False) -> None:
        super().__init__(mensaje)
        self.por_arca = por_arca


class ClaveReutilizada(ValueError):
    """The `clave` already belongs to a document with other content, issued or maybe issued."""


class FacturaCerrada(RuntimeError):
    """A person closed this `clave` in Odoo (`cerrar`): it was not issued, and it never will be."""


class NoSeCierra(RuntimeError):
    """Odoo did not close it, and the message says why and what comes first."""


class AmbienteInesperado(RuntimeError):
    """Odoo is not in the ARCA environment Pricing expects, or this document was issued in the other one."""


@dataclass(frozen=True)
class Receptor:
    pricing_cust_id: int
    documento_tipo: str  # CUIT, CUIL or DNI
    documento: str  # digits only
    condicion_iva: str  # any label Pricing stores


@dataclass(frozen=True)
class Renglon:
    item_id: int
    descripcion: str
    cantidad: Decimal
    precio_neto: Decimal  # per unit, without VAT, in the invoice's currency
    iva: Decimal  # the rate: 21, 10.5
    # What one given for free was worth, as `precio_neto`, which is 0 (owner, 28/12: the customer sees it).
    waived_price: Optional[Decimal] = None

    def odoo_price(self) -> dict[str, float]:
        """The only place that says how a shipping given for free is printed: with its price and 100 % off."""
        if self.waived_price:
            return {"price_unit": float(self.waived_price), "discount": 100.0}
        return {"price_unit": float(self.precio_neto)}


@dataclass(frozen=True)
class Factura:
    clave: str
    receptor: Receptor
    renglones: tuple[Renglon, ...]
    total: Decimal  # with VAT: Odoo's total has to match before anything is sent
    moneda: str = PESOS
    cotizacion: Decimal = Decimal(1)  # pesos per unit of `moneda`
    referencia: Optional[str] = None

    def __post_init__(self) -> None:
        if not self.clave.strip() or not self.renglones:
            raise ValueError("an invoice needs a clave and at least one line")
        if self.cotizacion <= 0 or (self.moneda == PESOS) != (self.cotizacion == 1):
            raise ValueError("cotizacion is pesos per unit: 1 for ARS, the real rate for any other currency")
        if any(r.cantidad <= 0 or r.precio_neto < 0 for r in self.renglones):
            raise ValueError("a line needs a positive quantity and a price that is not negative")
        if any(r.waived_price and r.precio_neto for r in self.renglones):
            raise ValueError("a line given for free is not charged")

    def huella(self) -> str:
        """Identifies the content: equal amounts written differently (10, 10.00) are the same content."""

        def simple(valor: Any) -> str:
            return f"{valor.normalize():f}" if isinstance(valor, Decimal) else str(valor)

        content = asdict(self)
        for line in content["renglones"]:
            if line["waived_price"] is None:  # the ones already sent did not say it
                del line["waived_price"]
        return hashlib.sha256(json.dumps(content, sort_keys=True, default=simple).encode()).hexdigest()


@dataclass(frozen=True)
class Comprobante:
    """An issued document, as ARCA approved it."""

    clave: str
    odoo_id: int
    numero: str  # 00001-00000002
    tipo: str  # ARCA's code: 1 invoice A, 6 invoice B, 3 and 8 their credit notes
    letra: str
    fecha: date
    moneda: str
    cotizacion: Decimal
    neto: Decimal
    total: Decimal
    cae: str
    cae_vence: date
    qr: str
    ambiente: str  # which ARCA issued it


def _del_ambiente(clave: str, estado: dict[str, Any]) -> dict[str, Any]:
    ambiente, esperado = estado.get("ambiente"), settings.ODOO_ARCA_AMBIENTE
    if ambiente != esperado:
        raise AmbienteInesperado(f"{clave}: Odoo está en {ambiente or 'ningún ambiente válido'} y se espera {esperado}")
    return estado


def _codigos(receptor: Receptor) -> tuple[str, str]:
    """ARCA's codes of its document and its condition."""
    documento = CODIGO_DOCUMENTO.get(receptor.documento_tipo)
    condicion = CODIGO_CONDICION.get(canonical_condicion_iva(receptor.condicion_iva) or "")
    if documento is None or condicion is None:
        raise FacturaNoEmitida(
            f"No se puede facturar con documento {receptor.documento_tipo} y condición {receptor.condicion_iva!r}"
        )
    return documento, condicion


class _Odoo:
    """The calls of a person with their own key, or of the system operator. Resolving them raises `OdooNoConfigurado` when
    Odoo or the operator is not set."""

    def __init__(self, persona: Optional[Identidad] = None) -> None:
        self.de_una_persona = persona is not None
        self._identidad = persona or identidad_sistema()
        self._rpc = cliente()

    def llamar(self, modelo: str, metodo: str, *args: Any, timeout: Optional[float] = None, **kwargs: Any) -> Any:
        return self._rpc.execute_kw(self._identidad, modelo, metodo, args, kwargs, timeout=timeout)

    def estado(self, clave: str) -> dict[str, Any]:
        return self._vigente(clave, self.llamar(MOVIMIENTO, "pricing_estado", clave))

    def _vigente(self, clave: str, estado: dict[str, Any]) -> dict[str, Any]:
        if estado["estado"] == "cerrada":
            raise FacturaCerrada("Está cerrada en Odoo y no se emite más. Cerrala también en Pricing")
        return _del_ambiente(clave, estado)

    def unico(self, modelo: str, dominio: list, que: str) -> int:
        """The id of the only record that matches; `FacturaNoEmitida` when there is none or more than one."""
        ids = self.llamar(modelo, "search", dominio, limit=2)
        if len(ids) != 1:
            raise FacturaNoEmitida(f"{que}: {'no está' if not ids else 'está repetido'} en Odoo")
        return int(ids[0])

    # --- The draft -------------------------------------------------------------------------------------------------

    def borrador(self, factura: Factura) -> dict[str, Any]:
        """Make it, or put its content in the one that was not issued, as a person: the addon does it for them, who have
        no right over invoices."""
        documento, condicion = _codigos(factura.receptor)
        contenido = {
            "huella": factura.huella(),
            "pricing_cust_id": factura.receptor.pricing_cust_id,
            "documento_tipo": documento,
            "documento": factura.receptor.documento,
            "condicion": condicion,
            "punto_venta": settings.ODOO_PUNTO_VENTA,
            "moneda": factura.moneda,
            "cotizacion": float(factura.cotizacion),
            "referencia": factura.referencia or "",
            "renglones": [],
        }
        for r in factura.renglones:
            precio = r.odoo_price()
            contenido["renglones"].append(
                {
                    "item_id": r.item_id,
                    "descripcion": r.descripcion,
                    "cantidad": float(r.cantidad),
                    "precio": precio["price_unit"],
                    "descuento": precio.get("discount", 0.0),
                    "iva": float(r.iva),
                }
            )
        return self._vigente(factura.clave, self.llamar(MOVIMIENTO, "pricing_borrador", factura.clave, contenido))

    def _receptor(self, receptor: Receptor) -> int:
        """The customer's Odoo contact, with the fiscal data ARCA needs brought up to date."""
        documento, condicion = _codigos(receptor)
        partner_id = self.unico(
            "res.partner",
            [("pricing_cust_id", "=", receptor.pricing_cust_id)],
            f"El cliente {receptor.pricing_cust_id}",
        )
        datos = {
            "l10n_latam_identification_type_id": self.unico(
                "l10n_latam.identification.type", [("l10n_ar_afip_code", "=", documento)], receptor.documento_tipo
            ),
            "vat": receptor.documento,
            "l10n_ar_afip_responsibility_type_id": self.unico(
                "l10n_ar.afip.responsibility.type", [("code", "=", condicion)], receptor.condicion_iva
            ),
        }
        (actual,) = self.llamar("res.partner", "read", [partner_id], fields=list(datos))
        # A many2one is read as [id, name].
        if {c: v[0] if isinstance(v, list) else v for c, v in actual.items() if c in datos} != datos:
            self.llamar("res.partner", "write", [partner_id], datos)
        return partner_id

    def _productos(self, item_ids: set[int]) -> dict[int, int]:
        filas = self.llamar(
            "product.product",
            "search_read",
            [("pricing_item_id", "in", sorted(item_ids))],
            fields=["pricing_item_id"],
            context={"active_test": False},
        )
        productos = {int(fila["pricing_item_id"]): int(fila["id"]) for fila in filas}
        if faltan := sorted(item_ids - set(productos)):
            raise FacturaNoEmitida(f"Productos que no están en Odoo: {', '.join(map(str, faltan))}")
        return productos

    def _impuesto(self, iva: Decimal) -> int:
        dominio = [
            ("type_tax_use", "=", "sale"),
            ("amount_type", "=", "percent"),
            ("tax_group_id.l10n_ar_vat_afip_code", "in", CODIGOS_IVA),
            ("amount", "=", float(iva)),
        ]
        return self.unico("account.tax", dominio, f"El IVA de ventas de {iva.normalize():f} %")

    def valores(self, factura: Factura) -> dict[str, Any]:
        """The draft's fields. Also brings the customer's fiscal data in Odoo up to date."""
        productos = self._productos({r.item_id for r in factura.renglones})
        impuestos = {iva: self._impuesto(iva) for iva in {r.iva for r in factura.renglones}}
        pdv = settings.ODOO_PUNTO_VENTA
        diario = [("type", "=", "sale"), ("afip_ws", "=", "wsfe"), ("l10n_ar_afip_pos_number", "=", pdv)]
        moneda = [("name", "=", factura.moneda)]
        return {
            "move_type": "out_invoice",
            "journal_id": self.unico("account.journal", diario, f"El punto de venta {pdv}"),
            "partner_id": self._receptor(factura.receptor),
            "currency_id": self.unico("res.currency", moneda, f"La moneda {factura.moneda}"),
            "invoice_currency_rate": float(1 / factura.cotizacion),
            "pricing_cotizacion": float(factura.cotizacion),
            "pricing_clave": factura.clave,
            "pricing_huella": factura.huella(),
            "ref": factura.referencia or False,
            "invoice_line_ids": [
                [
                    0,
                    0,
                    {
                        "product_id": productos[r.item_id],
                        "name": r.descripcion,
                        "quantity": float(r.cantidad),
                        **r.odoo_price(),
                        "tax_ids": [[6, 0, [impuestos[r.iva]]]],
                    },
                ]
                for r in factura.renglones
            ],
        }


def _comprobante(clave: str, estado: dict[str, Any]) -> Comprobante:
    return Comprobante(
        clave=clave,
        odoo_id=int(estado["id"]),
        numero=estado["numero"],
        tipo=estado["tipo"],
        letra=estado["letra"],
        fecha=date.fromisoformat(estado["fecha"]),
        moneda=estado["moneda"],
        cotizacion=Decimal(str(estado["cotizacion"])),
        neto=Decimal(str(estado["neto"])),
        total=Decimal(str(estado["total"])),
        cae=estado["cae"],
        cae_vence=date.fromisoformat(estado["cae_vence"]),
        qr=estado["qr"],
        ambiente=estado["ambiente"],
    )


# The operator's own problem: it says nothing about this document, and repeating it changes nothing.
_DEL_OPERADOR = (OdooCredencialesInvalidas, OdooPermiso)


def _incierta(exc: Exception) -> NoReturn:
    raise FacturaIncierta(f"No hubo respuesta: puede haberse emitido. {exc}") from exc


def _enviar(odoo: _Odoo, clave: str) -> Comprobante:
    """Issue the draft (or recover it) and say what happened. After a failure Odoo is asked, never guessed."""
    try:
        estado = _del_ambiente(
            clave,
            odoo.llamar(MOVIMIENTO, "pricing_emitir", clave, settings.ODOO_ARCA_AMBIENTE, timeout=TIMEOUT_ARCA),
        )
        mensaje = estado.get("mensaje")
    except OdooNoResponde as exc:
        _incierta(exc)
    except _DEL_OPERADOR:
        raise
    except OdooError as exc:
        mensaje = exc.mensaje_odoo if isinstance(exc, OdooValidacion) else str(exc)
        try:
            estado = odoo.estado(clave)
        except OdooError as otra:
            _incierta(otra)
    if estado["estado"] == "emitida":
        return _comprobante(clave, estado)
    if estado["estado"] == "incierta":
        raise FacturaIncierta(mensaje or "ARCA no contestó: puede haberse emitido.")
    raise FacturaNoEmitida(mensaje or "No se emitió.", por_arca=estado["estado"] == "rechazada")


def _preparar(odoo: _Odoo, factura: Factura, estado: dict[str, Any]) -> dict[str, Any]:
    """Create the draft, or put the corrected content in the one that was not issued."""
    valores = {} if odoo.de_una_persona else odoo.valores(factura)
    try:
        if odoo.de_una_persona:
            return odoo.borrador(factura)
        if estado["estado"] == "inexistente":
            odoo.llamar(MOVIMIENTO, "create", [valores])
        else:
            lineas = [[5, 0, 0], *valores.pop("invoice_line_ids")]
            odoo.llamar(MOVIMIENTO, "write", [estado["id"]], {**valores, "invoice_line_ids": lineas})
    except OdooValidacion as exc:
        # Two calls at once: Odoo's unique key let one in, and its draft is as good as ours.
        actual = odoo.estado(factura.clave)
        if actual.get("huella") != factura.huella():
            raise FacturaNoEmitida(exc.mensaje_odoo) from exc
        return actual
    return odoo.estado(factura.clave)


def emitir(factura: Factura, persona: Optional[Identidad] = None) -> Comprobante:
    """Issue the invoice, or return it if this `clave` was already issued. Blocking (HTTP, up to a couple of minutes):
    call it off the event loop. Raises `FacturaIncierta`, `FacturaNoEmitida`, `FacturaCerrada`, `ClaveReutilizada`,
    `AmbienteInesperado`, `OdooNoConfigurado`, `OdooPermiso`, `OdooCredencialesInvalidas` or
    `OdooError` (Odoo failed before anything was sent)."""
    odoo = _Odoo(persona)
    try:
        estado = odoo.estado(factura.clave)
        if estado["estado"] in ("emitida", "incierta") and estado["huella"] != factura.huella():
            raise ClaveReutilizada(f"{factura.clave} already belongs to another document")
        if estado["estado"] == "emitida":
            return _comprobante(factura.clave, estado)
        # One that may have been issued has to be asked for: refusing it here would hide it. It
        # cannot be sent to the real ARCA either: one of homologation was already refused by `_del_ambiente`.
        if estado["estado"] != "incierta" and settings.ODOO_ARCA_AMBIENTE == PRODUCCION:
            if prueba := [r.descripcion for r in factura.renglones if is_trial(r.item_id)]:
                raise FacturaNoEmitida(f"{prueba[0]} es un producto de prueba: no se puede facturar de verdad")
        if estado.get("huella") != factura.huella():
            estado = _preparar(odoo, factura, estado)
    except OdooNoResponde as exc:
        _incierta(exc)
    except OdooValidacion as exc:  # such as a CUIT that does not exist
        raise FacturaNoEmitida(exc.mensaje_odoo) from exc
    if estado["estado"] == "incierta":
        # Whatever its draft says now, it may have been issued: only the addon can tell.
        return _enviar(odoo, factura.clave)
    if Decimal(str(estado["total"])) != factura.total:
        raise FacturaNoEmitida(f"El total en Odoo es {estado['total']} y en Pricing {factura.total}: no se envió")
    return _enviar(odoo, factura.clave)


def acreditar(
    clave: str, clave_origen: str, motivo: str, item_ids: Iterable[int], persona: Optional[Identidad] = None
) -> Comprobante:
    """Issue the credit note for the whole of an issued invoice, at the invoice's own exchange rate, or return it if
    this `clave` was already issued. `item_ids`: the products of the invoice. Raises as `emitir`."""
    odoo = _Odoo(persona)
    pedido = (MOVIMIENTO, "pricing_acreditar", clave, clave_origen, motivo)
    try:
        estado = odoo.estado(clave)
        if estado.get("huella"):  # only an invoice has it
            raise ClaveReutilizada(f"{clave} already belongs to an invoice")
        # As in `emitir`: one that was issued, or may have been, is not hidden.
        if estado["estado"] not in ("emitida", "incierta") and settings.ODOO_ARCA_AMBIENTE == PRODUCCION:
            if any(is_trial(i) for i in item_ids):
                raise FacturaNoEmitida("La factura tiene un producto de prueba: no se puede acreditar de verdad")
        try:
            odoo.llamar(*pedido)
        except OdooValidacion:
            # Two calls at once: the other one created it first, and now it is found. Any other refusal is repeated.
            odoo.llamar(*pedido)
    except OdooNoResponde as exc:
        _incierta(exc)
    except OdooValidacion as exc:
        raise FacturaNoEmitida(exc.mensaje_odoo) from exc
    return _enviar(odoo, clave)


def consultar(clave: str, persona: Optional[Identidad] = None) -> Optional[Comprobante]:
    """The document issued with this `clave`, or None. Raises `FacturaIncierta` while it may have been issued."""
    odoo = _Odoo(persona)
    estado = odoo.estado(clave)
    if estado["estado"] == "incierta":
        raise FacturaIncierta("ARCA no contestó: puede haberse emitido.")
    return _comprobante(clave, estado) if estado["estado"] == "emitida" else None


def buscar_emitida(clave: str) -> Optional[Comprobante]:
    """The document if Odoo has it issued, by either ARCA. None is not that it was not issued: Odoo may not know yet.
    Only a read, and ARCA is not asked."""
    estado = _Odoo().llamar(MOVIMIENTO, "pricing_estado", clave)
    if estado["estado"] != "emitida":
        return None
    if estado.get("ambiente") not in AMBIENTES_ARCA:
        raise AmbienteInesperado(f"{clave}: Odoo no dice qué ARCA la emitió")
    return _comprobante(clave, estado)


_NO_SE_CIERRA = {
    "ocupada": "Odoo la está mandando a ARCA en este momento, así que no se cerró. Esperá unos minutos y fijate cómo quedó.",
    "incierta": (
        "Puede haberse emitido, así que no se cerró. Avisale a Sistemas: pasales el número de la venta y qué "
        "encontraste en ARCA, y ellos lo resuelven en Odoo. Cuando te confirmen que "
        "no se emitió (o que se anuló), cerrala acá. Si te dicen que se emitió, tocá Preguntar de nuevo."
    ),
    "publicada": "En Odoo está publicada sin CAE, así que no se cerró. Primero hay que corregirla allá.",
}


def cerrar(clave: str, nota: str, persona: Optional[Identidad] = None) -> Optional[Comprobante]:
    """Close this `clave` in Odoo for good, so that nothing can send or post it any more. Safe to repeat. None: it is
    closed. An issued one is not, and is returned. Raises `NoSeCierra`; `OdooMetodoInexistente` with an addon older than
    this; and `OdooError` when it is not known: only None means closed."""
    respuesta = _Odoo(persona).llamar(MOVIMIENTO, "pricing_cerrar", clave, nota)
    if respuesta == "cerrada":
        return None
    if respuesta == "emitida" and (emitida := buscar_emitida(clave)):
        return emitida
    if respuesta in _NO_SE_CIERRA:
        raise NoSeCierra(_NO_SE_CIERRA[respuesta])
    raise OdooError(f"{MOVIMIENTO}.pricing_cerrar", "unexpected answer")


def pdf(clave: str) -> bytes:
    """The issued document as Odoo prints it, with its CAE and QR."""
    odoo = _Odoo()
    odoo.estado(clave)
    try:
        return base64.b64decode(odoo.llamar(MOVIMIENTO, "pricing_pdf", clave, timeout=TIMEOUT_ARCA))
    except OdooValidacion as exc:
        raise FacturaNoEmitida(exc.mensaje_odoo) from exc
