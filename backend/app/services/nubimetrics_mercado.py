"""Market data from Nubimetrics, kept in `nubimetrics_cache` (handoffs/nubimetrics-plan.md PR1, owner L3 (a)).

Every tool answer is stored under tool + arguments until its TTL ends, so the same search never costs the company's
quota twice; a refresh asked within the hour is served from the cache too. New searches stop at the day's and the
hour's budget (every request sent, `nubimetrics_estado.reservar`) and while the integration is off; a refused key or a
rate limit turns it off. An answer that does not have the expected shape is refused and never stored. Competitor figures are Nubimetrics' estimates
(nubi://nubi_rules/obfuscation): the screens label them as approximate.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from statistics import median
from typing import Any, Callable, Dict, List, Optional, Tuple

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.nubimetrics import NubimetricsCache
from app.services import nubimetrics_cliente as nc
from app.services import nubimetrics_estado, nubimetrics_nuestros

TTL_EXPLORADOR = timedelta(hours=72)  # long, to spare the quota (owner L4); its window only grows by a day each day
REFRESCO_MINIMO = timedelta(hours=1)
PURGA = timedelta(days=7)  # expired answers are dropped after this


SinCupo = nubimetrics_estado.SinCupo
Apagado = nubimetrics_estado.Apagado


def _con_zona(momento: datetime) -> datetime:
    return momento if momento.tzinfo else momento.replace(tzinfo=timezone.utc)


def consultar(
    db: Session,
    tool: str,
    argumentos: Dict[str, Any],
    ttl: timedelta,
    actualizar: bool = False,
    validar: Optional[Callable[[Dict[str, Any]], None]] = None,
    usuario_id: Optional[int] = None,
) -> Tuple[Dict[str, Any], datetime]:
    """`tool`'s answer for `argumentos` and when it was fetched: the stored one while it is valid (or younger than an
    hour when `actualizar`), otherwise a new call, stored only if `validar` accepts it; a new call also takes one of
    `usuario_id`'s new searches this hour. Raises Apagado, SinCupo or the client's errors; a refused key or a rate
    limit also turns the integration off."""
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
    if usuario_id is not None:
        nubimetrics_estado.reservar_usuario(db, usuario_id, ahora)
    # Every request takes its unit right before it is sent and commits it, so no database transaction is held while
    # Nubimetrics answers.
    cliente = nc.cliente(reservar=lambda: nubimetrics_estado.reservar(db, datetime.now(timezone.utc)))
    try:
        respuesta = _llamar(db, cliente, tool, argumentos, validar, ahora)
    except nc.NubimetricsError:
        # Only an answered search counts against the user: one the company's budget, the switch or Nubimetrics
        # refused is given back (the requests it sent stay in the company's budget).
        if usuario_id is not None:
            nubimetrics_estado.devolver_usuario(db, usuario_id, ahora)
        raise
    _guardar(db, clave, tool, argumentos, respuesta, ahora, ttl)
    return respuesta, ahora


def _llamar(
    db: Session,
    cliente: nc.NubimetricsCliente,
    tool: str,
    argumentos: Dict[str, Any],
    validar: Optional[Callable[[Dict[str, Any]], None]],
    ahora: datetime,
) -> Dict[str, Any]:
    """One call, validated; a failure is counted, and a refused key or a rate limit turns the integration off."""
    try:
        respuesta = cliente.llamar(tool, argumentos)
        if validar is not None:
            validar(respuesta)
    except (Apagado, SinCupo):
        raise
    except (nc.NubimetricsLimite, nc.NubimetricsCredenciales) as error:
        # Insisting brings stricter moderation, and a refused key will not fix itself: stop until an admin says so.
        _aprender(db, cliente)
        nubimetrics_estado.fallo(db, ahora)
        nubimetrics_estado.apagar(db, str(error))
        raise
    except nc.NubimetricsError:
        _aprender(db, cliente)
        nubimetrics_estado.fallo(db, ahora)
        raise
    _aprender(db, cliente)
    return respuesta


def _aprender(db: Session, cliente: nc.NubimetricsCliente) -> None:
    if cliente.limite_visto is not None:
        nubimetrics_estado.aprender(db, *cliente.limite_visto)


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
    nubimetrics_estado.purgar(db, ahora)
    db.commit()


def _fecha(texto: Any) -> Optional[date]:
    try:
        return date.fromisoformat(texto) if isinstance(texto, str) and texto else None
    except ValueError:
        return None


def mercado(
    db: Session,
    titulo: str,
    marca: Optional[str],
    categoria: Optional[str],
    actualizar: bool = False,
    usuario_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Listings matching `titulo` (+ `marca`, + leaf `categoria`), most units first, and a summary per model. A search
    not in the cache counts against `usuario_id`'s hourly cap."""
    argumentos: Dict[str, Any] = {"title": " ".join(titulo.lower().split()), "sort_by": "units", "page_size": 50}
    if marca and marca.strip():
        argumentos["brand"] = marca.strip().upper()
    if categoria and categoria.strip():
        argumentos["category_id"] = categoria.strip().upper()
    datos, obtenido = consultar(
        db,
        "meli_publication_explorer",
        argumentos,
        TTL_EXPLORADOR,
        actualizar,
        validar=_validar_explorador,
        usuario_id=usuario_id,
    )

    rango = datos.get("data_range") or {}
    desde, hasta = _fecha(rango.get("from_date")), _fecha(rango.get("to_date"))
    if desde and hasta and hasta < desde:
        desde = hasta = None
    dias = (hasta - desde).days + 1 if desde and hasta else None
    publicaciones = [_publicacion(p, dias) for p in datos.get("publications") or []]
    modelos = _por_modelo(publicaciones, dias)
    # Which of them we sell, read live from our products: never part of the cached answer.
    nubimetrics_nuestros.marcar(db, modelos)
    return {
        "desde": desde,
        "hasta": hasta,
        "dias": dias,
        "total_publicaciones": int(datos.get("total") or 0),
        "publicaciones": publicaciones,
        "modelos": modelos,
        "obtenido_en": obtenido,
        "aproximado": True,
    }


_NUMEROS = ("units", "cum_units", "price")
_TEXTOS = ("title", "seller", "brand", "model", "sku", "gtin", "category_name", "category_path", "creation_date")


def _es_numero(valor: Any) -> bool:
    return valor is None or (isinstance(valor, (int, float)) and not isinstance(valor, bool) and valor >= 0)


def _validar_explorador(datos: Dict[str, Any]) -> None:
    """The explorer's answer as the screens read it: a list of listings with non-negative numbers and texts."""
    publicaciones = datos.get("publications")
    rango = datos.get("data_range")
    validas = (
        isinstance(publicaciones, list)
        and _es_numero(datos.get("total"))
        and (rango is None or isinstance(rango, dict))
        and all(
            isinstance(p, dict)
            and all(_es_numero(p.get(k)) for k in _NUMEROS)
            and all(p.get(k) is None or isinstance(p.get(k), str) for k in _TEXTOS)
            for p in publicaciones
        )
    )
    if not validas:
        raise nc.NubimetricsError("Nubimetrics devolvió datos con una forma inesperada")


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
