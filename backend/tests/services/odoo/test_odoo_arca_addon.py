"""The addon `pricing_bridge_invoice`: an invoice is never issued twice, whatever ARCA answers or does not. ARCA is
simulated with pyafipws's `WSFEv1` interface; every document and number is invented."""

from __future__ import annotations

import base64
import importlib.util
import json
import sys
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any, Optional

import pytest

_PATH = Path(__file__).resolve().parents[4] / "odoo_addons" / "pricing_bridge_invoice" / "arca.py"
_spec = importlib.util.spec_from_file_location("pricing_bridge_invoice_arca", _PATH)
arca = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(arca)


class Arca:
    """The service: it numbers one series and refuses any number that is not the next one."""

    def __init__(self) -> None:
        self.emitidos: dict[int, dict] = {}
        self.caida = False
        self.perder_respuesta = False
        self.perder_pedido = False
        self.demorado: Optional[dict] = None  # a request that ARCA has not processed yet
        self.rechazar: Optional[str] = None
        self.doble_envio = False  # the HTTP library repeats the request by itself

    def procesar(self, factura: dict) -> tuple[str, str, str]:
        """(result, CAE, message)"""
        if self.rechazar:
            return "R", "", self.rechazar
        if int(factura["cbt_desde"]) != len(self.emitidos) + 1:
            return "R", "", "10016: El numero o fecha del comprobante no se corresponde con el proximo a autorizar"
        self.emitidos[int(factura["cbt_desde"])] = dict(factura)
        return "A", f"8600000000{len(self.emitidos):04d}", ""


class Ws:
    """What `connect()` returns. As pyafipws with exceptions off: a failure is left in `Excepcion`."""

    def __init__(self, servicio: Arca) -> None:
        self.servicio, self.Reprocesar = servicio, True
        self.factura: dict[str, Any] = {}
        self._limpiar()

    def _limpiar(self) -> None:
        self.Excepcion = self.ErrMsg = self.Obs = self.CAE = self.Vencimiento = self.Resultado = ""

    def CompUltimoAutorizado(self, tipo: str, pos: int) -> Optional[str]:
        self._limpiar()
        if self.servicio.caida:
            self.Excepcion = "timed out"
            return None
        return str(len(self.servicio.emitidos))

    def CompConsultar(self, tipo: str, pos: int, numero: int) -> None:
        self._limpiar()
        if self.servicio.caida:
            self.Excepcion = "timed out"
            return
        if numero not in self.servicio.emitidos:
            self.ErrMsg = "602: No existen datos en nuestros registros"
            return
        self.factura = dict(self.servicio.emitidos[numero], nro_doc=int(self.servicio.emitidos[numero]["nro_doc"]))
        self.CAE, self.Vencimiento = f"8600000000{numero:04d}", "20270102"

    def CAESolicitar(self) -> Optional[str]:
        self._limpiar()
        servicio = self.servicio
        if servicio.perder_pedido:
            servicio.perder_pedido, servicio.demorado = False, dict(self.factura)
            self.Excepcion = "timed out"
            return None
        if servicio.doble_envio:
            servicio.procesar(self.factura)
        resultado, cae, mensaje = servicio.procesar(self.factura)
        if servicio.perder_respuesta:
            servicio.perder_respuesta = False
            self.Excepcion = "timed out"
            return None
        self.Resultado, self.CAE, self.Obs = resultado, cae, mensaje
        return cae


class Odoo:
    """The order the addon does things in: settle what is pending, then send, writing each request down."""

    def __init__(self, servicio: Arca) -> None:
        self.servicio = servicio
        self.pedidos: list[dict] = []
        self.caes: dict[str, str] = {}
        self.cotizacion: Optional[float] = None
        self.caerse = False  # Odoo dies after ARCA's approval and before the CAE is saved
        self.entre_medio = lambda: None  # what happens in ARCA between asking the last number and sending

    def _abrir(self, clave: str):
        def abrir(pedido: dict) -> int:
            self.pedidos.append({**pedido, "clave": clave, "estado": arca.OPEN})
            return len(self.pedidos) - 1

        return abrir

    def _cerrar(self, i: int, estado: str, mensaje: str) -> None:
        self.pedidos[i].update(estado=estado, mensaje=mensaje)
        if estado == arca.ISSUED:
            for otro in self.pedidos:
                if otro["number"] == self.pedidos[i]["number"] and otro["estado"] in arca.PENDING:
                    otro["estado"] = arca.NOT_ISSUED

    def emitir(self, clave: str, **cambios) -> Optional[str]:
        pendientes = [
            {**p, "state": p["estado"]}
            for p in self.pedidos
            if p["estado"] in arca.PENDING or (p["estado"] == arca.ISSUED and p["clave"] not in self.caes)
        ]
        esperado = None
        if pendientes:
            resultados, esperado = arca.settle(Ws(self.servicio), "6", 1, pendientes)
            for pedido, estado, comprobante in resultados:
                next(p for p in self.pedidos if p["number"] == pedido["number"] and p["estado"] == pedido["state"])[
                    "estado"
                ] = estado
                if comprobante:
                    self.caes[pedido["clave"]] = comprobante["cae"]
        if clave in self.caes:
            return self.caes[clave]
        ws = Ws(self.servicio)
        numero = len(self.servicio.emitidos) + 1
        ws.factura = _factura(numero, **cambios)
        arca.guard(ws, self.cotizacion, esperado, self._abrir(clave), self._cerrar)
        self.entre_medio()
        ws.CAESolicitar()
        if self.caerse:
            self.caerse = False
            return None
        if ws.Resultado == "A":
            self.caes[clave] = ws.CAE
        return self.caes.get(clave)


