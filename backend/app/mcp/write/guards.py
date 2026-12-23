"""Server-side guards every AI write passes, in this order (design §12.2), before anything is written:

1. scope `pricing.write` on the token (MCP only) AND `mcp.escribir`, read fresh from the database;
2. kill switch: env `MCP_WRITE_KILL_SWITCH` (wins), `ML_PUB_KILL_SWITCH`, then the `mcp_write.enabled` DB flag
   (default OFF);
3. `motivo` (1..500 chars) and the order's `limites`, all optional: they apply only when the person set them
   (owner 23/12: prices are asked through the MCP without limits; the plan + confirm_token is the control);
4. per row: only the order's own limits, if any. A row over one is `bloqueada` with the reason and never applied. The
   server has NO limit on a price or a markup, promos included (owner 23/12): a change over 10% either way, a first
   load, a markup outside the C1 band (app.mcp.write.criteria), below cost or unknown are WARNINGS on the row
   (`aviso`), and the plan lists those rows first. What cannot be calculated (no cost, price <= 0) is blocked by the
   planners.
"""

from __future__ import annotations

import logging
import math
from typing import Any

from limits import parse as parse_rate_limit
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.rate_limit import limiter
from app.mcp import store
from app.mcp.write import criteria
from app.mcp.write.context import ORIGEN_MCP, WriteContext, WriteError
from app.services.ml_publications import settings_store

logger = logging.getLogger(__name__)

CAMBIO_GRANDE_PCT = 10.0  # a price change over this, up or down, is marked and listed first in the plan
AVISO_SUBA = "sube_mas_10"
AVISO_BAJA = "baja_mas_10"
AVISO_PRIMERA = "primera_carga"
FLAG_KEY = "mcp_write.enabled"

KIND_PRECIO = "precio"
KIND_PROMO = "promo"
KIND_ESTADO = "estado"
# First load of a price (no current one): there is no base for a % change.
KIND_PRIMERA = "primera_carga"

ESTADO_LISTA = "lista"
ESTADO_BLOQUEADA = "bloqueada"

FUENTE_DEFAULT = "default"
FUENTE_DB = "db"
FUENTE_KILL_SWITCH = "kill_switch"


# ---------------------------------------------------------------- 1. who


def check_access(db: Session, ctx: WriteContext) -> None:
    if ctx.origen == ORIGEN_MCP and store.SCOPE_WRITE not in (ctx.scopes or ()):
        raise WriteError(
            "denegada",
            "esta conexión es de solo lectura (falta el scope pricing.write). Si ya tenés "
            "el permiso mcp.escribir, quitá el conector en tu aplicación de IA y volvé a conectarlo",
            403,
        )
    if not store.may_write(db, store.load_user(db, ctx.usuario_id)):
        raise WriteError("denegada", f"falta el permiso {store.PERMISO_ESCRIBIR}: pedíselo a un administrador", 403)


# ---------------------------------------------------------------- 2. kill switch


def write_status(db: Session) -> tuple[bool, str]:
    """(enabled, source): source is `kill_switch` when an env switch forces it off, `db` when a row decides, else
    `default`. An unreadable settings table reads as disabled."""
    if settings.MCP_WRITE_KILL_SWITCH:
        return False, FUENTE_KILL_SWITCH
    setting = settings_store.get_setting(FLAG_KEY, session=db)
    if setting.source == settings_store.SOURCE_KILL_SWITCH:
        return False, FUENTE_KILL_SWITCH
    if setting.source == settings_store.SOURCE_DB:
        return setting.value is True, FUENTE_DB
    return setting.value is True, FUENTE_DEFAULT


def set_write_enabled(db: Session, enabled: bool, updated_by: str) -> None:
    settings_store.set_setting(FLAG_KEY, enabled, updated_by, session=db)


