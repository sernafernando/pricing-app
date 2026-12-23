"""CRM mail response time (handoffs/crm-mail-tiempo-respuesta-tarea.md S1-S4, owner 15/12 "todo").

S1 mail and WhatsApp medians apart (per seller and day, and for the team). S2 a shared mailbox credits the time only to
who replied (a reply sent from Pricing knows its user through `mail_envios`; one sent elsewhere is "sin asignar", the
team's). S3 a reply from ANY company mailbox in the thread counts; one without References/In-Reply-To is matched by
normalized subject + the customer's address + within 7 days, and marked. S4 no cut per day: the wait runs from the
first customer mail after the last reply to the next reply, and belongs to the day of that mail.
Invented data; Monday 2026-12-14 (Buenos Aires, UTC-3)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest

from app.models.mail_envio import MailEnvio
from app.models.mail_mensaje import MailMensaje
from app.services import crm_actividad as actividad
from app.services import crm_mail_conversaciones as crm_mail
from app.services.crm_whatsapp_conversaciones import ZONA
from tests.services.test_crm_mail import DIA, _buzon, _chat, entorno, utc  # noqa: F401  (entorno: autouse fixture)

CLIENTE = "cliente@example.org"
MANANA = DIA + timedelta(days=1)


def utc_dia(dia: date, hora: int, minuto: int = 0) -> datetime:
    return datetime(dia.year, dia.month, dia.day, hora + 3, minuto, tzinfo=UTC)


_uid = iter(range(1, 10_000))


def _entrante(db, buzon, cuando, *, hilo="<h1>", asunto="Consulta precio", message_id=None, cliente=100, de=CLIENTE):
    m = MailMensaje(
        buzon_id=buzon.id,
        carpeta="INBOX",
        uidvalidity=1,
        uid=next(_uid),
        message_id=message_id or f"<in{next(_uid)}@example.org>",
        hilo_id=hilo,
        entrante=True,
        de=de,
        de_nombre="Cliente Ejemplo",
        para=[buzon.direccion],
        cc=[],
        contraparte=de,
        asunto=asunto,
        cliente_cust_id=cliente,
        fecha=cuando,
    )
    db.add(m)
    db.flush()
    return m


def _saliente(db, buzon, cuando, *, hilo="<h1>", asunto="Re: Consulta precio", para=(CLIENTE,), referencias="<h1>"):
    message_id = f"<out{next(_uid)}@example.com>"
    m = MailMensaje(
        buzon_id=buzon.id,
        carpeta="Sent",
        uidvalidity=1,
        uid=next(_uid),
        message_id=message_id,
        in_reply_to=referencias,
        referencias=referencias,
        hilo_id=hilo if referencias else message_id,  # sync._hilo: without References the mail is its own thread
        entrante=False,
        de=buzon.direccion,
        para=list(para),
        cc=[],
        contraparte=para[0] if para else None,
        asunto=asunto,
        cliente_cust_id=100,
        fecha=cuando,
    )
    db.add(m)
    db.flush()
    return m


def _desde_pricing(db, saliente: MailMensaje, usuario_id: int) -> None:
    """The send Pricing recorded for that Sent copy (same Message-ID)."""
    db.add(
        MailEnvio(
            usuario_id=usuario_id,
            buzon_id=saliente.buzon_id,
            message_id=saliente.message_id,
            para=saliente.para,
            cc=[],
            asunto=saliente.asunto,
            resultado="ok",
        )
    )
    db.flush()


@pytest.fixture()
def compartido(db, active_user, admin_user):
    """ventas@ is assigned to both sellers; ana@ only to active_user."""
    ventas = _buzon(db, "ventas@example.com", {"usuario_id": active_user.id}, {"usuario_id": admin_user.id})
    ana = _buzon(db, "ana@example.com", {"usuario_id": active_user.id})
    return ventas, ana


def _conversaciones(db, ids, desde=DIA, hasta=DIA):
    """One per conversation (the CRM lists it once per seller of the mailbox)."""
    return {c.mail_id: c for c in crm_mail.conversaciones(db, ids, desde, hasta)}


class TestS1WhatsappYMailAparte:
    def test_the_day_has_a_mail_median_and_a_whatsapp_median_never_mixed(
        self,
        db,
        active_user,
        compartido,
        entorno,  # noqa: F811  (the imported autouse fixture)
    ):
        ventas, _ = compartido
        _entrante(db, ventas, utc(10))
        _desde_pricing(db, _saliente(db, ventas, utc(10, 40)), active_user.id)
        db.commit()
        chat = _chat(active_user.id)  # the customer wrote at 9:00 and got a WhatsApp reply at 9:10
        entorno.append(replace(chat, tuvo_respuesta=True, primera_respuesta=utc(9, 10).astimezone(ZONA)))
        d = actividad._Derivados(db, [active_user.id], DIA, DIA)
        dia = d.completar(active_user.id, {"fecha": DIA})
        assert dia["mediana_respuesta_whatsapp_min"] == 10
        assert dia["mediana_respuesta_mail_min"] == 40
        assert "mediana_respuesta_min" not in dia

    def test_the_team_has_its_medians_per_day_with_the_unassigned_mail_apart(
        self, db, active_user, admin_user, compartido
    ):
        ventas, _ = compartido
        _entrante(db, ventas, utc(9), hilo="<a>")
        _desde_pricing(db, _saliente(db, ventas, utc(9, 20), hilo="<a>", referencias="<a>"), admin_user.id)
        _entrante(db, ventas, utc(10), hilo="<b>")
        _saliente(db, ventas, utc(11), hilo="<b>", referencias="<b>")  # from webmail: nobody's
        db.commit()
        equipo = actividad._Derivados(db, [active_user.id, admin_user.id], DIA, DIA).equipo()
        assert equipo == [
            {
                "fecha": DIA,
                "llamadas": 0,
                "mediana_respuesta_whatsapp_min": None,
                "mediana_respuesta_mail_min": 40,  # 20 and 60
                "mail_respondidos_sin_asignar": 1,
                "mediana_respuesta_mail_sin_asignar_min": 60,
            }
        ]


class TestS2SoloQuienRespondio:
    def test_a_shared_mailbox_credits_the_time_only_to_the_seller_who_replied_from_pricing(
        self, db, active_user, admin_user, compartido
    ):
        ventas, _ = compartido
        _entrante(db, ventas, utc(10))
        _desde_pricing(db, _saliente(db, ventas, utc(10, 30)), admin_user.id)
        db.commit()
        d = actividad._Derivados(db, [active_user.id, admin_user.id], DIA, DIA)
        assert d.minutos_mail.get((admin_user.id, DIA)) == [30]
        assert d.minutos_mail.get((active_user.id, DIA)) is None
        # Still listed and answered for both (E6): only the time is personal.
        assert d.respondidas[(active_user.id, DIA)] == d.respondidas[(admin_user.id, DIA)] == 1
        (c,) = _conversaciones(db, [active_user.id, admin_user.id]).values()
        assert c.respondio_usuario_id == admin_user.id

    def test_a_reply_sent_outside_pricing_is_nobodys_time_only_the_teams(self, db, active_user, admin_user, compartido):
        ventas, _ = compartido
        _entrante(db, ventas, utc(10))
        _saliente(db, ventas, utc(10, 30))
        db.commit()
        d = actividad._Derivados(db, [active_user.id, admin_user.id], DIA, DIA)
        assert d.minutos_mail == {}
        assert d.equipo()[0]["mediana_respuesta_mail_sin_asignar_min"] == 30
        (c,) = _conversaciones(db, [active_user.id]).values()
        assert c.respondio_usuario_id is None and c.tuvo_respuesta


class TestS3OtroBuzonYSinReferences:
    def test_an_internal_mail_in_the_thread_is_not_the_reply(self, db, active_user, compartido):
        """Verify #2719: a forward to a colleague in the thread never ends the wait; only a mail to the customer
        (To or Cc) does."""
        ventas, ana = compartido
        entrante = _entrante(db, ventas, utc(10))
        _saliente(db, ventas, utc(10, 10), asunto="Fwd: Consulta precio", para=("colega@example.com",))
        _desde_pricing(db, _saliente(db, ana, utc(10, 40), para=("colega@example.com", CLIENTE)), active_user.id)
        db.commit()
        c = _conversaciones(db, [active_user.id])[entrante.id]
        assert (c.minutos_respuesta, c.respondio_usuario_id) == (40, active_user.id)

    def test_a_reply_with_the_customer_only_in_cc_counts(self, db, active_user, compartido):
        ventas, _ = compartido
        entrante = _entrante(db, ventas, utc(10))
        saliente = _saliente(db, ventas, utc(10, 25), para=("colega@example.com",))
        saliente.cc = [CLIENTE]
        db.commit()
        assert _conversaciones(db, [active_user.id])[entrante.id].minutos_respuesta == 25

    def test_a_reply_from_another_company_mailbox_in_the_thread_counts(self, db, active_user, compartido):
        ventas, ana = compartido
        entrante = _entrante(db, ventas, utc(10))
        _desde_pricing(db, _saliente(db, ana, utc(10, 15)), active_user.id)
        db.commit()
        c = _conversaciones(db, [active_user.id])[entrante.id]
        assert (c.minutos_respuesta, c.respondio_usuario_id, c.respuesta_fallback) == (15, active_user.id, False)

    def test_without_references_the_same_subject_to_the_customer_within_7_days_counts_marked(
        self, db, active_user, compartido
    ):
        ventas, ana = compartido
        entrante = _entrante(db, ventas, utc(10), asunto="Consulta precio  notebook")
        _saliente(db, ana, utc(12), asunto="RE: Fwd: consulta precio notebook", referencias=None)
        db.commit()
        c = _conversaciones(db, [active_user.id])[entrante.id]
        assert (c.tuvo_respuesta, c.minutos_respuesta, c.respuesta_fallback) == (True, 120, True)

    @pytest.mark.parametrize(
        "saliente",
        [
            {"asunto": "Re: Otra consulta"},  # another subject
            {"para": ("otro@example.org",)},  # to someone else
            {"cuando": utc_dia(DIA + timedelta(days=8), 9)},  # more than 7 days later
            {"cuando": utc(9)},  # before the customer's mail
        ],
    )
    def test_the_fallback_never_takes_a_mail_that_is_not_the_reply(self, db, active_user, compartido, saliente):
        ventas, ana = compartido
        entrante = _entrante(db, ventas, utc(10))
        datos = {"cuando": utc(11), "asunto": "Re: Consulta precio", "para": (CLIENTE,), **saliente}
        _saliente(db, ana, datos.pop("cuando"), referencias=None, **datos)
        db.commit()
        c = _conversaciones(db, [active_user.id], DIA, DIA + timedelta(days=9))[entrante.id]
        assert c.tuvo_respuesta is False and c.respuesta_fallback is False

    def test_a_reply_in_another_thread_is_never_taken_by_the_fallback(self, db, active_user, compartido):
        ventas, ana = compartido
        entrante = _entrante(db, ventas, utc(10))
        _saliente(db, ana, utc(11), hilo="<otro>", referencias="<otro>")  # same subject, but it answers <otro>
        db.commit()
        assert _conversaciones(db, [active_user.id])[entrante.id].tuvo_respuesta is False


class TestS4SinCortePorDia:
    def test_the_wait_runs_across_days_and_belongs_to_the_day_of_the_first_mail(self, db, active_user, compartido):
        ventas, _ = compartido
        primero = _entrante(db, ventas, utc(17))
        _entrante(db, ventas, utc_dia(MANANA, 9))  # the customer insists: same wait, not a new one
        _desde_pricing(db, _saliente(db, ventas, utc_dia(MANANA, 10)), active_user.id)
        db.commit()
        hilos = _conversaciones(db, [active_user.id], DIA, MANANA)
        assert list(hilos) == [primero.id]
        c = hilos[primero.id]
        assert (c.fecha, c.minutos_respuesta) == (DIA, 17 * 60)
        d = actividad._Derivados(db, [active_user.id], DIA, MANANA)
        assert d.minutos_mail == {(active_user.id, DIA): [17 * 60]}
        assert d.requerian[(active_user.id, MANANA)] == 0

    def test_a_mail_after_the_reply_starts_a_new_wait(self, db, active_user, compartido):
        ventas, _ = compartido
        _entrante(db, ventas, utc(9))
        _desde_pricing(db, _saliente(db, ventas, utc(9, 10)), active_user.id)
        segundo = _entrante(db, ventas, utc(15))
        _desde_pricing(db, _saliente(db, ventas, utc(15, 5)), active_user.id)
        db.commit()
        hilos = _conversaciones(db, [active_user.id])
        assert sorted(c.minutos_respuesta for c in hilos.values()) == [5, 10]
        assert hilos[segundo.id].fecha == DIA

    def test_a_wait_opened_before_the_range_is_not_a_new_one_inside_it(self, db, active_user, compartido):
        ventas, _ = compartido
        _entrante(db, ventas, utc(17))
        _entrante(db, ventas, utc_dia(MANANA, 9))
        db.commit()
        assert _conversaciones(db, [active_user.id], MANANA, MANANA) == {}

    def test_the_same_mail_in_two_company_mailboxes_is_one_conversation(self, db, active_user, compartido):
        ventas, ana = compartido
        _entrante(db, ventas, utc(10), message_id="<uno@example.org>")
        _entrante(db, ana, utc(10), message_id="<uno@example.org>")
        db.commit()
        assert len(_conversaciones(db, [active_user.id])) == 1
        d = actividad._Derivados(db, [active_user.id], DIA, DIA)
        assert d.requerian[(active_user.id, DIA)] == 1


class TestListadoDelEquipo:
    def test_the_team_view_carries_the_teams_medians_and_one_sellers_view_does_not(
        self, client, db, admin_auth_headers, rol_admin, rol_ventas, grant_permiso, active_user, compartido
    ):
        grant_permiso(rol_admin, "crm.ver_equipo")
        grant_permiso(rol_ventas, "crm.cargar_actividad")
        active_user.sm_id = 7  # a GBP vendedor: listed in the team's view
        ventas, _ = compartido
        _entrante(db, ventas, utc(10))
        _desde_pricing(db, _saliente(db, ventas, utc(10, 30)), active_user.id)
        db.commit()
        rango = {"desde": str(DIA), "hasta": str(DIA)}
        r = client.get("/api/crm/actividad", params=rango, headers=admin_auth_headers)
        assert r.status_code == 200, r.text
        assert r.json()["equipo"] == [
            {
                "fecha": str(DIA),
                "llamadas": 0,
                "mediana_respuesta_whatsapp_min": None,
                "mediana_respuesta_mail_min": 30.0,
                "mail_respondidos_sin_asignar": 0,
                "mediana_respuesta_mail_sin_asignar_min": None,
            }
        ]
        (vendedor,) = [v for v in r.json()["vendedores"] if v["usuario_id"] == active_user.id]
        (dia,) = [d for d in vendedor["dias"] if d["fecha"] == str(DIA)]
        assert (dia["mediana_respuesta_mail_min"], dia["mediana_respuesta_whatsapp_min"]) == (30.0, None)
        uno = {**rango, "usuario_id": active_user.id}
        assert client.get("/api/crm/actividad", params=uno, headers=admin_auth_headers).json()["equipo"] == []