def _factura(numero: int, **cambios) -> dict:
    return {
        "cbt_desde": numero,
        "tipo_cbte": "6",
        "punto_vta": 1,
        "tipo_doc": "80",
        "nro_doc": "20000000001",
        "fecha_cbte": "20261223",
        "moneda_id": "PES",
        "moneda_ctz": 1.0,
        "imp_total": "121.00",
        "imp_neto": "100.00",
        "imp_iva": "21.00",
        **cambios,
    }


@pytest.fixture()
def servicio() -> Arca:
    return Arca()


@pytest.fixture()
def odoo(servicio: Arca) -> Odoo:
    return Odoo(servicio)


def test_an_answered_invoice_leaves_nothing_pending(servicio, odoo) -> None:
    assert odoo.emitir("a") and odoo.emitir("b")
    assert [p["estado"] for p in odoo.pedidos] == [arca.ISSUED] * 2
    assert len(servicio.emitidos) == 2


def test_an_approval_that_got_lost_is_recovered_and_not_repeated(servicio, odoo) -> None:
    servicio.perder_respuesta = True
    assert odoo.emitir("a") is None
    assert odoo.pedidos[0]["estado"] == arca.OPEN

    assert odoo.emitir("a") == "86000000000001"
    assert len(servicio.emitidos) == 1


def test_an_approval_that_odoo_did_not_get_to_save_is_recovered(servicio, odoo) -> None:
    odoo.caerse = True
    assert odoo.emitir("a") is None
    assert odoo.pedidos[0]["estado"] == arca.ISSUED

    assert odoo.emitir("a") == "86000000000001"
    assert len(servicio.emitidos) == 1


@pytest.mark.parametrize("emitidos", [0, 1])
def test_an_approved_number_is_never_given_up_for_lost(servicio, emitidos) -> None:
    """ARCA approved it: neither other data nor a missing number may end in sending it again."""
    pedido = {**arca.as_request(_factura(1)), "state": arca.ISSUED}
    if not emitidos:
        with pytest.raises(arca.NoAnswer):
            arca.settle(Ws(servicio), "6", 1, [pedido])
        return
    servicio.procesar(_factura(1, imp_total="999.00"))
    (resultado,), _ = arca.settle(Ws(servicio), "6", 1, [pedido])
    assert resultado[1] == arca.ISSUED


@pytest.mark.parametrize(
    ("cae", "ocupada", "pedidos", "esperado"),
    [
        (None, False, [], "borrador"),
        (None, False, [arca.ABSENT], "incierta"),  # its number was free, but it may still arrive
        (None, False, [arca.SOLVED], "incierta"),
        (None, False, [arca.REJECTED], "rechazada"),
        (None, False, [arca.REJECTED, arca.NOT_ISSUED], "rechazada"),
        (None, False, [arca.REJECTED, arca.ABSENT], "incierta"),  # the one before it may still arrive
        (None, False, [arca.NOT_ISSUED, arca.REJECTED], "borrador"),
        (None, False, [arca.OPEN], "incierta"),
        (None, False, [arca.ISSUED], "incierta"),
        ("86000000000001", False, [arca.ISSUED], "incierta"),  # saved after this call began: the next one reads it
        (None, True, [], "incierta"),
    ],
)
def test_what_is_known_of_an_invoice_without_cae(cae, ocupada, pedidos, esperado) -> None:
    assert arca.outcome(cae, ocupada, pedidos) == esperado


def test_a_request_that_never_arrived_is_sent_again(servicio, odoo) -> None:
    servicio.perder_pedido = True
    assert odoo.emitir("a") is None

    assert odoo.emitir("a") == "86000000000001"
    assert len(servicio.emitidos) == 1
    assert [p["estado"] for p in odoo.pedidos] == [arca.NOT_ISSUED, arca.ISSUED]


def test_the_next_invoice_of_the_series_recovers_the_lost_one(servicio, odoo) -> None:
    """The same customer, day and amounts: only the number tells them apart."""
    servicio.perder_respuesta = True
    odoo.emitir("a")

    assert odoo.emitir("b") == "86000000000002"
    assert odoo.caes == {"a": "86000000000001", "b": "86000000000002"}
    assert odoo.emitir("a") == "86000000000001"
    assert len(servicio.emitidos) == 2


@pytest.mark.parametrize("cambios", [{}, {"imp_total": "242.00", "imp_neto": "200.00", "imp_iva": "42.00"}])
def test_a_request_that_arca_processes_late_is_never_doubled(servicio, odoo, cambios) -> None:
    """The worst moment: after it was found missing and just before it is sent again, even with other content."""
    servicio.perder_pedido = True
    odoo.emitir("a")
    odoo.entre_medio = lambda: servicio.procesar(servicio.demorado)

    assert odoo.emitir("a", **cambios) is None  # refused with 10016: not taken as a rejection
    assert odoo.pedidos[1]["estado"] == arca.OPEN

    odoo.entre_medio = lambda: None
    assert odoo.emitir("a", **cambios) == "86000000000001"
    assert len(servicio.emitidos) == 1


def test_nothing_is_sent_while_arca_cannot_say_what_became_of_the_last_one(servicio, odoo) -> None:
    servicio.perder_respuesta = True
    odoo.emitir("a")
    servicio.caida = True

    with pytest.raises(arca.NoAnswer):
        odoo.emitir("b")
    assert len(odoo.pedidos) == 1


