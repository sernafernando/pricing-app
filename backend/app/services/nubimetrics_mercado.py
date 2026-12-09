"""Market data from Nubimetrics, kept in `nubimetrics_cache` (handoffs/nubimetrics-plan.md PR1, owner L3 (a)).

Every tool answer is stored under tool + arguments until its TTL ends, so the same search never costs the company's
quota twice; a refresh asked within the hour is served from the cache too. New searches stop at the daily budget
(calls sent today, failed ones included, `nubimetrics_llamadas`) and while the integration is off
(`nubimetrics_estado`); a refused key or a rate limit that persists turns it off. Competitor figures are Nubimetrics' estimates
(nubi://nubi_rules/obfuscation): the screens label them as approximate.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from statistics import median
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.nubimetrics import NubimetricsCache, NubimetricsLlamada
from app.services import nubimetrics_cliente as nc
from app.services import nubimetrics_estado

TTL_EXPLORADOR = timedelta(hours=72)  # long, to spare the quota (owner L4); its window only grows by a day each day
REFRESCO_MINIMO = timedelta(hours=1)
PURGA = timedelta(days=7)  # expired answers and old call records are dropped after this


class SinCupo(nc.NubimetricsError):
    """Today's budget of calls is used up; cached answers still work."""


class Apagado(nc.NubimetricsError):
    """The integration is off (an admin, or it turned itself off); cached answers still work."""


def _con_zona(momento: datetime) -> datetime:
    return momento if momento.tzinfo else momento.replace(tzinfo=timezone.utc)


def consultar(
    db: Session, tool: str, argumentos: Dict[str, Any], ttl: timedelta, actualizar: bool = False
) -> Tuple[Dict[str, Any], datetime]:
    """`tool`'s answer for `argumentos` and when it was fetched: the stored one while it is valid (or younger than an
    hour when `actualizar`), otherwise a new call, stored. Raises SinCupo or the client's errors."""
    clave = hashlib.sha256(f"{tool}|{json.dumps(argumentos, sort_keys=True)}".encode()).hexdigest()
    ahora = datetime.now(timezone.utc)
    fila = db.get(NubimetricsCache, clave)
    if fila is not None:
        obtenido = _con_zona(fila.obtenido_en)
        vigente = _con_zona(fila.vence_en) > ahora
        if vigente and not (actualizar and ahora - obtenido >= REFRESCO_MINIMO):
            return fila.respuesta, obtenido

    if not settings.NUBIMETRICS_API_KEY:
        raise nc.NubimetricsNoConfigurado("Nubimetrics no está configurado")
    estado = nubimetrics_estado.leer(db)
    if not estado["activo"]:
        motivo = estado["motivo_apagado"] or "lo apagó un administrador"
        raise Apagado(f"Nubimetrics está apagado ({motivo}); las búsquedas ya hechas siguen disponibles")
    if nubimetrics_estado.usadas_hoy(db, ahora) >= estado["llamadas_por_dia"]:
        raise SinCupo("Se usó el cupo diario de consultas a Nubimetrics; las búsquedas ya hechas siguen disponibles")
    # Counted before it is sent (a failed call spends the quota too); the commit also ends the transaction, so no
    # database connection is held while Nubimetrics answers (up to 120 s).
    llamada = NubimetricsLlamada(tool=tool, en=ahora)
    db.add(llamada)
    db.commit()

    try:
        respuesta = nc.cliente().llamar(tool, argumentos)
    except (nc.NubimetricsLimite, nc.NubimetricsCredenciales) as error:
        # Insisting brings stricter moderation, and a refused key will not fix itself: stop until an admin says so.
        llamada.resultado = "limite" if isinstance(error, nc.NubimetricsLimite) else "credenciales"
        db.commit()
        nubimetrics_estado.apagar(db, str(error))
        raise
    except nc.NubimetricsError:
        llamada.resultado = "error"
        db.commit()
        raise
    llamada.resultado = "ok"
    _guardar(db, clave, tool, argumentos, respuesta, ahora, ttl)
    return respuesta, ahora


