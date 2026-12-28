"""Manual fixes of PDF lines (vpf-operaciones S3, S3e, S4-L2): a product assigned by hand and / or a cost typed in
ModalEditarCosto, stored apart from the replaceable PDF rows (`ventas_fuera_linea_overrides`, keyed by the document's
natural key + `renglon` and the origin of its operation: a PDF control operation and the GBP one of a document each
have their own fixes; `ventas_fuera_gbp.operaciones._llevar_overrides` moves a PDF line's fix to its GBP line).

- Applying a fix writes the line: `item_id` (origin 'manual') and `precio_costo = costo_unitario x cantidad`: the
  cost saved (typed x (1 + the optional %), owner L4) is the line's Precio Costo, and Costo D (x the factor at the date, `app.services.costo_d`)
  applies on top like on any PDF line. Without a manual cost the line's Precio Costo is the costo SI cost of its
  product (`costo_erp`, sell-in-costo-si T3 PR 9), also after a product is assigned, remembered or the fix removed;
  `precio_costo_pdf` keeps the PDF's only as a reference. T4's trigger on the lines queues the line for offsets and
  sell in / sell out; metrics read the lines, so they follow.
- A manual cost (typed, replaced, removed or re-applied by `confirmar`) needs `ventas.editar_costo` (the router
  checks it) and leaves an `auditoria` row in the same commit (`_auditar_costo`, owner L0212-gbp-14: "manual edit
  (permission-gated, logged) is the only way to change a stored cost"). A product-only fix stays on subir_pdf.
- Owner L2: "hay que hacerle que se persista la data si cargan de nuevo un pdf que sobreescriba la venta". A
  re-upload re-applies each fix whose line snapshot (codigo, articulo, cantidad, precio) is unchanged ('aplicado');
  a changed (or missing) line keeps the PDF's values and the fix is kept with estado 'revisar', never dropped nor
  applied silently. `confirmar` takes the current line as the new snapshot and applies the fix.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Iterable, Optional

from sqlalchemy import and_, delete, func, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, selectinload

from app.models.venta_fuera_pdf import (
    VentaFueraCodigoMapeo,
    VentaFueraLineaOverride,
    VentaFueraOperacion,
    VentaFueraOperacionLinea,
)
from app.services import ventas_costo_manual as costo_manual
from app.services.ventas_fuera_gbp.vigencia import ORIGEN_PRICING
from app.services.ventas_fuera_pdf.costo_erp import (
    combos_desglosados,
    costos_unitarios,
    precio_costo,
    precio_costo_erp,
)
from app.services.ventas_fuera_pdf.envios import costear_sin_bloquear
from app.services.ventas_fuera_pdf.resolucion import (
    ORIGEN_CODIGO,
    ORIGEN_MANUAL,
    ORIGEN_MAPEO,
    Resolucion,
    clave_mapeo,
    clave_mapeo_sql,
    item_existe,
    resolver,
)
from app.services.ventas_fuera_pdf.ventas import ENVIOS

APLICADO, REVISAR = "aplicado", "revisar"
CENTAVO = Decimal("0.01")

ClaveDoc = tuple[str, str, int, int]


class LineaNoEncontrada(LookupError):
    """No PDF line with that id."""


class OverrideNoEncontrado(LookupError):
    """The line has no manual fix."""


class OverrideInvalido(ValueError):
    """A product that does not exist or a cost not above zero."""


def precio_costo_manual(costo_unitario: Decimal, cantidad: Decimal) -> Decimal:
    """The line's Precio Costo for a manual unit cost: `costo_unitario` x `cantidad` (owner L4: the list adds Costo D
    x the Costo D factor at the date on top)."""
    return (Decimal(costo_unitario) * Decimal(cantidad)).quantize(CENTAVO, rounding=ROUND_HALF_UP)


def _snapshot_igual(override: VentaFueraLineaOverride, linea: VentaFueraOperacionLinea) -> bool:
    return (override.codigo, override.articulo, Decimal(override.cantidad), Decimal(override.precio)) == (
        linea.codigo,
        linea.articulo,
        Decimal(linea.cantidad),
        Decimal(linea.precio),
    )


def _tomar_snapshot(override: VentaFueraLineaOverride, linea: VentaFueraOperacionLinea) -> None:
    override.codigo, override.articulo = linea.codigo, linea.articulo
    override.cantidad, override.precio = linea.cantidad, linea.precio


def _automatico(linea: VentaFueraOperacionLinea, resolucion: Optional[Resolucion]) -> None:
    linea.item_id = resolucion.item_id if resolucion else None
    linea.item_origen = resolucion.origen if resolucion else None


Costos = dict[tuple[int, date], Optional[Decimal]]
Desglosados = dict[VentaFueraOperacion, set[int]]


def _desglosados(db: Session, lineas: Iterable[VentaFueraOperacionLinea]) -> Desglosados:
    """The combos broken down in the documents of `lineas`, by operation, from their lines as they are now (owner L19,
    `costo_erp.combos_desglosados`): one call for every document a loop touches. Keyed by the operation object, not
    its id: a load re-applies its fixes before the new operations are flushed."""
    hermanas = {linea.operacion: [otra.item_id for otra in linea.operacion.lineas] for linea in lineas}
    return combos_desglosados(db, hermanas) if hermanas else {}


def _costo_erp(
    db: Session,
    linea: VentaFueraOperacionLinea,
    costos: Optional[Costos] = None,
    desglosados: Optional[Desglosados] = None,
) -> Decimal:
    """The line's Precio Costo from the costo SI of its current product and sale date (0 without product, 0 for a
    combo whose document brings its breakdown, owner L19, and 0 = unknown for a TN shipping line, whose cost is the
    carrier's charge, never the ERP list's: `envios.costear_sin_bloquear` puts it back after a fix). `costos` and
    `desglosados`: unit costs (`costos_unitarios`) and broken-down combos (`_desglosados`) already fetched in one
    batch, so a loop does not query per line."""
    if linea.item_id is None or linea.item_id in ENVIOS:
        return precio_costo(None, linea.cantidad)
    if desglosados is None:
        desglosados = _desglosados(db, [linea])
    if linea.item_id in desglosados.get(linea.operacion, set()):
        return precio_costo(None, linea.cantidad)
    if costos is None:
        return precio_costo_erp(db, linea.item_id, linea.operacion.fecha, linea.cantidad)
    return precio_costo(costos.get((linea.item_id, linea.operacion.fecha)), linea.cantidad)


def aplicar(
    db: Session,
    linea: VentaFueraOperacionLinea,
    override: VentaFueraLineaOverride,
    resolucion: Optional[Resolucion],
    costos: Optional[Costos] = None,
    desglosados: Optional[Desglosados] = None,
) -> None:
    """Write the fix on the line (`resolucion`: the automatic product, used when the fix sets none; `costos` and
    `desglosados`: fetched in one batch, see `_costo_erp`)."""
    if linea.precio_costo_pdf is None:
        linea.precio_costo_pdf = linea.precio_costo
    _producto(linea, override, resolucion)
    linea.precio_costo = (
        precio_costo_manual(override.costo_unitario, linea.cantidad)
        if override.costo_unitario is not None
        else _costo_erp(db, linea, costos, desglosados)
    )
    linea.override_estado = override.estado = APLICADO


def _producto(
    linea: VentaFueraOperacionLinea, override: VentaFueraLineaOverride, resolucion: Optional[Resolucion]
) -> None:
    if override.item_id is not None:
        linea.item_id, linea.item_origen = override.item_id, ORIGEN_MANUAL
    else:
        _automatico(linea, resolucion)


def aplicar_en_carga(
    db: Session, empresa: str, lineas: dict[ClaveDoc, list[VentaFueraOperacionLinea]], origen: str = "pdf"
) -> tuple[int, int]:
    """After a load built its lines (automatic product already set): re-apply the fixes of the loaded documents whose
    line did not change, flag the others 'revisar'. Fixes of documents the load does not hold are left alone, and so
    are the fixes of the other origin's operation of a document (`origen`: 'pdf' for an upload, 'gbp' for the live
    load). Returns `(aplicados, revisar)`."""
    if not lineas:
        return 0, 0
    overrides = db.execute(
        select(VentaFueraLineaOverride).where(
            VentaFueraLineaOverride.origen == origen,
            VentaFueraLineaOverride.empresa == empresa,
            tuple_(
                VentaFueraLineaOverride.tipo,
                VentaFueraLineaOverride.letra,
                VentaFueraLineaOverride.punto_venta,
                VentaFueraLineaOverride.numero,
            ).in_(list(lineas)),
        )
    ).scalars()
    pares = []
    for override in overrides:
        clave = (override.tipo, override.letra, override.punto_venta, override.numero)
        linea = next((ln for ln in lineas[clave] if ln.renglon == override.renglon), None)
        pares.append((override, linea))
    # One query for the cost of every line a fix re-applies without a manual cost (its product or the fix's).
    costos = costos_unitarios(
        db,
        [
            (override.item_id if override.item_id is not None else linea.item_id, linea.operacion.fecha)
            for override, linea in pares
            if linea is not None
            and override.costo_unitario is None
            and (override.item_id is not None or linea.item_id is not None)
        ],
    )
    aplicables = []
    revisar = 0
    for override, linea in pares:
        if linea is not None and _snapshot_igual(override, linea):
            automatica = Resolucion(linea.item_id, linea.item_origen) if linea.item_id is not None else None
            aplicables.append((override, linea, automatica))
        else:
            override.estado = REVISAR
            if linea is not None:
                linea.override_estado = REVISAR
            revisar += 1
    # Every fix's product first, then one breakdown check of their documents as they end up (a fix may change which
    # combo a document breaks down).
    for override, linea, automatica in aplicables:
        _producto(linea, override, automatica)
    desglosados = _desglosados(db, [linea for _, linea, _ in aplicables])
    for override, linea, automatica in aplicables:
        aplicar(db, linea, override, automatica, costos, desglosados)
    return len(aplicables), revisar


def _linea(db: Session, linea_id: int) -> VentaFueraOperacionLinea:
    linea = db.get(VentaFueraOperacionLinea, linea_id)
    if linea is None:
        raise LineaNoEncontrada(linea_id)
    return linea


def _clave(linea: VentaFueraOperacionLinea) -> dict:
    op: VentaFueraOperacion = linea.operacion
    return {
        "origen": op.origen,
        "empresa": op.empresa,
        "tipo": op.tipo,
        "letra": op.letra,
        "punto_venta": op.punto_venta,
        "numero": op.numero,
        "renglon": linea.renglon,
    }


def override_de(
    db: Session, linea: VentaFueraOperacionLinea, bloquear: bool = False
) -> Optional[VentaFueraLineaOverride]:
    """The line's fix; `bloquear` locks its row (FOR UPDATE) until the caller's commit."""
    clave = _clave(linea)
    consulta = select(VentaFueraLineaOverride).where(
        and_(*(getattr(VentaFueraLineaOverride, k) == v for k, v in clave.items()))
    )
    if bloquear:
        consulta = consulta.with_for_update()
    return db.execute(consulta).scalar_one_or_none()


def costo_manual_de(db: Session, linea_id: int) -> Optional[Decimal]:
    """The manual unit cost the line's fix holds (None without a fix or without a cost), with the fix's row locked
    until the caller's commit: a permission check on it holds for the write that follows. LineaNoEncontrada without
    the line."""
    override = override_de(db, _linea(db, linea_id), bloquear=True)
    return override.costo_unitario if override is not None else None


def _foto_costo(linea: VentaFueraOperacionLinea, override: Optional[VentaFueraLineaOverride]) -> dict:
    return {
        "costo_unitario": costo_manual.monto(override.costo_unitario if override is not None else None),
        "precio_costo": costo_manual.monto(linea.precio_costo),
    }


def _auditar_costo(
    db: Session, linea: VentaFueraOperacionLinea, antes: dict, despues: dict, usuario_id: int, motivo: Optional[str]
) -> None:
    """The audit row of a change that involves a manual cost (before or after); nothing for a product-only fix."""
    if antes["costo_unitario"] is None and despues["costo_unitario"] is None:
        return
    costo_manual.auditar(
        db,
        usuario_id=usuario_id,
        # The audit's `origen` names the kind of sale ("linea_pdf"): the format stays as it was; `_clave`'s own
        # `origen` (the operation's, incident 11/12) is not part of it.
        venta={
            "origen": "linea_pdf",
            "linea_id": linea.id,
            **{k: v for k, v in _clave(linea).items() if k != "origen"},
        },
        item_id=linea.item_id,
        antes=antes,
        despues=despues,
        motivo=motivo,
    )


def _resolucion(db: Session, linea: VentaFueraOperacionLinea) -> Optional[Resolucion]:
    """The line's automatic product. One of a sale of Pricing has its document's: no code is looked up, and the
    shipping products are not even in `productos_erp`."""
    if linea.operacion.origen == ORIGEN_PRICING:
        from app.services import sale_operations  # it imports this module

        return Resolucion(sale_operations.document_product(db, linea), ORIGEN_CODIGO)
    return resolver(db, [(linea.codigo, linea.articulo)])[(linea.codigo, linea.articulo)]


def _costear_envio(db: Session, lineas: list[VentaFueraOperacionLinea], motivo: str, item_antes: Optional[int]) -> None:
    """The shipping cost of the documents of `lineas` after a fix on `lineas[0]`, which had the product `item_antes`; a
    sale of Pricing has its own rule."""
    costear_sin_bloquear(db, lineas, motivo)
    if lineas[0].operacion.origen == ORIGEN_PRICING and not {item_antes, lineas[0].item_id}.isdisjoint(ENVIOS):
        from app.services import sale_operations  # it imports this module

        sale_operations.restore_shipping(db, lineas[0].operacion_id)


def guardar(
    db: Session,
    linea_id: int,
    cambios: dict,
    recordar_mapeo: bool,
    usuario_id: int,
    motivo: Optional[str] = None,
) -> VentaFueraOperacionLinea:
    """Create or change the fix of a line (only the fields in `cambios`: `costo_unitario`, `item_id`; None clears
    one), snapshot the line as it is now and apply it. `recordar_mapeo` also remembers the product for the line's
    code (or article) and gives it to the other lines of that key still without product. A manual cost change is
    audited (`motivo`, optional) in the same commit. Commits."""
    linea = _linea(db, linea_id)
    costo = cambios.get("costo_unitario")
    if costo is not None and Decimal(str(costo)) <= 0:
        raise OverrideInvalido("El costo unitario tiene que ser mayor a cero")
    item_id = cambios.get("item_id")
    if item_id is not None and not item_existe(db, item_id):
        raise OverrideInvalido(f"El producto {item_id} no existe")
    override = override_de(db, linea)
    antes, item_antes = _foto_costo(linea, override), linea.item_id
    if override is None:
        override = VentaFueraLineaOverride(**_clave(linea))
        db.add(override)
    if "costo_unitario" in cambios:
        override.costo_unitario = Decimal(str(costo)) if costo is not None else None
    if "item_id" in cambios:
        override.item_id = item_id
    if recordar_mapeo and override.item_id is None:
        raise OverrideInvalido("Para recordar el producto en las próximas cargas hay que asignar uno")
    override.usuario_id = usuario_id
    _tomar_snapshot(override, linea)
    aplicar(db, linea, override, _resolucion(db, linea))
    _auditar_costo(db, linea, antes, _foto_costo(linea, override), usuario_id, motivo)
    otras = _recordar(db, linea, override.item_id, usuario_id) if recordar_mapeo else []
    # Always the line's document too: a manual cost on a shipping line is its shipment's cost, so the other shipping
    # lines go to 0 (`costear_envios` never writes the manual line itself).
    _costear_envio(db, [linea, *otras], "fix", item_antes)
    db.commit()
    return linea


def _recordar(
    db: Session, linea: VentaFueraOperacionLinea, item_id: int, usuario_id: Optional[int]
) -> list[VentaFueraOperacionLinea]:
    clave = clave_mapeo(linea.codigo, linea.articulo)
    db.execute(
        insert(VentaFueraCodigoMapeo)
        .values(clave=clave, item_id=item_id, usuario_id=usuario_id)
        .on_conflict_do_update(
            index_elements=[VentaFueraCodigoMapeo.clave],
            set_={"item_id": item_id, "usuario_id": usuario_id, "updated_at": func.now()},
        )
    )
    otras = (
        db.execute(
            select(VentaFueraOperacionLinea)
            # their documents and all their lines in two queries: the breakdown check reads them (`_desglosados`)
            .options(selectinload(VentaFueraOperacionLinea.operacion).selectinload(VentaFueraOperacion.lineas))
            .where(
                VentaFueraOperacionLinea.item_id.is_(None),
                VentaFueraOperacionLinea.id != linea.id,
                clave_mapeo_sql(VentaFueraOperacionLinea.codigo, VentaFueraOperacionLinea.articulo) == clave,
            )
        )
        .scalars()
        .all()
    )
    if not otras:
        return []
    # One query for their applied manual costs and one for their costs, not two per line.
    con_costo_manual = {
        tuple(fila)
        for fila in db.execute(
            select(
                VentaFueraLineaOverride.origen,
                VentaFueraLineaOverride.empresa,
                VentaFueraLineaOverride.tipo,
                VentaFueraLineaOverride.letra,
                VentaFueraLineaOverride.punto_venta,
                VentaFueraLineaOverride.numero,
                VentaFueraLineaOverride.renglon,
            ).where(
                VentaFueraLineaOverride.costo_unitario.is_not(None),
                VentaFueraLineaOverride.estado == APLICADO,
                tuple_(
                    VentaFueraLineaOverride.origen,
                    VentaFueraLineaOverride.empresa,
                    VentaFueraLineaOverride.tipo,
                    VentaFueraLineaOverride.letra,
                    VentaFueraLineaOverride.punto_venta,
                    VentaFueraLineaOverride.numero,
                    VentaFueraLineaOverride.renglon,
                ).in_([tuple(_clave(otra).values()) for otra in otras]),
            )
        )
    }
    costos = costos_unitarios(db, [(item_id, otra.operacion.fecha) for otra in otras])
    for otra in otras:
        otra.item_id, otra.item_origen = item_id, ORIGEN_MAPEO
    desglosados = _desglosados(db, otras)
    for otra in otras:
        # Only an APPLIED manual cost keeps the line's cost; one flagged 'revisar' is not on the line.
        if tuple(_clave(otra).values()) not in con_costo_manual:
            otra.precio_costo = _costo_erp(db, otra, costos, desglosados)
    return [otra for otra in otras if tuple(_clave(otra).values()) not in con_costo_manual]


def quitar(db: Session, linea_id: int, usuario_id: int, motivo: Optional[str] = None) -> VentaFueraOperacionLinea:
    """Delete the fix: the line goes back to the automatic product and its costo SI cost (a shipping line: its
    shipment's carrier cost, `envios`, or `sale_operations` for a sale of Pricing). Removing a manual cost is
    audited in the same commit. Commits."""
    linea = _linea(db, linea_id)
    override = override_de(db, linea)
    if override is None:
        raise OverrideNoEncontrado(linea_id)
    antes, item_antes = _foto_costo(linea, override), linea.item_id
    db.execute(delete(VentaFueraLineaOverride).where(VentaFueraLineaOverride.id == override.id))
    _automatico(linea, _resolucion(db, linea))
    linea.precio_costo = _costo_erp(db, linea)
    linea.override_estado = None
    _costear_envio(db, [linea], "fix removed", item_antes)
    _auditar_costo(db, linea, antes, _foto_costo(linea, None), usuario_id, motivo)
    db.commit()
    return linea


def confirmar(db: Session, linea_id: int, usuario_id: int, motivo: Optional[str] = None) -> VentaFueraOperacionLinea:
    """A fix flagged 'revisar': take the current line as its snapshot and apply it. A manual cost it puts back on the
    line is audited in the same commit. Commits."""
    linea = _linea(db, linea_id)
    override = override_de(db, linea)
    if override is None:
        raise OverrideNoEncontrado(linea_id)
    antes, item_antes = _foto_costo(linea, override), linea.item_id
    _tomar_snapshot(override, linea)
    aplicar(db, linea, override, _resolucion(db, linea))
    _auditar_costo(db, linea, antes, _foto_costo(linea, override), usuario_id, motivo)
    _costear_envio(db, [linea], "fix confirmed", item_antes)  # one cost per shipment, as in `guardar`
    db.commit()
    return linea
