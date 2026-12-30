"""ML shipments whose label can be printed from Preparación, and printing them.

Source: `ml_shipments_ops` (status/substatus/logistic_type kept current by the ML ingestion), the orders that travel
in each shipment (`ml_orders_ops.shipping_id`, so a pack lists every order) and their lines (`ml_order_items_ops`).
A line's product is the ERP item whose code is the line's `seller_sku`; its dimensions come from `tb_item`.
The address type is ML's `receiver_address.delivery_preference`; the zone of a Flex or Turbo shipment is the cordón of
its zip code in `cp_cordones` (the table Envíos Flex uses). Colecta has no zone.

Printing downloads the labels from ML; ML itself moves a `ready_to_print` shipment to `printed` when its label is
downloaded, and the next ingestion sync takes it out of the pending list. A `printed` label can be downloaded again.
"""

import asyncio
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Awaitable, Callable, Collection, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from app.core.constants import BUSINESS_TIMEZONE
from app.models.codigo_postal_cordon import CodigoPostalCordon
from app.models.colecta import Colecta
from app.models.etiqueta_colecta import EtiquetaColecta
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.ml_orders_ops import MlOrderItemOps, MlOrdersOps, MlShipmentOps
from app.models.preparacion_etiquetas_config import CONFIG_ID, PreparacionEtiquetasConfig
from app.models.tb_item import TBItem
from app.services.etiquetas import zonas_apagadas
from app.services.preparacion_etiquetas import copias
from app.services.preparacion_etiquetas.clasificacion import Cortes, MedidasProducto, bulto
from app.services.preparacion_etiquetas.impresiones import reclamados_de
from app.services.preparacion_etiquetas.zpl import ETIQUETA, ids_en_zpl

FLEX = "flex"
TURBO = "turbo"
COLECTA = "colecta"
TIPOS = (FLEX, TURBO, COLECTA)
VARIOS = "varios"
TURBO_SHIPPING_METHOD_ID = "515282"
LOGISTICAS = ("self_service", "cross_docking")
PENDIENTE = "ready_to_print"
IMPRESO = "printed"
# Tomorrow's workload includes printed labels only while the parcel is still waiting for pickup.
PRINTED_BEFORE_DISPATCH = (IMPRESO, "ready_for_pickup")
DISPATCHED_SUBSTATUSES = {"picked_up", "in_hub", "in_packing_list", "authorized_by_carrier"}
DISPATCHED_STATUSES = {"shipped", "delivered", "not_delivered"}
# The historical lookup/reprint path still recognizes labels already at the hub.
IMPRESOS_ML = (*PRINTED_BEFORE_DISPATCH, "in_hub")
# ML has not enabled the label yet (`pending` / `buffered`): it cannot be printed.
RETENIDO = "pending"
# Address type, from ML's `receiver_address.delivery_preference`.
COMERCIAL = "comercial"
PARTICULAR = "particular"
SIN_DATO = "sin_dato"
DOMICILIOS = (COMERCIAL, PARTICULAR, SIN_DATO)
_DOMICILIO_ML = {"business": COMERCIAL, "residential": PARTICULAR}
# Zone of a Flex/Turbo shipment, from `cp_cordones`; a CP without a cordón is (mostly) the interior.
INTERIOR = "interior"
ZONAS = ("caba", "cordon_1", "cordon_2", "cordon_3", INTERIOR)
CON_ZONA = (FLEX, TURBO)
# A shipment ready to ship for longer than this is a stale row, not a label to print today.
VENTANA_DIAS = 30
# A shipment found by its number that ML does not have ready to ship anymore.
FUERA = {"cancelled": "cancelado"}
ZONA_NEGOCIO = ZoneInfo(BUSINESS_TIMEZONE)
# ML /shipment_labels accepts up to 50 shipment ids per call.
LOTE_ML = 50


def cargar_config(db: Session) -> PreparacionEtiquetasConfig:
    config = db.get(PreparacionEtiquetasConfig, CONFIG_ID)
    if config is None:
        raise LookupError("Falta la configuración de Etiquetas ML (migración 20270129_preparacion_tamanos_bulto)")
    return config


