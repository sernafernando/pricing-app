"""Mercado Pago transfers (handoffs/mercadopago-transferencias-plan.md): the endpoint, the queue of reports and the
worker, against a stand-in of Mercado Pago's API. Every name, account and id is invented."""

from __future__ import annotations

import io
import json
import logging
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from openpyxl import Workbook

from app.core.config import settings
from app.models.mercadopago import FALLO, GENERANDO, LISTO, PENDIENTE, MpInforme, MpTransferencia
from app.mcp.tools import _detail
from app.services.mercadopago import archivo, cliente, informes
from app.services.mercadopago.cliente import MpError

URL = "/api/mercadopago/transferencias"
PEDIR = "/api/mercadopago/informes"
PERMISO = "mercadopago.ver_transferencias"
AHORA = datetime(2026, 12, 28, 12, 0, tzinfo=informes.AR)
NOV = {"desde": "2026-11-01", "hasta": "2026-11-03"}
VIEJAS = "RELEASE_DATE,SOURCE_ID,DESCRIPTION,NET_CREDIT_AMOUNT,NET_DEBIT_AMOUNT"
COLUMNAS = f"{VIEJAS},EXTERNAL_REFERENCE,PAYOUT_BANK_ACCOUNT_NUMBER,PAYER_NAME"
ARCHIVO = "\n".join(
    [
        COLUMNAS,
        ",,initial_available_balance,100.00,0.00,,,",
        "2026-11-02T10:00:00.000-04:00,9001,reserve_for_payout,0.00,26000000.00,,,",
        "2026-11-02T10:00:01.000-04:00,9001,payout,0.00,26000000.00,COELSA1,0720000000001234,",
        "2026-11-02T10:05:00.000-04:00,9002,payout,500.00,0.00,,,",
        "2026-11-03T23:30:00.000-04:00,9003,payout,0.00,77.00,,,",  # 00:30 of the 4th in Argentina
        "2026-11-02T11:00:00.000-04:00,5001,payment,1500.50,0.00,,,EMPRESA INVENTADA SA",
        "2026-11-02T11:30:00.000-04:00,5002,payment,99.00,0.00,,,COMPRADOR INVENTADO",  # a sale
    ]
)


def _pago(mp_id: int, importe: float, fecha: str = "2026-11-02T11:00:00.000-04:00", **otros) -> dict:
    return {
        "id": mp_id,
        "operation_type": "account_fund",
        "status": "approved",
        "date_created": fecha,
        "transaction_amount": importe,
        "currency_id": "ARS",
        "collector_id": 123,
        "point_of_interaction": {"transaction_data": {"bank_transfer_id": 777, "e2e_id": "E2E1"}},
        **otros,
    }


class MercadoPago:
    """The stand-in: records what is asked and makes a report ready when told to."""

    def __init__(self) -> None:
        self.pedidos: list[tuple[str, str]] = []
        self.creados: list[dict] = []
        self.informes: list[dict] = []
        self.pagos = [_pago(5001, 1500.50)]
        self.archivo = ARCHIVO.encode()
        self.respuesta_post = 202
        self.cuerpo_post = b'{"id": 1, "status": "pending"}'
        self.falla: int | None = None
        self.falla_bajar: int | None = None
        self.tarea: dict | int = {"id": 1, "status": "pending", "user_id": 123, "file_name": None}  # int = HTTP error

    def listo(self, desde: str, hasta: str, creado: datetime, nombre: str = "release-1.csv", **otros) -> None:
        self.informes.append(
            {
                "begin_date": desde,
                "end_date": hasta,
                "date_created": creado.isoformat(),
                "file_name": nombre,
                "status": "enabled",
                "user_id": 123,
                "currency_id": "ARS",
                **otros,
            }
        )

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.mercadopago.com"
        ruta = request.url.path
        self.pedidos.append((request.method, ruta))
        if self.falla:
            return httpx.Response(self.falla, text="texto interno con datos")
        if request.method == "POST":
            assert ruta == "/v1/account/release_report"
            self.creados.append(json.loads(request.content))
            if self.respuesta_post == 0:
                raise httpx.ReadTimeout("lost", request=request)
            return httpx.Response(self.respuesta_post, content=self.cuerpo_post)
        if ruta == "/v1/payments/search":
            assert request.url.params["operation_type"] == "account_fund"
            desplazamiento = int(request.url.params["offset"])
            pagina = self.pagos[desplazamiento : desplazamiento + 50]
            return httpx.Response(200, json={"results": pagina, "paging": {"total": len(self.pagos)}})
        if ruta == "/v1/account/release_report/list":
            return httpx.Response(200, json=self.informes)
        if ruta == "/v1/account/release_report/task/1":
            if isinstance(self.tarea, int):
                return httpx.Response(self.tarea, text="texto interno con datos")
            return httpx.Response(200, json=self.tarea)
        return httpx.Response(self.falla_bajar or 200, content=self.archivo)


@pytest.fixture(autouse=True)
def mp(monkeypatch) -> MercadoPago:
    servidor = MercadoPago()
    monkeypatch.setattr(cliente, "TRANSPORTE", httpx.MockTransport(servidor))
    monkeypatch.setattr(cliente, "_load_token_from_mlwebhook", lambda: {"access_token": "SECRETO"})
    monkeypatch.setattr(settings, "ML_USER_ID", "123")
    monkeypatch.setattr(informes, "ahora", lambda: AHORA)
    return servidor


@pytest.fixture()
def ver(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, PERMISO)


@pytest.fixture()
def correr(db):
    @contextmanager
    def sesion():
        yield db
        db.commit()

    return lambda: informes.procesar(sesion)


def _get(client, auth_headers, **params) -> dict:
    respuesta = client.get(URL, params={**NOV, **params}, headers=auth_headers)
    assert respuesta.status_code == 200, respuesta.text
    return respuesta.json()


def _pedir(client, auth_headers, desde: str = "2026-11-01", hasta: str = "2026-11-03") -> httpx.Response:
    return client.post(PEDIR, json={"desde": desde, "hasta": hasta}, headers=auth_headers)


def _informe_listo(mp, client, auth_headers, correr) -> None:
    assert _pedir(client, auth_headers).status_code == 202
    correr()
    mp.listo("2026-11-01T03:00:00Z", "2026-11-04T02:59:59Z", AHORA)
    correr()


# ---------------------------------------------------------------- who may see and ask


def test_without_the_permission_nothing_is_read_nor_asked(client, auth_headers, mp, db):
    assert client.get(URL, params=NOV, headers=auth_headers).status_code == 403
    assert _pedir(client, auth_headers).status_code == 403
    assert mp.pedidos == [] and db.query(MpInforme).count() == 0


# ---------------------------------------------------------------- received


