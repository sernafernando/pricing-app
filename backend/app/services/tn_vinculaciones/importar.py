"""Import GBP's TN links into `tn_vinculos_variante` (tn-vinculaciones S1, S2).

One row per TN variant GBP links, plus a `sin_vincular` row per active TN variant nobody links. Every row's state is
recomputed (`estados.calcular_estado`). A manual row keeps its `origen`, `item_id`, `motivo` and `updated_by`; no row
ever loses `en_piloto`. An imported row GBP no longer links goes back to `sin_vincular`, or away when its variant is
inactive (unless it is in the pilot).

`relaciones` must be GBP's FULL list: a variant missing from it counts as unlinked. An empty list is refused, so a bad
GBP answer never wipes the links. Set-based: three reads, whatever the catalog size. Never writes
`tienda_nube_productos.item_id` nor `producto_tn_vinculos` (L3, L4).

Two imports never overlap (the hourly job, a future "Releer GBP"): each takes a transaction-level advisory try-lock
first, and one that finds it taken raises `ImportEnCurso` without waiting or writing. That also keeps two runs from
inserting the same new variant.

One transaction on purpose, not batches: the import must be all-or-nothing (a reader or a correction never sees half
of a GBP read) and it locks every link row so a concurrent correction is kept. It is small: about 1.6k variants on
prod, three set-based reads plus one short UPDATE/INSERT per changed row, so no single statement comes near the 60 s
`statement_timeout` (which is per statement). `lock_timeout` bounds the wait for a correction holding a row; past it
the run rolls back and the next hour retries.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.models.producto import ProductoERP
from app.models.producto_propio import ProductoPropio
from app.models.tienda_nube_producto import TiendaNubeProducto
from app.models.tn_vinculaciones import TnVinculoVariante
from app.services.tn_vinculaciones.estados import Estado, VinculoActual, calcular_estado, normalizar_codigo
from app.services.tn_vinculaciones.gbp import RelacionGbp


# The repo's advisory-lock keys are 84_217_0xx; this one is the TN links import's.
IMPORT_LOCK_KEY = 84_217_031
# How long the import waits for a correction holding a link row before giving up for this run.
LOCK_TIMEOUT = "30s"


class ImportEnCurso(Exception):
    """Another import of GBP's TN links is running; this one wrote nothing."""


