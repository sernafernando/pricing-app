import logging
import math
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, Optional, Tuple
from app.models.tipo_cambio import TipoCambio
from app.models.comision_config import SubcategoriaGrupo, ComisionListaGrupo
from app.models.comision_versionada import ComisionVersion, ComisionBase, ComisionAdicionalCuota
from app.models.pricing_constants import PricingConstants
from app.models.producto import ProductoERP, ProductoPricing
from app.services.envio_tramos import costo_envio_para
from sqlalchemy.orm import Session
from sqlalchemy import and_, or_
from datetime import date

logger = logging.getLogger(__name__)

# Constantes de tiers de ML (valores por defecto si no hay en BD)
MONTOT1 = 15000
MONTOT2 = 24000
MONTOT3 = 33000
TIER1 = 1095
TIER2 = 2190
TIER3 = 2628
VARIOS_DEFAULT = 6.5
# Costo D % default (`app.services.costo_d.PORCENTAJE_DEFAULT`), for when no constants row is in force.
COSTO_D_DEFAULT = 6.5
GRUPO_DEFAULT = 1  # Grupo por defecto si la subcategoría no está asignada


def obtener_constantes_pricing(db: Session) -> Dict[str, float]:
    """Obtiene las constantes de pricing vigentes desde la base de datos"""
    # Ordenar por fecha_desde DESC para tomar la versión más reciente si hay múltiples vigentes
    constants = (
        db.query(PricingConstants)
        .filter(
            and_(
                PricingConstants.fecha_desde <= date.today(),
                or_(PricingConstants.fecha_hasta.is_(None), PricingConstants.fecha_hasta >= date.today()),
            )
        )
        .order_by(PricingConstants.fecha_desde.desc())
        .first()
    )

    if constants:
        return {
            "monto_tier1": float(constants.monto_tier1),
            "monto_tier2": float(constants.monto_tier2),
            "monto_tier3": float(constants.monto_tier3),
            "tier1": float(constants.comision_tier1),
            "tier2": float(constants.comision_tier2),
            "tier3": float(constants.comision_tier3),
            "varios": float(constants.varios_porcentaje),
            "costo_d": float(constants.costo_d_porcentaje),
            "grupo_default": constants.grupo_comision_default,
            "markup_adicional_cuotas": float(constants.markup_adicional_cuotas),
            "comision_tienda_nube": float(constants.comision_tienda_nube),
        }

    # Valores por defecto si no hay constantes en BD
    return {
        "monto_tier1": MONTOT1,
        "monto_tier2": MONTOT2,
        "monto_tier3": MONTOT3,
        "tier1": TIER1,
        "tier2": TIER2,
        "tier3": TIER3,
        "varios": VARIOS_DEFAULT,
        "costo_d": COSTO_D_DEFAULT,
        "grupo_default": GRUPO_DEFAULT,
        "markup_adicional_cuotas": 4.0,
        "comision_tienda_nube": 1.0,
    }


def obtener_tipo_cambio_actual(db: Session, moneda: str = "USD") -> Optional[float]:
    """Obtiene el tipo de cambio de venta actual"""
    tc = db.query(TipoCambio).filter(TipoCambio.moneda == moneda, TipoCambio.fecha == date.today()).first()

    if tc:
        return tc.venta

    tc = db.query(TipoCambio).filter(TipoCambio.moneda == moneda).order_by(TipoCambio.fecha.desc()).first()

    return tc.venta if tc else None


def moneda_de(raw: object) -> str:
    """A cost currency as the screens compare it: an enum's value, trimmed and upper case; none or blank is ARS
    (the markup path's `moneda_costo or "ARS"`)."""
    texto = str(getattr(raw, "value", raw) or "").strip().upper()
    return texto or "ARS"


def convertir_a_pesos(costo: Optional[float], moneda: str, tipo_cambio: Optional[float]) -> Optional[float]:
    """Convierte costo a pesos argentinos (la moneda normalizada con `moneda_de`). An unknown cost (None) stays unknown,
    never 0 (owner rule)."""
    if costo is None:
        return None
    if moneda_de(moneda) == "ARS":
        return costo
    if tipo_cambio:
        return costo * tipo_cambio
    return costo


SIN_COSTO_ERROR = "Sin costo en pesos (sin costo, o costo USD sin tipo de cambio): no se calcula"
# Every net price divides by the VAT: without it there is no markup, no commission and no price.
SIN_IVA_ERROR = "El producto no tiene IVA cargado y sin IVA no se puede calcular el precio. Cargalo en el ERP"