def test_received_are_read_live_with_reference_and_no_invented_sender(client, auth_headers, ver, mp):
    datos = _get(client, auth_headers, sentido="recibidas")
    (fila,) = datos["movimientos"]
    assert (fila["mp_id"], fila["importe"], fila["moneda"], fila["estado"]) == ("5001", "1500.5", "ARS", "acreditada")
    assert fila["fecha"].startswith("2026-11-02T12:00:00")  # -04:00 to Argentina's time
    assert fila["contraparte"] == "no disponible"
    assert fila["referencias"] == {"bank_transfer_id": "777", "e2e_id": "E2E1"}
    assert datos["enviadas"] is None
    assert not [p for p in mp.pedidos if "release_report" in p[1]]


def test_received_reads_every_page_and_only_credited_ones_add_up(client, auth_headers, ver, mp):
    mp.pagos = [_pago(n, 10) for n in range(1, 121)] + [_pago(999, 5000, status="rejected")]
    datos = _get(client, auth_headers, sentido="recibidas", limit=5)
    assert datos["total"] == 121 and len(datos["movimientos"]) == 5
    totales = {t["estado"]: (t["cantidad"], float(t["importe"])) for t in datos["totales"]}
    assert totales == {"acreditada": (120, 1200.0), "rejected": (1, 5000.0)}


def test_a_mixed_type_or_another_account_is_an_error_not_a_transfer(client, auth_headers, ver, mp):
    for malo in (_pago(1, 1, operation_type="money_transfer"), _pago(1, 1, collector_id=999), _pago(None, 1)):
        mp.pagos = [malo]
        respuesta = client.get(URL, params={**NOV, "sentido": "recibidas"}, headers=auth_headers)
        assert respuesta.status_code == 502


def test_if_received_fail_the_sent_ones_still_answer_and_it_is_said(client, auth_headers, ver, mp, correr):
    _informe_listo(mp, client, auth_headers, correr)
    mp.falla = 500
    datos = _get(client, auth_headers)
    assert datos["recibidas"]["estado"] == "fallo" and "HTTP 500" in datos["recibidas"]["motivo"]
    assert "texto interno" not in json.dumps(datos)
    assert {m["sentido"] for m in datos["movimientos"]} == {"enviada"}
    assert any("recibidas no se pudieron leer" in a for a in datos["avisos"])


# ---------------------------------------------------------------- sent: asked, made, read


def test_missing_days_are_never_read_as_zero(client, auth_headers, ver):
    datos = _get(client, auth_headers, sentido="enviadas")
    assert datos["movimientos"] == [] and datos["enviadas"]["completas"] is False
    assert [t["estado"] for t in datos["enviadas"]["tramos"]] == ["falta pedir"]
    assert datos["enviadas"]["datos_hasta"] is None
    assert any("Faltan días" in a for a in datos["avisos"])


def test_a_report_is_asked_once_made_and_only_the_transfers_are_kept(client, auth_headers, ver, mp, correr, db):
    assert _pedir(client, auth_headers).json()["tramos"][0]["estado"] == "en preparación"
    assert _pedir(client, auth_headers).status_code == 202  # the same dates again: the same report
    assert db.query(MpInforme).count() == 1
    correr()
    correr()  # not ready yet: it waits, it does not ask again
    assert mp.creados == [{"begin_date": "2026-11-01T03:00:00Z", "end_date": "2026-11-04T02:59:59Z"}]
    assert db.query(MpInforme).one().estado == GENERANDO

    mp.listo("2026-11-01T03:00:00.000Z", "2026-11-04T02:59:59.000Z", AHORA)
    correr()
    assert db.query(MpInforme).one().estado == LISTO
    datos = _get(client, auth_headers)
    assert datos["enviadas"]["completas"] is True and datos["enviadas"]["datos_hasta"] == "2026-11-03"
    enviadas = {m["mp_id"]: m for m in datos["movimientos"] if m["sentido"] == "enviada"}
    assert set(enviadas) == {"9001", "9002"}  # 9003 is of the 4th; the hold is not counted
    assert enviadas["9001"]["importe"] == "26000000.00"
    assert enviadas["9001"]["cuenta_destino"] == "termina en 1234"
    assert enviadas["9001"]["referencias"] == {"external_reference": "COELSA1"}
    assert enviadas["9002"]["estado"] == "devuelta" and enviadas["9002"]["cuenta_destino"] == "sin dato"
    (recibida,) = [m for m in datos["movimientos"] if m["sentido"] == "recibida"]
    assert recibida["contraparte"] == "EMPRESA INVENTADA SA"
    totales = {(t["sentido"], t["estado"]): t["cantidad"] for t in datos["totales"]}
    assert totales == {("enviada", "enviada"): 1, ("enviada", "devuelta"): 1, ("recibida", "acreditada"): 1}
    # The buyer of a sale is in the file, never in our database.
    assert "COMPRADOR INVENTADO" not in {t.contraparte for t in db.query(MpTransferencia)}


def _sin_columnas() -> bytes:
    lineas = ARCHIVO.split("\n")
    return "\n".join([VIEJAS] + [",".join(linea.split(",")[:5]) for linea in lineas[1:]]).encode()


def test_days_read_without_the_columns_are_asked_again_once_the_account_has_them(
    client, auth_headers, ver, mp, correr, db
):
    mp.archivo = _sin_columnas()
    _informe_listo(mp, client, auth_headers, correr)
    assert _get(client, auth_headers)["enviadas"]["completables"] is False
    _pedir(client, auth_headers)
    assert db.query(MpInforme).count() == 1  # without the columns another report would say the same

    mp.archivo, mp.informes = ARCHIVO.encode(), []
    _pedir(client, auth_headers, "2026-11-05", "2026-11-05")
    correr()
    mp.listo("2026-11-05T03:00:00Z", "2026-11-06T02:59:59Z", AHORA)
    correr()
    datos = _get(client, auth_headers)
    assert datos["enviadas"]["completables"] is True and datos["enviadas"]["completas"] is True
    _pedir(client, auth_headers)
    _pedir(client, auth_headers)
    assert db.query(MpInforme).count() == 3
    datos = _get(client, auth_headers)  # meanwhile what we hold is still shown
    assert datos["enviadas"]["completables"] is False and datos["enviadas"]["completas"] is True
    correr()
    mp.listo("2026-11-01T03:00:00Z", "2026-11-04T02:59:59Z", AHORA)
    correr()
    datos = _get(client, auth_headers)
    enviadas = {m["mp_id"]: m for m in datos["movimientos"] if m["sentido"] == "enviada"}
    assert set(enviadas) == {"9001", "9002"} and enviadas["9001"]["cuenta_destino"] == "termina en 1234"
    assert datos["enviadas"]["completables"] is False


def _leido(db, usuario_id: int, primero: int, ultimo: int, columnas: list[str], hora: int) -> None:
    hecho = datetime(2026, 12, 20, hora, tzinfo=UTC)  # another day: today's limits are untouched
    db.add(
        MpInforme(
            desde=date(2026, 11, primero),
            hasta=date(2026, 11, ultimo),
            corte_at=hecho,
            estado=LISTO,
            columnas=columnas,
            pedido_por_id=usuario_id,
            pedido_at=hecho,
            terminado_at=hecho,
        )
    )
    db.commit()


