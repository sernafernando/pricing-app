"""Per-ticket routes see exactly what the list shows (security fix).

The list and the board are scoped by `_visible_tickets_filter`: `tickets.admin` sees every ticket, `tickets.ver` sees
the tickets of its active sectores plus the ones it created, anyone else only the ones it created. Every route that
takes a ticket id (or a proposal id, which belongs to a ticket) applies the same rule and answers 404 for a ticket the
user cannot see, so an id cannot be probed. Before the fix any `tickets.ver` user read and wrote every ticket by id.
"""

from __future__ import annotations

import pytest

from app.models.permiso import Permiso, UsuarioPermisoOverride
from app.tickets.models.adjunto_ticket import AdjuntoTicket
from app.tickets.models.asignacion_ticket import AsignacionTicket
from app.tickets.models.comentario_ticket import ComentarioTicket
from app.tickets.models.historial_ticket import HistorialTicket
from app.tickets.models.propuesta_ia import PropuestaIA
from app.tickets.models.sector_usuario import SectorUsuario
from tests.tickets.test_board_endpoint import _headers, _make_admin, _make_ticket, _make_workflow

BASE = "/api/tickets"
# Every human write permission of the module (not the tickets.agente service one, which sees all), so a 404 can only
# come from the ticket's visibility.
PERMISOS = ["tickets.ver", "tickets.gestionar", "tickets.triage.confirmar"]


def _conceder(db, usuario, codigos):
    for codigo in codigos:
        permiso = db.query(Permiso).filter(Permiso.codigo == codigo).first()
        if permiso is None:
            permiso = Permiso(codigo=codigo, nombre=codigo, categoria="tickets")
            db.add(permiso)
            db.flush()
        db.add(UsuarioPermisoOverride(usuario_id=usuario.id, permiso_id=permiso.id, concedido=True))
    db.flush()


@pytest.fixture()
def mundo(db):
    """Sector A with its viewer (every tickets permission, member of A only); sector B with a ticket created by
    someone else, plus an attachment and a pending AI proposal on it."""
    sector_a, _, estados_a, tipo_a, creador_a = _make_workflow(db)
    sector_b, _, estados_b, tipo_b, creador_b = _make_workflow(db)
    visor = creador_a
    _conceder(db, visor, PERMISOS)
    db.add(SectorUsuario(sector_id=sector_a.id, usuario_id=visor.id, activo=True))
    propio = _make_ticket(db, sector_a, tipo_a, estados_a[0], creador_b, titulo="Ticket del sector A")
    ajeno = _make_ticket(db, sector_b, tipo_b, estados_b[0], creador_b, titulo="Ticket SECRETO del sector B")
    adjunto = AdjuntoTicket(
        ticket_id=ajeno.id,
        nombre_archivo="b.txt",
        path_archivo="no-existe/b.txt",
        mime_type="text/plain",
        tamano_bytes=1,
        subido_por_id=creador_b.id,
    )
    propuesta = PropuestaIA(ticket_id=ajeno.id, campo="urgencia", valor_propuesto="alta", estado="pendiente")
    db.add_all([adjunto, propuesta])
    db.commit()
    return {
        "visor": visor,
        "creador_b": creador_b,
        "propio": propio,
        "ajeno": ajeno,
        "estado_inicial_b": estados_b[0],
        "estado_b": estados_b[1],
        "adjunto": adjunto,
        "propuesta": propuesta,
    }


def _rutas(m):
    t, a, p = m["ajeno"].id, m["adjunto"].id, m["propuesta"].id
    return [
        ("get", f"/tickets/{t}", {}),
        ("patch", f"/tickets/{t}", {"json": {"titulo": "Título cambiado por otro sector"}}),
        ("post", f"/tickets/{t}/transicion", {"json": {"nuevo_estado_id": m["estado_b"].id}}),
        ("get", f"/tickets/{t}/asignables", {}),
        ("post", f"/tickets/{t}/asignar", {"json": {"usuario_id": m["visor"].id}}),
        ("post", f"/tickets/marcar-revisado/{t}", {}),
        ("get", f"/tickets/{t}/comentarios", {}),
        ("post", f"/tickets/{t}/comentarios", {"json": {"contenido": "hola"}}),
        ("get", f"/tickets/{t}/historial", {}),
        ("get", f"/tickets/{t}/adjuntos", {}),
        ("post", f"/tickets/{t}/adjuntos", {"files": {"file": ("x.txt", b"x", "text/plain")}}),
        ("get", f"/tickets/{t}/adjuntos/{a}/descargar", {}),
        ("delete", f"/tickets/{t}/adjuntos/{a}", {}),
        ("get", f"/tickets/{t}/propuestas", {}),
        ("post", f"/tickets/{t}/triage", {}),
        ("post", f"/propuestas/{p}/confirmar", {}),
        ("post", f"/propuestas/{p}/descartar", {}),
        ("post", "/propuestas/confirmar-batch", {"json": {"propuesta_ids": [p]}}),
    ]


