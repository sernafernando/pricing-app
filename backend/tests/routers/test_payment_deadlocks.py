"""A payment that loses a deadlock against someone working on its order asks to retry (409): nothing was saved."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import OperationalError

from app.models.cheque import Cheque
from app.routers.administracion_cheques import _PERMISO
from tests.routers.test_sell_in_operaciones import _message, gestor, nuevo_pedido, proveedores  # noqa: F401 - fixtures

ROOT = "/api/administracion/compras"
OPS = "app.services.ordenes_pago_service"
PAID = {"caja_id": 1, "fecha_pago_real": "2026-12-23"}
NEW = {"proveedor_id": 1, "empresa_id": 1, "moneda": "ARS", "monto_total": "10", "modo_imputacion": "a_cuenta"}


class Deadlock(Exception):
    pgcode = "40P01"


@pytest.mark.parametrize(
    ("path", "body", "step"),
    [
        ("/ordenes-pago", {**NEW, "ncs_aplicadas": [{"nc_id": 1, "monto": "1"}]}, f"{OPS}.crear"),
        ("/ordenes-pago/crear-y-pagar", {**NEW, **PAID}, f"{OPS}.crear_y_pagar"),
        ("/ordenes-pago/1/pagar", PAID, f"{OPS}.ejecutar_pago"),
        ("/ordenes-pago/1/anular", {"motivo": "no iba"}, f"{OPS}.anular"),
        ("/ordenes-pago/1/cancelar-pendiente", {"motivo": "no iba"}, f"{OPS}.cancelar_pendiente"),
        ("/ordenes-pago/1/aplicar-nc", {"nc_id": 1, "monto": "10"}, f"{OPS}.aplicar_nc_desde_op"),
        ("/imputaciones/1/desimputar", {"motivo": "no iba"}, "app.services.imputaciones_service.desimputar"),
        (
            "/imputaciones/1/reimputar",
            {"motivo": "no iba", "destino_tipo": "saldo"},
            "app.services.imputaciones_service.reimputar",
        ),
        ("/ordenes-pago/1/distribuir-automatico", {}, "app.services.imputaciones_service.distribuir_fifo"),
        (
            "/ncs-locales/1/aplicar",
            {"destino_tipo": "pedido_compra", "destino_id": 1, "monto_imputado": "10"},
            "app.services.pedidos_service.take_payment_turn",
        ),
        ("/ncs-locales/1/cancelar", {"motivo": "no iba"}, "app.services.ncs_locales_service.transicionar"),
    ],
)
def test_a_deadlock_asks_to_retry(
    client,
    db,
    gestor,  # noqa: F811
    rol_admin,
    grant_permiso,
    proveedores,  # noqa: F811
    monkeypatch,
    path,
    body,
    step,
) -> None:
    def aborted(*_args, **_kwargs):
        raise OperationalError("SELECT", {}, Deadlock())

    for permiso in ("gestionar_ordenes_compra", "ejecutar_pagos", "aprobar_ordenes_compra"):
        grant_permiso(rol_admin, f"administracion.{permiso}")
    monkeypatch.setattr(step, aborted)
    note = SimpleNamespace(id=1, estado="aprobado")
    monkeypatch.setattr("app.routers.administracion_compras._obtener_nc_o_404", lambda *_: note)
    monkeypatch.setattr("app.routers.administracion_compras._obtener_op_o_404", lambda *_: None)

    r = client.post(f"{ROOT}{path}", json=body, headers=gestor)

    assert (r.status_code, "Reintentá" in _message(r)) == (409, True), r.text


@pytest.mark.parametrize(("path", "body"), [("anular", {"motivo": "no iba"}), ("echeq", {"accion": "aceptar"})])
def test_a_deadlock_on_a_cheque_asks_to_retry(
    client,
    db,
    gestor,  # noqa: F811
    rol_admin,
    grant_permiso,
    monkeypatch,
    path,
    body,
) -> None:
    def aborted(*_args, **_kwargs):
        raise OperationalError("SELECT", {}, Deadlock())

    cheque = Cheque(
        tipo="tercero",
        estado="en_cartera",
        numero="1",
        monto=Decimal("10"),
        fecha_emision=date(2026, 12, 23),
        fecha_pago=date(2026, 12, 23),
    )
    db.add(cheque)
    db.flush()
    grant_permiso(rol_admin, _PERMISO)
    monkeypatch.setattr("app.services.cheques_service.transicionar_cheque", aborted)

    r = client.post(f"/api/administracion/cheques/cheques/{cheque.id}/{path}", json=body, headers=gestor)

    assert (r.status_code, "Reintentá" in _message(r)) == (409, True), r.text