def check_enabled(db: Session) -> None:
    enabled, source = write_status(db)
    if not enabled:
        why = (
            "bloqueado por el servidor (kill switch)"
            if source == FUENTE_KILL_SWITCH
            else "apagado; se enciende en Gestión → Acciones IA"
        )
        raise WriteError("deshabilitada", f"la escritura desde IA está deshabilitada: {why}", 503)


def write_rate_limited(usuario_id: int) -> bool:
    try:
        return not limiter.limiter.hit(parse_rate_limit(settings.MCP_WRITE_RATE_LIMIT), "mcp-writes", str(usuario_id))
    except Exception:  # noqa: BLE001 - fail open like the read limiter (storage outage)
        logger.warning("MCP write rate-limit storage unavailable: fail-open")
        return False


# ---------------------------------------------------------------- 3. order


def check_motivo(motivo: Any) -> str:
    text = motivo.strip() if isinstance(motivo, str) else ""
    if not text or len(text) > 500:
        raise WriteError("falta_motivo", "`motivo` es obligatorio (1 a 500 caracteres): por qué se hace el cambio")
    return text


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def check_limites(limites: Any) -> dict[str, float]:
    """The order's own limits, validated. Every one is optional and applies only when it was sent."""
    given = {k: v for k, v in (limites if isinstance(limites, dict) else {}).items() if v is not None}
    clean: dict[str, float] = {}
    if "max_items" in given:
        max_items = given["max_items"]
        if isinstance(max_items, bool) or not isinstance(max_items, int) or max_items < 1:
            raise WriteError("limites_invalidos", "max_items debe ser un entero >= 1")
        clean["max_items"] = max_items
    if "min_markup_pct" in given:
        markup = _number(given["min_markup_pct"])
        if markup is None:
            raise WriteError("limites_invalidos", "min_markup_pct debe ser un número")
        clean["min_markup_pct"] = markup
    for key in ("max_cambio_pct", "max_baja_pct", "max_suba_pct"):
        if key in given:
            value = _number(given[key])
            if value is None or value < 0:
                raise WriteError("limites_invalidos", f"{key} debe ser un número >= 0")
            clean[key] = value
    return clean


# ---------------------------------------------------------------- 4. rows

_LIMITE_DE_LA_ORDEN = "es un límite de esta orden: si la persona no lo pidió, repetí el plan sin él"


def block(row: dict[str, Any], detalle: str) -> None:
    row["estado"] = ESTADO_BLOQUEADA
    row["detalle"] = detalle


def warn(row: dict[str, Any], aviso: str) -> None:
    """Add a warning to a row that can be applied (shown in the plan and kept in the audit)."""
    row["aviso"] = f"{row['aviso']}; {aviso}" if row.get("aviso") else aviso


def changes(row: dict[str, Any]) -> list[float]:
    """The row's measurable % changes (none in a first load, or from a price of 0)."""
    return [pct for pct in row.get("cambios_pct") or () if pct is not None]


def _limit_problem(row: dict[str, Any], limites: dict[str, float]) -> str | None:
    """The first limit of the order the row breaks. The % ones measure a change, so a first load has none to break."""
    for pct in changes(row):
        if "max_cambio_pct" in limites and abs(pct) > limites["max_cambio_pct"]:
            return f"max_cambio_pct: cambio de {pct:+.2f}% supera {limites['max_cambio_pct']:g}%"
        if "max_baja_pct" in limites and pct < -limites["max_baja_pct"]:
            return f"max_baja_pct: baja de {pct:.2f}% supera {limites['max_baja_pct']:g}%"
        if "max_suba_pct" in limites and pct > limites["max_suba_pct"]:
            return f"max_suba_pct: suba de {pct:+.2f}% supera {limites['max_suba_pct']:g}%"
    markup = _number(row.get("markup_previsto"))
    if "min_markup_pct" in limites and markup is not None and markup < limites["min_markup_pct"]:
        return f"min_markup_pct: markup previsto {markup:.2f}% menor que {limites['min_markup_pct']:g}%"
    return None


