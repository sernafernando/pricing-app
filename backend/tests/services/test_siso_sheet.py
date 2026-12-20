"""The sell in / sell out report sheet with the columns Ale added to his own sheet (owner: "Terminar la automatización
del sheets con cambios de columnas que agregó alejandro en el de él"). Expected layout: Ale's sheet as read on 18/12
(handoffs/sheets-columnas-ale-tarea.md). Invented campaigns, Ale's labels."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from app.models.producto import ProductoERP
from app.models.sell_out import SellOutCampana, SellOutConsumo
from app.scripts import siso_sheet_generar
from app.services import siso_sheet as S

CORTE = datetime(2026, 12, 18, 9, 7)


def _sell_out(id_: int, productos=(), consumos=(), **extra) -> dict:
    return {
        "id": id_,
        "origen": "sell_out_campana",
        "modo_monto": "por_unidad",
        "valor": Decimal("17.1400"),
        "moneda": "USD",
        "productos": [{"item_id": i, "codigo": c, "descripcion": d} for i, c, d in productos],
        "consumos": [
            {"item_id": i, "codigo": c, "descripcion": d, "unidades": u, "monto": Decimal(m)}
            for i, c, d, u, m in consumos
        ],
        **extra,
    }


def _campana(id_: int, nombre: str, marca: str, hasta: date, lineas: list, **extra) -> dict:
    return {
        "id": id_,
        "nombre": nombre,
        "tipo": "Sell-out",
        "marcas": [marca],
        "desde": date(2026, 11, 1),
        "hasta": hasta,
        "activa": hasta >= CORTE.date(),
        "pagado": False,
        "verificado": False,
        "lineas": lineas,
        **extra,
    }


ASUS = _campana(
    2,
    "C26A82620  ASUS NB",
    "ASUS",
    date(2026, 12, 31),
    [
        _sell_out(
            244,
            productos=[(1, "4711636592352-WH", "NB WH"), (2, "4711636592352", "NB FREE DOS")],
            consumos=[(2, "4711636592352", "NB FREE DOS", 61, "23180")],
            tope_unidades=62,
            tope_monto=Decimal("23940"),
        )
    ],
)
GAUSS = _campana(
    3,
    "FABRICACION PC ARMADA",
    "GAUSS",
    date(2026, 12, 31),
    [
        _sell_out(
            246,
            marca="GAUSS",
            modo_monto="porcentaje",
            valor=Decimal("3.0000"),
            moneda="ARS",
            consumos=[(7, "PCGAUSS", "PC ARMADA", 10, "161918.24"), (9, "PCI12100", "PC KIT", 3, "45486.32")],
        )
    ],
)
LOYALTY = _campana(
    62,
    "TPLINK LOYALTY",
    "TP-LINK",
    date(2026, 12, 31),
    [
        {
            "id": 98,
            "origen": "sell_in_bono",
            "modo_monto": "porcentaje",
            "valor": Decimal("3.6"),
            "moneda": "USD",
            "marca": "TP-LINK",
            "productos": [],
            "unidades_usadas": 47486,
            "montos_usados": [{"moneda": "USD", "monto": Decimal("57791.82")}],
        }
    ],
    tipo="Sell-in",
)
SEPTIEMBRE = _campana(
    81,
    "Tienda Oficial TP LINK L530E SEPTIEMBRE",
    "TP-LINK",
    date(2026, 9, 30),
    [
        _sell_out(
            331, productos=[(5, "1210002613217", "LAMPARA")], consumos=[(5, "1210002613217", "LAMPARA", 197, "307.32")]
        )
    ],
    pagado=True,
    verificado=True,
)


@pytest.fixture()
def libro() -> dict:
    return S.armar([ASUS, GAUSS, LOYALTY, SEPTIEMBRE], CORTE)


def _fila(tab: dict, primera: str) -> list:
    return next(f for f in tab["filas"] if f and f[0] == primera)


def test_the_resumen_has_ales_eleven_columns_and_update_stamp(libro) -> None:
    filas = libro["resumen"]["filas"]
    assert filas[0] == [
        "Sell-in y sell-out · Campañas por fecha de cierre",
        "",
        "Última actualización verificada · hora de Buenos Aires",
        "18/12/2026, 09:07",
    ]
    assert filas[2] == [
        "Fecha de inicio",
        "Fecha de cierre",
        "Nombre de campaña",
        "Marca",
        "Tipo",
        "Monto ARS",
        "Monto USD",
        "Pagada",
        "Activa al 18/12",
        "Estado",
        "ID campaña",
    ]


def test_a_resumen_row_points_its_amounts_to_the_brand_total_and_carries_tipo_estado_and_id(libro) -> None:
    resumen, asus = libro["resumen"], libro["marcas"]["ASUS"]
    total = asus["total_de"][2]
    assert asus["filas"][total - 1][0] == "Total campaña"
    fila = next(f for f in resumen["filas"] if len(f) == 11 and f[2] == "C26A82620  ASUS NB")
    assert fila == [
        date(2026, 11, 1),
        date(2026, 12, 31),
        "C26A82620  ASUS NB",
        "ASUS",
        "Sell-out",
        f"='ASUS'!E{total}",
        f"='ASUS'!F{total}",
        "No",
        "Sí",
        "Activa",
        2,
    ]


def test_months_read_de_year_with_subtotals_and_the_cut_note_closes_the_tab(libro) -> None:
    resumen = libro["resumen"]
    assert _fila(resumen, "Septiembre de 2026") == ["Septiembre de 2026"]
    sub = _fila(resumen, "Subtotal")
    assert sub[:2] == ["Subtotal", "Septiembre de 2026"] and sub[5].startswith("=SUBTOTAL(109,F")
    assert resumen["filas"][-1] == [
        "Corte al 18/12/2026. Filtrá por Marca y seleccioná el nombre de una campaña para ver sus ítems."
    ]
    nota = len(resumen["filas"])
    assert resumen["filas"][1][5:] == [f"=SUBTOTAL(109,F4:F{nota})", f"=SUBTOTAL(109,G4:G{nota})"]
    assert resumen["ultima_dato"] < nota  # the filter leaves the note out


def test_campaigns_closing_the_same_day_sort_by_name_ignoring_case(libro) -> None:
    nombres = [f[2] for f in libro["resumen"]["filas"] if len(f) == 11 and isinstance(f[10], int)]
    assert nombres == [
        "Tienda Oficial TP LINK L530E SEPTIEMBRE",
        "C26A82620  ASUS NB",
        "FABRICACION PC ARMADA",
        "TPLINK LOYALTY",
    ]


def test_resumen_rodo_drops_activa_and_gauss_and_adds_the_unpaid_tables(libro) -> None:
    rodo = libro["rodo"]
    assert rodo["filas"][0] == [
        "Resumen Rodo · Fondos por campaña",
        "",
        "Última actualización verificada · hora de Buenos Aires",
        "='Resumen mensual'!D1",
    ]
    assert rodo["filas"][2] == [
        "Fecha de inicio",
        "Fecha de cierre",
        "Nombre de campaña",
        "Marca",
        "Tipo",
        "Monto ARS",
        "Monto USD",
        "Pagada",
        "Estado",
        "ID campaña",
    ]
    ids = [f[9] for f in rodo["filas"][: rodo["nota"]] if len(f) == 10 and isinstance(f[9], int)]
    assert ids == [81, 2, 62]  # GAUSS's campaign 3 is not in Rodo's tab

    ars, usd = rodo["tablas"]
    assert rodo["filas"][ars - 1] == ["Pendiente de cobro por marca · ARS"]
    assert rodo["filas"][ars] == ["Marca", "sept 2026", "dic 2026", "Total ARS"]
    assert rodo["filas"][usd] == ["Marca", "sept 2026", "dic 2026", "Total USD"]
    asus = rodo["filas"][usd + 1]
    fin = rodo["nota"]
    assert asus[0] == "ASUS"
    rango, n = f"$G$4:$G${fin},$D$4:$D${fin}", usd + 2
    resto = f'$H$4:$H${fin},"No",$B$4:$B${fin},">="&DATE(2026,12,1),$B$4:$B${fin},"<"&DATE(2027,1,1)'
    assert asus[2] == f'=SUMIFS({rango},A{n},{resto})+SUMIFS({rango},A{n}&", *",{resto})'
    assert asus[3] == f"=SUM(B{usd + 2}:C{usd + 2})"
    assert [f[0] for f in rodo["filas"][usd + 1 : usd + 4]] == ["ASUS", "TP-LINK", "Total pendiente"]
    assert rodo["filas"][usd + 3][1:] == [
        f"=SUM(B{usd + 2}:B{usd + 3})",
        f"=SUM(C{usd + 2}:C{usd + 3})",
        f"=SUM(D{usd + 2}:D{usd + 3})",
    ]


def test_brand_tabs_mark_the_caps_with_the_footnote_and_have_no_brand_total(libro) -> None:
    asus = libro["marcas"]["ASUS"]["filas"]
    assert asus[1] == [
        "SKU",
        "Producto o alcance",
        "Unidades",
        "Aporte acordado",
        "Generado ARS",
        "Generado USD",
        "Tope unidades¹",
        "Tope importe¹",
        "Moneda del tope",
        "ID línea",
        "Estado de pago",
    ]
    assert asus[-1] == ["¹ Topes según la línea de Pricing. Un mismo tope puede abarcar varios SKU."]
    assert not any(f and str(f[0]).startswith("Total ASUS") for f in asus)


def test_a_sell_out_line_opens_per_listed_sku_with_its_own_units_and_the_cap_on_each(libro) -> None:
    filas = [f for f in libro["marcas"]["ASUS"]["filas"] if len(f) == 11 and f[9] == 244]
    assert [f[:10] for f in filas] == [
        ["4711636592352-WH", "NB WH", 0, "USD 17,14 / unidad", "", 0.0, 62, 23940.0, "USD", 244],
        ["4711636592352", "NB FREE DOS", 61, "USD 17,14 / unidad", "", 23180.0, 62, 23940.0, "USD", 244],
    ]


def test_a_brand_wide_sell_out_line_opens_per_sku_that_consumed_it(libro) -> None:
    filas = [f for f in libro["marcas"]["GAUSS"]["filas"] if len(f) == 11 and f[9] == 246]
    assert [f[:6] for f in filas] == [
        ["PCGAUSS", "PC ARMADA", 10, "3 %", 161918.24, ""],
        ["PCI12100", "PC KIT", 3, "3 %", 45486.32, ""],
    ]


def test_a_sell_in_line_stays_one_general_scope_row(libro) -> None:
    filas = [f for f in libro["marcas"]["TP-LINK"]["filas"] if len(f) == 11 and f[9] == 98]
    assert [f[:6] for f in filas] == [
        ["", "TP-LINK (alcance general, sin apertura por SKU)", 47486, "3,6 %", "", 57791.82]
    ]


def test_estado_de_pago_reads_pagada_by_campaign_id_and_verified_cells_are_listed(libro) -> None:
    tp = libro["marcas"]["TP-LINK"]
    cabecera = tp["filas"][tp["fila_de"][81] - 1]
    assert cabecera[:4] == [date(2026, 9, 30), "Tienda Oficial TP LINK L530E SEPTIEMBRE", "Sell-out", "Finalizada"]
    assert cabecera[10] == (
        "=IFNA(SWITCH(INDEX('Resumen mensual'!H:H,MATCH(81,'Resumen mensual'!K:K,0)),"
        '"Sí","Pagado","No","Pendiente",""),"")'
    )
    assert tp["verificadas"] == list(range(tp["fila_de"][81], tp["total_de"][81] + 1))
    fila = libro["resumen"]["verificadas"][0]
    assert libro["resumen"]["filas"][fila - 1][7] == "Sí"


def test_the_writer_links_campaign_names_to_their_brand_section(libro) -> None:
    hoja = {S.RESUMEN: 1, S.RODO: 2, "ASUS": 30, "GAUSS": 40, "TP-LINK": 50}
    S._enlazar(libro["resumen"], hoja)
    fila = next(f for f in libro["resumen"]["filas"] if len(f) == 11 and f[10] == 2)
    destino = libro["marcas"]["ASUS"]["fila_de"][2]
    assert fila[2] == f'=HYPERLINK("#gid=30&range=A{destino}","C26A82620  ASUS NB")'


def test_the_script_refuses_ales_sheet() -> None:
    with pytest.raises(SystemExit, match="refused"):
        siso_sheet_generar.main([S.ORIGINAL])


def test_consumos_por_producto_sums_each_sku_of_a_campaign(db, admin_user) -> None:
    db.add_all(
        [
            ProductoERP(item_id=7001, codigo="SKU-A", descripcion="Producto A"),
            ProductoERP(item_id=7002, codigo="SKU-B", descripcion="Producto B"),
        ]
    )
    campana = SellOutCampana(
        nombre="C",
        fecha_desde=date(2026, 11, 1),
        fecha_hasta=date(2026, 12, 31),
        tipo="por_unidad",
        monto_unit=Decimal("5"),
        tc_modo="al_cobro",
        usuario_id=admin_user.id,
    )
    db.add(campana)
    db.flush()
    for ref, item, u, monto in ((1, 7002, 2, "10.00"), (2, 7001, 1, "5.00"), (3, 7002, 3, "15.00")):
        db.add(
            SellOutConsumo(
                campana_id=campana.id,
                canal="ml",
                venta_ref=ref,
                item_id=item,
                fecha_venta=date(2026, 12, 1),
                unidades=u,
                monto=Decimal(monto),
            )
        )
    db.flush()
    out = S.consumos_por_producto(db, [campana.id])
    assert out == {
        campana.id: [
            {"item_id": 7001, "codigo": "SKU-A", "descripcion": "Producto A", "unidades": 1, "monto": Decimal("5.00")},
            {"item_id": 7002, "codigo": "SKU-B", "descripcion": "Producto B", "unidades": 5, "monto": Decimal("25.00")},
        ]
    }


def test_a_campaign_of_several_brands_counts_as_unpaid_for_its_first_brand() -> None:
    varias = _campana(90, "COMBO", "ASUS", date(2026, 12, 31), ASUS["lineas"], marcas=["ASUS", "TP-LINK"])
    rodo = S.armar([varias], CORTE)["rodo"]
    fila = next(f for f in rodo["filas"][: rodo["nota"]] if len(f) == 10 and f[9] == 90)
    assert fila[3] == "ASUS, TP-LINK"
    usd = rodo["tablas"][1]
    asus = rodo["filas"][usd + 1]
    fin, n = rodo["nota"], usd + 2
    rango = f"$G$4:$G${fin},$D$4:$D${fin}"
    resto = f'$H$4:$H${fin},"No",$B$4:$B${fin},">="&DATE(2026,12,1),$B$4:$B${fin},"<"&DATE(2027,1,1)'
    assert asus[1] == f'=SUMIFS({rango},A{n},{resto})+SUMIFS({rango},A{n}&", *",{resto})'


def test_text_from_pricing_that_starts_with_equals_is_written_as_text() -> None:
    malo = _campana(91, '=IMPORTXML("http://x","//a")', "ASUS", date(2026, 12, 31), ASUS["lineas"])
    libro = S.armar([malo], CORTE)
    asus = libro["marcas"]["ASUS"]["filas"]
    cabecera = asus[libro["marcas"]["ASUS"]["fila_de"][91] - 1]
    assert S._celda(cabecera[1]) == '\'=IMPORTXML("http://x","//a")'
    assert S._celda(cabecera[10]).startswith("=IFNA(")  # the code's own formula stays a formula


def test_no_format_request_reaches_past_its_tab_grid(libro) -> None:
    hoja = {S.RESUMEN: 1, S.RODO: 2, "ASUS": 30, "GAUSS": 40, "TP-LINK": 50}
    columnas = {
        hoja[S.RESUMEN]: S.columnas(libro["resumen"]),
        hoja[S.RODO]: S.columnas(libro["rodo"]),
        **{hoja[m]: S.columnas(t) for m, t in libro["marcas"].items()},
    }
    for req in S.formatos(libro, hoja):
        rango = next(iter(req.values())).get("range", {})
        if "endColumnIndex" in rango and rango.get("dimension") is None:
            assert rango["endColumnIndex"] <= columnas[rango["sheetId"]], req


def test_a_brand_with_an_apostrophe_is_quoted_in_formulas() -> None:
    oreal = _campana(92, "Promo", "L'OREAL", date(2026, 12, 31), ASUS["lineas"])
    libro = S.armar([oreal], CORTE)
    total = libro["marcas"]["L'OREAL"]["total_de"][92]
    fila = next(f for f in libro["resumen"]["filas"] if len(f) == 11 and f[10] == 92)
    assert fila[5:7] == [f"='L''OREAL'!E{total}", f"='L''OREAL'!F{total}"]


def test_decimal_values_are_sent_as_numbers() -> None:
    assert S._celda(Decimal("62")) == 62.0 and isinstance(S._celda(Decimal("62")), float)