def cortes_de(config: PreparacionEtiquetasConfig) -> Cortes:
    return Cortes(
        Decimal(config.chico_max_volumen_cm3),
        Decimal(config.chico_max_peso_kg),
        Decimal(config.mediano_max_volumen_cm3),
        Decimal(config.mediano_max_peso_kg),
        Decimal(config.grande_lado_cm),
    )


def tipo_envio(envio: MlShipmentOps) -> str:
    if envio.logistic_type == "cross_docking":
        return COLECTA
    opcion = (envio.raw_shipment or {}).get("shipping_option") or {}
    return TURBO if str(opcion.get("shipping_method_id")) == TURBO_SHIPPING_METHOD_ID else FLEX


def dia_de_despacho(envio: MlShipmentOps) -> Optional[date]:
    """The Argentine day ML expects the shipment dispatched: the day of its dispatch cutoff,
    `shipping_option.estimated_delivery_time.pay_before` (09:00 of the colecta's day for Colecta). ML documents the
    commitment in `/shipments/{id}/sla` (`expected_date`), which we do not store; on prod the two fall on the same day.
    None when ML did not send it or it does not parse: the screen shows it as "sin fecha de despacho"."""
    opcion = (envio.raw_shipment or {}).get("shipping_option") or {}
    cutoff = (opcion.get("estimated_delivery_time") or {}).get("pay_before")
    if not isinstance(cutoff, str):
        return None
    try:
        momento = datetime.fromisoformat(cutoff.replace("Z", "+00:00"))
    except ValueError:
        return None
    if momento.tzinfo is None:
        return momento.date()
    return momento.astimezone(ZONA_NEGOCIO).date()


def dia_que_habilita(envio: MlShipmentOps) -> Optional[date]:
    """The day ML says it enables a held label, `shipping_option.buffering.date`. ML writes the plain day at 00:00Z (the
    same day as its dispatch, 71 of 71 on 28/12): taken as written, never moved to Argentina's zone. Only to show it:
    labels already enabled carry it too, so `status` decides."""
    opcion = (envio.raw_shipment or {}).get("shipping_option") or {}
    valor = (opcion.get("buffering") or {}).get("date")
    try:
        return date.fromisoformat(valor[:10]) if isinstance(valor, str) else None
    except ValueError:
        return None


def domicilio_de(envio: MlShipmentOps) -> str:
    return _DOMICILIO_ML.get((envio.receiver_address or {}).get("delivery_preference"), SIN_DATO)


def _clave_zona(cordon: Optional[str]) -> str:
    """'Cordón 1' / 'Cordon 1' -> 'cordon_1', 'CABA' -> 'caba'; anything else is the interior."""
    if not cordon:
        return INTERIOR
    sin_tilde = unicodedata.normalize("NFKD", cordon).encode("ascii", "ignore").decode()
    clave = "_".join(sin_tilde.lower().split())
    return clave if clave in ZONAS else INTERIOR


def _cp(envio: MlShipmentOps) -> Optional[str]:
    cp = (envio.receiver_address or {}).get("zip_code")
    return str(cp).strip() if cp else None


def fuera_de_zona(db: Session, logistica_id: Optional[int], envios: list) -> dict[str, str]:
    """The Flex/Turbo shipments of a zone the chosen mensajería does not do, with the zone's name."""
    if logistica_id is None:
        return {}
    cps = {str(e.shipment_id): _cp(e) for e in envios if tipo_envio(e) in CON_ZONA}
    return zonas_apagadas.fuera_de_zona(db, logistica_id, cps)


def zonas_de(db: Session, envios: list) -> dict[int, Optional[str]]:
    """Zone of each Flex/Turbo shipment; None for Colecta, which does not use cordones."""
    con_zona = [e for e in envios if tipo_envio(e) in CON_ZONA]
    cps = {cp for cp in map(_cp, con_zona) if cp}
    cordon_de = {}
    if cps:
        filas = db.query(CodigoPostalCordon.codigo_postal, CodigoPostalCordon.cordon)
        cordon_de = dict(filas.filter(CodigoPostalCordon.codigo_postal.in_(cps)).all())
    zonas: dict[int, Optional[str]] = {e.shipment_id: None for e in envios}
    for e in con_zona:
        zonas[e.shipment_id] = _clave_zona(cordon_de.get(_cp(e)))
    return zonas


