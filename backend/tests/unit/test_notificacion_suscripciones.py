"""Notification subscriptions at creation time (owner L47/L48).

A user who muted a tipo gets no row from any creator; with no subscription rows every creator keeps
today's recipients; an explicit ``recibir=true`` adds a user to a permission fan-out. The fan-out
helpers and the single-user creators are covered here; factura / faltantes in
``test_compras_alertas_service.py``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.core.security import get_password_hash
from app.models.notificacion import Notificacion
from app.models.notificacion_suscripcion import NotificacionSuscripcion
from app.models.permiso import Permiso, RolPermisoBase
from app.models.producto import ProductoERP, ProductoPricing
from app.models.rol import Rol
from app.models.usuario import AuthProvider, RolUsuario, Usuario
from app.scripts import agregar_metricas_ml_incremental, agregar_metricas_ml_local
from app.services import notificacion_suscripciones as suscripciones
from app.services.notificacion_service import NotificacionService, crear_notificaciones_para_permisos

PERMISO = "administracion.gestionar_ordenes_compra"
TIPO = "compras.pedido_monto_difiere_factura"
PERMISO_MARKUP = "reportes.recibir_notificaciones_markup"


def _user(db, rol: Rol, username: str) -> Usuario:
    user = Usuario(
        username=username,
        email=f"{username}@example.com",
        nombre=username,
        password_hash=get_password_hash("TestPass123!"),
        rol=RolUsuario.VENTAS,
        rol_id=rol.id,
        auth_provider=AuthProvider.LOCAL,
        activo=True,
    )
    db.add(user)
    db.flush()
    return user


def _grant(db, rol: Rol, codigo: str) -> None:
    permiso = Permiso(codigo=codigo, nombre=codigo, categoria=codigo.split(".")[0], orden=1)
    db.add(permiso)
    db.flush()
    db.add(RolPermisoBase(rol_id=rol.id, permiso_id=permiso.id))
    db.flush()


@pytest.fixture
def users(db) -> dict[str, Usuario]:
    holders = Rol(codigo="HOLDERS", nombre="Holders", es_sistema=False, orden=50, activo=True)
    others = Rol(codigo="OTHERS", nombre="Others", es_sistema=False, orden=51, activo=True)
    db.add_all([holders, others])
    db.flush()
    _grant(db, holders, PERMISO)
    _grant(db, holders, PERMISO_MARKUP)
    return {
        "h1": _user(db, holders, "holder_1"),
        "h2": _user(db, holders, "holder_2"),
        "outsider": _user(db, others, "outsider"),
    }


def _sub(db, user: Usuario, tipo: str, recibir: bool) -> None:
    db.add(NotificacionSuscripcion(user_id=user.id, tipo=tipo, recibir=recibir))
    db.flush()


def _ids(db, tipo: str) -> set[int]:
    return {n.user_id for n in db.query(Notificacion).filter(Notificacion.tipo == tipo).all()}


class TestCrearNotificacionesParaPermisos:
    def _crear(self, db) -> None:
        crear_notificaciones_para_permisos(db, permisos_requeridos=[PERMISO], tipo=TIPO, mensaje="m")
        db.flush()

    def test_no_rows_keeps_todays_recipients(self, db, users) -> None:
        self._crear(db)
        assert _ids(db, TIPO) == {users["h1"].id, users["h2"].id}

    def test_muted_user_gets_no_row(self, db, users) -> None:
        _sub(db, users["h1"], TIPO, False)
        self._crear(db)
        assert _ids(db, TIPO) == {users["h2"].id}

    def test_a_mute_of_another_tipo_changes_nothing(self, db, users) -> None:
        _sub(db, users["h1"], "markup_bajo", False)
        self._crear(db)
        assert _ids(db, TIPO) == {users["h1"].id, users["h2"].id}

    def test_explicit_receive_adds_a_user_without_the_permission(self, db, users) -> None:
        _sub(db, users["outsider"], TIPO, True)
        self._crear(db)
        assert _ids(db, TIPO) == {users["h1"].id, users["h2"].id, users["outsider"].id}

    def test_explicit_receive_skips_an_inactive_user(self, db, users) -> None:
        users["outsider"].activo = False
        _sub(db, users["outsider"], TIPO, True)
        self._crear(db)
        assert _ids(db, TIPO) == {users["h1"].id, users["h2"].id}


class TestNotificacionServiceCrearNotificacion:
    def test_muted_user_gets_no_row(self, db, users) -> None:
        _sub(db, users["h1"], TIPO, False)
        assert NotificacionService(db).crear_notificacion(user_id=users["h1"].id, tipo=TIPO, mensaje="m") is None
        assert _ids(db, TIPO) == set()

    def test_no_row_keeps_creating(self, db, users) -> None:
        notif = NotificacionService(db).crear_notificacion(user_id=users["h1"].id, tipo=TIPO, mensaje="m")
        assert notif is not None and notif.user_id == users["h1"].id


@pytest.mark.parametrize("script", [agregar_metricas_ml_incremental, agregar_metricas_ml_local])
class TestMarkupBajo:
    """Both markup scripts fan out to holders of the markup permission, after the subscriptions."""

    def _crear(self, db, script, monkeypatch) -> None:
        monkeypatch.setattr(script, "costo_actual_producto", lambda _db, _item: (None, None), raising=False)
        db.add(ProductoERP(item_id=4242, codigo="C4242", descripcion="Producto"))
        db.add(ProductoPricing(item_id=4242, markup_calculado=Decimal("20")))
        db.flush()
        row = SimpleNamespace(
            costo_sin_iva=Decimal("100"),
            pack_id=None,
            item_id=4242,
            id_operacion=987654,
            ml_id="2000001",
            moneda_costo="ARS",
            cambio_momento=None,
            subcat_id=None,
            pricelist_id=None,
            comision_base_porcentaje=None,
            marca=None,
            categoria=None,
            codigo="C4242",
            descripcion="Producto",
            monto_total=Decimal("90"),
            monto_unitario=Decimal("90"),
            fecha_venta=datetime(2026, 11, 20, tzinfo=timezone.utc),
            iva=Decimal("21"),
            cantidad=1,
        )
        metricas = {"markup_porcentaje": -10.0, "costo_envio": 0}
        assert script.crear_notificacion_markup_bajo(db, row, metricas, producto_erp=object()) is True
        db.flush()

    def test_no_rows_keeps_todays_recipients(self, db, users, script, monkeypatch) -> None:
        self._crear(db, script, monkeypatch)
        assert _ids(db, "markup_bajo") == {users["h1"].id, users["h2"].id}

    def test_muted_user_gets_no_row(self, db, users, script, monkeypatch) -> None:
        _sub(db, users["h1"], "markup_bajo", False)
        self._crear(db, script, monkeypatch)
        assert _ids(db, "markup_bajo") == {users["h2"].id}


class TestGuardarSuscripcion:
    def test_muting_marks_unread_rows_of_that_tipo_read(self, db, users) -> None:
        db.add_all(
            [
                Notificacion(user_id=users["h1"].id, tipo=TIPO, mensaje="a", leida=False),
                Notificacion(user_id=users["h1"].id, tipo="markup_bajo", mensaje="b", leida=False),
                Notificacion(user_id=users["h2"].id, tipo=TIPO, mensaje="c", leida=False),
            ]
        )
        db.flush()
        marcadas = suscripciones.guardar_suscripcion(
            db, usuario=users["h1"], tipo=TIPO, recibir=False, actor=users["h2"]
        )
        db.flush()
        assert marcadas == 1
        unread = {(n.user_id, n.tipo) for n in db.query(Notificacion).filter(Notificacion.leida.is_(False)).all()}
        assert unread == {(users["h1"].id, "markup_bajo"), (users["h2"].id, TIPO)}
        row = db.get(NotificacionSuscripcion, (users["h1"].id, TIPO))
        assert row.recibir is False and row.actualizado_por_id == users["h2"].id

    def test_muting_a_tipo_he_does_not_get_by_default_still_marks_his_unread_read(self, db, users) -> None:
        """The outsider lacks the permission (default: not received), so no row is stored, but his old unread
        rows of the tipo (from before he lost it) still go read."""
        db.add(Notificacion(user_id=users["outsider"].id, tipo=TIPO, mensaje="viejo", leida=False))
        db.flush()
        marcadas = suscripciones.guardar_suscripcion(
            db, usuario=users["outsider"], tipo=TIPO, recibir=False, actor=users["h1"]
        )
        db.flush()
        assert marcadas == 1
        assert db.get(NotificacionSuscripcion, (users["outsider"].id, TIPO)) is None
        assert db.query(Notificacion).filter(Notificacion.leida.is_(False)).count() == 0

    def test_setting_the_default_value_removes_the_override(self, db, users) -> None:
        _sub(db, users["h1"], TIPO, False)
        suscripciones.guardar_suscripcion(db, usuario=users["h1"], tipo=TIPO, recibir=True, actor=users["h1"])
        db.flush()
        assert db.get(NotificacionSuscripcion, (users["h1"].id, TIPO)) is None

    def test_unknown_tipo_is_rejected(self, db, users) -> None:
        with pytest.raises(ValueError):
            suscripciones.guardar_suscripcion(db, usuario=users["h1"], tipo="nope", recibir=False, actor=users["h1"])
