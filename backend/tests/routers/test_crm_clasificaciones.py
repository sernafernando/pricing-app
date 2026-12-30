"""CRM D4a 2b (handoffs/crm-d4-plan.md §9, owner Rediseño L3): the seller's day is built from their Anura calls; the
seller only classifies each answered call (contacto efectivo, prospecto nuevo, cotización, seguimiento, incidente) and
the day's counters are counted from those classes, never typed. Corrections for a rolling 7 days. Invented data; today
is pinned to Wednesday 2026-12-09."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.mcp import tools as mcp_tools
from app.models.anura import AnuraLlamada
from app.models.auditoria import Auditoria, TipoAccion
from app.core.constants import SYSTEM_USERNAME
from app.models.crm_clasificacion import CrmClasificacion
from app.models.rrhh_empleado import RRHHEmpleadoInterno
from app.models.whatsapp import WhatsappChat, WhatsappPhone

from app.services import crm_actividad as servicio
from app.services.crm_whatsapp_conversaciones import Conversacion
from tests.routers.test_crm_actividad import (
    _ART,
    CARGAR,
    DIA,
    HOY,
    LISTA,
    VER_EQUIPO,
    _legajo,
    _usuario,
    conversaciones_falsas,
)

ITEMS = "/api/crm/actividad/{}/items"


@pytest.fixture(autouse=True)
def hoy_fijo(monkeypatch) -> None:
    monkeypatch.setattr(servicio, "hoy", lambda: HOY)


@pytest.fixture(autouse=True)
def chats(monkeypatch) -> list[Conversacion]:
    return conversaciones_falsas(monkeypatch)


@pytest.fixture()
def cargar(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, CARGAR)


@pytest.fixture()
def equipo(rol_admin, grant_permiso) -> None:
    grant_permiso(rol_admin, VER_EQUIPO)


CLASIFICAR = "/api/crm/actividad/{}/items/{}/{}"
_ids = iter(range(20_000, 21_000))


def _llamada(
    db, cuenta: int | None, local: datetime, atendida: bool = True, numero: str = "1144445555", **extra
) -> AnuraLlamada:
    datos = {
        "anura_id": next(_ids),
        "fecha": local.replace(tzinfo=_ART).astimezone(UTC),
        "direccion": "saliente",
        "numero_externo": numero,
        "estado": "ANSWERED" if atendida else "NO ANSWER",
        "segundos_facturados": 40 if atendida else 0,
        "cuenta_id": cuenta,
    }
    llamada = AnuraLlamada(**{**datos, **extra})
    db.add(llamada)
    db.flush()
    return llamada


def _clasificar(client, headers, fecha: str, llamada: AnuraLlamada, tipo: str | None, **extra):
    return client.put(CLASIFICAR.format(fecha, "llamada", llamada.id), json={"tipo": tipo, **extra}, headers=headers)


class TestItems:
    def test_the_day_lists_the_calls_of_the_own_extension_with_their_class(
        self, client, db, auth_headers, active_user, cargar
    ):
        _legajo(db, active_user, 4343)
        primera = _llamada(db, 4343, datetime(2026, 12, 8, 9, 0))
        perdida = _llamada(db, 4343, datetime(2026, 12, 8, 23, 30), atendida=False)  # 02:30 UTC on the 9th
        _llamada(db, 4343, datetime(2026, 12, 7, 18, 0))  # another day
        _llamada(db, 5555, datetime(2026, 12, 8, 10, 0))  # another extension
        assert _clasificar(client, auth_headers, "2026-12-08", primera, "cotizacion", cust_id=77).status_code == 200
        r = client.get(ITEMS.format("2026-12-08"), headers=auth_headers)
        assert r.status_code == 200, r.text
        cuerpo = r.json()
        assert (cuerpo["fecha"], cuerpo["editable"]) == ("2026-12-08", True)
        assert [(i["origen"], i["id"], i["clasificable"], i["tipo"], i["cust_id"]) for i in cuerpo["items"]] == [
            ("llamada", primera.id, True, "cotizacion", 77),
            ("llamada", perdida.id, False, None, None),
        ]
        assert (cuerpo["items"][0]["contacto"], cuerpo["items"][0]["direccion"]) == ("1144445555", "saliente")

    def test_a_seller_without_extension_has_no_items_and_days_past_the_window_are_read_only(
        self, client, auth_headers, cargar
    ):
        r = client.get(ITEMS.format("2026-12-01"), headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json() == {"fecha": "2026-12-01", "editable": False, "items": []}

    def test_without_the_permission_is_403(self, client, auth_headers):
        assert client.get(ITEMS.format("2026-12-08"), headers=auth_headers).status_code == 403


class TestClasificar:
    def test_classify_change_and_unclassify_an_answered_call(self, client, db, auth_headers, active_user, cargar):
        _legajo(db, active_user, 4343)
        llamada = _llamada(db, 4343, datetime(2026, 12, 8, 9, 0))
        r = _clasificar(client, auth_headers, "2026-12-08", llamada, "seguimiento")
        assert r.status_code == 200, r.text
        assert (r.json()["id"], r.json()["tipo"]) == (llamada.id, "seguimiento")
        (fila,) = db.query(CrmClasificacion).all()
        assert (fila.usuario_id, fila.fecha, fila.origen, fila.anura_llamada_id, fila.tipo, fila.clasificado_por) == (
            active_user.id,
            date(2026, 12, 8),
            "llamada",
            llamada.id,
            "seguimiento",
            active_user.id,
        )
        assert _clasificar(client, auth_headers, "2026-12-08", llamada, "incidente").json()["tipo"] == "incidente"
        assert db.query(CrmClasificacion).one().tipo == "incidente"
        r = _clasificar(client, auth_headers, "2026-12-08", llamada, None)
        assert (r.status_code, r.json()["tipo"]) == (200, None)
        assert db.query(CrmClasificacion).count() == 0

    def test_another_extensions_call_or_another_days_call_is_404(self, client, db, auth_headers, active_user, cargar):
        _legajo(db, active_user, 4343)
        ajena = _llamada(db, 5555, datetime(2026, 12, 8, 9, 0))
        de_ayer = _llamada(db, 4343, datetime(2026, 12, 7, 9, 0))
        assert _clasificar(client, auth_headers, "2026-12-08", ajena, "cotizacion").status_code == 404
        assert _clasificar(client, auth_headers, "2026-12-08", de_ayer, "cotizacion").status_code == 404
        assert db.query(CrmClasificacion).count() == 0

    @pytest.mark.parametrize(
        ("local", "atendida", "tipo"),
        [
            (datetime(2026, 12, 8, 9, 0), False, "cotizacion"),  # unanswered: nothing to classify
            (datetime(2026, 12, 1, 9, 0), True, "cotizacion"),  # 8 days back: past the rolling window
            (datetime(2026, 12, 8, 9, 0), True, "venta"),  # not one of the five classes
        ],
    )
    def test_unanswered_out_of_window_or_unknown_class_is_422(
        self, client, db, auth_headers, active_user, cargar, local, atendida, tipo
    ):
        _legajo(db, active_user, 4343)
        llamada = _llamada(db, 4343, local, atendida=atendida)
        r = _clasificar(client, auth_headers, local.date().isoformat(), llamada, tipo)
        assert r.status_code == 422, r.text
        assert db.query(CrmClasificacion).count() == 0

    def test_a_call_only_the_voicemail_took_is_a_missed_call(self, client, db, auth_headers, active_user, cargar):
        """Anura reports it answered and billed, but nobody spoke: it is listed and counted as a missed call (to call
        back), never asks for a class and takes none."""
        _legajo(db, active_user, 4343)
        buzon = _llamada(
            db, 4343, datetime(2026, 12, 8, 9, 0), direccion="IN", estado="ANSWER", ultima_accion="VOICEMAIL"
        )
        (item,) = client.get(ITEMS.format("2026-12-08"), headers=auth_headers).json()["items"]
        assert (item["id"], item["atendida"], item["clasificable"], item["pendiente"]) == (
            buzon.id,
            False,
            False,
            False,
        )
        assert _clasificar(client, auth_headers, "2026-12-08", buzon, "cotizacion").status_code == 422
        dia = client.get(DIA.format("2026-12-08"), headers=auth_headers).json()
        assert (dia["llamadas"], dia["sin_clasificar"]) == (1, 0)
        assert db.query(CrmClasificacion).count() == 0

    def test_the_oldest_day_of_the_window_still_takes_a_class(self, client, db, auth_headers, active_user, cargar):
        _legajo(db, active_user, 4343)
        llamada = _llamada(db, 4343, datetime(2026, 12, 2, 9, 0))
        assert _clasificar(client, auth_headers, "2026-12-02", llamada, "cotizacion").status_code == 200

    def test_a_future_day_takes_no_class(self, client, db, auth_headers, active_user, cargar):
        _legajo(db, active_user, 4343)
        llamada = _llamada(db, 4343, datetime(2026, 12, 10, 9, 0))  # tomorrow
        r = _clasificar(client, auth_headers, "2026-12-10", llamada, "cotizacion")
        assert r.status_code == 422, r.text
        assert db.query(CrmClasificacion).count() == 0


class TestContadores:
    def test_each_day_counts_its_classes_and_what_is_left_unclassified(
        self, client, db, auth_headers, active_user, cargar
    ):
        _legajo(db, active_user, 4343)
        a = _llamada(db, 4343, datetime(2026, 12, 8, 9, 0))
        b = _llamada(db, 4343, datetime(2026, 12, 8, 10, 0))
        _llamada(db, 4343, datetime(2026, 12, 8, 11, 0))  # answered, left unclassified
        _llamada(db, 4343, datetime(2026, 12, 8, 12, 0), atendida=False)  # never asks for a class
        _clasificar(client, auth_headers, "2026-12-08", a, "cotizacion")
        _clasificar(client, auth_headers, "2026-12-08", b, "cotizacion")
        r = client.get(LISTA, params={"desde": "2026-12-08", "hasta": "2026-12-09"}, headers=auth_headers)
        assert r.status_code == 200, r.text
        (vendedor,) = r.json()["vendedores"]
        martes, miercoles = vendedor["dias"]
        assert (martes["llamadas"], martes["cotizaciones"], martes["seguimientos"], martes["sin_clasificar"]) == (
            4,
            2,
            0,
            1,
        )
        assert (miercoles["llamadas"], miercoles["cotizaciones"], miercoles["sin_clasificar"]) == (0, 0, 0)
        dia = client.get(DIA.format("2026-12-08"), headers=auth_headers).json()
        assert (dia["contactos_efectivos"], dia["cotizaciones"], dia["sin_clasificar"]) == (0, 2, 1)

    def test_a_call_counts_for_whoever_now_has_its_extension(
        self, client, db, auth_headers, admin_auth_headers, active_user, admin_user, cargar, equipo
    ):
        """The counters follow the item list: once the extension moves to another seller, the call and its class are
        theirs, and leave the seller who classified it."""
        _legajo(db, active_user, 4343)
        llamada = _llamada(db, 4343, datetime(2026, 12, 8, 9, 0))
        assert _clasificar(client, auth_headers, "2026-12-08", llamada, "cotizacion").status_code == 200
        db.query(RRHHEmpleadoInterno).filter_by(anura_cuenta_id=4343).one().anura_cuenta_id = 9999
        _legajo(db, admin_user, 4343)
        db.commit()
        antes = client.get(DIA.format("2026-12-08"), headers=auth_headers).json()
        assert (antes["llamadas"], antes["cotizaciones"], antes["sin_clasificar"]) == (0, 0, 0)
        assert client.get(ITEMS.format("2026-12-08"), headers=auth_headers).json()["items"] == []
        r = client.get(
            LISTA,
            params={"desde": "2026-12-08", "hasta": "2026-12-08", "usuario_id": admin_user.id},
            headers=admin_auth_headers,
        )
        assert r.status_code == 200, r.text
        (dia,) = r.json()["vendedores"][0]["dias"]
        assert (dia["llamadas"], dia["cotizaciones"], dia["sin_clasificar"]) == (1, 1, 0)

    def test_class_queries_do_not_grow_with_sellers(
        self, client, db, admin_auth_headers, rol_ventas, equipo, query_counter
    ):
        def leer() -> int:
            with query_counter() as counter:
                client.get(LISTA, params={"desde": "2026-12-01", "hasta": "2026-12-09"}, headers=admin_auth_headers)
            return counter.matching("crm_clasificaciones")

        uno = _usuario(db, rol_ventas, "Vendedora Uno", sm_id=5)
        _legajo(db, uno, 4343)
        antes = leer()
        for i in range(4):
            otro = _usuario(db, rol_ventas, f"Vendedor {i}", sm_id=20 + i)
            _legajo(db, otro, 5000 + i)
            _llamada(db, 5000 + i, datetime(2026, 12, 3, 10, 0))
        assert leer() == antes


BA = ZoneInfo("America/Argentina/Buenos_Aires")
ENTRANTE = datetime(2026, 12, 8, 10, 0, tzinfo=BA)


def _respondida(minutos: int) -> dict:
    """The customer wrote at 10:00 and the seller answered `minutos` later."""
    return {"primer_entrante": ENTRANTE, "primera_respuesta": ENTRANTE + timedelta(minutes=minutos)}


SIN_RESPONDER = {"tuvo_respuesta": False, "primer_entrante": ENTRANTE, "primera_respuesta": None}
SOLO_VENDEDOR = {
    "tuvo_respuesta": True,
    "primer_entrante": None,
    "primera_respuesta": None,
}  # only the seller wrote that day: nothing to answer


def _conversacion(db, usuario_id: int, fecha: date = date(2026, 12, 8), **extra) -> Conversacion:
    """A real chat (the class row references it) and the conversation the WhatsApp reader would list for it; answered
    10 minutes after the customer's first message unless `extra` says otherwise."""
    n = next(_ids)
    linea = WhatsappPhone(session=f"Linea_{n}", label=f"Linea {n}", owner_usuario_id=usuario_id)
    db.add(linea)
    db.flush()
    chat = WhatsappChat(
        phone_id=linea.id, chat_key=f"54911{n}", jid=f"54911{n}@c.us", peer_phone=f"54911{n}", is_group=False
    )
    db.add(chat)
    db.flush()
    datos = {"cust_id": None, "nombre": "Cliente Prueba", "tuvo_respuesta": True, **_respondida(10), **extra}
    return Conversacion(usuario_id=usuario_id, fecha=fecha, whatsapp_chat_id=chat.id, **datos)