# `costo_ars` default of the markup helpers: the caller has not resolved the cost (they read it). A resolved None is
# an unknown cost and stays unknown, without asking the reader again.
NO_RESUELTO: Any = object()


def costos_ars_actuales(db: Session, item_ids, tipo_cambio: Optional[float] = None) -> Dict[int, Optional[float]]:
    """The current cost in pesos that every price and markup is computed with: costo SI (S13, "es el que van a usar
    todas las partes de la empresa", L6), or the list cost when the product has none (`lote`'s 'lista' fallback, Q1),
    in the product's cost currency converted at `tipo_cambio` (None: the latest USD rate). A USD cost is never
    re-read as pesos (L18). One query for all ids. None when the cost is unknown (no cost, or a USD cost without a
    rate): NULL stays NULL, never 0 (interfaz §7), and the ids are logged once per call."""
    from app.services.costo_si import lote

    return costos_ars_de(lote.actuales(db, item_ids, tipo_cambio=tipo_cambio))


def costos_ars_de(costos) -> Dict[int, Optional[float]]:
    """`costos_ars_actuales` over costs already read with `lote.actuales` (a page that also shows them reads once)."""
    ars = {i: float(c.costo_ars) if c.costo_ars is not None else None for i, c in costos.items()}
    sin_costo = sorted(i for i, c in costos.items() if c.costo is None)
    sin_tasa = sorted(i for i, c in costos.items() if c.costo is not None and c.costo_ars is None)
    if sin_costo or sin_tasa:
        logger.info("costo SI pricing: no cost in pesos (sin_costo %s, sin_tipo_cambio %s)", sin_costo, sin_tasa)
    return ars


def costo_ars_actual(db: Session, item_id: int, tipo_cambio: Optional[float] = None) -> Optional[float]:
    """`costos_ars_actuales` for one product (None when unknown)."""
    return costos_ars_actuales(db, [item_id], tipo_cambio).get(item_id)


def costo_ars_y_fuente(
    db: Session, item_id: int, tipo_cambio: Optional[float] = None
) -> Tuple[Optional[float], Optional[str]]:
    """`costo_ars_actual` plus where it came from, in the same single read: `lote.FUENTE_COSTO_SI` (a costo SI step),
    `lote.FUENTE_LISTA` (the ERP list-cost fallback; a combo with any component on it) or None (unknown)."""
    from app.services.costo_si import lote

    costos = lote.actuales(db, [item_id], tipo_cambio=tipo_cambio)
    costo = costos.get(item_id)
    return costos_ars_de(costos).get(item_id), costo.fuente if costo is not None else None


def markup_sobre_costo(limpio: float, costo_ars: Optional[float]) -> Optional[float]:
    """`calcular_markup` (a ratio) over a resolved cost; None when the cost is unknown, never a made-up 0."""
    return None if costo_ars is None else calcular_markup(limpio, costo_ars)


def pct(ratio: Optional[float]) -> Optional[float]:
    """A markup ratio as a percentage rounded to 2 decimals; None stays None."""
    return None if ratio is None else round(ratio * 100, 2)


def redondear(valor: Optional[float], decimales: int = 2) -> Optional[float]:
    """`round`, with None staying None (an unknown cost in a response)."""
    return None if valor is None else round(valor, decimales)


def obtener_grupo_subcategoria(db: Session, subcategoria_id: int) -> int:
    """Obtiene el grupo al que pertenece una subcategoría. Si no existe, retorna grupo 1"""
    mapping = db.query(SubcategoriaGrupo).filter(SubcategoriaGrupo.subcat_id == subcategoria_id).first()
    return mapping.grupo_id if mapping else GRUPO_DEFAULT


def obtener_envio_promedio_grupo(db: Session, grupo_id: int) -> float:
    """Obtiene el costo de envío promedio para productos activos de un grupo

    Args:
        db: Sesión de base de datos
        grupo_id: ID del grupo de comisión

    Returns:
        Costo de envío promedio del grupo, o 0 si no hay datos
    """
    from app.models.producto import ProductoERP
    from sqlalchemy import func

    # Obtener subcategorías del grupo
    subcategorias = db.query(SubcategoriaGrupo.subcat_id).filter(SubcategoriaGrupo.grupo_id == grupo_id).all()

    if not subcategorias:
        return 0.0

    subcat_ids = [s[0] for s in subcategorias]

    # Calcular promedio de envío para productos activos con envío > 0
    resultado = (
        db.query(func.avg(ProductoERP.envio))
        .filter(ProductoERP.subcategoria_id.in_(subcat_ids), ProductoERP.activo == True, ProductoERP.envio > 0)
        .scalar()
    )

    return float(resultado) if resultado else 0.0


