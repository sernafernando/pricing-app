# ruff: noqa: F811 - the fixtures of the drafts' tests are imported by name
"""Invoicing a venta por fuera (odoo-roadmap track C, P6), from the button to the marked PDF: one invoice per sale
whatever happens on the way, every reason not to, and who is told. On Postgres, with a pretend Odoo that keeps the
contract of `pricing_bridge_invoice`. Invented data."""

from __future__ import annotations

import base64
import io
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from app.core.config import settings
from app.core.secretos import SecretosNoConfigurados
from app.models.configuracion import Configuracion
from app.models.document_message import DocumentMessage
from app.models.notificacion import Notificacion
from app.models.odoo_cliente import OdooCliente
from app.models.odoo_producto import SINCRONIZADO, OdooProducto
from app.models.producto import ProductoERP
from app.models.tb_customer import TBCustomer
from app.models.trial_product import FIRST_TRIAL_ITEM, TrialProduct
from app.models.usuario import Usuario
from app.models.venta_pedido import NO_APLICA, VentaDocumento, VentaPedido
from app.services import trial_products, ventas_fuera_motivos, ventas_pedidos
from app.services import ventas_documentos_envio as envio
from app.services.odoo import clientes, facturas, on_choice, own_key
from app.services.odoo.credenciales import PERMISO_GESTIONAR, SinCredencialOdoo
from app.services.odoo.rpc import (
    Identidad,
    OdooCredencialesInvalidas,
    OdooError,
    OdooNoResponde,
    OdooPermiso,
    OdooValidacion,
)
from app.workers.handlers.odoo_invoices import OdooInvoicesHandler
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from tests.routers._pg_app import engine  # noqa: F401 - Postgres instead of the conftest's SQLite
from tests.routers.test_ventas_fuera_pedidos_postgres import (  # noqa: F401 - fixtures
    ANA,
    BETO,
    CABLE,
    CLIENTE,
    MOUSE,
    PERMISO,
    URL,
    _con_total,
    _guardar,
    _linea,
    _mensaje,
    _pedido,
    client,
    db,
    usuario,
)
from tests.services.odoo.test_odoo_facturas import FakeOdoo as _FakeOdoo

pytestmark = pytest.mark.postgres

FACTURAR = "ventas_fuera.issue_invoices"
MARCA = "PRUEBA - HOMOLOGACIÓN - SIN VALIDEZ FISCAL"
EMITIR, ACREDITAR, PDF = (f"account.move.pricing_{m}" for m in ("emitir", "acreditar", "pdf"))


class FakeOdoo(_FakeOdoo):
    def _account_move_pricing_pdf(self, clave: str) -> str:
        assert self.movimientos[clave]["estado"] == "emitida"
        hojas = PdfWriter()
        hojas.add_blank_page(595, 842)
        hojas.add_blank_page(842, 595)
        salida = io.BytesIO()
        hojas.write(salida)
        return base64.b64encode(salida.getvalue()).decode()


@pytest.fixture()
def odoo(monkeypatch: pytest.MonkeyPatch) -> FakeOdoo:
    fake = FakeOdoo()
    fake.productos = {CABLE: 101, MOUSE: 102}
    monkeypatch.setattr(facturas, "identidad_sistema", lambda: Identidad(7, "clave-de-prueba-no-real"))
    monkeypatch.setattr(facturas, "cliente", lambda: fake)
    monkeypatch.setattr(clientes, "configurado", lambda: True)
    monkeypatch.setattr(settings, "ODOO_ARCA_AMBIENTE", "homologation")
    return fake


@pytest.fixture()
def venta(client: TestClient, db: Session, usuario: Usuario, odoo: FakeOdoo) -> dict:
    """A saved draft that can be invoiced: 3 cables with 21 % and a mouse with 10.5 %, $ 1.469,82."""
    db.get(OdooCliente, CLIENTE).marcar_odoo_creado(40)
    db.add(Configuracion(clave=on_choice.SWITCH, valor=on_choice.ON, tipo="string"))
    db.flush()
    usuario._permisos_cache = {PERMISO, FACTURAR, PERMISO_GESTIONAR}
    return _guardar(client)


@pytest.fixture()
def worker(db: Session) -> Callable[..., dict[str, int]]:
    @contextmanager
    def sesion() -> Iterator[Session]:
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise

    def correr(pasaron: int = 0) -> dict[str, int]:
        """A run, `pasaron` minutes later."""
        db.execute(
            text("UPDATE ventas_documentos SET proximo_intento_el = proximo_intento_el - make_interval(mins => :m)"),
            {"m": pasaron},
        )
        db.commit()
        ctx = SimpleNamespace(stop_requested=lambda: False, deadline=datetime.now(UTC) + timedelta(minutes=4))
        return OdooInvoicesHandler(sesion=sesion).run(ctx).detail

    return correr


def _ver(client: TestClient, venta: dict) -> dict:
    r = client.get(f"{URL}/{venta['id']}/documentos")
    assert r.status_code == 200, r.text
    return r.json()


def _facturar(client: TestClient, venta: dict, **cambios):
    cuerpo = {"actualizado_el": venta["actualizado_el"], "total": venta["total"]} | cambios
    return client.post(f"{URL}/{venta['id']}/facturar", json=cuerpo)


def _ultimo(client: TestClient, venta: dict) -> dict:
    return _ver(client, venta)["documentos"][-1]


def _emitida(client: TestClient, venta: dict, worker) -> dict:
    assert _facturar(client, venta).status_code == 202
    assert worker() == {"issued": 1}
    assert worker() == {"pdf": 1}
    return _ultimo(client, venta)


# --- The whole way -----------------------------------------------------------------------------------------------


