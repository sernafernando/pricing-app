"""CRM D4 PR 1a (handoffs/crm-d4-plan.md §6): a legajo's GBP vendedor (`usuarios.sm_id`), company WhatsApp numbers
(`whatsapp_phones.sm_id`) and Anura internos (`rrhh_empleado_internos`, several per person since owner 14/12), read
with `rrhh.ver` and written in one transaction with `rrhh.unificar`. Internos are shown by label, never by id. Invented
data."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from app.core.security import get_password_hash
from app.models.anura import AnuraCuenta, AnuraLlamada
from app.models.auditoria import Auditoria, TipoAccion
from app.models.rrhh_empleado import RRHHEmpleado, RRHHEmpleadoInterno
from app.models.rrhh_legajo_historial import RRHHLegajoHistorial
from app.models.tb_salesman import TBSalesman
from app.models.usuario import AuthProvider, RolUsuario, Usuario
from app.models.whatsapp import WhatsappChat, WhatsappPhone

UNIF = "/api/rrhh/empleados/{}/unificacion"
OPCIONES = "/api/rrhh/unificacion/opciones"
AHORA = datetime.now(timezone.utc)


@pytest.fixture()
def datos(db, active_user, rol_ventas):
    """Sellers 5 and 6; legajo 7 (Ana, the active user), legajo 8 (Beto, own user) and legajo 9 (no user); the
    shared line, two free lines and an inactive one; Anura accounts 101/102 seen lately and 900 seen long ago; Anura's
    accounts list knows 9400 (Recepción, extension 400, never called) and names 102 without an extension."""
    beto = Usuario(
        username="beto",
        email="beto@example.com",
        nombre="Beto",
        password_hash=get_password_hash("x"),
        rol=RolUsuario.VENTAS,
        rol_id=rol_ventas.id,
        auth_provider=AuthProvider.LOCAL,
        activo=True,
    )
    db.add_all(
        [
            beto,
            TBSalesman(comp_id=1, sm_id=5, sm_name="Vendedora Uno"),
            TBSalesman(comp_id=1, sm_id=6, sm_name="Vendedor Dos"),
        ]
    )
    db.flush()

    def empleado(legajo, nombre, apellido, usuario=None):
        e = RRHHEmpleado(
            nombre=nombre,
            apellido=apellido,
            dni=f"dni{legajo}",
            legajo=legajo,
            fecha_ingreso=date(2024, 1, 1),
            usuario_id=usuario.id if usuario else None,
        )
        db.add(e)
        return e

    def phone(session, label, active=True):
        p = WhatsappPhone(session=session, label=label, active=active)
        db.add(p)
        return p

    out = {
        "ana": empleado("7", "Ana", "Pérez", active_user),
        "beto": empleado("8", "Beto", "Gómez", beto),
        "sin": empleado("9", "Sin", "Usuario"),
        "general": phone("General", "Ventas general"),
        "l1": phone("Linea1", "Línea 1"),
        "l2": phone("Linea2", "Línea 2"),
        "baja": phone("Baja", "Línea vieja", active=False),
        "beto_user": beto,
    }
    for i, (cuenta, nombre, hace) in enumerate(
        [(101, "Interno 101", 1), (102, "Interno 102", 5), (900, "Interno viejo", 200)]
    ):
        db.add(
            AnuraLlamada(
                anura_id=i + 1,
                fecha=AHORA - timedelta(days=hace),
                direccion="saliente",
                cuenta_id=cuenta,
                cuenta_nombre=nombre,
                duracion_seg=0,
                segundos_facturados=0,
                grabada=False,
            )
        )
    db.add_all(
        [
            AnuraCuenta(id=9400, nombre="Recepción", extension="400", tipo="Usuario"),
            AnuraCuenta(id=102, nombre="Ventas2", extension=None, tipo="Usuario"),
        ]
    )
    db.flush()
    return out


@pytest.fixture()
def ver(rol_admin, grant_permiso) -> None:
    grant_permiso(rol_admin, "rrhh.ver")


@pytest.fixture()
def unificar(ver, rol_admin, grant_permiso) -> None:
    grant_permiso(rol_admin, "rrhh.unificar")


def _put(client, headers, empleado, **body):
    payload = {"sm_id": None, "phone_ids": [], "anura_cuenta_ids": [], "mover": False, **body}
    return client.put(UNIF.format(empleado.id), json=payload, headers=headers)


def _historial(db, empleado):
    rows = db.query(RRHHLegajoHistorial).filter_by(empleado_id=empleado.id).order_by(RRHHLegajoHistorial.id)
    return [(h.campo, h.valor_anterior, h.valor_nuevo) for h in rows]


def _internos(db, empleado) -> list[int]:
    rows = db.query(RRHHEmpleadoInterno).filter_by(empleado_id=empleado.id)
    return sorted(i.anura_cuenta_id for i in rows)


class TestPermisos:
    def test_reading_needs_rrhh_ver(self, client, admin_auth_headers, datos):
        assert client.get(UNIF.format(datos["ana"].id), headers=admin_auth_headers).status_code == 403
        assert client.get(OPCIONES, headers=admin_auth_headers).status_code == 403

    def test_writing_needs_rrhh_unificar_even_with_rrhh_ver(self, client, db, admin_auth_headers, datos, ver):
        r = _put(client, admin_auth_headers, datos["sin"], anura_cuenta_ids=[101])
        assert r.status_code == 403
        assert _internos(db, datos["sin"]) == []


class TestGuardar:
    def test_assigns_all_three_and_the_get_reflects_it(
        self, client, db, admin_auth_headers, admin_user, datos, unificar
    ):
        ana = datos["ana"]
        r = _put(client, admin_auth_headers, ana, sm_id=5, phone_ids=[datos["l1"].id], anura_cuenta_ids=[101])
        assert r.status_code == 200, r.text
        esperado = {
            "empleado_id": ana.id,
            "usuario_id": ana.usuario_id,
            "sm_id": 5,
            "vendedor": "Vendedora Uno",
            "whatsapp": [{"phone_id": datos["l1"].id, "label": "Línea 1", "session": "Linea1"}],
            "internos": [{"cuenta_id": 101, "nombre": "Interno 101"}],
        }
        assert r.json() == esperado
        assert client.get(UNIF.format(ana.id), headers=admin_auth_headers).json() == esperado
        # One source of truth per link: the user's sm_id, the phone's sm_id, the legajo's internos.
        db.refresh(datos["l1"])
        assert (db.get(Usuario, ana.usuario_id).sm_id, datos["l1"].sm_id) == (5, 5)
        assert _internos(db, ana) == [101]
        # The legajo history and the existing usuario-vendedor audit.
        assert _historial(db, ana) == [
            ("vendedor", None, "Vendedora Uno (5)"),
            ("interno_anura", None, "Interno 101"),
            ("whatsapp", None, "Línea 1"),
        ]
        (a,) = db.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.USUARIO_VENDEDOR_VINCULADO).all()
        assert (a.entidad_id, a.usuario_id, a.valores_nuevos) == (ana.usuario_id, admin_user.id, {"sm_id": 5})

    def test_unknown_legajo_is_404(self, client, admin_auth_headers, datos, unificar):
        r = client.put(UNIF.format(99999), json={"sm_id": None, "phone_ids": []}, headers=admin_auth_headers)
        assert r.status_code == 404

    @pytest.mark.parametrize("campo", ["sm_id", "phone_ids"])
    def test_a_legajo_without_user_gets_no_seller_nor_numbers(
        self, client, db, admin_auth_headers, datos, unificar, campo
    ):
        body = {"sm_id": 5} if campo == "sm_id" else {"phone_ids": [datos["l1"].id]}
        r = _put(client, admin_auth_headers, datos["sin"], **body)
        assert r.status_code == 422
        assert (
            r.json()["error"]["message"] == "El legajo no tiene usuario: creale uno para asignarle vendedor o números"
        )
        db.refresh(datos["l1"])
        assert datos["l1"].sm_id is None

    def test_a_legajo_without_user_takes_internos(self, client, db, admin_auth_headers, datos, unificar):
        r = _put(client, admin_auth_headers, datos["sin"], anura_cuenta_ids=[102])
        assert r.status_code == 200, r.text
        # Anura's accounts list names it (no extension known): its name, never the call history's nor the id.
        assert r.json()["internos"] == [{"cuenta_id": 102, "nombre": "Ventas2"}]

    def test_unknown_seller_is_422_and_nothing_changes(self, client, db, admin_auth_headers, datos, unificar):
        r = _put(client, admin_auth_headers, datos["ana"], sm_id=999, anura_cuenta_ids=[101])
        assert r.status_code == 422
        assert _internos(db, datos["ana"]) == []
        assert db.get(Usuario, datos["ana"].usuario_id).sm_id is None

    @pytest.mark.parametrize("cual", ["baja", "inexistente"])
    def test_unknown_or_inactive_phone_is_422(self, client, admin_auth_headers, datos, unificar, cual):
        phone_id = datos["baja"].id if cual == "baja" else 99999
        r = _put(client, admin_auth_headers, datos["ana"], sm_id=5, phone_ids=[phone_id])
        assert r.status_code == 422

    def test_a_taken_interno_is_409_naming_its_owner_then_moved(self, client, db, admin_auth_headers, datos, unificar):
        assert _put(client, admin_auth_headers, datos["beto"], anura_cuenta_ids=[101, 9400]).status_code == 200
        r = _put(client, admin_auth_headers, datos["sin"], anura_cuenta_ids=[9400])
        assert r.status_code == 409
        mensaje = r.json()["error"]["message"]
        assert "el interno Recepción (ext. 400) lo tiene el legajo 8 (Gómez, Beto)" in mensaje
        assert "9400" not in mensaje
        assert _internos(db, datos["sin"]) == []
        movido = _put(client, admin_auth_headers, datos["sin"], anura_cuenta_ids=[9400], mover=True)
        assert movido.status_code == 200, movido.text
        assert movido.json()["internos"] == [{"cuenta_id": 9400, "nombre": "Recepción (ext. 400)"}]
        # Beto loses only the moved one; both histories record it.
        assert (_internos(db, datos["beto"]), _internos(db, datos["sin"])) == ([101], [9400])
        assert _historial(db, datos["beto"])[-1] == ("interno_anura", "Recepción (ext. 400)", None)
        assert _historial(db, datos["sin"]) == [("interno_anura", None, "Recepción (ext. 400)")]

    def test_internos_are_added_and_removed_one_history_entry_each(
        self, client, db, admin_auth_headers, datos, unificar
    ):
        """Owner 14/12: a person may hold several internos (e.g. Recepción and Ventas2)."""
        ana = datos["ana"]
        assert _put(client, admin_auth_headers, ana, anura_cuenta_ids=[101]).status_code == 200
        r = _put(client, admin_auth_headers, ana, anura_cuenta_ids=[101, 9400, 102])
        assert r.status_code == 200, r.text
        assert r.json()["internos"] == [
            {"cuenta_id": 101, "nombre": "Interno 101"},
            {"cuenta_id": 9400, "nombre": "Recepción (ext. 400)"},
            {"cuenta_id": 102, "nombre": "Ventas2"},
        ]
        assert _internos(db, ana) == [101, 102, 9400]
        r = _put(client, admin_auth_headers, ana, anura_cuenta_ids=[9400])
        assert r.json()["internos"] == [{"cuenta_id": 9400, "nombre": "Recepción (ext. 400)"}]
        assert _internos(db, ana) == [9400]
        assert _historial(db, ana) == [
            ("interno_anura", None, "Interno 101"),
            ("interno_anura", None, "Recepción (ext. 400)"),  # in the order asked
            ("interno_anura", None, "Ventas2"),
            ("interno_anura", "Interno 101", None),
            ("interno_anura", "Ventas2", None),
        ]
        # Saving the same internos again (or another link) changes and records nothing.
        assert _put(client, admin_auth_headers, ana, anura_cuenta_ids=[9400, 9400]).status_code == 200
        assert len(_historial(db, ana)) == 5

    def test_a_taken_seller_is_409_naming_its_owner_then_moved(self, client, db, admin_auth_headers, datos, unificar):
        assert _put(client, admin_auth_headers, datos["beto"], sm_id=5).status_code == 200
        r = _put(client, admin_auth_headers, datos["ana"], sm_id=5)
        assert r.status_code == 409
        assert "legajo 8 (Gómez, Beto)" in r.json()["error"]["message"]
        assert _put(client, admin_auth_headers, datos["ana"], sm_id=5, mover=True).status_code == 200
        db.refresh(datos["beto_user"])
        assert datos["beto_user"].sm_id is None
        assert db.get(Usuario, datos["ana"].usuario_id).sm_id == 5
        assert _historial(db, datos["beto"])[-1] == ("vendedor", "Vendedora Uno (5)", None)

    def test_a_seller_held_by_a_user_without_legajo_is_409_naming_the_user_then_moved(
        self, client, db, admin_auth_headers, datos, unificar
    ):
        # Linked from Admin > Usuarios to a user that has no legajo: never silently shared.
        beto, l1 = datos["beto_user"], datos["l1"]
        datos["beto"].usuario_id = None
        beto.sm_id = 5
        l1.sm_id = 5  # that seller's line moves with it
        db.flush()
        r = _put(client, admin_auth_headers, datos["ana"], sm_id=5)
        assert r.status_code == 409
        assert "el usuario beto" in r.json()["error"]["message"]
        assert db.get(Usuario, datos["ana"].usuario_id).sm_id is None
        movido = _put(client, admin_auth_headers, datos["ana"], sm_id=5, phone_ids=[l1.id], mover=True)
        assert movido.status_code == 200, movido.text
        db.refresh(beto)
        assert beto.sm_id is None
        assert db.get(Usuario, datos["ana"].usuario_id).sm_id == 5
        assert movido.json()["whatsapp"] == [{"phone_id": l1.id, "label": "Línea 1", "session": "Linea1"}]
        assert _historial(db, datos["ana"])[-1] == ("whatsapp", None, "Línea 1")

    def test_a_taken_number_is_409_naming_its_owner_then_moved(self, client, db, admin_auth_headers, datos, unificar):
        l1 = datos["l1"]
        assert _put(client, admin_auth_headers, datos["beto"], sm_id=6, phone_ids=[l1.id]).status_code == 200
        r = _put(client, admin_auth_headers, datos["ana"], sm_id=5, phone_ids=[l1.id])
        assert r.status_code == 409
        assert "legajo 8 (Gómez, Beto)" in r.json()["error"]["message"]
        db.refresh(l1)
        assert l1.sm_id == 6
        assert _put(client, admin_auth_headers, datos["ana"], sm_id=5, phone_ids=[l1.id], mover=True).status_code == 200
        db.refresh(l1)
        assert l1.sm_id == 5
        assert client.get(UNIF.format(datos["beto"].id), headers=admin_auth_headers).json()["whatsapp"] == []
        assert _historial(db, datos["beto"])[-1] == ("whatsapp", "Línea 1", None)

    def test_removing_a_number_nulls_only_its_own(self, client, db, admin_auth_headers, datos, unificar):
        l1, l2 = datos["l1"], datos["l2"]
        _put(client, admin_auth_headers, datos["beto"], sm_id=6, phone_ids=[l2.id])
        _put(client, admin_auth_headers, datos["ana"], sm_id=5, phone_ids=[l1.id])
        r = _put(client, admin_auth_headers, datos["ana"], sm_id=5, phone_ids=[])
        assert r.status_code == 200
        db.refresh(l1)
        db.refresh(l2)
        assert (l1.sm_id, l2.sm_id) == (None, 6)
        assert _historial(db, datos["ana"])[-1] == ("whatsapp", "Línea 1", None)


class TestOpciones:
    def test_internos_anura_does_not_name_are_told_apart_by_their_extension(
        self, client, db, admin_auth_headers, datos, unificar
    ):
        db.add_all(
            [
                AnuraCuenta(id=9333, nombre=None, extension="333", tipo="Voicemail"),
                AnuraCuenta(id=9334, nombre=None, extension="334", tipo="Voicemail"),
            ]
        )
        db.commit()
        nombres = {
            i["cuenta_id"]: i["nombre"] for i in client.get(OPCIONES, headers=admin_auth_headers).json()["internos"]
        }
        assert (nombres[9333], nombres[9334]) == ("Interno sin nombre (ext. 333)", "Interno sin nombre (ext. 334)")
        assert "9333" not in nombres[9333] and "9334" not in nombres[9334]  # never the account id

    def test_options_with_their_current_owner(self, client, admin_auth_headers, datos, unificar):
        _put(client, admin_auth_headers, datos["beto"], sm_id=6, phone_ids=[datos["l2"].id], anura_cuenta_ids=[900])
        r = client.get(OPCIONES, headers=admin_auth_headers)
        assert r.status_code == 200, r.text
        dueno = {"empleado_id": datos["beto"].id, "legajo": "8", "nombre": "Gómez, Beto"}
        body = r.json()
        assert body["vendedores"] == [
            {"sm_id": 6, "nombre": "Vendedor Dos", "legajo": dueno},
            {"sm_id": 5, "nombre": "Vendedora Uno", "legajo": None},
        ]
        assert {w["phone_id"]: w["legajo"] for w in body["whatsapp"]} == {
            datos["general"].id: None,
            datos["l1"].id: None,
            datos["l2"].id: dueno,
        }
        # Anura's accounts, plus those seen in the last 90 days, plus the assigned one even if older; by label, and
        # a label is never the id: '<name> (ext. <extension>)', else the name, else the call history's name.
        assert body["internos"] == [
            {"cuenta_id": 101, "nombre": "Interno 101", "legajo": None},
            {"cuenta_id": 900, "nombre": "Interno sin nombre", "legajo": dueno},
            {"cuenta_id": 9400, "nombre": "Recepción (ext. 400)", "legajo": None},
            {"cuenta_id": 102, "nombre": "Ventas2", "legajo": None},
        ]


def test_mios_reads_the_number_assigned_to_the_legajo(
    client, db, admin_auth_headers, auth_headers, datos, unificar, rol_ventas, grant_permiso
):
    """The inbox's "Míos" reads `whatsapp_phones.sm_id`: a line assigned here becomes the seller's."""
    grant_permiso(rol_ventas, "whatsapp.ver")
    chat = WhatsappChat(
        phone_id=datos["l1"].id,
        chat_key="5491100000009",
        jid="5491100000009@c.us",
        peer_phone="5491100000009",
        is_group=False,
        last_message_at=AHORA,
        last_inbound_at=AHORA,
    )
    db.add(chat)
    db.flush()

    def mios():
        r = client.get("/api/whatsapp/chats", params={"filtro": "mios"}, headers=auth_headers)
        assert r.status_code == 200, r.text
        return [i["chat_id"] for i in r.json()["items"]]

    assert _put(client, admin_auth_headers, datos["ana"], sm_id=5).status_code == 200
    assert mios() == []
    assert _put(client, admin_auth_headers, datos["ana"], sm_id=5, phone_ids=[datos["l1"].id]).status_code == 200
    assert mios() == [chat.id]


def test_the_seller_link_still_answers_from_admin_usuarios(
    client, db, admin_auth_headers, datos, rol_admin, grant_permiso
):
    """Not changed (§6): Admin > Usuarios edits the same column, read back here."""
    grant_permiso(rol_admin, "usuarios.vincular_vendedor")
    grant_permiso(rol_admin, "rrhh.ver")
    ana = datos["ana"]
    assert (
        client.put(
            f"/api/usuarios/{ana.usuario_id}/vendedor", json={"sm_id": 6}, headers=admin_auth_headers
        ).status_code
        == 200
    )
    r = client.get(UNIF.format(ana.id), headers=admin_auth_headers)
    assert (r.json()["sm_id"], r.json()["vendedor"]) == (6, "Vendedor Dos")