def test_the_missing_days_come_before_completing_the_ones_held(
    client, auth_headers, ver, mp, db, monkeypatch, active_user
):
    _leido(db, active_user.id, 1, 3, ["DATE"], 1)
    _leido(db, active_user.id, 20, 20, ["DATE", "PAYOUT_BANK_ACCOUNT_NUMBER"], 2)
    monkeypatch.setattr(settings, "MP_REPORTS_PER_USER_PER_DAY", 1)
    respuesta = _pedir(client, auth_headers, "2026-11-01", "2026-11-05")
    assert respuesta.status_code == 202 and respuesta.json()["completando"] is False
    (pedido,) = db.query(MpInforme).filter_by(estado=PENDIENTE)
    assert (pedido.desde, pedido.hasta) == (date(2026, 11, 4), date(2026, 11, 5))
    assert _pedir(client, auth_headers).status_code == 429  # nothing left today to complete the others


def test_completing_that_failed_waits_before_spending_another_report(
    client, auth_headers, ver, mp, correr, db, active_user
):
    _leido(db, active_user.id, 1, 3, ["DATE"], 1)
    _leido(db, active_user.id, 20, 20, ["DATE", "PAYOUT_BANK_ACCOUNT_NUMBER"], 2)
    mp.respuesta_post = 400
    _pedir(client, auth_headers)
    correr()
    assert db.query(MpInforme).filter_by(estado=FALLO).count() == 1
    datos = _get(client, auth_headers)["enviadas"]
    assert datos["completables"] is False and datos["completas"] is True
    _pedir(client, auth_headers)
    assert db.query(MpInforme).count() == 3


def test_a_missing_column_is_no_disponible(client, auth_headers, ver, mp, correr):
    mp.archivo = _sin_columnas()
    _informe_listo(mp, client, auth_headers, correr)
    datos = _get(client, auth_headers)
    enviada = next(m for m in datos["movimientos"] if m["mp_id"] == "9001")
    assert enviada["cuenta_destino"] == "no disponible" and enviada["referencias"] == {}
    assert next(m for m in datos["movimientos"] if m["sentido"] == "recibida")["contraparte"] == "no disponible"


EXTRAS = [
    ["PAYER_ID_NUMBER", "BUSINESS_UNIT", "PAYER_NAME", "NET_DEBIT_AMOUNT", "SOURCE_ID", "LAST_FOUR_DIGITS"]
    + ["DESCRIPTION", "PAYOUT_BANK_ACCOUNT_NUMBER", "BALANCE_AMOUNT", "NET_CREDIT_AMOUNT", "PRODUCT_SKU"]
    + ["EXTERNAL_REFERENCE", "RELEASE_DATE", "MP_FEE_AMOUNT"],
    ["20111111112", "Mercado Pago", "", "500.00", "9001", "", "payout", "0720000000001234", "900.10", "0", ""]
    + ["COELSA1", "2026-11-02T10:00:01.000-04:00", "0"],
    ["20222222223", "Mercado Pago", "EMPRESA INVENTADA SA", "0", "5001", "4321", "payment", "", "2400.60", "1500.50"]
    + ["SKU-1", "", "2026-11-02T11:00:00.000-04:00", "0"],
]
EN_ESPAÑOL = (
    "Número de identificación del pagador;Canal de venta;Nombre de quien hace el pago;Monto neto debitado;"
    "ID de operación en Mercado Pago;Últimos 4 dígitos;Descripción;CUENTA DE DESTINO DEL RETIRO;Saldo;"
    "Monto neto acreditado;Codigo de producto SKU;Código de referencia;Fecha de liquidación;Comisión de Mercado Pago"
).split(";")


@pytest.mark.parametrize("titulos", [EXTRAS[0], EN_ESPAÑOL])
def test_the_columns_are_read_by_name_in_either_language_and_a_personal_id_is_never_told(
    client, auth_headers, ver, mp, correr, db, titulos
):
    mp.archivo = "\n".join(";".join(fila) for fila in [titulos, *EXTRAS[1:]]).encode()
    _informe_listo(mp, client, auth_headers, correr)
    datos = _get(client, auth_headers)
    enviada, recibida = (next(m for m in datos["movimientos"] if m["mp_id"] == i) for i in ("9001", "5001"))
    assert enviada["cuenta_destino"] == "termina en 1234" and enviada["importe"] == "500.00"
    assert enviada["referencias"] == {"external_reference": "COELSA1"}
    assert enviada["otros"] == {
        "BALANCE_AMOUNT": "900.10",
        "BUSINESS_UNIT": "Mercado Pago",
        "LAST_FOUR_DIGITS": "sin dato",
        "PRODUCT_SKU": "sin dato",
    }
    assert recibida["contraparte"] == "EMPRESA INVENTADA SA"
    assert recibida["otros"] == {
        "BALANCE_AMOUNT": "2400.60",
        "BUSINESS_UNIT": "Mercado Pago",
        "LAST_FOUR_DIGITS": "4321",
        "PRODUCT_SKU": "SKU-1",
    }
    (aviso,) = [a for a in datos["avisos"] if "PAYER_ID_NUMBER" in a]
    guardado = json.dumps([t.otros for t in db.query(MpTransferencia)])
    for documento in ("20111111112", "20222222223"):
        assert documento not in json.dumps(datos) and documento not in guardado


@pytest.mark.parametrize(
    ("antes", "despues", "motivo"),
    [
        ("PAYER_NAME", "COLUMNA_NUEVA", "no conocemos: COLUMNA_NUEVA"),
        ("PAYER_NAME", "SOURCE_ID", "repetida: SOURCE_ID"),
        (",payout,", ",Retiro de dinero,", "otro idioma"),
        (",payout,", ",retiro,", "otro idioma"),
        ("26000000.00", "26.000", "No se pudo leer"),  # thousands or decimals: never guessed
        ("26000000.00", '"26.000.000,00"', "No se pudo leer"),
    ],
)
def test_what_is_not_recognised_stops_with_its_reason_never_wrong_data(antes, despues, motivo):
    with pytest.raises(MpError, match=motivo):
        archivo.leer(ARCHIVO.replace(antes, despues).encode())


def test_a_later_row_or_report_without_the_name_never_hides_it(client, auth_headers, ver, mp, correr, db, active_user):
    sin_nombre = ["", "Mercado Pago", "", *EXTRAS[2][3:]]
    mp.archivo = "\n".join(";".join(fila) for fila in [*EXTRAS, sin_nombre]).encode()
    _informe_listo(mp, client, auth_headers, correr)
    recibida = _get(client, auth_headers, sentido="recibidas")["movimientos"][0]
    assert recibida["contraparte"] == "EMPRESA INVENTADA SA"

    informe = db.query(MpInforme).one()
    db.add(
        MpTransferencia(
            informe_id=informe.id,
            sentido="recibida",
            mp_id="5001",
            fecha_at=AHORA,
            importe=1500.50,
            otros={"BUSINESS_UNIT": "Otro"},
        )
    )
    db.commit()
    recibida = _get(client, auth_headers, sentido="recibidas")["movimientos"][0]
    assert recibida["contraparte"] == "EMPRESA INVENTADA SA" and recibida["otros"] == {"BUSINESS_UNIT": "Otro"}


