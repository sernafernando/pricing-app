"""`/api/nubimetrics/categorias` (handoffs/nubimetrics-plan.md PR5, owner L3 (c)): the category search and a category's
ranking, for users with `nubimetrics.ver`, through the same cache, budget and switch as `/mercado`. Forecast and size
are not offered: Nubimetrics refuses them to the company's account (B2C).

The server is mocked at the HTTP layer with what it answered on 09/12 (tests/fixtures/nubimetrics, captured):
`meli_market_rankings` for Routers (MLA1648-MLA1700-MLA430901), November 2026, catalog by units, trimmed to 5 of its
30 rows (positions 1, 2, 6, 11 and 30; `total` is still the server's 30).
"""

from __future__ import annotations

import json
from datetime import date, datetime, timezone

import httpx
import pytest

from app.core.config import settings
from app.models.configuracion import Configuracion
from app.routers.nubimetrics import FALLA
from app.services import nubimetrics_mercado
from app.services import nubimetrics_cliente as nc
from tests._nubimetrics_servidor import FIXTURES, Servidor, _sse_de

ROUTERS = "MLA1648-MLA1700-MLA430901"
RANKING = f"/api/nubimetrics/categorias/{ROUTERS}/ranking"
NOVIEMBRE = {"mes": "2026-11"}


def _ranking(**cambios) -> str:
    datos = json.loads((FIXTURES / "ranking_routers_2026_11.json").read_text())
    datos.update(cambios)
    return _sse_de({"jsonrpc": "2.0", "id": 2, "result": {"content": [], "structuredContent": datos}})


def _rechazo(texto: str) -> str:
    return _sse_de(
        {"jsonrpc": "2.0", "id": 2, "result": {"content": [{"type": "text", "text": texto}], "isError": True}}
    )


@pytest.fixture(autouse=True)
def _sin_esperas(monkeypatch):
    monkeypatch.setattr(nc, "_dormir", lambda _s: None)
    nc.reiniciar_estado()


def _con(monkeypatch, *respuestas: str) -> Servidor:
    s = Servidor(*respuestas)
    monkeypatch.setattr(settings, "NUBIMETRICS_API_KEY", "test-key")
    monkeypatch.setattr(nc, "TRANSPORTE", httpx.MockTransport(s))
    return s


def _argumentos(servidor: Servidor) -> list[dict]:
    llamadas = [json.loads(p.content) for p in servidor.pedidos]
    return [c["params"] for c in llamadas if c["method"] == "tools/call"]


@pytest.fixture()
def ver(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "nubimetrics.ver")


def test_ranking_needs_nubimetrics_ver(client, auth_headers, monkeypatch):
    servidor = _con(monkeypatch, _ranking())
    assert client.get(RANKING, headers=auth_headers, params=NOVIEMBRE).status_code == 403
    assert servidor.pedidos == []