def test_from_the_button_to_the_marked_pdf(client, db, odoo, venta, worker) -> None:
    antes = _ver(client, venta)
    assert (antes["ambiente"], antes["puede_facturar"], antes["motivos"]) == ("homologation", True, [])
    assert (antes["total"], antes["documentos"]) == ("1469.82", [])
    assert antes["actualizado_el"] == venta["actualizado_el"]
    assert antes["receptor"] == {
        "nombre": "Comercio Demo SA",
        "documento_tipo": "CUIT",
        "documento": "30000000007",
        "condicion_iva": "Responsable Inscripto",
    }

    r = _facturar(client, venta)
    assert r.status_code == 202 and r.json() == _ver(client, venta)
    assert odoo.llamadas == []  # the request does not wait for ARCA
    vista = r.json()
    assert (vista["puede_facturar"], vista["motivos"]) == (False, [])
    (enviando,) = vista["documentos"]
    assert (enviando["clase"], enviando["estado"], enviando["sin_respuesta"]) == ("factura", "enviando", False)
    assert (enviando["neto"], enviando["importe_iva"], enviando["total"]) == ("1301.50", "168.32", "1469.82")
    assert client.get(f"{URL}/{venta['id']}/documentos/{enviando['id']}/pdf").status_code == 404

    assert worker() == {"issued": 1}
    assert (_ultimo(client, venta)["estado"], _ultimo(client, venta)["tiene_pdf"]) == ("emitido", False)
    assert worker() == {"pdf": 1}
    assert worker(60) == {}
    emitido = _ultimo(client, venta)
    assert emitido["ambiente"] == "homologation"
    assert {c: emitido[c] for c in ("letra", "numero", "fecha", "cae", "cae_vence", "total")} == {
        "letra": "A",
        "numero": "00001-00000001",
        "fecha": "2026-12-23",
        "cae": "86000000000001",
        "cae_vence": "2027-01-02",
        "total": "1469.82",
    }
    assert (emitido["tiene_pdf"], emitido["puede_acreditar"], emitido["creado_por"]) == (True, True, "Operador Demo")
    (movimiento,) = odoo.movimientos.values()
    assert movimiento["ref"] == f"Venta por fuera {venta['id']}"

    r = client.get(f"{URL}/{venta['id']}/documentos/{emitido['id']}/pdf")
    assert r.headers["content-type"] == "application/pdf"
    assert 'filename="PRUEBA-factura-A-00001-00000001.pdf"' in r.headers["content-disposition"]
    impreso = PdfReader(io.BytesIO(r.content))
    assert impreso.metadata.title == "PRUEBA-factura-A-00001-00000001"  # what the browser's tab says
    hojas = impreso.pages
    assert [hoja.extract_text().count(MARCA) for hoja in hojas] == [2, 2]

    pedido = db.get(VentaPedido, venta["id"])
    assert (pedido.estado, pedido.stock_estado) == ("confirmado", NO_APLICA)  # a test never discounts real stock
    (de_la_lista,) = client.get(URL).json()["pedidos"]
    assert de_la_lista["factura"] == {
        "estado": "emitido",
        "sin_respuesta": False,
        "necesita_persona": False,
        "ambiente": "homologation",
        "letra": "A",
        "numero": "00001-00000001",
        "acreditada": False,
    }
    historia = db.scalars(select(DocumentMessage.body).order_by(DocumentMessage.id)).all()
    assert historia == ["Creó la venta", "Confirmó la venta", "Se emitió la factura A 00001-00000001, de prueba"]


def test_a_credit_note_for_the_whole_invoice(client, odoo, venta, worker) -> None:
    factura = _emitida(client, venta, worker)
    ruta = f"{URL}/{venta['id']}/documentos/{factura['id']}/acreditar"
    assert client.post(ruta, json={"motivo": "  "}).status_code == 422
    r = client.post(ruta, json={"motivo": "Devolución demo"})
    assert r.status_code == 202, r.text
    nota = r.json()["documentos"][-1]
    assert (nota["clase"], nota["origen_id"], nota["motivo"]) == ("nota_credito", factura["id"], "Devolución demo")
    assert r.json()["documentos"][0]["puede_acreditar"] is False
    assert len(client.post(ruta, json={"motivo": "Otra vez"}).json()["documentos"]) == 2  # a second click
    assert (worker(), worker()) == ({"issued": 1}, {"pdf": 1})
    nota = _ultimo(client, venta)
    assert (nota["estado"], nota["numero"], nota["total"]) == ("emitido", "00001-00000002", "1469.82")
    assert (nota["puede_acreditar"], odoo.emitidas) == (False, 2)
    assert list(odoo.movimientos.values())[-1]["motivo"] == "Devolución demo"
    # What was credited is not invoiced again until the sale is opened to be corrected.
    assert (_ver(client, venta)["puede_facturar"], client.get(URL).json()["pedidos"][0]["factura"]["acreditada"]) == (
        False,
        True,
    )
    assert _facturar(client, venta).status_code == 202 and worker() == {} and odoo.emitidas == 2
    assert (
        client.post(f"{URL}/{venta['id']}/documentos/{nota['id']}/acreditar", json={"motivo": "xxx"}).status_code == 404
    )


def test_a_trial_product_is_not_credited_once_production_is_open(
    client, db, odoo, venta, worker, usuario, monkeypatch
) -> None:
    db.add(
        TrialProduct(
            item_id=FIRST_TRIAL_ITEM,
            code="PRUEBA",
            name="Monitor de prueba",
            ean="29" + "0" * 11,
            vat=21,
            cost=1,
            price=2,
        )
    )
    db.add(
        OdooProducto(
            pricing_item_id=FIRST_TRIAL_ITEM,
            odoo_product_id=103,
            odoo_template_id=103,
            estado=SINCRONIZADO,
            hash_enviado="x",
        )
    )
    db.flush()
    odoo.productos[FIRST_TRIAL_ITEM] = 103
    usuario._permisos_cache.add(trial_products.PERMISSION)
    trial = _guardar(client, lineas=[_linea("100", item_id=FIRST_TRIAL_ITEM)])
    invoice = _emitida(client, trial, worker)
    path = f"{URL}/{trial['id']}/documentos/{invoice['id']}/acreditar"
    assert client.post(path, json={"motivo": "Devolución demo"}).status_code == 202
    monkeypatch.setattr(settings, "ODOO_ARCA_AMBIENTE", "production")
    monkeypatch.setattr(ventas_fuera_motivos, "sin_habilitar", lambda: None)
    odoo.ambiente = "production"
    assert (worker(), odoo.emitidas, len(odoo.movimientos)) == ({"refused": 1}, 1, 1)
    note = db.query(VentaDocumento).filter_by(pedido_id=trial["id"], clase="nota_credito").one()
    assert note.estado == "rechazado" and "producto de prueba" in note.ultimo_error


# --- Never two ---------------------------------------------------------------------------------------------------


def test_two_clicks_are_one_invoice(client, db, odoo, venta, worker) -> None:
    for _ in range(2):
        assert _facturar(client, venta).status_code == 202
    assert _facturar(client, venta, total="1.00").status_code == 409
    assert worker() == {"issued": 1}
    assert _facturar(client, venta).status_code == 202
    worker()
    assert (odoo.emitidas, db.query(VentaDocumento).count()) == (1, 1)


def test_the_sale_changes_its_version_when_it_is_sent_and_when_it_is_reopened(client, odoo, venta, worker) -> None:
    versiones = [venta["actualizado_el"]]
    _facturar(client, venta)
    versiones.append(client.get(f"{URL}/{venta['id']}").json()["actualizado_el"])
    odoo.arca = "rechaza"
    worker()
    client.post(f"{URL}/{venta['id']}/abrir")
    versiones.append(client.get(f"{URL}/{venta['id']}").json()["actualizado_el"])
    assert versiones == sorted(set(versiones))


def test_a_sale_somebody_changed_is_not_invoiced(client, db, odoo, venta) -> None:
    assert _facturar(client, venta, total="1469.81").status_code == 409
    cuerpo = _con_total(client, _pedido(lineas=[_linea("200")])) | {"actualizado_el": venta["actualizado_el"]}
    assert client.put(f"{URL}/{venta['id']}", json=cuerpo).status_code == 200
    assert _facturar(client, venta).status_code == 409
    assert (db.query(VentaDocumento).count(), db.get(VentaPedido, venta["id"]).estado) == (0, "borrador")


def test_a_document_is_taken_by_one_worker(client, db, venta) -> None:
    _facturar(client, venta)
    (documento_id,) = db.scalars(select(VentaDocumento.id))
    ahora = datetime.now(UTC)
    assert [ventas_pedidos.apartar(db, documento_id, ahora) for _ in range(2)] == [True, False]
    # The one that took it died: 5 minutes later it is due again.
    assert ventas_pedidos.documentos_pendientes(db, ahora + timedelta(minutes=4)) == []
    assert ventas_pedidos.apartar(db, documento_id, ahora + timedelta(minutes=5))


