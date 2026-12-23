"""One real call counts once in the three screens that show it: the call log, the customer detail and Mi día (owner
23/12). They all read the joined call of `registro`; the classes already saved stay on their leg and their seller.
Invented data; the day is Tuesday 2026-12-08."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from app.models.anura import AnuraCuenta, AnuraLlamada
from app.models.crm_clasificacion import CrmClasificacion
from app.models.rrhh_empleado import RRHHEmpleado, RRHHEmpleadoInterno
from app.models.tb_customer import TBCustomer
from app.services import crm_actividad as actividad
from app.services import crm_clasificaciones as clasificaciones
from app.services.anura import contacto_cliente, registro
from tests.routers.test_crm_actividad import _legajo, _usuario, conversaciones_falsas

DIA = date(2026, 12, 8)
ANA, BETO, VENTAS, PREAT = 4343, 4400, 800, 900
CLIENTE, NUMERO = 100, "1144445555"
BASE = datetime(2026, 12, 8, 13, 0, tzinfo=UTC)


def _tramo(db, n: int, segundo: int, direccion: str, cuenta: int, duracion: int, numero=None, **extra) -> AnuraLlamada:
    datos = {"estado": "ANSWERED", "segundos_facturados": duracion, "cuenta_nombre": f"C{cuenta}", "grabada": False}
    leg = AnuraLlamada(
        anura_id=n,
        fecha=BASE + timedelta(seconds=segundo),
        direccion=direccion,
        cuenta_id=cuenta,
        duracion_seg=duracion,
        numero_externo=numero,
        **{**datos, **extra},
    )
    db.add(leg)
    db.flush()
    return leg


@pytest.fixture()
def mundo(db, rol_ventas, monkeypatch):
    """Ana answers a call the Preatendedor passed to VENTAS and calls Beto's interno; Beto calls the customer."""
    monkeypatch.setattr(actividad, "hoy", lambda: date(2026, 12, 9))
    conversaciones_falsas(monkeypatch)
    ana, beto = _usuario(db, rol_ventas, "Ana Uno", sm_id=5), _usuario(db, rol_ventas, "Beto Dos", sm_id=6)
    _legajo(db, ana, ANA)
    _legajo(db, beto, BETO)
    db.add_all(
        [
            AnuraCuenta(id=ANA, nombre="Ventas1", tipo="Usuario"),
            AnuraCuenta(id=BETO, nombre="Ventas2", tipo="Usuario"),
            AnuraCuenta(id=VENTAS, nombre="VENTAS", tipo="Grupo"),
            AnuraCuenta(id=PREAT, nombre="Preatendedor", tipo="Preatendedor"),
            TBCustomer(comp_id=1, cust_id=CLIENTE, cust_name="CLIENTE UNO", cust_phone1=NUMERO),
        ]
    )
    legs = {
        "menu": _tramo(db, 1, 0, "IN", PREAT, 15, NUMERO, ultima_accion="IVR"),
        "pase": _tramo(db, 2, 15, "OUT", PREAT, 60, grabada=True),
        "atendio": _tramo(db, 3, 15, "IN", VENTAS, 60, NUMERO, segundos_facturados=50, cuenta_atendio_id=ANA),
        "llamo": _tramo(db, 4, 600, "OUT", ANA, 40),
        "llamado": _tramo(db, 5, 600, "IN", BETO, 40),
        "saliente": _tramo(db, 6, 1200, "OUT", BETO, 30, NUMERO),
    }
    return ana, beto, legs


def _registro(db, **filtro) -> tuple[list[registro.Fila], dict]:
    return registro.listar(
        db,
        registro.Filtro(DIA, DIA, **filtro),
        orden="fecha",
        descendente=False,
        limit=50,
        offset=0,
        ver_clientes=False,
    )


def _llamadas_de(db, usuario) -> list[dict]:
    return [i for i in clasificaciones.items(db, usuario.id, DIA)["items"] if i["origen"] == "llamada"]


