"""One entry per kind of change (`accion`): how a row is planned from the AI's arguments, how its live value is
re-checked right before writing (and before an undo), how it is applied through the real endpoint, and how it is
undone.

A row is a plain dict (stored in the plan as JSON):
    objetivo, objetivo_label, accion, antes, despues (flat scalars), estado (lista | bloqueada), detalle,
    cambios_pct (price changes, %), markup_previsto (%), datos (what `apply` sends; internal).
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from app.mcp import promo_pick, tools
from app.mcp.write import guards, live, restore, tienda
from app.mcp.write.context import WriteContext, in_db
from app.services.ml_promotions_pricing import precio_de_oferta

OK = "ok"
RECHAZADA = "rechazada"
BLOQUEADA = "bloqueada"
AMBIGUA = "ambigua"
ERROR = "error"
DENEGADA = "denegada"
RESULTADOS = (OK, RECHAZADA, BLOQUEADA, AMBIGUA, ERROR, DENEGADA)

# ML sets the offer price of these types: we send the price we saw (`precio_visto`) and the endpoint refuses if
# it moved. The others take our `deal_price`.
SMART_LIKE = {"SMART", "PRE_NEGOTIATED", "PRICE_MATCHING"}
APPLIED_STATUSES = ("started", "pending")

logger = logging.getLogger(__name__)

Outcome = tuple[str, str | None, dict[str, Any] | None]  # resultado, detalle, despues read back (or None)


def new_row(accion: str, objetivo: str, label: str | None = None) -> dict[str, Any]:
    return {
        "objetivo": str(objetivo)[:64],
        "objetivo_label": label[:255] if label else None,
        "accion": accion,
        "antes": {},
        "despues": {},
        "estado": guards.ESTADO_LISTA,
        "detalle": None,
        "cambios_pct": None,
        "markup_previsto": None,
        "datos": {},
    }


# What to do when a price cannot be calculated (this is not a limit: there is no price to write).
_REVISAR = "Revisá que el producto tenga costo, IVA y comisión cargados, y probá con otro markup"
_SIN_COSTO = (
    "sin_costo: el producto no tiene costo en pesos y sin costo no hay precio. Cargá el costo y volvé a planear"
)

_SIN_IVA = (
    "sin_iva: el producto no tiene IVA cargado y sin IVA no se puede calcular el precio. Cargalo y volvé a planear"
)


# An endpoint's own "the price moved" answer, treated like the live re-check (the apply returns a fresh plan).
PRECIO_CAMBIO = "el precio cambió desde el plan"


async def _bloquear_sin_iva(row: dict[str, Any], item_id: int) -> bool:
    """Block a price row of a product without VAT: its save is refused, so the plan says it before the yes."""
    if await in_db(live.tiene_iva, item_id):
        return False
    guards.block(row, _SIN_IVA)
    return True


async def _markup_de_lista(ctx: WriteContext, row: dict[str, Any], item_id: int, precio: float, lista: int) -> None:
    """The row's markup at `precio`. Unknown is only a warning, except without a commission: the save refuses it."""
    try:
        row["markup_previsto"] = await live.markup_lista(ctx, item_id, precio, lista)
    except tools.ToolCallError:
        if not await in_db(live.tiene_comision, item_id, lista):
            guards.block(
                row,
                "sin_comision: no hay comisión configurada para ese producto en esa lista. Cargala en comisiones y "
                "volvé a planear",
            )


async def _avisar_primera_clasica(row: dict[str, Any], item_id: int) -> None:
    guards.warn(row, f"{guards.AVISO_PRIMERA}: no tenía precio Clásica")
    dias = await in_db(tienda.dias_sin_stock, item_id)
    if dias is not None:
        guards.warn(
            row,
            f"borrado_automatico: el producto lleva {dias} días o más sin stock y la regla de borrado automático puede "
            "llevarse esta Clásica en su próxima pasada",
        )


def _avisar_markup_distinto(row: dict[str, Any], pedido: float) -> None:
    real = row.get("markup_previsto")
    if real is not None and abs(real - pedido) > 1:
        guards.warn(row, f"markup_distinto: se pidió {pedido:g}% y el cálculo de la app llega a {real:.2f}%")


def _pesos(valor: float | None) -> str:
    return "sin precio" if valor is None else f"{valor:.2f}".removesuffix(".00")


async def _tambien_cambia(row: dict[str, Any], markup_objetivo: float | None = None) -> None:
    """One line with what the save moves along with the list price: its cuotas and, with the Clásica, the Web
    Transferencia that follows it. It only informs: when it cannot be computed the plan stays, and says so."""
    item_id, lista, precio = row["datos"]["item_id"], row["despues"]["lista"], row["despues"]["precio"]
    try:
        cuotas = await in_db(live.cuotas_previstas, item_id, lista, precio, markup_objetivo)
        web = await in_db(live.web_que_sigue, item_id, precio) if lista == "web" else None
    except Exception:  # noqa: BLE001 - informative only; the log has the trace
        logger.exception("MCP write plan: cuotas and web price of item %s not previewed", item_id)
        row["tambien_cambia"] = "no se pudo calcular cómo quedan las cuotas y la Web Transferencia"
        return
    partes = [
        f"{cuota}: {_pesos(row['antes'].get(f'cuota_{cuota}'))} → {_pesos(valor)}"
        for cuota, valor in cuotas.items()
        if not same_money(row["antes"].get(f"cuota_{cuota}"), valor)
    ]
    textos = [f"cuotas {', '.join(partes)}"] if partes else []
    if web is not None and not same_money(*web):
        textos.append(f"Web Transferencia: {_pesos(web[0])} → {_pesos(web[1])}")
    if textos:
        row["tambien_cambia"] = "; ".join(textos)


def is_first_clasica(row: dict[str, Any]) -> bool:
    """A ready row that gives a product its first Clásica, by any tool: it needs mcp.aprobar_primera_clasica."""
    datos = row.get("datos") or {}
    if row["estado"] != guards.ESTADO_LISTA or row.get("accion_id"):  # an undo row restores, it never loads
        return False
    if row["accion"] == PRIMERA_CLASICA:
        return True
    return row["accion"] == "precio_lista" and datos["lista_tipo"] == "web" and row["antes"].get("precio") is None


def same_money(a: Any, b: Any) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return round(float(a) * 100) == round(float(b) * 100)


def http_outcome(status: int, body: Any, ok_detail: str | None = None) -> Outcome:
    """Default mapping of an endpoint answer to a row result."""
    detail = live.body_detail(body)
    if status in (200, 201, 204):
        return OK, ok_detail, None
    if status == 202:
        return AMBIGUA, detail or "no se sabe si ML aplicó el cambio: se vuelve a consultar", None
    if status in (401, 403):
        return DENEGADA, detail or "la app negó el permiso", None
    if status in (400, 404, 409, 422):
        return RECHAZADA, detail or f"la app rechazó el cambio ({status})", None
    return ERROR, detail or f"error de la app ({status})", None


# ---------------------------------------------------------------- promos


def _find_promo(promos: list[dict[str, Any]], promotion_id: str, promotion_type: str) -> dict[str, Any] | None:
    for promo in promos:
        if str(promo.get("promotion_id")) == str(promotion_id) and promo.get("promotion_type") == promotion_type:
            return promo
    return None


