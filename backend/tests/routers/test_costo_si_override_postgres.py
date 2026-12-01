"""`/api/productos/{item_id}/costo-si-override` (owner L69-L74, odd/tasks/costo-si-override.md S1-S6): read a
product's costo SI overrides with what can be excluded (`productos.ver`), load one and remove one
(`costo_si.override`). Users and permissions live in the SQLite test database; the product data the service reads
and writes lives in a throwaway Postgres schema (`get_costo_si_override_db`), with the real override trigger, so the
requeues are observed. Invented data."""

# ruff: noqa: F811 -- fixtures are used by name

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Iterator, Optional

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.models.costo_si import CostoSiOverride
from app.models.pedido_compra_linea_facturada import PedidoCompraLineaFacturada
from app.models.pedido_compra_linea_facturada_ct import PedidoCompraLineaFacturadaCt
from app.models.sell_in import SellInBonoDirty
from app.models.tactical import TacticalLineaFactura
from app.routers import costo_si_override as router_module
from app.services.costo_si import fuentes, overrides_sql, recompute
from app.services.sell_out import triggers as sell_out_triggers
from tests.services.costo_si import _world as w
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

D = Decimal
P, OTRO, NUEVO = 5301, 5302, 5303
URL = "/api/productos/{}/costo-si-override"

# The sell out campaign tables the options and the trigger read (a campaign reaches products through its groups'
# filter rows), as stand-ins: the reach rule is `sell_out_alcance`, installed below.
STUBS = [
    # The operation as an invoice-based line's reconcile scopes it (`sell_in.bonos`): its invoice date and estado.
    # First: the world's other stand-ins reference it.
    "CREATE TABLE pedidos_compra (id BIGINT PRIMARY KEY, tipo_cambio NUMERIC(18, 6), tipo_cambio_manual NUMERIC(18, 6),"
    " proveedor_id INTEGER, estado VARCHAR(24) NOT NULL DEFAULT 'aprobado', fecha_factura DATE)",
    *[s for s in w.STUBS if "sell_out_campanas" not in s and "TABLE pedidos_compra " not in s],
    "CREATE TABLE sell_out_campanas (id BIGSERIAL PRIMARY KEY, nombre TEXT, tipo TEXT, fecha_desde DATE,"
    " fecha_hasta DATE, estado TEXT)",
    "CREATE TABLE sell_out_campana_grupos (id BIGSERIAL PRIMARY KEY, campana_id BIGINT, grupo_id BIGINT)",
    "CREATE TABLE offset_grupo_filtros (id BIGSERIAL PRIMARY KEY, grupo_id BIGINT, marca TEXT, categoria TEXT,"
    " subcategoria_id INTEGER, item_id INTEGER)",
    "CREATE TABLE sell_out_dirty (campana_id BIGINT PRIMARY KEY, enqueued_at TIMESTAMPTZ NOT NULL DEFAULT now(),"
    " attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT)",
]


def _install(engine: Engine) -> None:
    w.install(engine)
    for sql in [sell_out_triggers.UPGRADE_SQL[0], *overrides_sql.UPGRADE_SQL]:
        w.run(engine, sql)


@pytest.fixture()
def pg(client, db, active_user) -> Iterator[Engine]:
    """The product store behind the router. `client` goes first so the shared column types are Postgres' again."""
    # The invoice-based lines' reconcile queue and the invoiced lines an invoice line reaches its products by: what
    # an override requeues for an invoice-based capped line (`overrides.encolar_lineas`).
    # The picked invoices of a tactical line too: the reconcile's own scope reads them (`facturas_elegidas`).
    tablas = [
        *w.TABLES,
        CostoSiOverride.__table__,
        PedidoCompraLineaFacturada.__table__,
        PedidoCompraLineaFacturadaCt.__table__,
        TacticalLineaFactura.__table__,
        SellInBonoDirty.__table__,
    ]
    with throwaway_schema("costo_si_ovr_api", tablas, STUBS, after=_install) as eng:
        w.run(eng, "INSERT INTO usuarios (id, nombre) VALUES (:i, :n)", i=active_user.id, n=active_user.nombre)
        factory = sessionmaker(bind=eng, autoflush=False)

        def _store_db():
            session = factory()
            try:
                yield session
            finally:
                session.close()

        app.dependency_overrides[router_module.get_costo_si_override_db] = _store_db
        try:
            yield eng
        finally:
            app.dependency_overrides.pop(router_module.get_costo_si_override_db, None)