def _muere(*args: object, **kwargs: object) -> None:
    raise SystemExit


def test_an_answer_that_cannot_be_saved_is_counted_and_somebody_is_told(
    client, db, odoo, venta, worker, monkeypatch
) -> None:
    """ARCA issued it, and Pricing fails every time it writes it down."""
    _facturar(client, venta)
    with monkeypatch.context() as roto:
        roto.setattr(envio.ventas_pedidos, "registrar_emision", lambda *a, **k: 1 / 0)
        for intento in range(1, 6):
            assert worker(16) == {"error": 1}
            documento = _ultimo(client, venta)
            assert (documento["estado"], documento["sin_respuesta"]) == ("enviando", True)
            assert documento["necesita_persona"] is (intento == 5)
    assert documento["error"] == "Pricing no pudo guardar la respuesta (ZeroDivisionError)"
    assert db.query(Notificacion).count() == 1
    assert worker(16) == {"issued": 1}
    assert (_ultimo(client, venta)["numero"], odoo.emitidas) == ("00001-00000001", 1)


def test_a_notice_that_fails_does_not_lose_the_count(client, odoo, venta, worker, monkeypatch) -> None:
    _facturar(client, venta)
    monkeypatch.setattr(envio, "crear_notificaciones_para_permisos", lambda *a, **k: 1 / 0)
    odoo.antes[EMITIR] = OdooPermiso(EMITIR, "no podés")
    assert worker() == {"unanswered": 1}
    assert _ultimo(client, venta)["sin_respuesta"] is True
    assert worker(1) == {"issued": 1}


def test_a_worker_that_dies_after_sending_finds_the_same_invoice(client, odoo, venta, worker, monkeypatch) -> None:
    _facturar(client, venta)
    with monkeypatch.context() as muere:
        muere.setattr(envio.ventas_pedidos, "registrar_emision", _muere)
        with pytest.raises(SystemExit):
            worker()
    assert (_ultimo(client, venta)["estado"], worker()) == ("enviando", {})
    assert worker(5) == {"issued": 1}
    assert (_ultimo(client, venta)["numero"], odoo.emitidas) == ("00001-00000001", 1)


def test_an_answer_lost_after_issuing_is_found_and_not_issued_again(client, odoo, venta, worker) -> None:
    _facturar(client, venta)
    odoo.despues[EMITIR] = OdooNoResponde(EMITIR, "timeout")
    assert worker() == {"unanswered": 1}
    assert "puede haberse emitido" in _ultimo(client, venta)["error"]
    assert (worker(), worker(1)) == ({}, {"issued": 1})
    assert (_ultimo(client, venta)["numero"], odoo.emitidas) == ("00001-00000001", 1)


def test_while_odoo_does_not_answer_it_is_asked_again_and_somebody_is_told(client, db, odoo, venta, worker) -> None:
    _facturar(client, venta)
    for intento, minutos in enumerate((1, 2, 4, 8, 16), start=1):
        odoo.antes[EMITIR] = OdooNoResponde(EMITIR, "timeout")
        assert worker(16) == {"unanswered": 1}
        documento = _ultimo(client, venta)
        assert (documento["estado"], documento["sin_respuesta"]) == ("enviando", True)
        assert documento["necesita_persona"] is (intento == 5)
        (de_la_lista,) = client.get(URL).json()["pedidos"]
        assert {c: de_la_lista["factura"][c] for c in ("estado", "sin_respuesta", "necesita_persona")} == {
            c: documento[c] for c in ("estado", "sin_respuesta", "necesita_persona")
        }
        falta = db.scalar(select(VentaDocumento.proximo_intento_el)) - datetime.now(UTC)
        assert timedelta(minutes=minutos - 1) < falta <= timedelta(minutes=minutos)
        assert db.query(Notificacion).count() == (intento == 5)
    aviso = db.query(Notificacion).one()
    assert f"la factura de prueba de la venta por fuera N° {venta['id']}" in aviso.mensaje
    assert "No la factures en otro lado" in aviso.mensaje
    assert worker(16) == {"issued": 1}
    assert odoo.emitidas == 1


def test_the_wait_is_never_more_than_an_hour() -> None:
    assert [envio.espera(n).total_seconds() / 60 for n in (1, 2, 3, 6, 7, 500)] == [1, 2, 4, 32, 60, 60]


# --- What a person has to solve ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "se_reintenta"),
    [(OdooPermiso(EMITIR, "no podés"), True), (OdooCredencialesInvalidas(EMITIR, "clave vencida"), True)],
)
def test_the_rights_in_odoo_are_told_at_once_and_only_once(
    client, db, odoo, venta, worker, error, se_reintenta
) -> None:
    _facturar(client, venta)
    for _ in range(3):
        odoo.antes[EMITIR] = error
        assert worker(60) == {"unanswered": 1}
        assert db.query(Notificacion).count() == 1
    assert (db.scalar(select(VentaDocumento.proximo_intento_el)) is not None) is se_reintenta
    assert worker(60) == {"issued": 1}


def test_another_arca_is_not_retried_by_itself(client, db, odoo, venta, worker) -> None:
    _facturar(client, venta)
    odoo.ambiente = "production"
    assert worker() == {"unanswered": 1}
    assert (worker(600), odoo.emitidas, db.query(Notificacion).count()) == ({}, 0, 1)
    documento = _ultimo(client, venta)
    assert (documento["estado"], documento["necesita_persona"]) == ("enviando", True)


def test_a_key_that_odoo_has_with_other_content_is_not_retried(client, db, odoo, venta, worker) -> None:
    _facturar(client, venta)
    odoo.arca = "calla"
    assert worker() == {"unanswered": 1}
    next(iter(odoo.movimientos.values()))["pricing_huella"] = "otra"
    assert (worker(5), worker(600)) == ({"unanswered": 1}, {})
    assert (_ultimo(client, venta)["necesita_persona"], db.query(Notificacion).count()) == (True, 1)


# --- Issued after it was refused or closed ------------------------------------------------------------------------


def _cerrar(client: TestClient, venta: dict, documento: dict, nota: str = "No está en ARCA"):
    return client.post(f"{URL}/{venta['id']}/documentos/{documento['id']}/cerrar", json={"nota": nota})


def _que_espera_a_alguien(client: TestClient, odoo: FakeOdoo, venta: dict, worker) -> dict:
    """ARCA did not answer, and since then Odoo has it with other content."""
    _facturar(client, venta)
    odoo.arca = "calla"
    assert worker() == {"unanswered": 1}
    movimiento = next(iter(odoo.movimientos.values()))
    movimiento.update(pricing_huella="otra", la_de_pricing=movimiento["pricing_huella"])
    assert worker(5) == {"unanswered": 1}
    odoo.arca = "aprueba"
    documento = _ultimo(client, venta)
    assert documento["necesita_persona"] is True
    return documento


def _se_resuelve_en_odoo(odoo: FakeOdoo) -> None:
    """The person who looked for it in ARCA says so there (`solve`)."""
    next(iter(odoo.movimientos.values()))["resuelta"] = True


def _emitidas(odoo: FakeOdoo) -> int:
    return sum(m["estado"] == "emitida" or bool(m.get("numero")) for m in odoo.movimientos.values())


