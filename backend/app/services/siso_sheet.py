"""Ale's sell in / sell out report as a Google Sheet, rebuilt from the tacticals (owner, 15/12: "Terminar la
automatización del sheets con cambios de columnas que agregó alejandro en el de él").

The layout copies Ale's own sheet as he left it on 18/12 (`1ud7q9…`, read only):

- "Resumen mensual": one row per campaign grouped by closing month, 11 columns (Fecha de inicio, Fecha de cierre,
  Nombre de campaña, Marca, Tipo, Monto ARS, Monto USD, Pagada, Activa al <corte>, Estado, ID campaña). The amounts
  are formulas to the campaign's "Total campaña" row in its brand tab; totals are SUBTOTAL(109, …), so they follow
  the filter.
- "resumen rodo": the same rows without "Activa al" and without the GAUSS brand (Ale's tab leaves its own PC assembly
  campaign out), then two "Pendiente de cobro por marca" tables (ARS and USD): brand x closing month, SUMIFS over the
  unpaid rows.
- One tab per brand: a header row per campaign, its lines, and "Total campaña". A sell out line is opened per SKU
  (the products of the line, or the SKUs that consumed a brand/category line); a sell in line stays one row ("alcance
  general, sin apertura por SKU") unless it is a single product. "Estado de pago" reads "Pagada" from the Resumen by
  campaign ID. The footnote explains that a cap ("¹") can cover several SKUs.

Which campaigns enter is unchanged from the prototype: no voided tactical, no tactical that applies to an invoice
(`por_factura`). Verified payments (`cobranza.verificado`) paint their payment cells green.

`armar` is pure (rows and the rows to style); `cargar` reads Pricing; `escribir` rebuilds a target sheet.
"""

from __future__ import annotations

import random
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Iterable, Optional

from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.models.producto import ProductoERP
from app.models.sell_out import SellOutConsumo
from app.models.tactical import Tactical
from app.services import tacticals as T

# Ale's report sheet: read to copy its layout, never written by this module's callers (the script refuses it).
ORIGINAL = "1ud7q9uMAv6aItz3RREjaLz5lTyK3RIgotxELib1MSng"

RESUMEN = "Resumen mensual"
RODO = "resumen rodo"
RODO_SIN_MARCAS = frozenset({"GAUSS"})  # Ale's "resumen rodo" leaves the GAUSS campaign out

MESES = [
    "Enero",
    "Febrero",
    "Marzo",
    "Abril",
    "Mayo",
    "Junio",
    "Julio",
    "Agosto",
    "Septiembre",
    "Octubre",
    "Noviembre",
    "Diciembre",
]
MESES_CORTOS = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sept", "oct", "nov", "dic"]

ACTUALIZACION = "Última actualización verificada · hora de Buenos Aires"
NOTA_RESUMEN = "Corte al {corte:%d/%m/%Y}. Filtrá por Marca y seleccioná el nombre de una campaña para ver sus ítems."
NOTA_TOPES = "¹ Topes según la línea de Pricing. Un mismo tope puede abarcar varios SKU."
SIN_APERTURA = "(alcance general, sin apertura por SKU)"