@pytest.fixture()
def ver(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "productos.ver")


@pytest.fixture()
def editar(rol_ventas, grant_permiso, ver) -> None:
    grant_permiso(rol_ventas, "costo_si.override")


def _l1(engine: Engine) -> dict:
    """P: start 11-02 (its first Compras sell in), three invoices with sell ins; OTRO shares a capped line with it."""
    w.producto(engine, P)
    w.producto(engine, OTRO, marca="OTRA")
    w.costo_lista(engine, P, datetime(2026, 10, 15, 9, 0), "25")
    w.factura(engine, P, date(2026, 11, 2), datetime(2026, 11, 2, 10), 100, "22", previo=200, pedido=1)
    w.movimiento(engine, P, datetime(2026, 11, 2, 15), 20, previo=300)
    w.factura(engine, P, date(2026, 11, 3), datetime(2026, 11, 3, 10), 50, "20", previo=280, pedido=2)
    w.factura(engine, P, date(2026, 11, 4), datetime(2026, 11, 4, 10), 50, "21", previo=330, pedido=3)
    ids = {
        "a": w.sell_in_compra(engine, P, 1, "2.5", date(2026, 11, 2)),
        "b": w.sell_in_compra(engine, P, 2, "5", date(2026, 11, 3)),
        "c": w.sell_in_compra(engine, P, 3, "2", date(2026, 11, 4)),
    }
    tactical = w.tactical(engine, date(2026, 11, 2), date(2026, 12, 31))
    w.run(engine, "UPDATE tacticals SET nombre = 'Q4 Demo' WHERE id = :t", t=tactical)
    ids["capado"] = w.bono_modelos(
        engine,
        [P, OTRO],
        "porcentaje",
        "6",
        date(2026, 11, 2),
        date(2026, 12, 31),
        tope_unidades=15,
        tactical_id=tactical,
    )
    ids["marca"] = w.bono_marca(engine, "1", date(2026, 11, 2), date(2026, 12, 31))
    w.run(engine, "UPDATE sell_in_bonos_marca SET descripcion = 'Loyalty demo' WHERE id = :b", b=ids["marca"])
    w.run(engine, "UPDATE sell_in_compras SET descripcion = 'Rebate proveedor' WHERE id = :c", c=ids["b"])
    with sessionmaker(bind=engine, autoflush=False)() as s:
        recompute.recalcular(s, P, motivo="test")
        s.commit()
    with engine.begin() as conn:
        ids["campana"] = conn.exec_driver_sql(
            "INSERT INTO sell_out_campanas (nombre, tipo, fecha_desde, fecha_hasta, estado) "
            "VALUES ('Q4 Demo · línea 2', 'por_unidad', '2026-11-01', '2026-12-31', 'activa') RETURNING id"
        ).scalar()
        conn.exec_driver_sql(
            "INSERT INTO sell_out_campanas (nombre, tipo, fecha_desde, fecha_hasta, estado) "
            "VALUES ('Otra marca', 'porcentaje', '2026-11-01', '2026-12-31', 'activa')"
        )
        conn.exec_driver_sql(f"INSERT INTO sell_out_campana_grupos (campana_id, grupo_id) VALUES ({ids['campana']}, 1)")
        conn.exec_driver_sql(f"INSERT INTO offset_grupo_filtros (grupo_id, marca) VALUES (1, '{w.MARCA}')")
    w.run(engine, "DELETE FROM costo_si_dirty")
    return ids


def _body(**cambios) -> dict:
    body = {
        "fecha_desde": "2026-11-03",
        "costo": 23.5,
        "se_actualiza": True,
        "sell_in_alcances_excluidos": [],
        "sell_in_bonos_excluidos": [],
        "sell_in_compras_excluidas": [],
        "sell_out_tipos_excluidos": [],
        "sell_out_campanas_excluidas": [],
        "motivo": "Acuerdo con el proveedor",
    }
    body.update(cambios)
    return body


