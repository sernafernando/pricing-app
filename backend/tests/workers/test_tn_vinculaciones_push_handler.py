"""`tienda_nube.vinculaciones_push` (tn-vinculaciones T3: S6, S7): every 15 minutes, the pilot rows of "Fallan en
GBP" whose price or stock changed on our side. Shadow rows always; real pushes only with `TN_PUSH_PILOTO_HABILITADO`.
TN and GBP are faked: nothing leaves the test.

Catalog: variant 12 (item 10) and 22 (item 20) are pilot rows in falla_gbp; 13 is a pilot row in Dudas and 14 a
falla_gbp row outside the pilot (never pushed). Our price for item 10 is 1100.00 (base 1000.00) and its stock 3 (base
5), so variant 12 has two changes; variant 22 has none.
"""

from __future__ import annotations

import secrets
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.core.config import settings
from app.core.security import get_password_hash
from app.models.auditoria import Auditoria, TipoAccion
from app.models.markup_tienda import TiendaConfig
from app.models.producto import ProductoERP, ProductoPricing
from app.models.tn_vinculaciones import TnPushLog, TnSyncCampo, TnVinculoVariante
from app.models.usuario import AuthProvider, RolUsuario, Usuario
from app.services.tienda_nube_product_client import TnRateLimited
from app.services.tn_vinculaciones import empuje
from app.workers.context import WorkerContext
from app.workers.handlers import tn_vinculaciones_push
from app.workers.handlers.tn_vinculaciones_push import handler
from app.workers.registry import REGISTRY

OK = {"ok": True, "status_code": 200, "ambiguous": False, "body": []}


def ctx(segundos: int = 200, *, parar=lambda: False) -> WorkerContext:
    return WorkerContext(deadline=datetime.now(UTC) + timedelta(seconds=segundos), stop_requested=parar)


class FakeClient:
    """Answers `patch_stock_price` from a list (an exception is raised); records every body sent."""

    def __init__(self, respuestas, al_llamar=None) -> None:
        self.respuestas = list(respuestas)
        self.llamadas: list[list[dict]] = []
        self.al_llamar = al_llamar

    async def patch_stock_price(self, items, *, pacer=None) -> dict:
        self.llamadas.append(items)
        if self.al_llamar:
            self.al_llamar()
        respuesta = self.respuestas.pop(0) if len(self.respuestas) > 1 else self.respuestas[0]
        if isinstance(respuesta, Exception):
            raise respuesta
        return respuesta


def _vinculo(db, variant_id: int, product_id: int, item_id: int, estado="falla_gbp", en_piloto=True) -> None:
    db.add(
        TnVinculoVariante(
            tn_variant_id=variant_id,
            tn_product_id=product_id,
            item_id=item_id,
            origen="gbp",
            estado=estado,
            en_piloto=en_piloto,
        )
    )


def _base(db, variant_id: int, campo: str, valor_tn: str | None, nuestro: str | None) -> None:
    db.add(TnSyncCampo(tn_variant_id=variant_id, campo=campo, valor_tn=valor_tn, valor_nuestro_base=nuestro))


@pytest.fixture()
def piloto(db, rol_ventas, monkeypatch: pytest.MonkeyPatch) -> dict:
    db.add(
        Usuario(
            username="sistema",
            email="sistema@example.com",
            nombre="Sistema",
            password_hash=get_password_hash(secrets.token_urlsafe(16)),
            rol=RolUsuario.VENTAS,
            rol_id=rol_ventas.id,
            auth_provider=AuthProvider.LOCAL,
            activo=True,
        )
    )
    db.add_all([ProductoERP(item_id=i, codigo=f"C{i}", descripcion=f"Item {i}") for i in (10, 20)])
    db.flush()
    db.add(ProductoPricing(item_id=10, participa_web_transferencia=True, precio_web_transferencia=Decimal("1000")))
    db.add(ProductoPricing(item_id=20, participa_web_transferencia=True, precio_web_transferencia=Decimal("500")))
    db.add(TiendaConfig(clave="porcentaje_tarjeta_tn", valor=10))
    _vinculo(db, 12, 1, 10)
    _vinculo(db, 22, 2, 20)
    _vinculo(db, 13, 3, 10, estado="duda")
    _vinculo(db, 14, 4, 10, en_piloto=False)
    for variant_id in (12, 13, 14):
        _base(db, variant_id, "precio", "1200.00", "1000.00")
        _base(db, variant_id, "stock", "4", "5")
        _base(db, variant_id, "precio_promocional", "900.00", None)
    _base(db, 22, "precio", "600.00", "550.00")
    _base(db, 22, "stock", "1", "1")
    db.flush()

    @contextmanager
    def _background_db():
        yield db

    estado = {"stock": {10: 3, 20: 1}, "lecturas": 0, "esperas": []}

    def _leer_stock():
        estado["lecturas"] += 1
        return estado["stock"]

    monkeypatch.setattr(tn_vinculaciones_push, "get_background_db", _background_db)
    monkeypatch.setattr(empuje, "leer_stock_gbp", _leer_stock)
    monkeypatch.setattr(empuje, "_dormir", estado["esperas"].append)
    monkeypatch.setattr(settings, "TN_PUSH_PILOTO_HABILITADO", False)
    return estado


