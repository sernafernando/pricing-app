"""Link a line's phone from Pricing (owner 28/12). Shared lines: whoever reads WhatsApp; a seller's: its owner or
`whatsapp.config`. WAHA is a fake behind httpx.MockTransport with one session: nothing real is linked, started or
logged out. The QR reaches only who asked for it. Invented numbers."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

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
NUEVO = "5491100000733"  # no line's
VENDEDOR, OTRA, VIEJA = "5491100000861", "5491100000862", "5491100000863"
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
            session="Gral2", label="Otra general", active=True, numero=OTRA, owner_usuario_id=duenio
        ),
        "propia": WhatsappPhone(
            session="Vend", label="Vendedor", active=True, numero=VENDEDOR, sm_id=31, owner_usuario_id=duenio
        ),
        "sin_numero": WhatsappPhone(session="SinNum", label="Sin número", active=True),
        "apagada": WhatsappPhone(session="Vieja", label="Vieja", active=False, numero=VIEJA),
        "prueba": WhatsappPhone(session="test", label="Prueba", active=True, numero=PROPIO),
    }
    db.add_all(filas.values())
    db.commit()
    return {k: v.id for k, v in filas.items()}


def _post(client, gente, quien, phone_id, paso=False):
    return client.post(URL.format(phone_id) + ("/paso" if paso else ""), headers=gente[quien][1])


def _hasta_el_qr_desde(client, gente, waha, phone_id, quien) -> None:
    """From a phone just logged out, whose session starts by itself."""
    assert _post(client, gente, quien, phone_id).json()["paso"] == "iniciando"
    waha.estado = "SCAN_QR_CODE"
    assert _post(client, gente, quien, phone_id, paso=True).json()["paso"] == "qr"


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
        ("colega", "sin_numero", 409),
    ],
)
def test_who_may_link_which_line(client, gente, lineas, waha, quien, linea, codigo):
    r = _post(client, gente, quien, lineas[linea])
    assert r.status_code == codigo, r.text
    assert waha.acciones == (["restart"] if codigo == 200 else [])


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
    assert colega["Sin número"]["puede"] is True and colega["Ventas general"]["propia"] is False
    assert (lista("duenio")["Vendedor"]["aviso"], lista("duenio")["Vendedor"]["propia"]) == (True, True)
    assert lista("config")["Vendedor"]["aviso"] is False  # without the inbox, there is nowhere to tell him
    assert client.get(LISTA, headers=gente["nadie"][1]).status_code == 403
    assert waha.acciones == []


def test_whoever_configures_is_told_of_every_line_he_may_link(client, db, grant_permiso, lineas, waha):
    _, h = _usuario(db, grant_permiso, "jefe", ["whatsapp.ver", "whatsapp.config"])
    db.commit()
    filas = {x["linea"]: (x["aviso"], x["propia"], x["puede"]) for x in client.get(LISTA, headers=h).json()}
    assert set(filas) == {"Ventas general", "Otra general", "Vendedor", "Sin número"}
    assert set(filas.values()) == {(True, False, True)}


def test_an_attempt_on_one_line_never_holds_another(client, gente, lineas, waha):
    """Whoever left one line at its QR links the other one, and so does anybody else."""
    _hasta_el_qr(client, gente, waha, lineas["general"])
    for quien, linea in (("duenio", "propia"), ("colega", "general_con_duenio")):
        r = _post(client, gente, quien, lineas[linea])
        assert (r.status_code, r.json()["paso"]) == (200, "qr"), r.text
    assert _post(client, gente, "duenio", lineas["general"], paso=True).json()["paso"] == "qr"


def test_a_waha_that_does_not_answer_costs_one_read_and_shows_no_notice(client, gente, lineas, waha):
    waha.falla["session"] = "timeout"
    r = client.get(LISTA, headers=gente["config"][1])
    assert {x["estado"] for x in r.json()} == {"sin_dato"} and not any(x["puede"] for x in r.json())
    assert waha.gets == 1


# --- what it does to the session ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "estado,me,acciones,paso",
    [
        ("WORKING", VENDEDOR, [], "vinculada"),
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
    waha.escanean(VENDEDOR)
    r = _post(client, gente, "duenio", lineas["propia"], paso=True)
    assert r.json() == {
        "paso": "vinculada",
        "linea": "Vendedor",
        "ultimos4": "0861",
        "escaneado4": None,
        "qr": None,
    }
    assert waha.acciones == ["restart"]
    esperado = {"usuario": gente["duenio"][0].id, "linea": lineas["propia"], "resultado": "vinculada"}
    assert _vinculos(db) == [{**esperado, "ultimos4": "0861"} | {"linea": "Vendedor"}]
    assert _post(client, gente, "duenio", lineas["propia"], paso=True).status_code == 409
    assert len(_vinculos(db)) == 1


def test_a_failed_line_that_comes_back_without_a_qr_says_so_in_the_audit(client, db, gente, lineas, waha):
    _post(client, gente, "duenio", lineas["propia"])
    waha.escanean(VENDEDOR)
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
    assert (r.json()["paso"], r.json()["escaneado4"], r.json()["ultimos4"]) == ("otro_numero", "0907", "0861")
    assert waha.acciones == ["restart", "logout"] and AJENO not in r.text
    assert [(v["resultado"], v["ultimos4"]) for v in _vinculos(db)] == [("otro_numero", "0907")]
    assert db.get(WhatsappPhone, lineas["propia"]).numero == VENDEDOR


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
    assert _post(client, gente, "colega", linea).json()["paso"] == "otro_numero"  # before any list was read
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
    r = client.patch(url, json={"numero": "11 0000-0733"}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["numero"] == NUEVO
    fila = db.query(Auditoria).order_by(Auditoria.id.desc()).first()
    assert fila.valores_nuevos["numero"] == "0733" and NUEVO not in json.dumps(fila.valores_nuevos)
    assert _post(client, gente, "colega", linea).status_code == 200
    assert client.patch(url, json={"numero": "123"}, headers=h).status_code == 422
    assert client.patch(url, json={"numero": None}, headers=h).status_code == 422  # changed, never emptied
    assert db.query(WhatsappPhone.numero).filter_by(id=linea).scalar() == NUEVO
    assert client.patch(url, json={"numero": "11 0000-0733"}, headers=gente["duenio"][1]).status_code == 403


# --- crossed phones: a written number is one line's only, and scanning never changes it (owner 28/12) ------------------


@pytest.mark.parametrize("de_nuevo", [False, True])
@pytest.mark.parametrize("ajeno_de", [None, "activa", "inactiva"])
def test_a_line_with_its_number_accepts_only_that_phone(client, db, gente, lineas, waha, de_nuevo, ajeno_de):
    """The first time and any later one, whether the phone is nobody's or another line's (active or not)."""
    linea = lineas["general"]
    if ajeno_de:
        otra = lineas["propia" if ajeno_de == "activa" else "apagada"]
        db.query(WhatsappPhone).filter_by(id=otra).update({"numero": AJENO})
        db.commit()
    if de_nuevo:
        _hasta_el_qr(client, gente, waha, linea)
        waha.escanean(PROPIO)
        assert _post(client, gente, "duenio", linea, paso=True).json()["paso"] == "vinculada"
        waha.estado, waha.me = "FAILED", None
    waha.acciones.clear()
    _hasta_el_qr(client, gente, waha, linea)
    waha.escanean(AJENO)
    assert _post(client, gente, "duenio", linea, paso=True).json()["paso"] == "otro_numero"
    assert waha.acciones == ["restart", "logout"]
    assert db.query(WhatsappPhone.numero).filter_by(id=linea).scalar() == PROPIO


@pytest.mark.parametrize("activa", [True, False])
def test_a_number_cannot_be_written_in_two_lines(client, db, gente, lineas, activa):
    """It would let that phone be linked to either."""
    db.query(WhatsappPhone).filter_by(id=lineas["propia"]).update({"numero": AJENO, "active": activa})
    db.commit()
    h, antes = gente["config"][1], db.query(WhatsappPhone).count()
    respuestas = [
        client.patch(f"/api/whatsapp/lineas/{lineas[x]}", json={"numero": "11 0000-0907"}, headers=h)
        for x in ("sin_numero", "general")
    ]
    datos = {"session": "Nueva", "label": "Nueva", "owner_usuario_id": None, "numero": "11 0000-0907"}
    respuestas.append(client.post("/api/whatsapp/lineas", json=datos, headers=h))
    for r in respuestas:
        assert (r.status_code, r.json().get("codigo")) == (409, "numero_existente"), r.text
        assert "Vendedor" in r.json()["detail"]
    assert db.query(WhatsappPhone).filter_by(numero=AJENO).count() == 1 and db.query(WhatsappPhone).count() == antes
    # Its own line keeps it, and may be saved again with it.
    url = f"/api/whatsapp/lineas/{lineas['propia']}"
    assert client.patch(url, json={"numero": "11 0000-0907"}, headers=h).status_code == 200


def test_two_lines_that_already_share_a_number_are_not_linked(client, db, gente, lineas, waha):
    db.query(WhatsappPhone).filter_by(id=lineas["apagada"]).update(
        {"numero": "541100000860"}
    )  # the same, without the 9
    db.commit()
    waha.escanean(PROPIO)
    r = _post(client, gente, "colega", lineas["general"])
    assert (r.status_code, r.json()["codigo"]) == (409, "numero_repetido") and "Vieja" in r.json()["detail"]
    assert "quien configura WhatsApp" in r.json()["detail"] and waha.acciones == []


def test_the_list_never_unlinks_the_right_phone_linked_while_it_read(client, gente, lineas, waha, monkeypatch):
    linea = lineas["general"]
    _hasta_el_qr(client, gente, waha, linea)
    waha.escanean(None)
    client.delete(URL.format(linea), headers=gente["duenio"][1])
    waha.escanean(AJENO)
    original, antes = Waha.__call__, waha.gets

    def cambia(self, request):
        if self.gets > antes:  # after the first line, this one, was read
            self.me = PROPIO
        return original(self, request)

    monkeypatch.setattr(Waha, "__call__", cambia)
    assert _fila(client, gente, linea)["estado"] == "conectada"
    assert "logout" not in waha.acciones


def test_the_list_unlinks_nobody_once_its_time_is_over(client, gente, lineas, waha, monkeypatch):
    """The next reading does it: the page never waits for it past the list's own limit."""
    linea = lineas["general"]
    _hasta_el_qr(client, gente, waha, linea)
    waha.escanean(None)
    client.delete(URL.format(linea), headers=gente["duenio"][1])
    waha.escanean(AJENO)
    antes = waha.gets
    # Slow from the first line read on.
    reloj = SimpleNamespace(monotonic=lambda: 100.0 if waha.gets > antes else 0.0)
    monkeypatch.setattr(vinculacion, "time", reloj)
    assert _fila(client, gente, linea)["estado"] == "otro_numero"
    assert "logout" not in waha.acciones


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