def test_the_three_screens_show_the_same_calls_of_the_day(db, mundo) -> None:
    ana, beto, legs = mundo
    filas, totales = _registro(db)
    assert (totales["llamadas"], totales["atendidas"], totales["hablado_seg"]) == (3, 3, 120)

    # An internal call is on the day of each participant, as when the log is filtered by each of them.
    for usuario, cuenta, esperadas in ((ana, ANA, ["atendio", "llamo"]), (beto, BETO, ["llamado", "saliente"])):
        dia = actividad.leer_dia(db, usuario.id, DIA)
        _, del_filtro = _registro(db, quien=f"c{cuenta}")
        assert dia["llamadas"] == dia["sin_clasificar"] == del_filtro["llamadas"] == 2
        assert [i["id"] for i in _llamadas_de(db, usuario)] == [legs[x].id for x in esperadas]

    ficha = contacto_cliente.contacto(db, CLIENTE, hoy=DIA).llamadas
    del_cliente = [f for f in reversed(filas) if f.numero == NUMERO]
    assert [(c.fecha, c.duracion_seg, c.atendida, c.quien) for c in ficha] == [
        (f.fecha, f.hablado_seg, f.resultado == "atendida", f.quien) for f in del_cliente
    ]
    assert [(c.duracion_seg, c.atendida, c.entrante) for c in ficha] == [(30, True, False), (50, True, True)]


def test_an_internal_call_is_on_both_days_and_once_in_the_team_total(db, mundo) -> None:
    ana, beto, _ = mundo
    listado = actividad.listar(db, DIA, DIA, None)
    assert {v["usuario_id"]: v["dias"][0]["llamadas"] for v in listado["vendedores"]} == {ana.id: 2, beto.id: 2}
    assert [(e["fecha"], e["llamadas"]) for e in listado["equipo"]] == [(DIA, _registro(db)[1]["llamadas"])]
    assert listado["sin_atribuir"] == []


def test_an_internal_call_with_a_user_at_one_end_only_still_counts_for_them(db, mundo) -> None:
    """The 11 real calls of gbs's measure: received from an extension nobody in Pricing holds."""
    _, beto, _ = mundo
    _tramo(db, 7, 1800, "OUT", 5555, 20)
    recibida = _tramo(db, 8, 1800, "IN", BETO, 20)
    assert actividad.leer_dia(db, beto.id, DIA)["llamadas"] == 3
    assert _llamadas_de(db, beto)[-1]["id"] == recibida.id


def test_a_call_between_two_internos_of_one_person_counts_once_for_them(db, mundo) -> None:
    ana, _, _ = mundo
    legajo = db.query(RRHHEmpleado).filter_by(usuario_id=ana.id).one()
    db.add(RRHHEmpleadoInterno(empleado_id=legajo.id, anura_cuenta_id=4500))
    _tramo(db, 7, 1800, "OUT", ANA, 20)
    segunda = _tramo(db, 8, 1800, "IN", 4500, 20)
    assert actividad.leer_dia(db, ana.id, DIA)["llamadas"] == 3
    # The half that was already classified is the one shown.
    clase = CrmClasificacion(usuario_id=ana.id, fecha=DIA, origen="llamada", anura_llamada_id=segunda.id)
    clase.tipo = "seguimiento"
    db.add(clase)
    db.flush()
    dia = actividad.leer_dia(db, ana.id, DIA)
    assert (dia["llamadas"], dia["seguimientos"], dia["sin_clasificar"]) == (3, 1, 2)
    assert _llamadas_de(db, ana)[-1]["id"] == segunda.id


def test_each_end_of_an_internal_call_keeps_its_own_class(db, mundo) -> None:
    ana, beto, legs = mundo
    clasificaciones.clasificar(db, ana.id, DIA, "llamada", legs["llamo"].id, "cotizacion", None)
    clasificaciones.clasificar(db, beto.id, DIA, "llamada", legs["llamado"].id, "seguimiento", None)
    assert [i["tipo"] for i in _llamadas_de(db, ana)] == [None, "cotizacion"]
    assert [i["tipo"] for i in _llamadas_de(db, beto)] == ["seguimiento", None]
    guardadas = db.query(CrmClasificacion.usuario_id, CrmClasificacion.anura_llamada_id, CrmClasificacion.tipo)
    assert {tuple(g) for g in guardadas} == {
        (ana.id, legs["llamo"].id, "cotizacion"),
        (beto.id, legs["llamado"].id, "seguimiento"),
    }


