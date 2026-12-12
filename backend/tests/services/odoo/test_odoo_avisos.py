"""Odoo notices in the Pricing bell (study §9, §9.5): a 5-minute job reads Odoo with EACH user's own client and creates
`agenda.*` notices (tipo, item_id = the Odoo record id, user_id, a ready mensaje).

The per-user Odoo client is a fake that answers by (model, query) and records every call; the REAL P1 `cliente_para`
still decides who may be read (permission and a usable key), so these tests also prove that a user without access is
skipped. Every key here is INVENTED.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import pytest
from cryptography.fernet import Fernet

from app.core.config import settings
from app.core.security import get_password_hash
from app.models.notificacion import Notificacion, SeveridadNotificacion
from app.models.odoo_aviso import OdooAvisoEnviado, OdooAvisoRegistro, OdooAvisoUsuario
from app.models.usuario import AuthProvider, RolUsuario, Usuario
from app.services.odoo import avisos
from app.services.odoo.credenciales import PERMISO_USAR, cliente_para, guardar_credencial
from app.services.odoo.rpc import OdooNoResponde

KEY_A = "odookey-AAAA-0123456789abcdef0123456789abcdef"
KEY_B = "odookey-BBBB-fedcba9876543210fedcba9876543210"
KEY_C = "odookey-CCCC-00112233445566778899aabbccddeeff"
VENCE = datetime(2027, 6, 1, tzinfo=timezone.utc)
# 12:00 in Buenos Aires (UTC-3): after 09:00
AHORA = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)
ANTES_DE_LAS_9 = datetime(2026, 12, 9, 11, 0, tzinfo=timezone.utc)  # 08:00 BA
CINCO = timedelta(minutes=5)

YO_UID, YO_PARTNER = 41, 141
COLEGA_UID, COLEGA_PARTNER = 42, 142


def _tarea(**cambios: Any) -> dict:
    return {
        "id": 9,
        "name": "Llamar a Quiroga",
        "project_id": [3, "Ventas"],
        "stage_id": [11, "Nueva"],
        "user_ids": [YO_UID],
        "write_uid": [COLEGA_UID, "Colega en Odoo"],
        "write_date": "2026-12-09 15:03:00",
        "state": "01_in_progress",
        **cambios,
    }


def _evento(**cambios: Any) -> dict:
    return {
        "id": 70,
        "name": "Visita Quiroga",
        "start": "2026-12-09 15:10:00",
        "stop": "2026-12-09 16:00:00",
        "allday": False,
        "start_date": False,
        "partner_ids": [YO_PARTNER, COLEGA_PARTNER],
        "write_uid": [COLEGA_UID, "Colega en Odoo"],
        "write_date": "2026-12-09 15:03:00",
        **cambios,
    }


def _asistente(evento_id: int = 70, estado: str = "accepted", creador: list = None) -> dict:
    return {
        "id": 500 + evento_id,
        "event_id": [evento_id, "x"],
        "partner_id": [YO_PARTNER, "Yo"],
        "state": estado,
        "create_uid": creador or [COLEGA_UID, "Colega en Odoo"],
    }


def _cumple(dominio: list, fila: dict) -> bool:
    """Odoo's prefix-notation domain (implicit AND, `|`, `&`) evaluated on one row, for the ops the job uses."""

    def termino(i: int) -> tuple[bool, int]:
        t = dominio[i]
        if t in ("|", "&"):
            a, i = termino(i + 1)
            b, i = termino(i)
            return (a or b) if t == "|" else (a and b), i
        campo, op, valor = t
        v = fila.get(campo)
        if op == "in":
            ok = bool(set(v) & set(valor)) if isinstance(v, list) else v in valor
        elif op == "not in":
            ok = v not in valor
        else:
            ok = {">": v > valor, ">=": v >= valor, "<": v < valor, "<=": v <= valor, "=": v == valor}[op]
        return ok, i + 1

    i, resultado = 0, True
    while i < len(dominio):
        ok, i = termino(i)
        resultado = resultado and ok
    return resultado


def _como_odoo(filas: list[dict], dominio: list, kwargs: dict) -> list[dict]:
    """What a real Odoo answers: filter by the domain, sort by `order` (write_date and/or id), cut at `limit`."""
    campos = [parte.split()[0] for parte in (kwargs.get("order") or "id asc").split(",")]
    elegidas = sorted((f for f in filas if _cumple(dominio, f)), key=lambda f: tuple(f[c] for c in campos))
    return elegidas[: kwargs["limit"]] if kwargs.get("limit") else elegidas