def obtener_comision_versionada(
    db: Session, grupo_id: int, pricelist_id: int, fecha: Optional[date] = None
) -> Optional[float]:
    """
    Obtiene la comisión para un grupo y pricelist en una fecha específica.
    Usa el sistema versionado de comisiones.

    Args:
        db: Sesión de base de datos
        grupo_id: ID del grupo de comisión
        pricelist_id: ID de la lista de precios (4=clasica, 17=3c, 14=6c, 13=9c, 23=12c)
        fecha: Fecha para la cual obtener comisión (por defecto hoy)

    Returns:
        Comisión en porcentaje (ej: 15.5 para 15.5%) o None si no se encuentra
    """
    # Mapeo de pricelists PVP a Web (mismas comisiones)
    pricelist_pvp_to_web = {
        12: 4,  # PVP Clásica -> Web Clásica
        18: 17,  # PVP 3C -> Web 3C
        19: 14,  # PVP 6C -> Web 6C
        20: 13,  # PVP 9C -> Web 9C
        21: 23,  # PVP 12C -> Web 12C
    }

    # Si es una pricelist PVP, usar la equivalente Web
    pricelist_id = pricelist_pvp_to_web.get(pricelist_id, pricelist_id)

    if fecha is None:
        fecha = date.today()

    # Obtener versión vigente para la fecha
    version = (
        db.query(ComisionVersion)
        .filter(
            and_(
                ComisionVersion.fecha_desde <= fecha,
                or_(ComisionVersion.fecha_hasta.is_(None), ComisionVersion.fecha_hasta >= fecha),
                ComisionVersion.activo == True,
            )
        )
        .first()
    )

    if not version:
        # No hay versión activa para esta fecha
        return None

    # Obtener comisión base para este grupo
    comision_base_obj = (
        db.query(ComisionBase)
        .filter(and_(ComisionBase.version_id == version.id, ComisionBase.grupo_id == grupo_id))
        .first()
    )

    if not comision_base_obj:
        return None

    comision_base = float(comision_base_obj.comision_base)

    # Si es lista 4 (clásica), retornar solo la base
    if pricelist_id == 4:
        return comision_base

    # Mapeo de pricelist_id a cantidad de cuotas
    pricelist_to_cuotas = {
        17: 3,  # ML PREMIUM 3C
        14: 6,  # ML PREMIUM 6C
        13: 9,  # ML PREMIUM 9C
        23: 12,  # ML PREMIUM 12C
    }

    cuotas = pricelist_to_cuotas.get(pricelist_id)
    if cuotas is None:
        # Si no es una lista de cuotas conocida, retornar la base
        return comision_base

    # Obtener adicional para estas cuotas
    adicional_obj = (
        db.query(ComisionAdicionalCuota)
        .filter(and_(ComisionAdicionalCuota.version_id == version.id, ComisionAdicionalCuota.cuotas == cuotas))
        .first()
    )

    if not adicional_obj:
        return comision_base

    adicional = float(adicional_obj.adicional)
    return comision_base + adicional


def obtener_comision_base_legacy(db: Session, pricelist_id: int, grupo_id: int) -> Optional[float]:
    """Función legacy para obtener comisiones del sistema antiguo (fallback)"""
    comision = (
        db.query(ComisionListaGrupo)
        .filter(
            ComisionListaGrupo.pricelist_id == pricelist_id,
            ComisionListaGrupo.grupo_id == grupo_id,
            ComisionListaGrupo.activo == True,
        )
        .first()
    )
    return float(comision.comision_porcentaje) if comision else None


def obtener_comision_base(
    db: Session, pricelist_id: int, grupo_id: int, fecha: Optional[date] = None
) -> Optional[float]:
    """
    Obtiene la comisión base para una lista y grupo específicos.
    Ahora usa el sistema versionado con fallback al legacy.
    """
    return obtener_comision_versionada(db, grupo_id, pricelist_id, fecha)