def _clasificar_chat(client, headers, fecha: str, chat_id: int, tipo: str | None, **extra):
    return client.put(CLASIFICAR.format(fecha, "whatsapp", chat_id), json={"tipo": tipo, **extra}, headers=headers)


class TestConversaciones:
    """Plan §9: one conversation is one chat on one day; an answered one takes a class. The chat's linked customer is
    the default."""

    def test_the_day_lists_the_conversations_after_the_calls(
        self, client, db, auth_headers, active_user, cargar, chats
    ):
        _legajo(db, active_user, 4343)
        llamada = _llamada(db, 4343, datetime(2026, 12, 8, 9, 0))
        conversacion = _conversacion(db, active_user.id, cust_id=55)
        chats.append(conversacion)
        cuerpo = client.get(ITEMS.format("2026-12-08"), headers=auth_headers).json()
        assert [(i["origen"], i["id"]) for i in cuerpo["items"]] == [
            ("llamada", llamada.id),
            ("whatsapp", conversacion.whatsapp_chat_id),
        ]
        chat = cuerpo["items"][1]
        assert (chat["contacto"], chat["atendida"], chat["clasificable"], chat["tipo"], chat["cust_id"]) == (
            "Cliente Prueba",
            True,
            True,
            None,
            55,
        )
        assert (chat["pendiente"], chat["requiere_respuesta"], chat["respondida"], chat["minutos_respuesta"]) == (
            True,
            True,
            True,
            10,
        )

    def test_classify_a_conversation_with_the_chats_customer_by_default_then_clear_it(
        self, client, db, auth_headers, active_user, cargar, chats
    ):
        conversacion = _conversacion(db, active_user.id, cust_id=55)
        chats.append(conversacion)
        chat_id = conversacion.whatsapp_chat_id
        r = _clasificar_chat(client, auth_headers, "2026-12-08", chat_id, "prospecto_nuevo")
        assert r.status_code == 200, r.text
        assert (r.json()["origen"], r.json()["tipo"], r.json()["cust_id"]) == ("whatsapp", "prospecto_nuevo", 55)
        (fila,) = db.query(CrmClasificacion).all()
        assert (fila.usuario_id, fila.fecha, fila.origen, fila.whatsapp_chat_id, fila.anura_llamada_id) == (
            active_user.id,
            date(2026, 12, 8),
            "whatsapp",
            chat_id,
            None,
        )
        assert fila.cust_id == 55
        assert _clasificar_chat(client, auth_headers, "2026-12-08", chat_id, None).json()["tipo"] is None
        assert db.query(CrmClasificacion).count() == 0

    @pytest.mark.parametrize("own_mark", [True, False])
    def test_a_class_and_the_inbox_mark_live_together(
        self, client, db, auth_headers, active_user, admin_user, cargar, chats, own_mark
    ):
        """A chat closed in the WhatsApp inbox takes a class all the same; changing or clearing the class never touches
        the mark, and the day counts the class once."""
        conversacion = _conversacion(db, active_user.id)
        chats.append(conversacion)
        chat_id = conversacion.whatsapp_chat_id
        marker = active_user if own_mark else admin_user
        db.add(
            CrmClasificacion(
                usuario_id=marker.id,
                fecha=date(2026, 12, 8),
                origen="whatsapp",
                whatsapp_chat_id=chat_id,
                tipo="no_correspondia",
                clasificado_por=marker.id,
            )
        )
        db.commit()

        def stored() -> list[str]:
            return sorted(c.tipo for c in db.query(CrmClasificacion))

        for tipo in ("cotizacion", "seguimiento"):
            r = _clasificar_chat(client, auth_headers, "2026-12-08", chat_id, tipo)
            assert (r.status_code, r.json()["tipo"], r.json()["marcado_por"]) == (200, tipo, None), r.text
            assert stored() == sorted(["no_correspondia", tipo])
        (item,) = client.get(ITEMS.format("2026-12-08"), headers=auth_headers).json()["items"]
        assert (item["tipo"], item["pendiente"]) == ("seguimiento", False)
        dia = client.get(DIA.format("2026-12-08"), headers=auth_headers).json()
        assert (dia["conversaciones"], dia["seguimientos"], dia["cotizaciones"], dia["sin_clasificar"]) == (1, 1, 0, 0)
        assert _clasificar_chat(client, auth_headers, "2026-12-08", chat_id, None).json()["tipo"] is None
        assert stored() == ["no_correspondia"]
        assert _clasificar_chat(client, auth_headers, "2026-12-08", chat_id, None).status_code == 200
        assert stored() == ["no_correspondia"]  # clearing a class it does not have leaves the mark alone

    def test_the_mark_closes_an_unanswered_chat_that_has_a_class(
        self, client, db, auth_headers, active_user, cargar, chats
    ):
        """Rare (classified, then our reply was no longer that day's): the item shows the mark, and so do the counters;
        undoing it shows the class again."""
        chat = _conversacion(db, active_user.id, **SIN_RESPONDER)
        chats.append(chat)
        db.add(
            CrmClasificacion(
                usuario_id=active_user.id,
                fecha=date(2026, 12, 8),
                origen="whatsapp",
                whatsapp_chat_id=chat.whatsapp_chat_id,
                tipo="cotizacion",
            )
        )
        db.commit()
        for tipo, shown, pending in (("no_correspondia", "no_correspondia", False), (None, "cotizacion", True)):
            r = _clasificar_chat(client, auth_headers, "2026-12-08", chat.whatsapp_chat_id, tipo)
            assert (r.status_code, r.json()["tipo"], r.json()["pendiente"]) == (200, shown, pending), r.text
            (item,) = client.get(ITEMS.format("2026-12-08"), headers=auth_headers).json()["items"]
            assert (item["tipo"], item["pendiente"]) == (shown, pending)
            dia = client.get(DIA.format("2026-12-08"), headers=auth_headers).json()
            assert (dia["sin_clasificar"], dia["cotizaciones"]) == (int(pending), int(pending))
        assert [c.tipo for c in db.query(CrmClasificacion)] == ["cotizacion"]

    def test_a_chat_no_longer_listed_takes_its_class_out_of_the_counters(
        self, client, db, auth_headers, active_user, cargar, chats
    ):
        """A chat that became familiar or left the seller's lines is no longer one of their items: its class stays
        stored but counts for nothing, like the item list."""
        conversacion = _conversacion(db, active_user.id)
        chats.append(conversacion)
        r = _clasificar_chat(client, auth_headers, "2026-12-08", conversacion.whatsapp_chat_id, "cotizacion")
        assert r.status_code == 200, r.text
        assert client.get(DIA.format("2026-12-08"), headers=auth_headers).json()["cotizaciones"] == 1
        chats.clear()  # the WhatsApp reader no longer lists it for this seller
        dia = client.get(DIA.format("2026-12-08"), headers=auth_headers).json()
        assert (dia["conversaciones"], dia["cotizaciones"], dia["sin_clasificar"]) == (0, 0, 0)
        assert client.get(ITEMS.format("2026-12-08"), headers=auth_headers).json()["items"] == []
        assert db.query(CrmClasificacion).count() == 1

    def test_another_sellers_class_of_a_chat_now_on_your_line_is_not_yours(
        self, client, db, auth_headers, active_user, admin_user, cargar, chats
    ):
        conversacion = _conversacion(db, active_user.id)
        chats.append(conversacion)
        db.add(
            CrmClasificacion(
                usuario_id=admin_user.id,  # set while the chat was on the admin's line
                fecha=date(2026, 12, 8),
                origen="whatsapp",
                whatsapp_chat_id=conversacion.whatsapp_chat_id,
                tipo="cotizacion",
            )
        )
        db.commit()
        (item,) = client.get(ITEMS.format("2026-12-08"), headers=auth_headers).json()["items"]
        dia = client.get(DIA.format("2026-12-08"), headers=auth_headers).json()
        assert (item["tipo"], dia["cotizaciones"], dia["sin_clasificar"]) == (None, 0, 1)

    def test_a_conversation_not_on_your_day_is_404(
        self, client, db, auth_headers, active_user, admin_user, cargar, chats
    ):
        ajena = _conversacion(db, admin_user.id)  # someone else's line
        de_ayer = _conversacion(db, active_user.id, fecha=date(2026, 12, 7))  # another day
        chats.extend([ajena, de_ayer])
        for c in (ajena, de_ayer):
            assert (
                _clasificar_chat(client, auth_headers, "2026-12-08", c.whatsapp_chat_id, "cotizacion").status_code
                == 404
            )
        assert db.query(CrmClasificacion).count() == 0

    def test_counters_add_conversations_and_their_classes(self, client, db, auth_headers, active_user, cargar, chats):
        uno, dos = _conversacion(db, active_user.id), _conversacion(db, active_user.id)
        chats.extend([uno, dos])
        assert (
            _clasificar_chat(client, auth_headers, "2026-12-08", uno.whatsapp_chat_id, "cotizacion").status_code == 200
        )
        dia = client.get(DIA.format("2026-12-08"), headers=auth_headers).json()
        assert (dia["conversaciones"], dia["cotizaciones"], dia["sin_clasificar"]) == (2, 1, 1)
        assert "llamadas" not in dia  # no extension: no calls, the conversations still count


