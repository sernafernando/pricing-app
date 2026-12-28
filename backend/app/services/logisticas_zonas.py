"""Zones of each logistics: the postal codes it does not do, and the cordón and barrio of a postal code.

The barrio's name: the one written by hand (`cp_cordones.barrio`), or ML's city (`cp_cordones.localidad`) unless it only
says the whole city ("Capital Federal"), which is no barrio. Barrios are grouped by `clave_barrio`, so the same name with
other accents or capitals is one group.
"""

import unicodedata
from collections.abc import Collection, Iterable
from typing import Optional

from sqlalchemy import Subquery, func
from sqlalchemy.orm import Session

from app.models.codigo_postal_cordon import CodigoPostalCordon
from app.models.logistica_cp_apagado import LogisticaCpApagado
from app.models.mercadolibre_order_shipping import MercadoLibreOrderShipping


def clave_barrio(nombre: str) -> str:
    """'  Cañuelas ' / 'CANUELAS' -> 'canuelas'."""
    sin_tildes = "".join(c for c in unicodedata.normalize("NFKD", nombre) if not unicodedata.combining(c))
    return " ".join(sin_tildes.lower().replace(".", " ").split())


# What ML writes as the city when it does not know the barrio.
_GENERICOS = frozenset(
    {
        "argentina",
        "buenos aires",
        "caba",
        "c a b a",
        "capital",
        "capital federal",
        "ciudad autonoma de buenos aires",
        "ciudad autonoma buenos aires",
        "ciudad de buenos aires",
        "gba",
        "gran buenos aires",
    }
)


def barrio_de(manual: Optional[str], localidad: Optional[str]) -> Optional[str]:
    """The barrio of a postal code, None when nobody knows it."""
    if manual and manual.strip():
        return " ".join(manual.split())
    if not localidad or not localidad.strip():
        return None
    nombre = " ".join(localidad.split())
    if clave_barrio(nombre) in _GENERICOS:
        return None
    return nombre.title() if nombre.isupper() or nombre.islower() else nombre


def cps_apagados(db: Session, logistica_id: int) -> frozenset[str]:
    """The postal codes this logistics does NOT do, trimmed. Empty = it does all of them."""
    filas = db.query(LogisticaCpApagado.codigo_postal).filter(LogisticaCpApagado.logistica_id == logistica_id)
    return frozenset(cp for (cp,) in filas)


def zonas_de_cps(db: Session, cps: Iterable[str]) -> dict[str, tuple[Optional[str], Optional[str]]]:
    """(cordón, barrio) of each postal code; (None, None) for one we do not know. One that nobody registered yet takes
    the city of its ML shipments, as the matrix does."""
    zonas: dict[str, tuple[Optional[str], Optional[str]]] = {cp: (None, None) for cp in cps}
    sin_nombre = set(zonas)
    if zonas:
        filas = db.query(
            CodigoPostalCordon.codigo_postal,
            CodigoPostalCordon.cordon,
            CodigoPostalCordon.barrio,
            CodigoPostalCordon.localidad,
        ).filter(CodigoPostalCordon.codigo_postal.in_(zonas))
        for cp, cordon, barrio, localidad in filas:
            zonas[cp] = (cordon, barrio_de(barrio, localidad))
            if barrio or localidad:
                sin_nombre.discard(cp)
    if sin_nombre:
        ciudades = cps_de_flex(db, sin_nombre)
        for cp, ciudad in db.query(ciudades.c.cp, ciudades.c.localidad_frecuente):
            zonas[cp] = (zonas[cp][0], barrio_de(None, ciudad))
    return zonas


def cps_del_barrio(db: Session, cordon: Optional[str], barrio: str) -> set[str]:
    """The registered postal codes of a barrio of that cordón, also the ones that never had a shipment."""
    clave = clave_barrio(barrio)
    filas = db.query(CodigoPostalCordon.codigo_postal, CodigoPostalCordon.barrio, CodigoPostalCordon.localidad).filter(
        CodigoPostalCordon.cordon.is_not_distinct_from(cordon)
    )
    return {cp for cp, a_mano, localidad in filas if clave_barrio(barrio_de(a_mano, localidad) or "") == clave}


def cps_de_flex(db: Session, solo: Optional[Collection[str]] = None) -> Subquery:
    """Every postal code of ML's Flex shipments (`cp`), or only these ones, with ML's most frequent city and how many
    shipments it had."""
    consulta = (
        db.query(
            MercadoLibreOrderShipping.mlzip_code.label("cp"),
            func.mode().within_group(MercadoLibreOrderShipping.mlcity_name).label("localidad_frecuente"),
            func.count().label("cantidad_envios"),
        )
        .filter(
            MercadoLibreOrderShipping.ml_logistic_type == "self_service",
            MercadoLibreOrderShipping.mlzip_code.isnot(None),
            MercadoLibreOrderShipping.mlzip_code != "",
        )
        .group_by(MercadoLibreOrderShipping.mlzip_code)
    )
    if solo is not None:
        consulta = consulta.filter(MercadoLibreOrderShipping.mlzip_code.in_(solo))
    return consulta.subquery()