# What `tipo_envio` and `dia_de_despacho` read of a shipment, without bringing ML's whole answer.
_SOLO_EL_DIA = (
    MlShipmentOps.shipment_id,
    MlShipmentOps.logistic_type,
    func.jsonb_build_object("shipping_option", MlShipmentOps.raw_shipment["shipping_option"], type_=JSONB).label(
        "raw_shipment"
    ),
)


def _envios(
    db: Session,
    status: str,
    substatus: Optional[tuple],
    shipment_ids: Optional[list[int]] = None,
    columnas: tuple = (MlShipmentOps,),
) -> list:
    q = db.query(*columnas).filter(
        MlShipmentOps.status == status,
        MlShipmentOps.logistic_type.in_(LOGISTICAS),
        MlShipmentOps.date_created >= datetime.now(timezone.utc) - timedelta(days=VENTANA_DIAS),
    )
    if substatus is not None:
        q = q.filter(MlShipmentOps.substatus.in_(substatus))
    if shipment_ids is not None:
        q = q.filter(MlShipmentOps.shipment_id.in_(shipment_ids))
    return q.order_by(MlShipmentOps.date_created, MlShipmentOps.shipment_id).all()


def envios_imprimibles(db: Session, incluir_impresos: bool, shipment_ids: Optional[list[int]] = None) -> list:
    return _envios(db, "ready_to_ship", (PENDIENTE, IMPRESO) if incluir_impresos else (PENDIENTE,), shipment_ids)


def envios_retenidos(db: Session, shipment_ids: Optional[list[int]] = None) -> list:
    """The shipments whose label ML has not enabled yet."""
    return _envios(db, RETENIDO, None, shipment_ids)


def es_de_la_vista(envio: MlShipmentOps, fecha: Optional[date]) -> bool:
    """Whether the shipment belongs to the list on screen, which is also what a print may take: with `fecha` ("Ver
    etiquetas de mañana"), exactly the ones to dispatch that day; without it, today's, the late ones and the ones ML
    gave no dispatch day. The two never mix."""
    dia = dia_de_despacho(envio)
    if fecha is not None:
        return dia == fecha
    return dia is None or dia <= datetime.now(ZONA_NEGOCIO).date()


def _is_dispatched(status: Optional[str], substatus: Optional[str]) -> bool:
    return status in DISPATCHED_STATUSES or substatus in DISPATCHED_SUBSTATUSES


def proximo_dia(db: Session, tipo: Optional[str]) -> dict:
    """The next dispatch day after today that has labels of this shipping type (a Sunday or a holiday has none), and how
    many can be printed, are printed already or ML still holds back. Tomorrow, in zero, when there is none. A day
    already printed whole is still the next one."""
    hoy = datetime.now(ZONA_NEGOCIO).date()
    pendientes = _envios(db, "ready_to_ship", (PENDIENTE,), columnas=_SOLO_EL_DIA)
    impresos = _envios(db, "ready_to_ship", PRINTED_BEFORE_DISPATCH, columnas=_SOLO_EL_DIA)
    retenidos = _envios(db, RETENIDO, None, columnas=_SOLO_EL_DIA)

    def dias(envios: list) -> dict[str, date]:
        con_dia = {str(e.shipment_id): dia_de_despacho(e) for e in envios if not tipo or tipo_envio(e) == tipo}
        return {sid: dia for sid, dia in con_dia.items() if dia is not None and dia > hoy}

    por_imprimir, ya_impresos, sin_habilitar = dias(pendientes), dias(impresos), dias(retenidos)
    todos = [*por_imprimir.values(), *ya_impresos.values(), *sin_habilitar.values()]
    fecha = min(todos, default=hoy + timedelta(days=1))
    del_dia = [sid for sid, dia in por_imprimir.items() if dia == fecha]
    # Printed from this tab, before ML's sync says so.
    reclamados = set(reclamados_de(db, del_dia))
    return {
        "fecha": fecha,
        "para_imprimir": len(del_dia) - len(reclamados),
        "impresas": sum(dia == fecha for dia in ya_impresos.values()) + len(reclamados),
        "sin_habilitar": sum(dia == fecha for dia in sin_habilitar.values()),
    }


def envios_por_id(db: Session, shipment_ids: set[str]) -> list:
    """These shipments in whatever state they are."""
    if not shipment_ids:
        return []
    q = db.query(MlShipmentOps).filter(MlShipmentOps.shipment_id.in_([int(sid) for sid in shipment_ids]))
    return q.order_by(MlShipmentOps.date_created, MlShipmentOps.shipment_id).all()