def _offer_price(promo: dict[str, Any], promotion_type: str, deal_price: Any) -> float | None:
    if promotion_type in SMART_LIKE:
        return precio_de_oferta(promo)
    if deal_price is not None:
        return float(deal_price)
    return promo_pick.finite_or_none(promo.get("suggested_discounted_price")) or promo_pick.promo_display_price(promo)


async def plan_promo_aplicar(ctx: WriteContext, item: dict[str, Any]) -> dict[str, Any]:
    mla, pid, ptype = str(item["mla"]), str(item["promotion_id"]), str(item["promotion_type"])
    row = new_row("promo_aplicar", mla, mla)
    row["datos"] = {"mla": mla, "promotion_id": pid, "promotion_type": ptype}
    if ptype == "LIGHTNING":
        guards.block(row, "no_soportada: las ofertas relámpago (LIGHTNING) necesitan stock: aplicalas desde la app")
        return row
    if ptype in SMART_LIKE and item.get("deal_price") is not None:
        guards.block(row, f"deal_price: ML fija el precio de {ptype}; no se puede elegir")
        return row
    try:
        promos = await live.promos(ctx, mla)
    except tools.ToolCallError as exc:
        guards.block(row, f"lectura: {exc}")
        return row
    promo = _find_promo(promos, pid, ptype)
    if promo is None:
        guards.block(row, "promo_no_disponible: ML no ofrece esa promo para la publicación")
        return row
    row["objetivo_label"] = f"{mla} - {promo_pick.promo_name(promo) or pid}"[:255]
    if promo_pick._status_text(promo) != "candidate":
        guards.block(row, f"no_candidata: la promo está {promo_pick._status_text(promo)}, no como candidata")
        return row
    precio = _offer_price(promo, ptype, item.get("deal_price"))
    if precio is None or precio <= 0:
        guards.block(row, "sin_precio: no se pudo resolver el precio de la promo")
        return row
    current = promo_pick.baseline_promo(promos)
    row["antes"] = {
        "promotion_id": current.get("promotion_id") if current else None,
        "promotion_type": current.get("promotion_type") if current else None,
        # Without a promo applied, the price of now is the publication's own.
        "precio": promo_pick.promo_display_price(current or {})
        or promo_pick.finite_or_none(promo.get("original_price")),
    }
    row["despues"] = {"promotion_id": pid, "promotion_type": ptype, "precio": precio}
    row["cambios_pct"] = [guards.pct_change(row["antes"]["precio"], precio)]
    row["datos"]["precio"] = precio
    if ptype in SMART_LIKE:
        markup = promo.get("markup_sell_in_out")
        row["markup_previsto"] = markup if markup is not None else promo.get("nuestro_markup")
    else:
        try:
            row["markup_previsto"] = await live.markup_promo_precio(ctx, mla, precio)
        except tools.ToolCallError:
            row["markup_previsto"] = None
    return row


async def _live_promo(ctx: WriteContext, datos: dict[str, Any]) -> dict[str, Any] | None:
    return _find_promo(await live.promos(ctx, datos["mla"]), datos["promotion_id"], datos["promotion_type"])


async def check_promo_aplicar(ctx: WriteContext, row: dict[str, Any], desde: str) -> str | None:
    datos = row["datos"]
    promo = await _live_promo(ctx, datos)
    if promo is None or promo_pick._status_text(promo) != "candidate":
        return "ML ya no ofrece esa promo"
    if datos["promotion_type"] in SMART_LIKE and not same_money(precio_de_oferta(promo), datos.get("precio")):
        return f"el precio cambió desde {desde}"
    return None


async def apply_promo_aplicar(ctx: WriteContext, row: dict[str, Any]) -> Outcome:
    datos = row["datos"]
    body: dict[str, Any] = {
        "promotion_id": datos["promotion_id"],
        "promotion_type": datos["promotion_type"],
        "markup_visto": row.get("markup_previsto"),
    }
    if datos["promotion_type"] in SMART_LIKE:
        body["precio_visto"] = datos["precio"]
    else:
        body["deal_price"] = datos["precio"]
    path = f"/api/promociones/item/{tools._path_value('mla', datos['mla'])}"
    status, resp = await live.write(ctx, "POST", path, body=body)
    if status == 200 and isinstance(resp, dict) and resp.get("status") == "reconciled_not_applied":
        return RECHAZADA, "ML no aplicó la promo", None
    if status == 409 and isinstance(resp, dict) and isinstance(resp.get("detail"), dict):
        if resp["detail"].get("status") == "rejected_price_changed":
            return RECHAZADA, PRECIO_CAMBIO, None
    return http_outcome(status, resp)


async def plan_promo_quitar(ctx: WriteContext, item: dict[str, Any]) -> dict[str, Any]:
    mla, pid, ptype = str(item["mla"]), str(item["promotion_id"]), str(item["promotion_type"])
    row = new_row("promo_quitar", mla, mla)
    row["datos"] = {"mla": mla, "promotion_id": pid, "promotion_type": ptype}
    try:
        promos = await live.promos(ctx, mla)
    except tools.ToolCallError as exc:
        guards.block(row, f"lectura: {exc}")
        return row
    promo = _find_promo(promos, pid, ptype)
    if promo is None or promo_pick._status_text(promo) not in APPLIED_STATUSES:
        guards.block(row, "no_aplicada: esa promo no está aplicada en la publicación")
        return row
    row["objetivo_label"] = f"{mla} - {promo_pick.promo_name(promo) or pid}"[:255]
    original = promo_pick.finite_or_none(promo.get("original_price"))
    row["antes"] = {"promotion_id": pid, "promotion_type": ptype, "precio": promo_pick.promo_display_price(promo)}
    row["despues"] = {"promotion_id": None, "promotion_type": None, "precio": original}
    row["cambios_pct"] = [guards.pct_change(row["antes"]["precio"], original)]
    if original:
        try:
            row["markup_previsto"] = await live.markup_promo_precio(ctx, mla, original)
        except tools.ToolCallError:
            row["markup_previsto"] = None
    return row


async def check_promo_quitar(ctx: WriteContext, row: dict[str, Any], desde: str) -> str | None:
    promo = await _live_promo(ctx, row["datos"])
    if promo is None or promo_pick._status_text(promo) not in APPLIED_STATUSES:
        return f"la promo ya no está aplicada (cambió desde {desde})"
    return None


async def apply_promo_quitar(ctx: WriteContext, row: dict[str, Any]) -> Outcome:
    datos = row["datos"]
    path = f"/api/promociones/item/{tools._path_value('mla', datos['mla'])}"
    params = {"promotion_type": datos["promotion_type"], "promotion_id": datos["promotion_id"]}
    status, resp = await live.write(ctx, "DELETE", path, params=params)
    if status == 200 and isinstance(resp, dict) and resp.get("status") == "reconciled_not_applied":
        return RECHAZADA, "ML no quitó la promo", None
    return http_outcome(status, resp)


# ---------------------------------------------------------------- pause / activate

_FROM = {"paused": "active", "active": "paused"}
ESTADO_ACCION = {"paused": "estado_pausar", "active": "estado_activar"}