ENCABEZADO_RESUMEN = [
    "Fecha de inicio",
    "Fecha de cierre",
    "Nombre de campaña",
    "Marca",
    "Tipo",
    "Monto ARS",
    "Monto USD",
    "Pagada",
    "Activa al {corte:%d/%m}",
    "Estado",
    "ID campaña",
]
ENCABEZADO_MARCA = [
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
COL_PAGADA = 7  # 0-based "Pagada" in both summaries
COL_PAGO_MARCA = 10  # 0-based "Estado de pago" in the brand tabs

# A verified payment (siso-pago-verificado S4): the same green Pricing paints it with (--tone-success-bg, light).
VERDE_VERIFICADO = "#e6f9ed"


class Formula(str):
    """A formula this module builds. Only these are sent as formulas: any other text (a tactical's name, an ERP SKU
    or description) is written literally, even when it starts with '='."""


# --- reading Pricing ---------------------------------------------------------------------------------------------


def consumos_por_producto(db: Session, campana_ids: Iterable[int]) -> dict[int, list[dict]]:
    """Per sell out campaign, what each product consumed: `{campana_id: [{item_id, codigo, descripcion, unidades,
    monto}]}` in item_id order, `monto` in the campaign's currency rounded to cents (as `serializar` sums it)."""
    ids = sorted(set(campana_ids))
    if not ids:
        return {}
    filas = (
        db.query(
            SellOutConsumo.campana_id,
            SellOutConsumo.item_id,
            ProductoERP.codigo,
            ProductoERP.descripcion,
            func.sum(SellOutConsumo.unidades),
            func.sum(SellOutConsumo.monto),
        )
        .outerjoin(ProductoERP, ProductoERP.item_id == SellOutConsumo.item_id)
        .filter(SellOutConsumo.campana_id.in_(ids))
        .group_by(SellOutConsumo.campana_id, SellOutConsumo.item_id, ProductoERP.codigo, ProductoERP.descripcion)
        .order_by(SellOutConsumo.campana_id, SellOutConsumo.item_id)
        .all()
    )
    salida: dict[int, list[dict]] = defaultdict(list)
    for cid, item_id, codigo, descripcion, unidades, monto in filas:
        salida[cid].append(
            {
                "item_id": item_id,
                "codigo": codigo or "",
                "descripcion": descripcion or "",
                "unidades": int(unidades or 0),
                "monto": Decimal(str(monto or 0)).quantize(Decimal("0.01")),
            }
        )
    return dict(salida)


def _fecha(v: Any) -> date:
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


def cargar(db: Session, hoy: date) -> list[dict]:
    """The report's campaigns from `tacticals.serializar` (the Tacticals screen's own figures), inside a READ ONLY
    transaction that is rolled back. Leaves out voided tacticals and the ones that apply to an invoice (Ale, 15/12)."""
    db.execute(text("SET TRANSACTION READ ONLY"))
    db.execute(text("SET LOCAL statement_timeout='60s'"))
    try:
        todos = T.serializar(db, db.query(Tactical).order_by(Tactical.id).all())
        vivos = [t for t in todos if t["estado"] != "anulado" and not t["por_factura"]]
        cids = [
            ln["id"]
            for t in vivos
            for ln in t["lineas"]
            if ln.get("origen") == "sell_out_campana" and ln.get("estado") != "anulada"
        ]
        consumos = consumos_por_producto(db, cids)
    finally:
        db.rollback()
    campanas = []
    for t in vivos:
        lineas = []
        for ln in t["lineas"]:
            if ln.get("estado") == "anulada":
                continue
            if ln.get("origen") == "sell_out_campana":
                ln = {**ln, "consumos": consumos.get(ln["id"], [])}
            lineas.append(ln)
        desde, hasta = _fecha(t["fecha_desde"]), _fecha(t["fecha_hasta"])
        cobranza = t.get("cobranza") or {}
        campanas.append(
            {
                "id": t["id"],
                "nombre": t["nombre"],
                "tipo": "Sell-in" if t["tipo"] == "sell_in" else "Sell-out",
                "marcas": t["marcas"] or ["SIN MARCA"],
                "desde": desde,
                "hasta": hasta,
                "activa": desde <= hoy <= hasta,
                "pagado": bool(t.get("cobranza")),
                "verificado": bool(cobranza.get("verificado")),
                "lineas": lineas,
            }
        )
    return campanas


# --- the layout (pure) -------------------------------------------------------------------------------------------


def _numero(v: Any) -> str:
    """A loaded value as Ale writes it: no trailing zeros, comma decimals (17.1400 -> '17,14', 3.0000 -> '3')."""
    texto = format(Decimal(str(v)).normalize(), "f")
    return texto.replace(".", ",")


def aporte(ln: dict) -> str:
    v = ln.get("valor")
    modo = ln.get("modo_monto")
    if v is None:
        return modo or ""
    if modo == "porcentaje":
        return f"{_numero(v)} %"
    if modo == "por_unidad":
        return f"{ln.get('moneda')} {_numero(v)} / unidad"
    return f"{ln.get('moneda')} {_numero(v)} total"


def _alcance_general(ln: dict) -> str:
    partes = [str(ln[clave]) for clave in ("marca", "categoria") if ln.get(clave)]
    partes += [g["nombre"] for g in (ln.get("grupos") or []) if isinstance(g, dict) and g.get("nombre")]
    return " · ".join(partes) or (ln.get("alcance") or "")


def _monto(v: Any) -> float:
    return float(Decimal(str(v)).quantize(Decimal("0.01")))


def filas_de_linea(ln: dict) -> list[tuple[str, str, int, dict[str, float]]]:
    """The rows of one line: `(sku, producto o alcance, unidades, {moneda: generado})`.

    A sell out line opens per SKU: every product it lists (0 when it sold none), then any other SKU that consumed it;
    a brand/category line, the SKUs that consumed it (one scope row when none did). A sell in line is one row: the
    product when it is a single one, else its scope "sin apertura por SKU"."""
    prods = ln.get("productos") or []
    if ln.get("origen") == "sell_out_campana":
        moneda = ln.get("moneda") or "USD"
        consumos = {c["item_id"]: c for c in ln.get("consumos") or []}
        filas = []
        for p in prods:
            c = consumos.pop(p.get("item_id"), None)
            filas.append(
                (p["codigo"], p["descripcion"], c["unidades"] if c else 0, {moneda: _monto(c["monto"]) if c else 0.0})
            )
        for c in consumos.values():
            filas.append((c["codigo"], c["descripcion"], c["unidades"], {moneda: _monto(c["monto"])}))
        if filas:
            return filas
        return [("", _alcance_general(ln), 0, {moneda: 0.0})]
    usado = {m["moneda"]: _monto(m["monto"]) for m in ln.get("montos_usados") or []}
    unidades = ln.get("unidades_usadas") or 0
    if len(prods) == 1:
        return [(prods[0]["codigo"], prods[0]["descripcion"], unidades, usado)]
    if prods:
        alcance = (
            f"{len(prods)} productos: " + ", ".join(p["codigo"] for p in prods[:5]) + ("…" if len(prods) > 5 else "")
        )
    else:
        alcance = _alcance_general(ln)
    return [("", f"{alcance} {SIN_APERTURA}", unidades, usado)]


def _orden(c: dict) -> tuple:
    # Ale's order, by closing date then name (case ignored): "Tienda Oficial …" before "TPLINK LOYALTY".
    return c["hasta"], c["nombre"].casefold(), c["id"]


def titulo_hoja(marca: str) -> str:
    """A brand's tab title (Google caps it; 90 leaves room)."""
    return marca[:90]


def ref_hoja(titulo: str) -> str:
    """A tab name as a formula reference: quoted, its apostrophes doubled ('L''OREAL')."""
    return "'" + titulo_hoja(titulo).replace("'", "''") + "'"


def columnas(tab: dict) -> int:
    """The columns a tab is created with: Ale's 11, or more when a row is wider (the unpaid tables, by month)."""
    return max([11] + [len(f) for f in tab["filas"]])


def _estado_pago(id_campana: int) -> str:
    """Reads "Pagada" from the Resumen by campaign ID, as Ale's tabs do (es_MX separator ',')."""
    return Formula(
        f"=IFNA(SWITCH(INDEX({ref_hoja(RESUMEN)}!H:H,MATCH({id_campana},{ref_hoja(RESUMEN)}!K:K,0)),"
        '"Sí","Pagado","No","Pendiente",""),"")'
    )


def _tab_marca(marca: str, campanas: list[dict]) -> dict:
    filas: list[list] = [[f"{marca} · Detalle por campaña"], list(ENCABEZADO_MARCA), []]
    tipos: dict[int, str] = {}
    total_de: dict[int, int] = {}
    fila_de: dict[int, int] = {}
    verificadas: list[int] = []
    for c in sorted(campanas, key=_orden):
        pago = _estado_pago(c["id"])
        fila_de[c["id"]] = len(filas) + 1
        tipos[len(filas) + 1] = "campana"
        filas.append(
            [c["hasta"], c["nombre"], c["tipo"], "Activa" if c["activa"] else "Finalizada"] + [""] * 6 + [pago]
        )
        primera = len(filas) + 1
        for ln in c["lineas"]:
            tope_monto = ln.get("tope_monto")
            for sku, desc, unidades, generado in filas_de_linea(ln):
                filas.append(
                    [
                        sku,
                        desc,
                        unidades,
                        aporte(ln),
                        generado.get("ARS", ""),
                        generado.get("USD", ""),
                        ln.get("tope_unidades") or "",
                        _monto(tope_monto) if tope_monto else "",
                        ln.get("moneda") if tope_monto else "",
                        ln["id"],
                        pago,
                    ]
                )
        ultima = len(filas)
        total_de[c["id"]] = len(filas) + 1
        tipos[len(filas) + 1] = "total"
        filas.append(
            [
                "Total campaña",
                c["nombre"],
                "",
                "",
                Formula(f"=SUM(E{primera}:E{ultima})"),
                Formula(f"=SUM(F{primera}:F{ultima})"),
            ]
            + [""] * 4
            + [pago]
        )
        if c["verificado"]:  # every "Estado de pago" cell of the campaign: its row, its lines and its total
            verificadas.extend(range(fila_de[c["id"]], len(filas) + 1))
        filas.append([])
    filas.append([NOTA_TOPES])
    return {"filas": filas, "tipos": tipos, "fila_de": fila_de, "total_de": total_de, "verificadas": verificadas}


def _mes(d: date) -> str:
    return f"{MESES[d.month - 1]} de {d.year}"


def _resumen(titulo: str, campanas: list[dict], marcas: dict, corte: datetime, con_activa: bool) -> dict:
    """A summary tab: title, "Total visible", header, then one block per closing month with its Subtotal, a blank
    row between months, and the closing note. `con_activa` keeps the "Activa al" column (Resumen mensual)."""
    encabezado = [h.format(corte=corte) for h in ENCABEZADO_RESUMEN]
    if not con_activa:
        del encabezado[8]
    ancho = len(encabezado)
    actualizado = corte.strftime("%d/%m/%Y, %H:%M") if con_activa else Formula(f"={ref_hoja(RESUMEN)}!D1")
    filas: list[list] = [[titulo, "", ACTUALIZACION, actualizado], ["Total visible"], encabezado, []]
    bandas: list[int] = []
    links: list[tuple[int, str, int, str]] = []
    verificadas: list[int] = []
    por_mes: dict[tuple[int, int], list[dict]] = defaultdict(list)
    for c in campanas:
        por_mes[(c["hasta"].year, c["hasta"].month)].append(c)
    for i, clave in enumerate(sorted(por_mes)):
        if i:
            filas.append([])  # Ale: un renglón en blanco entre meses
        etiqueta = _mes(date(clave[0], clave[1], 1))
        bandas.append(len(filas) + 1)
        filas.append([etiqueta])
        primera = len(filas) + 1
        for c in sorted(por_mes[clave], key=_orden):
            marca = c["marcas"][0]
            hoja = marcas[marca]
            total = hoja["total_de"][c["id"]]
            fila = len(filas) + 1
            links.append((fila, marca, hoja["fila_de"][c["id"]], c["nombre"]))
            if c["verificado"]:
                verificadas.append(fila)
            activa = ["Sí" if c["activa"] else "No"] if con_activa else []
            filas.append(
                [
                    c["desde"],
                    c["hasta"],
                    c["nombre"],
                    ", ".join(c["marcas"]),
                    c["tipo"],
                    Formula(f"={ref_hoja(marca)}!E{total}"),
                    Formula(f"={ref_hoja(marca)}!F{total}"),
                    "Sí" if c["pagado"] else "No",
                ]
                + activa
                + ["Activa" if c["activa"] else "Finalizada", c["id"]]
            )
        ultima = len(filas)
        bandas.append(len(filas) + 1)
        filas.append(
            [
                "Subtotal",
                etiqueta,
                "",
                "",
                "",
                Formula(f"=SUBTOTAL(109,F{primera}:F{ultima})"),
                Formula(f"=SUBTOTAL(109,G{primera}:G{ultima})"),
            ]
        )
    filas.append([])
    ultima_dato = len(filas)  # the filter covers the header to here; the note stays outside it
    filas.append([NOTA_RESUMEN.format(corte=corte)])
    nota = len(filas)
    # SUBTOTAL ignores the nested SUBTOTAL rows: the sum of the visible campaigns only (follows the filter).
    filas[1] = [
        "Total visible",
        "",
        "",
        "",
        "",
        Formula(f"=SUBTOTAL(109,F4:F{nota})"),
        Formula(f"=SUBTOTAL(109,G4:G{nota})"),
    ]
    return {
        "filas": filas,
        "ancho": ancho,
        "bandas": bandas,
        "links": links,
        "verificadas": verificadas,
        "ultima_dato": ultima_dato,
        "nota": nota,
    }


def _pendientes(tab: dict, campanas: list[dict]) -> None:
    """Ale's two tables under "resumen rodo": unpaid amount per brand and closing month, ARS then USD, as SUMIFS over
    the tab's own rows (column F/G = amount, D = brand, H = Pagada, B = closing date)."""
    filas, fin = tab["filas"], tab["nota"]
    meses = sorted({(c["hasta"].year, c["hasta"].month) for c in campanas})
    marcas = sorted({c["marcas"][0] for c in campanas})
    tab["tablas"] = []
    for moneda, col in (("ARS", "F"), ("USD", "G")):
        filas += [[], []]
        tab["tablas"].append(len(filas) + 1)
        filas.append([f"Pendiente de cobro por marca · {moneda}"])
        filas.append(["Marca"] + [f"{MESES_CORTOS[m - 1]} {a}" for a, m in meses] + [f"Total {moneda}"])
        primera = len(filas) + 1
        for marca in marcas:
            fila = len(filas) + 1
            celdas = [marca]
            for a, m in meses:
                sig = (a + 1, 1) if m == 12 else (a, m + 1)
                rango = f"${col}$4:${col}${fin},$D$4:$D${fin}"
                resto = (
                    f'$H$4:$H${fin},"No",$B$4:$B${fin},">="&DATE({a},{m},1),$B$4:$B${fin},"<"&DATE({sig[0]},{sig[1]},1)'
                )
                # Column D lists every brand ("ASUS, TP-LINK"); a campaign counts for its first one, like its tab.
                celdas.append(Formula(f'=SUMIFS({rango},A{fila},{resto})+SUMIFS({rango},A{fila}&", *",{resto})'))
            ultima_col = _columna(len(meses))
            celdas.append(Formula(f"=SUM(B{fila}:{ultima_col}{fila})"))
            filas.append(celdas)
        ultima = len(filas)
        filas.append(
            ["Total pendiente"]
            + [Formula(f"=SUM({_columna(i)}{primera}:{_columna(i)}{ultima})") for i in range(1, len(meses) + 2)]
        )
    tab["fin_tablas"] = len(filas)


def _columna(i: int) -> str:
    """0-based column index to its letters (0 -> A, 26 -> AA)."""
    letras = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        letras = chr(65 + r) + letras
    return letras


def armar(campanas: list[dict], corte: datetime) -> dict:
    """Every tab's rows: `{"resumen", "rodo", "marcas": {marca: tab}}`. Brand tabs first (each summary row points to
    its campaign's total), then the two summaries. A campaign of several brands goes to its first brand's tab."""
    por_marca: dict[str, list[dict]] = defaultdict(list)
    for c in campanas:
        por_marca[c["marcas"][0]].append(c)
    marcas = {marca: _tab_marca(marca, por_marca[marca]) for marca in sorted(por_marca)}
    resumen = _resumen("Sell-in y sell-out · Campañas por fecha de cierre", campanas, marcas, corte, True)
    de_rodo = [c for c in campanas if c["marcas"][0] not in RODO_SIN_MARCAS]
    rodo = _resumen("Resumen Rodo · Fondos por campaña", de_rodo, marcas, corte, False)
    _pendientes(rodo, de_rodo)
    return {"resumen": resumen, "rodo": rodo, "marcas": marcas}


# --- writing the sheet -------------------------------------------------------------------------------------------


def _celda(v: Any) -> Any:
    """USER_ENTERED keeps this module's formulas and numbers; every other string is literal, a leading '=' included
    (a SKU keeps its leading zeros, a tactical named "=..." is not run); a date becomes DATE() so the locale cannot
    swap d/m. Formulas use the es_MX separator (,)."""
    if isinstance(v, date):
        return f"=DATE({v.year},{v.month},{v.day})"
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, Formula):
        return str(v)
    if isinstance(v, str) and v:
        return "'" + v
    return "" if v is None else v