def _se_emite_en_odoo(odoo: FakeOdoo, numero: str = "00001-00000099") -> None:
    next(iter(odoo.movimientos.values())).update(
        estado="emitida", numero=numero, cae="86000000000099", ambiente="homologation"
    )


def test_a_refused_one_that_was_issued_later_is_seen_and_told(client, db, odoo, venta, worker) -> None:
    _facturar(client, venta)
    odoo.arca = "rechaza"
    assert worker() == {"refused": 1}
    motivo = _ultimo(client, venta)["error"]
    assert (worker(9), worker(1)) == ({}, {"checked": 1})
    assert (_ultimo(client, venta)["estado"], _ultimo(client, venta)["error"]) == ("rechazado", motivo)
    assert db.query(Notificacion).count() == 0

    # The sale went back to draft meanwhile.
    assert client.post(f"{URL}/{venta['id']}/abrir").status_code == 200
    _se_emite_en_odoo(odoo)
    assert (worker(59), worker(1)) == ({}, {"issued_late": 1})
    documento = _ultimo(client, venta)
    assert (documento["estado"], documento["numero"], documento["puede_acreditar"]) == (
        "emitido",
        "00001-00000099",
        True,
    )
    aviso = db.query(Notificacion).one()
    assert (aviso.tipo, aviso.item_id) == ("odoo.factura_inesperada", venta["id"])
    assert "de prueba" in aviso.mensaje and "00001-00000099" in aviso.mensaje and "rechazada" in aviso.mensaje
    historia = db.scalars(select(DocumentMessage.body).order_by(DocumentMessage.id)).all()
    assert historia[-1] == "Se emitió la factura A 00001-00000099, de prueba. En Pricing estaba rechazada"
    assert worker() == {"pdf": 1}
    # What was invoiced is not edited.
    actual = client.get(f"{URL}/{venta['id']}").json()
    r = client.put(f"{URL}/{venta['id']}", json=_pedido() | {"actualizado_el": actual["actualizado_el"]})
    assert r.status_code == 409 and "facturada" in r.text


def test_the_checks_get_further_apart_and_end() -> None:
    esperas = [envio.espera_control(n) for n in range(1, 40)]
    assert [e.total_seconds() / 60 for e in esperas[:5]] == [10, 60, 360, 1440, 1440]
    assert esperas[32] is not None and esperas[33:] == [None] * 6
    assert timedelta(days=29) < sum(filter(None, esperas), timedelta()) < timedelta(days=31)


def test_odoo_down_does_not_change_a_refused_one(client, db, odoo, venta, worker) -> None:
    _facturar(client, venta)
    odoo.arca = "rechaza"
    assert worker() == {"refused": 1}
    antes = _ultimo(client, venta)
    odoo.antes["account.move.pricing_estado"] = OdooNoResponde("x", "timeout")
    assert worker(10) == {"checked": 1}
    assert (_ultimo(client, venta), db.query(Notificacion).count()) == (antes, 0)


def test_a_closed_one_that_is_issued_all_the_same_is_told(client, db, odoo, venta, worker) -> None:
    """Odoo refuses to send a closed one. If its number ever appears there, it is not hidden."""
    documento = _que_espera_a_alguien(client, odoo, venta, worker)
    _se_resuelve_en_odoo(odoo)
    assert _cerrar(client, venta, documento).status_code == 200
    _facturar(client, client.get(f"{URL}/{venta['id']}").json())
    assert worker() == {"issued": 1}
    _se_emite_en_odoo(odoo)
    assert worker(10) == {"pdf": 1, "issued_late": 1}
    cerrada, nueva = _ver(client, venta)["documentos"]
    assert (cerrada["estado"], nueva["estado"], cerrada["nota"]) == ("emitido", "emitido", "No está en ARCA")
    assert (cerrada["puede_acreditar"], nueva["puede_acreditar"]) == (True, True)
    mensaje = db.scalars(select(Notificacion.mensaje).order_by(Notificacion.id.desc())).first()
    assert "cerrada" in mensaje and "otra factura" in mensaje


def test_a_total_that_is_not_the_one_of_pricing_is_told(client, db, odoo, venta, worker) -> None:
    documento = _que_espera_a_alguien(client, odoo, venta, worker)
    _se_emite_en_odoo(odoo)
    next(iter(odoo.movimientos.values()))["invoice_line_ids"].pop()
    antes = db.query(Notificacion).count()
    r = _cerrar(client, venta, documento)
    (emitida,) = r.json()["documentos"]
    assert (emitida["estado"], emitida["total"] != "1469.82") == ("emitido", True)
    assert db.query(Notificacion).count() == antes + 1
    mensaje = db.scalars(select(Notificacion.mensaje).order_by(Notificacion.id.desc())).first()
    assert f"Su total es {emitida['total']} y en Pricing era 1469.82" in mensaje


# --- The way out of the one that waits for a person ----------------------------------------------------------------


def test_closing_it_lets_the_sale_be_invoiced_again(client, db, odoo, venta, worker) -> None:
    documento = _que_espera_a_alguien(client, odoo, venta, worker)
    _se_resuelve_en_odoo(odoo)
    assert documento["puede_resolver"] is True
    assert _cerrar(client, venta, documento, "  ").status_code == 422
    r = _cerrar(client, venta, documento)
    assert r.status_code == 200, r.text
    (cerrada,) = r.json()["documentos"]
    assert (cerrada["estado"], cerrada["nota"], cerrada["resuelto_por"], cerrada["puede_resolver"]) == (
        "cerrado",
        "No está en ARCA",
        "Operador Demo",
        False,
    )
    assert (r.json()["puede_facturar"], _cerrar(client, venta, documento).status_code) == (True, 409)
    assert _facturar(client, client.get(f"{URL}/{venta['id']}").json()).status_code == 202
    assert worker() == {"issued": 1}
    assert (len(odoo.movimientos), _ultimo(client, venta)["estado"]) == (2, "emitido")


def test_one_closed_after_many_attempts_is_still_looked_for(client, db, odoo, venta, worker) -> None:
    documento = _que_espera_a_alguien(client, odoo, venta, worker)
    _se_resuelve_en_odoo(odoo)
    db.execute(text("UPDATE ventas_documentos SET intentos = 200"))
    db.commit()
    assert _cerrar(client, venta, documento).status_code == 200
    assert (worker(10), worker(60), worker(360)) == ({"checked": 1},) * 3


def test_one_that_odoo_has_issued_is_not_closed(client, db, odoo, venta, worker) -> None:
    documento = _que_espera_a_alguien(client, odoo, venta, worker)
    _se_emite_en_odoo(odoo)
    next(iter(odoo.movimientos.values()))["ambiente"] = "production"  # its own, whatever is set today
    r = _cerrar(client, venta, documento)
    assert r.status_code == 200
    (emitida,) = r.json()["documentos"]
    assert (emitida["estado"], emitida["numero"], emitida["ambiente"], emitida["nota"]) == (
        "emitido",
        "00001-00000099",
        "production",
        None,
    )