def _media_hora_despues(monkeypatch, veces: int = 1) -> None:
    monkeypatch.setattr(informes, "ahora", lambda: AHORA + timedelta(minutes=31 * veces))


def test_a_finished_report_that_cannot_be_read_is_read_again_never_asked_again(
    client, auth_headers, ver, mp, correr, db, monkeypatch
):
    mp.archivo = ARCHIVO.replace("PAYER_NAME", "COLUMNA_NUEVA").encode()
    _informe_listo(mp, client, auth_headers, correr)
    monkeypatch.setattr(settings, "MP_REPORTS_PER_USER_PER_DAY", 1)  # reading again spends nothing
    for vez in (1, 2, 3):
        (tramo,) = _get(client, auth_headers, sentido="enviadas")["enviadas"]["tramos"]
        assert tramo["estado"] == FALLO and tramo["reintentar_desde"]
        assert "sin pedir otro" in tramo["motivo"] and "COLUMNA_NUEVA" in tramo["motivo"]
        _media_hora_despues(monkeypatch, vez)
        assert _pedir(client, auth_headers).json()["tramos"][0]["estado"] == "en preparación"
        correr()
    assert len(mp.creados) == 1 and db.query(MpInforme).count() == 1

    mp.archivo = ARCHIVO.encode()  # the title is known now
    _media_hora_despues(monkeypatch, 4)
    _pedir(client, auth_headers)
    correr()
    datos = _get(client, auth_headers)
    assert datos["enviadas"]["completas"] is True and len(mp.creados) == 1
    assert {m["mp_id"] for m in datos["movimientos"] if m["sentido"] == "enviada"} == {"9001", "9002"}


def test_other_dates_only_ask_for_the_days_the_unread_report_lacks(
    client, auth_headers, ver, mp, correr, db, monkeypatch
):
    mp.archivo = ARCHIVO.replace("PAYER_NAME", "COLUMNA_NUEVA").encode()
    _informe_listo(mp, client, auth_headers, correr)
    _media_hora_despues(monkeypatch)
    _pedir(client, auth_headers, "2026-11-02", "2026-11-05")
    correr()
    assert mp.creados[1:] == [{"begin_date": "2026-11-04T03:00:00Z", "end_date": "2026-11-06T02:59:59Z"}]
    assert db.query(MpInforme).count() == 2


def test_without_reports_left_today_the_unread_one_is_still_read(
    client, auth_headers, ver, mp, correr, db, monkeypatch
):
    mp.archivo = ARCHIVO.replace("PAYER_NAME", "COLUMNA_NUEVA").encode()
    _informe_listo(mp, client, auth_headers, correr)
    mp.archivo = ARCHIVO.encode()
    monkeypatch.setattr(settings, "MP_REPORTS_PER_USER_PER_DAY", 1)
    _media_hora_despues(monkeypatch)
    assert _pedir(client, auth_headers, "2026-11-01", "2026-11-05").status_code == 429
    db.rollback()  # the request's session ends there: what was not committed is lost
    correr()
    assert db.query(MpInforme).one().estado == LISTO and len(mp.creados) == 1


def test_an_unread_report_mercado_pago_no_longer_has_can_be_asked_again(
    client, auth_headers, ver, mp, correr, db, monkeypatch
):
    mp.archivo = ARCHIVO.replace("PAYER_NAME", "COLUMNA_NUEVA").encode()
    _informe_listo(mp, client, auth_headers, correr)
    mp.informes = []
    _media_hora_despues(monkeypatch)
    _pedir(client, auth_headers)
    correr()
    (tramo,) = _get(client, auth_headers, sentido="enviadas")["enviadas"]["tramos"]
    assert tramo["estado"] == FALLO and "ya no tiene" in tramo["motivo"] and len(mp.creados) == 1
    _media_hora_despues(monkeypatch, 2)
    _pedir(client, auth_headers)
    correr()
    assert len(mp.creados) == 2


def test_days_held_whose_better_report_cannot_be_read_do_not_ask_for_another(
    client, auth_headers, ver, mp, correr, db, active_user, monkeypatch
):
    _leido(db, active_user.id, 1, 3, ["DATE"], 1)
    _leido(db, active_user.id, 20, 20, ["DATE", "PAYOUT_BANK_ACCOUNT_NUMBER"], 2)
    mp.archivo = ARCHIVO.replace("PAYER_NAME", "COLUMNA_NUEVA").encode()
    _informe_listo(mp, client, auth_headers, correr)
    _media_hora_despues(monkeypatch)
    assert _pedir(client, auth_headers).json()["completando"] is True
    correr()
    assert len(mp.creados) == 1 and _get(client, auth_headers)["enviadas"]["completas"] is True


def test_a_file_without_titles_never_tells_its_cells():
    with pytest.raises(MpError) as error:
        archivo.leer(ARCHIVO.split("\n")[6].encode())
    assert "INVENTADA" not in str(error.value)


def test_search_by_amount_id_or_reference(client, auth_headers, ver, mp, correr):
    _informe_listo(mp, client, auth_headers, correr)
    assert [m["mp_id"] for m in _get(client, auth_headers, importe="26000000")["movimientos"]] == ["9001"]
    assert [m["mp_id"] for m in _get(client, auth_headers, operacion="COELSA1")["movimientos"]] == ["9001"]
    assert [m["mp_id"] for m in _get(client, auth_headers, operacion="5001")["movimientos"]] == ["5001"]


def test_a_lost_answer_to_the_post_never_asks_twice(client, auth_headers, ver, mp, correr, db):
    mp.respuesta_post = 0
    _pedir(client, auth_headers)
    correr()
    correr()
    assert len(mp.creados) == 1 and db.query(MpInforme).one().estado == GENERANDO


@pytest.mark.parametrize("codigo", [203, 400, 403])
def test_a_refused_report_failed_with_its_reason_and_waits_to_be_asked_again(
    client, auth_headers, ver, mp, correr, db, codigo, monkeypatch
):
    mp.respuesta_post = codigo
    _pedir(client, auth_headers)
    correr()
    (tramo,) = _get(client, auth_headers, sentido="enviadas")["enviadas"]["tramos"]
    assert tramo["estado"] == FALLO and tramo["motivo"] and tramo["reintentar_desde"]
    _pedir(client, auth_headers)
    assert db.query(MpInforme).count() == 1
    monkeypatch.setattr(informes, "ahora", lambda: AHORA + timedelta(minutes=31))
    _pedir(client, auth_headers)
    assert db.query(MpInforme).filter_by(estado=PENDIENTE).count() == 1


