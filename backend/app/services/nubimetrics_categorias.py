"""Categories in the MercadoLibre market from Nubimetrics (handoffs/nubimetrics-plan.md PR5, owner L3 (c)).

A category search, and for one category (by the path the search gives, e.g. `MLA1648-MLA1700-MLA430901`): its top-100
ranking. The forecast and size tools are not offered: Nubimetrics refuses them to the company's account ("not available
for B2C accounts", 10/12). Read through `nubimetrics_mercado.consultar`, so the same query
never costs the company's quota twice, and the day's and hour's budget, the switch and each user's new searches an hour
apply as in `/mercado`. Monthly data only changes when a month closes: kept until the 3rd of the next month (at most 7
days). Nothing is copied into tables (plan: "read through `nubimetrics_cache`, because they are monthly and only
browsed"). Every figure is Nubimetrics' estimate; growths are given as fractions (0.12 = +12 %).
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.core.constants import BUSINESS_TIMEZONE
from app.services import nubimetrics_cliente as nc
from app.services.nubimetrics_mercado import consultar

TTL_EXPLORADOR = timedelta(days=7)
TTL_MENSUAL_MAXIMO = timedelta(days=7)
TTL_MENSUAL_MINIMO = timedelta(hours=1)
DIA_DE_CIERRE = 3  # Nubimetrics has the closed month by the 3rd of the next one
MAXIMO_CATEGORIAS = 20

TEMAS = ("catalog", "items", "brands", "seller", "official_store")
TIPOS = ("si", "gmv")
_TENDENCIAS = {"GoingUp": "sube", "GoingDown": "baja", "Stable": "igual"}

SIN_RANKING = "Nubimetrics no tiene ranking de esta categoría para ese mes"


def _ahora_local() -> datetime:
    return datetime.now(ZoneInfo(BUSINESS_TIMEZONE))


def mes_cerrado(hoy: Optional[date] = None) -> date:
    """First day of the last closed month."""
    hoy = hoy or _ahora_local().date()
    return (hoy.replace(day=1) - timedelta(days=1)).replace(day=1)


def _mes_siguiente(mes: date) -> date:
    return date(mes.year + 1, 1, 1) if mes.month == 12 else date(mes.year, mes.month + 1, 1)


def _mes_anterior(mes: date) -> date:
    return (mes - timedelta(days=1)).replace(day=1)


def ttl_mensual(ahora: Optional[datetime] = None) -> timedelta:
    """Until the 3rd of next month (Argentina), when the month that just closed is in; at most 7 days."""
    ahora = ahora or _ahora_local()
    zona = ZoneInfo(BUSINESS_TIMEZONE)
    local = ahora.astimezone(zona)
    este = local.date().replace(day=DIA_DE_CIERRE)
    cierre = este if local.date() < este else _mes_siguiente(local.date().replace(day=1)).replace(day=DIA_DE_CIERRE)
    hasta = datetime.combine(cierre, time.min, tzinfo=zona)
    return max(TTL_MENSUAL_MINIMO, min(TTL_MENSUAL_MAXIMO, hasta - ahora))


def _es_numero(valor: Any) -> bool:
    return isinstance(valor, (int, float)) and not isinstance(valor, bool)


def _numero(valor: Any) -> Optional[float]:
    return float(valor) if _es_numero(valor) else None


def _entero(valor: Any) -> Optional[int]:
    return int(round(valor)) if _es_numero(valor) else None


def _fraccion(porcentaje: Any) -> Optional[float]:
    """Nubimetrics gives growths in percent (3.94 = +3.94 %)."""
    return porcentaje / 100 if _es_numero(porcentaje) else None


def _invalida(tool: str, que: str) -> nc.NubimetricsError:
    return nc.NubimetricsError(f"Nubimetrics devolvió {tool} sin {que}")


def _lista_de_dicts(datos: Dict[str, Any], campo: str, tool: str) -> List[Dict[str, Any]]:
    filas = datos.get(campo)
    if not isinstance(filas, list) or not all(isinstance(f, dict) for f in filas):
        raise _invalida(tool, campo)
    return filas


def _consulta(
    db: Session,
    tool: str,
    argumentos: Dict[str, Any],
    ttl: timedelta,
    actualizar: bool,
    validar: Callable[[Dict[str, Any]], None],
    usuario_id: Optional[int],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """The answer and the fields every response carries: when Nubimetrics was asked and whether it came cached."""
    antes = datetime.now(timezone.utc)
    datos, obtenido = consultar(db, tool, argumentos, ttl, actualizar, validar=validar, usuario_id=usuario_id)
    return datos, {"consultado_at": obtenido, "desde_cache": obtenido < antes, "aproximado": True}


# --- search -------------------------------------------------------------------------------------------------------


def _validar_explorador(datos: Dict[str, Any]) -> None:
    for c in _lista_de_dicts(datos, "categories", "meli_category_explorer"):
        if not isinstance(c.get("name"), str) or not isinstance(c.get("path"), str) or not c["path"]:
            raise _invalida("meli_category_explorer", "nombre o path de categoría")


def _nombre_y_ruta(nombre: str, path: str) -> Dict[str, str]:
    """Nubimetrics names a category by its whole branch joined with hyphens ("Computación-Conectividad y
    Redes-Routers"): split it by the path's levels, unless a hyphen inside a name makes that ambiguous."""
    partes = nombre.split("-")
    if len(partes) != path.count("-") + 1 or not all(p.strip() for p in partes):
        return {"nombre": nombre, "ruta": nombre}
    return {"nombre": partes[-1].strip(), "ruta": " > ".join(p.strip() for p in partes)}


def buscar(db: Session, texto: str, actualizar: bool = False, usuario_id: Optional[int] = None) -> Dict[str, Any]:
    """Leaf categories whose name contains `texto`, most units sold first (at most 20). Units and ticket are
    Nubimetrics' monthly averages over the last 12 closed months."""
    argumentos = {"search_term": " ".join(texto.lower().split()), "page_size": 50}
    datos, meta = _consulta(
        db, "meli_category_explorer", argumentos, TTL_EXPLORADOR, actualizar, _validar_explorador, usuario_id
    )
    categorias = [
        {
            "id": c["path"],
            **_nombre_y_ruta(c["name"], c["path"]),
            "vendedores": _entero(c.get("sellers")),
            "unidades": _entero(c.get("successful_items")),
            "ticket_promedio": _numero(c.get("avg_ticket")),
            "crecimiento_interanual": _fraccion(c.get("growth_yoy")),
            "crecimiento_anio": _fraccion(c.get("growth_ytd")),
        }
        for c in datos["categories"]
    ]
    categorias.sort(key=lambda c: -(c["unidades"] or 0))
    return {**meta, "categorias": categorias[:MAXIMO_CATEGORIAS]}


# --- ranking ------------------------------------------------------------------------------------------------------


def _validar_ranking(datos: Dict[str, Any]) -> None:
    for f in _lista_de_dicts(datos, "items", "meli_market_rankings"):
        if not _es_numero(f.get("position")) or not isinstance(f.get("name"), str):
            raise _invalida("meli_market_rankings", "posición o nombre")


def ranking(
    db: Session,
    categoria: str,
    tema: str,
    tipo: str,
    mes: Optional[date],
    actualizar: bool = False,
    usuario_id: Optional[int] = None,
) -> Dict[str, Any]:
    """The category's top 100 in one dimension (`tema`) by units (`si`) or revenue (`gmv`) for `mes` (default: the
    last closed month). `tendencia` is the position's trend, not the growth's sign."""
    pedido = mes or mes_cerrado()
    argumentos = {
        "category_id": categoria,
        "date": pedido.isoformat(),
        "topic": tema,
        "ranking_type": tipo,
        "limit": 100,
    }
    datos, meta = _consulta(
        db, "meli_market_rankings", argumentos, ttl_mensual(), actualizar, _validar_ranking, usuario_id
    )
    aplicado = _mes_anterior(pedido) if datos.get("period_fallback") is True else pedido
    filas = [
        {
            "posicion": int(f["position"]),
            "nombre": f["name"],
            "unidades": _entero(f.get("units")),
            "facturacion": _numero(f.get("gmv")),
            "es_catalogo": f.get("is_catalog") is True,
            "full": f.get("full") is True,
            "tendencia": _TENDENCIAS.get(f.get("ranking_trend")),
            "crecimiento_unidades": _fraccion(f.get("growth_si")),
            "crecimiento_facturacion": _fraccion(f.get("growth_gmv")),
            "vendedores": _entero(f.get("sellers_quantity")),
            "publicaciones": _entero(f.get("items_quantity")),
            "porcentaje_catalogo": _numero(f.get("catalog_percentage")),
            "participacion": _numero(f.get("share")),
        }
        for f in datos["items"]
    ]
    return {
        **meta,
        "mes": aplicado.strftime("%Y-%m"),
        "mes_pedido": pedido.strftime("%Y-%m"),
        "tema": tema,
        "tipo": tipo,
        "moneda": datos.get("currency") if isinstance(datos.get("currency"), str) else None,
        "total": _entero(datos.get("total")) or len(filas),
        "sin_datos": None if filas else SIN_RANKING,
        "filas": filas,
    }