def test_ranking_rows_with_growth_as_fractions_and_the_position_trend(client, auth_headers, monkeypatch, ver):
    servidor = _con(monkeypatch, _ranking())
    r = client.get(RANKING, headers=auth_headers, params=NOVIEMBRE)
    assert r.status_code == 200, r.text
    datos = r.json()

    assert _argumentos(servidor) == [
        {
            "name": "meli_market_rankings",
            "arguments": {
                "inp": {
                    "category_id": ROUTERS,
                    "date": "2026-11-01",
                    "topic": "catalog",
                    "ranking_type": "si",
                    "limit": 100,
                }
            },
        }
    ]
    assert (datos["mes"], datos["mes_pedido"], datos["tema"], datos["tipo"]) == ("2026-11", "2026-11", "catalog", "si")
    assert (datos["total"], datos["moneda"], datos["sin_datos"]) == (30, "ARS", None)
    assert (datos["desde_cache"], datos["aproximado"]) == (False, True)
    assert [f["posicion"] for f in datos["filas"]] == [1, 2, 6, 11, 30]

    primera = datos["filas"][0]
    assert primera["nombre"] == "Repetidor extensor Wifi 4 TP-Link WA850RE V6 Blanco"
    assert (primera["unidades"], primera["facturacion"]) == (2200, 85200000.0)
    assert (primera["es_catalogo"], primera["full"], primera["tendencia"]) == (False, False, "sube")
    assert primera["crecimiento_unidades"] == pytest.approx(0.03937381404174573)
    assert primera["crecimiento_facturacion"] == pytest.approx(0.05248779652155998)
    assert (primera["vendedores"], primera["publicaciones"], primera["participacion"]) == (8, 13, None)
    assert primera["porcentaje_catalogo"] == 0.0

    por_posicion = {f["posicion"]: f for f in datos["filas"]}
    assert (por_posicion[2]["tendencia"], por_posicion[6]["tendencia"]) == ("baja", "igual")
    # The trend is the position's, not the growth's sign: 11 lost 64 % of its units and still went up.
    assert por_posicion[11]["tendencia"] == "sube"
    assert por_posicion[11]["crecimiento_unidades"] == pytest.approx(-0.6436170212765957)
    assert por_posicion[30]["crecimiento_unidades"] == pytest.approx(126.0)


def test_ranking_is_served_from_the_cache_the_second_time(client, auth_headers, monkeypatch, ver):
    servidor = _con(monkeypatch, _ranking())
    assert client.get(RANKING, headers=auth_headers, params=NOVIEMBRE).json()["desde_cache"] is False
    pedidos = len(servidor.pedidos)

    segunda = client.get(RANKING, headers=auth_headers, params=NOVIEMBRE)
    assert segunda.status_code == 200
    assert segunda.json()["desde_cache"] is True
    assert len(segunda.json()["filas"]) == 5
    assert len(servidor.pedidos) == pedidos


def test_ranking_other_topic_type_and_a_different_month_are_other_queries(client, auth_headers, monkeypatch, ver):
    servidor = _con(monkeypatch, _ranking(dimension="brands", type="gmv"), _ranking())
    r = client.get(RANKING, headers=auth_headers, params={"mes": "2026-11", "tema": "brands", "tipo": "gmv"})
    assert r.status_code == 200, r.text
    assert (r.json()["tema"], r.json()["tipo"]) == ("brands", "gmv")
    assert client.get(RANKING, headers=auth_headers, params={"mes": "2026-10"}).status_code == 200

    inp = [a["arguments"]["inp"] for a in _argumentos(servidor)]
    assert [(i["topic"], i["ranking_type"], i["date"]) for i in inp] == [
        ("brands", "gmv", "2026-11-01"),
        ("catalog", "si", "2026-10-01"),
    ]


def test_ranking_without_month_asks_for_the_last_closed_one(client, auth_headers, monkeypatch, ver):
    servidor = _con(monkeypatch, _ranking())
    r = client.get(RANKING, headers=auth_headers)
    assert r.status_code == 200, r.text

    hoy = date.today()
    anterior = date(hoy.year - 1, 12, 1) if hoy.month == 1 else date(hoy.year, hoy.month - 1, 1)
    assert _argumentos(servidor)[0]["arguments"]["inp"]["date"] == anterior.isoformat()
    assert r.json()["mes_pedido"] == anterior.strftime("%Y-%m")


def test_ranking_on_fallback_says_which_month_it_holds(client, auth_headers, monkeypatch, ver):
    _con(monkeypatch, _ranking(period_fallback=True))
    datos = client.get(RANKING, headers=auth_headers, params=NOVIEMBRE).json()
    assert (datos["mes_pedido"], datos["mes"]) == ("2026-11", "2026-10")


def test_ranking_empty_is_no_data_not_an_error(client, auth_headers, monkeypatch, ver):
    _con(monkeypatch, _ranking(items=[], total=0))
    r = client.get(RANKING, headers=auth_headers, params=NOVIEMBRE)
    assert r.status_code == 200
    assert r.json()["filas"] == []
    assert r.json()["sin_datos"] == "Nubimetrics no tiene ranking de esta categoría para ese mes"