def test_a_rejection_is_final_and_keeps_the_reason(servicio, odoo) -> None:
    servicio.rechazar = "10015: DocNro invalido"
    assert odoo.emitir("a") is None
    assert (odoo.pedidos[0]["estado"], odoo.pedidos[0]["mensaje"]) == (arca.REJECTED, "10015: DocNro invalido")

    servicio.rechazar = None
    assert odoo.emitir("a") == "86000000000001"


def test_a_refused_date_is_a_rejection_and_its_message_is_kept(servicio) -> None:
    """ARCA uses 10016 for the number and for the date: with the number still free, it is the date."""
    servicio.rechazar = "10016: El numero o fecha del comprobante no se corresponde con el proximo a autorizar"
    cierres: list[tuple] = []
    ws = Ws(servicio)
    ws.factura = _factura(1)
    arca.guard(ws, None, None, lambda pedido: 7, lambda *cierre: cierres.append(cierre))
    ws.CAESolicitar()
    assert cierres == [(7, arca.REJECTED, servicio.rechazar)]
    assert (ws.Resultado, ws.Obs) == ("R", servicio.rechazar)  # what BCentral shows


def test_a_request_repeated_by_the_http_library_is_recovered(servicio, odoo) -> None:
    servicio.doble_envio = True
    assert odoo.emitir("a") is None
    assert odoo.pedidos[0]["estado"] == arca.OPEN

    servicio.doble_envio = False
    assert odoo.emitir("a") == "86000000000001"
    assert len(servicio.emitidos) == 1


def test_a_number_issued_outside_is_not_taken_for_ours(servicio, odoo) -> None:
    servicio.perder_pedido = True
    odoo.emitir("a")
    servicio.procesar(_factura(1, nro_doc="27000000006"))

    assert odoo.emitir("a") == "86000000000002"
    assert [p["estado"] for p in odoo.pedidos] == [arca.NOT_ISSUED, arca.ISSUED]


def test_the_number_to_send_must_be_the_one_that_was_checked(servicio) -> None:
    ws = Ws(servicio)
    ws.factura = _factura(2)
    arca.guard(ws, None, 1, lambda pedido: pytest.fail("nothing may be written down"), lambda *a: None)
    with pytest.raises(arca.NumberMoved):
        ws.CAESolicitar()
    assert servicio.emitidos == {}


def test_a_foreign_invoice_goes_with_pesos_per_unit_and_pesos_are_untouched(servicio, odoo) -> None:
    odoo.emitir("pesos")
    odoo.cotizacion = 1234.5
    odoo.emitir("dolares", moneda_id="DOL", moneda_ctz=0.0)
    assert [servicio.emitidos[n]["moneda_ctz"] for n in (1, 2)] == [1.0, 1234.5]


def test_an_identical_older_invoice_is_never_reused(servicio) -> None:
    ws = Ws(servicio)
    arca.guard(ws, None, None, lambda pedido: 0, lambda *a: None)
    assert ws.Reprocesar is False


def test_the_qr_keeps_everything_but_the_rate() -> None:
    datos = {"ver": 1, "importe": 121.0, "moneda": "DOL", "ctz": 0.00083, "codAut": 86000000000001}
    url = "https://www.afip.gob.ar/fe/qr/?p=" + base64.b64encode(json.dumps(datos).encode()).decode()

    base, p = arca.qr_with(url, ctz=1234.5).split("?p=")

    assert base == "https://www.afip.gob.ar/fe/qr/"
    assert json.loads(base64.b64decode(p)) == {**datos, "ctz": 1234.5}


# --- Which ARCA -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("configured", "allowed"),
    [
        (None, None),  # BCentral takes production in these first three
        ("", None),
        ("homologacion", None),
        ("production", None),
        ("production", "homologation"),
        ("homologation", "production"),
        ("production", "Production"),
        ("test", "test"),
    ],
)
def test_nothing_is_sent_unless_both_switches_say_the_same_known_environment(configured, allowed) -> None:
    with pytest.raises(arca.WrongEnvironment):
        arca.environment(configured, allowed)


def test_homologation_needs_no_switch_and_production_needs_both() -> None:
    assert arca.environment("homologation", None) == arca.HOMOLOGATION
    assert arca.environment("production", "production") == arca.PRODUCTION


HOMO = "https://wswhomo.afip.gov.ar/wsfev1/service.asmx?WSDL"
PROD = "https://servicios1.afip.gov.ar/wsfev1/service.asmx?WSDL"


@pytest.mark.parametrize(
    ("environment", "kind", "url"),
    [
        ("homologation", "production", PROD),
        ("homologation", "homologation", PROD),
        ("homologation", "homologation", None),
        ("production", "homologation", HOMO),
        ("production", "production", HOMO),
    ],
)
def test_a_connection_to_the_other_arca_is_refused(environment, kind, url) -> None:
    with pytest.raises(arca.WrongEnvironment):
        arca.check_connection(environment, kind, url)
    arca.check_connection("homologation", "homologation", HOMO)
    arca.check_connection("production", "production", PROD)


# --- What a credit note has to say ----------------------------------------------------------------------------------

FACTURA_B = {"type": 6, "pos": 1, "number": 7}
DNI = (96, 20000000)


def _credito(**cambios) -> dict:
    asociada = {"tipo": "6", "pto_vta": 1, "nro": "00000007", "cuit": "30000000007", "fecha": "20261201"}
    base = _factura(1, tipo_cbte="8", tipo_doc="96", nro_doc="20000000", cbtes_asoc=[asociada])
    return {**base, **cambios}


def test_a_credit_note_with_its_invoices_letter_customer_and_link_is_sent() -> None:
    arca.check(_credito(), DNI, FACTURA_B)
    arca.check(_factura(1), (80, 20000000001), None)