class TestSinResponder:
    """Owner L5: "es que hay que setear también cuales no respondió, y si no respondió porque no correspondía
    responder tendrían que marcarlo, porque sino el tiempo de respuesta no se puede medir." Every chat with a message
    that day is listed; an unanswered one stays pending until answered or marked no_correspondia, and response time
    is measured only over the chats that required an answer."""

    def test_an_unanswered_chat_is_pending_and_takes_no_class(
        self, client, db, auth_headers, active_user, cargar, chats
    ):
        chat = _conversacion(db, active_user.id, **SIN_RESPONDER)
        chats.append(chat)
        (item,) = client.get(ITEMS.format("2026-12-08"), headers=auth_headers).json()["items"]
        assert (item["atendida"], item["clasificable"], item["pendiente"], item["tipo"]) == (False, False, True, None)
        assert (item["requiere_respuesta"], item["respondida"], item["minutos_respuesta"]) == (True, False, None)
        r = _clasificar_chat(client, auth_headers, "2026-12-08", chat.whatsapp_chat_id, "cotizacion")
        assert r.status_code == 422
        assert r.json()["error"]["message"] == "Solo se clasifican los chats respondidos"
        assert db.query(CrmClasificacion).count() == 0
        dia = client.get(DIA.format("2026-12-08"), headers=auth_headers).json()
        assert (dia["sin_clasificar"], dia["sin_responder"], dia["requerian_respuesta"]) == (1, 1, 1)
        assert (dia["respondidas"], dia["mediana_respuesta_whatsapp_min"]) == (0, None)

    def test_no_correspondia_takes_it_out_of_pending_and_response_time_until_cleared(
        self, client, db, auth_headers, active_user, cargar, chats
    ):
        chat = _conversacion(db, active_user.id, **SIN_RESPONDER)
        chats.append(chat)
        r = _clasificar_chat(client, auth_headers, "2026-12-08", chat.whatsapp_chat_id, "no_correspondia")
        assert r.status_code == 200, r.text
        assert (r.json()["tipo"], r.json()["pendiente"], r.json()["requiere_respuesta"]) == (
            "no_correspondia",
            False,
            False,
        )
        (fila,) = db.query(CrmClasificacion).all()
        assert (fila.origen, fila.tipo, fila.whatsapp_chat_id) == ("whatsapp", "no_correspondia", chat.whatsapp_chat_id)
        dia = client.get(DIA.format("2026-12-08"), headers=auth_headers).json()
        assert (dia["sin_clasificar"], dia["sin_responder"], dia["requerian_respuesta"], dia["conversaciones"]) == (
            0,
            0,
            0,
            1,
        )
        assert all(dia[c] == 0 for c in ("contactos_efectivos", "prospectos_nuevos", "cotizaciones", "seguimientos"))
        assert dia["incidentes"] == 0
        r = _clasificar_chat(client, auth_headers, "2026-12-08", chat.whatsapp_chat_id, None)
        assert (r.json()["tipo"], r.json()["pendiente"]) == (None, True)
        assert db.query(CrmClasificacion).count() == 0

    def test_contactado_por_mail_closes_it_and_the_team_counts_it_apart(
        self, client, db, auth_headers, active_user, cargar, chats
    ):
        """Owner: "Contactado por mail" leaves "sin responder" but is counted ("respondidas por mail"), never hidden."""
        chat = _conversacion(db, active_user.id, **SIN_RESPONDER)
        otro = _conversacion(db, active_user.id, **SIN_RESPONDER)
        chats.extend([chat, otro])
        r = _clasificar_chat(client, auth_headers, "2026-12-08", chat.whatsapp_chat_id, "contactado_mail")
        assert r.status_code == 200, r.text
        assert (r.json()["tipo"], r.json()["pendiente"], r.json()["marcado_por"]) == (
            "contactado_mail",
            False,
            active_user.id,
        )
        _clasificar_chat(client, auth_headers, "2026-12-08", otro.whatsapp_chat_id, "no_correspondia")
        dia = client.get(DIA.format("2026-12-08"), headers=auth_headers).json()
        assert (dia["sin_responder"], dia["requerian_respuesta"], dia["respondidas"]) == (0, 1, 0)
        assert (dia["respondidas_mail"], dia["cerradas_sin_respuesta"], dia["sin_clasificar"]) == (1, 1, 0)
        r = _clasificar_chat(client, auth_headers, "2026-12-08", chat.whatsapp_chat_id, None)  # Deshacer
        assert (r.json()["tipo"], r.json()["pendiente"]) == (None, True)
        assert client.get(DIA.format("2026-12-08"), headers=auth_headers).json()["sin_responder"] == 1

    def test_a_mark_set_from_the_whatsapp_inbox_closes_it_in_mi_dia(
        self, client, db, auth_headers, admin_user, active_user, cargar, chats
    ):
        """One shared state: whoever closed it in the inbox, the chat's seller sees it closed, with who and when."""
        chat = _conversacion(db, active_user.id, **SIN_RESPONDER)
        chats.append(chat)
        db.add(
            CrmClasificacion(
                usuario_id=admin_user.id,
                fecha=date(2026, 12, 8),
                origen="whatsapp",
                whatsapp_chat_id=chat.whatsapp_chat_id,
                tipo="contactado_mail",
                clasificado_por=admin_user.id,
            )
        )
        db.flush()
        (item,) = client.get(ITEMS.format("2026-12-08"), headers=auth_headers).json()["items"]
        assert (item["tipo"], item["pendiente"], item["marcado_por"]) == ("contactado_mail", False, admin_user.id)
        dia = client.get(DIA.format("2026-12-08"), headers=auth_headers).json()
        assert (dia["sin_responder"], dia["respondidas_mail"]) == (0, 1)

    @pytest.mark.parametrize("by_system", [True, False])
    def test_it_says_when_the_system_closed_it_and_the_seller_undoes_it(
        self, client, db, auth_headers, admin_user, active_user, cargar, chats, by_system
    ):
        if by_system:
            admin_user.username = SYSTEM_USERNAME
        chat = _conversacion(db, active_user.id, **SIN_RESPONDER)
        chats.append(chat)
        db.add(
            CrmClasificacion(
                usuario_id=admin_user.id,
                fecha=date(2026, 12, 8),
                origen="whatsapp",
                whatsapp_chat_id=chat.whatsapp_chat_id,
                tipo="no_correspondia",
                clasificado_por=admin_user.id,
            )
        )
        db.flush()
        (item,) = client.get(ITEMS.format("2026-12-08"), headers=auth_headers).json()["items"]
        assert (item["tipo"], item["pendiente"], item["closed_by_system"]) == ("no_correspondia", False, by_system)
        r = _clasificar_chat(client, auth_headers, "2026-12-08", chat.whatsapp_chat_id, None)
        assert (r.json()["tipo"], r.json()["pendiente"], r.json()["closed_by_system"]) == (None, True, False)

    def test_clearing_an_unmarked_unanswered_chat_keeps_it_pending(
        self, client, db, auth_headers, active_user, cargar, chats
    ):
        chat = _conversacion(db, active_user.id, **SIN_RESPONDER)
        chats.append(chat)
        r = _clasificar_chat(client, auth_headers, "2026-12-08", chat.whatsapp_chat_id, None)
        assert r.status_code == 200, r.text
        assert (r.json()["tipo"], r.json()["pendiente"]) == (None, True)
        assert db.query(CrmClasificacion).count() == 0

    def test_no_correspondia_is_only_for_an_unanswered_chat(self, client, db, auth_headers, active_user, cargar, chats):
        _legajo(db, active_user, 4343)
        llamada = _llamada(db, 4343, datetime(2026, 12, 8, 9, 0))
        respondida, solo_vendedor = (
            _conversacion(db, active_user.id),
            _conversacion(db, active_user.id, **SOLO_VENDEDOR),
        )
        chats.extend([respondida, solo_vendedor])
        mensaje = "Solo un chat sin responder se cierra"
        r = client.put(
            CLASIFICAR.format("2026-12-08", "llamada", llamada.id),
            json={"tipo": "no_correspondia"},
            headers=auth_headers,
        )
        assert (r.status_code, r.json()["error"]["message"]) == (422, mensaje)
        for c in (respondida, solo_vendedor):
            r = _clasificar_chat(client, auth_headers, "2026-12-08", c.whatsapp_chat_id, "no_correspondia")
            assert (r.status_code, r.json()["error"]["message"]) == (422, mensaje)
        assert db.query(CrmClasificacion).count() == 0

    def test_a_reply_after_the_mark_wins_and_the_chat_asks_for_a_class(
        self, client, db, auth_headers, active_user, cargar, chats
    ):
        chat = _conversacion(db, active_user.id)  # answered at 10:10, after the seller had marked it
        chats.append(chat)
        db.add(
            CrmClasificacion(
                usuario_id=active_user.id,
                fecha=date(2026, 12, 8),
                origen="whatsapp",
                whatsapp_chat_id=chat.whatsapp_chat_id,
                tipo="no_correspondia",
            )
        )
        db.commit()
        (item,) = client.get(ITEMS.format("2026-12-08"), headers=auth_headers).json()["items"]
        assert (item["tipo"], item["pendiente"], item["requiere_respuesta"], item["respondida"]) == (
            None,
            True,
            True,
            True,
        )
        dia = client.get(DIA.format("2026-12-08"), headers=auth_headers).json()
        assert (dia["requerian_respuesta"], dia["respondidas"], dia["sin_clasificar"]) == (1, 1, 1)
        assert dia["mediana_respuesta_whatsapp_min"] == 10

    def test_response_time_is_the_median_over_chats_that_required_an_answer(
        self, client, db, auth_headers, active_user, admin_user, cargar, equipo, chats
    ):
        mios = [
            _conversacion(db, active_user.id, **_respondida(5)),
            _conversacion(db, active_user.id, **_respondida(40)),
            _conversacion(db, active_user.id, **SIN_RESPONDER),  # pending: counted, never timed
            _conversacion(db, active_user.id, **SOLO_VENDEDOR),  # nothing to answer
        ]
        callado = _conversacion(db, active_user.id, **SIN_RESPONDER)  # marked: out of everything
        chats.extend([*mios, callado])
        r = _clasificar_chat(client, auth_headers, "2026-12-08", callado.whatsapp_chat_id, "no_correspondia")
        assert r.status_code == 200, r.text
        dia = client.get(DIA.format("2026-12-08"), headers=auth_headers).json()
        assert (dia["conversaciones"], dia["requerian_respuesta"], dia["respondidas"], dia["sin_responder"]) == (
            5,
            3,
            2,
            1,
        )
        assert dia["mediana_respuesta_whatsapp_min"] == 22.5
        assert dia["sin_clasificar"] == 4  # two answered + the seller's own, unclassified, and the unanswered one


