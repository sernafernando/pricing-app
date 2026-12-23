# ruff: noqa: F811 - the fixtures imported from the neighbour test modules are taken as parameters
"""A tactical's payment marked "Verificado" (siso-pago-verificado S1, S2, S5; owner 16/12: "un check para cuando se
agregue un pago Ale pueda poner que está ok"): only with `tacticals.verificar_pagos`, checking stores who and when,
unchecking clears them, and each change leaves an audit row with the previous value. The list and the tactical carry
`verificado`, `verificado_por`, `verificado_por_nombre` and `verificado_at`. Postgres test database (`_pg_app`)."""

from __future__ import annotations

import pytest

from app.core.config import settings
from app.models.auditoria import Auditoria, TipoAccion
from tests.routers._pg_app import engine  # noqa: F401 - the fixture, by name
from tests.routers.test_tactical_cobranza import COBRO, lector, productos, tactical_id  # noqa: F401 - fixtures
from tests.routers.test_tacticals import BASE, _message
from tests.services._aprobacion import aprobar_siempre  # noqa: F401 - the fixture, by name

pytestmark = [pytest.mark.postgres, pytest.mark.usefixtures("aprobar_siempre")]

PERMISO = "tacticals.verificar_pagos"


@pytest.fixture()
def cobrado(client, tactical_id, lector) -> int:
    assert client.put(f"{BASE}/{tactical_id}/cobranza", json=COBRO, headers=lector).status_code == 200
    return tactical_id


@pytest.fixture()
def verificador(rol_admin, lector, grant_permiso):
    grant_permiso(rol_admin, PERMISO)
    return lector


def _verificar(client, tactical_id: int, headers: dict, verificado: bool = True):
    return client.put(f"{BASE}/{tactical_id}/cobranza/verificacion", json={"verificado": verificado}, headers=headers)


def _auditoria(db) -> list[Auditoria]:
    db.expire_all()
    tipos = (TipoAccion.TACTICAL_COBRANZA_VERIFICADA, TipoAccion.TACTICAL_COBRANZA_DESVERIFICADA)
    return db.query(Auditoria).filter(Auditoria.tipo_accion.in_(tipos)).order_by(Auditoria.id).all()


def test_without_the_permission_it_is_a_403_and_nothing_changes(
    client, db, cobrado, rol_ventas, active_user, auth_headers, grant_permiso
) -> None:
    for codigo in ("sell_out.ver", "sell_out.gestionar"):
        grant_permiso(rol_ventas, codigo)

    resp = _verificar(client, cobrado, auth_headers)

    assert (resp.status_code, _message(resp)) == (403, f"Falta el permiso {PERMISO}")
    cobranza = client.get(f"{BASE}/{cobrado}", headers=auth_headers).json()["cobranza"]
    assert (cobranza["verificado"], cobranza["verificado_por"], cobranza["verificado_at"]) == (False, None, None)
    assert _auditoria(db) == []


def test_checking_stores_who_and_when_and_audits_the_previous_value(client, db, cobrado, verificador, admin_user):
    resp = _verificar(client, cobrado, verificador)

    assert resp.status_code == 200, resp.text
    cobranza = resp.json()["cobranza"]
    assert (cobranza["verificado"], cobranza["verificado_por"]) == (True, admin_user.id)
    assert cobranza["verificado_por_nombre"] == admin_user.nombre
    assert cobranza["verificado_at"] is not None
    (fila,) = _auditoria(db)
    assert (fila.tipo_accion, fila.usuario_id) == (TipoAccion.TACTICAL_COBRANZA_VERIFICADA, admin_user.id)
    assert fila.valores_anteriores == {
        "tactical_id": cobrado,
        "verificado": False,
        "verificado_por": None,
        "verificado_at": None,
    }
    assert fila.valores_nuevos["verificado"] is True
    assert fila.valores_nuevos["verificado_por"] == admin_user.id


def test_unchecking_clears_who_and_when_and_audits_who_had_verified_it(client, db, cobrado, verificador, admin_user):
    verificado_at = _verificar(client, cobrado, verificador).json()["cobranza"]["verificado_at"]

    resp = _verificar(client, cobrado, verificador, verificado=False)

    assert resp.status_code == 200, resp.text
    cobranza = resp.json()["cobranza"]
    assert (cobranza["verificado"], cobranza["verificado_por"], cobranza["verificado_at"]) == (False, None, None)
    assert cobranza["verificado_por_nombre"] is None
    _, fila = _auditoria(db)
    assert fila.tipo_accion == TipoAccion.TACTICAL_COBRANZA_DESVERIFICADA
    assert fila.valores_anteriores["verificado"] is True
    assert fila.valores_anteriores["verificado_por"] == admin_user.id
    assert fila.valores_anteriores["verificado_at"].replace("+00:00", "Z")[:19] == verificado_at[:19]


def test_the_list_carries_the_verification(client, cobrado, verificador, admin_user) -> None:
    _verificar(client, cobrado, verificador)

    (item,) = client.get(BASE, params={"cobranza": "cobrados"}, headers=verificador).json()["items"]

    assert (item["cobranza"]["verificado"], item["cobranza"]["verificado_por_nombre"]) == (True, admin_user.nombre)


def test_a_tactical_without_a_payment_has_nothing_to_verify(client, tactical_id, verificador) -> None:
    resp = _verificar(client, tactical_id, verificador)

    assert (resp.status_code, _message(resp)) == (404, "El tactical no tiene un cobro cargado")