@dataclass
class ContextoPricing:
    """Per-batch memo of the pricing inputs every product of a batch shares: the constants, each subcategoría's group
    and each (list, group) base commission, loaded once per batch instead of once per product (N+1).

    Build one per batch (a bulk request, one recompute call) and pass it down; it is never invalidated, so it must
    not outlive the batch."""

    db: Session
    _constantes: Optional[Dict[str, float]] = field(default=None, init=False, repr=False)
    _grupos: Dict[Optional[int], int] = field(default_factory=dict, init=False, repr=False)
    _comisiones: Dict[Tuple[int, int], Optional[float]] = field(default_factory=dict, init=False, repr=False)
    _ofertas: Dict[int, Optional[Tuple[Any, Any]]] = field(default_factory=dict, init=False, repr=False)

    @property
    def constantes(self) -> Dict[str, float]:
        if self._constantes is None:
            self._constantes = obtener_constantes_pricing(self.db)
        return self._constantes

    def grupo(self, subcategoria_id: Optional[int]) -> int:
        if subcategoria_id not in self._grupos:
            self._grupos[subcategoria_id] = obtener_grupo_subcategoria(self.db, subcategoria_id)
        return self._grupos[subcategoria_id]

    def comision(self, pricelist_id: int, grupo_id: int) -> Optional[float]:
        clave = (pricelist_id, grupo_id)
        if clave not in self._comisiones:
            self._comisiones[clave] = obtener_comision_base(self.db, pricelist_id, grupo_id)
        return self._comisiones[clave]

    def precargar_ofertas(self, item_ids: Iterable[int], *, lote_nuevo: bool = False) -> None:
        """Read the publications and today's offers of `item_ids` in two queries, for `oferta_vigente`. `lote_nuevo`
        drops the previous chunk's offers first, so a pass that reuses one context over the whole catalog (the dollar
        pass, the sync) holds one chunk's offers at a time."""
        if lote_nuevo:
            self._ofertas = {}
        faltan = sorted({i for i in item_ids if i not in self._ofertas})
        if not faltan:
            return
        from app.models.oferta_ml import OfertaML
        from app.models.publicacion_ml import PublicacionML

        hoy = date.today()
        pubs = (
            self.db.query(PublicacionML)
            .filter(PublicacionML.item_id.in_(faltan))
            .order_by(PublicacionML.item_id, PublicacionML.id)
            .all()
        )
        mejor_por_mla: Dict[str, Any] = {}
        if pubs:
            ofertas = (
                self.db.query(OfertaML)
                .filter(
                    OfertaML.mla.in_({p.mla for p in pubs}),
                    OfertaML.fecha_desde <= hoy,
                    OfertaML.fecha_hasta >= hoy,
                    OfertaML.pvp_seller.isnot(None),
                )
                .order_by(OfertaML.mla, OfertaML.fecha_desde.desc(), OfertaML.id.desc())
                .all()
            )
            for oferta in ofertas:
                mejor_por_mla.setdefault(oferta.mla, oferta)  # the latest started one per publication
        for item_id in faltan:
            self._ofertas[item_id] = None
        for pub in pubs:
            if self._ofertas[pub.item_id] is None and pub.mla in mejor_por_mla:
                self._ofertas[pub.item_id] = (pub, mejor_por_mla[pub.mla])  # the first publication with an offer

    def oferta_vigente(self, item_id: int) -> Optional[Tuple[Any, Any]]:
        """(publication, offer) of the product's current ML offer, or None; read here when not preloaded."""
        self.precargar_ofertas([item_id])
        return self._ofertas[item_id]


def _grupo_y_comision(
    db: Session, subcategoria_id: Optional[int], pricelist_id: int, contexto: Optional[ContextoPricing]
) -> Tuple[int, Optional[float]]:
    """(group, base commission) of a product on a list, through the batch memo when there is one."""
    if contexto is not None:
        grupo_id = contexto.grupo(subcategoria_id)
        return grupo_id, contexto.comision(pricelist_id, grupo_id)
    grupo_id = obtener_grupo_subcategoria(db, subcategoria_id)
    return grupo_id, obtener_comision_base(db, pricelist_id, grupo_id)


def porcentaje_tienda(constantes: Dict[str, Any]) -> float:
    """The % every Tienda price applies where it applied varios: the Costo D % in force (owner 21/12: "todos los
    precios de tienda [...] tienen que usar la constante de costo D"; "mantener las fórmulas"). Gremio / Sugerido:
    cost x (1 + %) x (1 + markup %); Web Transf.: the IIBB on the price without VAT. ML prices keep `varios`."""
    return float(constantes.get("costo_d", COSTO_D_DEFAULT))