def _medidas_por_codigo(db: Session, codigos: set[str]) -> dict[str, tuple[Optional[str], MedidasProducto]]:
    if not codigos:
        return {}
    filas = db.query(
        TBItem.item_code,
        TBItem.item_desc,
        TBItem.item_weight,
        TBItem.item_volume,
        TBItem.item_wide,
        TBItem.item_large,
        TBItem.item_higth,
    ).filter(TBItem.item_code.in_(codigos))
    medidas: dict[str, tuple[Optional[str], MedidasProducto]] = {}
    for codigo, desc, peso, volumen, ancho, largo, alto in filas:
        # The same code may exist in several companies; keep the row that has a weight.
        if codigo in medidas and medidas[codigo][1].peso_g:
            continue
        medidas[codigo] = (desc, MedidasProducto(peso, volumen, ancho, largo, alto))
    return medidas


def precios_de(lineas: list, envio_de_orden: dict[int, int]) -> dict[int, Optional[Decimal]]:
    """ML sale price of each shipment: the sum of unit_price x quantity of every product of its orders (a pack has
    several), never the shipping cost. A shipment with a line without price or quantity has no price (None): a
    partial sum would understate what the parcel is worth."""
    precios: dict[int, Optional[Decimal]] = {}
    for line in lineas:
        envio = envio_de_orden[line.order_id]
        if line.unit_price is None or line.quantity is None:
            precios[envio] = None
        elif envio not in precios or precios[envio] is not None:
            precios[envio] = precios.get(envio, Decimal(0)) + Decimal(line.unit_price) * line.quantity
    return precios


