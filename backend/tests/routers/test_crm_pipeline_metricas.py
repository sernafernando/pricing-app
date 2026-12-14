"""CRM D4b PR 6 (handoffs/crm-d4-plan.md §3.3, §4 row 6, §8b): close rate and funnel per seller and creation month,
from the opportunities' current stage result. Invented data."""

# ruff: noqa: F811 -- the opportunity fixtures are imported and requested by name

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.models.crm_oportunidades import CrmOportunidad
from tests.routers.test_crm_oportunidades import _usuario, etapas, jefe, vendedor  # noqa: F401 -- fixtures

METRICAS = "/api/crm/pipeline/metricas"


def _op(db, usuario_id: int, etapa_id: int, creada: datetime, monto: int = 1000, probabilidad: int = 50) -> None:
    db.add(
        CrmOportunidad(
            usuario_id=usuario_id,
            empresa="Estudio Demo",
            segmento="CORPO",
            monto_estimado=Decimal(monto),
            probabilidad=probabilidad,
            etapa_id=etapa_id,
            creado_at=creada,
        )
    )
    db.flush()


NOV = datetime(2026, 11, 10, 15, tzinfo=timezone.utc)
DIC = datetime(2026, 12, 3, 15, tzinfo=timezone.utc)


def _leer(client, headers, desde="2026-11", hasta="2026-12", **extra):
    r = client.get(METRICAS, params={"desde": desde, "hasta": hasta, **extra}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _fila(data, usuario_id, mes):
    (fila,) = [f for f in data["filas"] if f["usuario_id"] == usuario_id and f["mes"] == mes]
    return fila


class TestMetricas:
    def test_close_rate_amounts_and_funnel_per_seller_and_month(
        self, client, db, auth_headers, active_user, vendedor, etapas
    ):
        yo = active_user.id
        _op(db, yo, etapas["cotizado"], NOV, monto=1000, probabilidad=25)
        _op(db, yo, etapas["negociacion"], NOV, monto=2000, probabilidad=50)
        _op(db, yo, etapas["ganado"], NOV, monto=3000, probabilidad=100)
        _op(db, yo, etapas["ganado"], NOV, monto=500, probabilidad=100)
        _op(db, yo, etapas["perdido"], NOV, monto=4000, probabilidad=0)
        _op(db, yo, etapas["cotizado"], DIC, monto=700, probabilidad=25)
        db.commit()

        data = _leer(client, auth_headers)
        nov = _fila(data, yo, "2026-11")
        assert (nov["total"], nov["abiertas"], nov["ganadas"], nov["perdidas"]) == (5, 2, 2, 1)
        assert nov["tasa_cierre"] == pytest.approx(2 / 3)
        assert (Decimal(nov["monto_total"]), Decimal(nov["monto_ganado"])) == (Decimal(10500), Decimal(3500))
        assert Decimal(nov["monto_ponderado_abierto"]) == Decimal(250 + 1000)  # 1000×25 % + 2000×50 %
        assert [(e["etapa_id"], e["cantidad"], Decimal(e["monto"])) for e in nov["por_etapa"]] == [
            (etapas["cotizado"], 1, Decimal(1000)),
            (etapas["negociacion"], 1, Decimal(2000)),
            (etapas["ganado"], 2, Decimal(3500)),
            (etapas["perdido"], 1, Decimal(4000)),
        ]
        dic = _fila(data, yo, "2026-12")
        assert (dic["total"], dic["tasa_cierre"]) == (1, None)  # nothing closed yet: no rate, not 0
        assert [e["nombre"] for e in data["etapas"]][:4] == ["Cotizado", "Negociación", "Ganado", "Perdido"]

    def test_the_month_is_buenos_aires_creation_month(self, client, db, auth_headers, active_user, vendedor, etapas):
        # 2026-12-01 02:00 UTC is still 30 November in Buenos Aires.
        _op(db, active_user.id, etapas["ganado"], datetime(2026, 12, 1, 2, tzinfo=timezone.utc))
        db.commit()
        data = _leer(client, auth_headers)
        assert [f["mes"] for f in data["filas"]] == ["2026-11"]

    def test_a_month_outside_the_range_is_left_out(self, client, db, auth_headers, active_user, vendedor, etapas):
        _op(db, active_user.id, etapas["ganado"], datetime(2026, 10, 31, 12, tzinfo=timezone.utc))
        _op(db, active_user.id, etapas["ganado"], DIC)
        db.commit()
        assert [f["mes"] for f in _leer(client, auth_headers)["filas"]] == ["2026-12"]


class TestAlcance:
    def test_a_seller_sees_only_their_own(self, client, db, auth_headers, active_user, rol_ventas, vendedor, etapas):
        otro = _usuario(db, rol_ventas, "Otro")
        _op(db, active_user.id, etapas["ganado"], NOV)
        _op(db, otro.id, etapas["perdido"], NOV)
        db.commit()
        data = _leer(client, auth_headers)
        assert {f["usuario_id"] for f in data["filas"]} == {active_user.id}
        r = client.get(
            METRICAS, params={"desde": "2026-11", "hasta": "2026-12", "usuario_id": otro.id}, headers=auth_headers
        )
        assert r.status_code == 403

    def test_the_team_sees_everyone_and_a_monthly_total(self, client, db, admin_auth_headers, rol_ventas, jefe, etapas):
        ana, beto = _usuario(db, rol_ventas, "Ana"), _usuario(db, rol_ventas, "Beto")
        _op(db, ana.id, etapas["ganado"], NOV, monto=100)
        _op(db, beto.id, etapas["perdido"], NOV, monto=300)
        _op(db, beto.id, etapas["ganado"], NOV, monto=200)
        db.commit()
        data = _leer(client, admin_auth_headers)
        assert (_fila(data, ana.id, "2026-11")["vendedor"], _fila(data, beto.id, "2026-11")["tasa_cierre"]) == (
            "Ana",
            0.5,
        )
        (total,) = [t for t in data["totales"] if t["mes"] == "2026-11"]
        assert (total["total"], total["ganadas"], total["perdidas"]) == (3, 2, 1)
        assert total["tasa_cierre"] == pytest.approx(2 / 3)
        assert Decimal(total["monto_total"]) == Decimal(600)
        solo_ana = _leer(client, admin_auth_headers, usuario_id=ana.id)
        assert {f["usuario_id"] for f in solo_ana["filas"]} == {ana.id}

    def test_queries_do_not_grow_with_sellers(
        self, client, db, admin_auth_headers, rol_ventas, jefe, etapas, query_counter
    ):
        def leer() -> int:
            with query_counter() as counter:
                _leer(client, admin_auth_headers)
            return counter.matching("crm_oportunidades")

        _op(db, _usuario(db, rol_ventas, "Uno").id, etapas["ganado"], NOV)
        db.commit()
        antes = leer()
        for i in range(4):
            _op(db, _usuario(db, rol_ventas, f"Vendedor{i}").id, etapas["perdido"], DIC)
        db.commit()
        assert leer() == antes


@pytest.mark.parametrize(
    "params",
    [
        {"desde": "2026-13", "hasta": "2026-12"},
        {"desde": "2026-12", "hasta": "2026-11"},  # starts after it ends
        {"desde": "2025-11", "hasta": "2026-11"},  # 13 months
    ],
)
def test_a_bad_range_is_422(client, auth_headers, vendedor, params):
    assert client.get(METRICAS, params=params, headers=auth_headers).status_code == 422