async def plan_estado(ctx: WriteContext, item_ids: list[str], target: str) -> list[dict[str, Any]]:
    current = await in_db(live.estados, list(item_ids))
    rows = []
    for mla in item_ids:
        row = new_row(ESTADO_ACCION[target], mla, mla)
        row["datos"] = {"item_id": mla, "status": target}
        status = current.get(mla)
        row["antes"], row["despues"] = {"estado": status}, {"estado": target}
        if status is None:
            guards.block(row, "estado_desconocido: no se pudo leer el estado de la publicación")
        elif status == target:
            guards.block(row, f"sin_cambio: la publicación ya está {target}")
        elif status != _FROM[target]:
            guards.block(row, f"no_elegible: una publicación {status} no se puede pasar a {target}")
        rows.append(row)
    return rows


async def check_estado(ctx: WriteContext, row: dict[str, Any], desde: str) -> str | None:
    current = (await in_db(live.estados, [row["objetivo"]])).get(row["objetivo"])
    if current != row["antes"].get("estado"):
        return f"el estado cambió desde {desde} (ahora: {current or 'desconocido'})"
    return None


async def apply_estado(ctx: WriteContext, row: dict[str, Any]) -> Outcome:
    datos = row["datos"]
    path = f"/api/ml-publications/items/{tools._path_value('item_id', datos['item_id'])}/status"
    status, resp = await live.write(ctx, "POST", path, body={"status": datos["status"]})
    if status == 503:
        return ERROR, live.body_detail(resp) or "el cambio no llegó a ML", None
    ok_detail = "ya estaba en ese estado" if isinstance(resp, dict) and resp.get("status") == "unchanged" else None
    return http_outcome(status, resp, ok_detail)


# ---------------------------------------------------------------- list prices and cuotas


async def plan_precio_lista(ctx: WriteContext, item: dict[str, Any], lista: str) -> dict[str, Any]:
    item_id, precio = int(item["item_id"]), float(item["precio"])
    label = await in_db(live.producto_label, item_id)
    row = new_row("precio_lista", str(item_id), label)
    row["datos"] = {"item_id": item_id, "lista_tipo": lista, "precio": precio, "recalcular_cuotas": True}
    if precio <= 0:
        guards.block(row, "precio_invalido: el precio debe ser mayor a 0")
        return row
    if label is None:
        guards.block(row, "sin_producto: el producto no existe. Revisá el item_id")
        return row
    if await _bloquear_sin_iva(row, item_id):
        return row
    snapshot = await in_db(live.list_snapshot, item_id, lista) or live.empty_snapshot(lista)
    row["antes"], row["despues"] = snapshot, {"lista": lista, "precio": precio}
    if snapshot["precio"] is not None:
        row["cambios_pct"] = [guards.pct_change(snapshot["precio"], precio)]
    elif lista == "web":
        row["despues"]["costo"] = await in_db(tienda.costo_ars, item_id)
        await _avisar_primera_clasica(row, item_id)
    else:
        guards.warn(row, f"{guards.AVISO_PRIMERA}: no tenía precio PVP")
    await _markup_de_lista(ctx, row, item_id, precio, live.PRICELIST_CLASICA[lista])
    await _tambien_cambia(row)
    return row


def _restores_no_clasica(row: dict[str, Any]) -> bool:
    """The undo of a first Clásica loaded with the list price tool."""
    datos = row["datos"]
    return datos["lista_tipo"] == "web" and datos["precio"] is None


def _lista_movida(row: dict[str, Any], snapshot: dict[str, Any] | None, desde: str) -> str | None:
    """Why the list of an undo row is not the one the action left, or None. The cuotas too: the undo writes them, and
    must not erase one somebody edited since."""
    actual = snapshot or live.empty_snapshot("web")
    if not same_money(actual["precio"], row["antes"].get("precio")):
        return f"el precio cambió desde {desde}"
    movidas = [
        f"{cuota} cuotas: ahora {_pesos(actual[key])}"
        for cuota in live.CUOTAS
        if (key := f"cuota_{cuota}") in row["antes"] and not same_money(actual[key], row["antes"][key])
    ]
    return f"las cuotas cambiaron desde {desde} ({', '.join(movidas)}): no se pisan" if movidas else None


async def check_precio_lista(ctx: WriteContext, row: dict[str, Any], desde: str) -> str | None:
    snapshot = await in_db(live.list_snapshot, row["datos"]["item_id"], row["datos"]["lista_tipo"])
    if "cuotas" in row["datos"]:  # only an undo row carries the cuotas to put back
        return _lista_movida(row, snapshot, desde)
    if not same_money((snapshot or {}).get("precio"), row["antes"].get("precio")):
        return f"el precio cambió desde {desde}"
    return None


_MOTIVO_WEB = {
    "sin_costo": "el producto no tiene costo",
    "sin_iva": "el producto no tiene IVA cargado",
    "sin_comision_clasica": "falta la comisión de la lista Clásica",
    "sin_porcentaje": "el producto no tiene % de Web Transferencia",
    "sin_precio_valido": "con su % el precio queda en 0 o menos",
}


async def _web_no_recalculada(item_id: int) -> str | None:
    """What an undo of a Clásica says when the Web Transferencia that follows it could not be recomputed. The undo is
    already written: a failure here never turns it into an error."""
    try:
        pendiente = await in_db(live.web_sin_recalcular, item_id)
    except Exception:  # noqa: BLE001 - informative only; the log has the trace
        logger.exception("MCP undo: following web price of item %s not checked", item_id)
        return "no se pudo comprobar si la Web Transferencia que sigue a la Clásica se recalculó"
    if pendiente is None:
        return None
    motivo, precio = pendiente
    queda = "sigue sin precio" if precio is None else f"quedó en {_pesos(precio)}"
    return f"la Web Transferencia que sigue a la Clásica no se recalculó y {queda}: {_MOTIVO_WEB.get(motivo, motivo)}"


async def apply_precio_lista(ctx: WriteContext, row: dict[str, Any]) -> Outcome:
    datos = row["datos"]
    if _restores_no_clasica(row):
        return await _restore_clasica(ctx, datos["item_id"], row["despues"])
    params = {
        "item_id": datos["item_id"],
        "precio": datos["precio"] or 0,  # 0 erases the list (undo of a first PVP load)
        "recalcular_cuotas": "true" if datos.get("recalcular_cuotas", True) else "false",
        "lista_tipo": datos["lista_tipo"],
    }
    status, resp = await live.write(ctx, "POST", "/api/precios/set-rapido", params=params)
    result = http_outcome(status, resp)
    if result[0] != OK:
        return result
    # Undo of a list price: the cuotas that differ go back to their snapshot too (None erases that cuota, as it was).
    current = await in_db(live.list_snapshot, datos["item_id"], datos["lista_tipo"]) or {}
    for cuota, value in (datos.get("cuotas") or {}).items():
        if same_money(current.get(f"cuota_{cuota}"), value):
            continue
        status, resp = await live.write(
            ctx,
            "POST",
            "/api/precios/set-cuota",
            params={
                "item_id": datos["item_id"],
                "tipo_cuota": cuota,
                "precio": value or 0,
                "lista_tipo": datos["lista_tipo"],
            },
        )
        if status != 200:
            return ERROR, f"precio restaurado pero la cuota {cuota} no: {live.body_detail(resp) or status}", None
    # Only an undo row carries the cuotas to put back.
    aviso = await _web_no_recalculada(datos["item_id"]) if "cuotas" in datos and datos["lista_tipo"] == "web" else None
    return OK, aviso, await in_db(live.list_snapshot, datos["item_id"], datos["lista_tipo"])