@pytest.mark.parametrize(
    "cambios",
    [
        {"tipo_cbte": "3"},  # the customer is registered for VAT now: Odoo makes it an A
        {"tipo_doc": "80", "nro_doc": "20200000001"},
        {"cbtes_asoc": []},
        {"cbtes_asoc": [], "periodo_cbtes_asoc": {"fecha_desde": "20261201", "fecha_hasta": "20261223"}},
        {"periodo_cbtes_asoc": {"fecha_desde": "20261201", "fecha_hasta": "20261223"}},
        {"cbtes_asoc": [{"tipo": "7", "pto_vta": 1, "nro": "00000007"}]},  # a debit note with the same number
        {"cbtes_asoc": [{"tipo": "6", "pto_vta": 1, "nro": "00000008"}]},
    ],
)
def test_a_credit_note_that_differs_from_its_invoice_is_never_sent(servicio, cambios) -> None:
    ws = Ws(servicio)
    ws.factura = _credito(**cambios)
    escritos: list[dict] = []
    arca.guard(ws, None, None, lambda p: escritos.append(p), lambda *a: None, lambda f: arca.check(f, DNI, FACTURA_B))
    with pytest.raises(arca.Mismatch):
        ws.CAESolicitar()
    assert (servicio.emitidos, escritos) == ({}, [])


def test_a_credit_note_without_an_invoice_is_never_sent() -> None:
    with pytest.raises(arca.Mismatch):
        arca.check(_credito(), DNI, None)


def test_an_invoice_for_another_customer_is_never_sent() -> None:
    with pytest.raises(arca.Mismatch):
        arca.check(_factura(1), DNI, None)


# --- The foreign currency fix, with stand-ins for Odoo and for BCentral's `compute_taxes` ---------------------------


class _Filas(list):
    def filtered(self, condicion) -> "_Filas":
        return _Filas(fila for fila in self if condicion(fila))

    @property
    def tax_id(self) -> set:
        return {fila.tax_id for fila in self}


@pytest.fixture()
def factura_odoo(monkeypatch: pytest.MonkeyPatch):
    """The addon's `account.move` over a base that fills the VAT as BCentral does: in pesos."""

    class Campos:
        def __getattr__(self, nombre: str):
            return lambda *a, **k: None

    class Base:
        def compute_taxes(self) -> None:
            for fila, linea in zip(self.move_tax_ids, self.line_ids, strict=True):
                fila.tax_amount = linea.credit

        def write(self, valores: dict) -> dict:
            return valores

    api = SimpleNamespace(model=lambda f: f, ondelete=lambda **k: lambda f: f, constrains=lambda *campos: lambda f: f)
    modulos = {
        "odoo": {
            "_": lambda t, *a: t % a if a else t,
            "api": api,
            "fields": Campos(),
            "models": SimpleNamespace(Model=Base),
        },
        "odoo.exceptions": {"UserError": type("UserError", (Exception,), {})},
        "odoo.modules": {"__path__": []},
        "odoo.modules.module": {"get_manifest": lambda nombre: {}},
        "qrcode": {},
        "pbi_demo": {"__path__": [], "arca": arca},
        "pbi_demo.models": {"__path__": []},
    }
    for nombre, contenido in modulos.items():
        modulo = ModuleType(nombre)
        modulo.__dict__.update(contenido)
        monkeypatch.setitem(sys.modules, nombre, modulo)
    spec = importlib.util.spec_from_file_location(
        "pbi_demo.models.account_move", _PATH.parent / "models" / "account_move.py"
    )
    addon = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(addon)

    def armar(moneda: str, cotizacion: float) -> Any:
        factura = addon.AccountMove()
        factura.ensure_one = lambda: None
        factura.state, factura.move_type, factura.pricing_cotizacion = "draft", "out_invoice", 0.0
        factura.currency_id, factura.company_id = moneda, SimpleNamespace(currency_id="ARS")
        factura.invoice_currency_rate, factura.env = 1 / cotizacion, SimpleNamespace(context={})
        factura.move_tax_ids = _Filas(SimpleNamespace(tax_id=iva, tax_amount=0.0) for iva in ("21", "10.5"))
        factura.line_ids = _Filas(
            SimpleNamespace(tax_line_id=iva, credit=monto * cotizacion, amount_currency=-monto)
            for iva, monto in (("21", 21.0), ("10.5", 5.25))
        )
        return factura

    return armar


@pytest.mark.parametrize(("moneda", "cotizacion"), [("USD", 1200.0), ("ARS", 1.0)])
def test_the_vat_is_in_the_invoices_own_currency(factura_odoo, moneda, cotizacion) -> None:
    factura = factura_odoo(moneda, cotizacion)
    factura.compute_taxes()
    assert [fila.tax_amount for fila in factura.move_tax_ids] == [21.0, 5.25]


def test_the_rate_for_arca_is_pesos_per_unit(factura_odoo) -> None:
    dolares = factura_odoo("USD", 1234.5)
    assert dolares._pricing_rate() == 1234.5
    dolares.pricing_cotizacion = 1300.0
    assert dolares._pricing_rate() == 1300.0
    assert factura_odoo("ARS", 1.0)._pricing_rate() is None


def test_asking_for_the_cae_does_not_change_the_entrys_rate(factura_odoo) -> None:
    factura = factura_odoo("USD", 1200.0)
    assert factura.write({"invoice_currency_rate": 0.5}) == {"invoice_currency_rate": 0.5}
    factura.env.context["pricing_afip_move"] = 1
    assert factura.write({"invoice_currency_rate": 0.5, "name": "x"}) == {"name": "x"}