def _mensaje(r) -> str:
    """The user-facing message of an error (the app's error envelope)."""
    return r.json()["error"]["message"]


def _filas(engine: Engine) -> list:
    return w.rows(
        engine,
        "SELECT item_id, fecha_desde, costo, moneda, se_actualiza, sell_in_alcances_excluidos, sell_in_bonos_excluidos,"
        " sell_in_compras_excluidas, sell_out_tipos_excluidos, sell_out_campanas_excluidas, motivo, costo_si_anterior,"
        " usuario_id, anulado_por, anulado_motivo, anulado_at IS NOT NULL FROM costo_si_overrides ORDER BY id",
    )


# ------------------------------------------------------------------------------------------------------------ read


def test_reading_needs_productos_ver(client, pg, auth_headers) -> None:
    assert client.get(URL.format(P), headers=auth_headers).status_code == 403


def test_reads_the_start_the_costo_si_and_what_can_be_excluded(client, pg, ver, auth_headers) -> None:
    """S1/S4/S5: the earliest allowed day is the costo SI start; the options use the app's own labels and list the
    sell in lines and sell out campaigns that reach the product."""
    ids = _l1(pg)

    r = client.get(URL.format(P), headers=auth_headers)

    assert r.status_code == 200
    body = r.json()
    assert {k: body[k] for k in ("item_id", "moneda", "inicio", "costo_si_actual", "puede_editar", "vigente_id")} == {
        "item_id": P,
        "moneda": "USD",
        "inicio": "2026-11-02",
        "costo_si_actual": body["costo_si_actual"],
        "puede_editar": False,
        "vigente_id": None,
    }
    assert body["costo_si_actual"] is not None and body["costo_si_actual"] > 0
    assert body["overrides"] == []
    opciones = body["opciones"]
    assert opciones["sell_in_alcances"] == [
        {"valor": "productos", "label": "Productos"},
        {"valor": "marca", "label": "Marca"},
        {"valor": "categoria", "label": "Categoría"},
        {"valor": "factura", "label": "Factura"},
    ]
    assert opciones["sell_out_tipos"] == [
        {"valor": "por_unidad", "label": "Por unidad"},
        {"valor": "porcentaje", "label": "Porcentaje"},
        {"valor": "monto_total", "label": "Monto total"},
    ]
    lineas = {(x["tipo"], x["id"]): (x["label"], x["alcance"]) for x in opciones["sell_in_lineas"]}
    assert lineas == {
        ("bono", ids["capado"]): ("Q4 Demo · línea 1", "productos"),
        ("bono", ids["marca"]): ("Loyalty demo", "marca"),
        ("compra", ids["a"]): (f"Sell in de compra #{ids['a']}", "factura"),
        ("compra", ids["b"]): ("Rebate proveedor", "factura"),
        ("compra", ids["c"]): (f"Sell in de compra #{ids['c']}", "factura"),
    }
    assert opciones["sell_out_campanas"] == [
        {
            "id": ids["campana"],
            "label": "Q4 Demo · línea 2",
            "tipo": "por_unidad",
            "fecha_desde": "2026-11-01",
            "fecha_hasta": "2026-12-31",
        }
    ]


def test_an_invoice_based_line_is_offered_as_that_line_with_the_alcance_it_was_loaded_with(
    client, pg, ver, auth_headers
) -> None:
    """S4/L72: B's purchase was generated by a Marca line on invoices (base 'factura'): the panel offers the line
    (its `sell_in_bonos_marca.id`, its own Alcance), not its purchase as a Factura; C stays a Factura."""
    ids = _l1(pg)
    bono = w.bono_factura(pg, "marca", ids["b"], 2)
    w.run(pg, "UPDATE sell_in_bonos_marca SET descripcion = 'Rebate marca' WHERE id = :b", b=bono)

    lineas = client.get(URL.format(P), headers=auth_headers).json()["opciones"]["sell_in_lineas"]

    assert {(x["tipo"], x["id"]): (x["label"], x["alcance"]) for x in lineas} == {
        ("bono", ids["capado"]): ("Q4 Demo · línea 1", "productos"),
        ("bono", ids["marca"]): ("Loyalty demo", "marca"),
        ("bono", bono): ("Rebate marca", "marca"),
        ("compra", ids["a"]): (f"Sell in de compra #{ids['a']}", "factura"),
        ("compra", ids["c"]): (f"Sell in de compra #{ids['c']}", "factura"),
    }
    assert all(set(x) == {"tipo", "id", "label", "alcance"} for x in lineas)  # the response shape is unchanged