def _cuota_objetivo(item_id: int, lista: str, cuota: str) -> str:
    return f"{item_id}:{lista}:{cuota}"


async def plan_precio_cuota(ctx: WriteContext, item: dict[str, Any], lista: str) -> dict[str, Any]:
    item_id, cuota, precio = int(item["item_id"]), str(item["tipo_cuota"]), float(item["precio"])
    label = await in_db(live.producto_label, item_id)
    row = new_row("precio_cuota", _cuota_objetivo(item_id, lista, cuota), f"{label or item_id} ({cuota} cuotas)")
    row["datos"] = {"item_id": item_id, "lista_tipo": lista, "tipo_cuota": cuota, "precio": precio}
    if precio <= 0:
        guards.block(row, "precio_invalido: el precio debe ser mayor a 0")
        return row
    snapshot = await in_db(live.list_snapshot, item_id, lista) or {}
    actual = snapshot.get(f"cuota_{cuota}")
    if label is None:
        guards.block(row, "sin_producto: el producto no existe. Revisá el item_id")
        return row
    if await _bloquear_sin_iva(row, item_id):
        return row
    row["antes"] = {"lista": lista, "cuota": cuota, "precio": actual}
    row["despues"] = {"lista": lista, "cuota": cuota, "precio": precio}
    if actual is not None:
        row["cambios_pct"] = [guards.pct_change(actual, precio)]
    else:
        guards.warn(row, f"{guards.AVISO_PRIMERA}: no tenía precio en esa cuota")
    await _markup_de_lista(ctx, row, item_id, precio, live.PRICELIST_CUOTA[lista][cuota])
    return row


async def check_precio_cuota(ctx: WriteContext, row: dict[str, Any], desde: str) -> str | None:
    datos = row["datos"]
    snapshot = await in_db(live.list_snapshot, datos["item_id"], datos["lista_tipo"]) or {}
    if not same_money(snapshot.get(f"cuota_{datos['tipo_cuota']}"), row["antes"].get("precio")):
        return f"el precio cambió desde {desde}"
    return None


async def apply_precio_cuota(ctx: WriteContext, row: dict[str, Any]) -> Outcome:
    datos = row["datos"]
    params = {
        "item_id": datos["item_id"],
        "tipo_cuota": datos["tipo_cuota"],
        "precio": datos["precio"] or 0,  # 0 erases the cuota (undo of a first load)
        "lista_tipo": datos["lista_tipo"],
    }
    status, resp = await live.write(ctx, "POST", "/api/precios/set-cuota", params=params)
    return http_outcome(status, resp)


async def plan_markup_masivo(ctx: WriteContext, item_id: int, markup: float) -> dict[str, Any]:
    """A product without a Clásica gets its first one, at the same markup."""
    label = await in_db(live.producto_label, item_id)
    snapshot = await in_db(live.list_snapshot, item_id, "web")
    if not snapshot or snapshot.get("precio") is None:
        return await plan_primera_clasica(ctx, {"item_id": item_id, "markup": markup})
    row = new_row("precio_markup_masivo", str(item_id), label)
    if await _bloquear_sin_iva(row, item_id):
        return row
    predicted = await in_db(live.precio_por_markup, item_id, markup)
    row["datos"] = {"item_id": item_id, "lista_tipo": "web", "markup_objetivo": markup, "precio_previsto": predicted}
    if predicted is None or predicted <= 0:
        guards.block(row, f"sin_calculo: no se pudo calcular el precio para ese markup. {_REVISAR}")
        return row
    row["antes"], row["despues"] = snapshot, {"lista": "web", "precio": predicted}
    row["cambios_pct"] = [guards.pct_change(snapshot["precio"], predicted)]
    await _markup_de_lista(ctx, row, item_id, predicted, live.PRICELIST_CLASICA["web"])
    await _tambien_cambia(row, markup)
    _avisar_markup_distinto(row, markup)
    return row


async def check_markup_masivo(ctx: WriteContext, row: dict[str, Any], desde: str) -> str | None:
    datos = row["datos"]
    problem = await check_precio_lista(ctx, row, desde)
    if problem:
        return problem
    predicted = await in_db(live.precio_por_markup, datos["item_id"], datos["markup_objetivo"])
    if not same_money(predicted, datos["precio_previsto"]):
        return f"el precio previsto cambió desde {desde} (costo o comisión distintos)"
    return None


async def apply_markup_masivo(ctx: WriteContext, row: dict[str, Any]) -> Outcome:
    datos = row["datos"]
    body = {
        "markup_objetivo": datos["markup_objetivo"],
        "pricelist_id": live.PRICELIST_CLASICA["web"],
        "recalcular_cuotas": True,
        "item_ids": [datos["item_id"]],
    }
    status, resp = await live.write(ctx, "POST", "/api/precios/aplicar-markup-masivo", body=body)
    if status != 200:
        return http_outcome(status, resp)
    results = (resp or {}).get("resultados") or [{}]
    if not results[0].get("ok"):
        return RECHAZADA, results[0].get("error") or "la app no aplicó el markup", None
    return OK, None, await in_db(live.list_snapshot, datos["item_id"], "web")


# ---------------------------------------------------------------- mayorista (PxQ)


def _tramo_key(cantidad: int) -> str:
    return f"tramo_{cantidad}"


async def plan_mayorista(ctx: WriteContext, mla: str, wanted: list[dict[str, Any]]) -> dict[str, Any]:
    row = new_row("precio_mayorista", mla, mla)
    current = {t["cantidad_minima"]: t for t in await in_db(live.tramos, mla)}
    tramos, antes, despues, pcts = [], {}, {}, []
    for tramo in wanted:
        cantidad, precio = int(tramo["cantidad_minima"]), float(tramo["precio_unitario"])
        existing = current.get(cantidad)
        if existing is None:
            guards.block(
                row, f"tramo_inexistente: no hay tramo de {cantidad} unidades (solo se cambian los existentes)"
            )
            return row
        if precio <= 0:
            guards.block(row, "precio_invalido: el precio debe ser mayor a 0")
            return row
        tramos.append({"tier_id": existing["id"], "cantidad_minima": cantidad, "precio": precio})
        antes[_tramo_key(cantidad)] = existing["precio_unitario"]
        despues[_tramo_key(cantidad)] = precio
        pcts.append(guards.pct_change(existing["precio_unitario"], precio))
    row["datos"] = {"mla": mla, "tramos": tramos}
    row["antes"], row["despues"] = antes, despues
    row["cambios_pct"] = [p for p in pcts if p is not None] or None
    row["markup_previsto"] = await _markup_tramos(mla, tramos)
    if row["markup_previsto"] is None:
        # The sync takes "publish without markup" for the whole publication, not per tier.
        pedidos = {t["tier_id"] for t in tramos}
        otros = [
            f"{cantidad} u. a {t['precio_unitario']:g}"
            for cantidad, t in current.items()
            if t["id"] not in pedidos
            and t["precio_unitario"] is not None
            and await in_db(live.markup_mayorista, mla, t["id"], t["precio_unitario"]) is None
        ]
        if otros:
            guards.warn(
                row,
                f"tramos_sin_markup: al publicar también salen, como están, los otros tramos sin markup calculado "
                f"({', '.join(otros)})",
            )
    return row