@pytest.mark.parametrize(
    "camino, params",
    [
        ("/api/nubimetrics/categorias/routers/ranking", NOVIEMBRE),
        ("/api/nubimetrics/categorias/MLA1648-/ranking", NOVIEMBRE),
        (RANKING, {"mes": "2026-13"}),
        (RANKING, {"mes": "noviembre"}),
        (RANKING, {"mes": "2999-01"}),
        (RANKING, {"tema": "todo"}),
        (RANKING, {"tipo": "precio"}),
    ],
)
def test_ranking_refuses_a_bad_category_month_topic_or_type(client, auth_headers, monkeypatch, ver, camino, params):
    servidor = _con(monkeypatch, _ranking())
    assert client.get(camino, headers=auth_headers, params=params).status_code == 422
    assert servidor.pedidos == []


def test_ranking_a_refusal_is_a_502_like_mercado_and_is_not_stored(client, auth_headers, monkeypatch, ver):
    _con(monkeypatch, _rechazo("Category MLA1648-MLA1700-MLA430901 not found"), _ranking())
    r = client.get(RANKING, headers=auth_headers, params=NOVIEMBRE)
    assert (r.status_code, r.json()["error"]["message"]) == (502, FALLA)
    assert client.get(RANKING, headers=auth_headers, params=NOVIEMBRE).json()["desde_cache"] is False


def test_ranking_an_answer_without_its_rows_is_refused(client, auth_headers, monkeypatch, ver):
    _con(monkeypatch, _ranking(items=[{"position": 1, "name": None}]))
    assert client.get(RANKING, headers=auth_headers, params=NOVIEMBRE).status_code == 502


# The per-user cap is per Argentina hour: this runs at a fixed instant, mid-hour, so it cannot cross an hour.
RELOJ = datetime(2026, 12, 9, 15, 30, tzinfo=timezone.utc)


class _Reloj(datetime):
    @classmethod
    def now(cls, tz=None):  # noqa: ANN001, ANN206 - mirrors datetime.now
        return RELOJ if tz is not None else RELOJ.replace(tzinfo=None)


def test_ranking_past_the_users_hourly_cap_is_429_and_sends_nothing(client, auth_headers, monkeypatch, ver, db):
    monkeypatch.setattr(nubimetrics_mercado, "datetime", _Reloj)
    db.merge(Configuracion(clave="nubimetrics_consultas_por_usuario_hora", valor="1"))
    db.commit()
    servidor = _con(monkeypatch, _ranking(), _ranking())
    assert client.get(RANKING, headers=auth_headers, params=NOVIEMBRE).status_code == 200
    pedidos = len(servidor.pedidos)

    r = client.get(RANKING, headers=auth_headers, params={"mes": "2026-10"})
    assert r.status_code == 429
    assert r.json()["error"]["message"] == (
        "Llegaste a 1 búsquedas nuevas en Nubimetrics por usuario en esta hora; las búsquedas ya hechas siguen "
        "disponibles"
    )
    assert len(servidor.pedidos) == pedidos
    # The cached month is still free.
    assert client.get(RANKING, headers=auth_headers, params=NOVIEMBRE).json()["desde_cache"] is True
    assert len(servidor.pedidos) == pedidos


def test_ranking_without_a_key_is_503(client, auth_headers, monkeypatch, ver):
    monkeypatch.setattr(settings, "NUBIMETRICS_API_KEY", None)
    r = client.get(RANKING, headers=auth_headers, params=NOVIEMBRE)
    assert (r.status_code, r.json()["error"]["message"]) == (503, "Nubimetrics no está configurado")


# --- search: `meli_category_explorer` for "routers", captured 10/12 from CT109 (5 categories, the whole answer) ---