def test_an_unknown_product_is_404(client, pg, ver, auth_headers) -> None:
    assert client.get(URL.format(999_999), headers=auth_headers).status_code == 404


# ------------------------------------------------------------------------------------------------------------ load


def test_loading_needs_costo_si_override(client, pg, ver, auth_headers) -> None:
    """S6: ADMIN only by default; nothing is stored without it."""
    _l1(pg)

    r = client.post(URL.format(P), json=_body(), headers=auth_headers)

    assert r.status_code == 403
    assert _filas(pg) == []


def test_loading_stores_the_audit_requeues_and_is_listed(client, pg, editar, auth_headers, active_user) -> None:
    """S2/S6: stored in the product's cost currency with the costo SI in force that day (the 11-03 step) and who
    loaded it; the trigger requeues the product from its day and the campaign that reaches it."""
    ids = _l1(pg)

    r = client.post(
        URL.format(P),
        json=_body(sell_out_tipos_excluidos=["porcentaje"], sell_out_campanas_excluidas=[ids["campana"]]),
        headers=auth_headers,
    )

    assert r.status_code == 201
    fila = r.json()
    assert fila == {
        "id": fila["id"],
        "fecha_desde": "2026-11-03",
        "costo": 23.5,
        "moneda": "USD",
        "se_actualiza": True,
        "sell_in_alcances_excluidos": [],
        "sell_in_bonos_excluidos": [],
        "sell_in_compras_excluidas": [],
        "sell_out_tipos_excluidos": ["porcentaje"],
        "sell_out_campanas_excluidas": [ids["campana"]],
        "motivo": "Acuerdo con el proveedor",
        "costo_si_anterior": fila["costo_si_anterior"],
        "usuario": {"id": active_user.id, "nombre": active_user.nombre},
        "created_at": fila["created_at"],
        "anulado": None,
    }
    anterior = w.rows(
        pg,
        "SELECT promedio_usd FROM costo_si_pasos WHERE item_id = :i AND fecha <= '2026-11-03' "
        "ORDER BY fecha DESC, orden DESC LIMIT 1",
        i=P,
    )[0][0]
    assert D(str(fila["costo_si_anterior"])) == anterior
    assert _filas(pg) == [
        (
            P,
            date(2026, 11, 3),
            D("23.50000"),
            "USD",
            True,
            [],
            [],
            [],
            ["porcentaje"],
            [ids["campana"]],
            "Acuerdo con el proveedor",
            anterior,
            active_user.id,
            None,
            None,
            False,
        )
    ]
    assert w.encolados(pg) == [(P, date(2026, 11, 3))]
    assert w.rows(pg, "SELECT campana_id FROM sell_out_dirty") == [(ids["campana"],)]
    listado = client.get(URL.format(P), headers=auth_headers).json()
    assert (listado["puede_editar"], listado["vigente_id"], [o["id"] for o in listado["overrides"]]) == (
        True,
        fila["id"],
        [fila["id"]],
    )


@pytest.mark.parametrize(
    ("cambios", "encola_otro"),
    [
        ({"se_actualiza": False}, True),
        ({"sell_in_alcances_excluidos": ["productos"]}, True),
        ({"sell_in_bonos_excluidos": "capado"}, True),
        ({"sell_in_alcances_excluidos": ["factura", "marca"]}, False),
    ],
    ids=["fijo", "alcance-productos", "bono-id", "other-lines"],
)
def test_excluding_a_capped_line_requeues_the_other_products_of_its_scope(
    client, pg, editar, auth_headers, cambios: dict, encola_otro: bool
) -> None:
    """S4 caps: once this product's units leave a capped line, the line's other products change too."""
    ids = _l1(pg)
    if cambios.get("sell_in_bonos_excluidos") == "capado":
        cambios = {"sell_in_bonos_excluidos": [ids["capado"]]}

    assert client.post(URL.format(P), json=_body(**cambios), headers=auth_headers).status_code == 201

    assert ((OTRO, date(2026, 11, 2)) in w.encolados(pg)) is encola_otro