# --- a line without its number: whoever links it writes it first (owner 28/12) -----------------------------------------


def _numero(db, linea):
    return db.query(WhatsappPhone.numero).filter_by(id=linea).scalar()


def _cargas(db) -> list[tuple]:
    filas = db.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.WHATSAPP_LINEA_EDITADA)
    return [(f.usuario_id, f.entidad_id, f.valores_anteriores, f.valores_nuevos) for f in filas]


def _fila(client, gente, linea, quien="colega") -> dict:
    [fila] = [x for x in client.get(LISTA, headers=gente[quien][1]).json() if x["phone_id"] == linea]
    return fila


def _empezar(client, gente, linea, numero, quien="colega"):
    return client.post(URL.format(linea), headers=gente[quien][1], json={"numero": numero})


@pytest.mark.parametrize("conectado", [False, True])
def test_a_line_without_its_number_is_offered_and_asks_for_it(client, db, gente, lineas, waha, conectado):
    """Also with a phone already connected: its number is never taken by itself."""
    linea = lineas["sin_numero"]
    if conectado:
        waha.escanean(NUEVO)
    fila = _fila(client, gente, linea)
    assert (fila["estado"], fila["puede"], fila["aviso"]) == (
        "falta_numero" if conectado else "desvinculada",
        True,
        True,
    )
    for cuerpo in (None, {}, {"numero": " "}):
        r = client.post(URL.format(linea), headers=gente["colega"][1], json=cuerpo)
        assert (r.status_code, r.json()["codigo"]) == (409, "falta_numero")
    assert _numero(db, linea) is None and waha.acciones == []
    assert db.query(WhatsappPhone.vinculando_usuario_id).filter_by(id=linea).scalar() is None