def calcular_comision_ml_total(
    precio: float,
    comision_base_pct: float,
    iva: float,
    varios_pct: float = VARIOS_DEFAULT,
    db: Optional[Session] = None,
    constantes: Optional[Dict] = None,
) -> Dict[str, float]:
    """Calcula comisión ML + tiers + varios"""

    # Obtener constantes de pricing (de BD si está disponible)
    if constantes is None and db is not None:
        constantes = obtener_constantes_pricing(db)

    # Usar valores de constantes o defaults
    if constantes:
        MONTOT1_val = constantes["monto_tier1"]
        MONTOT2_val = constantes["monto_tier2"]
        MONTOT3_val = constantes["monto_tier3"]
        TIER1_val = constantes["tier1"]
        TIER2_val = constantes["tier2"]
        TIER3_val = constantes["tier3"]
        varios_pct = constantes["varios"]
    else:
        MONTOT1_val = MONTOT1
        MONTOT2_val = MONTOT2
        MONTOT3_val = MONTOT3
        TIER1_val = TIER1
        TIER2_val = TIER2
        TIER3_val = TIER3

    comision_base = precio * (comision_base_pct / 100) / 1.21

    tier = 0
    if precio < MONTOT1_val:
        tier = TIER1_val / 1.21
    elif precio < MONTOT2_val:
        tier = TIER2_val / 1.21
    elif precio < MONTOT3_val:
        tier = TIER3_val / 1.21

    comision_con_tier = comision_base if precio >= MONTOT3_val else comision_base + tier
    comision_varios = (precio / (1 + iva / 100)) * (varios_pct / 100)
    comision_total = comision_con_tier + comision_varios

    return {
        "comision_base": comision_base,
        "tier": tier,
        "comision_varios": comision_varios,
        "comision_total": comision_total,
    }


def envio_cuenta(precio: float, constantes: Optional[Dict] = None) -> bool:
    """Whether the seller pays shipping at this price (free-shipping threshold `monto_tier3`, else MONTOT3).

    The single predicate `calcular_limpio` uses to subtract the shipping cost."""
    MONTOT3_val = constantes["monto_tier3"] if constantes else MONTOT3
    return precio >= MONTOT3_val


def calcular_limpio(
    precio: float,
    iva: float,
    costo_envio: float,
    comision_total: float,
    db: Optional[Session] = None,
    constantes: Optional[Dict] = None,
    grupo_id: Optional[int] = None,
) -> float:
    """Calcula limpio

    Args:
        precio: Precio de venta
        iva: IVA en porcentaje (ej: 21)
        costo_envio: Costo de envío del producto
        comision_total: Comisión total calculada
        db: Sesión de base de datos (opcional)
        constantes: Constantes de pricing (opcional)
        grupo_id: ID del grupo para obtener envío promedio si costo_envio = 0 (opcional)

    Returns:
        Limpio (ganancia neta antes de markup)
    """
    # Obtener constantes de pricing (de BD si está disponible)
    if constantes is None and db is not None:
        constantes = obtener_constantes_pricing(db)

    precio_sin_iva = precio / (1 + iva / 100)

    # Si el precio >= MONTOT3 (envío gratis), restar el costo de envío
    if envio_cuenta(precio, constantes):
        # Si el producto no tiene costo de envío asignado pero tenemos grupo_id,
        # usar el envío promedio del grupo
        # ML charges by price bracket: a bracketed cost resolves to the bracket of THIS price
        costo_envio = costo_envio_para(costo_envio, precio)
        if costo_envio == 0 and grupo_id is not None and db is not None:
            costo_envio = obtener_envio_promedio_grupo(db, grupo_id)

        envio_sin_iva = costo_envio / 1.21
    else:
        envio_sin_iva = 0

    return precio_sin_iva - envio_sin_iva - comision_total


def calcular_markup(limpio: float, costo: float) -> float:
    """Calcula markup"""
    if costo == 0:
        return 0
    return (limpio / costo) - 1