def _literal(filas: list[list]) -> list[list]:
    return [[_celda(v) for v in fila] for fila in filas]


def _rgb(h: str) -> dict:
    return {"red": int(h[1:3], 16) / 255, "green": int(h[3:5], 16) / 255, "blue": int(h[5:7], 16) / 255}


def _estilo(g: int, r0: int, r1: int, c1: int, bg=None, fg=None, bold=None, size=None) -> dict:
    uf: dict = {"textFormat": {}}
    campos = []
    if bg:
        uf["backgroundColor"] = _rgb(bg)
        campos.append("userEnteredFormat.backgroundColor")
    if fg:
        uf["textFormat"]["foregroundColor"] = _rgb(fg)
        campos.append("userEnteredFormat.textFormat.foregroundColor")
    if bold is not None:
        uf["textFormat"]["bold"] = bold
        campos.append("userEnteredFormat.textFormat.bold")
    if size:
        uf["textFormat"]["fontSize"] = size
        campos.append("userEnteredFormat.textFormat.fontSize")
    rango = {"sheetId": g, "startRowIndex": r0 - 1, "endRowIndex": r1, "startColumnIndex": 0, "endColumnIndex": c1}
    return {"repeatCell": {"range": rango, "cell": {"userEnteredFormat": uf}, "fields": ",".join(campos)}}


