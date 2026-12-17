"""`tienda_nube.vinculaciones_push` (tn-vinculaciones S6, S7 and the TN push outbox): every minute, the DUE rows of
`tn_push_pendiente` (enqueued by `encolar.encolar_tn` when something that moves a TN value changes), 50 items per
batch. Only the variants of those items are evaluated: shadow rows always, real pushes only of pilot rows and only
with `TN_PUSH_PILOTO_HABILITADO`. A done item's row is deleted only if its token is still the one read (a newer
enqueue keeps it) and its variants get `token_empujado`; a failure keeps it with `intentos + 1` and a 1, 2, 4, 8 ...
60-minute backoff. Nothing that was not enqueued is read or pushed. Our values come from Pricing only (L11): GBP's
report 78 is never read (it raises here). TN changes made without us (GBP or by hand) are logged as 'externo' and
followed, never fought. TN is faked: nothing leaves the test.

Catalog: variant 12 (item 10) and 22 (item 20) are pilot rows in falla_gbp; 13 (item 10) is a pilot row in Dudas and
14 (item 10) a falla_gbp row outside the pilot (never pushed). Our price for item 10 is 1100.00 (base 1000.00) and its
stock (`productos_erp.stock`) 3 (base 5), so variant 12 has two changes; variant 22 has none. TN live shows the
baseline's stock (12: 4, 22: 1); the TN mirror has no rows unless a test adds them.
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
from app.models.tienda_nube_producto import TiendaNubeProducto
from app.models.tn_vinculaciones import TnPushLog, TnPushPendiente, TnSyncCampo, TnVinculoVariante
from app.models.usuario import AuthProvider, RolUsuario, Usuario
from app.services import tn_reconciliation_service
from app.services.tienda_nube_product_client import TnProductLookupError, TnRateLimited
from app.services.tn_vinculaciones import empuje
from app.services.tn_vinculaciones import consultas
from app.services.tn_vinculaciones.correcciones import CorreccionError
from app.services.tn_vinculaciones.encolar import (
    MOTIVO_REVISION,
    MOTIVO_STOCK,
    PUSH_ERROR,
    PUSH_PENDIENTE,
    encolar_tn,
)
from app.workers.context import WorkerContext
from app.workers.handlers import tn_vinculaciones_push
from app.workers.handlers.tn_vinculaciones_push import handler
from app.workers.registry import REGISTRY

OK = {"ok": True, "status_code": 200, "ambiguous": False, "body": []}


def ctx(segundos: int = 200, *, parar=lambda: False) -> WorkerContext:
    return WorkerContext(deadline=datetime.now(UTC) + timedelta(seconds=segundos), stop_requested=parar)


class FakeClient:
    """Answers `patch_stock_price` from a list (an exception is raised); records every body sent. `get_variant`
    answers from `variantes` (a dict, None for TN's 404, or an exception) and records every read."""

    def __init__(self, respuestas, al_llamar=None) -> None:
        self.respuestas = list(respuestas)
        self.llamadas: list[list[dict]] = []
        self.al_llamar = al_llamar
        self.variantes: dict[int, object] = {12: {"id": 12, "stock": 4}, 22: {"id": 22, "stock": 1}}
        self.lecturas: list[tuple[int, int]] = []

    async def get_variant(self, product_id, variant_id, *, pacer=None) -> dict | None:
        self.lecturas.append((product_id, variant_id))
        respuesta = self.variantes.get(variant_id)
        if isinstance(respuesta, Exception):
            raise respuesta
        return respuesta

    async def patch_stock_price(self, items, *, pacer=None) -> dict:
        self.llamadas.append(items)
        if self.al_llamar:
            self.al_llamar()
        respuesta = self.respuestas.pop(0) if len(self.respuestas) > 1 else self.respuestas[0]
        if isinstance(respuesta, Exception):
            raise respuesta
        if respuesta["ok"]:  # TN now shows the stock sent
            for producto in items:
                for variante in producto["variants"]:
                    if "inventory_levels" in variante:
                        self.variantes[variante["id"]] = {"id": variante["id"], **variante["inventory_levels"][0]}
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
    db.add_all(
        [ProductoERP(item_id=i, codigo=f"C{i}", descripcion=f"Item {i}", stock=s) for i, s in ((10, 3), (20, 1))]
    )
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

    def _reporte_78(*args, **kwargs):
        raise AssertionError("GBP report 78 must not be read by the pilot")

    estado = {"esperas": [], "cliente": FakeClient([OK])}
    monkeypatch.setattr(tn_vinculaciones_push, "get_background_db", _background_db)
    monkeypatch.setattr(tn_reconciliation_service, "fetch_gbp_report_78", _reporte_78)
    monkeypatch.setattr(empuje, "_dormir", estado["esperas"].append)
    monkeypatch.setattr(settings, "TN_PUSH_PILOTO_HABILITADO", False)
    monkeypatch.setattr(tn_vinculaciones_push, "TiendaNubeProductClient", lambda: estado["cliente"])
    return estado


def _con_cliente(monkeypatch: pytest.MonkeyPatch, cliente: FakeClient) -> FakeClient:
    monkeypatch.setattr(settings, "TN_PUSH_PILOTO_HABILITADO", True)
    monkeypatch.setattr(tn_vinculaciones_push, "TiendaNubeProductClient", lambda: cliente)
    return cliente


def _correr(db, items=(10, 20), **kwargs):
    """Enqueue the items (as a change of theirs would) and run the drain once."""
    encolar_tn(db, list(items), "prueba")
    db.flush()
    return handler.run(ctx(**kwargs))


HACE_UNA_HORA = datetime.now(UTC) - timedelta(hours=1)


def _espejo(db, variant_id: int, product_id: int, precio: str, promo: str | None = None) -> None:
    """TN's price and promo for the variant in our mirror (`tienda_nube_productos`)."""
    db.add(
        TiendaNubeProducto(
            product_id=product_id,
            variant_id=variant_id,
            price=Decimal(precio),
            promotional_price=None if promo is None else Decimal(promo),
            activo=True,
        )
    )
    db.flush()


def _sin_cambios_nuestros(db) -> None:
    """Variant 12's baseline of ours equals our values now (1100.00, stock 3), set an hour ago: nothing of ours to
    push, and the mirror is not too recent to compare."""
    db.query(TnSyncCampo).filter(TnSyncCampo.tn_variant_id == 12, TnSyncCampo.campo == "precio").update(
        {"valor_nuestro_base": "1100.00", "base_el": HACE_UNA_HORA}
    )
    db.query(TnSyncCampo).filter(TnSyncCampo.tn_variant_id == 12, TnSyncCampo.campo == "stock").update(
        {"valor_nuestro_base": "3", "base_el": HACE_UNA_HORA}
    )
    db.query(TnSyncCampo).filter(TnSyncCampo.tn_variant_id == 12, TnSyncCampo.campo == "precio_promocional").update(
        {"base_el": HACE_UNA_HORA}
    )
    db.flush()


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


def _utc(momento: datetime) -> datetime:
    return momento if momento.tzinfo else momento.replace(tzinfo=UTC)


def _pendientes(db) -> dict[int, TnPushPendiente]:
    db.expire_all()
    return {fila.item_id: fila for fila in db.query(TnPushPendiente).all()}


def _tokens_empujados(db) -> dict[int, str | None]:
    db.expire_all()
    return dict(db.query(TnVinculoVariante.tn_variant_id, TnVinculoVariante.token_empujado).all())


def test_it_is_registered_every_minute_and_schedule_only() -> None:
    assert handler in REGISTRY
    assert handler.name == "tienda_nube.vinculaciones_push"
    assert handler.interval == timedelta(minutes=1)
    assert handler.channels == ()
    assert handler.run_at_local is None
    assert handler.deadline_seconds == 240


def test_the_flag_is_off_by_default() -> None:
    assert type(settings).model_fields["TN_PUSH_PILOTO_HABILITADO"].default is False


@pytest.mark.parametrize(("intentos", "minutos"), [(1, 1), (2, 2), (3, 4), (4, 8), (6, 32), (7, 60), (50, 60)])
def test_the_backoff_doubles_from_one_minute_up_to_an_hour(intentos: int, minutos: int) -> None:
    assert empuje.espera_reintento(intentos) == timedelta(minutes=minutos)


class TestCola:
    """Only what was enqueued, and due, is evaluated; done rows go, failures stay with a backoff."""

    def test_nothing_enqueued_reads_and_pushes_nothing(self, db, piloto, monkeypatch) -> None:
        cliente = _con_cliente(monkeypatch, piloto["cliente"])

        result = handler.run(ctx())

        assert result.success is True and result.detail["items"] == 0
        assert cliente.lecturas == [] and cliente.llamadas == []
        assert _log(db, "sombra") == [] and _log(db, "externo") == []

    def test_items_that_were_not_enqueued_are_never_read_or_pushed(self, db, piloto, monkeypatch) -> None:
        cliente = _con_cliente(monkeypatch, piloto["cliente"])

        result = _correr(db, items=(20,))

        assert cliente.lecturas == [(2, 22)]
        assert cliente.llamadas == []  # variant 12 (item 10) changed, but item 10 was not enqueued
        assert _log(db, "sombra") == []
        assert result.detail["candidatos"] == 1

    def test_only_due_rows_are_processed(self, db, piloto, monkeypatch) -> None:
        cliente = _con_cliente(monkeypatch, piloto["cliente"])
        encolar_tn(db, [10, 20], "prueba")
        luego = datetime.now(UTC) + timedelta(minutes=5)
        db.query(TnPushPendiente).filter(TnPushPendiente.item_id == 10).update({"proximo_intento_at": luego})
        db.flush()

        result = handler.run(ctx())

        assert cliente.lecturas == [(2, 22)] and cliente.llamadas == []
        assert list(_pendientes(db)) == [10]
        assert result.detail["items"] == 1 and result.detail["hechos"] == 1

    def test_a_done_item_is_deleted_and_its_variants_get_the_token(self, db, piloto, monkeypatch) -> None:
        _con_cliente(monkeypatch, piloto["cliente"])
        encolar_tn(db, [10, 20], "prueba")
        db.flush()
        tokens = {item_id: fila.token for item_id, fila in _pendientes(db).items()}

        result = handler.run(ctx())

        assert _pendientes(db) == {}
        assert _tokens_empujados(db) == {12: tokens[10], 13: tokens[10], 14: tokens[10], 22: tokens[20]}
        assert (result.detail["hechos"], result.detail["reintentos"]) == (2, 0)

    def test_a_token_bumped_during_the_push_keeps_the_row(self, db, piloto, monkeypatch) -> None:
        cliente = _con_cliente(monkeypatch, FakeClient([OK], al_llamar=lambda: encolar_tn(db, [10], "stock")))
        encolar_tn(db, [10], "prueba")
        db.flush()
        leido = _pendientes(db)[10].token

        handler.run(ctx())

        assert len(cliente.llamadas) == 1
        fila = _pendientes(db)[10]
        assert fila.token != leido and fila.motivo == "stock" and fila.intentos == 0
        assert _utc(fila.proximo_intento_at) <= datetime.now(UTC)
        assert _tokens_empujados(db)[12] == leido  # what was pushed is the read token's values

    def test_a_rejected_push_backs_off_and_counts_the_attempt(self, db, piloto, monkeypatch) -> None:
        rechazo = {"ok": False, "status_code": 422, "ambiguous": False, "body": {"error": "x"}}
        _con_cliente(monkeypatch, FakeClient([rechazo]))
        encolar_tn(db, [10], "prueba")
        db.flush()
        antes = datetime.now(UTC)

        result = handler.run(ctx())

        fila = _pendientes(db)[10]
        assert fila.intentos == 1
        assert "422" in fila.ultimo_error
        assert antes + timedelta(seconds=55) <= _utc(fila.proximo_intento_at) <= antes + timedelta(minutes=1, seconds=5)
        assert _tokens_empujados(db)[12] is None
        assert (result.detail["hechos"], result.detail["reintentos"]) == (0, 1)

        db.query(TnPushPendiente).update({"proximo_intento_at": antes - timedelta(seconds=1)})
        db.flush()
        handler.run(ctx())

        fila = _pendientes(db)[10]
        assert fila.intentos == 2
        assert _utc(fila.proximo_intento_at) >= antes + timedelta(minutes=1, seconds=55)

    def test_items_are_taken_50_at_a_time_and_a_run_is_bounded(self, db, piloto, monkeypatch) -> None:
        for item_id in range(100, 160):  # 60 linked items outside the pilot: evaluated, nothing to read or push
            _vinculo(db, 10_000 + item_id, 9, item_id, estado="ok", en_piloto=False)
        db.flush()
        encolar_tn(db, list(range(100, 160)), "prueba")
        db.flush()
        monkeypatch.setattr(empuje, "MAX_LOTES", 1)

        primera = handler.run(ctx())

        assert (primera.detail["lotes"], primera.detail["items"], primera.detail["hechos"]) == (1, 50, 50)
        assert len(_pendientes(db)) == 10
        assert piloto["cliente"].lecturas == []

        segunda = handler.run(ctx())

        assert (segunda.detail["items"], segunda.detail["hechos"]) == (10, 10)
        assert _pendientes(db) == {}

    def test_a_re_run_with_nothing_due_does_nothing(self, db, piloto, monkeypatch) -> None:
        cliente = _con_cliente(monkeypatch, piloto["cliente"])
        _correr(db)
        llamadas, lecturas, sombras = len(cliente.llamadas), len(cliente.lecturas), len(_log(db, "sombra"))

        result = handler.run(ctx())

        assert result.detail["items"] == 0
        assert (len(cliente.llamadas), len(cliente.lecturas), len(_log(db, "sombra"))) == (llamadas, lecturas, sombras)

    def test_a_stop_between_tn_batches_releases_the_item_unchanged(self, db, piloto, monkeypatch) -> None:
        _muchas(db, 60)
        parar = {"ya": False}
        _con_cliente(monkeypatch, FakeClient([OK], al_llamar=lambda: parar.update(ya=True)))

        result = _correr(db, items=(10,), parar=lambda: parar["ya"])

        assert result.detail["empujados"] == 50 and result.detail["detenido"] == "deadline"
        fila = _pendientes(db)[10]
        assert fila.intentos == 0 and fila.ultimo_error is None
        assert _utc(fila.proximo_intento_at) <= datetime.now(UTC)
        assert result.detail["liberados"] == 1


class TestFlagApagado:
    def test_writes_shadow_rows_only_and_never_writes_to_tn(self, db, piloto) -> None:
        antes = _campos(db, 12)

        result = _correr(db)

        assert result.success is True
        assert result.detail == {
            "habilitado": False,
            "lotes": 1,
            "items": 2,
            "hechos": 2,
            "reintentos": 0,
            "liberados": 0,
            "candidatos": 2,
            "cambios": 2,
            "sombra_nuevas": 2,
            "externos": 0,
            "empujados": 0,
            "fallidos": 0,
        }
        assert _log(db, "sombra") == [
            (12, "precio", "1200.00", "1100.00", None, None),
            (12, "stock", "4", "3", None, None),
        ]
        assert _log(db, "real") == [] and _empujes(db) == []
        assert _campos(db, 12) == antes
        assert piloto["cliente"].llamadas == []
        assert piloto["cliente"].lecturas == [(1, 12), (2, 22)]  # TN's live stock, to notice changes made without us
        assert _pendientes(db) == {}

    def test_the_same_values_do_not_spam_and_a_new_change_logs_again(self, db, piloto) -> None:
        _correr(db)
        segunda = _correr(db)
        db.query(ProductoPricing).filter(ProductoPricing.item_id == 10).update(
            {"precio_web_transferencia": Decimal("1100")}
        )
        db.flush()
        tercera = _correr(db)

        assert segunda.detail["sombra_nuevas"] == 0
        assert tercera.detail["sombra_nuevas"] == 1
        assert [fila[:4] for fila in _log(db, "sombra")][-1] == (12, "precio", "1200.00", "1210.00")

    def test_our_stock_is_productos_erp_stock_and_null_is_unknown(self, db, piloto) -> None:
        db.query(ProductoERP).filter(ProductoERP.item_id == 10).update({"stock": None})
        db.flush()

        _correr(db)

        assert [fila[:2] for fila in _log(db, "sombra")] == [(12, "precio")]

    def test_a_negative_productos_erp_stock_is_0(self, db, piloto) -> None:
        db.query(ProductoERP).filter(ProductoERP.item_id == 10).update({"stock": -4})
        db.flush()

        _correr(db)

        assert [fila[:4] for fila in _log(db, "sombra")][-1] == (12, "stock", "4", "0")

    def test_items_without_pilot_rows_are_done_without_reading_tn(self, db, piloto) -> None:
        db.query(TnVinculoVariante).update({"en_piloto": False})
        db.flush()

        result = _correr(db)

        assert result.detail["candidatos"] == 0 and piloto["cliente"].lecturas == []
        assert result.detail["hechos"] == 2 and _pendientes(db) == {}


class TestFlagPrendido:
    def test_pushes_only_the_pilot_rows_logs_updates_the_baseline_and_audits(self, db, piloto, monkeypatch) -> None:
        cliente = _con_cliente(monkeypatch, FakeClient([OK]))

        result = _correr(db)

        # item 10 also has variant 13 (Dudas) and 14 (outside the pilot) with the same change: never pushed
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
        assert _campos(db, 13)["precio"] == ("1200.00", "1000.00", None, False)
        assert _campos(db, 14)["precio"] == ("1200.00", "1000.00", None, False)
        (auditoria,) = _empujes(db)
        assert (auditoria.entidad_tipo, auditoria.entidad_id, auditoria.item_id) == ("tn_vinculo", 12, 10)
        assert auditoria.valores_anteriores == {"precio": "1200.00", "stock": "4"}
        assert auditoria.valores_nuevos == {"precio": "1100.00", "stock": "3"}
        assert auditoria.comentario == "status 200"
        assert auditoria.usuario.username == "sistema"
        assert _pendientes(db) == {}

        siguiente = _correr(db)

        assert siguiente.detail["cambios"] == 0 and len(cliente.llamadas) == 1

    @pytest.mark.parametrize(
        ("respuesta", "ok"),
        [
            ({"ok": False, "status_code": 502, "ambiguous": True, "body": None}, None),
            ({"ok": False, "status_code": None, "ambiguous": True, "body": None}, None),
            ({"ok": False, "status_code": 422, "ambiguous": False, "body": {"error": "x"}}, False),
        ],
    )
    def test_a_failed_or_ambiguous_push_keeps_the_baseline_and_the_row(
        self, db, piloto, monkeypatch, respuesta, ok
    ) -> None:
        cliente = _con_cliente(monkeypatch, FakeClient([respuesta]))
        antes = _campos(db, 12)

        result = _correr(db)

        assert len(cliente.llamadas) == 1
        assert [(f[1], f[4], f[5]) for f in _log(db, "real")] == [
            ("precio", ok, respuesta["status_code"]),
            ("stock", ok, respuesta["status_code"]),
        ]
        assert _campos(db, 12) == antes
        assert _empujes(db) == []
        assert (result.detail["empujados"], result.detail["fallidos"]) == (0, 2)
        assert list(_pendientes(db)) == [10] and _pendientes(db)[10].intentos == 1

    def test_more_than_50_variants_go_in_batches_of_50(self, db, piloto, monkeypatch) -> None:
        ids = _muchas(db, 60)
        cliente = _con_cliente(monkeypatch, FakeClient([OK]))

        result = _correr(db, items=(10,))

        enviadas = [[v["id"] for p in llamada for v in p["variants"]] for llamada in cliente.llamadas]
        assert [len(v) for v in enviadas] == [50, 10]
        assert sorted(enviadas[0] + enviadas[1]) == ids
        assert all(v == {"id": v["id"], "price": "1100.00"} for p in cliente.llamadas[0] for v in p["variants"])
        assert result.detail["empujados"] == 60 and _pendientes(db) == {}

    def test_a_tn_batch_reads_its_baselines_once_whatever_its_size(self, db, piloto, query_counter) -> None:
        lecturas = []
        for variantes in ([12], _muchas(db, 40)):
            cambios = [empuje.Cambio(v, 1, 10, "precio", "1200.00", Decimal("1100.00")) for v in variantes]
            with query_counter() as counter:
                resultado = empuje.empujar(db, cambios, cliente=FakeClient([OK]))
            assert resultado.empujados == len(variantes)
            lecturas.append(counter.matching("tn_sync_campos"))

        assert lecturas == [1, 1]
        assert _campos(db, 1039)["precio"] == ("1100.00", "1100.00", "1100.00", True)

    def test_a_429_backs_off_and_then_goes_through(self, db, piloto, monkeypatch) -> None:
        cliente = _con_cliente(monkeypatch, FakeClient([TnRateLimited(3), OK]))

        result = _correr(db)

        assert len(cliente.llamadas) == 2 and piloto["esperas"] == [3]
        assert result.detail["empujados"] == 2 and _pendientes(db) == {}

    def test_exhausted_429_retries_stop_the_run_cleanly_and_the_rows_stay(self, db, piloto, monkeypatch) -> None:
        _muchas(db, 60)
        cliente = _con_cliente(monkeypatch, FakeClient([TnRateLimited(None)]))
        monkeypatch.setattr(empuje, "LOTE_ITEMS", 1)  # item 10 alone first: item 20 is not taken after the 429

        result = _correr(db)

        assert len(cliente.llamadas) == 5  # the first TN batch only: 1 try + 4 retries, as tn_publish_core.batch
        assert piloto["esperas"] == [1.0, 2.0, 4.0, 8.0]
        assert result.success is True and result.detail["detenido"] == "429"
        reales = _log(db, "real")
        assert len(reales) == 50 and {(f[4], f[5]) for f in reales} == {(False, 429)}
        assert _empujes(db) == []
        pendientes = _pendientes(db)
        assert sorted(pendientes) == [10, 20]
        assert pendientes[10].intentos == 1 and "429" in pendientes[10].ultimo_error
        assert pendientes[20].intentos == 0 and pendientes[20].ultimo_error is None
        assert (2, 22) not in cliente.lecturas  # item 20 was never evaluated

    def test_near_the_deadline_nothing_starts(self, db, piloto, monkeypatch) -> None:
        cliente = _con_cliente(monkeypatch, FakeClient([OK]))

        result = _correr(db, segundos=1)

        assert result.detail == {"skipped": "deadline"} and cliente.llamadas == []
        assert _log(db, "sombra") == []
        assert sorted(_pendientes(db)) == [10, 20]


class TestCambiosExternos:
    """TN's value changed without us (GBP's own push or a hand edit in TN): logged once as 'externo', the baseline's
    valor_tn follows it, our base stays, and nothing is pushed until OUR value changes (L11)."""

    def test_a_mirror_price_change_is_logged_once_followed_and_not_fought(self, db, piloto, monkeypatch) -> None:
        _sin_cambios_nuestros(db)
        _espejo(db, 12, 1, "1300.00", "900.00")
        cliente = _con_cliente(monkeypatch, piloto["cliente"])

        primera = _correr(db)
        segunda = _correr(db)

        assert _log(db, "externo") == [(12, "precio", "1200.00", "1300.00", None, None)]
        assert (primera.detail["externos"], segunda.detail["externos"]) == (1, 0)
        assert _campos(db, 12)["precio"] == ("1300.00", "1100.00", None, False)
        assert cliente.llamadas == [] and _log(db, "sombra") == [] and _log(db, "real") == []

        db.query(ProductoPricing).filter(ProductoPricing.item_id == 10).update(
            {"precio_web_transferencia": Decimal("1100")}
        )
        db.flush()
        tercera = _correr(db)

        assert cliente.llamadas == [[{"id": 1, "variants": [{"id": 12, "price": "1210.00"}]}]]
        assert _log(db, "real") == [(12, "precio", "1300.00", "1210.00", True, 200)]
        assert tercera.detail["externos"] == 0 and len(_log(db, "externo")) == 1

    def test_with_the_flag_off_an_external_promo_change_is_still_logged_and_never_pushed(self, db, piloto) -> None:
        _sin_cambios_nuestros(db)
        _espejo(db, 12, 1, "1200.00", "850.00")

        result = _correr(db)

        assert _log(db, "externo") == [(12, "precio_promocional", "900.00", "850.00", None, None)]
        assert _campos(db, 12)["precio_promocional"] == ("850.00", None, None, False)
        assert result.detail["externos"] == 1 and _log(db, "sombra") == []
        assert piloto["cliente"].llamadas == []

    @pytest.mark.parametrize(("stock_tn", "texto_tn"), [(9, "9"), (None, None)])  # None: TN's "infinite"
    def test_a_live_tn_stock_change_is_logged_once_and_only_our_change_pushes(
        self, db, piloto, monkeypatch, stock_tn, texto_tn
    ) -> None:
        _sin_cambios_nuestros(db)
        cliente = _con_cliente(monkeypatch, piloto["cliente"])
        cliente.variantes[12] = {"id": 12, "stock": stock_tn}

        _correr(db)
        _correr(db)

        assert _log(db, "externo") == [(12, "stock", "4", texto_tn, None, None)]
        assert _campos(db, 12)["stock"] == (texto_tn, "3", None, False)
        assert cliente.llamadas == []

        db.query(ProductoERP).filter(ProductoERP.item_id == 10).update({"stock": 2})
        db.flush()
        _correr(db)

        assert cliente.llamadas == [[{"id": 1, "variants": [{"id": 12, "inventory_levels": [{"stock": 2}]}]}]]
        assert _log(db, "real") == [(12, "stock", texto_tn, "2", True, 200)]
        assert len(_log(db, "externo")) == 1

    def test_our_own_push_is_not_taken_for_an_external_change(self, db, piloto, monkeypatch) -> None:
        db.query(TnSyncCampo).filter(TnSyncCampo.tn_variant_id == 12).update({"base_el": HACE_UNA_HORA})
        db.flush()
        _con_cliente(monkeypatch, piloto["cliente"])
        _correr(db)  # pushes 1100.00 and stock 3; TN live now shows 3
        _espejo(db, 12, 1, "1200.00", "900.00")  # the mirror has not synced since our push

        siguiente = _correr(db)

        assert siguiente.detail["externos"] == 0 and _log(db, "externo") == []
        assert _campos(db, 12)["precio"][:2] == ("1100.00", "1100.00")

    def test_tn_showing_the_value_we_last_pushed_is_not_external(self, db, piloto) -> None:
        _sin_cambios_nuestros(db)
        db.query(TnSyncCampo).filter(TnSyncCampo.tn_variant_id == 12, TnSyncCampo.campo == "stock").update(
            {"valor_tn": "9", "empujado_valor": "3", "empujado_el": HACE_UNA_HORA}
        )
        db.flush()
        piloto["cliente"].variantes[12] = {"id": 12, "stock": 3}

        _correr(db)

        assert _log(db, "externo") == []
        assert _campos(db, 12)["stock"][0] == "3"

    def test_a_mirror_older_than_a_fresh_baseline_is_not_compared(self, db, piloto) -> None:
        _sin_cambios_nuestros(db)
        db.query(TnSyncCampo).filter(TnSyncCampo.tn_variant_id == 12).update({"base_el": datetime.now(UTC)})
        db.flush()
        _espejo(db, 12, 1, "1300.00", "900.00")  # may predate the live read the baseline was set from

        _correr(db)

        assert _log(db, "externo") == []

    @pytest.mark.parametrize(
        "respuesta", [TnProductLookupError("timeout"), None, {"id": 12}], ids=["error", "404", "sin_stock"]
    )
    def test_a_failed_tn_read_means_unknown_no_detection_and_no_crash(self, db, piloto, respuesta) -> None:
        _sin_cambios_nuestros(db)
        piloto["cliente"].variantes[12] = respuesta
        piloto["cliente"].variantes[22] = {"id": 22, "stock": 7}

        result = _correr(db)

        assert result.success is True
        assert _log(db, "externo") == [(22, "stock", "1", "7", None, None)]
        assert _campos(db, 12)["stock"][:2] == ("4", "3")
        assert _pendientes(db) == {}

    def test_a_429_on_the_reads_stops_them_the_run_pushes_nothing_and_the_rows_stay(
        self, db, piloto, monkeypatch
    ) -> None:
        cliente = _con_cliente(monkeypatch, piloto["cliente"])
        cliente.variantes[12] = TnRateLimited(3)

        result = _correr(db)

        assert cliente.lecturas == [(1, 12)]  # 22 is not read after TN asked to wait
        assert result.success is True and result.detail["detenido"] == "429"
        assert cliente.llamadas == [] and _log(db, "real") == []
        assert len(_log(db, "sombra")) == 2 and _log(db, "externo") == []
        pendientes = _pendientes(db)
        assert sorted(pendientes) == [10, 20]
        assert all(fila.intentos == 1 and "429" in fila.ultimo_error for fila in pendientes.values())


RECHAZO = {"ok": False, "status_code": 422, "ambiguous": False, "body": {"error": "x"}}


def _a_un_intento_del_tope(db) -> None:
    encolar_tn(db, [10], "prueba")
    db.query(TnPushPendiente).update({"intentos": empuje.MAX_INTENTOS - 1})
    db.flush()


class TestTopeDeReintentos:
    """Verify #2751 (c): after `MAX_INTENTOS` failures in a row the row is 'error', shown in the window, and only a
    person re-opens it."""

    def test_the_tenth_failure_marks_the_row_error_and_the_drain_stops_taking_it(self, db, piloto, monkeypatch) -> None:
        cliente = _con_cliente(monkeypatch, FakeClient([RECHAZO]))
        _a_un_intento_del_tope(db)

        result = handler.run(ctx())

        fila = _pendientes(db)[10]
        assert empuje.MAX_INTENTOS == 10
        assert (fila.estado, fila.intentos) == (PUSH_ERROR, 10)
        assert "422" in fila.ultimo_error
        assert result.detail["errores"] == 1
        enviados = len(cliente.llamadas)

        db.query(TnPushPendiente).update({"proximo_intento_at": datetime.now(UTC) - timedelta(hours=1)})
        db.flush()
        result = handler.run(ctx())

        assert len(cliente.llamadas) == enviados
        assert result.detail["items"] == 0
        assert _pendientes(db)[10].estado == PUSH_ERROR

    def test_a_failure_before_the_cap_still_backs_off(self, db, piloto, monkeypatch) -> None:
        _con_cliente(monkeypatch, FakeClient([RECHAZO]))
        encolar_tn(db, [10], "prueba")
        db.query(TnPushPendiente).update({"intentos": empuje.MAX_INTENTOS - 2})
        db.flush()

        handler.run(ctx())

        fila = _pendientes(db)[10]
        assert (fila.estado, fila.intentos) == (PUSH_PENDIENTE, empuje.MAX_INTENTOS - 1)

    @pytest.mark.parametrize("motivo", [MOTIVO_REVISION, MOTIVO_STOCK])
    def test_no_enqueue_resets_a_capped_row(self, db, piloto, monkeypatch, motivo) -> None:
        _con_cliente(monkeypatch, FakeClient([RECHAZO]))
        _a_un_intento_del_tope(db)
        handler.run(ctx())
        antes = _pendientes(db)[10]
        token, error = antes.token, antes.ultimo_error

        encolar_tn(db, None if motivo == MOTIVO_REVISION else [10], motivo)
        db.flush()

        fila = _pendientes(db)[10]
        assert (fila.estado, fila.intentos, fila.token, fila.ultimo_error) == (PUSH_ERROR, 10, token, error)

    def test_the_window_shows_the_capped_error_on_the_items_variants(self, db, piloto, monkeypatch) -> None:
        _con_cliente(monkeypatch, FakeClient([RECHAZO]))
        _a_un_intento_del_tope(db)
        handler.run(ctx())

        filas = {f["tn_variant_id"]: f for f in consultas.describir(db, db.query(TnVinculoVariante).all())}

        assert filas[12]["envio_error"]["intentos"] == 10
        assert "422" in filas[12]["envio_error"]["error"]
        assert filas[22]["envio_error"] is None

    def test_a_pending_row_is_not_an_error_in_the_window(self, db, piloto) -> None:
        encolar_tn(db, [10], "prueba")
        db.flush()

        assert all(f["envio_error"] is None for f in consultas.describir(db, db.query(TnVinculoVariante).all()))

    def test_empujar_ahora_re_opens_the_capped_row(self, db, piloto, monkeypatch) -> None:
        _con_cliente(monkeypatch, FakeClient([RECHAZO]))
        _a_un_intento_del_tope(db)
        handler.run(ctx())
        token = _pendientes(db)[10].token
        sistema = db.query(Usuario).filter_by(username="sistema").one()

        empuje.empujar_ahora(db, 12, motivo="reintento manual", usuario_id=sistema.id, cliente=FakeClient([OK]))
        db.flush()

        fila = _pendientes(db)[10]
        assert (fila.estado, fila.intentos, fila.ultimo_error) == (PUSH_PENDIENTE, 0, None)
        assert fila.token != token


class TestEmpujarAhoraFlag:
    """Verify #2751 (b): the service itself refuses while the flag is off, whoever calls it."""

    def test_with_the_flag_off_nothing_is_sent_or_written(self, db, piloto) -> None:
        cliente = FakeClient([OK])
        sistema = db.query(Usuario).filter_by(username="sistema").one()

        with pytest.raises(CorreccionError) as error:
            empuje.empujar_ahora(db, 12, motivo="prueba", usuario_id=sistema.id, cliente=cliente)

        assert error.value.status == 409
        assert error.value.mensaje == "El envío a Tienda Nube está apagado."
        assert cliente.llamadas == []
        assert _log(db, "real") == []

    def test_with_the_flag_on_it_pushes(self, db, piloto, monkeypatch) -> None:
        monkeypatch.setattr(settings, "TN_PUSH_PILOTO_HABILITADO", True)
        cliente = FakeClient([OK])
        sistema = db.query(Usuario).filter_by(username="sistema").one()

        empuje.empujar_ahora(db, 12, motivo="prueba", usuario_id=sistema.id, cliente=cliente)

        assert len(cliente.llamadas) == 1