def calcular_markup_rebate(
    db: Session,
    producto: ProductoERP,
    pricing: ProductoPricing,
    tipo_cambio=None,
    *,
    costo_envio: Optional[float] = None,
    costo_ars: Optional[float] = NO_RESUELTO,
    contexto: Optional[ContextoPricing] = None,
) -> Optional[float]:
    """Calcula el markup de rebate para un producto.

    Args:
        costo_envio: Pre-resolved shipping cost (with IVA). When provided, used
                     instead of calling resolver_costo_envio again, avoiding a
                     redundant cross-DB query.
        costo_ars: Pre-resolved `costo_ars_actual` (costo SI in pesos). None: resolved here.
        contexto: The batch's memo of constants, groups and commissions (none: read here).
    """
    if not pricing or not pricing.participa_rebate or not pricing.precio_lista_ml:
        return None
    costo_rebate = costo_ars if costo_ars is not NO_RESUELTO else costo_ars_actual(db, producto.item_id, tipo_cambio)
    if not costo_rebate:
        return None

    try:
        porcentaje_rebate_val = float(pricing.porcentaje_rebate if pricing.porcentaje_rebate is not None else 3.8)
        precio_rebate = float(pricing.precio_lista_ml) / (1 - porcentaje_rebate_val / 100)

        grupo_id_rebate, comision_base_rebate = _grupo_y_comision(db, producto.subcategoria_id, 4, contexto)
        constantes = contexto.constantes if contexto is not None else None

        if comision_base_rebate and precio_rebate > 0:
            comisiones_rebate = calcular_comision_ml_total(
                precio_rebate, comision_base_rebate, producto.iva, db=db, constantes=constantes
            )
            _envio = costo_envio if costo_envio is not None else float(producto.envio or 0)
            limpio_rebate = calcular_limpio(
                precio_rebate,
                producto.iva,
                _envio,
                comisiones_rebate["comision_total"],
                db=db,
                constantes=constantes,
                grupo_id=grupo_id_rebate,
            )
            markup_rebate_val = calcular_markup(limpio_rebate, costo_rebate) * 100
            return markup_rebate_val
    except Exception as e:
        logger.warning("Error calculando markup rebate para producto %s: %s", producto.item_id, e)

    return None


def calcular_markup_oferta(
    db: Session,
    producto: ProductoERP,
    tipo_cambio=None,
    *,
    costo_envio: Optional[float] = None,
    costo_ars: Optional[float] = NO_RESUELTO,
    contexto: Optional[ContextoPricing] = None,
) -> Optional[float]:
    """Calcula el markup de oferta vigente para un producto.

    Args:
        costo_envio: Pre-resolved shipping cost (with IVA). When provided, used
                     instead of calling resolver_costo_envio again.
        costo_ars: Pre-resolved `costo_ars_actual` (costo SI in pesos). None: resolved here.
        contexto: The batch's memo of constants, groups and commissions (none: read here).
    """
    costo_oferta = costo_ars if costo_ars is not NO_RESUELTO else costo_ars_actual(db, producto.item_id, tipo_cambio)
    if not costo_oferta:
        return None

    try:
        from app.models.publicacion_ml import PublicacionML
        from app.models.oferta_ml import OfertaML

        hoy = date.today()

        mejor_oferta = None
        mejor_pub = None

        if contexto is not None:  # the batch read them once (`ContextoPricing.precargar_ofertas`)
            vigente = contexto.oferta_vigente(producto.item_id)
            if vigente is not None:
                mejor_pub, mejor_oferta = vigente
        else:  # one product on its own: its publications, then each one's latest started current offer
            pubs = db.query(PublicacionML).filter(PublicacionML.item_id == producto.item_id).all()
            for pub in pubs:
                oferta = (
                    db.query(OfertaML)
                    .filter(
                        OfertaML.mla == pub.mla,
                        OfertaML.fecha_desde <= hoy,
                        OfertaML.fecha_hasta >= hoy,
                        OfertaML.pvp_seller.isnot(None),
                    )
                    .order_by(OfertaML.fecha_desde.desc())
                    .first()
                )
                if oferta and not mejor_oferta:
                    mejor_oferta = oferta
                    mejor_pub = pub

        if mejor_oferta and mejor_pub:
            mejor_oferta_pvp = float(mejor_oferta.pvp_seller) if mejor_oferta.pvp_seller else None

            if mejor_oferta_pvp and mejor_oferta_pvp > 0:
                grupo_id_oferta, comision_base_oferta = _grupo_y_comision(
                    db, producto.subcategoria_id, mejor_pub.pricelist_id, contexto
                )
                constantes = contexto.constantes if contexto is not None else None

                if comision_base_oferta:
                    comisiones_oferta = calcular_comision_ml_total(
                        mejor_oferta_pvp, comision_base_oferta, producto.iva, db=db, constantes=constantes
                    )
                    _envio_oferta = costo_envio if costo_envio is not None else float(producto.envio or 0)
                    limpio_oferta = calcular_limpio(
                        mejor_oferta_pvp,
                        producto.iva,
                        _envio_oferta,
                        comisiones_oferta["comision_total"],
                        db=db,
                        constantes=constantes,
                        grupo_id=grupo_id_oferta,
                    )
                    markup_oferta_val = calcular_markup(limpio_oferta, costo_oferta) * 100
                    return markup_oferta_val
    except Exception as e:
        logger.warning("Error calculando markup oferta para producto %s: %s", producto.item_id, e)

    return None


