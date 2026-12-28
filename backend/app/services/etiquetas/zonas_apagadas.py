"""Shipments of zones a logistics does not do (matrix "Zonas por logística", `logisticas_zonas`), wherever a logistics
is chosen for a Flex shipment.

It is a question, never a lock (owner, 28/12: a filter): the caller raises `FueraDeZona`, the screen asks, and with
`asignar_igual` it is assigned.

A label that already has the logistics keeps it when its zone is turned off: only a NEW choice is checked. A shipment
whose postal code nobody knows is always done. The postal code is the one its cordón and cost come from: the
transport's, when it goes through one, else the shipment's own.
"""

from collections.abc import Iterable, Mapping
from typing import Optional

from sqlalchemy.orm import Session

from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.etiqueta_envio_logistica_historial import EtiquetaEnvioLogisticaHistorial
from app.models.logistica import Logistica
from app.models.mercadolibre_order_shipping import MercadoLibreOrderShipping
from app.models.ml_orders_ops import MlShipmentOps
from app.models.transporte import Transporte
from app.services.logisticas_zonas import cps_apagados, zonas_de_cps


class FueraDeZona(Exception):
    """This logistics does not do the zone of the shipment, and nobody said to assign it all the same."""

    def __init__(self, logistica: str, zona: str) -> None:
        super().__init__(f"{logistica} no hace {zona}.")
        self.detail = {"code": "FUERA_DE_ZONA", "message": str(self), "logistica": logistica, "zona": zona}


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


def preguntar_etiqueta(db: Session, logistica: Logistica, shipping_id: str) -> None:
    """Raises `FueraDeZona` when this logistics does not do the zone of a loaded label."""
    zona = etiquetas_fuera_de_zona(db, logistica.id, [shipping_id]).get(shipping_id)
    if zona:
        raise FueraDeZona(logistica.nombre, zona)


def preguntar_destino(db: Session, logistica_id: Optional[int], cp: Optional[str]) -> None:
    """The same for a shipment that goes to `cp` (`cp_de_destino`)."""
    zona = fuera_de_zona(db, logistica_id, {"": cp}).get("")
    if zona:
        raise FueraDeZona(db.query(Logistica.nombre).filter(Logistica.id == logistica_id).scalar(), zona)


def anotar_aceptada(db: Session, etiqueta: EtiquetaEnvio, usuario_id: int, anterior_id: Optional[int] = None) -> None:
    """A shipment created with a logistics that does not do its zone, or moved there without changing it: who accepted
    it goes to the logistics history, whose trigger only sees the changes of logistics."""
    cp = cp_de_destino(db, etiqueta.transporte_id, etiqueta.manual_zip_code)
    if fuera_de_zona(db, etiqueta.logistica_id, {"": cp}):
        db.add(
            EtiquetaEnvioLogisticaHistorial(
                shipping_id=etiqueta.shipping_id,
                logistica_anterior_id=anterior_id,
                logistica_nueva_id=etiqueta.logistica_id,
                usuario_id=usuario_id,
                origen="manual",
            )
        )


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