def test_its_number_is_written_once_and_only_that_phone_gets_in(client, db, gente, lineas, waha):
    linea, quien = lineas["sin_numero"], gente["colega"][0].id
    r = _empezar(client, gente, linea, "11 0000-0733")
    assert (r.json()["paso"], r.json()["ultimos4"]) == ("iniciando", "0733"), r.text
    assert NUEVO not in r.text and _numero(db, linea) == NUEVO
    assert _cargas(db) == [(quien, linea, {"numero": None}, {"numero": "0733"})]
    waha.estado = "SCAN_QR_CODE"
    _post(client, gente, "colega", linea, paso=True)
    waha.escanean(AJENO)
    assert _post(client, gente, "colega", linea, paso=True).json()["paso"] == "otro_numero"
    assert "logout" in waha.acciones and _numero(db, linea) == NUEVO
    _hasta_el_qr_desde(client, gente, waha, linea, "colega")
    waha.escanean(NUEVO)
    assert _post(client, gente, "colega", linea, paso=True).json()["paso"] == "vinculada"


def test_a_written_number_is_not_changed_from_the_window(client, db, gente, lineas, waha):
    linea = lineas["general"]
    r = _empezar(client, gente, linea, "11 0000-0733")
    assert (r.status_code, r.json()["codigo"]) == (409, "numero_escrito") and "0860" in r.json()["detail"]
    assert _numero(db, linea) == PROPIO and _cargas(db) == [] and waha.acciones == []
    assert _empezar(client, gente, linea, "11 0000-0860", quien="duenio").status_code == 200  # nor holds the line