def test_the_mcp_never_reads_the_days_items():
    """The items name each WhatsApp chat's contact, and the MCP reads no WhatsApp chat data (tools.WHATSAPP_PERSONAL):
    it reads only the day's counters."""
    items = "/api/crm/actividad/{fecha}/items"
    assert mcp_tools.EXCLUDED_ROUTES[items] == mcp_tools.WHATSAPP_PERSONAL
    assert items not in {spec.path for spec in mcp_tools.CATALOG}


class TestMiDiaDeOtroVendedor:
    """Owner: with crm.ver_equipo, a seller selector on Mi día shows that seller's day exactly as they see it;
    viewing writes nothing, and "mirar y actuar": a class or a closing mark set there is the seller's (it counts for
    them) and the audit names who set it. Without the permission, another seller's day is a 403."""

    def test_without_ver_equipo_another_sellers_day_is_403(
        self, client, db, auth_headers, active_user, admin_user, cargar
    ):
        _legajo(db, admin_user, 4343)
        llamada = _llamada(db, 4343, datetime(2026, 12, 8, 9, 0))
        otro = {"usuario_id": admin_user.id}
        assert client.get(ITEMS.format("2026-12-08"), params=otro, headers=auth_headers).status_code == 403
        assert client.get(DIA.format("2026-12-08"), params=otro, headers=auth_headers).status_code == 403
        r = client.put(
            CLASIFICAR.format("2026-12-08", "llamada", llamada.id),
            params=otro,
            json={"tipo": "cotizacion"},
            headers=auth_headers,
        )
        assert r.status_code == 403
        assert db.query(CrmClasificacion).count() == 0
        # Your own day, with or without naming yourself, is unchanged.
        mio = {"usuario_id": active_user.id}
        assert client.get(ITEMS.format("2026-12-08"), params=mio, headers=auth_headers).status_code == 200

    def test_an_unknown_seller_is_404(self, client, admin_auth_headers, equipo):
        r = client.get(ITEMS.format("2026-12-08"), params={"usuario_id": 999_999}, headers=admin_auth_headers)
        assert r.status_code == 404

    def test_ver_equipo_reads_the_sellers_day_as_they_see_it_and_writes_nothing(
        self, client, db, auth_headers, admin_auth_headers, active_user, cargar, equipo, chats
    ):
        _legajo(db, active_user, 4343)
        _llamada(db, 4343, datetime(2026, 12, 8, 9, 0))
        chats.append(_conversacion(db, active_user.id, **SIN_RESPONDER))
        otro = {"usuario_id": active_user.id}
        suyo = client.get(ITEMS.format("2026-12-08"), headers=auth_headers).json()
        visto = client.get(ITEMS.format("2026-12-08"), params=otro, headers=admin_auth_headers)
        assert visto.status_code == 200, visto.text
        assert visto.json() == suyo
        dia = client.get(DIA.format("2026-12-08"), params=otro, headers=admin_auth_headers)
        assert dia.status_code == 200, dia.text
        assert dia.json() == client.get(DIA.format("2026-12-08"), headers=auth_headers).json()
        assert (db.query(CrmClasificacion).count(), db.query(Auditoria).count()) == (0, 0)
        # Without crm.cargar_actividad there is no own day to read.
        assert client.get(ITEMS.format("2026-12-08"), headers=admin_auth_headers).status_code == 403

    def test_a_class_set_for_the_seller_is_theirs_and_the_audit_names_the_actor(
        self, client, db, auth_headers, admin_auth_headers, active_user, admin_user, cargar, equipo
    ):
        _legajo(db, active_user, 4343)
        llamada = _llamada(db, 4343, datetime(2026, 12, 8, 9, 0))
        r = client.put(
            CLASIFICAR.format("2026-12-08", "llamada", llamada.id),
            params={"usuario_id": active_user.id},
            json={"tipo": "cotizacion"},
            headers=admin_auth_headers,
        )
        assert r.status_code == 200, r.text
        (fila,) = db.query(CrmClasificacion).all()
        assert (fila.usuario_id, fila.tipo, fila.clasificado_por) == (active_user.id, "cotizacion", admin_user.id)
        (auditoria,) = db.query(Auditoria).all()
        assert (auditoria.tipo_accion, auditoria.usuario_id, auditoria.entidad_id) == (
            TipoAccion.CRM_ITEM_CLASIFICADO_POR_OTRO,
            admin_user.id,
            active_user.id,
        )
        assert auditoria.valores_nuevos == {
            "tipo": "cotizacion",
            "fecha": "2026-12-08",
            "origen": "llamada",
            "item_id": llamada.id,
        }
        assert client.get(DIA.format("2026-12-08"), headers=auth_headers).json()["cotizaciones"] == 1

    def test_a_closing_mark_set_for_the_seller_counts_for_them_and_names_both(
        self, client, db, auth_headers, admin_auth_headers, active_user, admin_user, cargar, equipo, chats
    ):
        chat = _conversacion(db, active_user.id, **SIN_RESPONDER)
        chats.append(chat)
        assert client.get(DIA.format("2026-12-08"), headers=auth_headers).json()["sin_responder"] == 1
        r = client.put(
            CLASIFICAR.format("2026-12-08", "whatsapp", chat.whatsapp_chat_id),
            params={"usuario_id": active_user.id},
            json={"tipo": "contactado_mail"},
            headers=admin_auth_headers,
        )
        assert r.status_code == 200, r.text
        assert r.json()["marcado_por"] == admin_user.id
        assert db.query(CrmClasificacion).one().usuario_id == active_user.id
        dia = client.get(DIA.format("2026-12-08"), headers=auth_headers).json()
        assert (dia["sin_responder"], dia["respondidas_mail"]) == (0, 1)
        (auditoria,) = db.query(Auditoria).all()
        assert (auditoria.tipo_accion, auditoria.usuario_id, auditoria.entidad_id) == (
            TipoAccion.WHATSAPP_CHAT_CIERRE,
            admin_user.id,
            chat.whatsapp_chat_id,
        )
        assert auditoria.valores_nuevos == {
            "tipo": "contactado_mail",
            "fecha": "2026-12-08",
            "vendedor_id": active_user.id,
        }