# --- The addon over a stand-in of Odoo: which ARCA, and who may ask it ------------------------------------------------


class _Conexiones:
    """What BCentral does, written down: `login` when it asks for a connection, `connect` when it uses it."""

    def __init__(self, monkeypatch, parametros: dict[str, str], tipo: str, url: str) -> None:
        hechos = self.hechos = []

        class Company:
            def get_connection(self, servicio):
                hechos.append("login")
                return "connection"

        class Connection:
            def connect(self):
                hechos.append("connect")
                return "ws"

        class UserError(Exception):
            pass

        api = SimpleNamespace(model=lambda f: f)
        for nombre, contenido in {
            "odoo": {"_": lambda t, *a: t % a if a else t, "api": api, "models": SimpleNamespace(Model=object)},
            "odoo.exceptions": {"UserError": UserError},
            "pbi_env": {"__path__": [], "arca": arca},
            "pbi_env.models": {"__path__": []},
        }.items():
            modulo = ModuleType(nombre)
            modulo.__dict__.update(contenido)
            monkeypatch.setitem(sys.modules, nombre, modulo)

        def cargar(archivo: str) -> Any:
            ruta = _PATH.parent / "models" / f"{archivo}.py"
            spec = importlib.util.spec_from_file_location(f"pbi_env.models.{archivo}", ruta)
            modulo = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(modulo)
            return modulo

        class Env(dict):
            context: dict = {}

        config = SimpleNamespace(get_param=parametros.get)
        config.sudo = lambda: config
        self.UserError = UserError
        self.company = type("C", (cargar("res_company").ResCompany, Company), {})()
        self.company.env = Env({"ir.config_parameter": config})
        self.connection = type("A", (cargar("afipws_connection").AfipwsConnection, Connection), {})()
        self.connection.env, self.connection.company_id = Env(), self.company
        self.connection.afip_ws, self.connection.type, self.connection.afip_ws_url = "wsfe", tipo, url


@pytest.mark.parametrize(
    "parametros",
    [
        {},
        {"afip.ws.env.type": ""},
        {"afip.ws.env.type": "homologacion"},
        {"afip.ws.env.type": "production"},
        {"afip.ws.env.type": "homologation", "pricing_bridge_invoice.environment": "production"},
    ],
)
def test_arca_is_not_even_logged_into_when_the_environment_is_not_certain(monkeypatch, parametros) -> None:
    odoo = _Conexiones(monkeypatch, parametros, "production", PROD)
    for servicio in ("wsfe", "wsfex", "wsbfe"):
        with pytest.raises(odoo.UserError):
            odoo.company.get_connection(servicio)
    with pytest.raises(odoo.UserError):
        odoo.connection.connect()
    assert odoo.hechos == []


def test_a_saved_connection_of_production_is_not_used_in_homologation(monkeypatch) -> None:
    odoo = _Conexiones(monkeypatch, {"afip.ws.env.type": "homologation"}, "production", PROD)
    with pytest.raises(odoo.UserError):
        odoo.connection.connect()
    assert odoo.hechos == []


def test_homologation_connects_and_the_padron_is_left_as_it_is(monkeypatch) -> None:
    odoo = _Conexiones(monkeypatch, {"afip.ws.env.type": "homologation"}, "homologation", HOMO)
    assert (odoo.company.get_connection("wsfe"), odoo.connection.connect()) == ("connection", "ws")
    otro = _Conexiones(monkeypatch, {}, "production", "https://aws.afip.gov.ar/sr-padron")
    otro.connection.afip_ws = "ws_sr_constancia_inscripcion"
    assert (otro.company.get_connection("ws_sr_constancia_inscripcion"), otro.connection.connect()) == (
        "connection",
        "ws",
    )


@pytest.mark.parametrize(("factura", "nota"), [(1, 3), (2, 3), (6, 8), (11, 13), (51, 53), (201, 203), (206, 208)])
def test_a_credit_note_has_its_invoices_letter(factura, nota) -> None:
    assert arca.credit_note_of(factura) == nota


@pytest.mark.parametrize("tipo", [3, 8, 4])
def test_what_is_not_an_invoice_is_not_credited(tipo) -> None:
    with pytest.raises(arca.Mismatch):
        arca.credit_note_of(tipo)


# --- An invoice that changed after it was sent ------------------------------------------------------------------------

ENVIADA = {"journal_id": 8, "pos": 1, "doc_type": "1", "partner_id": 40, "currency": "PES"}
ENVIADA |= {"untaxed": 100.0, "total": 121.0}


@pytest.fixture()
def enviada(factura_odoo, monkeypatch: pytest.MonkeyPatch):
    """The invoice A 121.00 that was sent and whose answer was lost, and what is done about it from now on."""
    factura = factura_odoo("ARS", 1.0)
    factura.hechos = []
    pedido = factura.pedido = {**ENVIADA, "id": 1, "number": 5, "state": arca.OPEN, "message": ""}

    class Pedidos:
        sudo = search = lambda self, *a, **k: self
        read = lambda self, campos: [dict(pedido)]  # noqa: E731

    @contextmanager
    def cursor():
        yield None

    factura.id, factura.pricing_clave = 1, "ARS-1"
    monkeypatch.setattr(type(factura), "__iter__", lambda self: iter([self]), raising=False)
    factura.env = lambda cr: {"pricing.afip.request": Pedidos()}
    factura.journal_id = SimpleNamespace(id=8, l10n_ar_afip_pos_number=1)
    factura.l10n_latam_document_type_id = SimpleNamespace(code="1")
    factura.commercial_partner_id = SimpleNamespace(id=40)
    factura.currency_id = SimpleNamespace(l10n_ar_afip_code="PES")
    factura.amount_untaxed, factura.amount_total = 100.0, 121.0
    factura.validation_type, factura.afip_auth_code = "homologation", "86000000000001"
    factura._compute_validation_type = lambda: None
    factura.company_id = SimpleNamespace(_pricing_arca=lambda: "homologation")
    factura._pricing_cursor = factura._pricing_series = cursor
    factura._pricing_settle = lambda: factura.hechos.append("settled")
    factura._pricing_refuse_closed = lambda: None  # not closed from Pricing
    modulo = type(factura)._pricing_issue.__globals__
    monkeypatch.setitem(modulo, "get_manifest", lambda nombre: {"version": modulo["TESTED_VERSION"]})
    return factura