def test_too_many_calls_waits_and_never_spends_another_report(client, auth_headers, ver, mp, correr, db):
    mp.respuesta_post = 429
    _pedir(client, auth_headers)
    correr()
    assert db.query(MpInforme).one().estado == PENDIENTE
    mp.respuesta_post = 202
    correr()
    mp.listo("2026-11-01T03:00:00Z", "2026-11-04T02:59:59Z", AHORA)
    mp.falla_bajar = 429
    correr()
    assert db.query(MpInforme).one().estado == GENERANDO  # finished there: it is read on a later pass
    mp.falla_bajar = None
    correr()
    assert db.query(MpInforme).one().estado == LISTO and len(mp.creados) == 2


def test_a_request_mercado_pago_never_takes_fails_with_the_reason(
    client, auth_headers, ver, mp, correr, db, monkeypatch
):
    mp.falla = 403
    _pedir(client, auth_headers)
    correr()
    assert db.query(MpInforme).one().estado == PENDIENTE
    monkeypatch.setattr(informes, "ahora", lambda: AHORA + timedelta(hours=2, minutes=1))
    correr()
    informe = db.query(MpInforme).one()
    assert informe.estado == FALLO and "HTTP 403" in informe.error


def test_a_huge_or_broken_file_is_an_error_with_a_reason(mp, monkeypatch):
    monkeypatch.setattr(cliente, "MAX_ARCHIVO", 10)
    with cliente.MpCliente() as c, pytest.raises(MpError, match="demasiado grande"):
        c.bajar("release-1.csv")
    with pytest.raises(MpError, match="No se pudo leer"):
        archivo.leer(b"PK not a workbook")


def test_a_report_never_finished_fails_after_a_day(client, auth_headers, ver, correr, db, monkeypatch):
    _pedir(client, auth_headers)
    correr()
    monkeypatch.setattr(informes, "ahora", lambda: AHORA + timedelta(hours=24, minutes=1))
    correr()
    assert db.query(MpInforme).one().estado == FALLO


def _tarea(mp, **cambios) -> None:
    mp.tarea = {**mp.tarea, **cambios}


def test_the_task_of_the_post_is_kept_and_followed(client, auth_headers, ver, mp, correr, db):
    _pedir(client, auth_headers)
    correr()
    informe = db.query(MpInforme).one()
    assert (informe.mp_task_id, informe.mp_task_status) == (1, "pending")
    _tarea(mp, status="processing")
    correr()
    assert (informe.estado, informe.mp_task_status) == (GENERANDO, "processing")
    # Finished and not in the list: its own task gives the file.
    _tarea(mp, status="processed", file_name="release-1.csv", currency_id="ARS")
    correr()
    assert (informe.estado, informe.mp_task_status) == (LISTO, "processed") and len(mp.creados) == 1
    assert _get(client, auth_headers, sentido="enviadas")["totales"]


@pytest.mark.parametrize("estado", ["failed", "deleted"])
def test_a_task_mercado_pago_gave_up_fails_at_once_with_its_reason(client, auth_headers, ver, mp, correr, db, estado):
    _pedir(client, auth_headers)
    correr()
    _tarea(mp, status=estado)
    correr()
    informe = db.query(MpInforme).one()
    assert informe.estado == FALLO and informe.mp_task_status == estado and f"«{estado}»" in informe.error


def test_a_report_never_finished_says_how_mercado_pago_left_it(client, auth_headers, ver, mp, correr, db, monkeypatch):
    _pedir(client, auth_headers)
    correr()
    monkeypatch.setattr(informes, "ahora", lambda: AHORA + timedelta(hours=24, minutes=1))
    correr()
    assert "24 horas" in db.query(MpInforme).one().error and "«pending»" in db.query(MpInforme).one().error


@pytest.mark.parametrize("tarea", [404, 500, {"id": 1, "user_id": 999, "status": "failed"}, {"id": 1, "user_id": 123}])
def test_a_task_that_cannot_be_read_leaves_the_list_as_before(client, auth_headers, ver, mp, correr, db, tarea):
    _pedir(client, auth_headers)
    correr()
    mp.tarea = tarea
    correr()
    assert db.query(MpInforme).one().estado == GENERANDO
    mp.listo("2026-11-01T03:00:00Z", "2026-11-04T02:59:59Z", AHORA)
    correr()
    assert db.query(MpInforme).one().estado == LISTO


@pytest.mark.parametrize("cuerpo", [b"", b"[]", b'{"id": "x"}', b'{"id": true, "status": 5}'])
def test_an_accepted_report_without_a_readable_task_is_still_looked_for(
    client, auth_headers, ver, mp, correr, db, cuerpo
):
    mp.cuerpo_post = cuerpo
    _pedir(client, auth_headers)
    correr()
    assert db.query(MpInforme).one().mp_task_id is None
    mp.listo("2026-11-01T03:00:00Z", "2026-11-04T02:59:59Z", AHORA)
    correr()
    assert db.query(MpInforme).one().estado == LISTO and len(mp.creados) == 1


def test_an_unread_file_only_the_task_knows_is_read_again(client, auth_headers, ver, mp, correr, db, monkeypatch):
    _pedir(client, auth_headers)
    correr()
    _tarea(mp, status="processed", file_name="release-1.csv")
    bueno, mp.archivo = mp.archivo, b"PK broken"
    correr()
    assert db.query(MpInforme).one().estado == FALLO
    mp.archivo = bueno
    _media_hora_despues(monkeypatch)
    _pedir(client, auth_headers)
    tarea, mp.tarea = mp.tarea, 500  # a passing failure never forgets the file
    correr()
    informe = db.query(MpInforme).one()
    assert (informe.estado, informe.archivo) == (GENERANDO, "release-1.csv")
    mp.tarea = tarea
    correr()
    assert db.query(MpInforme).one().estado == LISTO and len(mp.creados) == 1


def test_a_file_that_is_not_there_is_forgotten_and_another_report_can_be_asked(
    client, auth_headers, ver, mp, correr, db, monkeypatch
):
    _pedir(client, auth_headers)
    correr()
    _tarea(mp, status="processed", file_name="release-1.csv")  # the list never has it
    mp.falla_bajar = 404
    correr()
    informe = db.query(MpInforme).one()
    assert (informe.estado, informe.archivo) == (FALLO, None) and "hay que pedir otro" in informe.error
    _media_hora_despues(monkeypatch)
    _pedir(client, auth_headers)
    correr()
    assert len(mp.creados) == 2