async def _markup_tramos(mla: str, tramos: list[dict[str, Any]]) -> float | None:
    """The lowest markup of the tiers; None when any of them cannot be calculated."""
    markups = [await in_db(live.markup_mayorista, mla, t["tier_id"], t["precio"]) for t in tramos]
    return None if not markups or any(m is None for m in markups) else min(markups)


async def check_mayorista(ctx: WriteContext, row: dict[str, Any], desde: str) -> str | None:
    current = {t["cantidad_minima"]: t["precio_unitario"] for t in await in_db(live.tramos, row["datos"]["mla"])}
    for tramo in row["datos"]["tramos"]:
        if not same_money(
            current.get(tramo["cantidad_minima"]), row["antes"].get(_tramo_key(tramo["cantidad_minima"]))
        ):
            return f"el precio del tramo de {tramo['cantidad_minima']} cambió desde {desde}"
    return None


async def _patch_tramos(ctx: WriteContext, mla: str, tramos: list[dict[str, Any]], key: str) -> tuple[int, Any, int]:
    """PATCH each tier's price; returns (last status, body, how many succeeded)."""
    done = 0
    for tramo in tramos:
        path = f"/api/pxq/{tools._path_value('mla', mla)}/tiers/{int(tramo['tier_id'])}"
        status, resp = await live.write(ctx, "PATCH", path, body={"precio_unitario": tramo[key]})
        if status != 200:
            return status, resp, done
        done += 1
    return 200, None, done


async def apply_mayorista(ctx: WriteContext, row: dict[str, Any]) -> Outcome:
    mla, tramos = row["datos"]["mla"], row["datos"]["tramos"]
    anteriores = [{**t, "anterior": row["antes"][_tramo_key(t["cantidad_minima"])]} for t in tramos]
    status, resp, done = await _patch_tramos(ctx, mla, tramos, "precio")
    if status != 200:
        await _patch_tramos(ctx, mla, anteriores[:done], "anterior")
        return http_outcome(status, resp)
    path = f"/api/pxq/{tools._path_value('mla', mla)}/sync"
    # A tier whose markup is unknown was planned with that warning and confirmed (or is being put back by an undo): it
    # is published anyway.
    sin_markup = row.get("markup_previsto") is None
    status, resp = await live.write(ctx, "POST", path, body={"allow_clear": False, "publicar_sin_markup": sin_markup})
    if status == 200 and isinstance(resp, dict) and resp.get("synced"):
        return OK, None, None
    if status == 502:
        return AMBIGUA, live.body_detail(resp) or "no se sabe si ML tomó los tramos: revisalos en la app", None
    # Not published: put the mirror back so nothing is left pending a later sync.
    await _patch_tramos(ctx, mla, anteriores, "anterior")
    if status == 200:
        return RECHAZADA, live.body_detail(resp) or "ML no tomó los tramos", None
    return http_outcome(status, resp)


# ---------------------------------------------------------------- Tienda: Sugerido and Web Transferencia
#
# Saved through the /tienda screen's own PATCH routes, as the user. The planned price is the derived one (the Sugerido
# price, the Web Transferencia price), previewed with the screen's own code. Their undo is in `restore`: no screen save
# puts back "no Sugerido of its own" or an exact web price.

SUGERIDO = "tienda_sugerido"
WEB_TRANSFER = "tienda_web_transferencia"
_SUGERIDO_KEYS = ("markup_sugerido", "origen", "markup_total", "precio")
_WEB_KEYS = ("participa", "porcentaje_markup", "preservar_porcentaje", "sigue_clasica", "precio", "bajo_piso")
# What an undo compares: what the person sets. The derived price also moves with the dollar and the cost.
_SUGERIDO_PROPIO = ("markup_sugerido", "origen")
_WEB_PROPIO = ("participa", "porcentaje_markup", "preservar_porcentaje", "sigue_clasica", "bajo_piso")


def _same_snapshot(current: dict[str, Any] | None, before: dict[str, Any], keys: tuple[str, ...]) -> bool:
    """Numbers compared to the cent, everything else (switches, origin, None) exactly."""
    if not current:
        return False
    for key in keys:
        a, b = current.get(key), before.get(key, False if key == "bajo_piso" else None)  # stored before it existed
        numbers = all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (a, b))
        if not (same_money(a, b) if numbers else a == b):
            return False
    return True


SUGERIDO_PEDIDOS = ("markup_sugerido", "markup_total", "precio_sugerido")


async def _valor_sugerido(
    item: dict[str, Any], calcular: Callable[[float], Awaitable[dict[str, Any] | None]]
) -> tuple[float, str]:
    """(added markup to save, what was asked in words). The person may ask for the added markup, the final markup or
    the final price; the price is linear in the markup, so two points of the app's own computation solve it."""
    if item.get("markup_sugerido") is not None:
        valor = round(float(item["markup_sugerido"]), 2)  # the endpoint rounds to 2
        return valor, f"se pidió el markup que se suma a la Clásica: {valor:+g}%"
    cero, cien = await calcular(0.0), await calcular(100.0)
    if not cero or not cien or None in (cero["precio"], cien["precio"]) or cero["precio"] == cien["precio"]:
        return 0.0, ""  # no price can be calculated: the caller blocks the row
    if item.get("markup_total") is not None:
        pedido = float(item["markup_total"])
        valor = round(pedido - cero["markup_total"], 2)
        return valor, f"se pidió el markup final {pedido:g}%: suma {valor:+g}% a la Clásica"
    pedido = float(item["precio_sugerido"])
    valor = round((pedido - cero["precio"]) * 100 / (cien["precio"] - cero["precio"]), 2)
    return (
        valor,
        f"se pidió el precio final {pedido:.2f}: suma {valor:+g}% a la Clásica (el % se guarda con 2 decimales)",
    )