@pytest.mark.parametrize(
    ("error", "texto"),
    [
        (OdooNoResponde("x", "timeout"), "Odoo no contestó"),
        (OdooCredencialesInvalidas("x", "clave vencida"), "clave vencida"),  # waiting does not fix it
        (OdooValidacion("x", "no se puede cancelar"), "no se puede cancelar"),
    ],
)
def test_without_an_answer_from_odoo_nothing_is_closed(client, odoo, venta, worker, error, texto) -> None:
    documento = _que_espera_a_alguien(client, odoo, venta, worker)
    _se_resuelve_en_odoo(odoo)
    odoo.antes["account.move.pricing_cerrar"] = error
    r = _cerrar(client, venta, documento)
    assert r.status_code == 503 and "no se cerró" in r.text and texto in r.text
    assert _ultimo(client, venta) == documento


# Closing must never end in two invoices of the same sale.


def test_one_being_sent_is_not_closed(client, db, odoo, venta, worker) -> None:
    documento = _que_espera_a_alguien(client, odoo, venta, worker)
    next(iter(odoo.movimientos.values())).update(estado="borrador", numero=None)
    db.execute(text("UPDATE ventas_documentos SET intentos = 5"))
    db.commit()
    assert client.post(f"{URL}/{venta['id']}/documentos/{documento['id']}/preguntar").status_code == 202
    respuestas = []
    odoo.al_mandar = lambda: respuestas.append(_cerrar(client, venta, documento))
    assert worker() == {"issued": 1}
    assert respuestas[0].status_code == 409 and "mandando" in respuestas[0].text
    _facturar(client, client.get(f"{URL}/{venta['id']}").json())  # it finds the one there is
    worker()
    assert [d["estado"] for d in _ver(client, venta)["documentos"]] == ["emitido"]
    assert _emitidas(odoo) == 1


def test_one_whose_answer_was_lost_is_first_solved_in_odoo(client, odoo, venta, worker) -> None:
    documento = _que_espera_a_alguien(client, odoo, venta, worker)
    r = _cerrar(client, venta, documento)
    assert r.status_code == 409 and "Avisale a Sistemas" in r.text
    assert "Cuando te confirmen que no se emitió (o que se anuló), cerrala acá" in r.text
    assert "Si te dicen que se emitió, tocá Preguntar de nuevo" in r.text
    assert _ultimo(client, venta) == documento
    _facturar(client, client.get(f"{URL}/{venta['id']}").json())
    worker(60)
    assert (len(_ver(client, venta)["documentos"]), _emitidas(odoo)) == (1, 1)


@pytest.mark.parametrize("como", ["preguntar", "cerrar"])
def test_one_solved_in_odoo_as_issued_is_recorded_as_issued(client, odoo, venta, worker, como) -> None:
    """Also with the wrong button: it is never closed."""
    documento = _que_espera_a_alguien(client, odoo, venta, worker)
    (movimiento,) = odoo.movimientos.values()
    _se_emite_en_odoo(odoo)
    if como == "preguntar":
        movimiento["pricing_huella"] = movimiento["la_de_pricing"]  # it was put back as it was
        assert client.post(f"{URL}/{venta['id']}/documentos/{documento['id']}/preguntar").status_code == 202
        assert worker() == {"issued": 1}
    else:
        assert _cerrar(client, venta, documento).status_code == 200
    assert worker() == {"pdf": 1}
    (emitida,) = _ver(client, venta)["documentos"]
    assert (emitida["estado"], emitida["numero"], emitida["puede_acreditar"]) == ("emitido", "00001-00000099", True)
    assert _emitidas(odoo) == 1


def test_a_closed_draft_cannot_be_posted_later_in_odoo(client, odoo, venta, worker) -> None:
    documento = _que_espera_a_alguien(client, odoo, venta, worker)
    (borrador,) = odoo.movimientos.values()
    borrador.update(estado="borrador", numero=None)
    assert _cerrar(client, venta, documento).status_code == 200
    with pytest.raises(OdooValidacion):
        odoo.execute_kw(None, "account.move", "action_post", ([borrador["id"]],))
    assert _facturar(client, client.get(f"{URL}/{venta['id']}").json()).status_code == 202
    assert worker() == {"issued": 1}
    assert _emitidas(odoo) == 1


def test_one_that_is_posted_without_a_cae_is_not_closed(client, odoo, venta, worker, monkeypatch) -> None:
    documento = _que_espera_a_alguien(client, odoo, venta, worker)
    monkeypatch.setattr(odoo, "_account_move_pricing_cerrar", lambda clave, nota: "publicada", raising=False)
    r = _cerrar(client, venta, documento)
    assert r.status_code == 409 and "sin CAE" in r.text
    assert _ultimo(client, venta) == documento


@pytest.mark.parametrize("respuesta", [None, True, "otra cosa"])
def test_an_unknown_answer_closes_nothing(client, odoo, venta, worker, monkeypatch, respuesta) -> None:
    documento = _que_espera_a_alguien(client, odoo, venta, worker)
    monkeypatch.setattr(odoo, "_account_move_pricing_cerrar", lambda clave, nota: respuesta, raising=False)
    assert _cerrar(client, venta, documento).status_code == 503
    assert _ultimo(client, venta) == documento


def test_with_the_old_addon_nothing_is_closed(client, odoo, venta, worker) -> None:
    documento = _que_espera_a_alguien(client, odoo, venta, worker)
    _se_resuelve_en_odoo(odoo)
    odoo.addon_viejo = True
    r = _cerrar(client, venta, documento)
    assert r.status_code == 503 and "Falta actualizar Odoo" in r.text
    assert _ultimo(client, venta) == documento


def test_closed_in_odoo_and_its_answer_lost_is_closed_again(client, db, odoo, venta, worker) -> None:
    documento = _que_espera_a_alguien(client, odoo, venta, worker)
    _se_resuelve_en_odoo(odoo)
    odoo.despues["account.move.pricing_cerrar"] = OdooNoResponde("x", "timeout")
    assert _cerrar(client, venta, documento).status_code == 503
    # Meanwhile the job asks: it is not refused, which would offer to send the same one again.
    assert worker(60) == {}  # it was waiting for a person
    assert client.post(f"{URL}/{venta['id']}/documentos/{documento['id']}/preguntar").status_code == 202
    assert worker() == {"unanswered": 1}
    espera = _ultimo(client, venta)
    assert (espera["estado"], espera["necesita_persona"]) == ("enviando", True) and "cerrada en Odoo" in espera["error"]
    aviso = db.scalars(select(Notificacion.mensaje).order_by(Notificacion.id.desc())).first()
    assert "Cerrala también en Pricing" in aviso and "No sabemos" not in aviso
    assert _cerrar(client, venta, documento).status_code == 200
    assert _emitidas(odoo) == 1  # the one lost at first, which a person solved


def test_asking_again_once_the_cause_is_fixed(client, db, odoo, venta, worker) -> None:
    _facturar(client, venta)
    odoo.ambiente = "production"
    assert (worker(), worker(600)) == ({"unanswered": 1}, {})
    documento = _ultimo(client, venta)
    odoo.ambiente = "homologation"
    ruta = f"{URL}/{venta['id']}/documentos/{documento['id']}/preguntar"
    assert client.post(ruta).status_code == 202
    assert worker() == {"issued": 1}
    assert (odoo.emitidas, client.post(ruta).status_code) == (1, 409)