CAMBIOS = [
    {"l10n_latam_document_type_id": SimpleNamespace(code="6")},
    {"journal_id": SimpleNamespace(id=9, l10n_ar_afip_pos_number=1)},
    {"journal_id": SimpleNamespace(id=8, l10n_ar_afip_pos_number=7)},
    {"commercial_partner_id": SimpleNamespace(id=41)},
    {"currency_id": SimpleNamespace(l10n_ar_afip_code="DOL")},
    {"amount_total": 242.0},
    {"amount_untaxed": 110.0},
]


def test_an_invoice_sent_and_not_changed_is_settled_in_its_series(enviada) -> None:
    enviada._pricing_issue()
    assert enviada.hechos == ["settled"]


@pytest.mark.parametrize("cambio", CAMBIOS)
def test_an_invoice_changed_after_it_was_sent_is_refused_before_asking_arca(enviada, cambio) -> None:
    """Sent as an A with its answer lost, it is a B now: ARCA would see two different invoices."""
    vars(enviada).update(cambio)
    with pytest.raises(Exception, match="number 5"):
        enviada._pricing_issue()
    assert enviada.hechos == []


@pytest.mark.parametrize("cambio", CAMBIOS)
def test_the_cae_of_what_was_sent_is_not_given_to_a_changed_invoice(enviada, cambio) -> None:
    """Another invoice of the series is the one that finds out that ARCA had approved it."""
    vars(enviada).update(cambio, state="posted", exists=lambda: enviada, write=enviada.hechos.append)
    comprobante = {"number": 5, "date": "20261223", "total": 121.0, "cae": "86000000000005", "due": "20270102"}
    with pytest.raises(Exception, match="number 5"):
        enviada._pricing_recover(comprobante, {**ENVIADA, "number": 5})
    assert enviada.hechos == []


def test_an_invoice_closed_by_a_person_is_never_sent_again(enviada) -> None:
    """Not even unchanged: that person may have entered by hand the one ARCA had issued."""
    enviada.pedido.update(state=arca.SOLVED, message="demo: entered by hand")
    with pytest.raises(Exception, match="entered by hand"):
        enviada._pricing_issue()
    assert enviada.hechos == []


@pytest.mark.parametrize(
    ("error", "mensaje"), [(arca.KeyClosed("x"), "closed from Pricing"), (arca.KeyBusy("busy"), "Try again")]
)
def test_one_closed_from_pricing_is_refused_before_asking_arca(enviada, monkeypatch, error, mensaje) -> None:
    def refuse(cr, fresh, clave) -> None:
        assert clave == "ARS-1"
        raise error

    monkeypatch.setattr(arca, "refuse_closed", refuse)
    del enviada._pricing_refuse_closed
    enviada.env = SimpleNamespace(cr=None)
    enviada.afip_auth_code = False
    with pytest.raises(Exception, match=mensaje):
        enviada._pricing_issue()
    with pytest.raises(Exception, match=mensaje):
        enviada._pricing_check_key()
    assert enviada.hechos == []


def test_the_message_names_the_invoice_that_changed(enviada) -> None:
    """The one being sent may be another of the series, and Pricing shows the message for that one."""
    enviada.amount_total = 242.0
    with pytest.raises(Exception, match="ARS-1"):
        enviada._pricing_check_unchanged({**ENVIADA, "number": 5})


# (BCentral's mark on the tax group, its VAT code of ARCA, why it is refused)
IMPUESTOS = [
    ("vat", "4", None),  # 10.5 %
    ("vat", "5", None),  # 21 %
    ("vat", "6", None),  # 27 %
    (False, "5", "not marked as VAT"),
    ("withholdings", "4", "not marked as VAT"),
    ("vat", "0", "not enabled yet"),  # No Corresponde
    ("exempt", "1", "not enabled yet"),  # No Gravado
    ("exempt", "2", "not enabled yet"),  # Exento
    ("vat", "3", "not enabled yet"),  # 0 %
    ("vat", "8", "not enabled yet"),  # 5 %
    ("withholdings", False, "not enabled yet"),  # a perception
    (False, False, "not enabled yet"),
]