BUSCAR = "/api/nubimetrics/categorias"


def _explorador(**cambios) -> str:
    datos = json.loads((FIXTURES / "explorer_categorias_routers.json").read_text())
    datos.update(cambios)
    return _sse_de({"jsonrpc": "2.0", "id": 2, "result": {"content": [], "structuredContent": datos}})


def test_search_needs_nubimetrics_ver(client, auth_headers, monkeypatch):
    servidor = _con(monkeypatch, _explorador())
    assert client.get(BUSCAR, headers=auth_headers, params={"buscar": "routers"}).status_code == 403
    assert servidor.pedidos == []


def test_search_lists_leaf_categories_most_units_first_with_their_path(client, auth_headers, monkeypatch, ver):
    servidor = _con(monkeypatch, _explorador())
    r = client.get(BUSCAR, headers=auth_headers, params={"buscar": "  Routers "})
    assert r.status_code == 200, r.text
    datos = r.json()

    assert _argumentos(servidor) == [
        {"name": "meli_category_explorer", "arguments": {"inp": {"search_term": "routers", "page_size": 50}}}
    ]
    assert (datos["desde_cache"], datos["aproximado"]) == (False, True)
    assert [c["id"] for c in datos["categorias"]] == [
        "MLA1648-MLA1700-MLA430901",
        "MLA1051-MLA5237-MLA17662",
        "MLA407134-MLA5224-MLA455007-MLA455008-MLA455012",
        "MLA1499-MLA454785-MLA371969-MLA413212-MLA416955",
        "MLA1648-MLA1700-MLA10335-MLA16556",
    ]
    routers = datos["categorias"][0]
    assert routers == {
        "id": "MLA1648-MLA1700-MLA430901",
        "nombre": "Routers",
        "ruta": "Computación > Conectividad y Redes > Routers",
        "vendedores": 370,
        "unidades": 2956,
        "ticket_promedio": 87644.68,
        "crecimiento_interanual": pytest.approx(-0.06),
        "crecimiento_anio": pytest.approx(0.01),
    }


def test_search_keeps_the_whole_name_when_its_hyphens_do_not_match_the_path(client, auth_headers, monkeypatch, ver):
    datos = json.loads((FIXTURES / "explorer_categorias_routers.json").read_text())
    datos["categories"][0]["name"] = "Computación-Conectividad y Redes-Routers Wi-Fi"
    _con(monkeypatch, _explorador(categories=datos["categories"]))
    routers = client.get(BUSCAR, headers=auth_headers, params={"buscar": "routers"}).json()["categorias"][0]
    assert (routers["nombre"], routers["ruta"]) == (
        "Computación-Conectividad y Redes-Routers Wi-Fi",
        "Computación-Conectividad y Redes-Routers Wi-Fi",
    )


def test_search_is_served_from_the_cache_the_second_time(client, auth_headers, monkeypatch, ver):
    servidor = _con(monkeypatch, _explorador())
    client.get(BUSCAR, headers=auth_headers, params={"buscar": "routers"})
    pedidos = len(servidor.pedidos)
    segunda = client.get(BUSCAR, headers=auth_headers, params={"buscar": "ROUTERS"})
    assert (segunda.status_code, segunda.json()["desde_cache"]) == (200, True)
    assert len(servidor.pedidos) == pedidos


@pytest.mark.parametrize("texto", ["r", "  r  "])
def test_search_needs_two_characters(client, auth_headers, monkeypatch, ver, texto):
    servidor = _con(monkeypatch, _explorador())
    assert client.get(BUSCAR, headers=auth_headers, params={"buscar": texto}).status_code == 422
    assert servidor.pedidos == []


def test_search_an_answer_without_category_paths_is_refused(client, auth_headers, monkeypatch, ver):
    _con(monkeypatch, _explorador(categories=[{"name": "Routers"}]))
    assert client.get(BUSCAR, headers=auth_headers, params={"buscar": "routers"}).status_code == 502
