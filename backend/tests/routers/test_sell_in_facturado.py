"""`GET /sell-in/compras/operaciones/{id}/facturado` (sell in factura items, design §3 UI flow step 2).

The items grid of a tactical's invoice line reads one Compras operation's invoiced lines: item, code, description,
category, invoiced units, unit price, net without IVA and currency, from the aggregate snapshot
(`pedido_compra_lineas_facturadas`) or, with `facturas`, only those invoices (`facturado_elegido`). An operation not
invoiced yet shows its OC lines (ordered units) so values can be set ahead. With `bono_id`, an invoiced item missing
from that bonus's item list is flagged "Ítem nuevo sin cargar" (owner L3, Q4 "opción 2"). Reading needs `sell_in.ver`.

SQLite test database, like `test_sell_in_operaciones.py`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import event

from app.models.empresa import Empresa
from app.models.pedido_compra import PedidoCompra
from app.models.pedido_compra_factura import PedidoCompraFactura
from app.models.pedido_compra_linea_facturada import PedidoCompraLineaFacturada
from app.models.pedido_compra_linea_facturada_ct import PedidoCompraLineaFacturadaCt
from app.models.pedido_compra_oc import PedidoCompraOc
from app.models.producto import ProductoERP, TipoMoneda
from app.models.proveedor import Proveedor
from app.models.purchase_order_detail import PurchaseOrderDetail
from app.models.sell_in import SellInBonoItem, SellInBonoMarca, SellInCompra, SellInCompraItem
from app.models.tipo_cambio import TipoCambio

BASE = "/api/sell-in/compras/operaciones"


def _message(resp) -> str:
    message = resp.json()["error"]["message"]
    assert isinstance(message, str) and message
    return message


@pytest.fixture()
def productos(db):
    rows = [
        ProductoERP(
            item_id=4509,
            codigo="L3350",
            descripcion="L3350 Multifunción EcoTank",
            categoria="Impresoras",
            costo=200.0,
            moneda_costo=TipoMoneda.USD,
        ),
        ProductoERP(
            item_id=4601,
            codigo="T544",
            descripcion="T544 Botella negro",
            categoria="Suministros",
            costo=8000.0,
            moneda_costo=TipoMoneda.ARS,
        ),
        ProductoERP(item_id=4700, codigo="USB", descripcion="Cable USB Epson", categoria="Accesorios", costo=3.0),
    ]
    db.add_all(rows)
    db.flush()
    return rows


@pytest.fixture()
def gestor(db, rol_admin, admin_auth_headers, grant_permiso):
    grant_permiso(rol_admin, "sell_in.gestionar")
    return admin_auth_headers


@pytest.fixture()
def solo_ver(db, rol_admin, admin_auth_headers, grant_permiso):
    grant_permiso(rol_admin, "sell_in.ver")
    return admin_auth_headers


@pytest.fixture()
def sin_permiso(db, rol_admin, admin_auth_headers, grant_permiso):
    grant_permiso(rol_admin, "tacticals.ver")
    return admin_auth_headers


@pytest.fixture()
def pedido(db, admin_user):
    empresa = Empresa(nombre="Gauss", activo=True, orden=0)
    proveedor = Proveedor(nombre="JUKEBOX S.A.")
    db.add_all([empresa, proveedor])
    db.flush()
    row = PedidoCompra(
        numero="P-02-2026-00288",
        empresa_id=empresa.id,
        proveedor_id=proveedor.id,
        moneda="USD",
        monto=Decimal("5000"),
        estado="aprobado",
        tipo="mercaderia",
        creado_por_id=admin_user.id,
        tipo_cambio=Decimal("1450"),
        fecha_factura=date(2026, 11, 11),
    )
    db.add(row)
    db.flush()
    return row


def _facturada(db, pedido: PedidoCompra, item_id: int, cantidad: int, neto: str, moneda: str = "USD") -> None:
    db.add(
        PedidoCompraLineaFacturada(
            pedido_id=pedido.id, item_id=item_id, cantidad=cantidad, importe_neto=Decimal(neto), moneda=moneda
        )
    )
    db.flush()


def _por_factura(db, pedido: PedidoCompra, ct: int, lineas: dict[int, tuple[int, str]], fecha: date) -> None:
    """One linked invoice with its own lines (`pedido_compra_lineas_facturadas_ct`)."""
    db.add(PedidoCompraFactura(pedido_id=pedido.id, ct_transaction_id=ct, fecha_factura=fecha))
    for item_id, (cantidad, neto) in lineas.items():
        db.add(
            PedidoCompraLineaFacturadaCt(
                pedido_id=pedido.id,
                ct_transaction_id=ct,
                item_id=item_id,
                cantidad=cantidad,
                importe_neto=Decimal(neto),
                moneda="USD",
            )
        )
    db.flush()


def _oc(db, pedido: PedidoCompra, poh_id: int, lineas: list[tuple[int, str]]) -> None:
    db.add(PedidoCompraOc(pedido_id=pedido.id, oc_comp_id=1, oc_bra_id=1, oc_poh_id=poh_id))
    for pod_id, (item_id, qty) in enumerate(lineas, start=1):
        db.add(
            PurchaseOrderDetail(
                comp_id=1, bra_id=1, poh_id=poh_id, pod_id=pod_id, item_id=item_id, pod_qty=Decimal(qty)
            )
        )
    db.flush()


def _bono(db, pedido: PedidoCompra, user, items: list[int]) -> SellInBonoMarca:
    bono = SellInBonoMarca(
        alcance="factura",
        pedido_id=pedido.id,
        tipo="porcentaje",
        porcentaje=Decimal("7"),
        moneda="USD",
        fecha_desde=date(2026, 11, 11),
        fecha_hasta=date(2026, 11, 11),
        base="factura",
        estado="activa",
        usuario_id=user.id,
    )
    db.add(bono)
    db.flush()
    db.add_all([SellInBonoItem(bono_id=bono.id, item_id=i) for i in items])
    db.flush()
    return bono


def _get(client, headers, pedido_id: int, **params):
    return client.get(f"{BASE}/{pedido_id}/facturado", params=params, headers=headers)


def test_lists_the_invoiced_lines_with_unit_price_net_and_category(client, gestor, productos, pedido, db):
    _facturada(db, pedido, 4509, 40, "9600.00")
    _facturada(db, pedido, 4601, 200, "1800.00")
    _facturada(db, pedido, 999999, 1, "5.00")  # no product: never read, like the engine

    resp = _get(client, gestor, pedido.id)

    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["pedido_id"] == pedido.id
    assert data["facturado"] is True
    assert data["moneda"] == "USD"
    assert Decimal(data["tipo_cambio"]) == Decimal("1450")
    assert [
        (
            i["item_id"],
            i["codigo"],
            i["descripcion"],
            i["categoria"],
            i["cantidad"],
            Decimal(i["precio_unit"]),
            Decimal(i["neto"]),
            i["moneda"],
            i["sin_cargar"],
        )
        for i in data["items"]
    ] == [
        (4509, "L3350", "L3350 Multifunción EcoTank", "Impresoras", 40, Decimal("240"), Decimal("9600"), "USD", False),
        (4601, "T544", "T544 Botella negro", "Suministros", 200, Decimal("9"), Decimal("1800"), "USD", False),
    ]
    # The cost and the latest BNA rate feed the "Proporcional al costo" preview of a group's total.
    assert [(Decimal(i["costo"]), i["moneda_costo"]) for i in data["items"]] == [
        (Decimal("200"), "USD"),
        (Decimal("8000"), "ARS"),
    ]


def test_an_operation_without_its_own_rate_takes_the_bna_rate_of_its_invoice_date(
    client, gestor, productos, pedido, db
):
    pedido.tipo_cambio = None
    db.add_all(
        [
            TipoCambio(fecha=date(2026, 11, 10), moneda="USD", compra=1400.0, venta=1420.0),
            TipoCambio(fecha=date(2026, 11, 20), moneda="USD", compra=1450.0, venta=1480.0),
        ]
    )
    _facturada(db, pedido, 4509, 40, "9600.00")

    data = _get(client, gestor, pedido.id).json()

    assert Decimal(data["tipo_cambio"]) == Decimal("1420")
    assert Decimal(data["tasa_bna"]) == Decimal("1480")


def test_with_facturas_only_those_invoices_lines_are_listed(client, gestor, productos, pedido, db):
    # SQLite reads the snapshot's partial unique index as a full one: one item per invoice here.
    _facturada(db, pedido, 4509, 30, "7200.00")
    _facturada(db, pedido, 4601, 200, "1800.00")
    _por_factura(db, pedido, 501, {4601: (200, "1800.00")}, date(2026, 11, 11))
    _por_factura(db, pedido, 502, {4509: (30, "7200.00")}, date(2026, 11, 20))

    resp = client.get(f"{BASE}/{pedido.id}/facturado?facturas=502", headers=gestor)

    assert resp.status_code == 200, resp.text
    assert [(i["item_id"], i["cantidad"], Decimal(i["neto"])) for i in resp.json()["items"]] == [
        (4509, 30, Decimal("7200"))
    ]
    todas = _get(client, gestor, pedido.id).json()["items"]
    assert [(i["item_id"], i["cantidad"]) for i in todas] == [(4509, 30), (4601, 200)]


def test_an_operation_not_invoiced_yet_shows_its_oc_lines_with_ordered_units(client, gestor, productos, pedido, db):
    _oc(db, pedido, 9401, [(4601, "200"), (4509, "40")])

    data = _get(client, gestor, pedido.id).json()

    assert data["facturado"] is False
    assert data["moneda"] is None
    assert [
        (i["item_id"], i["codigo"], i["categoria"], i["cantidad"], i["precio_unit"], i["neto"], i["moneda"])
        for i in data["items"]
    ] == [
        (4601, "T544", "Suministros", 200, None, None, None),
        (4509, "L3350", "Impresoras", 40, None, None, None),
    ]


def test_with_bono_id_an_invoiced_item_missing_from_its_list_is_flagged(
    client, gestor, productos, pedido, db, admin_user
):
    """S5 (L3 "SI d. opción 2."): "Ítem nuevo sin cargar" until someone gives it a value."""
    _facturada(db, pedido, 4509, 40, "9600.00")
    _facturada(db, pedido, 4601, 200, "1800.00")
    con_lista = _bono(db, pedido, admin_user, [4509])
    sin_lista = _bono(db, pedido, admin_user, [])

    flags = {
        i["item_id"]: i["sin_cargar"] for i in _get(client, gestor, pedido.id, bono_id=con_lista.id).json()["items"]
    }
    legado = {
        i["item_id"]: i["sin_cargar"] for i in _get(client, gestor, pedido.id, bono_id=sin_lista.id).json()["items"]
    }

    assert flags == {4509: False, 4601: True}
    assert legado == {4509: False, 4601: False}  # no list: it reaches its whole invoice


def test_with_bono_id_an_item_its_percentage_purchase_left_without_a_costo_si_percentage_is_flagged(
    client, gestor, productos, pedido, db, admin_user
):
    """#2424 verify advisory: an amount line of a % purchase that got 0 % for costo SI (no cost, or 1000 % or more)
    keeps its amount and is flagged for review, like "Ítem nuevo sin cargar"."""
    _facturada(db, pedido, 4509, 40, "9600.00")
    _facturada(db, pedido, 4601, 200, "0.00")
    bono = _bono(db, pedido, admin_user, [4509, 4601])
    compra = SellInCompra(
        fecha_compra=date(2026, 11, 11),
        moneda="USD",
        monto_total=Decimal("772.00"),
        tipo="porcentaje",
        porcentaje=Decimal("7"),
        tipo_cambio=Decimal("1450"),
        formula="manual",
        estado="activa",
        usuario_id=admin_user.id,
        origen="bono_marca",
        bono_id=bono.id,
        bono_pedido_id=pedido.id,
    )
    db.add(compra)
    db.flush()
    db.add_all(
        [
            SellInCompraItem(
                compra_id=compra.id,
                item_id=4509,
                cantidad=40,
                costo_base_unit=Decimal("240"),
                monto_asignado=Decimal("672.00"),
                porcentaje=Decimal("7"),
            ),
            SellInCompraItem(
                compra_id=compra.id,
                item_id=4601,
                cantidad=200,
                costo_base_unit=Decimal("0"),
                monto_asignado=Decimal("100.00"),
                porcentaje=Decimal("0"),
            ),
        ]
    )
    db.flush()

    items = _get(client, gestor, pedido.id, bono_id=bono.id).json()["items"]
    sin_bono = _get(client, gestor, pedido.id).json()["items"]

    assert {i["item_id"]: i["sin_porcentaje"] for i in items} == {4509: False, 4601: True}
    assert [i["sin_porcentaje"] for i in sin_bono] == [False, False]


def test_oc_lines_are_never_flagged(client, gestor, productos, pedido, db, admin_user):
    _oc(db, pedido, 9402, [(4601, "200"), (4509, "40")])
    bono = _bono(db, pedido, admin_user, [4509])

    items = _get(client, gestor, pedido.id, bono_id=bono.id).json()["items"]

    assert [i["sin_cargar"] for i in items] == [False, False]


def test_a_bono_of_another_operation_is_a_404(client, gestor, productos, pedido, db, admin_user):
    otro = PedidoCompra(
        numero="P-OTRO",
        empresa_id=pedido.empresa_id,
        proveedor_id=pedido.proveedor_id,
        moneda="USD",
        monto=Decimal("1"),
        estado="aprobado",
        tipo="mercaderia",
        creado_por_id=admin_user.id,
    )
    db.add(otro)
    db.flush()
    bono = _bono(db, otro, admin_user, [4509])

    resp = _get(client, gestor, pedido.id, bono_id=bono.id)

    assert resp.status_code == 404
    assert str(bono.id) in _message(resp)


def test_an_unknown_operation_is_a_404(client, gestor):
    resp = _get(client, gestor, 987654)

    assert resp.status_code == 404
    assert "987654" in _message(resp)


def test_needs_sell_in_gestionar(client, sin_permiso, pedido):
    assert _get(client, sin_permiso, pedido.id).status_code == 403
    assert client.get(f"{BASE}/{pedido.id}/facturado").status_code in (401, 403)


def test_a_user_who_can_only_view_sell_in_is_refused_it_shows_product_cost(client, solo_ver, productos, pedido, db):
    # Same permission as its /operaciones neighbours: the lines carry each product's cost, which only the people who
    # load sell in (and edit tacticals) see (#2431 verify advisory A2).
    _facturada(db, pedido, 4509, 40, "9600.00")

    resp = _get(client, solo_ver, pedido.id)

    assert resp.status_code == 403
    assert "sell_in.gestionar" in _message(resp)
    assert "costo" not in resp.text


def test_the_query_count_does_not_grow_with_the_lines(client, gestor, productos, pedido, db, admin_user):
    bono = _bono(db, pedido, admin_user, [4509])

    def _contar() -> int:
        sentencias: list[str] = []
        registrar = lambda *args: sentencias.append(args[2])  # noqa: E731
        engine = db.get_bind()
        event.listen(engine, "before_cursor_execute", registrar)
        try:
            assert _get(client, gestor, pedido.id, bono_id=bono.id).status_code == 200
        finally:
            event.remove(engine, "before_cursor_execute", registrar)
        return sum(1 for s in sentencias if "productos_erp" in s or "sell_in_bono_items" in s)

    _facturada(db, pedido, 4509, 40, "9600.00")
    uno = _contar()
    _facturada(db, pedido, 4601, 200, "1800.00")
    _facturada(db, pedido, 4700, 20, "80.00")

    assert _contar() == uno