def listar(
    db: Session,
    tipo: Optional[str],
    tamano: Optional[str],
    incluir_impresos: bool,
    domicilio: Optional[str] = None,
    zona: Optional[str] = None,
    precio_min: Optional[Decimal] = None,
    precio_max: Optional[Decimal] = None,
    buscar: Optional[list[int]] = None,
    fecha_despacho: Optional[date] = None,
    logistica_id: Optional[int] = None,
) -> list[dict]:
    """Printable shipments with their products, units, parcel size, address type, zone, ML sale price and dispatch
    day, oldest first. The price range leaves out the shipments priced outside it; a shipment without a price stays
    (S4). Only what ML expects dispatched today or earlier (late) is listed: a label for a later colecta or Flex day
    is not today's work; one without a dispatch day stays, marked "sin fecha de despacho".

    `fecha_despacho` ("Ver etiquetas de mañana"): only the ones to dispatch that day instead, plus the ones whose label
    ML has not enabled yet, marked `sin_habilitar`; its printed ones include what was printed on ML's own site.

    `logistica_id`, the chosen mensajería: the ones still to print of a zone it does not do are marked `fuera_de_zona`
    (the zone's name), never left out in silence.

    `buscar`: exactly these shipments, whatever the other filters but the shipping type, printed ones included. The ones
    whose label's copy is kept, in any state and of any day; the rest, with the dispatch day limit of the list."""
    guardados: set[str] = set()
    if buscar is not None:
        tamano = domicilio = zona = precio_min = precio_max = None
        incluir_impresos = True
        guardados = copias.con_copia(db, map(str, buscar))
    despacho = {}
    envios_del_dia = []
    encontrados = envios_imprimibles(db, incluir_impresos, buscar)
    retenidos: set[int] = set()
    if fecha_despacho is not None:
        if incluir_impresos:
            encontrados += _envios(db, "ready_to_ship", PRINTED_BEFORE_DISPATCH[1:], buscar)
        sin_habilitar = envios_retenidos(db, buscar)
        retenidos = {e.shipment_id for e in sin_habilitar}
        encontrados += sin_habilitar
    vistos = {str(e.shipment_id) for e in encontrados}
    encontrados += envios_por_id(db, guardados - vistos)
    for e in encontrados:
        if fecha_despacho is not None and _is_dispatched(e.status, e.substatus):
            continue
        if es_de_la_vista(e, fecha_despacho) or str(e.shipment_id) in guardados:
            despacho[e.shipment_id] = dia_de_despacho(e)
            envios_del_dia.append(e)
    envios = envios_del_dia
    # What this tab printed (or is printing) is not pending anymore, even before ML's sync moves it to `printed`.
    reclamados = reclamados_de(db, (str(e.shipment_id) for e in envios))
    if not incluir_impresos:
        envios = [e for e in envios if str(e.shipment_id) not in reclamados]
    if tipo:
        envios = [e for e in envios if tipo_envio(e) == tipo]
    if domicilio:
        envios = [e for e in envios if domicilio_de(e) == domicilio]
    zonas = zonas_de(db, envios)
    if zona:
        envios = [e for e in envios if zonas[e.shipment_id] == zona]
    if not envios:
        return []

    ids = [e.shipment_id for e in envios]
    orden_ids_directas = [e.order_id for e in envios if e.order_id]
    ordenes = (
        db.query(MlOrdersOps.order_id, MlOrdersOps.shipping_id)
        .filter(or_(MlOrdersOps.shipping_id.in_(ids), MlOrdersOps.order_id.in_(orden_ids_directas)))
        .all()
    )
    envio_de_orden = {o.order_id: o.shipping_id for o in ordenes if o.shipping_id in ids}
    for e in envios:
        if e.order_id:
            envio_de_orden.setdefault(e.order_id, e.shipment_id)

    lineas = db.query(MlOrderItemOps).filter(MlOrderItemOps.order_id.in_(list(envio_de_orden))).all()
    medidas = _medidas_por_codigo(db, {line.seller_sku for line in lineas if line.seller_sku})

    productos_por_envio: dict[int, dict[str, dict]] = {i: {} for i in ids}
    precios = precios_de(lineas, envio_de_orden)
    for line in lineas:
        codigo = line.seller_sku or line.item_id
        desc, _ = medidas.get(line.seller_sku, (None, None))
        producto = productos_por_envio[envio_de_orden[line.order_id]].setdefault(
            codigo, {"codigo": codigo, "descripcion": desc or line.title, "cantidad": 0}
        )
        producto["cantidad"] += line.quantity or 0

    cortes = cortes_de(cargar_config(db))
    ya_salidos = reclamados | guardados
    impreso = {e.shipment_id: e.substatus in IMPRESOS_ML or str(e.shipment_id) in ya_salidos for e in envios}
    originales = fechas_originales(db, [e for e in envios if impreso[e.shipment_id]])
    afuera = fuera_de_zona(db, logistica_id, [e for e in envios if not impreso[e.shipment_id]])
    resultado = []
    for e in envios:
        productos = list(productos_por_envio[e.shipment_id].values())
        b = bulto(((medidas.get(p["codigo"], (None, None))[1], p["cantidad"]) for p in productos), cortes)
        if not productos:
            b = bulto([(None, 1)], cortes)
        if tamano and b.tamano != tamano:
            continue
        precio = precios.get(e.shipment_id)
        if precio is not None and (
            (precio_min is not None and precio < precio_min) or (precio_max is not None and precio > precio_max)
        ):
            continue
        resultado.append(
            {
                "shipment_id": str(e.shipment_id),
                "tipo": tipo_envio(e),
                "domicilio": domicilio_de(e),
                "zona": zonas[e.shipment_id],
                "impreso": impreso[e.shipment_id],
                "fuera": None
                if e.status == "ready_to_ship" or e.shipment_id in retenidos
                else FUERA.get(e.status, "despachado"),
                "sin_habilitar": e.shipment_id in retenidos,
                "habilita_el": dia_que_habilita(e) if e.shipment_id in retenidos else None,
                "fuera_de_zona": afuera.get(str(e.shipment_id)),
                # Printed: the date of its first print, which a reprint keeps (no date modal on a reprint).
                "fecha_envio_original": originales.get(e.shipment_id),
                "fecha": e.date_created,
                "fecha_despacho": despacho[e.shipment_id],
                "productos": productos,
                "unidades": sum(p["cantidad"] for p in productos),
                "grupo": productos[0]["codigo"] if len(productos) == 1 else VARIOS,
                "tamano": b.tamano,
                "volumen_cm3": b.volumen_cm3,
                "peso_kg": b.peso_kg,
                "lado_max_cm": b.lado_max_cm,
                "precio": precio,
            }
        )
    return resultado


