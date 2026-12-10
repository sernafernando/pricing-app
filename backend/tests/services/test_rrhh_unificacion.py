"""CRM D4 PR 1a: the legajo save reuses `usuario_vendedor.aplicar`, which validates, sets and audits the seller
without committing, so the legajo's three links commit together. Invented data."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy.exc import IntegrityError

from app.models.auditoria import Auditoria, TipoAccion
from app.models.rrhh_empleado import RRHHEmpleado
from app.models.tb_salesman import TBSalesman
from app.services import rrhh_unificacion, usuario_vendedor


@pytest.fixture()
def vendedor(db) -> None:
    db.add(TBSalesman(comp_id=1, sm_id=5, sm_name="Vendedora Uno"))
    db.flush()


def test_aplicar_sets_and_audits_without_committing(db, active_user, admin_user, vendedor, monkeypatch):
    def no_commit() -> None:
        raise AssertionError("aplicar must not commit")

    monkeypatch.setattr(db, "commit", no_commit)
    assert usuario_vendedor.aplicar(db, active_user, 5, admin_user) is True
    assert active_user.sm_id == 5
    db.flush()
    (a,) = db.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.USUARIO_VENDEDOR_VINCULADO).all()
    assert (a.entidad_id, a.valores_anteriores, a.valores_nuevos) == (active_user.id, {"sm_id": None}, {"sm_id": 5})
    # The same seller again changes nothing.
    assert usuario_vendedor.aplicar(db, active_user, 5, admin_user) is False


def test_a_save_that_loses_a_race_for_the_extension_is_a_409_not_a_500(db, admin_user, monkeypatch):
    # Two saves at once: the other one committed the same extension after our check; its unique index refuses ours.
    empleado = RRHHEmpleado(nombre="Ana", apellido="Paz", dni="dni77", legajo="77", fecha_ingreso=date(2024, 1, 1))
    db.add(empleado)
    db.flush()

    def carrera() -> None:
        raise IntegrityError("UPDATE rrhh_empleados", {}, Exception("ix_rrhh_empleados_anura_cuenta_id"))

    monkeypatch.setattr(db, "commit", carrera)
    with pytest.raises(rrhh_unificacion.UnificacionError) as error:
        rrhh_unificacion.guardar(db, empleado.id, None, [], 4242, False, admin_user)
    assert error.value.status == 409
    assert str(error.value) == rrhh_unificacion.CONCURRENTE


def test_a_race_while_freeing_the_previous_holders_extension_is_a_409_not_a_500(db, admin_user, monkeypatch):
    # Moving an extension flushes its release first; a concurrent save colliding there is the same 409.
    def legajo(numero: str, cuenta=None) -> RRHHEmpleado:
        e = RRHHEmpleado(nombre="N", apellido=numero, dni=f"dni{numero}", legajo=numero, fecha_ingreso=date(2024, 1, 1))
        e.anura_cuenta_id = cuenta
        db.add(e)
        return e

    previo, nuevo = legajo("71", 4343), legajo("72")
    db.flush()

    real = db.flush
    fallidos = []

    def carrera(*args, **kwargs) -> None:
        # Only the flush that writes the previous holder's release collides; any other flush (autoflush) runs.
        if previo in db.dirty and previo.anura_cuenta_id is None:
            fallidos.append(nuevo.anura_cuenta_id)
            raise IntegrityError("UPDATE rrhh_empleados", {}, Exception("ix_rrhh_empleados_anura_cuenta_id"))
        real(*args, **kwargs)

    monkeypatch.setattr(db, "flush", carrera)
    with pytest.raises(rrhh_unificacion.UnificacionError) as error:
        rrhh_unificacion.guardar(db, nuevo.id, None, [], 4343, True, admin_user)
    assert (error.value.status, str(error.value)) == (409, rrhh_unificacion.CONCURRENTE)
    # It failed at the release, before the new legajo took the extension.
    assert fallidos == [None]


def test_aplicar_refuses_an_unknown_seller(db, active_user, admin_user, vendedor):
    with pytest.raises(usuario_vendedor.VinculoError) as error:
        usuario_vendedor.aplicar(db, active_user, 999, admin_user)
    assert error.value.status == 422
    assert active_user.sm_id is None