def test_only_who_manages_odoo_solves_it(client, usuario, odoo, venta, worker) -> None:
    documento = _que_espera_a_alguien(client, odoo, venta, worker)
    usuario._permisos_cache = {PERMISO, FACTURAR}
    assert _ultimo(client, venta)["puede_resolver"] is False
    assert _cerrar(client, venta, documento).status_code == 403
    assert client.post(f"{URL}/{venta['id']}/documentos/{documento['id']}/preguntar").status_code == 403


def test_one_on_its_way_is_not_closed(client, odoo, venta) -> None:
    documento = _facturar(client, venta).json()["documentos"][0]
    assert (documento["puede_resolver"], documento["ambiente"]) == (False, None)
    assert _cerrar(client, venta, documento).status_code == 409


# --- Refused, and corrected --------------------------------------------------------------------------------------


def test_a_refused_invoice_is_corrected_and_sent_again_as_the_same_one(client, db, odoo, venta, worker) -> None:
    _facturar(client, venta)
    odoo.arca = "rechaza"
    assert worker() == {"refused": 1}
    vista = _ver(client, venta)
    (refused,) = vista["documentos"]
    assert (refused["estado"], vista["puede_facturar"], db.query(Notificacion).count()) == ("rechazado", True, 0)
    assert "DocNro invalido" in refused["error"]

    r = client.post(f"{URL}/{venta['id']}/abrir")
    assert (r.status_code, r.json()["estado"], r.json()["editable"]) == (200, "borrador", True)
    cuerpo = _con_total(client, _pedido(lineas=[_linea("200")])) | {"actualizado_el": r.json()["actualizado_el"]}
    corregida = client.put(f"{URL}/{venta['id']}", json=cuerpo).json()
    odoo.arca = "aprueba"
    assert _facturar(client, corregida).status_code == 202
    assert worker() == {"issued": 1}
    (documento,) = _ver(client, venta)["documentos"]
    assert (documento["id"], documento["estado"], documento["total"]) == (refused["id"], "emitido", "242.00")
    assert (len(odoo.movimientos), odoo.emitidas) == (1, 1)
    assert client.post(f"{URL}/{venta['id']}/abrir").status_code == 409


def test_a_refused_one_can_be_sent_again_as_it_is(client, odoo, venta, worker) -> None:
    _facturar(client, venta)
    odoo.arca = "rechaza"
    worker()
    odoo.arca = "aprueba"
    assert _facturar(client, venta).status_code == 409  # it was confirmed since: the page reads its version again
    assert _facturar(client, _ver(client, venta) | {"id": venta["id"]}).status_code == 202
    assert (worker(), odoo.emitidas) == ({"issued": 1}, 1)


def test_a_refused_credit_note_is_sent_again(client, odoo, venta, worker) -> None:
    factura = _emitida(client, venta, worker)
    ruta = f"{URL}/{venta['id']}/documentos/{factura['id']}/acreditar"
    odoo.arca = "rechaza"
    client.post(ruta, json={"motivo": "Devolución demo"})
    assert worker() == {"refused": 1}
    assert _ver(client, venta)["documentos"][0]["puede_acreditar"] is True
    odoo.arca = "aprueba"
    assert len(client.post(ruta, json={"motivo": "Devolución demo"}).json()["documentos"]) == 2
    assert (worker(), odoo.emitidas) == ({"issued": 1}, 2)


# --- When it cannot be invoiced ----------------------------------------------------------------------------------


def _cliente(**campos) -> Callable[[Session], None]:
    return lambda db: db.query(TBCustomer).filter_by(cust_id=CLIENTE).update(campos)


def _producto(**campos) -> Callable[[Session], None]:
    return lambda db: db.query(ProductoERP).filter_by(item_id=CABLE).update(campos)


def _sin_odoo(db: Session) -> None:
    db.query(OdooProducto).filter_by(pricing_item_id=CABLE).delete()


def _sin_llegar(db: Session) -> None:
    db.execute(text("UPDATE odoo_clientes SET odoo_partner_id = NULL, odoo_estado = 'pendiente'"))


def _sin_condicion(db: Session) -> None:
    db.query(OdooCliente).update({"condicion_fiscal": None})


@pytest.mark.parametrize(
    ("romper", "texto", "de"),
    [
        (_sin_llegar, "se está pasando a Odoo", "cust_id"),
        (_cliente(cust_inactive=True), "está inactivo", "cust_id"),
        (_cliente(cust_name=" "), "no tiene nombre", "cust_id"),
        (_cliente(cust_taxnumber=""), "no tiene documento", "cust_id"),
        (_cliente(cust_taxnumber="30-00000000-1"), "documento del cliente está mal", "cust_id"),
        (_cliente(cust_taxnumber="20123456"), "necesita CUIT", "cust_id"),
        (_sin_condicion, "condición de IVA", "cust_id"),
        (_sin_odoo, "Cable demo: Todavía no está en Odoo", "item_id"),
        (_producto(activo=False), "Cable demo: Está dado de baja", "item_id"),
        (_producto(iva=5.0), "Cable demo: Su IVA todavía no está habilitado", "item_id"),
        (lambda db: db.execute(text("UPDATE ventas_pedido_lineas SET iva = 2.5")), "Su IVA todavía", "item_id"),
    ],
)
def test_what_is_missing_is_said_and_nothing_is_sent(client, db, odoo, venta, romper, texto, de) -> None:
    romper(db)
    db.commit()
    db.expire_all()
    vista = _ver(client, venta)
    assert vista["puede_facturar"] is False
    motivo = vista["motivos"][0]
    assert texto in motivo["texto"] and motivo[de] == {"cust_id": CLIENTE, "item_id": CABLE}[de]
    r = _facturar(client, venta, total=vista["total"])
    assert r.status_code == 422 and texto in _mensaje(r)
    assert (db.query(VentaDocumento).count(), db.get(VentaPedido, venta["id"]).estado) == (0, "borrador")


def test_with_the_pass_to_odoo_off_it_is_said_in_plain_words(client, db, odoo, venta) -> None:
    db.get(Configuracion, on_choice.SWITCH).valor = "apagada"
    _sin_llegar(db)
    db.query(OdooCliente).update({"origen": "backfill"})  # chosen, not created from Pricing
    _sin_odoo(db)
    db.commit()
    db.expire_all()
    vista = _ver(client, venta)
    assert vista["puede_facturar"] is False
    assert [m["texto"] for m in vista["motivos"]] == [f"Cliente: {on_choice.OFF}", f"Cable demo: {on_choice.OFF}"]


def test_a_customer_that_arrives_while_it_is_read_is_no_reason(client, db, odoo, venta, monkeypatch) -> None:
    _sin_llegar(db)
    db.commit()
    db.expire_all()
    monkeypatch.setattr(on_choice, "customer_notice", lambda *_: None)
    assert _ver(client, venta)["motivos"] == []


def test_what_broke_after_the_button_is_refused_before_sending(client, db, odoo, venta, worker) -> None:
    _facturar(client, venta)
    _cliente(cust_inactive=True)(db)
    assert worker() == {"refused": 1}
    assert (_ultimo(client, venta)["error"], odoo.movimientos) == ("El cliente está inactivo.", {})


def test_one_that_was_issued_is_found_even_if_its_customer_broke_since(client, db, odoo, venta, worker) -> None:
    _facturar(client, venta)
    odoo.despues[EMITIR] = OdooNoResponde(EMITIR, "timeout")
    assert worker() == {"unanswered": 1}
    _cliente(cust_inactive=True)(db)
    assert worker(5) == {"issued": 1}
    assert odoo.emitidas == 1