def fechas_originales(db: Session, envios: list) -> dict[int, date]:
    """The shipping date the first print registered each shipment with, the one a reprint keeps: Flex and Turbo, the
    `fecha_envio` of Envíos Flex (`etiquetas_envio`); Colecta, the date of the colecta its label is in. A shipment not
    loaded anywhere has none."""
    flex = {str(e.shipment_id): e.shipment_id for e in envios if tipo_envio(e) != COLECTA}
    colecta = {str(e.shipment_id): e.shipment_id for e in envios if tipo_envio(e) == COLECTA}
    fechas: dict[int, date] = {}
    if flex:
        filas = db.query(EtiquetaEnvio.shipping_id, EtiquetaEnvio.fecha_envio).filter(
            EtiquetaEnvio.shipping_id.in_(list(flex))
        )
        fechas.update({flex[sid]: fecha for sid, fecha in filas if fecha is not None})
    if colecta:
        filas = (
            db.query(EtiquetaColecta.shipping_id, Colecta.fecha)
            .join(Colecta, EtiquetaColecta.colecta_id == Colecta.id)
            .filter(EtiquetaColecta.shipping_id.in_(list(colecta)))
        )
        fechas.update({colecta[sid]: fecha for sid, fecha in filas})
    return fechas


@dataclass
class Impresion:
    # What each ML call returned, in order: (family, ZPL). One ZPL holds several labels; `quitar` removes single ones.
    respuestas: list[tuple[str, str]] = field(default_factory=list)
    impresos: list[str] = field(default_factory=list)
    errores: list[dict] = field(default_factory=list)
    # Printed from our copy, without asking ML for the label.
    copias: list[str] = field(default_factory=list)
    # Shipments whose claim this print lost while downloading (another print took it over): never delivered.
    perdidos: list[str] = field(default_factory=list)
    # Shipments that failed only because ML was down or saturated, after the automatic retries: worth one more try.
    reintentables: list[str] = field(default_factory=list)

    @property
    def partes(self) -> list[str]:
        return [zpl for _, zpl in self.respuestas]

    @property
    def zpl_flex(self) -> list[str]:
        return [zpl for fam, zpl in self.respuestas if fam != COLECTA]

    @property
    def zpl_colecta(self) -> list[str]:
        return [zpl for fam, zpl in self.respuestas if fam == COLECTA]

    def usar_copias(self, etiquetas: dict[str, str], familia: dict[str, str]) -> None:
        """Deliver our copy of these labels: they are printed ones, after what ML gave."""
        for sid, zpl in etiquetas.items():
            self.respuestas.append((familia[sid], zpl))
        self.impresos.extend(etiquetas)
        self.copias.extend(etiquetas)

    def quitar(self, ids: set[str], error: str) -> None:
        """Drop the labels of `ids` from the ZPL (each `^XA...^XZ` label whose QR names one of them), take them out of
        `impresos` and report them in `errores` and `perdidos`: their bytes are never delivered."""
        if not ids:
            return
        self.respuestas = [(fam, sin_etiquetas_de(zpl, ids)) for fam, zpl in self.respuestas]
        self.respuestas = [(fam, zpl) for fam, zpl in self.respuestas if zpl.strip()]
        quitados = [sid for sid in self.impresos if sid in ids]
        self.impresos = [sid for sid in self.impresos if sid not in ids]
        for sid in quitados:
            if sid not in self.perdidos:
                self.perdidos.append(sid)
        self.errores.extend({"shipment_id": sid, "error": error} for sid in quitados)


def sin_etiquetas_de(zpl: str, ids: set[str]) -> str:
    """`zpl` without the labels whose ML QR names one of `ids`; every other byte is kept as it came."""
    partes: list[str] = []
    fin = 0
    for etiqueta in ETIQUETA.finditer(zpl):
        if not (ids_en_zpl(etiqueta.group()) & ids):
            partes.append(etiqueta.group())
        fin = etiqueta.end()
    partes.append(zpl[fin:])
    return "".join(partes)


def _tramos(ids: list[str], familia: dict[str, str]) -> list[tuple[str, list[str]]]:
    """Consecutive ids of the same family (Flex/Turbo vs Colecta), cut at LOTE_ML, in the order asked."""
    tramos: list[tuple[str, list[str]]] = []
    for sid in ids:
        if tramos and tramos[-1][0] == familia[sid] and len(tramos[-1][1]) < LOTE_ML:
            tramos[-1][1].append(sid)
        else:
            tramos.append((familia[sid], [sid]))
    return tramos