def _facturado(engine: Engine, pedido: int, item_id: int, fecha: Optional[date]) -> None:
    """Operation `pedido` invoiced on `fecha` with 50 units of `item_id` (the invoiced lines' snapshot)."""
    w.run(engine, "INSERT INTO pedidos_compra (id) VALUES (:p) ON CONFLICT (id) DO NOTHING", p=pedido)
    w.run(engine, "UPDATE pedidos_compra SET fecha_factura = :f WHERE id = :p", p=pedido, f=fecha)
    w.run(
        engine,
        "INSERT INTO pedido_compra_lineas_facturadas (pedido_id, item_id, cantidad) VALUES (:p, :i, 50)",
        p=pedido,
        i=item_id,
    )


def _reconcile_encolados(engine: Engine) -> list:
    return w.rows(engine, "SELECT tipo, ref FROM sell_in_bono_dirty ORDER BY tipo, ref")


@pytest.mark.parametrize(
    ("alcance", "tope", "cambios", "encola"),
    [
        ("marca", 10, {"sell_in_alcances_excluidos": ["marca"]}, True),
        ("marca", 10, {"sell_in_bonos_excluidos": "linea"}, True),
        ("marca", 10, {"se_actualiza": False}, True),
        ("factura", 10, {"sell_in_alcances_excluidos": ["factura"]}, True),
        ("marca", 10, {"sell_in_alcances_excluidos": ["factura", "productos", "categoria"]}, False),
        ("marca", None, {"sell_in_alcances_excluidos": ["marca"]}, False),
    ],
    ids=["alcance", "line-id", "fijo", "factura-line", "other-alcances", "uncapped"],
)
def test_excluding_an_invoice_based_capped_line_requeues_its_reconcile(
    client, pg, editar, auth_headers, alcance: str, tope, cambios: dict, encola: bool
) -> None:
    """S4 caps on an invoice-based line (base 'factura'): its cap is allocated by the line's reconcile
    (`sell_in.bonos`), so excluding this product requeues that reconcile; it regenerates the line's purchases and
    their triggers requeue the other products' costo SI. An uncapped line shares nothing: no requeue."""
    ids = _l1(pg)
    linea = w.bono_factura(pg, alcance, ids["b"], 2, tope_unidades=tope)
    _facturado(pg, 2, P, date(2026, 11, 3))
    w.run(pg, "DELETE FROM sell_in_bono_dirty")
    if cambios.get("sell_in_bonos_excluidos") == "linea":
        cambios = {"sell_in_bonos_excluidos": [linea]}

    assert client.post(URL.format(P), json=_body(**cambios), headers=auth_headers).status_code == 201

    assert _reconcile_encolados(pg) == ([("bono", linea)] if encola else [])


@pytest.mark.parametrize(
    ("facturado", "aplica"),
    [
        ((2, P, date(2026, 11, 3)), True),
        ((2, OTRO, date(2026, 11, 3)), False),
        ((2, P, date(2026, 12, 3)), False),
        ((2, P, None), False),
    ],
    ids=["invoiced-in-range", "only-another-product-invoiced", "invoiced-out-of-range", "not-invoiced-yet"],
)
def test_an_invoice_based_line_is_offered_and_requeued_only_where_its_reconcile_applies_it(
    client, pg, editar, auth_headers, facturado: tuple, aplica: bool
) -> None:
    """The ficha offers, and excluding requeues, an invoice-based line exactly when its reconcile applies it to this
    product: an operation invoiced in the line's range with units of the product (the invoiced lines' snapshot).
    Matching the product's brand is not enough. It is offered even when it generated no purchase for the product
    (its cap left nothing, or an override already took the product out of it)."""
    _l1(pg)
    linea = w.bono_factura(pg, "marca", None, 2, tope_unidades=10)
    _facturado(pg, *facturado)
    w.run(pg, "DELETE FROM sell_in_bono_dirty")

    ofrecidas = client.get(URL.format(P), headers=auth_headers).json()["opciones"]["sell_in_lineas"]
    r = client.post(URL.format(P), json=_body(sell_in_alcances_excluidos=["marca"]), headers=auth_headers)

    assert (("bono", linea, "marca") in {(x["tipo"], x["id"], x["alcance"]) for x in ofrecidas}) is aplica
    assert r.status_code == 201
    assert _reconcile_encolados(pg) == ([("bono", linea)] if aplica else [])