def precio_por_markup_goalseek(
    costo: float,
    markup_objetivo: float,
    iva: float,
    comision_ml: float,
    varios: float,
    costo_envio: float,
    db: Optional[Session] = None,
    grupo_id: Optional[int] = None,
    constantes: Optional[Dict] = None,
) -> float:
    """Goal seek: dado un markup objetivo, encuentra el precio necesario

    `constantes`: the pricing constants already read (none: each iteration reads them through `db`).

    Funciona con markups positivos y negativos.

    Con un costo de envío por tramos (`CostoEnvioTramos`) el limpio no es monótono: al cruzar un piso de tramo
    (p.ej. 50000, donde el envío sube ~500) cae ~413 y recién vuelve a su nivel ~500 pesos más arriba. Un markup
    objetivo dentro de esa banda lo cumplen DOS precios (uno debajo del piso y otro encima); la bisección se queda
    con el de arriba, dentro de su tolerancia de redondeo habitual. Ver `TestGoalseekAtThe50000Step`.
    """

    if costo <= 0:
        return 0

    markup_objetivo_decimal = markup_objetivo / 100

    # Para markups negativos, permitir precios más altos
    # (porque con comisiones altas, incluso precios > costo pueden dar markup negativo)
    if markup_objetivo < 0:
        precio_min = costo * 0.5
        precio_max = costo * 5
    else:
        precio_min = costo
        precio_max = costo * 10

    precio = (precio_min + precio_max) / 2

    for iteracion in range(50):
        comisiones = calcular_comision_ml_total(precio, comision_ml, iva, varios, db=db, constantes=constantes)
        limpio = calcular_limpio(
            precio, iva, costo_envio, comisiones["comision_total"], db=db, constantes=constantes, grupo_id=grupo_id
        )
        markup_actual = calcular_markup(limpio, costo)

        diferencia = markup_objetivo_decimal - markup_actual

        if abs(diferencia) < 0.001:
            return round(precio)

        if markup_actual < markup_objetivo_decimal:
            precio_min = precio
        else:
            precio_max = precio

        precio = (precio_min + precio_max) / 2

        if precio_max - precio_min < 1:
            return round(precio)

    return round(precio)


def calcular_precio_producto(
    db: Session,
    costo: Optional[float],
    moneda_costo: str,
    iva: float,
    envio: float,
    subcategoria_id: Optional[int] = None,
    pricelist_id: int = 4,
    markup_objetivo: float = 0,
    tipo_cambio: Optional[float] = None,
    adicional_markup: float = 4.0,
    grupo_id: Optional[int] = None,
    contexto: Optional[ContextoPricing] = None,
) -> Dict:
    """Calcula precio usando comisiones de la base de datos

    Args:
        grupo_id: Si se provee, se usa directamente. Sino se obtiene de subcategoria_id.
        contexto: The batch's memo of constants, groups and commissions (none: read here, once per call).
    """

    if costo is None:  # an unknown cost (interfaz §7): no price is computed from it
        return {"error": SIN_COSTO_ERROR, "costo_ars": None}
    if iva is None:
        return {"error": SIN_IVA_ERROR, "costo_ars": None}
    costo_ars = convertir_a_pesos(costo, moneda_costo, tipo_cambio)

    # Obtener constantes de pricing de la BD
    constantes = contexto.constantes if contexto is not None else obtener_constantes_pricing(db)
    varios = constantes["varios"]

    # Obtener grupo: primero intentar con grupo_id directo, sino desde subcategoria
    if grupo_id is None:
        if subcategoria_id is not None:
            grupo_id = (
                contexto.grupo(subcategoria_id)
                if contexto is not None
                else obtener_grupo_subcategoria(db, subcategoria_id)
            )
        else:
            grupo_id = GRUPO_DEFAULT  # Usar grupo 1 por defecto

    # Obtener comisión base
    comision_base = (
        contexto.comision(pricelist_id, grupo_id)
        if contexto is not None
        else obtener_comision_base(db, pricelist_id, grupo_id)
    )
    if comision_base is None:
        return {
            "error": f"No hay comisión configurada para lista {pricelist_id} y grupo {grupo_id}",
            "costo_ars": round(costo_ars, 2),
            "grupo_id": grupo_id,
        }

    markup_total = markup_objetivo + adicional_markup

    precio = precio_por_markup_goalseek(
        costo=costo_ars,
        markup_objetivo=markup_total,
        iva=iva,
        comision_ml=comision_base,
        varios=varios,
        costo_envio=envio,
        db=db,
        grupo_id=grupo_id,
        constantes=constantes,
    )

    comisiones = calcular_comision_ml_total(precio, comision_base, iva, db=db, constantes=constantes)
    limpio = calcular_limpio(
        precio, iva, envio, comisiones["comision_total"], db=db, constantes=constantes, grupo_id=grupo_id
    )
    markup_real = calcular_markup(limpio, costo_ars)

    return {
        "precio": precio,
        "costo_ars": round(costo_ars, 2),
        "tipo_cambio": tipo_cambio,
        "grupo_id": grupo_id,
        "pricelist_id": pricelist_id,
        "comision_base_pct": comision_base,
        "comision_total": round(comisiones["comision_total"], 2),
        "tier": round(comisiones["tier"], 2),
        "comision_varios": round(comisiones["comision_varios"], 2),
        "limpio": round(limpio, 2),
        "markup_objetivo": markup_objetivo,
        "markup_real": round(markup_real * 100, 2),
        "adicional_markup": adicional_markup,
    }


