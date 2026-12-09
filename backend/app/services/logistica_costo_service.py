"""The single definition of what one shipping label COSTS US.

Two screens already answer this question -- the Etiquetas statistics and
export views -- and the ML sales breakdown is the third. Three answers to
"what did this shipment cost" is the two-numbers-for-one-sale failure the
breakdown module's own docstring calls the worst outcome available, so the
rules live here once and every caller reads them from here.

Two rules, both learned the expensive way:

1. THE CORDON STRINGS DO NOT MATCH ACROSS TABLES. `cp_cordones.cordon`
   stores `"Cordón 1"` (with the accent); `logistica_costo_cordon.cordon`
   stores `"Cordon 1"` (without it). Joining them raw matches NOTHING, so
   every Flex sale without a `costo_override` silently resolves to "cost
   unknown" -- the tariff path, which is the ordinary case, never fires.
   Three call sites already carried their own `func.replace(...)` to work
   around this; this module is where that stops being copied.

2. THE TARIFF'S `costo` IS NOT THE COST. A turbo shipment is billed at
   `costo_turbo`, and a turbo shipment on a rainy day carries a configured
   surcharge on top. Reading the plain `costo` column produces a number
   that disagrees with what the Etiquetas screen shows for the very same
   `shipping_id`.

`costo_efectivo` below is the Python mirror of `_build_costo_case`, the SQL
expression the Etiquetas endpoints use. They cannot be one implementation
-- one has to run inside a query and the other over already-loaded rows --
so `tests/services/test_logistica_costo_service.py` pins them to agree on
the same inputs. If you change one, that test fails until you change both.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any, Mapping, Optional, Sequence

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.configuracion import Configuracion

if TYPE_CHECKING:
    from app.models.etiqueta_envio import EtiquetaEnvio

# `cp_cordones` writes the accent, `logistica_costo_cordon` does not.
_CORDON_ACCENT = "ó"
_CORDON_PLAIN = "o"


def normalizar_cordon(cordon: Optional[str]) -> Optional[str]:
    """A `cp_cordones.cordon` value in `logistica_costo_cordon` spelling."""
    if cordon is None:
        return None
    return cordon.replace(_CORDON_ACCENT, _CORDON_PLAIN)


def cordon_normalizado_sql(columna: Any) -> Any:
    """`normalizar_cordon` as a SQL expression, for joins that normalise
    inside the query instead of in Python."""
    return func.replace(columna, _CORDON_ACCENT, _CORDON_PLAIN)


def _a_decimal(valor: Any) -> Optional[Decimal]:
    if valor is None:
        return None
    return Decimal(str(valor))


def costo_efectivo(
    *,
    costo_override: Any = None,
    es_turbo: bool = False,
    es_lluvia: bool = False,
    costo: Any = None,
    costo_turbo: Any = None,
    lluvia_tipo: str = "fijo",
    lluvia_valor: float = 0.0,
) -> Optional[Decimal]:
    """What this label costs us, in the same order of precedence the
    Etiquetas screens apply:

    1. `costo_override` wins outright when set -- a human typed it.
    2. turbo + lluvia -> `costo_turbo` plus the configured surcharge
       (`fijo` adds an amount, `porcentaje` adds a percentage).
    3. turbo -> `costo_turbo`, falling back to `costo` when the tariff row
       carries no turbo price.
    4. otherwise -> `costo`.

    Returns `None` when nothing resolves. That is deliberate and must stay:
    a `Decimal("0")` here would render as a shipment that cost us nothing,
    which is a lie a reader cannot detect.
    """
    return _al_centavo(
        _costo_sin_redondear(
            costo_override=costo_override,
            es_turbo=es_turbo,
            es_lluvia=es_lluvia,
            costo=costo,
            costo_turbo=costo_turbo,
            lluvia_tipo=lluvia_tipo,
            lluvia_valor=lluvia_valor,
        )
    )


def _al_centavo(valor: Optional[Decimal]) -> Optional[Decimal]:
    """The cent, ONCE, on the way out.

    `_build_costo_case` casts to `Numeric(12, 2)` in EVERY branch, so every
    branch here has to land on the same cent. Rounding only the one branch
    that happened to be covered by a test is how the first version of this
    shipped: the percentage case agreed while the plain and fixed-surcharge
    cases quietly differed by fractions on any tariff that is not round.
    Quantizing at the single exit makes a new branch correct by
    construction instead of by remembering.
    """
    if valor is None:
        return None
    return valor.quantize(Decimal("0.01"))


def _costo_sin_redondear(
    *,
    costo_override: Any,
    es_turbo: bool,
    es_lluvia: bool,
    costo: Any,
    costo_turbo: Any,
    lluvia_tipo: str,
    lluvia_valor: float,
) -> Optional[Decimal]:
    """The precedence itself. Rounding is the caller's single exit above."""
    override = _a_decimal(costo_override)
    if override is not None:
        return override

    normal = _a_decimal(costo)
    turbo = _a_decimal(costo_turbo)

    if not es_turbo:
        return normal

    turbo_efectivo = turbo if turbo is not None else normal
    if turbo_efectivo is None:
        return None

    if not es_lluvia or lluvia_valor <= 0:
        return turbo_efectivo

    recargo = Decimal(str(lluvia_valor))
    if lluvia_tipo == "porcentaje":
        return turbo_efectivo * (Decimal("1") + recargo / Decimal("100"))
    return turbo_efectivo + recargo