def _tomar_lock(db: Session) -> None:
    """Take the import's transaction lock (released at commit or rollback), or raise `ImportEnCurso`.

    No cross-process lock off PostgreSQL (the SQLite unit tests)."""
    if db.get_bind().dialect.name != "postgresql":
        return
    if not db.execute(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": IMPORT_LOCK_KEY}).scalar():
        raise ImportEnCurso("Ya hay una importación de vínculos de Tienda Nube en curso")
    db.execute(text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'"))


@dataclass
class ResumenImport:
    relaciones: int = 0
    nuevas: int = 0
    eliminadas: int = 0
    por_estado: dict[str, int] = field(default_factory=dict)

    def detalle(self) -> dict:
        return {
            "relaciones": self.relaciones,
            "nuevas": self.nuevas,
            "eliminadas": self.eliminadas,
            "por_estado": self.por_estado,
        }


@dataclass(frozen=True)
class _Espejo:
    product_id: int
    activa: bool
    sku: str | None
    item_id: int | None


def _sin_duplicados(relaciones: Iterable[RelacionGbp]) -> dict[int, RelacionGbp]:
    """One link per variant: an enabled GBP row wins over a disabled one, then the newest GBP row."""
    elegidas: dict[int, RelacionGbp] = {}
    for relacion in relaciones:
        previa = elegidas.get(relacion.tn_variant_id)
        clave = (not relacion.disabled, relacion.gbp_relation_id or 0)
        if previa is None or clave > (not previa.disabled, previa.gbp_relation_id or 0):
            elegidas[relacion.tn_variant_id] = relacion
    return elegidas


def espejo_tn(db: Session, variantes: Iterable[int] | None = None) -> dict[int, _Espejo]:
    """Our TN mirror per variant (all of them, or only `variantes`); an active row wins over an inactive duplicate."""
    espejo: dict[int, _Espejo] = {}
    consulta = db.query(
        TiendaNubeProducto.variant_id,
        TiendaNubeProducto.product_id,
        TiendaNubeProducto.activo,
        TiendaNubeProducto.variant_sku,
        TiendaNubeProducto.item_id,
    )
    if variantes is not None:
        consulta = consulta.filter(TiendaNubeProducto.variant_id.in_(sorted(set(variantes))))
    filas = consulta.all()
    for variant_id, product_id, activo, sku, item_id in filas:
        if variant_id in espejo and espejo[variant_id].activa:
            continue
        espejo[variant_id] = _Espejo(product_id, bool(activo), sku, item_id)
    return espejo


def candidatos_ean(db: Session, claves: set[str]) -> dict[str, tuple[int, ...]]:
    """EAN key -> the items whose own EAN (else ERP code) has that key. Same normalization as `normalizar_codigo`."""
    if not claves:
        return {}
    codigo = func.coalesce(func.nullif(func.trim(ProductoPropio.ean), ""), ProductoERP.codigo)
    clave = func.ltrim(func.upper(func.trim(codigo)), "0")
    filas = (
        db.query(ProductoERP.item_id, clave)
        .outerjoin(ProductoPropio, ProductoPropio.item_id == ProductoERP.item_id)
        .filter(clave.in_(sorted(claves)))
        .all()
    )
    candidatos: dict[str, list[int]] = defaultdict(list)
    for item_id, valor in filas:
        candidatos[valor].append(item_id)
    return {valor: tuple(sorted(items)) for valor, items in candidatos.items()}


def _actual(fila: TnVinculoVariante) -> VinculoActual:
    return VinculoActual(fila.origen, fila.item_id, fila.estado, fila.motivo_estado)


def relacion_guardada(fila: TnVinculoVariante) -> RelacionGbp | None:
    """GBP's link as the last import stored it on the row, or `None` when GBP does not link the variant."""
    if fila.gbp_item_id is None:
        return None
    return RelacionGbp(
        tn_product_id=fila.tn_product_id,
        tn_variant_id=fila.tn_variant_id,
        gbp_relation_id=fila.gbp_relation_id,
        item_id=fila.gbp_item_id,
        last_price=fila.gbp_last_price,
        last_promo=fila.gbp_last_promo,
        last_stock=fila.gbp_last_stock,
        last_update=fila.gbp_last_update,
        disabled=bool(fila.gbp_disabled),
    )


def recalcular(db: Session, filas: Sequence[TnVinculoVariante]) -> None:
    """Recompute these rows' state after a correction, from the stored GBP link and the same mirror/EAN inputs as the
    import. Set-based: two reads whatever the number of rows. The caller sets `origen`/`item_id`/`estado` first."""
    espejo = espejo_tn(db, [fila.tn_variant_id for fila in filas])
    candidatos = candidatos_ean(db, {normalizar_codigo(m.sku) for m in espejo.values()} - {None})
    for fila in filas:
        mirror = espejo.get(fila.tn_variant_id)
        estado = calcular_estado(
            relacion=relacion_guardada(fila),
            actual=_actual(fila),
            activa=bool(mirror and mirror.activa),
            item_sku=mirror.item_id if mirror else None,
            candidatos_ean=candidatos.get(normalizar_codigo(mirror.sku), ()) if mirror else (),
        )
        if estado is not None:
            fila.estado, fila.motivo_estado = estado.estado, estado.motivo


def _guardar_gbp(fila: TnVinculoVariante, relacion: RelacionGbp | None, ahora: datetime) -> None:
    fila.gbp_item_id = relacion.item_id if relacion else None
    fila.gbp_relation_id = relacion.gbp_relation_id if relacion else None
    fila.gbp_last_price = relacion.last_price if relacion else None
    fila.gbp_last_promo = relacion.last_promo if relacion else None
    fila.gbp_last_stock = relacion.last_stock if relacion else None
    fila.gbp_last_update = relacion.last_update if relacion else None
    fila.gbp_disabled = relacion.disabled if relacion else False
    fila.gbp_leido_el = ahora


def importar_desde_gbp(db: Session, relaciones: Sequence[RelacionGbp]) -> ResumenImport:
    """Upsert every variant's row and recompute its state. The caller commits."""
    if not relaciones:
        raise ValueError("GBP no devolvió vínculos de Tienda Nube; no se modificó nada")
    _tomar_lock(db)
    ahora = datetime.now(UTC)
    por_variante = _sin_duplicados(relaciones)
    # Locked like the corrections lock their row, so a correction committed while this runs is read (not lost):
    # under READ COMMITTED the lock waits for it and returns the corrected row. GBP was read before this transaction.
    filas = {fila.tn_variant_id: fila for fila in db.query(TnVinculoVariante).with_for_update().all()}
    espejo = espejo_tn(db)
    variantes = set(por_variante) | set(filas) | {v for v, m in espejo.items() if m.activa}
    claves = {normalizar_codigo(espejo[v].sku) for v in variantes if v in espejo} - {None}
    candidatos = candidatos_ean(db, claves)

    resumen = ResumenImport(relaciones=len(relaciones))
    conteo: Counter[str] = Counter()
    for variant_id in sorted(variantes):
        relacion = por_variante.get(variant_id)
        fila = filas.get(variant_id)
        mirror = espejo.get(variant_id)
        estado = calcular_estado(
            relacion=relacion,
            actual=_actual(fila) if fila else None,
            activa=bool(mirror and mirror.activa),
            item_sku=mirror.item_id if mirror else None,
            candidatos_ean=candidatos.get(normalizar_codigo(mirror.sku), ()) if mirror else (),
        )
        if estado is None:
            if fila is None:
                continue
            if not fila.en_piloto:
                db.delete(fila)
                resumen.eliminadas += 1
                continue
            estado = Estado("sin_vincular", None)
        if fila is None:
            fila = TnVinculoVariante(tn_variant_id=variant_id, origen="gbp", en_piloto=False)
            db.add(fila)
            resumen.nuevas += 1
        if fila.origen != "manual":
            fila.item_id = relacion.item_id if relacion else None
        if relacion is not None:
            fila.tn_product_id = relacion.tn_product_id
        elif mirror is not None:
            fila.tn_product_id = mirror.product_id
        _guardar_gbp(fila, relacion, ahora)
        fila.estado, fila.motivo_estado = estado.estado, estado.motivo
        conteo[estado.estado] += 1
    db.flush()
    resumen.por_estado = dict(conteo)
    return resumen