async def plan_suggested(ctx: WriteContext, item: dict[str, Any]) -> list[dict[str, Any]]:
    """The product's Sugerido row. Without a Clásica (the Sugerido is a markup over it) the same order loads the first
    one at `markup_clasica`: two rows, the Clásica and then its Sugerido, applied together on one confirmation."""
    item_id = int(item["item_id"])
    label = await in_db(live.producto_label, item_id)
    row = new_row(SUGERIDO, str(item_id), label)
    row["datos"] = {"item_id": item_id, "pedido": item}
    snapshot = await in_db(tienda.sugerido_snapshot, item_id)
    if snapshot is None:
        guards.block(row, "sin_producto: el producto no existe. Revisá el item_id")
        return [row]
    if snapshot.get("fila_inactiva"):
        guards.block(row, "fila_inactiva: el markup de Tienda del producto está inactivo; editalo desde la app")
        return [row]
    if await in_db(tienda.costo_ars, item_id) is None:
        guards.block(row, _SIN_COSTO)
        return [row]
    clasica: dict[str, Any] | None = None
    if await in_db(tienda.sin_clasica, item_id):
        if item.get("markup_clasica") is None:
            guards.block(
                row,
                "falta_clasica: el producto no tiene Clásica y el Sugerido se suma a ella. Pedile a la persona el "
                "markup de la Clásica y mandalo en markup_clasica",
            )
            return [row]
        clasica = await plan_primera_clasica(ctx, {"item_id": item_id, "markup": item["markup_clasica"]})
        if clasica["estado"] == guards.ESTADO_LISTA and clasica["markup_previsto"] is None:
            guards.block(clasica, f"sin_calculo: no se pudo calcular el markup de la Clásica. {_REVISAR}")
        if clasica["estado"] != guards.ESTADO_LISTA:
            guards.block(row, clasica["detalle"])
            return [row]
        markup_clasica = clasica["markup_previsto"]

        async def calcular(valor: float) -> dict[str, Any] | None:
            return await in_db(tienda.sugerido_con_clasica, item_id, markup_clasica, valor)

    else:

        async def calcular(valor: float) -> dict[str, Any] | None:
            return await in_db(tienda.sugerido_previsto, item_id, valor)

    valor, pedido = await _valor_sugerido(item, calcular)
    previsto = await calcular(valor)
    if not previsto or previsto["precio"] is None:
        guards.block(row, f"sin_calculo: la Clásica del producto no tiene markup calculado. {_REVISAR}")
        return [row]
    if previsto["precio"] <= 0:
        guards.block(row, "precio_invalido: con ese markup el precio Sugerido queda en 0 o menos. Pedí uno mayor")
        return [row]
    row["antes"], row["despues"], row["pedido"] = snapshot, {**previsto, "origen": "producto"}, pedido
    if snapshot["precio"] is None:
        guards.warn(row, f"{guards.AVISO_PRIMERA}: no tenía precio Sugerido")
    else:
        row["cambios_pct"] = [guards.pct_change(snapshot["precio"], previsto["precio"])]
    row["markup_previsto"] = previsto["markup_total"]
    row["datos"] |= {"markup_sugerido": valor, "precio_previsto": previsto["precio"]}
    if clasica is None:
        if item.get("markup_clasica") is not None:
            guards.warn(row, "ya_tiene_clasica: el producto ya tiene Clásica; no se toca y el Sugerido se suma a esa")
        return [row]
    clasica["datos"]["par"] = row["datos"]["par"] = True
    row["datos"]["clasica_prevista"] = clasica["despues"]["precio"]
    clasica["despues"] |= {"sugerido_markup_total": previsto["markup_total"], "sugerido_precio": previsto["precio"]}
    return [clasica, row]


async def check_suggested(ctx: WriteContext, row: dict[str, Any], desde: str) -> str | None:
    datos = row["datos"]
    par = "clasica_prevista" in datos
    if par:
        lista = await in_db(live.list_snapshot, datos["item_id"], "web")
        if not same_money((lista or {}).get("precio"), datos["clasica_prevista"]):
            return "no se cargó la Clásica de este producto como en el plan (mirá su fila): el Sugerido no se escribió"
    # In a pair the Sugerido price already moved, with the Clásica just loaded.
    keys = _SUGERIDO_PROPIO if par or datos.get("restaurar") else _SUGERIDO_KEYS
    if not _same_snapshot(await in_db(tienda.sugerido_snapshot, datos["item_id"]), row["antes"], keys):
        return f"el Sugerido cambió desde {desde}"
    if par or datos.get("restaurar"):
        return None
    previsto = await in_db(tienda.sugerido_previsto, datos["item_id"], datos["markup_sugerido"])
    if not same_money((previsto or {}).get("precio"), datos["precio_previsto"]):
        return f"el precio previsto cambió desde {desde} (costo o markup Clásica distintos)"
    return None


async def _restore(ctx: WriteContext, fn: Callable[..., str | None], *args: Any) -> Outcome:
    """Run a `restore` function; the text it returns, if any, is what the person has to know about the undo."""
    try:
        detalle = await in_db(fn, ctx.usuario_id, *args)
    except restore.SinPermiso as exc:
        return DENEGADA, f"falta el permiso {exc}", None
    return OK, detalle, None


async def _restore_clasica(ctx: WriteContext, item_id: int, antes: dict[str, Any]) -> Outcome:
    resultado, detalle, _ = await _restore(ctx, restore.clasica, item_id, antes)
    if resultado == OK:
        detalle = await _web_no_recalculada(item_id)
    return resultado, detalle, await in_db(live.list_snapshot, item_id, "web")


async def apply_suggested(ctx: WriteContext, row: dict[str, Any]) -> Outcome:
    datos = row["datos"]
    if datos.get("restaurar") and row["despues"].get("origen") != "producto":
        result = await _restore(ctx, restore.sugerido_sin_valor_propio, datos["item_id"], row["despues"])
    else:
        path = f"/api/markups-tienda/productos/{int(datos['item_id'])}/markup-sugerido"
        status, resp = await live.write(ctx, "PATCH", path, body={"markup_sugerido": datos["markup_sugerido"]})
        result = http_outcome(status, resp)
    if result[0] != OK:
        return result
    return OK, None, await in_db(tienda.sugerido_snapshot, datos["item_id"])


# Why the web price cannot be computed (`web_transferencia` reasons) and what to do about it.
_SIN_PRECIO_WEB = {
    "sin_costo": _SIN_COSTO,
    "sin_iva": _SIN_IVA,
    "sin_comision_clasica": "sin_comision: falta la comisión de la lista Clásica para este producto. Cargala en "
    "comisiones y volvé a planear",
    "sin_precio_valido": "precio_invalido: con ese % el precio Web Transferencia queda en 0 o menos. Pedí un % mayor",
}


async def plan_web_transfer(ctx: WriteContext, item: dict[str, Any]) -> dict[str, Any]:
    item_id, porcentaje = int(item["item_id"]), round(float(item["porcentaje_markup"]), 2)  # Numeric(5, 2)
    label = await in_db(live.producto_label, item_id)
    row = new_row(WEB_TRANSFER, str(item_id), label)
    row["datos"] = {"item_id": item_id, "porcentaje_markup": porcentaje, "pedido": item}
    snapshot = await in_db(tienda.web_snapshot, item_id)
    if snapshot is None:
        guards.block(row, "sin_producto: el producto no existe. Revisá el item_id")
        return row
    if not snapshot["participa"] and not item.get("activar"):
        guards.block(
            row,
            "no_participa: el producto no participa de Web Transferencia. Si la persona quiere activarla, mandá "
            "activar: true en este item",
        )
        return row
    previsto = await in_db(tienda.web_previsto, item_id, porcentaje)
    if isinstance(previsto, str):
        guards.block(row, _SIN_PRECIO_WEB.get(previsto) or f"sin_calculo: {previsto}. {_REVISAR}")
        return row
    piso = previsto.pop("piso")
    if piso is not None:
        guards.warn(
            row,
            f"bajo_piso: queda debajo del piso de {piso:g}% que Setup Markups tiene para Web Transferencia. Se guarda "
            "igual y los recálculos lo respetan, hasta que alguien lo guarde desde la pantalla",
        )
    row["antes"] = snapshot
    row["despues"] = {
        **snapshot,
        "participa": True,
        "porcentaje_markup": porcentaje,
        "bajo_piso": piso is not None,
        **previsto,
    }
    row["markup_previsto"] = previsto["markup"]
    if not snapshot["participa"]:
        guards.warn(row, "activa_web_transferencia: hoy no participa y este plan la activa")
    if snapshot["participa"] and snapshot["precio"] is not None:
        row["cambios_pct"] = [guards.pct_change(snapshot["precio"], previsto["precio"])]
    else:
        guards.warn(row, f"{guards.AVISO_PRIMERA}: no tenía precio Web Transferencia")
    # The screen's save sends the switches too: they go back exactly as they are (only n changes).
    row["datos"].update(
        preservar_porcentaje=snapshot["preservar_porcentaje"],
        sigue_clasica=snapshot["sigue_clasica"],
        precio_previsto=previsto["precio"],
        bajo_piso=piso is not None,
    )
    return row