# S6 (owner 16/12, "Sí, editar lo desmarca"): editing a verified payment unchecks it in the same save, audited as an
# unverify with the reason "editado"; Ale has to verify it again.
def test_editing_a_verified_payment_unchecks_it_audited_as_editado(client, db, cobrado, verificador, admin_user):
    _verificar(client, cobrado, verificador)

    resp = client.put(f"{BASE}/{cobrado}/cobranza", json={**COBRO, "fecha_cobro": "2026-11-12"}, headers=verificador)

    assert resp.status_code == 200, resp.text
    cobranza = resp.json()["cobranza"]
    assert (cobranza["fecha_cobro"], cobranza["verificado"]) == ("2026-11-12", False)
    assert (cobranza["verificado_por"], cobranza["verificado_at"], cobranza["verificado_por_nombre"]) == (
        None,
        None,
        None,
    )
    _, fila = _auditoria(db)
    assert (fila.tipo_accion, fila.comentario, fila.usuario_id) == (
        TipoAccion.TACTICAL_COBRANZA_DESVERIFICADA,
        "editado",
        admin_user.id,
    )
    assert (fila.valores_anteriores["verificado"], fila.valores_nuevos["verificado"]) == (True, False)


def test_saving_a_verified_payment_unchanged_keeps_it_verified(client, db, cobrado, verificador) -> None:
    _verificar(client, cobrado, verificador)

    resp = client.put(f"{BASE}/{cobrado}/cobranza", json=COBRO, headers=verificador)

    assert resp.json()["cobranza"]["verificado"] is True
    assert len(_auditoria(db)) == 1


def test_editing_an_unverified_payment_audits_no_unverify(client, db, cobrado, verificador) -> None:
    resp = client.put(f"{BASE}/{cobrado}/cobranza", json={**COBRO, "fecha_cobro": "2026-11-12"}, headers=verificador)

    assert (resp.status_code, resp.json()["cobranza"]["verificado"]) == (200, False)
    assert _auditoria(db) == []


def test_undoing_a_verified_payment_audits_the_unverify(client, db, cobrado, verificador, admin_user) -> None:
    _verificar(client, cobrado, verificador)

    assert client.delete(f"{BASE}/{cobrado}/cobranza", headers=verificador).status_code == 200

    _, fila = _auditoria(db)
    assert (fila.tipo_accion, fila.comentario, fila.usuario_id) == (
        TipoAccion.TACTICAL_COBRANZA_DESVERIFICADA,
        "cobro deshecho",
        admin_user.id,
    )
    assert fila.valores_anteriores["verificado"] is True


# S6, documents (verifier 16/12): a document change alters what Ale verified, so uploading or deleting one unchecks
# the payment in the same transaction, audited with the reason "documento".
PDF = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


@pytest.fixture()
def carpeta(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "TACTICALS_UPLOADS_DIR", str(tmp_path / "tacticals"))


def _subir(client, tactical_id: int, headers: dict):
    archivos = [("archivos", ("NC 0001-123.pdf", PDF, "application/pdf"))]
    return client.post(f"{BASE}/{tactical_id}/cobranza/adjuntos", files=archivos, headers=headers)


def _verificado(client, tactical_id: int, headers: dict) -> bool:
    return client.get(f"{BASE}/{tactical_id}", headers=headers).json()["cobranza"]["verificado"]


def _desmarcado_por_documento(db, usuario_id: int) -> None:
    fila = _auditoria(db)[-1]
    assert (fila.tipo_accion, fila.comentario, fila.usuario_id) == (
        TipoAccion.TACTICAL_COBRANZA_DESVERIFICADA,
        "documento",
        usuario_id,
    )
    assert (fila.valores_anteriores["verificado"], fila.valores_nuevos["verificado"]) == (True, False)


def test_uploading_a_document_unchecks_a_verified_payment(
    client, db, cobrado, verificador, admin_user, carpeta
) -> None:
    _verificar(client, cobrado, verificador)

    assert _subir(client, cobrado, verificador).status_code == 201

    assert _verificado(client, cobrado, verificador) is False
    _desmarcado_por_documento(db, admin_user.id)


def test_deleting_a_document_unchecks_a_verified_payment(client, db, cobrado, verificador, admin_user, carpeta) -> None:
    adjunto_id = _subir(client, cobrado, verificador).json()[0]["id"]
    _verificar(client, cobrado, verificador)

    resp = client.delete(f"{BASE}/{cobrado}/cobranza/adjuntos/{adjunto_id}", headers=verificador)

    assert resp.status_code == 204
    assert _verificado(client, cobrado, verificador) is False
    _desmarcado_por_documento(db, admin_user.id)


def test_a_document_on_an_unverified_payment_audits_no_unverify(client, db, cobrado, verificador, carpeta) -> None:
    assert _subir(client, cobrado, verificador).status_code == 201

    assert _auditoria(db) == []


def test_a_refused_document_keeps_the_payment_verified(client, db, cobrado, verificador, carpeta) -> None:
    _verificar(client, cobrado, verificador)
    archivos = [("archivos", ("nota.txt", b"hola", "text/plain"))]

    resp = client.post(f"{BASE}/{cobrado}/cobranza/adjuntos", files=archivos, headers=verificador)

    assert resp.status_code == 422
    assert _verificado(client, cobrado, verificador) is True
    assert len(_auditoria(db)) == 1