class FakeCliente:
    """One user's Odoo client. Answers each read from `datos` by what the domain asks; records every call. With
    `datos["como_odoo"]` the change reads (tasks, events) filter, sort and cut like a real Odoo."""

    def __init__(self, uid: int, partner_id: Optional[int], datos: dict) -> None:
        self.uid = uid
        self.partner_id = partner_id
        self.datos = datos
        self.llamadas: list[tuple[str, str, tuple, dict]] = []

    def call(self, model: str, method: str, *args: Any, **kwargs: Any) -> Any:
        self.llamadas.append((model, method, args, kwargs))
        if self.datos.get("error") is not None:
            raise self.datos["error"]
        dominio = args[0] if args else []
        if (model, method) == ("project.task", "search_read"):
            if any(t[0] == "date_deadline" for t in dominio if isinstance(t, tuple)):
                return self.datos.get("vencen", [])
            if self.datos.get("como_odoo"):
                return _como_odoo(self.datos.get("tareas", []), dominio, kwargs)
            return self.datos.get("tareas", [])
        if (model, method) == ("calendar.event", "search_read"):
            if ("allday", "=", False) in dominio:
                return self.datos.get("pronto", [])
            if ("allday", "=", True) in dominio:
                return self.datos.get("todo_el_dia", [])
            return self.datos.get("eventos", [])
        if (model, method) == ("calendar.attendee", "search_read"):
            return self.datos.get("asistentes", [])
        raise AssertionError(f"unexpected Odoo call {model}.{method}")

    def de(self, model: str, method: str) -> list[tuple]:
        return [c for c in self.llamadas if c[0] == model and c[1] == method]