@pytest.mark.parametrize(("marca", "iva", "motivo"), IMPUESTOS)
@pytest.mark.parametrize("donde", ["line", "entry", "group of taxes", "with 21 %"])
def test_a_tax_arca_would_get_wrong_stops_the_invoice(enviada, marca, iva, motivo, donde) -> None:
    """BCentral sends every tax not marked as VAT as another tax, and Odoo keeps no entry of the ones with no amount."""

    class Impuestos(set):
        def filtered(self, condicion) -> "Impuestos":
            return Impuestos(impuesto for impuesto in self if condicion(impuesto))

        def __or__(self, otros) -> "Impuestos":
            return Impuestos({*self, *otros})

        @property
        def children_tax_ids(self) -> "Impuestos":
            return Impuestos(hijo for impuesto in self for hijo in impuesto.children)

    class Impuesto(SimpleNamespace):
        __hash__ = object.__hash__

    class Enviada(Exception):
        pass

    def enviar() -> None:
        raise Enviada

    grupo = SimpleNamespace(tax_type=marca, l10n_ar_vat_afip_code=iva)
    impuesto = Impuesto(name="Demo", children=(), amount_type="percent", tax_group_id=grupo)
    varios = Impuesto(amount_type="group", tax_group_id=None, children=[impuesto] if donde == "group of taxes" else ())
    veintiuno = Impuesto(
        name="21",
        children=(),
        amount_type="percent",
        tax_group_id=SimpleNamespace(tax_type="vat", l10n_ar_vat_afip_code="5"),
    )
    of_line = {"line": {impuesto}, "with 21 %": {veintiuno, impuesto}}.get(donde, set())
    of_entry = {"entry": {impuesto}, "with 21 %": {veintiuno}}.get(donde, set())
    enviada.invoice_line_ids = SimpleNamespace(tax_ids=Impuestos({varios, *of_line}))
    enviada.line_ids = SimpleNamespace(tax_line_id=Impuestos(of_entry))
    enviada.afip_auth_code, enviada.invoice_date = False, "2026-12-24"
    pedidos = enviada.env

    class Entorno:
        flush_all = staticmethod(enviar)  # the step right before sending

        def __call__(self, cr):
            return pedidos(cr)

    enviada.env = Entorno()
    if motivo is None:
        with pytest.raises(Enviada):
            enviada._pricing_issue()
    else:
        with pytest.raises(Exception, match=f"Nothing was sent to ARCA.*Demo.*{motivo}"):
            enviada._pricing_issue()


@pytest.fixture()
def en_otro_diario(enviada):
    """The same invoice in a journal that does not ask WSFE, and BCentral's own way of posting it."""
    clase = type(enviada)
    clase.__iter__ = lambda self: iter([self])
    clase.__sub__ = lambda self, otras: self
    clase.filtered = lambda self, condicion: [m for m in self if condicion(m)]
    for metodo in ("action_post", "do_pyafipws_request_cae"):
        setattr(clase.__bases__[0], metodo, lambda self, metodo=metodo: self.hechos.append(metodo))
    pedidos = enviada.env

    class Entorno:
        context: dict = {}

        def __call__(self, cr):
            return pedidos(cr)

    enviada.env, enviada.afip_auth_code = Entorno(), False
    enviada.journal_id = SimpleNamespace(
        id=9, l10n_ar_afip_pos_number=3, l10n_ar_afip_pos_system="FEERCEL", afip_ws="wsfex"
    )
    return enviada


ACCIONES = ["action_post", "do_pyafipws_request_cae", "_pricing_unlink_unresolved"]


@pytest.mark.parametrize("accion", ACCIONES)
@pytest.mark.parametrize("diario", [9, 8])  # moved to another one, or its own one was set up again
def test_an_unanswered_invoice_does_not_go_out_through_another_journal(en_otro_diario, accion, diario) -> None:
    en_otro_diario.journal_id.id = diario
    with pytest.raises(Exception, match="ARCA"):
        getattr(en_otro_diario, accion)()
    assert en_otro_diario.hechos == []


@pytest.mark.parametrize("accion", ACCIONES[:2])
@pytest.mark.parametrize("cambio", [{"afip_auth_code": "86000000000001"}, {"move_type": "in_invoice"}, {}])
def test_every_other_document_is_posted_as_always(en_otro_diario, accion, cambio) -> None:
    vars(en_otro_diario).update(cambio)
    if not cambio:
        en_otro_diario._pricing_unresolved = lambda ambientes: []
    getattr(en_otro_diario, accion)()
    assert en_otro_diario.hechos == [accion]


@pytest.mark.parametrize("respuesta", ["libre", "cerrada", "emitida", "ocupada", "incierta", "publicada"])
def test_only_a_free_key_is_written_down_as_closed_and_its_draft_cancelled(
    factura_odoo, monkeypatch, respuesta
) -> None:
    escrito: list = []
    tabla = SimpleNamespace(create=escrito.append)
    tabla.sudo = lambda: tabla

    class Env(dict):
        cr = SimpleNamespace(execute=lambda *a: None, fetchone=lambda: (1,))
        su = True  # who may call it: the addon's own tests
        flush_all = staticmethod(lambda: None)

    move = factura_odoo("ARS", 1.0)
    move.env, move.check_access, move._pricing_cursor = Env({"pricing.closed.key": tabla}), lambda op: None, None
    borrador = SimpleNamespace(state="draft", button_cancel=lambda: escrito.append("cancelled"))
    move.browse = lambda i: borrador
    move.search = lambda domain: SimpleNamespace(_pricing_same_company=lambda: None)  # the addon's own tests
    monkeypatch.setattr(arca, "may_close", lambda cr, fresh, clave: (respuesta, 5))

    libre = respuesta == "libre"
    assert move.pricing_cerrar("demo-1", " No está ") == ("cerrada" if libre else respuesta)
    cerrada = {"clave": "demo-1", "move_id": 5, "note": "No está"}
    assert escrito == (["cancelled", cerrada] if libre else [])


# --- One a person looked up in ARCA -----------------------------------------------------------------------------------


