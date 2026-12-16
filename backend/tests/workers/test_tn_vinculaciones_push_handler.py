"""`tienda_nube.vinculaciones_push` (tn-vinculaciones T3: S6, S7): every 15 minutes, the pilot rows of "Fallan en
GBP" whose price or stock changed on our side. Shadow rows always; real pushes only with `TN_PUSH_PILOTO_HABILITADO`.
Our values come from Pricing only (L11): GBP's report 78 is never read (it raises here). TN changes made without us
(GBP or by hand) are logged as 'externo' and followed, never fought. TN is faked: nothing leaves the test.

Catalog: variant 12 (item 10) and 22 (item 20) are pilot rows in falla_gbp; 13 is a pilot row in Dudas and 14 a
falla_gbp row outside the pilot (never pushed). Our price for item 10 is 1100.00 (base 1000.00) and its stock
(`productos_erp.stock`) 3 (base 5), so variant 12 has two changes; variant 22 has none. TN live shows the baseline's
stock (12: 4, 22: 1); the TN mirror has no rows unless a test adds them.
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
from app.models.tn_vinculaciones import TnPushLog, TnSyncCampo, TnVinculoVariante
from app.models.usuario import AuthProvider, RolUsuario, Usuario
from app.services import tn_reconciliation_service
from app.services.tienda_nube_product_client import TnProductLookupError, TnRateLimited
from app.services.tn_vinculaciones import empuje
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
    def test_writes_shadow_rows_only_and_never_writes_to_tn(self, db, piloto) -> None:
        antes = _campos(db, 12)

        result = handler.run(ctx())

        assert result.success is True
        assert result.detail == {
            "habilitado": False,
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

    def test_our_stock_is_productos_erp_stock_and_null_is_unknown(self, db, piloto) -> None:
        db.query(ProductoERP).filter(ProductoERP.item_id == 10).update({"stock": None})
        db.flush()

        handler.run(ctx())

        assert [fila[:2] for fila in _log(db, "sombra")] == [(12, "precio")]

    def test_a_negative_productos_erp_stock_is_0(self, db, piloto) -> None:
        db.query(ProductoERP).filter(ProductoERP.item_id == 10).update({"stock": -4})
        db.flush()

        handler.run(ctx())

        assert [fila[:4] for fila in _log(db, "sombra")][-1] == (12, "stock", "4", "0")

    def test_without_pilot_rows_tn_is_not_read(self, db, piloto) -> None:
        db.query(TnVinculoVariante).update({"en_piloto": False})
        db.flush()

        result = handler.run(ctx())

        assert result.detail["candidatos"] == 0 and piloto["cliente"].lecturas == []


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


class TestCambiosExternos:
    """TN's value changed without us (GBP's own push or a hand edit in TN): logged once as 'externo', the baseline's
    valor_tn follows it, our base stays, and nothing is pushed until OUR value changes (L11)."""

    def test_a_mirror_price_change_is_logged_once_followed_and_not_fought(self, db, piloto, monkeypatch) -> None:
        _sin_cambios_nuestros(db)
        _espejo(db, 12, 1, "1300.00", "900.00")
        cliente = _con_cliente(monkeypatch, piloto["cliente"])

        primera = handler.run(ctx())
        segunda = handler.run(ctx())

        assert _log(db, "externo") == [(12, "precio", "1200.00", "1300.00", None, None)]
        assert (primera.detail["externos"], segunda.detail["externos"]) == (1, 0)
        assert _campos(db, 12)["precio"] == ("1300.00", "1100.00", None, False)
        assert cliente.llamadas == [] and _log(db, "sombra") == [] and _log(db, "real") == []

        db.query(ProductoPricing).filter(ProductoPricing.item_id == 10).update(
            {"precio_web_transferencia": Decimal("1100")}
        )
        db.flush()
        tercera = handler.run(ctx())

        assert cliente.llamadas == [[{"id": 1, "variants": [{"id": 12, "price": "1210.00"}]}]]
        assert _log(db, "real") == [(12, "precio", "1300.00", "1210.00", True, 200)]
        assert tercera.detail["externos"] == 0 and len(_log(db, "externo")) == 1

    def test_with_the_flag_off_an_external_promo_change_is_still_logged_and_never_pushed(self, db, piloto) -> None:
        _sin_cambios_nuestros(db)
        _espejo(db, 12, 1, "1200.00", "850.00")

        result = handler.run(ctx())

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

        handler.run(ctx())
        handler.run(ctx())

        assert _log(db, "externo") == [(12, "stock", "4", texto_tn, None, None)]
        assert _campos(db, 12)["stock"] == (texto_tn, "3", None, False)
        assert cliente.llamadas == []

        db.query(ProductoERP).filter(ProductoERP.item_id == 10).update({"stock": 2})
        db.flush()
        handler.run(ctx())

        assert cliente.llamadas == [[{"id": 1, "variants": [{"id": 12, "inventory_levels": [{"stock": 2}]}]}]]
        assert _log(db, "real") == [(12, "stock", texto_tn, "2", True, 200)]
        assert len(_log(db, "externo")) == 1

    def test_our_own_push_is_not_taken_for_an_external_change(self, db, piloto, monkeypatch) -> None:
        db.query(TnSyncCampo).filter(TnSyncCampo.tn_variant_id == 12).update({"base_el": HACE_UNA_HORA})
        db.flush()
        _con_cliente(monkeypatch, piloto["cliente"])
        handler.run(ctx())  # pushes 1100.00 and stock 3; TN live now shows 3
        _espejo(db, 12, 1, "1200.00", "900.00")  # the mirror has not synced since our push

        siguiente = handler.run(ctx())

        assert siguiente.detail["externos"] == 0 and _log(db, "externo") == []
        assert _campos(db, 12)["precio"][:2] == ("1100.00", "1100.00")

    def test_tn_showing_the_value_we_last_pushed_is_not_external(self, db, piloto) -> None:
        _sin_cambios_nuestros(db)
        db.query(TnSyncCampo).filter(TnSyncCampo.tn_variant_id == 12, TnSyncCampo.campo == "stock").update(
            {"valor_tn": "9", "empujado_valor": "3", "empujado_el": HACE_UNA_HORA}
        )
        db.flush()
        piloto["cliente"].variantes[12] = {"id": 12, "stock": 3}

        handler.run(ctx())

        assert _log(db, "externo") == []
        assert _campos(db, 12)["stock"][0] == "3"

    def test_a_mirror_older_than_a_fresh_baseline_is_not_compared(self, db, piloto) -> None:
        _sin_cambios_nuestros(db)
        db.query(TnSyncCampo).filter(TnSyncCampo.tn_variant_id == 12).update({"base_el": datetime.now(UTC)})
        db.flush()
        _espejo(db, 12, 1, "1300.00", "900.00")  # may predate the live read the baseline was set from

        handler.run(ctx())

        assert _log(db, "externo") == []

    @pytest.mark.parametrize(
        "respuesta", [TnProductLookupError("timeout"), None, {"id": 12}], ids=["error", "404", "sin_stock"]
    )
    def test_a_failed_tn_read_means_unknown_no_detection_and_no_crash(self, db, piloto, respuesta) -> None:
        _sin_cambios_nuestros(db)
        piloto["cliente"].variantes[12] = respuesta
        piloto["cliente"].variantes[22] = {"id": 22, "stock": 7}

        result = handler.run(ctx())

        assert result.success is True
        assert _log(db, "externo") == [(22, "stock", "1", "7", None, None)]
        assert _campos(db, 12)["stock"][:2] == ("4", "3")

    def test_a_429_on_the_reads_stops_them_and_the_run_pushes_nothing(self, db, piloto, monkeypatch) -> None:
        cliente = _con_cliente(monkeypatch, piloto["cliente"])
        cliente.variantes[12] = TnRateLimited(3)

        result = handler.run(ctx())

        assert cliente.lecturas == [(1, 12)]  # 22 is not read after TN asked to wait
        assert result.success is True and result.detail["detenido"] == "429"
        assert cliente.llamadas == [] and _log(db, "real") == []
        assert len(_log(db, "sombra")) == 2 and _log(db, "externo") == []