@pytest.fixture
def claves(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ODOO_CREDENTIALS_KEYS", Fernet.generate_key().decode())


def _usuario(db, rol, username: str, nombre: str) -> Usuario:
    usuario = Usuario(
        username=username,
        email=f"{username}@example.com",
        nombre=nombre,
        password_hash=get_password_hash("x"),
        rol=RolUsuario.VENTAS,
        rol_id=rol.id,
        auth_provider=AuthProvider.LOCAL,
        activo=True,
    )
    db.add(usuario)
    db.flush()
    return usuario


@pytest.fixture
def yo(db, active_user, rol_ventas, grant_permiso, claves) -> Usuario:
    grant_permiso(rol_ventas, PERMISO_USAR)
    guardar_credencial(db, active_user.id, YO_UID, KEY_A, VENCE, odoo_partner_id=YO_PARTNER)
    db.commit()
    return active_user


@pytest.fixture
def colega(db, rol_ventas, yo) -> Usuario:
    """A Pricing user whose Odoo twin is uid 42 (so Odoo's write_uid 42 is shown as him)."""
    otro = _usuario(db, rol_ventas, "colega", "Ana Colega")
    guardar_credencial(db, otro.id, COLEGA_UID, KEY_B, VENCE, odoo_partner_id=COLEGA_PARTNER)
    db.commit()
    return otro


@pytest.fixture
def odoo() -> dict[int, dict]:
    """Per Odoo uid: what that user's fake client answers."""
    return {YO_UID: {}, COLEGA_UID: {}, 43: {}}


@pytest.fixture
def clientes(odoo) -> dict[int, FakeCliente]:
    return {}


@pytest.fixture
def correr(db, odoo, clientes):
    """Runs the job at `ahora`; the real `cliente_para` checks access, then the user's fake client answers."""

    def fabrica(sesion, usuario: Usuario) -> FakeCliente:
        real = cliente_para(sesion, usuario)
        cliente = FakeCliente(real.uid, real.partner_id, odoo[real.uid])
        clientes[real.uid] = cliente
        return cliente

    def run(ahora: datetime) -> dict[str, int]:
        clientes.clear()
        return avisos.revisar_avisos(db, ahora=ahora, cliente_de=fabrica)

    return run


def _avisos(db, usuario: Usuario) -> list[tuple[str, Optional[int], str]]:
    filas = db.query(Notificacion).filter(Notificacion.user_id == usuario.id).order_by(Notificacion.id).all()
    return [(n.tipo, n.item_id, n.mensaje) for n in filas]


class TestPrimeraVez:
    def test_the_first_run_for_a_user_takes_the_snapshot_and_sends_nothing(self, db, yo, colega, odoo, correr):
        odoo[YO_UID].update(
            tareas=[_tarea()],
            vencen=[{**_tarea(), "date_deadline": "2026-12-09 20:00:00"}],
            eventos=[_evento()],
            pronto=[_evento()],
            asistentes=[_asistente()],
        )

        correr(AHORA)

        assert _avisos(db, yo) == []
        assert db.get(OdooAvisoUsuario, yo.id) is not None
        registros = db.query(OdooAvisoRegistro).filter_by(usuario_id=yo.id).all()
        assert {(r.modelo, r.registro_id, r.etapa_id) for r in registros} == {("tarea", 9, 11), ("evento", 70, None)}


class TestTareaAsignada:
    def test_an_assignment_by_someone_else_is_one_notice_naming_the_pricing_user(
        self, db, yo, colega, odoo, correr, clientes
    ):
        correr(AHORA)
        odoo[YO_UID]["tareas"] = [_tarea()]

        correr(AHORA + CINCO)
        correr(AHORA + 2 * CINCO)

        assert _avisos(db, yo) == [
            ("agenda.tarea_asignada", 9, "Te asignaron una tarea: Llamar a Quiroga (Ventas), por Ana Colega")
        ]
        fila = db.query(Notificacion).filter_by(user_id=yo.id).one()
        assert fila.severidad == SeveridadNotificacion.INFO
        # only what changed since the last check (minus one minute) is read
        dominio = clientes[YO_UID].de("project.task", "search_read")[0][2][0]
        assert ("write_date", ">", "2026-12-09 15:04:00") in dominio  # last check AHORA + 5 min, minus 1 min

    def test_an_assigner_without_a_twin_is_named_as_in_odoo(self, db, yo, odoo, correr):
        correr(AHORA)
        odoo[YO_UID]["tareas"] = [_tarea(write_uid=[77, "Externo"], project_id=False)]

        correr(AHORA + CINCO)

        assert _avisos(db, yo) == [
            ("agenda.tarea_asignada", 9, "Te asignaron una tarea: Llamar a Quiroga, por Externo")
        ]

    def test_assigning_myself_is_no_notice(self, db, yo, odoo, correr):
        correr(AHORA)
        odoo[YO_UID]["tareas"] = [_tarea(write_uid=[YO_UID, "Yo"])]

        correr(AHORA + CINCO)

        assert _avisos(db, yo) == []

    def test_a_task_i_was_already_assigned_to_is_no_assignment_notice(self, db, yo, colega, odoo, correr):
        odoo[YO_UID]["tareas"] = [_tarea()]
        correr(AHORA)

        odoo[YO_UID]["tareas"] = [_tarea(write_date="2026-12-09 15:04:00")]
        correr(AHORA + CINCO)

        assert _avisos(db, yo) == []


class TestTareaEtapa:
    def test_a_stage_change_by_someone_else_is_a_notice(self, db, yo, colega, odoo, correr):
        odoo[YO_UID]["tareas"] = [_tarea()]
        correr(AHORA)
        odoo[YO_UID]["tareas"] = [_tarea(stage_id=[12, "En curso"], write_date="2026-12-09 15:04:00")]

        correr(AHORA + CINCO)
        correr(AHORA + 2 * CINCO)

        assert _avisos(db, yo) == [
            ("agenda.tarea_etapa", 9, "Tarea movida a En curso: Llamar a Quiroga (Ventas), por Ana Colega")
        ]

    def test_moving_it_myself_is_no_notice(self, db, yo, odoo, correr):
        odoo[YO_UID]["tareas"] = [_tarea()]
        correr(AHORA)
        odoo[YO_UID]["tareas"] = [_tarea(stage_id=[12, "En curso"], write_uid=[YO_UID, "Yo"])]

        correr(AHORA + CINCO)

        assert _avisos(db, yo) == []


class TestTareaVence:
    def test_due_today_and_overdue_tasks_are_noticed_once_per_day_from_9_ba(self, db, yo, odoo, correr, clientes):
        correr(ANTES_DE_LAS_9 - CINCO)
        odoo[YO_UID]["vencen"] = [
            {**_tarea(), "date_deadline": "2026-12-09 20:00:00"},
            {**_tarea(id=10, name="Mandar presupuesto"), "date_deadline": "2026-12-07 13:00:00"},
        ]

        correr(ANTES_DE_LAS_9)
        assert _avisos(db, yo) == []
        assert all("date_deadline" not in str(c) for c in clientes[YO_UID].de("project.task", "search_read"))

        correr(AHORA)
        correr(AHORA + CINCO)
        assert _avisos(db, yo) == [
            ("agenda.tarea_vence", 9, "Vence hoy: Llamar a Quiroga (Ventas)"),
            ("agenda.tarea_vence", 10, "Vencida: Mandar presupuesto (Ventas)"),
        ]
        dominio = clientes[YO_UID].de("project.task", "search_read")[-1][2][0]
        assert ("state", "not in", ["1_done", "1_canceled"]) in dominio
        # tomorrow 00:00 Buenos Aires, in Odoo's UTC
        assert ("date_deadline", "<", "2026-12-10 03:00:00") in dominio

        correr(AHORA + timedelta(days=1))
        assert len(_avisos(db, yo)) == 4


class TestEventoPronto:
    def test_an_event_in_the_next_15_minutes_is_noticed_once(self, db, yo, odoo, correr, clientes):
        correr(AHORA - CINCO)
        odoo[YO_UID].update(pronto=[_evento()], asistentes=[_asistente()])

        correr(AHORA)
        correr(AHORA + timedelta(minutes=2))

        assert _avisos(db, yo) == [("agenda.evento_pronto", 70, "En 15 min: Visita Quiroga, 12:10")]
        dominio = next(
            c[2][0] for c in clientes[YO_UID].de("calendar.event", "search_read") if ("allday", "=", False) in c[2][0]
        )
        assert ("partner_ids", "in", [YO_PARTNER]) in dominio
        assert ("start", ">", "2026-12-09 15:02:00") in dominio
        assert ("start", "<=", "2026-12-09 15:17:00") in dominio

    def test_a_declined_event_is_no_notice(self, db, yo, odoo, correr):
        correr(AHORA - CINCO)
        odoo[YO_UID].update(pronto=[_evento()], asistentes=[_asistente(estado="declined")])

        correr(AHORA)

        assert _avisos(db, yo) == []

    def test_all_day_events_are_noticed_from_09_00_buenos_aires_on_their_day(self, db, yo, odoo, correr, clientes):
        dia = _evento(id=71, name="Inventario", allday=True, start="2026-12-09 08:00:00", start_date="2026-12-09")
        correr(ANTES_DE_LAS_9 - CINCO)
        odoo[YO_UID].update(todo_el_dia=[dia], asistentes=[_asistente(71)])

        correr(ANTES_DE_LAS_9)
        assert _avisos(db, yo) == []
        assert not [c for c in clientes[YO_UID].de("calendar.event", "search_read") if ("allday", "=", True) in c[2][0]]

        correr(AHORA)
        correr(AHORA + CINCO)
        assert _avisos(db, yo) == [("agenda.evento_pronto", 71, "Hoy: Inventario, todo el día")]
        llamada = [c for c in clientes[YO_UID].de("calendar.event", "search_read") if ("allday", "=", True) in c[2][0]]
        assert ("start_date", "=", "2026-12-09") in llamada[0][2][0]


class TestEventoInvitacion:
    def test_being_added_by_someone_else_is_one_notice(self, db, yo, colega, odoo, correr):
        correr(AHORA - CINCO)
        odoo[YO_UID].update(eventos=[_evento(start="2026-12-10 13:30:00")], asistentes=[_asistente()])

        correr(AHORA)
        correr(AHORA + CINCO)

        assert _avisos(db, yo) == [
            ("agenda.evento_invitacion", 70, "Te invitaron a un evento: Visita Quiroga, 10/12 10:30, por Ana Colega")
        ]

    def test_adding_myself_is_no_notice(self, db, yo, odoo, correr):
        correr(AHORA - CINCO)
        odoo[YO_UID].update(
            eventos=[_evento(start="2026-12-10 13:30:00")], asistentes=[_asistente(creador=[YO_UID, "Yo"])]
        )

        correr(AHORA)

        assert _avisos(db, yo) == []


class TestUsuariosOmitidos:
    def test_users_without_access_or_with_odoo_failing_are_skipped_and_the_rest_still_processed(
        self, db, yo, colega, rol_ventas, odoo, correr, caplog: pytest.LogCaptureFixture
    ):
        sin_clave = _usuario(db, rol_ventas, "sinclave", "Sin Clave")
        tercero = _usuario(db, rol_ventas, "tercero", "Tercero")
        guardar_credencial(db, tercero.id, 43, KEY_C, VENCE, odoo_partner_id=143)
        db.commit()
        correr(AHORA - CINCO)
        error = f"Odoo Server Error {KEY_B} traceback"
        odoo[COLEGA_UID]["error"] = OdooNoResponde("project.task.search_read", error)
        odoo[43].update(tareas=[_tarea(user_ids=[43], write_uid=[YO_UID, "Yo"])])

        caplog.set_level("DEBUG")
        resultado = correr(AHORA)

        assert resultado == {"usuarios": 4, "omitidos": 2, "avisos": 1}
        assert _avisos(db, sin_clave) == [] and _avisos(db, colega) == []
        assert _avisos(db, tercero) == [
            ("agenda.tarea_asignada", 9, "Te asignaron una tarea: Llamar a Quiroga (Ventas), por Test User")
        ]
        textos = [n.mensaje for n in db.query(Notificacion).all()]
        textos += [r.getMessage() for r in caplog.records]
        for texto in textos:
            assert KEY_A not in texto and KEY_B not in texto and KEY_C not in texto
            assert "Server Error" not in texto and "traceback" not in texto

    def test_a_skipped_user_keeps_his_last_check_so_the_next_run_reads_from_there(self, db, yo, odoo, correr):
        correr(AHORA - CINCO)
        odoo[YO_UID]["error"] = OdooNoResponde("x", "down")

        correr(AHORA)

        revisado = db.get(OdooAvisoUsuario, yo.id).revisado_el
        assert revisado.replace(tzinfo=None) == (AHORA - CINCO).replace(tzinfo=None)


class TestFallasInesperadas:
    def test_a_non_odoo_exception_for_one_user_skips_only_him_and_logs_only_its_class(
        self, db, yo, colega, odoo, correr, caplog: pytest.LogCaptureFixture
    ):
        correr(AHORA - CINCO)
        odoo[YO_UID]["error"] = ValueError(f"bad date {KEY_A}")
        odoo[COLEGA_UID]["tareas"] = [_tarea(user_ids=[COLEGA_UID], write_uid=[YO_UID, "Yo"])]

        caplog.set_level("DEBUG")
        resultado = correr(AHORA)

        assert resultado == {"usuarios": 2, "omitidos": 1, "avisos": 1}
        assert [tipo for tipo, _, _ in _avisos(db, colega)] == ["agenda.tarea_asignada"]
        logs = [r.getMessage() for r in caplog.records]
        assert any("ValueError" in m and str(yo.id) in m for m in logs)
        assert all(KEY_A not in m and "bad date" not in m for m in logs)

    def test_an_event_starting_soon_without_a_start_is_skipped(self, db, yo, odoo, correr):
        correr(AHORA - CINCO)
        odoo[YO_UID].update(
            pronto=[_evento(start=False), _evento(id=71, name="Otra")],
            asistentes=[_asistente(), _asistente(71)],
        )

        resultado = correr(AHORA)

        assert resultado["omitidos"] == 0
        assert _avisos(db, yo) == [("agenda.evento_pronto", 71, "En 15 min: Otra, 12:10")]


class TestCambiosPorTandas:
    def test_changes_are_read_oldest_first(self, db, yo, odoo, correr, clientes):
        correr(AHORA - CINCO)

        correr(AHORA)

        cambios = [
            c
            for c in clientes[YO_UID].de("project.task", "search_read")
            + clientes[YO_UID].de("calendar.event", "search_read")
            if ("write_date", ">", "2026-12-09 14:54:00") in c[2][0]
        ]
        assert len(cambios) == 2
        assert all(c[3].get("order") == "write_date asc, id asc" for c in cambios)

    def test_when_the_limit_is_hit_the_next_run_continues_after_the_last_change_read(
        self, db, yo, colega, odoo, correr, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(avisos, "LIMITE", 2)
        correr(AHORA - CINCO)
        odoo[YO_UID]["como_odoo"] = True
        odoo[YO_UID]["tareas"] = [
            _tarea(id=9, write_date="2026-12-09 14:57:00"),
            _tarea(id=10, write_date="2026-12-09 14:58:00"),
            _tarea(id=11, write_date="2026-12-09 14:59:00"),
        ]

        correr(AHORA)
        assert [item for _, item, _ in _avisos(db, yo)] == [9, 10]

        correr(AHORA + CINCO)
        assert [item for _, item, _ in _avisos(db, yo)] == [9, 10, 11]
        assert db.get(OdooAvisoUsuario, yo.id).revisado_el.replace(tzinfo=None) == (AHORA + CINCO).replace(tzinfo=None)

    def test_more_changes_than_the_limit_in_one_second_never_stall_the_user(
        self, db, yo, colega, odoo, correr, monkeypatch: pytest.MonkeyPatch
    ):
        # a bulk import: five changes in the same second, read two at a time
        monkeypatch.setattr(avisos, "LIMITE", 2)
        correr(AHORA - CINCO)
        odoo[YO_UID]["como_odoo"] = True
        odoo[YO_UID]["tareas"] = [_tarea(id=i, write_date="2026-12-09 14:58:00") for i in (20, 21, 22, 23, 24)]
        odoo[YO_UID]["tareas"].append(_tarea(id=25, write_date="2026-12-09 14:58:01"))

        for vuelta in range(5):
            correr(AHORA + vuelta * CINCO)

        assert [item for _, item, _ in _avisos(db, yo)] == [20, 21, 22, 23, 24, 25]

    def test_a_cursor_ends_once_the_backlog_is_read(self, db, yo, colega, odoo, correr, clientes, monkeypatch):
        monkeypatch.setattr(avisos, "LIMITE", 2)
        correr(AHORA - CINCO)
        odoo[YO_UID]["como_odoo"] = True
        odoo[YO_UID]["tareas"] = [_tarea(id=i, write_date="2026-12-09 14:58:00") for i in (20, 21, 22)]
        for vuelta in range(3):
            correr(AHORA + vuelta * CINCO)

        correr(AHORA + 3 * CINCO)

        # back to the normal read: everything since the last complete check (minus the margin)
        dominio = clientes[YO_UID].de("project.task", "search_read")[0][2][0]
        assert ("write_date", ">", "2026-12-09 15:09:00") in dominio


class TestUnaTransaccionPorUsuario:
    def test_a_failure_after_the_first_notice_rolls_back_all_of_that_users_run(
        self, db, yo, colega, odoo, correr, monkeypatch: pytest.MonkeyPatch
    ):
        odoo[YO_UID]["tareas"] = [_tarea(id=8)]
        correr(AHORA - CINCO)
        odoo[YO_UID].update(
            tareas=[_tarea(id=8, stage_id=[12, "En curso"]), _tarea()],
            eventos=[_evento(start="2026-12-10 13:30:00")],
            asistentes=[_asistente()],
        )
        real = avisos.NotificacionService.crear_notificacion
        llamadas = []

        def falla_la_segunda(self, *args, **kwargs):
            llamadas.append(kwargs.get("tipo"))
            if len(llamadas) == 2:
                raise RuntimeError("boom")
            return real(self, *args, **kwargs)

        monkeypatch.setattr(avisos.NotificacionService, "crear_notificacion", falla_la_segunda)

        resultado = correr(AHORA)

        assert resultado["omitidos"] == 1
        assert _avisos(db, yo) == []
        assert db.query(OdooAvisoEnviado).filter_by(usuario_id=yo.id).count() == 0
        registros = db.query(OdooAvisoRegistro).filter_by(usuario_id=yo.id).all()
        assert {(r.modelo, r.registro_id, r.etapa_id) for r in registros} == {("tarea", 8, 11)}
        revisado = db.get(OdooAvisoUsuario, yo.id).revisado_el
        assert revisado.replace(tzinfo=None) == (AHORA - CINCO).replace(tzinfo=None)

        monkeypatch.setattr(avisos.NotificacionService, "crear_notificacion", real)
        correr(AHORA + CINCO)
        assert sorted(tipo for tipo, _, _ in _avisos(db, yo)) == [
            "agenda.evento_invitacion",
            "agenda.tarea_asignada",
            "agenda.tarea_etapa",
        ]


class TestPoda:
    def test_dedupe_rows_older_than_30_days_are_pruned(self, db, yo, odoo, correr):
        db.add(OdooAvisoEnviado(usuario_id=yo.id, codigo="viejo", creado_el=AHORA - timedelta(days=31)))
        db.add(OdooAvisoEnviado(usuario_id=yo.id, codigo="reciente", creado_el=AHORA - timedelta(days=29)))
        db.commit()

        correr(AHORA)

        assert [r.codigo for r in db.query(OdooAvisoEnviado).filter_by(usuario_id=yo.id)] == ["reciente"]