def get_lluvia_config(db: Session) -> tuple[str, float]:
    """The configured rain surcharge, as `(tipo, valor)`.

    Lives here rather than behind a private helper in `api/endpoints/`
    because a service must not reach up into the endpoint layer to learn a
    business rule. Defaults to `("fijo", 0.0)` -- no surcharge -- when the
    configuration is absent or unparseable, so a missing row cannot inflate
    a cost.
    """
    tipo_row = db.query(Configuracion.valor).filter(Configuracion.clave == "lluvia_offset_tipo").first()
    valor_row = db.query(Configuracion.valor).filter(Configuracion.clave == "lluvia_offset_valor").first()
    tipo = tipo_row[0] if tipo_row else "fijo"
    try:
        valor = float(valor_row[0]) if valor_row else 0.0
    except (ValueError, TypeError):
        valor = 0.0
    return tipo, valor


def costos_de_etiquetas(
    db: Session,
    etiquetas: Sequence["EtiquetaEnvio"],
    codigo_postal: Mapping[int, Optional[str]],
) -> dict[int, Optional[Decimal]]:
    """What each already-loaded label cost us on its shipping date, keyed by `EtiquetaEnvio.id`.

    The bulk tariff path shared by the ML sales breakdown and the ventas por fuera shipping lines, in two queries
    total (cordons, tariffs), never one per label:

    1. `costo_override` wins when set;
    2. otherwise the `logistica_costo_cordon` row of the label's `logistica_id` and the cordon of
       `codigo_postal[label.id]` (the caller decides which postcode decides the cordon), in force ON `fecha_envio`
       (`vigente_desde <= fecha_envio`, the highest id among those), through `costo_efectivo` (turbo, rain);
    3. `None` when any of those is missing, never a `$0`.
    """
    from app.models.codigo_postal_cordon import CodigoPostalCordon
    from app.models.logistica_costo_cordon import LogisticaCostoCordon

    costos: dict[int, Optional[Decimal]] = {}
    if not etiquetas:
        return costos

    lluvia_tipo, lluvia_valor = get_lluvia_config(db)
    postales = {str(cp) for cp in codigo_postal.values() if cp}
    cordones = {}
    if postales:
        cordones = {
            row.codigo_postal: row
            for row in db.query(CodigoPostalCordon).filter(CodigoPostalCordon.codigo_postal.in_(sorted(postales))).all()
        }
    logistica_ids = {e.logistica_id for e in etiquetas if e.logistica_id is not None}
    tarifas: list[Any] = []
    if logistica_ids:
        tarifas = (
            db.query(LogisticaCostoCordon)
            .filter(LogisticaCostoCordon.logistica_id.in_(sorted(logistica_ids)))
            .order_by(LogisticaCostoCordon.id.asc())
            .all()
        )

    for etiqueta in etiquetas:
        costos[etiqueta.id] = _costo_de_etiqueta(
            etiqueta, codigo_postal.get(etiqueta.id), cordones, tarifas, lluvia_tipo, lluvia_valor
        )
    return costos


def _costo_de_etiqueta(
    etiqueta: "EtiquetaEnvio",
    codigo_postal: Optional[str],
    cordones: Mapping[str, Any],
    tarifas: Sequence[Any],
    lluvia_tipo: str,
    lluvia_valor: float,
) -> Optional[Decimal]:
    if etiqueta.costo_override is not None:
        return costo_efectivo(costo_override=etiqueta.costo_override)
    if etiqueta.logistica_id is None or not codigo_postal or etiqueta.fecha_envio is None:
        return None
    cordon_row = cordones.get(str(codigo_postal))
    if cordon_row is None or not cordon_row.cordon:
        return None
    # NORMALISED, never raw: "Cordón 1" in `cp_cordones`, "Cordon 1" in the tariff table.
    cordon = normalizar_cordon(cordon_row.cordon)
    # The tariff in force ON THE SHIPPING DATE (what was actually paid), not today's: MAX(id) among the rows in force,
    # `tarifas` ordered ascending so the last match wins.
    tarifa = None
    for row in tarifas:
        if (
            row.logistica_id == etiqueta.logistica_id
            and row.cordon == cordon
            and row.vigente_desde <= etiqueta.fecha_envio
        ):
            tarifa = row
    if tarifa is None:
        return None
    return costo_efectivo(
        es_turbo=bool(etiqueta.es_turbo),
        es_lluvia=bool(etiqueta.es_lluvia),
        costo=tarifa.costo,
        costo_turbo=tarifa.costo_turbo,
        lluvia_tipo=lluvia_tipo,
        lluvia_valor=lluvia_valor,
    )