def _pintar(g: int, fila: int, col: int) -> dict:
    rango = {
        "sheetId": g,
        "startRowIndex": fila - 1,
        "endRowIndex": fila,
        "startColumnIndex": col,
        "endColumnIndex": col + 1,
    }
    return {
        "repeatCell": {
            "range": rango,
            "cell": {"userEnteredFormat": {"backgroundColor": _rgb(VERDE_VERIFICADO)}},
            "fields": "userEnteredFormat.backgroundColor",
        }
    }


def _numero_formato(g: int, r0: int, r1: int, c0: int, c1: int, tipo: str, patron: str) -> dict:
    rango = {"sheetId": g, "startRowIndex": r0 - 1, "endRowIndex": r1, "startColumnIndex": c0, "endColumnIndex": c1}
    return {
        "repeatCell": {
            "range": rango,
            "cell": {"userEnteredFormat": {"numberFormat": {"type": tipo, "pattern": patron}}},
            "fields": "userEnteredFormat.numberFormat",
        }
    }


def _grilla(g: int, congeladas: int, anchos: list[int], altos: dict[int, int]) -> list[dict]:
    out = [
        {
            "updateSheetProperties": {
                "properties": {"sheetId": g, "gridProperties": {"frozenRowCount": congeladas, "hideGridlines": True}},
                "fields": "gridProperties.frozenRowCount,gridProperties.hideGridlines",
            }
        },
        {
            "repeatCell": {
                "range": {"sheetId": g},
                "cell": {"userEnteredFormat": {"textFormat": {"fontFamily": "Carlito"}}},
                "fields": "userEnteredFormat.textFormat.fontFamily",
            }
        },
        {
            "updateDimensionProperties": {
                "range": {"sheetId": g, "dimension": "ROWS", "startIndex": 0},
                "properties": {"pixelSize": 20},
                "fields": "pixelSize",
            }
        },
    ]
    for i, w in enumerate(anchos):
        out.append(
            {
                "updateDimensionProperties": {
                    "range": {"sheetId": g, "dimension": "COLUMNS", "startIndex": i, "endIndex": i + 1},
                    "properties": {"pixelSize": w},
                    "fields": "pixelSize",
                }
            }
        )
    for fila, h in altos.items():
        out.append(
            {
                "updateDimensionProperties": {
                    "range": {"sheetId": g, "dimension": "ROWS", "startIndex": fila - 1, "endIndex": fila},
                    "properties": {"pixelSize": h},
                    "fields": "pixelSize",
                }
            }
        )
    return out