async def check_web_transfer(ctx: WriteContext, row: dict[str, Any], desde: str) -> str | None:
    datos = row["datos"]
    keys = _WEB_PROPIO if datos.get("restaurar") else _WEB_KEYS
    if not _same_snapshot(await in_db(tienda.web_snapshot, datos["item_id"]), row["antes"], keys):
        return f"la Web Transferencia cambió desde {desde}"
    if datos.get("restaurar"):
        return None
    previsto = await in_db(tienda.web_previsto, datos["item_id"], datos["porcentaje_markup"])
    if not isinstance(previsto, str) and (previsto["piso"] is not None) != bool(datos.get("bajo_piso")):
        return f"el piso de Web Transferencia cambió desde {desde}"
    if isinstance(previsto, str) or not same_money(previsto["precio"], datos["precio_previsto"]):
        return f"el precio previsto cambió desde {desde} (costo, dólar o Clásica distintos)"
    return None


async def apply_web_transfer(ctx: WriteContext, row: dict[str, Any]) -> Outcome:
    datos = row["datos"]
    if datos.get("restaurar"):
        result = await _restore(
            ctx, restore.web_transferencia, datos["item_id"], row["despues"], row["antes"].get("precio")
        )
        return result[0], result[1], await in_db(tienda.web_snapshot, datos["item_id"])
    params = {
        "participa": "true",  # a product that did not participate is planned only with `activar`
        "porcentaje_markup": datos["porcentaje_markup"],
        "preservar_porcentaje": "true" if datos["preservar_porcentaje"] else "false",
        "sigue_clasica": "true" if datos["sigue_clasica"] else "false",
        "bajo_piso": "true" if datos.get("bajo_piso") else "false",
    }
    path = f"/api/productos/{int(datos['item_id'])}/web-transferencia"
    status, resp = await live.write(ctx, "PATCH", path, params=params)
    result = http_outcome(status, resp)
    if result[0] != OK:
        return result
    return OK, None, await in_db(tienda.web_snapshot, datos["item_id"])


# ---------------------------------------------------------------- first Clásica load
#
# A product with cost and NO ML Clásica price gets its first one, priced by the bulk-markup calculator (the normal
# formula from cost) and written through /precios/aplicar-markup-masivo with `solo_sin_clasica`, so the server itself
# never overwrites a Clásica (one loaded between plan and apply is refused there too). Whoever holds
# mcp.aprobar_primera_clasica confirms it like any order; for the others the plan waits for a click of approval in the
# app (service: requiere_aprobacion). No base for a % change.

PRIMERA_CLASICA = "precio_primera_clasica"


async def plan_primera_clasica(ctx: WriteContext, item: dict[str, Any]) -> dict[str, Any]:
    item_id, markup = int(item["item_id"]), round(float(item["markup"]), 2)
    label = await in_db(live.producto_label, item_id)
    row = new_row(PRIMERA_CLASICA, str(item_id), label)
    row["datos"] = {"item_id": item_id, "lista_tipo": "web", "markup_objetivo": markup}
    if label is None:
        guards.block(row, "sin_producto: el producto no existe. Revisá el item_id")
        return row
    snapshot = await in_db(live.list_snapshot, item_id, "web")
    if snapshot and snapshot.get("precio") is not None:
        guards.block(
            row,
            f"ya_tiene_clasica: el producto ya tiene precio Clásica ({snapshot['precio']:g}); esta vía nunca lo pisa "
            "(para cambiarlo usá precio_lista_cambiar o precios_markup_masivo)",
        )
        return row
    costo = await in_db(tienda.costo_ars, item_id)
    if costo is None:
        guards.block(row, _SIN_COSTO)
        return row
    if await _bloquear_sin_iva(row, item_id):
        return row
    precio = await in_db(live.precio_por_markup, item_id, markup)
    if precio is None or precio <= 0:
        guards.block(row, f"sin_calculo: no se pudo calcular el precio Clásica para ese markup. {_REVISAR}")
        return row
    try:
        markup_real = await live.markup_lista(ctx, item_id, precio, live.PRICELIST_CLASICA["web"])
    except tools.ToolCallError:
        markup_real = None
    sugerido = await in_db(tienda.sugerido_con_clasica, item_id, markup_real) if markup_real is not None else None
    # With the cuotas it may already have: an undo leaves them as they were.
    row["antes"] = snapshot or live.empty_snapshot("web")
    row["despues"] = {
        "lista": "web",
        "precio": precio,
        "markup": markup_real,
        "costo": costo,
        "sugerido_markup_total": (sugerido or {}).get("markup_total"),
        "sugerido_precio": (sugerido or {}).get("precio"),
    }
    row["markup_previsto"] = markup_real
    row["datos"]["precio_previsto"] = precio
    await _avisar_primera_clasica(row, item_id)
    _avisar_markup_distinto(row, markup)
    await _tambien_cambia(row, markup)
    return row


async def check_primera_clasica(ctx: WriteContext, row: dict[str, Any], desde: str) -> str | None:
    datos = row["datos"]
    snapshot = await in_db(live.list_snapshot, datos["item_id"], "web")
    if datos.get("restaurar"):
        return _lista_movida(row, snapshot, desde)
    if snapshot and snapshot.get("precio") is not None:
        return (
            f"el producto ya tiene precio Clásica ({snapshot['precio']:g}) desde {desde}: la primera carga no lo pisa"
        )
    predicted = await in_db(live.precio_por_markup, datos["item_id"], datos["markup_objetivo"])
    if not same_money(predicted, datos["precio_previsto"]):
        return f"el precio previsto cambió desde {desde} (costo o comisión distintos)"
    return None


async def apply_primera_clasica(ctx: WriteContext, row: dict[str, Any]) -> Outcome:
    datos = row["datos"]
    if datos.get("restaurar"):
        return await _restore_clasica(ctx, datos["item_id"], row["despues"])
    body = {
        "markup_objetivo": datos["markup_objetivo"],
        "pricelist_id": live.PRICELIST_CLASICA["web"],
        "recalcular_cuotas": True,
        "item_ids": [datos["item_id"]],
        "solo_sin_clasica": True,
    }
    status, resp = await live.write(ctx, "POST", "/api/precios/aplicar-markup-masivo", body=body)
    if status != 200:
        return http_outcome(status, resp)
    results = (resp or {}).get("resultados") or [{}]
    if not results[0].get("ok"):
        return RECHAZADA, results[0].get("error") or "la app no cargó el precio Clásica", None
    return OK, None, await in_db(live.list_snapshot, datos["item_id"], "web")