def test_an_override_that_ends_an_excluding_ones_window_requeues_that_lines_other_products(
    client, pg, editar, auth_headers
) -> None:
    """The 11-03 override takes P out of the capped line; the 11-04 one excludes nothing, so from 11-04 P's units are
    back in the line: its other products are requeued now, not at the next daily pass. Removing the 11-04 one gives
    the window back to the 11-03 one: requeued again."""
    _l1(pg)
    excluye = _body(sell_in_alcances_excluidos=["productos"])
    assert client.post(URL.format(P), json=excluye, headers=auth_headers).status_code == 201
    w.run(pg, "DELETE FROM costo_si_dirty")

    r = client.post(URL.format(P), json=_body(fecha_desde="2026-11-04"), headers=auth_headers)

    # P is in the line's scope too: from the line's first day, the earliest of the two requeues.
    assert r.status_code == 201
    assert w.encolados(pg) == [(P, date(2026, 11, 2)), (OTRO, date(2026, 11, 2))]
    w.run(pg, "DELETE FROM costo_si_dirty")

    anular = client.post(f"{URL.format(P)}/{r.json()['id']}/anular", json={"motivo": "x"}, headers=auth_headers)

    assert anular.status_code == 200
    assert w.encolados(pg) == [(P, date(2026, 11, 2)), (OTRO, date(2026, 11, 2))]


def _hoy() -> date:
    return datetime.now(fuentes.ZONA).date()


@pytest.mark.parametrize(
    ("cambios", "mensaje"),
    [
        ({"costo": None}, "El costo SI es obligatorio y debe ser mayor que cero"),
        ({"costo": 0}, "El costo SI es obligatorio y debe ser mayor que cero"),
        ({"costo": -5}, "El costo SI es obligatorio y debe ser mayor que cero"),
        ({"fecha_desde": None}, "La fecha desde es obligatoria"),
        ({"fecha_desde": "2026-11-01"}, "La fecha desde no puede ser anterior al inicio del costo SI (02/11/2026)"),
        ({"fecha_desde": "futuro"}, "La fecha desde no puede ser posterior a hoy"),
        ({"motivo": "   "}, "El motivo es obligatorio"),
        ({"sell_in_alcances_excluidos": ["loyalty"]}, "Modo de carga de sell in desconocido: loyalty"),
        ({"sell_out_tipos_excluidos": ["loyalty"]}, "Tipo de sell out desconocido: loyalty"),
        (
            {"se_actualiza": False, "sell_in_compras_excluidas": [1]},
            "Un costo SI fijo no aplica ningún sell in: no se eligen exclusiones de sell in",
        ),
    ],
    ids=[
        "no-costo",
        "costo-0",
        "costo-negativo",
        "no-fecha",
        "before-start",
        "future",
        "blank-motivo",
        "unknown-alcance",
        "unknown-tipo",
        "fijo-with-sell-in",
    ],
)
def test_invalid_loads_are_refused_with_a_spanish_message(
    client, pg, editar, auth_headers, cambios: dict, mensaje: str
) -> None:
    _l1(pg)
    if cambios.get("fecha_desde") == "futuro":
        cambios = {"fecha_desde": (_hoy() + timedelta(days=1)).isoformat()}

    r = client.post(URL.format(P), json=_body(**cambios), headers=auth_headers)

    assert (r.status_code, _mensaje(r)) == (422, mensaje)
    assert _filas(pg) == []
    assert w.encolados(pg) == []


