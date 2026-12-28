"""Link a line's phone from Pricing (owner 28/12). Shared lines: whoever reads WhatsApp; a seller's: its owner or
`whatsapp.config`. WAHA is a fake behind httpx.MockTransport with one session: nothing real is linked, started or
logged out. The QR reaches only who asked for it. Invented numbers."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.core.config import settings
from app.models.auditoria import Auditoria, TipoAccion
from app.models.whatsapp import WhatsappPhone
from app.services.whatsapp import vinculacion
from app.services.whatsapp.waha_vinculador import WahaVinculador
from tests.routers.test_whatsapp_lineas import _usuario

LISTA = "/api/whatsapp/vinculacion"
URL = "/api/whatsapp/lineas/{}/vinculacion"
PROPIO, AJENO = "5491100000860", "5491100000907"
QR = "iVBORw0KGgoAAAANSUhEUgFAKEQR=="


def _ahora() -> datetime:
    """Read at each use: a long run would make a fixed one minutes old."""
    return datetime.now(timezone.utc)


class Waha:
    """`estado` / `me`: the session now. `acciones`: every POST. `falla`: {action: HTTP status or "timeout"}."""

    def __init__(self) -> None:
        self.estado, self.me, self.acciones, self.falla, self.gets = "FAILED", None, [], {}, 0
        self.db, self.con_conexion = None, []  # the calls answered while the request still held its connection

    def __call__(self, request: httpx.Request) -> httpx.Response:
        accion = request.url.path.rsplit("/", 1)[-1] if request.method == "POST" else "session"
        if request.url.path.endswith("/auth/qr"):
            accion = "qr"
        if accion == "session":
            self.gets += 1
        if self.db is not None and self.db.in_transaction():
            self.con_conexion.append(accion)
        falla = self.falla.get(accion)
        if falla == "timeout":
            raise httpx.ReadTimeout("slow", request=request)
        if falla:
            return httpx.Response(falla, json={"error": QR})
        if accion == "qr":
            return httpx.Response(200, json={"mimetype": "image/png", "data": QR})
        if request.method == "POST":
            self.acciones.append(accion)
            self.estado = "STARTING"
            if accion == "logout":
                self.me = None
        me = {"id": f"{self.me}@c.us", "pushName": "X"} if self.me else None
        return httpx.Response(200, json={"name": "x", "status": self.estado, "me": me})

    def escanean(self, numero: str) -> None:
        self.estado, self.me = "WORKING", numero


@pytest.fixture()
def waha(monkeypatch) -> Waha:
    fake = Waha()
    monkeypatch.setattr(settings, "WAHA_URL", "http://waha.test")
    monkeypatch.setattr(settings, "WAHA_API_KEY", "clave")
    monkeypatch.setattr(
        vinculacion,
        "_cliente",
        lambda timeout=30.0: WahaVinculador("http://waha.test", "clave", transport=httpx.MockTransport(fake)),
    )
    return fake


@pytest.fixture()
def gente(db, grant_permiso) -> dict:
    """The seller who owns a line, a colleague, a config user without `whatsapp.ver` and somebody without WhatsApp."""
    permisos = {"duenio": ["whatsapp.ver"], "colega": ["whatsapp.ver"], "config": ["whatsapp.config"], "nadie": []}
    salida = {k: _usuario(db, grant_permiso, k, v) for k, v in permisos.items()}
    db.commit()
    return salida


@pytest.fixture()
def lineas(db, gente) -> dict:
    duenio = gente["duenio"][0].id
    filas = {
        "general": WhatsappPhone(session="Gral", label="Ventas general", active=True, numero=PROPIO),
        # Shared on purpose although it has an owner (owner 28/12): no `sm_id` = shared.
        "general_con_duenio": WhatsappPhone(
            session="Gral2", label="Otra general", active=True, numero=PROPIO, owner_usuario_id=duenio
        ),
        "propia": WhatsappPhone(
            session="Vend", label="Vendedor", active=True, numero=PROPIO, sm_id=31, owner_usuario_id=duenio
        ),
        "sin_numero": WhatsappPhone(session="SinNum", label="Sin número", active=True),
        "apagada": WhatsappPhone(session="Vieja", label="Vieja", active=False, numero=PROPIO),
        "prueba": WhatsappPhone(session="test", label="Prueba", active=True, numero=PROPIO),
    }
    db.add_all(filas.values())
    db.commit()
    return {k: v.id for k, v in filas.items()}


def _post(client, gente, quien, phone_id, paso=False):
    return client.post(URL.format(phone_id) + ("/paso" if paso else ""), headers=gente[quien][1])


def _vinculos(db) -> list[dict]:
    filas = db.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.WHATSAPP_LINEA_VINCULADA)
    return [{"usuario": f.usuario_id, "linea": f.entidad_id, **f.valores_nuevos} for f in filas.order_by(Auditoria.id)]


def _hasta_el_qr(client, gente, waha, phone_id, quien="duenio") -> None:
    assert _post(client, gente, quien, phone_id).json()["paso"] == "iniciando"
    waha.estado = "SCAN_QR_CODE"
    assert _post(client, gente, quien, phone_id, paso=True).json()["paso"] == "qr"


# --- who --------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "quien,linea,codigo",
    [
        ("colega", "general", 200),
        ("colega", "general_con_duenio", 200),
        ("duenio", "propia", 200),
        ("config", "propia", 200),
        ("config", "general", 200),
        ("colega", "propia", 404),
        ("nadie", "general", 403),
        ("duenio", "prueba", 404),
        ("config", "apagada", 409),
        ("config", "sin_numero", 409),
    ],
)
def test_who_may_link_which_line(client, gente, lineas, waha, quien, linea, codigo):
    r = _post(client, gente, quien, lineas[linea])
    assert r.status_code == codigo, r.text
    assert waha.acciones == (["restart"] if codigo == 200 else [])
    if linea == "sin_numero":
        assert r.json()["codigo"] == "falta_numero"


def test_every_step_checks_who_not_only_the_first(client, gente, lineas, waha):
    _hasta_el_qr(client, gente, waha, lineas["propia"])
    r = _post(client, gente, "colega", lineas["propia"], paso=True)
    assert r.status_code == 404 and QR not in r.text
    r = _post(client, gente, "config", lineas["propia"], paso=True)  # may link it, but it is not his attempt
    assert (r.status_code, r.json()["codigo"]) == (409, "sin_turno") and QR not in r.text


def test_the_list_has_only_the_lines_each_user_may_link(client, gente, lineas, waha):
    def lista(quien):
        r = client.get(LISTA, headers=gente[quien][1])
        assert r.status_code == 200, r.text
        return {x["linea"]: x for x in r.json()}

    colega = lista("colega")
    assert set(colega) == {"Ventas general", "Otra general", "Sin número"}
    assert colega["Ventas general"]["estado"] == "desvinculada" and colega["Ventas general"]["puede"] is True
    assert colega["Ventas general"]["ultimos4"] == "0860" and PROPIO not in json.dumps(colega)
    assert colega["Sin número"]["puede"] is False
    assert lista("duenio")["Vendedor"]["aviso"] is True
    assert lista("config")["Vendedor"]["aviso"] is False  # links it from Estado; the inbox tells him nothing
    assert client.get(LISTA, headers=gente["nadie"][1]).status_code == 403
    assert waha.acciones == []


def test_a_waha_that_does_not_answer_costs_one_read_and_shows_no_notice(client, gente, lineas, waha):
    waha.falla["session"] = "timeout"
    r = client.get(LISTA, headers=gente["config"][1])
    assert {x["estado"] for x in r.json()} == {"sin_dato"} and not any(x["puede"] for x in r.json())
    assert waha.gets == 1


# --- what it does to the session ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "estado,me,acciones,paso",
    [
        ("WORKING", PROPIO, [], "vinculada"),
        ("STARTING", None, [], "iniciando"),
        ("SCAN_QR_CODE", None, [], "qr"),
        ("STOPPED", None, ["start"], "iniciando"),
        ("FAILED", None, ["restart"], "iniciando"),
        ("PASSKEY_REQUIRED", None, [], "passkey"),
        ("WORKING", None, [], "iniciando"),
    ],
)
def test_each_state_gets_only_its_own_action(client, gente, lineas, waha, estado, me, acciones, paso):
    waha.estado, waha.me = estado, me
    r = _post(client, gente, "duenio", lineas["propia"])
    assert (r.status_code, r.json()["paso"]) == (200, paso), r.text
    assert waha.acciones == acciones


def test_the_right_phone_is_linked_and_audited_once(client, db, gente, lineas, waha):
    _hasta_el_qr(client, gente, waha, lineas["propia"])
    waha.escanean(PROPIO)
    r = _post(client, gente, "duenio", lineas["propia"], paso=True)
    assert r.json() == {"paso": "vinculada", "linea": "Vendedor", "ultimos4": "0860", "escaneado4": None, "qr": None}
    assert waha.acciones == ["restart"]
    esperado = {"usuario": gente["duenio"][0].id, "linea": lineas["propia"], "resultado": "vinculada"}
    assert _vinculos(db) == [{**esperado, "ultimos4": "0860"} | {"linea": "Vendedor"}]
    assert _post(client, gente, "duenio", lineas["propia"], paso=True).status_code == 409
    assert len(_vinculos(db)) == 1


def test_a_failed_line_that_comes_back_without_a_qr_says_so_in_the_audit(client, db, gente, lineas, waha):
    _post(client, gente, "duenio", lineas["propia"])
    waha.escanean(PROPIO)
    assert _post(client, gente, "duenio", lineas["propia"], paso=True).json()["paso"] == "vinculada"
    assert [v["resultado"] for v in _vinculos(db)] == ["reconectada"]


def test_an_expired_qr_never_starts_again_by_itself(client, gente, lineas, waha):
    _hasta_el_qr(client, gente, waha, lineas["propia"])
    waha.estado = "FAILED"
    assert _post(client, gente, "duenio", lineas["propia"], paso=True).json()["paso"] == "vencido"
    assert waha.acciones == ["restart"]
    assert _post(client, gente, "duenio", lineas["propia"]).json()["paso"] == "iniciando"
    assert waha.acciones == ["restart", "restart"]


# --- another number ----------------------------------------------------------------------------------------------------


def test_another_phone_scanned_in_this_attempt_is_logged_out(client, db, gente, lineas, waha):
    _hasta_el_qr(client, gente, waha, lineas["propia"])
    waha.escanean(AJENO)
    r = _post(client, gente, "duenio", lineas["propia"], paso=True)
    assert (r.json()["paso"], r.json()["escaneado4"], r.json()["ultimos4"]) == ("otro_numero", "0907", "0860")
    assert waha.acciones == ["restart", "logout"] and AJENO not in r.text
    assert [(v["resultado"], v["ultimos4"]) for v in _vinculos(db)] == [("otro_numero", "0907")]
    assert db.get(WhatsappPhone, lineas["propia"]).numero == PROPIO


def test_another_phone_not_scanned_here_is_never_logged_out(client, db, gente, lineas, waha):
    waha.escanean(AJENO)
    r = _post(client, gente, "duenio", lineas["propia"])
    assert (r.status_code, r.json()["codigo"]) == (409, "otro_numero_externo")
    # Nor one that was already linked and came back with the restart: no QR was shown.
    waha.estado, waha.me = "FAILED", None
    _post(client, gente, "duenio", lineas["propia"])
    waha.escanean(AJENO)
    assert _post(client, gente, "duenio", lineas["propia"], paso=True).status_code == 409
    assert "logout" not in waha.acciones and _vinculos(db) == []


def test_a_mark_from_an_expired_qr_does_not_allow_a_logout_later(client, gente, lineas, waha):
    _hasta_el_qr(client, gente, waha, lineas["propia"])
    waha.estado = "FAILED"
    _post(client, gente, "duenio", lineas["propia"], paso=True)
    _post(client, gente, "duenio", lineas["propia"])
    waha.escanean(AJENO)
    assert _post(client, gente, "duenio", lineas["propia"], paso=True).status_code == 409
    assert "logout" not in waha.acciones


def test_a_failed_logout_is_tried_again_in_the_next_step(client, db, gente, lineas, waha):
    _hasta_el_qr(client, gente, waha, lineas["propia"])
    waha.escanean(AJENO)
    waha.falla["logout"] = 500
    assert _post(client, gente, "duenio", lineas["propia"], paso=True).status_code == 502
    assert _vinculos(db) == []
    waha.falla.clear()
    assert _post(client, gente, "duenio", lineas["propia"], paso=True).json()["paso"] == "otro_numero"
    assert waha.acciones == ["restart", "logout"]


def test_closing_the_window_settles_what_was_scanned(client, db, gente, lineas, waha):
    linea = lineas["propia"]
    _hasta_el_qr(client, gente, waha, linea)
    waha.escanean(AJENO)
    assert client.delete(URL.format(linea), headers=gente["duenio"][1]).status_code == 204
    assert waha.acciones == ["restart", "logout"]
    assert client.delete(URL.format(linea), headers=gente["duenio"][1]).status_code == 204


def test_a_wrong_phone_scanned_after_closing_is_settled_by_the_next_one(client, db, gente, lineas, waha):
    linea = lineas["general"]
    _hasta_el_qr(client, gente, waha, linea)
    client.delete(URL.format(linea), headers=gente["duenio"][1])
    waha.escanean(AJENO)
    [fila] = [x for x in client.get(LISTA, headers=gente["colega"][1]).json() if x["phone_id"] == linea]
    assert (fila["estado"], fila["puede"]) == ("otro_numero", True)
    assert _post(client, gente, "colega", linea).json()["paso"] == "otro_numero"
    assert waha.acciones == ["restart", "logout"]


# --- one at a time -----------------------------------------------------------------------------------------------------


def test_one_user_at_a_time_per_line(client, db, gente, lineas, waha):
    linea = lineas["general"]
    _hasta_el_qr(client, gente, waha, linea)
    r = _post(client, gente, "colega", linea)
    assert r.status_code == 409 and "Duenio está vinculando" in r.json()["detail"] and QR not in r.text
    assert _post(client, gente, "colega", lineas["general_con_duenio"]).status_code == 200  # another line is free
    client.delete(URL.format(linea), headers=gente["duenio"][1])
    assert _post(client, gente, "colega", linea).json()["paso"] == "qr"


def test_an_abandoned_attempt_stops_holding_the_line(client, db, gente, lineas, waha):
    linea = lineas["general"]
    _hasta_el_qr(client, gente, waha, linea)
    db.get(WhatsappPhone, linea).vinculando_desde = _ahora() - timedelta(minutes=11)
    db.commit()
    assert _post(client, gente, "colega", linea).status_code == 200
    assert _post(client, gente, "duenio", linea, paso=True).status_code == 409


def test_a_phone_linked_after_its_user_left_is_audited_to_him(client, db, gente, lineas, waha):
    linea = lineas["general"]
    _hasta_el_qr(client, gente, waha, linea)
    db.get(WhatsappPhone, linea).vinculando_desde = _ahora() - timedelta(minutes=3)
    db.commit()
    waha.escanean(PROPIO)
    client.get(LISTA, headers=gente["colega"][1])
    client.get(LISTA, headers=gente["colega"][1])
    assert [(v["resultado"], v["usuario"]) for v in _vinculos(db)] == [("vinculada", gente["duenio"][0].id)]


# --- the QR ------------------------------------------------------------------------------------------------------------


def test_the_qr_is_only_in_the_answer_to_who_asked(client, db, gente, lineas, waha, caplog):
    caplog.set_level(logging.DEBUG)
    linea = lineas["general"]
    waha.estado = "SCAN_QR_CODE"
    r = _post(client, gente, "duenio", linea)
    assert r.json()["qr"] == QR and r.headers["cache-control"] == "no-store"
    assert QR not in client.get(LISTA, headers=gente["duenio"][1]).text
    db.expire_all()
    phone = db.get(WhatsappPhone, linea)
    assert not any(QR in str(getattr(phone, c.name)) for c in WhatsappPhone.__table__.columns)
    client.delete(URL.format(linea), headers=gente["duenio"][1])
    assert QR not in json.dumps(_vinculos(db)) and QR not in caplog.text
    assert QR not in repr(vinculacion.Paso("qr", "x", "0860", qr=QR))


def test_waha_errors_never_carry_its_answer(client, gente, lineas, waha, caplog):
    waha.falla["session"] = 500
    r = _post(client, gente, "duenio", lineas["propia"])
    assert r.status_code == 502 and QR not in r.text and QR not in caplog.text
    waha.falla = {"session": "timeout"}
    assert _post(client, gente, "duenio", lineas["propia"]).status_code == 504
    assert waha.acciones == []


# --- the line's number (Configuración) ---------------------------------------------------------------------------------


def test_whoever_configures_loads_the_number(client, db, gente, lineas, waha):
    linea, h = lineas["sin_numero"], gente["config"][1]
    url = f"/api/whatsapp/lineas/{linea}"
    r = client.patch(url, json={"numero": "11 0000-0860"}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["numero"] == PROPIO
    fila = db.query(Auditoria).order_by(Auditoria.id.desc()).first()
    assert fila.valores_nuevos["numero"] == "0860" and PROPIO not in json.dumps(fila.valores_nuevos)
    assert _post(client, gente, "colega", linea).status_code == 200
    assert client.patch(url, json={"numero": "123"}, headers=h).status_code == 422
    assert client.patch(url, json={"numero": None}, headers=h).status_code == 422  # changed, never emptied
    assert db.query(WhatsappPhone.numero).filter_by(id=linea).scalar() == PROPIO
    assert client.patch(url, json={"numero": "11 0000-0860"}, headers=gente["duenio"][1]).status_code == 403


def test_a_new_line_may_be_created_with_its_number(client, db, gente):
    datos = {"session": "Nueva", "label": "Nueva", "owner_usuario_id": None, "numero": "11 0000-0860"}
    r = client.post("/api/whatsapp/lineas", json=datos, headers=gente["config"][1])
    assert r.status_code == 201 and r.json()["numero"] == PROPIO, r.text


def test_changing_the_number_never_turns_a_working_phone_into_a_scanned_one(client, db, gente, lineas, waha):
    linea = lineas["general"]
    _hasta_el_qr(client, gente, waha, linea)
    waha.escanean(PROPIO)  # linked; nobody asked again
    client.patch(f"/api/whatsapp/lineas/{linea}", json={"numero": "11 0000-0907"}, headers=gente["config"][1])
    r = _post(client, gente, "duenio", linea)
    assert (r.status_code, r.json()["codigo"]) == (409, "otro_numero_externo")
    assert "logout" not in waha.acciones


def test_the_turn_lasts_while_its_user_keeps_asking(client, db, gente, lineas, waha):
    linea = lineas["general"]
    _hasta_el_qr(client, gente, waha, linea)
    db.get(WhatsappPhone, linea).vinculando_desde = _ahora() - timedelta(minutes=1, seconds=50)
    db.commit()
    assert _post(client, gente, "duenio", linea, paso=True).json()["paso"] == "qr"
    assert _post(client, gente, "colega", linea).status_code == 409


def test_no_database_connection_is_held_while_waha_answers(client, db, gente, lineas, waha):
    """A linking takes minutes of WAHA calls, some of 30 s: holding a connection in each would drain the pool."""
    waha.db, linea = db, lineas["propia"]
    client.get(LISTA, headers=gente["duenio"][1])
    _hasta_el_qr(client, gente, waha, linea)
    waha.escanean(AJENO)
    _post(client, gente, "duenio", linea, paso=True)
    waha.estado = "STOPPED"
    _post(client, gente, "duenio", linea)
    waha.estado = "SCAN_QR_CODE"
    _post(client, gente, "duenio", linea, paso=True)
    waha.escanean(AJENO)
    client.delete(URL.format(linea), headers=gente["duenio"][1])
    assert waha.acciones == ["restart", "logout", "start", "logout"]
    assert waha.con_conexion == []


# --- what the independent check found -----------------------------------------------------------------------------------


def _pasa_el_tiempo(db, linea, minutos=6) -> None:
    fila = db.get(WhatsappPhone, linea)
    db.refresh(fila)
    fila.vinculando_desde = _ahora() - timedelta(minutes=minutos)
    if fila.vinculando_qr_at is not None:
        fila.vinculando_qr_at = _ahora() - timedelta(minutes=minutos)
    db.commit()


@pytest.mark.parametrize("numero", [AJENO, PROPIO])
def test_a_phone_linked_long_after_the_qr_is_nobodys(client, db, gente, lineas, waha, numero):
    """Linked later from somewhere else: never logged out from here, and nobody is audited for it."""
    linea = lineas["general"]
    _hasta_el_qr(client, gente, waha, linea)
    client.delete(URL.format(linea), headers=gente["duenio"][1])
    _pasa_el_tiempo(db, linea)
    waha.escanean(numero)
    client.get(LISTA, headers=gente["colega"][1])
    _post(client, gente, "colega", linea)
    assert waha.acciones == ["restart"] and _vinculos(db) == []


def test_a_qr_seen_expired_by_the_list_no_longer_allows_a_logout(client, db, gente, lineas, waha):
    linea = lineas["general"]
    _hasta_el_qr(client, gente, waha, linea)
    client.delete(URL.format(linea), headers=gente["duenio"][1])
    waha.estado = "FAILED"
    client.get(LISTA, headers=gente["colega"][1])
    waha.escanean(AJENO)
    assert _post(client, gente, "colega", linea).json()["codigo"] == "otro_numero_externo"
    assert waha.acciones == ["restart"]


def test_a_connected_phone_without_its_number_yet_closes_nothing(client, db, gente, lineas, waha):
    linea = lineas["general"]
    _hasta_el_qr(client, gente, waha, linea)
    _pasa_el_tiempo(db, linea, 3)
    waha.escanean(None)
    [fila] = [x for x in client.get(LISTA, headers=gente["colega"][1]).json() if x["phone_id"] == linea]
    assert fila["estado"] == "iniciando" and _vinculos(db) == []
    waha.me = AJENO
    assert _post(client, gente, "duenio", linea).json()["paso"] == "otro_numero"


def test_a_scan_that_landed_after_closing_is_audited_to_who_saw_the_qr(client, db, gente, lineas, waha):
    linea = lineas["general"]
    _hasta_el_qr(client, gente, waha, linea)
    client.delete(URL.format(linea), headers=gente["duenio"][1])
    waha.escanean(PROPIO)
    assert _post(client, gente, "colega", linea).json()["paso"] == "vinculada"
    assert [(v["resultado"], v["usuario"]) for v in _vinculos(db)] == [("vinculada", gente["duenio"][0].id)]


@pytest.mark.parametrize("cuando", ["session", "qr"])
@pytest.mark.parametrize("cambio", [{"vinculando_usuario_id": None}, {"numero": AJENO}])
def test_no_qr_is_shown_once_its_attempt_is_gone(client, db, gente, lineas, waha, monkeypatch, cuando, cambio):
    """Closed, or its number changed, while WAHA answers: a QR nobody follows is never handed out."""
    linea = lineas["general"]
    waha.estado = "SCAN_QR_CODE"
    original = Waha.__call__

    def con_cambio(self, request):
        if request.url.path.endswith("/auth/qr") == (cuando == "qr"):
            db.query(WhatsappPhone).filter_by(id=linea).update({**cambio, "vinculando_qr_at": None})
            db.commit()
        return original(self, request)

    monkeypatch.setattr(Waha, "__call__", con_cambio)
    r = _post(client, gente, "duenio", linea)
    assert (r.status_code, r.json().get("codigo")) == (409, "sin_turno") and QR not in r.text


def test_a_landline_is_the_same_phone_with_and_without_the_9(client, db, gente, lineas, waha):
    linea = lineas["sin_numero"]
    url = f"/api/whatsapp/lineas/{linea}"
    assert client.patch(url, json={"numero": "+54 11 4000-0000"}, headers=gente["config"][1]).status_code == 200
    _hasta_el_qr(client, gente, waha, linea)
    waha.escanean("541140000000")
    assert _post(client, gente, "duenio", linea, paso=True).json()["paso"] == "vinculada"
    assert waha.acciones == ["restart"]


def test_a_connected_line_without_its_number_says_so(client, gente, lineas, waha):
    waha.escanean(PROPIO)
    filas = {x["phone_id"]: x for x in client.get(LISTA, headers=gente["colega"][1]).json()}
    assert filas[lineas["sin_numero"]]["estado"] == "falta_numero" and not filas[lineas["sin_numero"]]["puede"]
    assert filas[lineas["general"]]["estado"] == "conectada"


@pytest.mark.parametrize("numero,resultado", [(PROPIO, "vinculada"), (AJENO, "otro_numero")])
@pytest.mark.parametrize("sin_numero_antes", [True, False])
def test_a_scan_is_audited_to_who_was_shown_its_qr(
    client, db, gente, lineas, waha, numero, resultado, sin_numero_antes
):
    """Four minutes after closing, whoever clicks next, and also when WAHA takes a step to say the number."""
    linea = lineas["general"]
    _hasta_el_qr(client, gente, waha, linea)
    client.delete(URL.format(linea), headers=gente["duenio"][1])
    _pasa_el_tiempo(db, linea, 4)
    if sin_numero_antes:
        waha.escanean(None)
        assert _post(client, gente, "colega", linea).json()["paso"] == "iniciando"
    waha.escanean(numero)
    assert _post(client, gente, "colega", linea, paso=sin_numero_antes).json()["paso"] == resultado
    assert [(v["resultado"], v["usuario"]) for v in _vinculos(db)] == [(resultado, gente["duenio"][0].id)]


def test_a_scan_seen_by_the_list_four_minutes_after_closing_is_audited(client, db, gente, lineas, waha):
    linea = lineas["general"]
    _hasta_el_qr(client, gente, waha, linea)
    client.delete(URL.format(linea), headers=gente["duenio"][1])
    _pasa_el_tiempo(db, linea, 4)
    waha.escanean(PROPIO)
    client.get(LISTA, headers=gente["colega"][1])
    assert [(v["resultado"], v["usuario"]) for v in _vinculos(db)] == [("vinculada", gente["duenio"][0].id)]


def test_a_healthy_line_that_has_no_number_yet_shows_no_notice(client, db, gente, lineas, waha):
    linea = lineas["sin_numero"]
    db.get(WhatsappPhone, linea).last_reconciled_at = _ahora() - timedelta(minutes=1)
    db.commit()
    waha.escanean(PROPIO)
    [fila] = [x for x in client.get(LISTA, headers=gente["colega"][1]).json() if x["phone_id"] == linea]
    assert fila["estado"] == "conectada"


def test_closing_while_a_logout_fails_keeps_the_wrong_phone_to_be_logged_out(
    client, db, gente, lineas, waha, monkeypatch
):
    linea = lineas["general"]
    _hasta_el_qr(client, gente, waha, linea)
    waha.escanean(AJENO)
    original = Waha.__call__

    def cerrada(self, request):
        if request.url.path.endswith("/logout"):
            db.query(WhatsappPhone).filter_by(id=linea).update(
                {"vinculando_usuario_id": None, "vinculando_desde": None}
            )
            db.commit()
            raise httpx.ReadTimeout("slow", request=request)
        return original(self, request)

    with monkeypatch.context() as m:
        m.setattr(Waha, "__call__", cerrada)
        assert _post(client, gente, "duenio", linea, paso=True).status_code == 504
    assert _post(client, gente, "colega", linea).json()["paso"] == "otro_numero"
    assert waha.acciones == ["restart", "logout"]


# --- what the reviews found ---------------------------------------------------------------------------------------------


def test_a_step_after_closing_gives_no_qr_and_frees_nobody(client, db, gente, lineas, waha):
    linea = lineas["general"]
    _hasta_el_qr(client, gente, waha, linea)
    client.delete(URL.format(linea), headers=gente["duenio"][1])
    r = _post(client, gente, "duenio", linea, paso=True)
    assert (r.status_code, r.json()["codigo"]) == (409, "sin_turno") and QR not in r.text
    assert _post(client, gente, "colega", linea).json()["paso"] == "qr"


def test_a_qr_that_could_not_be_read_leaves_no_mark(client, db, gente, lineas, waha):
    linea = lineas["general"]
    waha.estado, waha.falla["qr"] = "SCAN_QR_CODE", 422
    assert _post(client, gente, "duenio", linea).json()["paso"] == "iniciando"
    waha.escanean(AJENO)
    assert _post(client, gente, "duenio", linea, paso=True).json()["codigo"] == "otro_numero_externo"
    assert waha.acciones == []


def test_a_logout_without_an_answer_is_audited_as_unconfirmed(client, db, gente, lineas, waha, caplog):
    linea = lineas["general"]
    _hasta_el_qr(client, gente, waha, linea)
    waha.escanean(AJENO)
    waha.falla["logout"] = "timeout"
    assert _post(client, gente, "duenio", linea, paso=True).status_code == 504
    assert [(v["resultado"], v["ultimos4"]) for v in _vinculos(db)] == [("otro_numero_sin_confirmar", "0907")]
    assert f"phone {linea}" in caplog.text and AJENO not in caplog.text


def test_the_list_never_erases_the_mark_of_an_attempt_begun_while_it_read(client, db, gente, lineas, waha, monkeypatch):
    linea, original = lineas["general"], Waha.__call__

    def con_intento(self, request):
        db.query(WhatsappPhone).filter_by(id=linea).update({"vinculando_qr_at": _ahora()})
        db.commit()
        return original(self, request)

    with monkeypatch.context() as m:
        m.setattr(Waha, "__call__", con_intento)
        client.get(LISTA, headers=gente["colega"][1])
    assert db.query(WhatsappPhone.vinculando_qr_at).filter_by(id=linea).scalar() is not None


def test_a_number_ending_in_the_same_digits_is_audited_and_starts_its_own_pass(client, db, gente, lineas):
    linea, h = lineas["general"], gente["config"][1]
    db.query(WhatsappPhone).filter_by(id=linea).update({"pass_offset": 500})
    db.commit()
    antes = db.query(Auditoria).count()
    r = client.patch(f"/api/whatsapp/lineas/{linea}", json={"numero": "351 000-0860"}, headers=h)
    assert r.status_code == 200, r.text
    assert db.query(Auditoria).count() == antes + 1
    assert db.query(WhatsappPhone.pass_offset).filter_by(id=linea).scalar() is None


def test_a_line_without_its_number_is_not_activated(client, db, gente, lineas):
    linea, h = lineas["sin_numero"], gente["config"][1]
    db.query(WhatsappPhone).filter_by(id=linea).update({"active": False})
    db.commit()
    datos = {"activa": True, "confirmar_sin_familiares": True}
    r = client.patch(f"/api/whatsapp/lineas/{linea}", json=datos, headers=h)
    assert (r.status_code, r.json()["codigo"]) == (409, "falta_numero")
    r = client.patch(f"/api/whatsapp/lineas/{linea}", json={**datos, "numero": "11 0000-0860"}, headers=h)
    assert r.status_code == 200 and r.json()["activa"] is True