class TestLlamadasDelGrupo:
    """Owner: an incoming call routed through the VENTAS group counts for the seller whose extension answered it
    (Anura's extra-info names it, stored as `cuenta_atendio_id`); the group's calls nobody is known to have answered
    are shown apart in the team's activity as "Grupo Ventas (sin atribuir)", never lost."""

    GRUPO = 9100

    def _del_grupo(self, db, local: datetime, atendio: int | None, **extra) -> AnuraLlamada:
        datos = {"direccion": "IN", "cuenta_nombre": "VENTAS", "cuenta_atendio_id": atendio, **extra}
        return _llamada(db, self.GRUPO, local, **datos)

    def test_a_group_call_answered_by_the_seller_is_on_their_day_and_counts_once(
        self, client, db, auth_headers, active_user, admin_user, cargar
    ):
        _legajo(db, active_user, 4343)
        _legajo(db, admin_user, self.GRUPO)  # whoever holds the group's account never gets the answered call
        atendida = self._del_grupo(db, datetime(2026, 12, 8, 10, 0), 4343)
        (item,) = client.get(ITEMS.format("2026-12-08"), headers=auth_headers).json()["items"]
        assert (item["id"], item["clasificable"]) == (atendida.id, True)
        assert _clasificar(client, auth_headers, "2026-12-08", atendida, "cotizacion").status_code == 200
        dia = client.get(DIA.format("2026-12-08"), headers=auth_headers).json()
        assert (dia["llamadas"], dia["cotizaciones"], dia["sin_clasificar"]) == (1, 1, 0)
        del_grupo = servicio.leer_dia(db, admin_user.id, date(2026, 12, 8))
        assert (del_grupo["llamadas"], del_grupo["cotizaciones"]) == (0, 0)

    def test_the_team_view_shows_the_groups_unattributed_calls_per_day(
        self, client, db, admin_auth_headers, active_user, equipo
    ):
        self._del_grupo(db, datetime(2026, 12, 8, 10, 0), None)
        self._del_grupo(db, datetime(2026, 12, 8, 11, 0), None, estado="NO ANSWER", segundos_facturados=0)
        self._del_grupo(db, datetime(2026, 12, 7, 9, 0), None)
        _legajo(db, active_user, 4343)
        self._del_grupo(db, datetime(2026, 12, 8, 12, 0), 4343)  # attributed: it is the seller's
        self._del_grupo(db, datetime(2026, 12, 8, 13, 0), None, direccion="OUT")  # not an incoming call
        _llamada(db, 9200, datetime(2026, 12, 8, 14, 0), direccion="IN", cuenta_nombre="SOPORTE")  # another group
        r = client.get(LISTA, params={"desde": "2026-12-07", "hasta": "2026-12-09"}, headers=admin_auth_headers)
        assert r.status_code == 200, r.text
        assert r.json()["sin_atribuir"] == [
            {"fecha": "2026-12-07", "llamadas": 1},
            {"fecha": "2026-12-08", "llamadas": 2},
        ]
        uno = {"desde": "2026-12-07", "hasta": "2026-12-09", "usuario_id": active_user.id}
        assert client.get(LISTA, params=uno, headers=admin_auth_headers).json()["sin_atribuir"] == []

    def test_a_call_answered_by_any_of_the_sellers_internos_is_theirs_and_leaves_the_group_row(
        self, client, db, auth_headers, admin_auth_headers, active_user, cargar, equipo
    ):
        """Owner 14/12: a person with several internos (e.g. Recepción and Ventas2)."""
        _legajo(db, active_user, [4343, 4400])
        propia = _llamada(db, 4343, datetime(2026, 12, 8, 9, 0))
        atendida = self._del_grupo(db, datetime(2026, 12, 8, 10, 0), 4400)
        segunda = _llamada(db, 4400, datetime(2026, 12, 8, 11, 0))
        items = client.get(ITEMS.format("2026-12-08"), headers=auth_headers).json()["items"]
        assert [i["id"] for i in items] == [propia.id, atendida.id, segunda.id]
        assert _clasificar(client, auth_headers, "2026-12-08", atendida, "cotizacion").status_code == 200
        assert _clasificar(client, auth_headers, "2026-12-08", segunda, "seguimiento").status_code == 200
        dia = client.get(DIA.format("2026-12-08"), headers=auth_headers).json()
        assert (dia["llamadas"], dia["cotizaciones"], dia["seguimientos"], dia["sin_clasificar"]) == (3, 1, 1, 1)
        r = client.get(LISTA, params={"desde": "2026-12-08", "hasta": "2026-12-08"}, headers=admin_auth_headers)
        assert r.json()["sin_atribuir"] == []

    def test_a_legajo_holding_the_groups_account_counts_its_calls_and_the_group_row_does_not(
        self, client, db, admin_auth_headers, active_user, equipo
    ):
        _legajo(db, active_user, self.GRUPO)
        self._del_grupo(db, datetime(2026, 12, 8, 10, 0), None)
        r = client.get(LISTA, params={"desde": "2026-12-08", "hasta": "2026-12-08"}, headers=admin_auth_headers)
        assert r.json()["sin_atribuir"] == []
        assert servicio.leer_dia(db, active_user.id, date(2026, 12, 8))["llamadas"] == 1

    def test_a_call_answered_by_an_account_without_a_legajo_stays_in_the_group_row(
        self, client, db, admin_auth_headers, active_user, equipo
    ):
        _legajo(db, active_user, 4343)
        self._del_grupo(db, datetime(2026, 12, 8, 10, 0), 7777)  # no legajo holds 7777
        self._del_grupo(db, datetime(2026, 12, 8, 11, 0), 4343)  # the seller's
        r = client.get(LISTA, params={"desde": "2026-12-08", "hasta": "2026-12-08"}, headers=admin_auth_headers)
        assert r.json()["sin_atribuir"] == [{"fecha": "2026-12-08", "llamadas": 1}]