@dataclass
class Pedido:
    """The asked shipments (deduplicated, in order), the printable ones, and for each printable one its family
    (Flex/Turbo vs Colecta for the ML calls), its shipping type and whether ML already marked it printed."""

    pedidos: list[str]
    validos: list[str]
    familia: dict[str, str]
    tipos: dict[str, str]
    impresos_ml: set[str]
    errores: list[dict]


def impresa_en_ml(envio_ml: dict) -> bool:
    """ML's own answer: the label was printed at ML (from ML itself or by any download), whatever our copy says."""
    return envio_ml.get("substatus") == IMPRESO or bool(envio_ml.get("date_first_printed"))


SIN_CONFIRMAR = "No se pudo confirmar con ML si ya está impresa; reintentá"


def de_otra_lista(envio: MlShipmentOps) -> str:
    dia = dia_de_despacho(envio)
    cuando = f"se despacha el {dia:%d/%m}" if dia else "ML no mandó su día de despacho"
    return f"No es de esta lista: {cuando}. Actualizá la lista"


def validar_pedido(
    db: Session,
    shipment_ids: list[str],
    en_ml: Optional[dict[str, dict]] = None,
    exigir_ml: bool = False,
    fecha_despacho: Optional[date] = None,
    logistica_id: Optional[int] = None,
    asignar_igual: Collection[str] = (),
) -> Pedido:
    """The asked shipments that can be printed now (pending or already printed at ML), and why the rest not.

    `en_ml` is what ML answers right now for the asked shipments (GET /shipments, read before deciding): it wins over
    our stored copy, which can be stale (16/12: labels printed from ML still `ready_to_print` here). A shipment ML no
    longer has ready to ship (cancelled, pack split) is not printable; one ML printed is `impresos_ml`. With
    `exigir_ml` (every print but an explicit reprint) a shipment ML did not answer (error, 429, out of time) is not
    printed (`SIN_CONFIRMAR`): our copy alone could print it twice. Without it, our copy decides.

    `fecha_despacho` is the day of the list it was printed from (None = today's list): one of another day is refused
    (`es_de_la_vista`), so a batch never mixes them. `logistica_id` is the chosen mensajería: a shipment of a zone it
    does not do is refused, unless the person accepted it (`asignar_igual`). A reprint is of a label already out, of any day and whoever took it."""
    en_ml = en_ml or {}
    pedidos = list(dict.fromkeys(str(s) for s in shipment_ids))
    # ASCII digits only: str.isdigit() also takes "²", which int() refuses.
    numericos = [int(s) for s in pedidos if s.isascii() and s.isdigit()]
    # A reprint also takes the ones past `printed` (a Colecta printed on ML's site): ML says whether it gives the label.
    substatus = (PENDIENTE, IMPRESO) if exigir_ml else (PENDIENTE, *IMPRESOS_ML)
    imprimibles = {str(e.shipment_id): e for e in _envios(db, "ready_to_ship", substatus, numericos)}
    imprimibles = {
        sid: e for sid, e in imprimibles.items() if en_ml.get(sid, {}).get("status", "ready_to_ship") == "ready_to_ship"
    }
    # A parcel can leave between opening tomorrow's list and printing it. Trust ML's fresh substatus in that case.
    if exigir_ml and fecha_despacho is not None:
        imprimibles = {
            sid: e
            for sid, e in imprimibles.items()
            if not _is_dispatched(en_ml.get(sid, {}).get("status"), en_ml.get(sid, {}).get("substatus"))
        }
    # Only a label our copy still has pending can be printed twice by trusting it; one stored printed is refused anyway.
    sin_confirmar = (
        {sid for sid, e in imprimibles.items() if sid not in en_ml and e.substatus == PENDIENTE} if exigir_ml else set()
    )
    motivos = {sid: SIN_CONFIRMAR for sid in sin_confirmar}
    if exigir_ml:
        motivos |= {sid: de_otra_lista(e) for sid, e in imprimibles.items() if not es_de_la_vista(e, fecha_despacho)}
        afuera = fuera_de_zona(db, logistica_id, list(imprimibles.values()))
        motivos |= {
            sid: f"La mensajería elegida no hace {zona}" for sid, zona in afuera.items() if sid not in asignar_igual
        }
    validos = [sid for sid in pedidos if sid in imprimibles and sid not in motivos]
    errores = [
        {"shipment_id": sid, "error": motivos.get(sid, "El envío no está listo para imprimir")}
        for sid in pedidos
        if sid not in validos
    ]
    tipos = {sid: tipo_envio(imprimibles[sid]) for sid in validos}
    familia = {sid: COLECTA if tipo == COLECTA else FLEX for sid, tipo in tipos.items()}
    impresos_ml = {
        sid for sid in validos if imprimibles[sid].substatus in IMPRESOS_ML or impresa_en_ml(en_ml.get(sid, {}))
    }
    return Pedido(pedidos, validos, familia, tipos, impresos_ml, errores)