# ---------------------------------------------------------------- registry + undo


@dataclass(frozen=True)
class Family:
    kind: str
    check: Callable[[WriteContext, dict[str, Any], str], Awaitable[str | None]]
    apply: Callable[[WriteContext, dict[str, Any]], Awaitable[Outcome]]


FAMILIES: dict[str, Family] = {
    "promo_aplicar": Family(guards.KIND_PROMO, check_promo_aplicar, apply_promo_aplicar),
    "promo_quitar": Family(guards.KIND_PROMO, check_promo_quitar, apply_promo_quitar),
    "estado_pausar": Family(guards.KIND_ESTADO, check_estado, apply_estado),
    "estado_activar": Family(guards.KIND_ESTADO, check_estado, apply_estado),
    "precio_lista": Family(guards.KIND_PRECIO, check_precio_lista, apply_precio_lista),
    "precio_cuota": Family(guards.KIND_PRECIO, check_precio_cuota, apply_precio_cuota),
    "precio_markup_masivo": Family(guards.KIND_PRECIO, check_markup_masivo, apply_markup_masivo),
    "precio_mayorista": Family(guards.KIND_PRECIO, check_mayorista, apply_mayorista),
    SUGERIDO: Family(guards.KIND_PRECIO, check_suggested, apply_suggested),
    WEB_TRANSFER: Family(guards.KIND_PRECIO, check_web_transfer, apply_web_transfer),
    PRIMERA_CLASICA: Family(guards.KIND_PRIMERA, check_primera_clasica, apply_primera_clasica),
}


async def replan(ctx: WriteContext, row: dict[str, Any]) -> list[dict[str, Any]]:
    """The same request of a stored row, planned again over the values of now."""
    accion, datos = row["accion"], row["datos"]
    if accion in ("promo_aplicar", "promo_quitar"):
        item = {k: datos[k] for k in ("mla", "promotion_id", "promotion_type")}
        if accion == "promo_quitar":
            return [await plan_promo_quitar(ctx, item)]
        if datos["promotion_type"] not in SMART_LIKE:
            item["deal_price"] = datos["precio"]
        return [await plan_promo_aplicar(ctx, item)]
    if accion in ESTADO_ACCION.values():
        return await plan_estado(ctx, [datos["item_id"]], datos["status"])
    if accion == "precio_lista":
        return [await plan_precio_lista(ctx, datos, datos["lista_tipo"])]
    if accion == "precio_cuota":
        return [await plan_precio_cuota(ctx, datos, datos["lista_tipo"])]
    if accion == "precio_markup_masivo":
        return [await plan_markup_masivo(ctx, datos["item_id"], datos["markup_objetivo"])]
    if accion == "precio_mayorista":
        tramos = [{"cantidad_minima": t["cantidad_minima"], "precio_unitario": t["precio"]} for t in datos["tramos"]]
        return [await plan_mayorista(ctx, datos["mla"], tramos)]
    if accion == SUGERIDO:
        return await plan_suggested(ctx, datos["pedido"])
    if accion == WEB_TRANSFER:
        return [await plan_web_transfer(ctx, datos["pedido"])]
    if datos.get("par"):
        return []  # its Sugerido row, refused with it, plans both again
    return [await plan_primera_clasica(ctx, {"item_id": datos["item_id"], "markup": datos["markup_objetivo"]})]


async def undo_row(ctx: WriteContext, action: dict[str, Any]) -> dict[str, Any]:
    """The row that puts `action`'s target back to its `antes`. Its own `antes` is the action's `despues`: the
    live check (`Family.check`) then verifies nothing changed since the action."""
    accion, objetivo = action["accion"], action["objetivo"]
    antes, despues = action.get("antes") or {}, action.get("despues") or {}
    if accion == "promo_aplicar":
        row = new_row("promo_quitar", objetivo, action.get("objetivo_label"))
        row["datos"] = {
            "mla": objetivo,
            "promotion_id": despues.get("promotion_id"),
            "promotion_type": despues.get("promotion_type"),
        }
    elif accion == "promo_quitar":
        row = new_row("promo_aplicar", objetivo, action.get("objetivo_label"))
        row["datos"] = {
            "mla": objetivo,
            "promotion_id": antes.get("promotion_id"),
            "promotion_type": antes.get("promotion_type"),
            "precio": antes.get("precio"),
        }
    elif accion in ("estado_pausar", "estado_activar"):
        target = antes.get("estado")
        row = new_row(ESTADO_ACCION.get(target, accion), objetivo, action.get("objetivo_label"))
        row["datos"] = {"item_id": objetivo, "status": target}
    elif accion in ("precio_lista", "precio_markup_masivo"):
        row = new_row("precio_lista", objetivo, action.get("objetivo_label"))
        row["datos"] = {
            "item_id": int(objetivo),
            "lista_tipo": antes.get("lista") or "web",
            "precio": antes.get("precio"),
            "recalcular_cuotas": False,
            "cuotas": {c: antes[f"cuota_{c}"] for c in live.CUOTAS if f"cuota_{c}" in antes},
        }
        repone = row["datos"]["precio"] is not None or any(v is not None for v in row["datos"]["cuotas"].values())
        if repone and not _restores_no_clasica(row) and await _bloquear_sin_iva(row, int(objetivo)):
            return row
    elif accion == "precio_cuota":
        item_id, lista, cuota = objetivo.split(":")
        row = new_row("precio_cuota", objetivo, action.get("objetivo_label"))
        row["datos"] = {
            "item_id": int(item_id),
            "lista_tipo": lista,
            "tipo_cuota": cuota,
            "precio": antes.get("precio"),
        }
        if antes.get("precio") is not None and await _bloquear_sin_iva(row, int(item_id)):
            return row
    elif accion == "precio_mayorista":
        row = new_row("precio_mayorista", objetivo, action.get("objetivo_label"))
        current = {t["cantidad_minima"]: t["id"] for t in await in_db(live.tramos, objetivo)}
        tramos = []
        for key, precio in antes.items():
            cantidad = int(key.removeprefix("tramo_"))
            if cantidad not in current:
                guards.block(row, f"tramo_inexistente: el tramo de {cantidad} unidades ya no existe")
                return row
            tramos.append({"tier_id": current[cantidad], "cantidad_minima": cantidad, "precio": precio})
        row["datos"] = {"mla": objetivo, "tramos": tramos}
        row["markup_previsto"] = await _markup_tramos(objetivo, tramos)
    elif accion in (SUGERIDO, WEB_TRANSFER, PRIMERA_CLASICA):
        row = new_row(accion, objetivo, action.get("objetivo_label"))
        row["datos"] = {
            "item_id": int(objetivo),
            "restaurar": True,
        }
        if accion == SUGERIDO:
            row["datos"]["markup_sugerido"] = antes.get("markup_sugerido")
    else:
        row = new_row(accion, objetivo, action.get("objetivo_label"))
        guards.block(row, "no_deshacible: esta acción no se puede deshacer")
        return row
    row["antes"], row["despues"] = despues, antes
    return row