@pytest.mark.parametrize(("codigo", "estado"), [(404, FALLO), (429, GENERANDO), (500, GENERANDO)])
def test_a_file_the_list_has_or_a_passing_failure_is_kept(client, auth_headers, ver, mp, correr, db, codigo, estado):
    _pedir(client, auth_headers)
    correr()
    if codigo == 404:
        mp.listo("2026-11-01T03:00:00Z", "2026-11-04T02:59:59Z", AHORA)
    _tarea(mp, status="processed", file_name="release-1.csv")
    mp.falla_bajar = codigo
    correr()
    informe = db.query(MpInforme).one()
    assert (informe.estado, informe.archivo) == (estado, "release-1.csv")


def test_reports_that_fail_at_once_are_asked_again_more_and_more_apart(
    client, auth_headers, ver, mp, correr, db, monkeypatch
):
    _tarea(mp, status="failed")
    pedidos = []
    for minuto in range(0, 24 * 60, 10):  # somebody insists all day
        monkeypatch.setattr(informes, "ahora", lambda m=minuto: AHORA + timedelta(minutes=m))
        antes = len(mp.creados)
        assert _pedir(client, auth_headers).status_code == 202
        correr()
        correr()
        if len(mp.creados) > antes:
            pedidos.append(minuto)
            (tramo,) = _get(client, auth_headers, sentido="enviadas")["enviadas"]["tramos"]
            espera = datetime.fromisoformat(tramo["reintentar_desde"]) - informes.ahora()
            assert espera == timedelta(minutes=[30, 120, 480, 1440][len(pedidos) - 1])
    assert pedidos == [0, 30, 150, 630]  # 4 in a day: never the 5 of one person


def _fallidos(db, usuario_id: int, veces: int = 3, desde: int = 1, hasta: int = 3) -> None:
    """That many failures in a row, the last one just now: the next request waits hours."""
    for n in range(veces):
        momento = (AHORA - timedelta(minutes=veces - 1 - n)).astimezone(UTC)
        db.add(
            MpInforme(
                desde=date(2026, 11, desde),
                hasta=date(2026, 11, hasta),
                corte_at=datetime(2026, 11, hasta + 1, 2, 59, 59, tzinfo=UTC),
                estado=FALLO,
                error="Mercado Pago no hizo el informe",
                pedido_por_id=usuario_id,
                pedido_at=momento,
                generado_at=momento,
                terminado_at=momento,
            )
        )
    db.commit()


WEB = ("2026-11-01T03:00:00Z", "2026-11-04T02:59:59Z", AHORA + timedelta(minutes=5), "web.csv")


def test_a_report_made_on_the_website_is_used_without_waiting_nor_spending(
    client, auth_headers, ver, mp, correr, db, active_user, monkeypatch
):
    _fallidos(db, active_user.id)
    monkeypatch.setattr(settings, "MP_REPORTS_PER_USER_PER_DAY", 3)  # nothing left today
    monkeypatch.setattr(informes, "ahora", lambda: AHORA + timedelta(minutes=10))
    mp.listo(*WEB)
    assert _pedir(client, auth_headers).json()["tramos"][0]["estado"] == "en preparación"
    correr()
    assert _get(client, auth_headers, sentido="enviadas")["enviadas"]["completas"] is True
    assert mp.creados == []
    monkeypatch.setattr(settings, "MP_REPORTS_PER_USER_PER_DAY", 4)  # and it did not count as one more
    assert _pedir(client, auth_headers, "2026-11-10", "2026-11-10").status_code == 202


def test_a_website_report_of_some_of_the_days_serves_those(client, auth_headers, ver, mp, correr, db, active_user):
    _fallidos(db, active_user.id)
    mp.listo("2026-11-02T03:00:00Z", *WEB[1:])
    tramos = _pedir(client, auth_headers).json()["tramos"]
    assert [(t["desde"], t["estado"]) for t in tramos] == [("2026-11-01", FALLO), ("2026-11-02", "en preparación")]
    correr()
    assert mp.creados == [] and db.query(MpInforme).filter_by(estado=LISTO).one().desde == date(2026, 11, 2)


@pytest.mark.parametrize("caso", ["none", "older", "unfinished", "list down"])
def test_without_a_newer_finished_report_the_wait_goes_on(client, auth_headers, ver, mp, correr, db, active_user, caso):
    _fallidos(db, active_user.id)
    if caso == "older":  # the worker already looked at it before asking for another
        mp.listo(*WEB[:2], AHORA - timedelta(days=1))
    if caso == "unfinished":
        mp.listo(*WEB[:3], None, status="pending")
    if caso == "list down":
        mp.falla = 500
    respuesta = _pedir(client, auth_headers)
    assert respuesta.status_code == 202 and respuesta.json()["tramos"][0]["estado"] == FALLO
    correr()
    assert db.query(MpInforme).count() == 3 and mp.creados == []


def test_a_website_report_that_cannot_be_read_neither_asks_now_nor_blocks_the_next_request(
    client, auth_headers, ver, mp, correr, db, active_user, monkeypatch
):
    _fallidos(db, active_user.id)
    mp.listo(*WEB)
    mp.archivo = b"PK broken"
    for _ in range(3):
        _pedir(client, auth_headers)
        correr()
    assert db.query(MpInforme).count() == 4 and mp.creados == []
    (tramo,) = _get(client, auth_headers, sentido="enviadas")["enviadas"]["tramos"]
    assert "no se pudo leer" in tramo["motivo"] and "sin pedir otro" not in tramo["motivo"]
    assert tramo["reintentar_desde"] == "2026-12-28T20:00:00-03:00"  # reading it does not make the wait longer
    monkeypatch.setattr(informes, "ahora", lambda: AHORA + timedelta(hours=8, minutes=1))
    _pedir(client, auth_headers)
    correr()
    assert len(mp.creados) == 1


def test_days_held_without_the_destination_also_say_when_and_use_the_website_report(
    client, auth_headers, ver, mp, correr, db, active_user
):
    _leido(db, active_user.id, 1, 3, ["DATE"], 0)
    _leido(db, active_user.id, 5, 5, ["DATE", "PAYOUT_BANK_ACCOUNT_NUMBER"], 1)
    _fallidos(db, active_user.id)
    (tramo,) = _get(client, auth_headers, sentido="enviadas")["enviadas"]["tramos"]
    assert tramo["estado"] == LISTO and tramo["motivo"] and tramo["reintentar_desde"] == "2026-12-28T20:00:00-03:00"
    mp.listo(*WEB)
    assert _pedir(client, auth_headers).json()["completando"] is True
    correr()
    (tramo,) = _get(client, auth_headers, sentido="enviadas")["enviadas"]["tramos"]
    assert tramo["reintentar_desde"] is None and mp.creados == []


def test_a_report_that_takes_hours_is_waited_for_and_never_asked_twice(
    client, auth_headers, ver, mp, correr, db, monkeypatch
):
    _pedir(client, auth_headers)
    correr()
    for horas in (2, 3, 10, 23):
        monkeypatch.setattr(informes, "ahora", lambda h=horas: AHORA + timedelta(hours=h, minutes=5))
        (tramo,) = _pedir(client, auth_headers).json()["tramos"]
        assert tramo["estado"] == "en preparación" and tramo["pedido_at"] == "2026-12-28T12:00:00-03:00"
        correr()
    mp.listo(*WEB[:2], AHORA + timedelta(hours=23))
    correr()
    assert db.query(MpInforme).one().estado == LISTO and len(mp.creados) == 1


