"""Shipments of zones a logistics does not do (matrix "Zonas por logística", `logisticas_zonas`), wherever a logistics
is chosen for a Flex shipment.

A label that already has the logistics keeps it when its zone is turned off: only a NEW choice is checked. A shipment
whose postal code nobody knows is always done. The postal code is the one its cordón and cost come from: the
transport's, when it goes through one, else the shipment's own.
"""

from collections.abc import Iterable, Mapping
from typing import Optional

from sqlalchemy.orm import Session

from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.mercadolibre_order_shipping import MercadoLibreOrderShipping
from app.models.ml_orders_ops import MlShipmentOps
from app.models.transporte import Transporte
from app.services.logisticas_zonas import cps_apagados, zonas_de_cps


def _zonas(db: Session, apagados: frozenset[str], cps: Mapping[str, Optional[str]]) -> dict[str, str]:
    afuera = {sid: cp.strip() for sid, cp in cps.items() if cp and cp.strip() in apagados}
    nombres = zonas_de_cps(db, set(afuera.values()))
    return {sid: _nombre(cp, *nombres[cp]) for sid, cp in afuera.items()}


def _nombre(cp: str, cordon: Optional[str], barrio: Optional[str]) -> str:
    zona = barrio or cordon
    return f"{zona} (CP {cp})" if zona else f"el CP {cp}"


def fuera_de_zona(db: Session, logistica_id: Optional[int], cps: Mapping[str, Optional[str]]) -> dict[str, str]:
    """Of these shipments (id -> postal code), the ones of a zone this logistics does not do, with the zone's name."""
    apagados = cps_apagados(db, logistica_id) if logistica_id is not None and cps else frozenset()
    return _zonas(db, apagados, cps) if apagados else {}


def etiquetas_fuera_de_zona(db: Session, logistica_id: int, shipping_ids: Iterable[str]) -> dict[str, str]:
    """The same for labels loaded in Envíos Flex, by their number."""
    apagados = cps_apagados(db, logistica_id)
    return _zonas(db, apagados, _cps_de_etiquetas(db, list(shipping_ids))) if apagados else {}


def cp_de_destino(db: Session, transporte_id: Optional[int], zip_code: Optional[str]) -> Optional[str]:
    """Where the logistics takes it: the transport, when there is one with a postal code."""
    if transporte_id is not None:
        cp = db.query(Transporte.cp).filter(Transporte.id == transporte_id).scalar()
        if cp:
            return cp
    return zip_code


def motivo(logistica: str, zona: str) -> str:
    return f"{logistica} no hace {zona}. Elegí otra logística, o prendele esa zona en Códigos Postales."


def _cps_de_etiquetas(db: Session, shipping_ids: list[str]) -> dict[str, Optional[str]]:
    filas = (
        db.query(EtiquetaEnvio.shipping_id, Transporte.cp, EtiquetaEnvio.manual_zip_code)
        .outerjoin(Transporte, EtiquetaEnvio.transporte_id == Transporte.id)
        .filter(EtiquetaEnvio.shipping_id.in_(shipping_ids))
    )
    cps: dict[str, Optional[str]] = {sid: transporte or manual for sid, transporte, manual in filas}
    faltan = [sid for sid, cp in cps.items() if not cp]
    if faltan:
        # The same source as the Envíos Flex list; a label printed a moment ago is only in the shipments of the
        # ingestion yet.
        de_gbp = (
            db.query(MercadoLibreOrderShipping.mlshippingid, MercadoLibreOrderShipping.mlzip_code)
            .filter(MercadoLibreOrderShipping.mlshippingid.in_(faltan))
            .order_by(MercadoLibreOrderShipping.mlm_id)
        )
        cps.update({sid: cp for sid, cp in de_gbp if cp})
        numericos = [int(sid) for sid in faltan if not cps[sid] and sid.isascii() and sid.isdigit()]
        if numericos:
            de_ml = db.query(MlShipmentOps.shipment_id, MlShipmentOps.receiver_address).filter(
                MlShipmentOps.shipment_id.in_(numericos)
            )
            cps.update({str(sid): str(d["zip_code"]) for sid, d in de_ml if (d or {}).get("zip_code")})
    return cps