def _filtro(g: int, ultima: int, ancho: int) -> dict:
    rango = {"sheetId": g, "startRowIndex": 2, "endRowIndex": ultima, "startColumnIndex": 0, "endColumnIndex": ancho}
    return {"setBasicFilter": {"filter": {"range": rango}}}


def formatos(libro: dict, hoja: dict[str, int]) -> list[dict]:
    """The format requests, copied from Ale's sheet (direct cell formats only: no tables, banding or validation)."""
    req: list[dict] = []
    resumen, rodo = libro["resumen"], libro["rodo"]

    g, n, ancho = hoja[RESUMEN], len(resumen["filas"]), resumen["ancho"]
    req += _grilla(g, 3, [152, 165, 510, 140, 110, 155, 155, 100, 140, 161, 105], {1: 37, 3: 33})
    req += [
        _estilo(g, 1, 1, ancho, "#14474c", "#ffffff", True),
        _estilo(g, 2, 2, ancho, "#d3eae5", "#14474c", True),
        _estilo(g, 3, 3, ancho, "#14474c", "#ffffff", True),
    ]
    req += [_estilo(g, f, f, ancho, "#d3eae5", "#14474c", True) for f in resumen["bandas"]]
    req.append(_numero_formato(g, 5, n, 0, 2, "DATE", "dd/mm/yyyy"))
    req.append(_numero_formato(g, 2, n, 5, 7, "NUMBER", "#,##0.00"))
    req.append(_filtro(g, resumen["ultima_dato"], ancho))

    # "resumen rodo": Ale's dark tab, white text at 14.
    g, n, ancho = hoja[RODO], len(rodo["filas"]), rodo["ancho"]
    req += _grilla(g, 3, [210, 195, 700, 260, 190, 195, 195, 105, 250, 140], {1: 37, 3: 33})
    req.append(_estilo(g, 1, max(n, 1), columnas(rodo), "#000000", "#ffffff", False, 14))
    req += [_estilo(g, f, f, ancho, bold=True) for f in [1, 2, 3, *rodo["bandas"]]]
    req.append(_numero_formato(g, 5, rodo["nota"], 0, 2, "DATE", "dd/mm/yyyy"))
    req.append(_numero_formato(g, 2, rodo["nota"], 5, 7, "NUMBER", "#,##0.00"))
    req.append(_numero_formato(g, rodo["tablas"][0], n, 1, columnas(rodo), "NUMBER", "#,##0.00"))
    req.append(_filtro(g, rodo["ultima_dato"], ancho))

    for marca, m in libro["marcas"].items():
        g, nf = hoja[marca], len(m["filas"])
        req += _grilla(g, 2, [165, 570, 105, 170, 145, 145, 120, 130, 125, 90, 150], {1: 37})
        req += [
            _estilo(g, 1, 1, 11, "#18464d", "#ffffff", True, 13),
            _estilo(g, 2, 2, 11, "#18464d", "#ffffff", True, 10),
            _estilo(g, 3, nf, 11, size=10),
        ]
        for f, tipo in m["tipos"].items():
            req.append(_estilo(g, f, f, 11, "#daede7" if tipo == "campana" else "#e9eff2", "#18464d", True))
            if tipo == "campana":
                req.append(_numero_formato(g, f, f, 0, 1, "DATE", "yyyy-mm-dd"))
        req.append(_numero_formato(g, 4, nf, 4, 6, "NUMBER", "#,##0.00"))
        req.append(_numero_formato(g, 4, nf, 7, 8, "NUMBER", "#,##0.00"))

    # Verified payments last, over the row colours: only the payment cell turns green.
    req += [_pintar(hoja[RESUMEN], f, COL_PAGADA) for f in resumen["verificadas"]]
    req += [_pintar(hoja[RODO], f, COL_PAGADA) for f in rodo["verificadas"]]
    for marca, m in libro["marcas"].items():
        req += [_pintar(hoja[marca], f, COL_PAGO_MARCA) for f in m["verificadas"]]
    return req