def _guardar(
    db: Session,
    clave: str,
    tool: str,
    argumentos: Dict[str, Any],
    respuesta: Dict[str, Any],
    ahora: datetime,
    ttl: timedelta,
) -> None:
    """Store the answer (a concurrent request may have stored the same one meanwhile: then it is overwritten) and
    drop what is long expired."""
    for intento in range(2):
        fila = db.get(NubimetricsCache, clave)
        if fila is None:
            fila = NubimetricsCache(clave=clave, tool=tool, argumentos=argumentos)
            db.add(fila)
        fila.respuesta = respuesta
        fila.obtenido_en = ahora
        fila.vence_en = ahora + ttl
        try:
            db.commit()
            break
        except IntegrityError:
            db.rollback()
            if intento:
                raise
    db.query(NubimetricsCache).filter(NubimetricsCache.vence_en < ahora - PURGA).delete(synchronize_session=False)
    db.query(NubimetricsLlamada).filter(NubimetricsLlamada.en < ahora - PURGA).delete(synchronize_session=False)
    db.commit()


def _fecha(texto: Optional[str]) -> Optional[date]:
    try:
        return date.fromisoformat(texto) if texto else None
    except ValueError:
        return None


def mercado(
    db: Session, titulo: str, marca: Optional[str], categoria: Optional[str], actualizar: bool = False
) -> Dict[str, Any]:
    """Listings matching `titulo` (+ `marca`, + leaf `categoria`), most units first, and a summary per model."""
    argumentos: Dict[str, Any] = {"title": " ".join(titulo.lower().split()), "sort_by": "units", "page_size": 50}
    if marca and marca.strip():
        argumentos["brand"] = marca.strip().upper()
    if categoria and categoria.strip():
        argumentos["category_id"] = categoria.strip().upper()
    datos, obtenido = consultar(db, "meli_publication_explorer", argumentos, TTL_EXPLORADOR, actualizar)

    rango = datos.get("data_range") or {}
    desde, hasta = _fecha(rango.get("from_date")), _fecha(rango.get("to_date"))
    dias = (hasta - desde).days + 1 if desde and hasta else None
    publicaciones = [_publicacion(p, dias) for p in datos.get("publications") or []]
    return {
        "desde": desde,
        "hasta": hasta,
        "dias": dias,
        "total_publicaciones": datos.get("total") or 0,
        "publicaciones": publicaciones,
        "modelos": _por_modelo(publicaciones, dias),
        "obtenido_en": obtenido,
        "aproximado": True,
    }


def _por_dia(unidades: Optional[float], dias: Optional[int]) -> Optional[float]:
    return round(unidades / dias, 2) if unidades is not None and dias else None


def _publicacion(p: Dict[str, Any], dias: Optional[int]) -> Dict[str, Any]:
    unidades = p.get("units")
    return {
        "titulo": p.get("title") or "",
        "unidades": int(unidades) if unidades is not None else None,
        "unidades_por_dia": _por_dia(unidades, dias),
        "unidades_acumuladas": int(p["cum_units"]) if p.get("cum_units") is not None else None,
        "precio": p.get("price"),
        "vendedor": p.get("seller"),
        "catalogo": bool(p.get("is_catalog")),
        "full": bool(p.get("full")),
        "envio_gratis": bool(p.get("free_shipping")),
        "marca": p.get("brand"),
        "modelo": p.get("model"),
        "sku": p.get("sku"),
        "gtin": p.get("gtin"),
        "categoria": p.get("category_name"),
        "categoria_path": p.get("category_path"),
        "creada": (p.get("creation_date") or "")[:10] or None,
    }


def _por_modelo(publicaciones: List[Dict[str, Any]], dias: Optional[int]) -> List[Dict[str, Any]]:
    grupos: Dict[Optional[str], List[Dict[str, Any]]] = {}
    for p in publicaciones:
        grupos.setdefault(p["modelo"], []).append(p)
    modelos = []
    for modelo, filas in grupos.items():
        unidades = sum(p["unidades"] or 0 for p in filas)
        precios = [p["precio"] for p in filas if p["precio"] is not None]
        modelos.append(
            {
                "modelo": modelo,
                "publicaciones": len(filas),
                "vendedores": len({p["vendedor"] for p in filas if p["vendedor"]}),
                "unidades": unidades,
                "unidades_por_dia": _por_dia(unidades, dias),
                "precio_min": min(precios) if precios else None,
                "precio_max": max(precios) if precios else None,
                "precio_mediana": median(precios) if precios else None,
                "gtins": sorted({p["gtin"] for p in filas if p["gtin"]}),
            }
        )
    return sorted(modelos, key=lambda m: -m["unidades"])