def limpio_web_transferencia(precio: float, iva: float, comision_web: float, iibb: float) -> float:
    """Net ARS without VAT of a Web Transferencia (Tienda Nube) price: the price without VAT, less the Tienda Nube
    commission on the price WITH VAT and the IIBB (`varios`) on the price without VAT, both at nominal value. The
    same net `calcular_precio_web_transferencia` solves the price for; `comision_web` and `iibb` are percentages."""
    iva_decimal = iva / 100 if iva > 1 else iva
    precio_sin_iva = precio / (1 + iva_decimal)
    return precio_sin_iva - precio * (comision_web / 100) - precio_sin_iva * (iibb / 100)


def calcular_precio_web_transferencia(
    costo_ars: float,
    iva: float,
    markup_objetivo: float,
    comision_web: float,
    iibb: float,
    max_iter: int = 100,
    redondeo: int = 10,
    piso: Optional[float] = None,
) -> dict:
    """Web Transferencia price whose net (`limpio_web_transferencia`) makes `markup_objetivo` (ratio) over
    `costo_ars`, rounded to the nearest `redondeo` pesos (Setup Markups; $10 before it was configurable). With a
    `piso` (ratio), a price whose rounding falls below it is rounded UP instead, so the floor holds after rounding."""
    TOLERANCIA = 0.0001

    iva_decimal = iva / 100 if iva > 1 else iva
    # comision_web e iibb vienen siempre como porcentaje (1.0 = 1%, 6.5 = 6.5%)
    # desde pricing_constants. No usar "> 1" porque comision_tienda_nube == 1.0
    # exacto y la condición sería False, interpretándolo como 100% (precio se rompe).
    comision_web_decimal = comision_web / 100
    iibb_decimal = iibb / 100
    paso = redondeo if redondeo and redondeo > 0 else 10

    def markup_de(precio_final: float) -> float:
        limpio = limpio_web_transferencia(precio_final, iva, comision_web, iibb)
        return (limpio - costo_ars) / costo_ars if costo_ars > 0 else 0

    def resultado(precio_sin_redondear: float, iteraciones: int, convergio: bool) -> dict:
        precio_redondeado = round(precio_sin_redondear / paso) * paso
        if piso is not None and markup_de(precio_redondeado) < piso - TOLERANCIA:
            precio_redondeado = math.ceil(precio_sin_redondear / paso) * paso
        return {
            "precio": precio_redondeado,
            "markup_real": round(markup_de(precio_redondeado) * 100, 2),
            "iteraciones": iteraciones,
            "convergio": convergio,
        }

    precio = costo_ars * (1 + iva_decimal) * (1 + markup_objetivo) * 1.1

    for i in range(max_iter):
        # comision sobre precio CON IVA; iibb sobre precio SIN IVA.
        # El limpio se calcula sobre precio_sin_iva y se restan comision e
        # iibb a valor NOMINAL (son pesos reales que se van). No dividir el
        # limpio por (1+iva) porque eso deflactaria tambien las fees e infla
        # el markup. Mismo criterio que el resto del pricing.
        comision = precio * comision_web_decimal
        precio_sin_iva = precio / (1 + iva_decimal)
        iibb_monto = precio_sin_iva * iibb_decimal
        limpio_sin_iva = precio_sin_iva - comision - iibb_monto
        markup_real = (limpio_sin_iva - costo_ars) / costo_ars if costo_ars > 0 else 0

        if abs(markup_real - markup_objetivo) < TOLERANCIA:
            return resultado(precio, i + 1, True)

        factor = (1 + markup_objetivo) / (1 + markup_real) if markup_real > 0 else 1.1
        precio = precio * factor

    return resultado(precio, max_iter, False)