def test_every_per_ticket_route_answers_404_for_a_ticket_of_another_sector(client, db, mundo):
    headers = _headers(mundo["visor"])
    respuestas = {
        f"{metodo.upper()} {ruta}": getattr(client, metodo)(BASE + ruta, headers=headers, **extra).status_code
        for metodo, ruta, extra in _rutas(mundo)
    }
    assert respuestas == {clave: 404 for clave in respuestas}

    ajeno = mundo["ajeno"]
    db.expire_all()
    assert ajeno.titulo == "Ticket SECRETO del sector B"
    assert ajeno.estado_id == mundo["estado_inicial_b"].id
    assert db.query(AsignacionTicket).filter(AsignacionTicket.ticket_id == ajeno.id).count() == 0
    assert db.query(ComentarioTicket).filter(ComentarioTicket.ticket_id == ajeno.id).count() == 0
    assert db.query(HistorialTicket).filter(HistorialTicket.ticket_id == ajeno.id).count() == 0
    assert db.query(AdjuntoTicket).filter(AdjuntoTicket.ticket_id == ajeno.id).count() == 1
    assert db.get(PropuestaIA, mundo["propuesta"].id).estado == "pendiente"


def test_the_404_does_not_tell_an_invisible_ticket_from_a_missing_one(client, mundo):
    headers = _headers(mundo["visor"])
    invisible = client.get(f"{BASE}/tickets/{mundo['ajeno'].id}", headers=headers)
    inexistente = client.get(f"{BASE}/tickets/999999", headers=headers)
    assert (invisible.status_code, inexistente.status_code) == (404, 404)
    assert invisible.json()["error"]["code"] == inexistente.json()["error"]["code"]
    assert invisible.json()["error"]["message"] == f"Ticket {mundo['ajeno'].id} no encontrado"
    assert inexistente.json()["error"]["message"] == "Ticket 999999 no encontrado"


def test_a_ticket_of_my_sector_is_still_readable(client, mundo):
    headers = _headers(mundo["visor"])
    t = mundo["propio"].id
    for ruta in (f"/tickets/{t}", f"/tickets/{t}/comentarios", f"/tickets/{t}/historial", f"/tickets/{t}/adjuntos"):
        assert client.get(BASE + ruta, headers=headers).status_code == 200, ruta
    assert client.get(f"{BASE}/tickets/{t}/propuestas", headers=headers).status_code == 200


def test_the_creator_reads_his_own_ticket_without_tickets_ver(client, mundo):
    r = client.get(f"{BASE}/tickets/{mundo['ajeno'].id}", headers=_headers(mundo["creador_b"]))
    assert r.status_code == 200, r.text
    assert r.json()["titulo"] == "Ticket SECRETO del sector B"


def test_tickets_admin_reads_any_ticket(client, db, mundo):
    admin = _make_admin(db)
    db.commit()
    r = client.get(f"{BASE}/tickets/{mundo['ajeno'].id}", headers=_headers(admin))
    assert r.status_code == 200, r.text


def test_a_list_user_sees_in_the_list_exactly_what_he_can_open(client, mundo):
    headers = _headers(mundo["visor"])
    ids = {t["id"] for t in client.get(f"{BASE}/tickets", headers=headers).json()["items"]}
    assert mundo["propio"].id in ids and mundo["ajeno"].id not in ids


def test_the_tickets_agente_service_user_sees_every_ticket_like_admin(client, db, mundo):
    """`agente-ia` (tickets.ver + tickets.agente, seeded with no sectores) triages and moves every ticket."""
    _, _, _, _, agente = _make_workflow(db)
    _conceder(db, agente, ["tickets.ver", "tickets.agente"])
    db.commit()
    headers = _headers(agente)
    assert client.get(f"{BASE}/tickets/{mundo['ajeno'].id}", headers=headers).status_code == 200
    ids = {t["id"] for t in client.get(f"{BASE}/tickets", headers=headers).json()["items"]}
    assert {mundo["propio"].id, mundo["ajeno"].id} <= ids
