"""WAHA stage 1 PR3 (owner L18, L19): the internal numbers list (our staff and areas) edited from Pricing with
`whatsapp.config`: list, add, edit the label, remove, and "Marcar como interno" from a chat. Their chats become
`interno` (hidden from the linkers); every change audited. The seed script loads a local file and prints counts only.
Invented numbers."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.models.auditoria import Auditoria, TipoAccion
from app.models.tb_customer import TBCustomer
from app.models.whatsapp import WhatsappChat, WhatsappNumeroInterno, WhatsappPhone
from app.scripts import whatsapp_seed_internos

URL = "/api/whatsapp/internos"
MARCAR = "/api/whatsapp/chats/{}/interno"
NUMEROS = "/api/whatsapp/numeros"


@pytest.fixture()
def config(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "whatsapp.config")


@pytest.fixture()
def chat(db, rol_ventas, grant_permiso) -> WhatsappChat:
    grant_permiso(rol_ventas, "whatsapp.vincular")
    phone = WhatsappPhone(session="Ventas_Prueba", label="Ventas prueba")
    db.add(phone)
    db.flush()
    c = WhatsappChat(
        phone_id=phone.id,
        chat_key="5491100000009",
        jid="5491100000009@c.us",
        peer_phone="5491100000009",
        contact_name="Soporte Gauss",
        is_group=False,
    )
    db.add(c)
    db.flush()
    return c


def _auditorias(db, tipo):
    return db.query(Auditoria).filter(Auditoria.tipo_accion == tipo).order_by(Auditoria.id).all()


def test_adds_lists_edits_and_removes_audited(client, db, auth_headers, config, active_user):
    r = client.post(URL, json={"telefono": "+54 9 11 0000-0001", "etiqueta": "Depósito"}, headers=auth_headers)
    assert r.status_code == 201, r.text
    nuevo = r.json()
    assert (nuevo["telefono"], nuevo["etiqueta"]) == ("5491100000001", "Depósito")
    fila = db.get(WhatsappNumeroInterno, nuevo["id"])
    assert (fila.phone, fila.created_by, fila.active) == ("5491100000001", active_user.id, True)
    (alta,) = _auditorias(db, TipoAccion.WHATSAPP_INTERNO_AGREGADO)
    assert (alta.item_id, alta.entidad_tipo, alta.entidad_id) == (None, "whatsapp_interno", fila.id)
    assert alta.valores_nuevos == {"telefono": "5491100000001", "etiqueta": "Depósito"}

    r = client.patch(f"{URL}/{fila.id}", json={"etiqueta": "Depósito central"}, headers=auth_headers)
    assert r.status_code == 200
    (edicion,) = _auditorias(db, TipoAccion.WHATSAPP_INTERNO_EDITADO)
    assert (edicion.valores_anteriores, edicion.valores_nuevos) == (
        {"etiqueta": "Depósito"},
        {"etiqueta": "Depósito central"},
    )
    assert [(i["telefono"], i["etiqueta"]) for i in client.get(URL, headers=auth_headers).json()] == [
        ("5491100000001", "Depósito central")
    ]

    assert client.delete(f"{URL}/{fila.id}", headers=auth_headers).status_code == 204
    assert client.get(URL, headers=auth_headers).json() == []
    db.refresh(fila)
    assert fila.active is False
    (baja,) = _auditorias(db, TipoAccion.WHATSAPP_INTERNO_BORRADO)
    assert baja.valores_anteriores == {"telefono": "5491100000001", "etiqueta": "Depósito central"}
    # Removed twice, or edited once removed: 404.
    assert client.delete(f"{URL}/{fila.id}", headers=auth_headers).status_code == 404
    assert client.patch(f"{URL}/{fila.id}", json={"etiqueta": "x"}, headers=auth_headers).status_code == 404

    # Adding it again reactivates the same row.
    r = client.post(URL, json={"telefono": "011 0000-0001", "etiqueta": "Vuelve"}, headers=auth_headers)
    assert (r.status_code, r.json()["id"]) == (201, fila.id)


@pytest.mark.parametrize(
    "body, status",
    [
        ({"telefono": "123", "etiqueta": "Corto"}, 422),
        ({"telefono": "0000-0001", "etiqueta": "Sin característica"}, 422),
        ({"telefono": "5491100000001", "etiqueta": ""}, 422),
        ({"telefono": "11 0000-0001", "etiqueta": "Repetido"}, 409),
    ],
)
def test_refusals(client, db, auth_headers, config, body, status):
    db.add(WhatsappNumeroInterno(phone="5491100000001", label="Ya está"))
    db.flush()
    assert client.post(URL, json=body, headers=auth_headers).status_code == status


def test_a_concurrent_add_of_the_same_number_is_a_conflict(client, db, auth_headers, config, monkeypatch):
    """Not there when checked, added by another user before this insert: 409, one row, no audit."""
    db.add(WhatsappNumeroInterno(phone="5491100000001", label="Del otro"))
    db.flush()
    monkeypatch.setattr(db, "scalar", lambda stmt: None)
    r = client.post(URL, json={"telefono": "5491100000001", "etiqueta": "Mío"}, headers=auth_headers)
    monkeypatch.undo()
    assert r.status_code == 409
    assert [f.label for f in db.query(WhatsappNumeroInterno)] == ["Del otro"]
    assert _auditorias(db, TipoAccion.WHATSAPP_INTERNO_AGREGADO) == []


def test_marking_a_chat_as_internal_hides_it_from_the_linker(client, db, auth_headers, config, chat):
    assert [n["chat_id"] for n in client.get(NUMEROS, headers=auth_headers).json()] == [chat.id]
    r = client.post(MARCAR.format(chat.id), json={}, headers=auth_headers)
    assert r.status_code == 201, r.text
    assert (r.json()["telefono"], r.json()["etiqueta"]) == ("5491100000009", "Soporte Gauss")
    assert client.get(NUMEROS, headers=auth_headers).json() == []
    assert len(_auditorias(db, TipoAccion.WHATSAPP_INTERNO_AGREGADO)) == 1
    assert client.post(MARCAR.format(chat.id), json={}, headers=auth_headers).status_code == 409


def test_a_linked_chat_is_not_marked_internal(client, db, auth_headers, config, chat):
    db.add(TBCustomer(comp_id=1, cust_id=100, cust_name="CLIENTE UNO"))
    chat.link_status, chat.cust_id = "vinculado", 100
    db.flush()
    r = client.post(MARCAR.format(chat.id), json={}, headers=auth_headers)
    assert r.status_code == 409
    assert db.query(WhatsappNumeroInterno).count() == 0


def test_needs_its_permission(client, auth_headers, chat):
    assert client.get(URL, headers=auth_headers).status_code == 403
    assert (
        client.post(URL, json={"telefono": "5491100000001", "etiqueta": "x"}, headers=auth_headers).status_code == 403
    )
    assert client.post(MARCAR.format(chat.id), json={}, headers=auth_headers).status_code == 403


def test_seed_script_is_idempotent_and_prints_counts_only(db, tmp_path, capsys):
    archivo = tmp_path / "internos"
    archivo.write_text("# our numbers\n5491100000001\n+54 9 11 0000-0002,Administración\n\n123\n")
    assert whatsapp_seed_internos.cargar(db, archivo) == {"agregados": 2, "existentes": 0, "invalidos": 1}
    assert whatsapp_seed_internos.cargar(db, archivo) == {"agregados": 0, "existentes": 2, "invalidos": 1}
    filas = {(f.phone, f.label, f.created_by) for f in db.query(WhatsappNumeroInterno)}
    assert filas == {("5491100000001", "Interno", None), ("5491100000002", "Administración", None)}
    whatsapp_seed_internos.main(["--file", str(archivo)], session=db)
    salida = capsys.readouterr().out
    assert "1100000001" not in salida and "Administración" not in salida
    assert "agregados=0 existentes=2 invalidos=1" in salida


def test_editing_and_removing_need_whatsapp_config(client, db, auth_headers):
    fila = WhatsappNumeroInterno(phone="5491100000001", label="Depósito")
    db.add(fila)
    db.flush()
    assert client.patch(f"{URL}/{fila.id}", json={"etiqueta": "x"}, headers=auth_headers).status_code == 403
    assert client.delete(f"{URL}/{fila.id}", headers=auth_headers).status_code == 403
    assert (fila.label, fila.active) == ("Depósito", True)


def test_a_concurrent_reactivation_is_a_conflict(client, db, auth_headers, config, monkeypatch):
    """Read inactive, reactivated by another user before this write: 409 and no second audit row."""
    fila = WhatsappNumeroInterno(phone="5491100000001", label="Del otro", active=True)
    db.add(fila)
    db.flush()
    monkeypatch.setattr(db, "scalar", lambda stmt: SimpleNamespace(id=fila.id, active=False))
    r = client.post(URL, json={"telefono": "11 0000-0001", "etiqueta": "Mío"}, headers=auth_headers)
    monkeypatch.undo()
    assert r.status_code == 409
    db.refresh(fila)
    assert fila.label == "Del otro"
    assert _auditorias(db, TipoAccion.WHATSAPP_INTERNO_AGREGADO) == []


def test_an_old_mobile_with_the_15_is_stored_without_it(client, db, auth_headers, config):
    """The same normalization as the Anura calls (`services.telefonos`): area + 15 + number becomes its 549 form."""
    r = client.post(URL, json={"telefono": "011 15 0000-0001", "etiqueta": "Con 15"}, headers=auth_headers)
    assert r.status_code == 201, r.text
    assert db.get(WhatsappNumeroInterno, r.json()["id"]).phone == "5491100000001"