@pytest.mark.parametrize("numero,codigo", [("123", 422), ("11 0000-0861", 409)])
def test_a_number_that_cannot_be_the_lines_is_refused_and_holds_nobody(client, db, gente, lineas, waha, numero, codigo):
    linea = lineas["sin_numero"]
    r = _empezar(client, gente, linea, numero)
    assert r.status_code == codigo, r.text
    if codigo == 409:
        assert r.json()["codigo"] == "numero_existente" and "Vendedor" in r.json()["detail"]
    assert _numero(db, linea) is None and waha.acciones == []
    assert _empezar(client, gente, linea, "11 0000-0733", quien="duenio").status_code == 200


def test_who_may_not_link_the_line_does_not_write_its_number(client, db, gente, lineas, waha):
    db.query(WhatsappPhone).filter_by(id=lineas["propia"]).update({"numero": None})
    db.commit()
    assert _empezar(client, gente, lineas["propia"], "11 0000-0733").status_code == 404
    assert _numero(db, lineas["propia"]) is None


@pytest.mark.parametrize("caida", [False, True])
def test_a_wrong_phone_is_unlinked_also_when_the_window_was_closed_before_its_number_was_known(
    client, db, gente, lineas, waha, caida
):
    """WAHA had not said the number yet, or the session dropped after the scan and came back by itself."""
    linea = lineas["general"]
    _hasta_el_qr(client, gente, waha, linea)
    waha.escanean(None)
    client.delete(URL.format(linea), headers=gente["duenio"][1])
    if caida:
        waha.estado = "FAILED"
        assert _fila(client, gente, linea)["estado"] == "desvinculada"
    waha.escanean(AJENO)
    waha.falla["logout"] = 500
    assert _fila(client, gente, linea)["estado"] == "otro_numero"
    waha.falla.clear()
    assert _fila(client, gente, linea)["estado"] == "desvinculada"
    assert waha.acciones == ["restart", "logout"]
    assert [(v["resultado"], v["usuario"]) for v in _vinculos(db)] == [("otro_numero", gente["duenio"][0].id)]


def test_another_phone_linked_from_elsewhere_right_after_a_qr_is_unlinked_too(client, db, gente, lineas, waha):
    """Accepted: within `VIGENCIA` it cannot be told from one scanned whose session dropped and came back, and it is not
    the line's in any case. After it, `test_a_phone_linked_long_after_the_qr_is_nobodys`."""
    linea = lineas["general"]
    _hasta_el_qr(client, gente, waha, linea)
    client.delete(URL.format(linea), headers=gente["duenio"][1])
    waha.estado = "FAILED"
    client.get(LISTA, headers=gente["colega"][1])
    _pasa_el_tiempo(db, linea, 4)
    waha.escanean(AJENO)
    assert _fila(client, gente, linea)["estado"] == "desvinculada"
    assert waha.acciones == ["restart", "logout"]


def test_the_list_leaves_the_wrong_phone_to_the_window_still_open(client, gente, lineas, waha):
    _hasta_el_qr(client, gente, waha, lineas["general"])
    waha.escanean(AJENO)
    assert _fila(client, gente, lineas["general"])["estado"] == "otro_numero"
    assert "logout" not in waha.acciones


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


def test_a_number_ending_in_the_same_digits_is_audited_and_starts_its_own_pass(client, db, gente, lineas):
    linea, h = lineas["general"], gente["config"][1]
    db.query(WhatsappPhone).filter_by(id=linea).update({"pass_offset": 500})
    db.commit()
    antes = db.query(Auditoria).count()
    r = client.patch(f"/api/whatsapp/lineas/{linea}", json={"numero": "351 000-0860"}, headers=h)
    assert r.status_code == 200, r.text
    assert db.query(Auditoria).count() == antes + 1
    assert db.query(WhatsappPhone.pass_offset).filter_by(id=linea).scalar() is None


def test_a_line_without_its_number_is_activated_and_then_linked(client, db, gente, lineas, waha):
    linea, h = lineas["sin_numero"], gente["config"][1]
    db.query(WhatsappPhone).filter_by(id=linea).update({"active": False})
    db.commit()
    datos = {"activa": True, "confirmar_sin_familiares": True}
    r = client.patch(f"/api/whatsapp/lineas/{linea}", json=datos, headers=h)
    assert r.status_code == 200 and r.json()["activa"] is True, r.text
    assert _fila(client, gente, linea)["puede"] is True