def test_a_product_without_its_own_costo_si_cannot_get_one(client, pg, editar, auth_headers) -> None:
    """A combo has no history of its own (S11): no start, nothing to override."""
    w.producto(pg, NUEVO)
    w.run(
        pg,
        "INSERT INTO combo_componentes (combo_item_id, componente_item_id, cantidad) VALUES (:c, :p, 1)",
        c=NUEVO,
        p=P,
    )

    leido = client.get(URL.format(NUEVO), headers=auth_headers).json()
    r = client.post(URL.format(NUEVO), json=_body(), headers=auth_headers)

    assert leido["inicio"] is None
    assert (r.status_code, _mensaje(r)) == (422, "El producto no tiene costo SI propio (combo o PC)")
    assert _filas(pg) == []


# ---------------------------------------------------------------------------------------------------------- remove


def _cargado(client, pg, auth_headers) -> int:
    _l1(pg)
    r = client.post(URL.format(P), json=_body(se_actualiza=False), headers=auth_headers)
    assert r.status_code == 201
    w.run(pg, "DELETE FROM costo_si_dirty")
    return r.json()["id"]


def test_removing_is_soft_audited_and_requeues(client, pg, editar, auth_headers, active_user) -> None:
    """S6: the row stays, with who removed it, when and why; the product (and the capped line's other products) are
    recomputed as if it never existed."""
    oid = _cargado(client, pg, auth_headers)

    r = client.post(f"{URL.format(P)}/{oid}/anular", json={"motivo": "Cargado por error"}, headers=auth_headers)

    assert r.status_code == 200
    anulado = r.json()["anulado"]
    assert (anulado["por"], anulado["motivo"], anulado["at"] is not None) == (
        {"id": active_user.id, "nombre": active_user.nombre},
        "Cargado por error",
        True,
    )
    assert [f[-3:] for f in _filas(pg)] == [(active_user.id, "Cargado por error", True)]
    encolados = dict(w.encolados(pg))
    assert encolados[P] <= date(2026, 11, 3)  # its day, or the capped line's first day (earliest wins)
    assert encolados[OTRO] == date(2026, 11, 2)
    assert client.get(URL.format(P), headers=auth_headers).json()["vigente_id"] is None


def test_removing_twice_is_409_and_another_products_override_is_404(client, pg, editar, auth_headers) -> None:
    oid = _cargado(client, pg, auth_headers)
    assert client.post(f"{URL.format(P)}/{oid}/anular", json={"motivo": "x"}, headers=auth_headers).status_code == 200

    otra_vez = client.post(f"{URL.format(P)}/{oid}/anular", json={"motivo": "x"}, headers=auth_headers)
    ajeno = client.post(f"{URL.format(OTRO)}/{oid}/anular", json={"motivo": "x"}, headers=auth_headers)

    assert (otra_vez.status_code, _mensaje(otra_vez)) == (409, "El costo SI cargado ya estaba quitado")
    assert (ajeno.status_code, _mensaje(ajeno)) == (404, "Costo SI cargado no encontrado")


def test_removing_needs_a_motivo_and_the_permission(client, pg, editar, auth_headers, rol_ventas, db) -> None:
    oid = _cargado(client, pg, auth_headers)

    sin_motivo = client.post(f"{URL.format(P)}/{oid}/anular", json={"motivo": " "}, headers=auth_headers)
    from app.models.permiso import Permiso, RolPermisoBase

    permiso = db.query(Permiso).filter(Permiso.codigo == "costo_si.override").one()
    db.query(RolPermisoBase).filter(RolPermisoBase.permiso_id == permiso.id).delete()
    db.commit()
    sin_permiso = client.post(f"{URL.format(P)}/{oid}/anular", json={"motivo": "x"}, headers=auth_headers)

    assert (sin_motivo.status_code, _mensaje(sin_motivo)) == (422, "El motivo es obligatorio")
    assert sin_permiso.status_code == 403
    assert [f[-1] for f in _filas(pg)] == [False]