def _band_note(db: Session, row: dict[str, Any]) -> str | None:
    """Why the row's markup is not known to be inside its C1 band, or None."""
    markup = _number(row.get("markup_previsto"))
    band = criteria.band_for(db, {"accion": row["accion"], "objetivo": row["objetivo"]})
    if band == criteria.UNAVAILABLE:
        return "banda_no_disponible: no se pudieron leer los criterios de banda (C1)"
    if isinstance(band, tuple) and markup is not None and not band[0] <= markup <= band[1]:
        return f"fuera_de_banda: markup previsto {markup:.2f}% fuera de la banda C1 {band[0]:g}%..{band[1]:g}%"
    return None


def _row_problem(db: Session, row: dict[str, Any], limites: dict[str, float], kind: str) -> str | None:
    """The limit of the order the row breaks, or None; what the person has to look at goes to `aviso`."""
    if kind == KIND_ESTADO:
        return None
    markup = _number(row.get("markup_previsto"))
    problem = _limit_problem(row, limites)
    if problem is None and markup is None and "min_markup_pct" in limites:
        problem = "min_markup_pct: no se pudo calcular el markup previsto para compararlo"
    if problem is not None:
        return f"{problem} ({_LIMITE_DE_LA_ORDEN})"
    if markup is None:
        warn(row, "sin_markup: no se pudo calcular el markup de ese precio (revisá costo, IVA y comisión)")
    elif markup < 0:
        warn(row, f"a_perdida: con ese precio el markup queda en {markup:.2f}%, por debajo del costo")
    note = _band_note(db, row)
    if note is not None:
        warn(row, note)
    return None


def evaluate_rows(db: Session, rows: list[dict[str, Any]], limites: dict[str, float], kind: str) -> None:
    """Block (in place) every row over a limit of the order; mark the ones the person has to look at. The two prices
    of one product in a Sugerido order (`datos.par`) count as one item and go together."""
    ready: set[str] = set()
    for row in rows:
        if row.get("estado") != ESTADO_LISTA:
            continue
        if kind in (KIND_PRECIO, KIND_PRIMERA):  # an order can mix first loads and changes
            mark_big_change(row)
        problem = _row_problem(db, row, limites, kind)
        if problem is None and row["objetivo"] not in ready and len(ready) >= limites.get("max_items", math.inf):
            problem = f"max_items: la orden permite {int(limites['max_items'])} cambios ({_LIMITE_DE_LA_ORDEN})"
        if problem is None:
            ready.add(row["objetivo"])
        else:
            _discard(row, problem)
    pares = [row for row in rows if (row.get("datos") or {}).get("par")]
    motivos = {row["objetivo"]: row["detalle"] for row in pares if row["estado"] == ESTADO_BLOQUEADA}
    for row in pares:
        if row["estado"] == ESTADO_LISTA and row["objetivo"] in motivos:
            _discard(row, f"el otro precio de este producto quedó bloqueado: {motivos[row['objetivo']]}")


def _discard(row: dict[str, Any], detalle: str) -> None:
    block(row, detalle)
    row.pop("aviso", None)


def mark_big_change(row: dict[str, Any]) -> None:
    """A price row that moves more than 10% carries `aviso` with its % (shown in the plan and kept in the audit)."""
    for aviso, texto, sign in ((AVISO_SUBA, "sube", 1), (AVISO_BAJA, "baja", -1)):
        big = [pct for pct in changes(row) if pct * sign > CAMBIO_GRANDE_PCT]
        if big:
            warn(row, f"{aviso}: {texto} más del {CAMBIO_GRANDE_PCT:g}% ({', '.join(f'{p:+.2f}%' for p in big)})")


def pct_change(before: Any, after: Any) -> float | None:
    old, new = _number(before), _number(after)
    if old is None or new is None or old <= 0:
        return None
    return round((new - old) / old * 100, 4)