@pytest.mark.parametrize("ambiente", ["production", "testing"])
def test_only_in_homologation(client, db, odoo, venta, worker, monkeypatch, ambiente) -> None:
    _facturar(client, venta)
    monkeypatch.setattr(settings, "ODOO_ARCA_AMBIENTE", ambiente)
    assert (worker(), odoo.llamadas) == ({"held": 1}, [])  # said by the job, not hidden
    db.query(VentaDocumento).delete()
    db.commit()
    vista = _ver(client, venta)
    assert (vista["ambiente"], vista["puede_facturar"]) == (ambiente, False)
    assert "solo en pruebas" in vista["motivos"][0]["texto"]
    assert _facturar(client, vista | {"id": venta["id"]}).status_code == 422


def test_without_odoo_nothing_is_offered_nor_tried(client, odoo, venta, worker, monkeypatch) -> None:
    _facturar(client, venta)
    monkeypatch.setattr(clientes, "configurado", lambda: False)
    assert (worker(), odoo.llamadas) == ({"held": 1}, [])


# --- The PDF -----------------------------------------------------------------------------------------------------


def test_only_the_pdf_is_asked_again(client, odoo, venta, worker) -> None:
    _facturar(client, venta)
    worker()
    for error in (OdooError(PDF, "wkhtmltopdf"), OdooValidacion(PDF, "no PDF")):
        odoo.antes[PDF] = error
        assert worker(5) == {"without_pdf": 1}
        documento = _ultimo(client, venta)
        assert (documento["estado"], documento["error"], documento["necesita_persona"]) == ("emitido", None, False)
    assert worker(5) == {"pdf": 1}
    assert (_ultimo(client, venta)["tiene_pdf"], odoo.llamadas.count(EMITIR)) == (True, 1)


def test_a_pdf_that_cannot_be_marked_is_not_kept(client, odoo, venta, worker, monkeypatch) -> None:
    _facturar(client, venta)
    worker()
    monkeypatch.setattr(odoo, "_account_move_pricing_pdf", lambda clave: base64.b64encode(b"<html>").decode())
    assert worker() == {"without_pdf": 1}
    assert _ultimo(client, venta)["tiene_pdf"] is False


# --- Who ---------------------------------------------------------------------------------------------------------


def test_loading_sales_does_not_include_invoicing_them(client, usuario, odoo, venta, worker) -> None:
    factura = _emitida(client, venta, worker)
    usuario._permisos_cache = {PERMISO}
    assert _facturar(client, venta).status_code == 403
    ruta = f"{URL}/{venta['id']}/documentos/{factura['id']}"
    assert client.post(f"{ruta}/acreditar", json={"motivo": "Devolución"}).status_code == 403
    vista = _ver(client, venta)
    assert (vista["puede_facturar"], vista["documentos"][0]["puede_acreditar"]) == (False, False)
    assert client.get(f"{ruta}/pdf").status_code == 200
    # Correcting is loading: the permission that edits the sale, and not the one that invoices.
    usuario._permisos_cache = {FACTURAR}
    assert client.post(f"{URL}/{venta['id']}/abrir").status_code == 403
    assert [client.get(f"{URL}/{venta['id']}/documentos").status_code, client.get(f"{ruta}/pdf").status_code] == [
        403
    ] * 2


def test_the_sales_of_another_seller_are_not_invoiced(client, db, usuario, venta) -> None:
    usuario.sm_id = BETO
    db.flush()
    ruta = f"{URL}/{venta['id']}"
    assert venta["vendedor"]["sm_id"] == ANA
    assert client.get(f"{ruta}/documentos").status_code == 403
    assert _facturar(client, venta).status_code == 403
    assert client.post(f"{ruta}/abrir").status_code == 403
    assert client.post(f"{ruta}/documentos/1/acreditar", json={"motivo": "Devolución"}).status_code == 403
    assert client.get(f"{URL}/999999/documentos").status_code == 404


def test_the_total_in_odoo_has_to_be_the_same_to_the_cent(client, odoo, venta, worker, monkeypatch) -> None:
    _facturar(client, venta)
    original = odoo._account_move_pricing_estado

    def con_un_centavo_mas(clave: str) -> dict:
        estado = original(clave)
        return (
            estado | {"total": float(Decimal(str(estado["total"])) + Decimal("0.01"))} if "total" in estado else estado
        )

    monkeypatch.setattr(odoo, "_account_move_pricing_estado", con_un_centavo_mas)
    assert (worker(), odoo.emitidas) == ({"refused": 1}, 0)


def test_vat_that_is_not_ready_stays_out_of_new_sales_only(client, db, odoo, venta) -> None:
    """An old sale with 5 % still opens with it."""
    db.execute(text("UPDATE ventas_pedido_lineas SET iva = 5 WHERE item_id = :i"), {"i": CABLE})
    db.query(ProductoERP).filter_by(item_id=CABLE).update({"iva": 5.0})
    db.commit()
    db.expire_all()
    abierta = client.get(f"{URL}/{venta['id']}")
    assert abierta.status_code == 200
    assert next(ln["iva"] for ln in abierta.json()["lineas"] if ln["item_id"] == CABLE) in ("5", "5.00")
    (producto,) = client.get(f"{URL}/productos/elegidos", params={"item_id": [CABLE]}).json()
    assert producto["motivo"] == "Su IVA todavía no está habilitado para facturar"
    r = client.post(URL, json=_pedido(lineas=[_linea("200")]))
    assert r.status_code == 422 and "su IVA todavía no está habilitado" in _mensaje(r)


# --- Each one with their own Odoo key ------------------------------------------------------------------------------


class Keys(dict):
    """Pricing user -> their user in Odoo. `renewed`: what a renewal gives to whoever asks for it."""

    renewed: int | None = None


@pytest.fixture()
def keys(monkeypatch: pytest.MonkeyPatch, usuario: Usuario) -> Keys:
    """The switch on, and `usuario` with a key."""
    keys = Keys({usuario.id: 31})

    def identity(db: Session, user: Usuario) -> Identidad:
        if user.id not in keys:
            raise SinCredencialOdoo("no Odoo key")
        return Identidad(keys[user.id], "clave-de-prueba-no-real")

    def renew(db: Session, user: Usuario) -> bool:
        if keys.renewed is not None:
            keys[user.id] = keys.renewed
        db.commit()
        return keys.renewed is not None

    monkeypatch.setattr(own_key, "identidad_de", identity)
    monkeypatch.setattr(own_key, "renovar_clave", renew)
    monkeypatch.setattr(settings, "ODOO_SALES_OWN_KEYS_ON", True)
    return keys


@pytest.fixture()
def other(db: Session, usuario: Usuario) -> Usuario:
    user = Usuario(
        username="otra",
        email="otra@example.com",
        nombre="Otra Demo",
        password_hash="x",
        rol=usuario.rol,
        rol_id=usuario.rol_id,
        auth_provider=usuario.auth_provider,
        activo=True,
    )
    db.add(user)
    db.flush()
    return user


def _preguntar(client: TestClient, venta: dict, documento: dict):
    return client.post(f"{URL}/{venta['id']}/documentos/{documento['id']}/preguntar")