@pytest.fixture()
def buscada(enviada, monkeypatch: pytest.MonkeyPatch):
    """The invoice sent as number 1, whose answer was lost and which was cancelled in Odoo: nothing recovers it alone."""
    servicio = Arca()
    servicio.procesar(_factura(1))
    pedido = {**ENVIADA, **arca.as_request(_factura(1)), "state": arca.OPEN, "environment": "homologation"}
    pedido |= {"total": 121.0, "message": "", "move_id": 1}
    enviada.amount_total, enviada.state, enviada.afip_auth_code = pedido["total"], "cancel", False
    conexion = SimpleNamespace(connect=lambda: Ws(servicio))
    enviada.company_id.get_connection = lambda servicio: conexion
    enviada.search = lambda dominio, limit: None
    enviada.exists = lambda: enviada
    monkeypatch.setattr(arca, "rival", lambda *a: None)
    enviada.browse = lambda i: SimpleNamespace(exists=lambda: SimpleNamespace(pricing_clave=False))
    enviada.button_draft = lambda: enviada.hechos.append("draft")
    enviada._pricing_recover = lambda comprobante, de: enviada.hechos.append(comprobante["cae"])

    class Pedido(SimpleNamespace):
        def __iter__(self):
            return iter([self])

        def sudo(self):
            return self

        def read(self, campos) -> list[dict]:
            return [{campo: vars(self)[campo] for campo in campos}]

        def write(self, valores) -> None:
            vars(self).update(valores)

    solve = _solve(monkeypatch)
    fila = Pedido(**pedido)
    movimientos = SimpleNamespace(browse=lambda i: SimpleNamespace(exists=lambda: enviada))
    env = {"account.move": movimientos}
    fila.env = type("Env", (dict,), {"su": True, "user": SimpleNamespace(login="demo")})(env)
    fila.solve = lambda *a: solve(fila, *a)
    return SimpleNamespace(pedido=fila, factura=enviada, servicio=servicio)


def _solve(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setitem(sys.modules, "pbi_demo.arca", arca)
    sys.modules["odoo.exceptions"].AccessError = type("AccessError", (Exception,), {})
    spec = importlib.util.spec_from_file_location(
        "pbi_demo.models.afip_request", _PATH.parent / "models" / "afip_request.py"
    )
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo.PricingAfipRequest.solve


@pytest.mark.parametrize("estado", [arca.OPEN, arca.ABSENT, arca.ISSUED, arca.SOLVED])
def test_one_arca_issued_gets_its_cae_from_arca(buscada, estado) -> None:
    buscada.pedido.state = estado
    buscada.pedido.solve("found in ARCA", True)
    cae = arca.voucher(Ws(buscada.servicio), buscada.pedido.doc_type, 1, 1)["cae"]
    assert buscada.factura.hechos == ["draft", cae]
    assert (buscada.pedido.state, buscada.pedido.message) == (arca.ISSUED, "demo, issued: found in ARCA")


def test_one_that_was_not_issued_is_only_written_down(buscada) -> None:
    buscada.pedido.solve("not in ARCA", False)
    assert (buscada.factura.hechos, buscada.pedido.state) == ([], arca.SOLVED)
    assert buscada.pedido.message == "demo, not issued: not in ARCA"


def test_one_issued_whose_invoice_is_gone_says_so(buscada) -> None:
    buscada.pedido.env["account.move"].browse = lambda i: SimpleNamespace(exists=lambda: None)
    buscada.pedido.solve("found in ARCA", True)
    assert buscada.pedido.state == arca.SOLVED
    assert buscada.pedido.message == "demo, issued, and its invoice is not in Odoo: found in ARCA"


@pytest.mark.parametrize(
    ("cambio", "mensaje"),
    [
        ({"number": 2}, "does not say"),  # ARCA has no such number
        ({"receiver": 27000000006}, "another voucher"),
        ({"environment": "production"}, "production"),
        ({"total": 242.0}, "it was changed since"),
        ({"state": arca.REJECTED}, "nothing to solve"),
        ({"state": arca.NOT_ISSUED}, "nothing to solve"),
    ],
)
def test_a_person_saying_it_was_issued_is_not_enough(buscada, cambio, mensaje) -> None:
    vars(buscada.pedido).update(cambio)
    antes = (buscada.pedido.state, buscada.pedido.message)
    with pytest.raises(Exception, match=mensaje):
        buscada.pedido.solve("found in ARCA", True)
    assert (buscada.factura.hechos, (buscada.pedido.state, buscada.pedido.message)) == ([], antes)


def test_a_number_that_another_invoice_may_have_is_not_given_away(buscada, monkeypatch) -> None:
    """Same customer, day and amounts: ARCA's voucher matches both, and only one of them was issued."""
    monkeypatch.setattr(arca, "rival", lambda cr, move_id, request: 77 if request["number"] == 1 else None)
    with pytest.raises(Exception, match="also sent for the invoice id 77"):
        buscada.pedido.solve("found in ARCA", True)
    assert (buscada.factura.hechos, buscada.pedido.state) == ([], arca.OPEN)


def test_an_invoice_with_another_cae_keeps_it(buscada) -> None:
    buscada.factura.afip_auth_code = "86000000000099"
    with pytest.raises(Exception, match="already has the CAE 86000000000099"):
        buscada.pedido.solve("found in ARCA", True)
    assert (buscada.factura.hechos, buscada.pedido.state) == ([], arca.OPEN)


@pytest.mark.parametrize("respuesta", [(), (None,), ("yes",)])
def test_whether_it_was_issued_has_to_be_said(buscada, respuesta) -> None:
    with pytest.raises(Exception):  # noqa: B017 - a TypeError when it is missing, Odoo's when it is not yes or no
        buscada.pedido.solve("found in ARCA", *respuesta)
    assert (buscada.factura.hechos, buscada.pedido.state) == ([], arca.OPEN)