def _con_cliente(monkeypatch: pytest.MonkeyPatch, cliente: FakeClient) -> FakeClient:
    monkeypatch.setattr(settings, "TN_PUSH_PILOTO_HABILITADO", True)
    monkeypatch.setattr(tn_vinculaciones_push, "TiendaNubeProductClient", lambda: cliente)
    return cliente


def _muchas(db, cuantas: int) -> list[int]:
    """`cuantas` more pilot variants of item 10 whose price changed (stock unchanged: base 3)."""
    ids = list(range(1000, 1000 + cuantas))
    for variant_id in ids:
        _vinculo(db, variant_id, 100 + variant_id % 7, 10)
        _base(db, variant_id, "precio", "1200.00", "1000.00")
        _base(db, variant_id, "stock", "3", "3")
    db.query(TnSyncCampo).filter(TnSyncCampo.tn_variant_id == 12).delete()
    db.flush()
    return ids


def _log(db, modo: str) -> list[tuple]:
    db.expire_all()
    filas = db.query(TnPushLog).filter(TnPushLog.modo == modo).order_by(TnPushLog.id).all()
    return [(f.tn_variant_id, f.campo, f.valor_tn, f.valor_nuevo, f.ok, f.status_code) for f in filas]


def _campos(db, variant_id: int) -> dict[str, tuple]:
    db.expire_all()
    filas = db.query(TnSyncCampo).filter(TnSyncCampo.tn_variant_id == variant_id).all()
    return {f.campo: (f.valor_tn, f.valor_nuestro_base, f.empujado_valor, f.empujado_el is not None) for f in filas}


def _empujes(db) -> list[Auditoria]:
    return (
        db.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.TN_VINCULO_EMPUJADO).order_by(Auditoria.id).all()
    )


def test_it_is_registered_every_15_minutes_and_schedule_only() -> None:
    assert handler in REGISTRY
    assert handler.name == "tienda_nube.vinculaciones_push"
    assert handler.interval == timedelta(minutes=15)
    assert handler.channels == ()
    assert handler.run_at_local is None
    assert handler.deadline_seconds == 240


def test_the_flag_is_off_by_default() -> None:
    assert type(settings).model_fields["TN_PUSH_PILOTO_HABILITADO"].default is False


class TestFlagApagado:
    def test_writes_shadow_rows_only_and_never_calls_tn(self, db, piloto, monkeypatch) -> None:
        monkeypatch.setattr(tn_vinculaciones_push, "TiendaNubeProductClient", lambda: pytest.fail("TN client built"))
        antes = _campos(db, 12)

        result = handler.run(ctx())

        assert result.success is True
        assert result.detail == {
            "habilitado": False,
            "candidatos": 2,
            "cambios": 2,
            "sombra_nuevas": 2,
            "empujados": 0,
            "fallidos": 0,
            "stock_conocido": True,
        }
        assert _log(db, "sombra") == [
            (12, "precio", "1200.00", "1100.00", None, None),
            (12, "stock", "4", "3", None, None),
        ]
        assert _log(db, "real") == [] and _empujes(db) == []
        assert _campos(db, 12) == antes

    def test_the_same_values_do_not_spam_and_a_new_change_logs_again(self, db, piloto) -> None:
        handler.run(ctx())
        segunda = handler.run(ctx())
        db.query(ProductoPricing).filter(ProductoPricing.item_id == 10).update(
            {"precio_web_transferencia": Decimal("1100")}
        )
        db.flush()
        tercera = handler.run(ctx())

        assert segunda.detail["sombra_nuevas"] == 0
        assert tercera.detail["sombra_nuevas"] == 1
        assert [fila[:4] for fila in _log(db, "sombra")][-1] == (12, "precio", "1200.00", "1210.00")

    def test_unknown_stock_from_gbp_only_skips_stock(self, db, piloto) -> None:
        piloto["stock"] = None

        result = handler.run(ctx())

        assert result.detail["stock_conocido"] is False
        assert [fila[:2] for fila in _log(db, "sombra")] == [(12, "precio")]

    def test_without_pilot_rows_gbp_is_not_read(self, db, piloto) -> None:
        db.query(TnVinculoVariante).update({"en_piloto": False})
        db.flush()

        result = handler.run(ctx())

        assert result.detail["candidatos"] == 0 and piloto["lecturas"] == 0