def _acreditar(client: TestClient, venta: dict, documento: dict):
    return client.post(f"{URL}/{venta['id']}/documentos/{documento['id']}/acreditar", json={"motivo": "Demo"})


def test_what_a_person_asks_for_goes_with_their_key(client, odoo, venta, worker, keys) -> None:
    factura = _emitida(client, venta, worker)
    assert _acreditar(client, venta, factura).status_code == 202
    assert worker() == {"issued": 1}
    methods = {31: set(), 7: set()}
    for method, uid in odoo.quienes:
        methods[uid].add(method)
    assert methods[31] == {"pricing_estado", "pricing_borrador", "pricing_emitir", "pricing_acreditar"}
    assert methods[7] == {"pricing_estado", "pricing_pdf"}  # nobody asks for the PDF


def test_without_a_key_nothing_is_written_down(client, db, odoo, venta, worker, keys, usuario) -> None:
    keys.clear()
    r = _facturar(client, venta)
    assert r.status_code == 403 and own_key.NO_KEY in _mensaje(r)
    assert _ver(client, venta)["documentos"] == []
    assert db.get(VentaPedido, venta["id"]).estado == "borrador"

    keys[usuario.id] = 31
    factura = _emitida(client, venta, worker)
    keys.clear()
    assert _acreditar(client, venta, factura).status_code == 403
    assert len(_ver(client, venta)["documentos"]) == 1


def test_a_key_lost_before_sending_waits_until_somebody_who_invoices_takes_it_over(
    client, db, odoo, venta, worker, keys, usuario, other
) -> None:
    _facturar(client, venta)
    keys.clear()
    assert (worker(), worker(600)) == ({"unanswered": 1}, {})
    assert odoo.llamadas == []  # not with another key either
    documento = _ultimo(client, venta)
    assert (documento["estado"], documento["error"]) == ("enviando", own_key.LOST)
    aviso = db.scalars(select(Notificacion)).one()
    assert (aviso.user_id, "Preguntar de nuevo" in aviso.mensaje) == (usuario.id, True)

    # Without a key neither asking again nor closing it.
    for r in (_preguntar(client, venta, documento), _cerrar(client, venta, documento)):
        assert r.status_code == 403 and own_key.NO_KEY in _mensaje(r)
    keys[usuario.id] = 31
    db.get(VentaDocumento, documento["id"]).creado_por_usuario_id = other.id
    usuario._permisos_cache = {PERMISO, FACTURAR}  # who does not manage Odoo can take it over, and not close it
    documento = _ultimo(client, venta)
    assert (documento["can_ask_again"], documento["puede_resolver"]) == (True, False)
    assert _cerrar(client, venta, documento).status_code == 403
    assert _preguntar(client, venta, documento).json()["documentos"][0]["creado_por"] == "Operador Demo"
    assert worker() == {"issued": 1}
    assert (odoo.emitidas, {uid for _, uid in odoo.quienes}) == (1, {31})


def test_who_only_manages_odoo_asks_again_in_the_name_of_who_had_asked(
    client, db, odoo, venta, worker, keys, usuario, other
) -> None:
    _facturar(client, venta)
    db.scalars(select(VentaDocumento)).one().creado_por_usuario_id = other.id
    assert worker() == {"unanswered": 1}
    keys[other.id] = 32
    del keys[usuario.id]
    usuario._permisos_cache = {PERMISO, PERMISO_GESTIONAR}
    assert _preguntar(client, venta, _ultimo(client, venta)).status_code == 202
    assert worker() == {"issued": 1}
    assert {uid for _, uid in odoo.quienes} == {32}


def test_one_that_no_person_asked_for_waits_too(client, db, odoo, venta, worker, keys) -> None:
    _facturar(client, venta)
    db.scalars(select(VentaDocumento)).one().creado_por_usuario_id = None
    assert (worker(), odoo.llamadas) == ({"unanswered": 1}, [])
    assert _ultimo(client, venta)["estado"] == "enviando"


@pytest.mark.parametrize("metodo", ["pricing_estado", "pricing_borrador", "pricing_emitir"])
def test_a_key_that_odoo_refuses_is_renewed_once(client, odoo, venta, worker, keys, metodo) -> None:
    keys.renewed = 41
    _facturar(client, venta)
    odoo.antes[f"account.move.{metodo}"] = OdooCredencialesInvalidas(metodo, "clave vencida")
    assert worker() == {"issued": 1}
    assert (odoo.emitidas, odoo.quienes[-1]) == (1, ("pricing_emitir", 41))


def test_a_refused_key_that_cannot_be_renewed_waits_as_a_lost_one(client, db, odoo, venta, worker, keys) -> None:
    _facturar(client, venta)
    odoo.antes[EMITIR] = OdooCredencialesInvalidas(EMITIR, "clave vencida")
    assert (worker(), worker(600)) == ({"unanswered": 1}, {})
    assert _ultimo(client, venta)["error"] == own_key.REFUSED
    assert db.query(Notificacion).count() == 1


def test_pricing_without_its_own_configuration_is_not_a_person_without_a_key(
    client, odoo, venta, worker, keys, monkeypatch
) -> None:
    def broken(*args) -> Identidad:
        raise SecretosNoConfigurados("demo")

    works = own_key.identidad_de
    monkeypatch.setattr(own_key, "identidad_de", broken)
    assert _facturar(client, venta).status_code == 503
    assert _ver(client, venta)["documentos"] == []
    monkeypatch.setattr(own_key, "identidad_de", works)
    _facturar(client, venta)
    monkeypatch.setattr(own_key, "identidad_de", broken)
    assert worker() == {"unanswered": 1}
    monkeypatch.setattr(own_key, "identidad_de", works)
    assert worker(5) == {"issued": 1}  # by itself


def test_it_is_closed_with_the_key_of_who_closes_it(client, odoo, venta, worker, keys) -> None:
    keys.renewed = 41
    _facturar(client, venta)
    odoo.ambiente = "production"
    assert worker() == {"unanswered": 1}
    odoo.antes["account.move.pricing_cerrar"] = OdooCredencialesInvalidas("pricing_cerrar", "clave vencida")
    r = _cerrar(client, venta, _ultimo(client, venta))
    assert (r.status_code, r.json()["documentos"][0]["estado"]) == (200, "cerrado")
    assert odoo.quienes[-1] == ("pricing_cerrar", 41)


def test_a_customer_whose_creator_has_no_key_goes_with_the_one_of_who_sells_to_it(
    client, db, odoo, venta, keys, usuario, other, monkeypatch
) -> None:
    permisos = {usuario.id: True, other.id: True}
    monkeypatch.setattr(clientes, "verificar_permiso", lambda db, user, permiso: permisos[user.id])
    cliente = db.get(OdooCliente, CLIENTE)
    cliente.creado_por_usuario_id = other.id
    assert clientes.person_for(db, cliente) == usuario.id  # who made the sale
    keys[other.id] = 32
    assert clientes.person_for(db, cliente) == other.id
    del keys[other.id]
    permisos[usuario.id] = False  # who may not create customers here does not create them there
    with pytest.raises(own_key.WithoutKey):
        clientes.person_for(db, cliente)
    cliente.creado_por_usuario_id = None  # of Tienda Nube: no person
    assert clientes.person_for(db, cliente) is None