def _tarde(db, usuario_id: int, dias: int = 0, **cambios) -> None:
    """As production has them: given up at 2 hours, without the task's id."""
    _fallidos(db, usuario_id, 1)
    informe = db.query(MpInforme).one()
    informe.pedido_at = informe.generado_at = (AHORA - timedelta(days=dias, hours=5)).astimezone(UTC)
    informe.terminado_at = (AHORA - timedelta(days=dias, hours=3)).astimezone(UTC)
    for campo, valor in cambios.items():
        setattr(informe, campo, valor)
    db.commit()


def test_a_report_given_up_that_appears_late_is_taken_by_itself(client, auth_headers, ver, mp, correr, db, active_user):
    _tarde(db, active_user.id)
    correr()
    assert db.query(MpInforme).one().estado == FALLO
    mp.listo(*WEB[:2], AHORA - timedelta(hours=1))
    correr()
    correr()  # nobody asked for anything
    assert db.query(MpInforme).one().estado == LISTO and mp.creados == []
    assert _get(client, auth_headers, sentido="enviadas")["enviadas"]["completas"] is True


@pytest.mark.parametrize("contenido", [b"PK broken", None])
def test_a_late_report_that_cannot_be_read_blocks_nothing(
    client, auth_headers, ver, mp, correr, db, active_user, contenido
):
    _tarde(db, active_user.id)
    mp.listo(*WEB[:2], AHORA - timedelta(hours=1))
    bueno, mp.archivo = mp.archivo, contenido or mp.archivo
    mp.falla_bajar = None if contenido else 500  # a passing failure is tried again
    correr()
    correr()
    assert sum(ruta.endswith("release-1.csv") for _, ruta in mp.pedidos) == (1 if contenido else 2)
    mp.falla_bajar, mp.archivo = None, bueno
    correr()
    if contenido:
        _pedir(client, auth_headers)
    correr()
    assert _get(client, auth_headers, sentido="enviadas")["enviadas"]["completas"] is True


def test_a_late_report_only_its_task_knows_is_taken_too(client, ver, mp, correr, db, active_user):
    _tarde(db, active_user.id, mp_task_id=1)
    _tarea(mp, status="processed", file_name="release-1.csv")
    correr()
    correr()
    assert db.query(MpInforme).one().estado == LISTO


@pytest.mark.parametrize(
    "cambios", [{"dias": 8}, {"mp_task_id": 1, "mp_task_status": "failed"}, {"archivo": "x.csv"}, {"generado_at": None}]
)
def test_what_will_not_appear_is_not_looked_for(ver, mp, correr, db, active_user, cambios):
    _tarde(db, active_user.id, **cambios)
    correr()
    assert mp.pedidos == []


def test_the_late_ones_are_looked_for_now_and_then_and_a_failure_changes_nothing(
    ver, mp, correr, db, active_user, monkeypatch
):
    _tarde(db, active_user.id)
    antes = db.query(MpInforme).one().terminado_at
    for minuto in range(20):
        monkeypatch.setattr(informes, "ahora", lambda m=minuto: AHORA + timedelta(minutes=m))
        correr()
    assert len(mp.pedidos) == 2
    mp.falla = 500
    monkeypatch.setattr(informes, "ahora", lambda: AHORA + timedelta(minutes=20))
    correr()
    informe = db.query(MpInforme).one()
    assert (informe.estado, informe.terminado_at) == (FALLO, antes)


def test_a_late_report_whose_days_were_asked_again_serves_the_new_request(
    client, auth_headers, ver, mp, correr, db, active_user
):
    _tarde(db, active_user.id)
    _pedir(client, auth_headers)
    correr()
    assert len(mp.creados) == 1
    mp.listo(*WEB[:2], AHORA - timedelta(hours=1))
    correr()
    correr()
    assert sum(ruta.endswith("release-1.csv") for _, ruta in mp.pedidos) == 1  # not read again for the old request
    assert [i.estado for i in db.query(MpInforme).order_by(MpInforme.id)] == [FALLO, LISTO]
    assert _get(client, auth_headers, sentido="enviadas")["enviadas"]["completas"] is True


def test_a_website_report_that_cannot_be_saved_does_not_end_ours(
    client, auth_headers, ver, mp, correr, db, monkeypatch
):
    _pedir(client, auth_headers)
    correr()
    mp.listo("2026-10-31T03:00:00Z", "2026-11-05T02:59:59Z", AHORA + timedelta(minutes=5), "web.csv")
    guardar = informes._guardar

    def rompe(*args):
        raise ValueError("internal text")

    monkeypatch.setattr(informes, "_guardar", rompe)
    correr()
    monkeypatch.setattr(informes, "_guardar", guardar)
    nuestro = db.query(MpInforme).order_by(MpInforme.id).first()
    assert nuestro.estado == GENERANDO
    assert "internal text" not in (db.query(MpInforme).order_by(MpInforme.id.desc()).first().error or "")
    mp.listo(*WEB[:2], AHORA + timedelta(hours=3))
    correr()
    assert _get(client, auth_headers, sentido="enviadas")["enviadas"]["completas"] is True


def test_a_wider_website_report_is_used_while_ours_is_being_made(client, auth_headers, ver, mp, correr, db):
    _pedir(client, auth_headers)
    correr()
    mp.listo("2026-10-31T03:00:00Z", "2026-11-05T02:59:59Z", AHORA + timedelta(minutes=5), "web.csv")
    correr()
    assert db.query(MpInforme).one().estado == LISTO


@pytest.mark.parametrize("contenido", [b"PK broken", VIEJAS.encode()])
def test_a_website_report_of_no_use_is_read_once_and_ours_goes_on(client, auth_headers, ver, mp, correr, db, contenido):
    _pedir(client, auth_headers)
    correr()
    bueno, mp.archivo = mp.archivo, contenido
    mp.listo("2026-10-31T03:00:00Z", "2026-11-05T02:59:59Z", AHORA + timedelta(minutes=5), "web.csv")
    for _ in range(3):
        correr()
    assert sum(ruta.endswith("web.csv") for _, ruta in mp.pedidos) == 1
    assert _get(client, auth_headers, sentido="enviadas")["enviadas"]["tramos"][0]["estado"] == "en preparación"
    mp.archivo = bueno
    mp.listo(*WEB[:2], AHORA + timedelta(hours=3))
    correr()
    assert _get(client, auth_headers, sentido="enviadas")["enviadas"]["completas"] is True