def _enlazar(tab: dict, hoja: dict[str, int]) -> None:
    for fila, marca, destino, nombre in tab["links"]:
        tab["filas"][fila - 1][2] = Formula(
            f'=HYPERLINK("#gid={hoja[marca]}&range=A{destino}","{nombre.replace(chr(34), chr(39))}")'
        )


def escribir(sh: Any, libro: dict, rnd: Optional[random.Random] = None) -> None:
    """Rebuilds the gspread spreadsheet `sh` with `libro`: drops every tab, writes the summaries and one tab per brand,
    then formats them. es_MX locale like Ale's sheet (its ',' is the formula separator used here)."""
    rnd = rnd or random.Random()
    viejas = sh.worksheets()
    usados = {w.id for w in viejas}
    titulos = [(RESUMEN, libro["resumen"]), (RODO, libro["rodo"])] + list(libro["marcas"].items())
    nuevos: list[int] = []
    while len(nuevos) < len(titulos) + 1:
        gid = rnd.randint(10_000_000, 2_000_000_000)
        if gid not in usados:
            usados.add(gid)
            nuevos.append(gid)
    tmp, ids = nuevos[0], nuevos[1:]
    # One batch (60 writes/minute): drop the old tabs through a temporary one (a sheet can never have zero tabs).
    sh.batch_update(
        {
            "requests": [
                {"updateSpreadsheetProperties": {"properties": {"locale": "es_MX"}, "fields": "locale"}},
                {"addSheet": {"properties": {"sheetId": tmp, "title": f"_tmp{tmp}"}}},
            ]
            + [{"deleteSheet": {"sheetId": w.id}} for w in viejas]
            + [
                {
                    "addSheet": {
                        "properties": {
                            "sheetId": gid,
                            "title": titulo_hoja(titulo),
                            "index": i,
                            "gridProperties": {
                                "rowCount": max(len(tab["filas"]) + 5, 50),
                                "columnCount": columnas(tab),
                            },
                        }
                    }
                }
                for i, ((titulo, tab), gid) in enumerate(zip(titulos, ids))
            ]
            + [{"deleteSheet": {"sheetId": tmp}}]
        }
    )
    hoja = {titulo: gid for (titulo, _), gid in zip(titulos, ids)}
    _enlazar(libro["resumen"], hoja)
    _enlazar(libro["rodo"], hoja)
    sh.values_batch_update(
        {
            "valueInputOption": "USER_ENTERED",
            "data": [{"range": f"{ref_hoja(titulo)}!A1", "values": _literal(tab["filas"])} for titulo, tab in titulos],
        }
    )
    req = formatos(libro, hoja)
    for i in range(0, len(req), 400):
        sh.batch_update({"requests": req[i : i + 400]})