def test_a_class_saved_on_another_record_of_the_call_is_neither_lost_nor_moved(db, mundo) -> None:
    """Whoever holds the Preatendedor's account had classified its menu record: it adds no call but keeps its class."""
    _, beto, legs = mundo
    legajo = db.query(RRHHEmpleado).filter_by(usuario_id=beto.id).one()
    db.add(RRHHEmpleadoInterno(empleado_id=legajo.id, anura_cuenta_id=PREAT))
    menu = legs["menu"].id
    db.flush()
    with pytest.raises(actividad.ActividadError) as error:  # a new class never goes there
        clasificaciones.clasificar(db, beto.id, DIA, "llamada", menu, "incidente", None)
    assert error.value.status == 404

    db.add(CrmClasificacion(usuario_id=beto.id, fecha=DIA, origen="llamada", anura_llamada_id=menu, tipo="incidente"))
    db.flush()
    dia = actividad.leer_dia(db, beto.id, DIA)
    assert (dia["llamadas"], dia["incidentes"], dia["sin_clasificar"]) == (2, 1, 2)
    primero = _llamadas_de(db, beto)[0]
    assert (primero["id"], primero["tipo"], primero["suma"], primero["pendiente"]) == (menu, "incidente", False, False)

    clasificaciones.clasificar(db, beto.id, DIA, "llamada", menu, "seguimiento", None)  # it can still be corrected
    clasificaciones.clasificar(db, beto.id, DIA, "llamada", menu, None, None)
    assert [i["id"] for i in _llamadas_de(db, beto)] == [legs["llamado"].id, legs["saliente"].id]


def test_a_leg_that_could_not_be_joined_is_listed_apart_and_not_counted(db, mundo) -> None:
    ana, _, _ = mundo
    suelto = _tramo(db, 9, 3000, "OUT", ANA, 25)  # an internal call without its other half
    assert _registro(db)[1]["sueltas"] == 1
    assert actividad.leer_dia(db, ana.id, DIA)["llamadas"] == 2
    ultimo = _llamadas_de(db, ana)[-1]
    assert (ultimo["id"], ultimo["suma"], ultimo["clasificable"]) == (suelto.id, False, True)


def test_a_transferred_call_recorded_only_on_the_transfer_can_be_played(db, mundo) -> None:
    _, _, legs = mundo
    transferida = contacto_cliente.contacto(db, CLIENTE, hoy=DIA).llamadas[-1]
    assert (transferida.anura_id, transferida.grabada) == (legs["pase"].anura_id, True)
    assert contacto_cliente.llamada_grabada(db, CLIENTE, transferida.anura_id) is True
    assert contacto_cliente.llamada_grabada(db, 999, transferida.anura_id) is False
    assert contacto_cliente.llamada_grabada(db, CLIENTE, legs["saliente"].anura_id) is False  # not recorded


def test_the_unattributed_row_counts_a_missed_transfer_once(db, mundo, monkeypatch) -> None:
    monkeypatch.setattr(actividad.settings, "ANURA_GRUPO_VENTAS", "VENTAS")
    perdida = {"estado": "NO ANSWER", "segundos_facturados": 0, "cuenta_nombre": "Ventas"}
    _tramo(db, 21, 5000, "IN", PREAT, 10, "1160000000", ultima_accion="IVR")
    _tramo(db, 22, 5010, "OUT", PREAT, 30)
    _tramo(db, 23, 5010, "IN", VENTAS, 30, "1160000000", **perdida)
    assert actividad.listar(db, DIA, DIA, None)["sin_atribuir"] == [{"fecha": DIA, "llamadas": 1}]


def test_the_customer_detail_keeps_the_newest_whole_calls_at_its_limit(db, mundo) -> None:
    """Each transferred call has two records with the number: the limit counts calls, not records."""
    for n in range(4):
        inicio = 10_000 + n * 9000
        _tramo(db, 100 + n * 3, inicio, "IN", PREAT, 15, NUMERO, ultima_accion="IVR")
        _tramo(db, 101 + n * 3, inicio + 15, "OUT", PREAT, 60 + n)
        _tramo(db, 102 + n * 3, inicio + 15, "IN", VENTAS, 60 + n, NUMERO, cuenta_atendio_id=ANA)
    assert [(f.hablado_seg, len(f.partes)) for f in registro.de_numeros(db, [NUMERO], 3)] == [(63, 3), (62, 3), (61, 3)]


def test_a_seller_without_interno_never_reads_the_calls(db, mundo, rol_ventas, monkeypatch) -> None:
    sin_interno = _usuario(db, rol_ventas, "Caro Tres", sm_id=7)
    monkeypatch.setattr(actividad.crm_llamadas, "leer", lambda *_a: pytest.fail("the calls were read"))
    assert "llamadas" not in actividad.leer_dia(db, sin_interno.id, DIA)