def test_after_a_good_report_the_wait_starts_over(client, auth_headers, ver, db, active_user):
    for n, estado in enumerate([FALLO, FALLO, LISTO, FALLO]):
        momento = (AHORA - timedelta(hours=10 - n)).astimezone(UTC)
        db.add(
            MpInforme(
                desde=date(2026, 11, 1),
                hasta=date(2026, 11, 3),
                corte_at=datetime(2026, 11, 2, tzinfo=UTC),  # the good one no longer covers the days
                estado=estado,
                pedido_por_id=active_user.id,
                pedido_at=momento,
                terminado_at=momento if n < 3 else AHORA.astimezone(UTC),
            )
        )
    db.commit()
    tramos = _get(client, auth_headers, sentido="enviadas")["enviadas"]["tramos"]
    assert {datetime.fromisoformat(t["reintentar_desde"]) for t in tramos if t["reintentar_desde"]} == {
        AHORA + timedelta(minutes=30)
    }


def test_an_existing_report_that_covers_the_days_is_used_without_a_post(client, auth_headers, ver, mp, correr, db):
    mp.listo("2026-10-31T03:00:00Z", "2026-12-01T02:59:59Z", AHORA - timedelta(days=5))
    _pedir(client, auth_headers)
    correr()
    assert db.query(MpInforme).one().estado == LISTO and mp.creados == []


def test_an_existing_report_without_the_destination_is_not_reused(client, auth_headers, ver, mp, correr):
    mp.archivo = f"{VIEJAS}\n".encode()
    mp.listo("2026-10-31T03:00:00Z", "2026-12-01T02:59:59Z", AHORA - timedelta(days=5))
    _pedir(client, auth_headers)
    correr()
    assert len(mp.creados) == 1


def test_overlapping_reports_never_count_a_transfer_twice(client, auth_headers, ver, mp, correr, db):
    _informe_listo(mp, client, auth_headers, correr)
    otro = MpInforme(
        desde=date(2026, 11, 2),
        hasta=date(2026, 11, 2),
        corte_at=informes.fin(date(2026, 11, 2)).astimezone(UTC),
        estado=LISTO,
    )
    otro.transferencias = [
        MpTransferencia(
            sentido="enviada", mp_id="9001", fecha_at=datetime(2026, 11, 2, 14, tzinfo=UTC), importe=26000000
        )
    ]
    db.add(otro)
    db.commit()
    assert [m["mp_id"] for m in _get(client, auth_headers, operacion="9001")["movimientos"]] == ["9001"]


# ---------------------------------------------------------------- limits


def test_long_ranges_are_split_and_the_limits_hold(client, auth_headers, ver, db, monkeypatch):
    assert _pedir(client, auth_headers, "2026-09-01", "2026-12-15").status_code == 422
    assert _pedir(client, auth_headers, "2026-09-01", "2026-12-01").status_code == 202  # 92 days
    pedidos = [(i.desde, i.hasta) for i in db.query(MpInforme).order_by(MpInforme.id)]
    assert pedidos == [
        (date(2026, 9, 1), date(2026, 10, 1)),
        (date(2026, 10, 2), date(2026, 11, 1)),
        (date(2026, 11, 2), date(2026, 12, 1)),
    ]
    respuesta = _pedir(client, auth_headers, "2026-06-01", "2026-08-31")  # 3 more: over 5 for this user
    assert respuesta.status_code == 429 and "quedan 2 de 5" in _detail(respuesta.content)
    assert db.query(MpInforme).count() == 3
    monkeypatch.setattr(settings, "MP_REPORTS_PER_DAY", 3)
    assert _pedir(client, auth_headers, "2026-08-01", "2026-08-02").status_code == 429


def test_today_is_not_asked_unless_the_setting_says_so(client, auth_headers, ver, db, monkeypatch):
    tramos = _pedir(client, auth_headers, "2026-12-27", "2026-12-28").json()["tramos"]
    assert [(t["hasta"], t["estado"]) for t in tramos] == [
        ("2026-12-27", "en preparación"),
        ("2026-12-28", "sin cerrar"),
    ]
    monkeypatch.setattr(settings, "MP_SENT_INCLUDE_TODAY", True)
    _pedir(client, auth_headers, "2026-12-28", "2026-12-28")
    assert db.query(MpInforme).filter_by(desde=date(2026, 12, 28)).count() == 1


def test_old_reports_are_deleted_with_their_transfers(client, auth_headers, ver, mp, correr, db, monkeypatch):
    _informe_listo(mp, client, auth_headers, correr)
    monkeypatch.setattr(informes, "ahora", lambda: AHORA + timedelta(days=731))
    correr()
    assert db.query(MpInforme).count() == 0 and db.query(MpTransferencia).count() == 0


# ---------------------------------------------------------------- the client and the file


def test_nothing_can_touch_the_configuration_or_the_schedule():
    fuentes = "".join(open(m.__file__).read() for m in (cliente, informes, archivo))
    assert "/config" not in fuentes and "/schedule" not in fuentes
    assert fuentes.count('"POST"') == 1 and '"PUT"' not in fuentes and '"DELETE"' not in fuentes


@pytest.mark.parametrize("nombre", ["../config", "config/../schedule", "a?b", "", "x/y", "..", "archivo\n"])
def test_a_strange_file_name_is_not_requested(mp, nombre):
    with cliente.MpCliente() as c, pytest.raises(MpError):
        c.bajar(nombre)
    assert mp.pedidos == []


@pytest.mark.parametrize("nombre", ["config", "schedule", "list"])
def test_a_file_name_that_is_another_route_is_not_requested(mp, nombre):
    with cliente.MpCliente() as c, pytest.raises(MpError):
        c.bajar(nombre)
    assert mp.pedidos == []


def test_xlsx_and_semicolon_files_read_the_same():
    filas = [linea.split(",") for linea in ARCHIVO.split("\n")]
    libro = Workbook()
    for n, fila in enumerate(filas):
        libro.active.append([float(v) if n and i in (3, 4) and v else (v or None) for i, v in enumerate(fila)])
    xlsx = io.BytesIO()
    libro.save(xlsx)
    esperado = archivo.leer(ARCHIVO.encode())
    assert len(esperado[1]) == 6
    assert archivo.leer(xlsx.getvalue()) == esperado
    assert archivo.leer(("\ufeff" + ARCHIVO.replace(",", ";")).encode()) == esperado


def test_an_unreadable_file_fails_without_saying_what_it_had(client, auth_headers, ver, mp, correr, db, caplog):
    mp.archivo = f"{COLUMNAS}\n2026-11-02T10:00:00.000-04:00,1,payout,PERSONA INVENTADA,1,,,".encode()
    with caplog.at_level(logging.DEBUG):
        _informe_listo(mp, client, auth_headers, correr)
    informe = db.query(MpInforme).one()
    assert informe.estado == FALLO and "No se pudo leer" in informe.error
    assert "PERSONA INVENTADA" not in caplog.text + informe.error and "SECRETO" not in caplog.text