PERDIDA = "Otra impresión tomó este envío mientras se descargaba: no se entregó su etiqueta para no duplicarla"

# ML answers that mean "not now" (saturated, down, unreachable), never "this label cannot be printed": the same call is
# asked again after each wait of `ESPERAS_ML` (seconds), and only then given up as a failure worth retrying later.
TRANSITORIOS = {"ML_RATE_LIMITED", "ML_SERVER_ERROR", "CONNECTION_ERROR", "HTTP_ERROR"}
ESPERAS_ML = (2.0, 4.0, 8.0)


async def descargar_etiquetas(
    validos: list[str],
    familia: dict[str, str],
    fetch: Callable[[list[str]], Awaitable[dict]],
    latido: Optional[Callable[[], Awaitable[set[str]]]] = None,
) -> Impresion:
    """Downloads the ZPL of `validos` from ML, in that order, without touching the database.

    `fetch` is `ml_webhook_service.fetch_shipment_labels_zpl`. A batch ML refuses is retried one shipment at a time,
    so one bad shipment does not block the rest. Within one ML call the labels come in the order ML returns them.

    `latido`, called before EVERY ML call, keeps this print's claims alive (a long print never looks abandoned) and
    returns the shipments it still owns: one it lost is not downloaded and lands in `perdidos`.

    A call ML answers with a `TRANSITORIOS` error is asked again by itself after each wait of `ESPERAS_ML`, so the user
    never retries label by label. Only a batch ML refuses for good (a shipment it cannot print) is split one by one.
    What still failed for a transient reason lands in `reintentables`.
    """
    impresion = Impresion()

    async def propios(ids: list[str]) -> list[str]:
        if latido is None:
            return ids
        vigentes = await latido()
        for sid in ids:
            if sid not in vigentes and sid not in impresion.perdidos:
                impresion.perdidos.append(sid)
                impresion.errores.append({"shipment_id": sid, "error": PERDIDA})
        return [sid for sid in ids if sid in vigentes]

    async def pedir(ids: list[str]) -> tuple[list[str], dict]:
        """One ML call for `ids`, asked again after each wait while ML answers a transient error."""
        res = await fetch(ids)
        for espera in ESPERAS_ML:
            if res["ok"] or res.get("code") not in TRANSITORIOS:
                break
            await asyncio.sleep(espera)
            ids = await propios(ids)
            if not ids:
                break
            res = await fetch(ids)
        return ids, res

    for fam, tramo in _tramos(validos, familia):
        tramo = await propios(tramo)
        if not tramo:
            continue
        tramo, res = await pedir(tramo)
        intentos = [(tramo, res)]
        if not res["ok"] and len(tramo) > 1 and res.get("code") not in TRANSITORIOS:
            intentos = []
            for sid in tramo:
                uno = await propios([sid])
                if uno:
                    intentos.append(await pedir(uno))
        for ids, r in intentos:
            if not ids:
                continue
            if not r["ok"]:
                impresion.errores.extend({"shipment_id": sid, "error": r.get("error", "Error de ML")} for sid in ids)
                if r.get("code") in TRANSITORIOS:
                    impresion.reintentables.extend(ids)
                continue
            impresion.respuestas.append((fam, r["zpl"]))
            # Printed means its label came back: ML may answer a batch without some of the asked labels.
            llegaron = ids_en_zpl(r["zpl"])
            impresion.impresos.extend(sid for sid in ids if sid in llegaron)
            impresion.errores.extend(
                {"shipment_id": sid, "error": "ML no devolvió su etiqueta"} for sid in ids if sid not in llegaron
            )
    return impresion