class TestFlagPrendido:
    def test_pushes_the_changed_fields_logs_updates_the_baseline_and_audits(self, db, piloto, monkeypatch) -> None:
        cliente = _con_cliente(monkeypatch, FakeClient([OK]))

        result = handler.run(ctx())

        assert cliente.llamadas == [
            [{"id": 1, "variants": [{"id": 12, "price": "1100.00", "inventory_levels": [{"stock": 3}]}]}]
        ]
        assert result.success is True
        assert (result.detail["habilitado"], result.detail["empujados"], result.detail["fallidos"]) == (True, 2, 0)
        assert _log(db, "real") == [
            (12, "precio", "1200.00", "1100.00", True, 200),
            (12, "stock", "4", "3", True, 200),
        ]
        assert len(_log(db, "sombra")) == 2
        campos = _campos(db, 12)
        assert campos["precio"] == ("1100.00", "1100.00", "1100.00", True)
        assert campos["stock"] == ("3", "3", "3", True)
        assert campos["precio_promocional"] == ("900.00", None, None, False)
        (auditoria,) = _empujes(db)
        assert (auditoria.entidad_tipo, auditoria.entidad_id, auditoria.item_id) == ("tn_vinculo", 12, 10)
        assert auditoria.valores_anteriores == {"precio": "1200.00", "stock": "4"}
        assert auditoria.valores_nuevos == {"precio": "1100.00", "stock": "3"}
        assert auditoria.comentario == "status 200"
        assert auditoria.usuario.username == "sistema"

        siguiente = handler.run(ctx())

        assert siguiente.detail["cambios"] == 0 and len(cliente.llamadas) == 1

    @pytest.mark.parametrize(
        ("respuesta", "ok"),
        [
            ({"ok": False, "status_code": 502, "ambiguous": True, "body": None}, None),
            ({"ok": False, "status_code": None, "ambiguous": True, "body": None}, None),
            ({"ok": False, "status_code": 422, "ambiguous": False, "body": {"error": "x"}}, False),
        ],
    )
    def test_a_failed_or_ambiguous_push_keeps_the_baseline_and_is_not_retried(
        self, db, piloto, monkeypatch, respuesta, ok
    ) -> None:
        cliente = _con_cliente(monkeypatch, FakeClient([respuesta]))
        antes = _campos(db, 12)

        result = handler.run(ctx())

        assert len(cliente.llamadas) == 1
        assert [(f[1], f[4], f[5]) for f in _log(db, "real")] == [
            ("precio", ok, respuesta["status_code"]),
            ("stock", ok, respuesta["status_code"]),
        ]
        assert _campos(db, 12) == antes
        assert _empujes(db) == []
        assert (result.detail["empujados"], result.detail["fallidos"]) == (0, 2)

    def test_more_than_50_variants_go_in_batches_of_50(self, db, piloto, monkeypatch) -> None:
        ids = _muchas(db, 60)
        cliente = _con_cliente(monkeypatch, FakeClient([OK]))

        result = handler.run(ctx())

        enviadas = [[v["id"] for p in llamada for v in p["variants"]] for llamada in cliente.llamadas]
        assert [len(v) for v in enviadas] == [50, 10]
        assert sorted(enviadas[0] + enviadas[1]) == ids
        assert all(v == {"id": v["id"], "price": "1100.00"} for p in cliente.llamadas[0] for v in p["variants"])
        assert result.detail["empujados"] == 60

    def test_a_429_backs_off_and_then_goes_through(self, db, piloto, monkeypatch) -> None:
        cliente = _con_cliente(monkeypatch, FakeClient([TnRateLimited(3), OK]))

        result = handler.run(ctx())

        assert len(cliente.llamadas) == 2 and piloto["esperas"] == [3]
        assert result.detail["empujados"] == 2

    def test_exhausted_429_retries_stop_the_run_cleanly(self, db, piloto, monkeypatch) -> None:
        _muchas(db, 60)
        cliente = _con_cliente(monkeypatch, FakeClient([TnRateLimited(None)]))

        result = handler.run(ctx())

        assert len(cliente.llamadas) == 5  # the first batch only: 1 try + 4 retries, as tn_publish_core.batch
        assert piloto["esperas"] == [1.0, 2.0, 4.0, 8.0]
        assert result.success is True and result.detail["detenido"] == "429"
        reales = _log(db, "real")
        assert len(reales) == 50 and {(f[4], f[5]) for f in reales} == {(False, 429)}
        assert _empujes(db) == []

    def test_the_deadline_or_a_stop_ends_the_run_between_batches(self, db, piloto, monkeypatch) -> None:
        _muchas(db, 60)
        parar = {"ya": False}
        cliente = _con_cliente(monkeypatch, FakeClient([OK], al_llamar=lambda: parar.update(ya=True)))

        result = handler.run(ctx(parar=lambda: parar["ya"]))

        assert len(cliente.llamadas) == 1
        assert result.detail["empujados"] == 50 and result.detail["detenido"] == "deadline"

    def test_near_the_deadline_nothing_starts(self, db, piloto, monkeypatch) -> None:
        cliente = _con_cliente(monkeypatch, FakeClient([OK]))

        result = handler.run(ctx(1))

        assert result.detail == {"skipped": "deadline"} and cliente.llamadas == []
        assert _log(db, "sombra") == []
