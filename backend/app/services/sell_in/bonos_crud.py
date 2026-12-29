"""Bonuses: validate, load, edit, list, detail and void (sell-in-sell-out T3c-3; scopes and % in T3e-3).

A bonus reaches a brand, a category, some models (`sell_in_bono_items`, replaced
on edit) or one Compras operation (`alcance`), and pays an amount per invoiced
unit or a percentage of the invoiced net (`tipo`); each carries only its own
fields, so a field of another scope or kind is refused, never dropped.

A model of a 'modelos' bonus may carry its own `monto_unit` or `porcentaje`, of
the bonus's kind (T23a). On an edit a model sent as an object stores the
object's values; one sent as a bare id keeps what it had stored (a value of the
other kind, after a kind change, is dropped).

A bonus is edited by full replace while it is `activa`; it is never deleted,
only voided (`anulada`), once. Every load, edit and void writes one audit row
(`item_id` NULL, `bono_id` in the values), like the sell-out campaigns.

Nothing here touches purchases: the `sell_in_bonos_marca` triggers queue the
bonus and the `sell_in.bono` worker (`app.services.sell_in.bonos`) applies,
updates or voids what it generates. The detail reports what it generated so
far (active purchases, their units and amount).

A bonus's `base` (T25d) is set on create and never changes: a cost bonus
('costo_venta', a % of the product's costo SI or an amount per unit, brand/category/models) turned
into an invoice bonus would keep the sales rows it generated
(`sell_in_bono_consumos`) and count them twice. What a cost bonus generated, and
its cap, come from the costo SI purchase steps that carry it (T5 PR B, L26); `incluye_iva` exists only on it.

An invoice bonus may carry an item list (sell in factura items, design §3): groups (`sell_in_bono_grupos`) and items
(`sell_in_bono_items` with their own value, a group, `sin_descuento`, or none: the bonus's value), validated here with
one Spanish message each, replaced as a whole on create and edit (both left out on an edit: the stored list stays),
and carried in the audit rows (`grupos`, `items`) and the response. The rows queue the bonus through their triggers.

A cost bonus may be a total split across its products (tactical monto total S4, `tipo = 'monto_total'`): an ARS
total > 0 ("Negative total is rejected for sell in", `descuento_ars >= 0` stays), its `reparto_criterio`, no cap, no
value per unit nor per model. On load and on every edit its fixed shares (`iguales` / `costo`,
`sell_out.criterio.cuotas_fijas`, costs in pesos at the latest BNA rate) are written in `sell_in_bono_repartos` over
its scope as it stands (`unidades`: none), combos left out (owner, S4: "me tome la parte que lo componga y no el combo
persé como parte": a combo's sales count under its components, so a share of its own would never be paid), and the bonus is queued for the `sell_in.bono` drain whenever its total,
criterion or shares change (the bonus update trigger does not watch them).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy import func, or_, text
from sqlalchemy.orm import Session

from app.models.auditoria import Auditoria, TipoAccion
from app.models.pedido_compra import PedidoCompra
from app.models.producto import ProductoERP
from app.models.sell_in import (
    SellInBonoGrupo,
    SellInBonoItem,
    SellInBonoMarca,
    SellInBonoReparto,
    SellInCompra,
    SellInCompraItem,
)
from app.schemas.sell_in_bonos import (
    BASE_COSTO_VENTA,
    BASE_FACTURA,
    SellInBonoGrupoIn,
    SellInBonoIn,
    SellInBonoItemFacturaIn,
    SellInBonoModeloIn,
)
from app.services.combos.componentes import componentes_de
from app.services.combos.pcs import sin_pcs
from app.services.costo_si import generado
from app.services.sell_in import amount_owed, aprobacion, bono_queue, pedidos_anulados
from app.services.sell_in.bonos_alcance import alcanza_marcas, del_alcance
from app.services.sell_in.compras import contiene
from app.services.sell_out import criterio as criterio_reparto

MONTO_TOTAL = "monto_total"
MONTO_TOTAL_RETIRADO = (
    "Un bono de sell in por monto total no se puede cargar por ahora: si es sobre las ventas, cargalo como sell out"
)
_TEXTOS_BONO = criterio_reparto.Textos(
    sin_alcance="El bono no alcanza ningún producto: no hay entre quiénes repartir",
    sin_costo="Ningún producto del bono tiene costo cargado: no se puede repartir por costo",
    sin_tasa="No hay tipo de cambio para pasar a pesos los costos en dólares: no se puede repartir por costo",
)
# The bonus key the queue's triggers write (`bono_queue`), with the same refresh on conflict.
_ENCOLAR_BONO = text(
    "INSERT INTO sell_in_bono_dirty (tipo, ref) VALUES ('bono', :ref) "
    "ON CONFLICT (tipo, ref) DO UPDATE SET enqueued_at = now(), attempts = 0, last_error = NULL"
)

_CAMPOS = (
    "alcance",
    "marca",
    "categoria",
    "pedido_id",
    "tipo",
    "monto_unit",
    "porcentaje",
    "monto_total",
    "reparto_criterio",
    "moneda",
    "fecha_desde",
    "fecha_hasta",
    "descripcion",
    "tope_unidades",
    "tope_monto",
    "base",
    "incluye_iva",
    "acumulable",
    "offset_origen_id",
)
# How each scope is named in a message, and the request field that belongs to it.
_ALCANCES = {"marca": "por marca", "categoria": "por categoría", "modelos": "por modelos", "factura": "por factura"}
_CAMPO_DE_ALCANCE = {"marca": "marca", "categoria": "categoria", "modelos": "modelos", "factura": "pedido_id"}
_NOMBRE_CAMPO = {"marca": "marca", "categoria": "categoría", "modelos": "modelos", "pedido_id": "pedido de compra"}


SIN_NINGUN_MONTO = "Ningún producto de la factura tiene monto: cargá al menos uno"


class SellInBonoError(ValueError):
    """The request cannot be served as asked; the message is for the operator."""


class SellInBonoYaAnulado(SellInBonoError):
    """The bonus was already voided."""


@dataclass(frozen=True)
class Campos:
    """The validated scope and kind fields, normalized (trimmed text, models once each and sorted).
    `valores_modelos` holds `(monto_unit, porcentaje)` of each model sent as an object; a model sent as a
    bare id is not in it (it keeps what it had stored)."""

    marca: Optional[str]
    categoria: Optional[str]
    modelos: list[int]
    pedido_id: Optional[int]
    monto_unit: Optional[Decimal]
    porcentaje: Optional[Decimal]
    valores_modelos: dict[int, tuple[Optional[Decimal], Optional[Decimal]]]
    base: str = BASE_FACTURA
    incluye_iva: bool = False
    monto_total: Optional[Decimal] = None
    reparto_criterio: Optional[str] = None
    # An invoice bonus's item list, normalized (`_validar_lista`); None: left out of an edit, the stored one stays.
    lista: Optional["Lista"] = None


@dataclass(frozen=True)
class GrupoValido:
    nombre: str
    tipo: str
    porcentaje: Optional[Decimal]
    monto_unit: Optional[Decimal]
    monto_total: Optional[Decimal]
    reparto_criterio: Optional[str]


@dataclass(frozen=True)
class ItemValido:
    porcentaje: Optional[Decimal] = None
    monto_unit: Optional[Decimal] = None
    grupo: Optional[str] = None
    sin_descuento: bool = False


@dataclass(frozen=True)
class Lista:
    """An invoice bonus's validated item list: groups by name, items by id (empty: no list, the whole invoice)."""

    grupos: dict[str, GrupoValido]
    items: dict[int, ItemValido]


def _item_id(modelo) -> int:
    return modelo.item_id if isinstance(modelo, SellInBonoModeloIn) else modelo


def _texto(valor: Optional[str]) -> Optional[str]:
    return (valor or "").strip() or None


def _validar_alcance(db: Session, data: SellInBonoIn) -> tuple[Optional[str], Optional[str], list[int], Optional[int]]:
    marca, categoria = _texto(data.marca), _texto(data.categoria)
    modelos = sorted({_item_id(m) for m in data.modelos})
    dados = {"marca": marca, "categoria": categoria, "modelos": modelos, "pedido_id": data.pedido_id}
    propio = _CAMPO_DE_ALCANCE[data.alcance]
    for campo, valor in dados.items():
        # A brand bonus may narrow to one of its categories (SISO S3: "los routers solo de tp-link").
        if campo != propio and valor and not (data.alcance == "marca" and campo == "categoria"):
            raise SellInBonoError(f"Un bono {_ALCANCES[data.alcance]} no lleva {_NOMBRE_CAMPO[campo]}")
    if data.alcance == "marca":
        if marca is None:
            raise SellInBonoError("Falta la marca del bono")
        de_marca = db.query(ProductoERP.item_id).filter(ProductoERP.marca == marca)
        if categoria is not None:
            if not de_marca.filter(ProductoERP.categoria == categoria).limit(1).first():
                raise SellInBonoError(f"No hay productos de la marca {marca} en la categoría {categoria}")
        elif not de_marca.limit(1).first():
            raise SellInBonoError(f"No hay productos de la marca {marca}")
    elif data.alcance == "categoria":
        if categoria is None:
            raise SellInBonoError("Falta la categoría del bono")
        if not db.query(ProductoERP.item_id).filter(ProductoERP.categoria == categoria).limit(1).first():
            raise SellInBonoError(f"No hay productos de la categoría {categoria}")
    elif data.alcance == "modelos":
        if not modelos:
            raise SellInBonoError("Elegí al menos un modelo")
        existen = {i for (i,) in db.query(ProductoERP.item_id).filter(ProductoERP.item_id.in_(modelos))}
        faltan = [i for i in modelos if i not in existen]
        if faltan:
            raise SellInBonoError(f"No existen los items: {', '.join(str(i) for i in faltan)}")
    else:
        if data.pedido_id is None:
            raise SellInBonoError("Falta el pedido de compra del bono")
        if db.get(PedidoCompra, data.pedido_id) is None:
            raise SellInBonoError(f"No existe el pedido de compra {data.pedido_id}")
    return marca, categoria, modelos, data.pedido_id


def _validar_base(data: SellInBonoIn, base: str, incluye_iva: bool, de_tactical: bool = False) -> None:
    """A cost bonus is a % of the product's costo SI, or an amount per unit (tacticals T1), over a brand, category or
    models (the DB CHECK `ck_sell_in_bonos_marca_costo_venta`), in ARS, or in USD when it is a tactical's line that is
    not a total (tactical sell in USD: costo SI values each purchase invoice at its own rate, `costo_si.generado`); only
    it may take its value with VAT included (S33)."""
    if base == BASE_COSTO_VENTA:
        if data.moneda != "ARS" and not (de_tactical and data.moneda == "USD" and data.tipo != MONTO_TOTAL):
            raise SellInBonoError("Un bono sobre el costo va en pesos (ARS)")
        if data.alcance == "factura":
            raise SellInBonoError("Un bono sobre el costo no puede ser por factura")
    elif incluye_iva:
        raise SellInBonoError("Solo un bono sobre el costo puede incluir IVA")


def validar(
    db: Session,
    data: SellInBonoIn,
    base: Optional[str] = None,
    incluye_iva: Optional[bool] = None,
    de_tactical: bool = False,
    nuevo: bool = True,
) -> Campos:
    """The rules the operator can break, in one readable message each; returns the normalized fields.
    `base` / `incluye_iva`: the effective ones (an edit's stored ones); None: the body's. `de_tactical`: the bonus is
    (or will be) a tactical's line. `nuevo`: a lump sum being loaded, refused for now (sell-in-costo-si T5 PR A,
    L25: a lump sum is no longer split over sales; a sell-in one will be divided by an established quantity on the
    invoices, PR E, and one over sales is sell out). An edit, or a tactical line that already was one, is not new:
    what is stored keeps working as before."""
    if data.tipo == MONTO_TOTAL and nuevo:
        raise SellInBonoError(MONTO_TOTAL_RETIRADO)
    base = data.base if base is None else base
    incluye_iva = data.incluye_iva if incluye_iva is None else incluye_iva
    _validar_base(data, base, incluye_iva, de_tactical)
    marca, categoria, modelos, pedido_id = _validar_alcance(db, data)
    if data.tipo != MONTO_TOTAL:
        if data.monto_total is not None:
            raise SellInBonoError("Solo un bono por monto total lleva monto total")
        if data.reparto_criterio is not None:
            raise SellInBonoError("El reparto es solo para un bono por monto total")
    if data.tipo == MONTO_TOTAL:
        _validar_total(data, base)
    elif data.tipo == "por_unidad":
        if data.porcentaje is not None:
            raise SellInBonoError("Un bono por unidad no lleva porcentaje")
        # An invoice bonus may have none: its items carry it (`_exigir_algun_monto`).
        if data.monto_unit is None and data.alcance != "factura":
            raise SellInBonoError("Falta el monto por unidad del bono")
        if data.monto_unit is not None and data.monto_unit <= 0:
            raise SellInBonoError("El monto por unidad debe ser mayor que cero")
    else:
        if data.monto_unit is not None:
            raise SellInBonoError("Un bono por porcentaje no lleva monto por unidad")
        if data.porcentaje is None:
            raise SellInBonoError("Falta el porcentaje del bono")
        if data.porcentaje <= 0:
            raise SellInBonoError("El porcentaje debe ser mayor que cero")
        if data.porcentaje > 100:
            raise SellInBonoError("El porcentaje no puede superar 100")
    if data.fecha_desde > data.fecha_hasta:
        raise SellInBonoError("La fecha desde no puede ser posterior a la fecha hasta")
    if data.tope_unidades is not None and data.tope_unidades <= 0:
        raise SellInBonoError("El tope de unidades debe ser mayor que cero")
    if data.tope_monto is not None and data.tope_monto <= 0:
        raise SellInBonoError("El tope de monto debe ser mayor que cero")
    valores_modelos = _validar_valores_modelos(data)
    lista = _validar_lista(db, data)
    return Campos(
        marca=marca,
        categoria=categoria,
        modelos=modelos,
        pedido_id=pedido_id,
        monto_unit=data.monto_unit.quantize(Decimal("0.01")) if data.monto_unit is not None else None,
        porcentaje=data.porcentaje.quantize(Decimal("0.0001")) if data.porcentaje is not None else None,
        valores_modelos=valores_modelos,
        base=base,
        incluye_iva=incluye_iva,
        monto_total=data.monto_total.quantize(Decimal("0.01")) if data.monto_total is not None else None,
        reparto_criterio=data.reparto_criterio,
        lista=lista,
    )


def _dos_decimales(valor: Decimal) -> bool:
    return valor == valor.quantize(Decimal("0.01"))


def _validar_grupo(grupo: SellInBonoGrupoIn) -> GrupoValido:
    nombre = grupo.nombre.strip()
    if not nombre:
        raise SellInBonoError("Falta el nombre de un grupo")
    if grupo.valor <= 0:
        raise SellInBonoError(f"El valor del grupo {nombre} debe ser mayor que cero")
    if grupo.tipo == "porcentaje" and grupo.valor > 100:
        raise SellInBonoError(f"El porcentaje del grupo {nombre} no puede superar 100")
    if grupo.tipo != "porcentaje" and not _dos_decimales(grupo.valor):
        raise SellInBonoError(f"El monto del grupo {nombre} admite hasta 2 decimales")
    if grupo.tipo == MONTO_TOTAL and grupo.reparto_criterio is None:
        raise SellInBonoError(f"Elegí cómo repartir el monto total del grupo {nombre}")
    if grupo.tipo != MONTO_TOTAL and grupo.reparto_criterio is not None:
        raise SellInBonoError(f"El grupo {nombre} no es por monto total: no lleva reparto")
    return GrupoValido(
        nombre=nombre,
        tipo=grupo.tipo,
        porcentaje=grupo.valor.quantize(Decimal("0.0001")) if grupo.tipo == "porcentaje" else None,
        monto_unit=grupo.valor.quantize(Decimal("0.01")) if grupo.tipo == "por_unidad" else None,
        monto_total=grupo.valor.quantize(Decimal("0.01")) if grupo.tipo == MONTO_TOTAL else None,
        reparto_criterio=grupo.reparto_criterio,
    )


def _validar_item(item: SellInBonoItemFacturaIn, grupos: dict[str, GrupoValido]) -> ItemValido:
    i = item.item_id
    grupo = (item.grupo or "").strip() or None
    valores = [item.porcentaje is not None, item.monto_unit is not None, grupo is not None, item.sin_descuento]
    if sum(valores) > 1:
        raise SellInBonoError(f"El ítem {i} lleva más de un valor: elegí uno solo (propio, grupo o sin descuento)")
    if item.porcentaje is not None and not 0 < item.porcentaje <= 100:
        raise SellInBonoError(f"El porcentaje del ítem {i} debe ser mayor que cero y hasta 100")
    if item.monto_unit is not None and item.monto_unit <= 0:
        raise SellInBonoError(f"El monto por unidad del ítem {i} debe ser mayor que cero")
    if grupo is not None and grupo not in grupos:
        raise SellInBonoError(f"El grupo {grupo} del ítem {i} no existe")
    return ItemValido(
        porcentaje=item.porcentaje.quantize(Decimal("0.0001")) if item.porcentaje is not None else None,
        monto_unit=item.monto_unit.quantize(Decimal("0.01")) if item.monto_unit is not None else None,
        grupo=grupo,
        sin_descuento=item.sin_descuento,
    )


def _validar_lista(db: Session, data: SellInBonoIn) -> Optional[Lista]:
    """An invoice bonus's item list (sell in factura items): only on an invoice bonus; groups named once each, with a
    positive value of their kind and, for a total, its criterion; each item once, in the catalog, with at most one
    value and a group that exists; no empty group. None when an edit left both fields out (the stored list stays)."""
    if not {"grupos", "items"} & data.model_fields_set:
        return None
    if data.alcance != "factura":
        if data.grupos or data.items:
            raise SellInBonoError("Solo un bono por factura lleva ítems y grupos")
        return Lista({}, {})
    grupos: dict[str, GrupoValido] = {}
    for grupo in data.grupos:
        valido = _validar_grupo(grupo)
        if valido.nombre in grupos:
            raise SellInBonoError(f"El grupo {valido.nombre} está repetido")
        grupos[valido.nombre] = valido
    items: dict[int, ItemValido] = {}
    for item in data.items:
        if item.item_id in items:
            raise SellInBonoError(f"El ítem {item.item_id} está repetido")
        items[item.item_id] = _validar_item(item, grupos)
    vacios = sorted(set(grupos) - {i.grupo for i in items.values()})
    if vacios:
        raise SellInBonoError(f"El grupo {vacios[0]} no tiene ítems")
    if items:
        existen = {i for (i,) in db.query(ProductoERP.item_id).filter(ProductoERP.item_id.in_(list(items)))}
        faltan = sorted(set(items) - existen)
        if faltan:
            raise SellInBonoError(f"No existen los items: {', '.join(str(i) for i in faltan)}")
    return Lista(grupos, items)


def _validar_total(data: SellInBonoIn, base: str) -> None:
    """A total split across products: a cost bonus, ARS (`_validar_base`), a positive total, a criterion, no value per
    unit, no cap (the total is its cap) and no model's own value (DB CHECK `ck_sell_in_bonos_marca_monto_total`)."""
    if base != BASE_COSTO_VENTA:
        raise SellInBonoError("Un bono por monto total es solo sobre el costo de la venta")
    if data.monto_unit is not None or data.porcentaje is not None:
        raise SellInBonoError("Un bono por monto total no lleva monto por unidad ni porcentaje")
    if data.monto_total is None:
        raise SellInBonoError("Falta el monto total del bono")
    if data.monto_total <= 0:
        raise SellInBonoError("El monto total debe ser mayor que cero: en sell in no se descuenta un monto negativo")
    if data.reparto_criterio is None:
        raise SellInBonoError("Elegí cómo repartir el monto total")
    if data.tope_unidades is not None or data.tope_monto is not None:
        raise SellInBonoError("Un monto total no lleva topes: el total es su tope")
    if any(isinstance(m, SellInBonoModeloIn) and (m.monto_unit is not None or m.porcentaje is not None)
           for m in data.modelos):  # fmt: skip
        raise SellInBonoError("Un bono por monto total no lleva valor propio por modelo")


def _validar_valores_modelos(data: SellInBonoIn) -> dict[int, tuple[Optional[Decimal], Optional[Decimal]]]:
    """Each model's own value: of the bonus's kind, positive, a percentage up to 100; a model listed twice is
    refused when either is an object (two bare ids are the same model, as before)."""
    vistos: set[int] = set()
    valores: dict[int, tuple[Optional[Decimal], Optional[Decimal]]] = {}
    for modelo in data.modelos:
        item_id = _item_id(modelo)
        if item_id in vistos and (isinstance(modelo, SellInBonoModeloIn) or item_id in valores):
            raise SellInBonoError(f"El modelo {item_id} está repetido")
        vistos.add(item_id)
        if not isinstance(modelo, SellInBonoModeloIn):
            continue
        monto, porcentaje = modelo.monto_unit, modelo.porcentaje
        if monto is not None:
            if data.tipo != "por_unidad":
                raise SellInBonoError(f"Un bono por porcentaje no lleva monto por unidad en el modelo {item_id}")
            if monto <= 0:
                raise SellInBonoError(f"El monto por unidad del modelo {item_id} debe ser mayor que cero")
        if porcentaje is not None:
            if data.tipo != "porcentaje":
                raise SellInBonoError(f"Un bono por unidad no lleva porcentaje en el modelo {item_id}")
            if porcentaje <= 0:
                raise SellInBonoError(f"El porcentaje del modelo {item_id} debe ser mayor que cero")
            if porcentaje > 100:
                raise SellInBonoError(f"El porcentaje del modelo {item_id} no puede superar 100")
        valores[item_id] = (
            monto.quantize(Decimal("0.01")) if monto is not None else None,
            porcentaje.quantize(Decimal("0.0001")) if porcentaje is not None else None,
        )
    return valores


def _modelos(db: Session, bono_ids: list[int]) -> dict[int, list[tuple[int, Optional[Decimal], Optional[Decimal]]]]:
    """Each bonus's models as `(item_id, monto_unit, porcentaje)`, by item id."""
    modelos: dict[int, list[tuple[int, Optional[Decimal], Optional[Decimal]]]] = {}
    for bono_id, item_id, monto_unit, porcentaje in (
        db.query(SellInBonoItem.bono_id, SellInBonoItem.item_id, SellInBonoItem.monto_unit, SellInBonoItem.porcentaje)
        .join(SellInBonoMarca, SellInBonoMarca.id == SellInBonoItem.bono_id)
        # An invoice bonus's rows are its item list (`_listas`), not models.
        .filter(SellInBonoItem.bono_id.in_(bono_ids), SellInBonoMarca.alcance != "factura")
        .order_by(SellInBonoItem.bono_id, SellInBonoItem.item_id)
    ):
        modelos.setdefault(bono_id, []).append((item_id, monto_unit, porcentaje))
    return modelos


def _listas(db: Session, bono_ids: list[int]) -> dict[int, tuple[list[dict], list[dict]]]:
    """Each invoice bonus's item list as `(grupos, items)`: groups by name `{nombre, tipo, valor, reparto_criterio}`,
    items by id `{item_id, porcentaje, monto_unit, grupo, sin_descuento, cuota}`. Only bonuses with rows."""
    if not bono_ids:
        return {}
    grupos: dict[int, dict[int, SellInBonoGrupo]] = {}
    for g in db.query(SellInBonoGrupo).filter(SellInBonoGrupo.bono_id.in_(bono_ids)):
        grupos.setdefault(g.bono_id, {})[g.id] = g
    salida: dict[int, tuple[list[dict], list[dict]]] = {}
    i = SellInBonoItem
    for fila in (
        db.query(i)
        .join(SellInBonoMarca, SellInBonoMarca.id == i.bono_id)
        .filter(i.bono_id.in_(bono_ids), SellInBonoMarca.alcance == "factura")
        .order_by(i.bono_id, i.item_id)
    ):
        de_bono = grupos.get(fila.bono_id, {})
        if fila.bono_id not in salida:
            salida[fila.bono_id] = (
                [
                    {
                        "nombre": g.nombre,
                        "tipo": g.tipo,
                        "valor": {"porcentaje": g.porcentaje, "por_unidad": g.monto_unit}.get(g.tipo, g.monto_total),
                        "reparto_criterio": g.reparto_criterio,
                    }
                    for g in sorted(de_bono.values(), key=lambda g: g.nombre)
                ],
                [],
            )
        salida[fila.bono_id][1].append(
            {
                "item_id": fila.item_id,
                "porcentaje": fila.porcentaje,
                "monto_unit": fila.monto_unit,
                "grupo": de_bono[fila.grupo_id].nombre if fila.grupo_id is not None else None,
                "sin_descuento": bool(fila.sin_descuento),
                "cuota": fila.cuota,  # its fixed share of an `iguales` / `costo` group total (`fijar_cuotas`)
            }
        )
    return salida


def _str(valor: Optional[Decimal]) -> Optional[str]:
    return str(valor) if valor is not None else None


def _valores(db: Session, bono: SellInBonoMarca) -> dict:
    """The audit snapshot: the bonus's fields, its model ids and the models with their own value."""
    valores = {campo: getattr(bono, campo) for campo in _CAMPOS}
    for campo, valor in valores.items():
        if isinstance(valor, (date, Decimal)):
            valores[campo] = str(valor)  # JSON-safe
    modelos = _modelos(db, [bono.id]).get(bono.id, [])
    grupos, items = _listas(db, [bono.id]).get(bono.id, ([], []))
    return {
        "bono_id": bono.id,
        **valores,
        # An invoice bonus's item list (sell in factura items): before/after on every edit's audit row.
        "grupos": [{**g, "valor": _str(g["valor"])} for g in grupos],
        "items": [
            {**i, "porcentaje": _str(i["porcentaje"]), "monto_unit": _str(i["monto_unit"]), "cuota": _str(i["cuota"])}
            for i in items
        ],
        "modelos": [item_id for item_id, _, _ in modelos],
        "valores_modelos": [
            {"item_id": item_id, "monto_unit": _str(monto), "porcentaje": _str(porcentaje)}
            for item_id, monto, porcentaje in modelos
            if monto is not None or porcentaje is not None
        ],
        "estado": bono.estado,
    }


def _audit(
    db: Session,
    tipo: TipoAccion,
    usuario_id: int,
    antes: Optional[dict],
    despues: dict,
    motivo: Optional[str] = None,
    es_masivo: bool = False,
) -> None:
    db.add(
        Auditoria(
            item_id=None,
            usuario_id=usuario_id,
            tipo_accion=tipo,
            valores_anteriores=antes,
            valores_nuevos=despues,
            es_masivo=es_masivo,
            comentario=motivo,
            fecha=datetime.now(timezone.utc).replace(tzinfo=None),  # naive UTC, like the column's default
        )
    )


def _reparto_de(db: Session, bono: SellInBonoMarca) -> Optional[tuple]:
    """What a total bonus's fixed shares depend on: the total, its criterion and the reach they split over (None for
    a bonus not stored yet). Dates, text, currency label and caps are not in it, so editing them keeps the shares."""
    if bono.id is None:
        return None
    modelos = frozenset(i for (i,) in db.query(SellInBonoItem.item_id).filter(SellInBonoItem.bono_id == bono.id))
    return (
        bono.tipo,
        bono.monto_total,
        bono.reparto_criterio,
        bono.alcance,
        bono.marca,
        bono.categoria,
        bono.pedido_id,
        modelos,
    )


def _asignar(db: Session, bono: SellInBonoMarca, data: SellInBonoIn, campos: Campos) -> None:
    total_antes = (bono.tipo, bono.monto_total, bono.reparto_criterio)
    reparto_antes = _reparto_de(db, bono)
    for campo in ("alcance", "tipo", "moneda", "fecha_desde", "fecha_hasta", "descripcion"):
        setattr(bono, campo, getattr(data, campo))
    campos_bono = ("marca", "categoria", "pedido_id", "monto_unit", "porcentaje", "base", "incluye_iva")
    for campo in (*campos_bono, "monto_total", "reparto_criterio"):
        setattr(bono, campo, getattr(campos, campo))
    # A cap left out of the body keeps the stored one (a new bonus has none); an explicit null removes it.
    if "tope_unidades" in data.model_fields_set:
        bono.tope_unidades = data.tope_unidades
    if "tope_monto" in data.model_fields_set:
        bono.tope_monto = data.tope_monto.quantize(Decimal("0.01")) if data.tope_monto is not None else None
    # Same for the flag (T27b): a new bonus stacks unless told otherwise.
    if "acumulable" in data.model_fields_set or bono.acumulable is None:
        bono.acumulable = data.acumulable
    db.flush()
    if bono.alcance == "factura":
        _guardar_lista(db, bono, campos.lista, reparto_antes is not None and reparto_antes[3] == "factura")
        _exigir_algun_monto(db, bono)
        return
    # The model list, replaced: rows that stay are kept, so their trigger queues only a real change. A model
    # sent as an object takes its values; one sent as a bare id keeps its stored value of the bonus's kind.
    db.query(SellInBonoGrupo).filter(SellInBonoGrupo.bono_id == bono.id).delete(synchronize_session=False)
    actuales = {item.item_id: item for item in db.query(SellInBonoItem).filter(SellInBonoItem.bono_id == bono.id)}
    for item_id, item in actuales.items():
        if item_id not in campos.modelos:
            db.delete(item)
        elif item_id in campos.valores_modelos:
            item.monto_unit, item.porcentaje = campos.valores_modelos[item_id]
        elif bono.tipo == "porcentaje":
            item.monto_unit = None
        else:
            item.porcentaje = None
    db.add_all(
        SellInBonoItem(bono_id=bono.id, item_id=i, **_valor_nuevo(campos, i))
        for i in campos.modelos
        if i not in actuales
    )
    db.flush()
    if MONTO_TOTAL not in (bono.tipo, total_antes[0]):
        return  # neither is nor was a total: no share to write (and no query)
    # Shares are fixed when saved (tmt spec): split again only when the total, its criterion or its reach changes,
    # never with today's costs and rate on a date or text edit (as sell out's `resplit`).
    cambio = reparto_antes != _reparto_de(db, bono) and _repartir(db, bono)
    if cambio or (bono.tipo, bono.monto_total, bono.reparto_criterio) != total_antes:
        _encolar(db, bono)


def _exigir_algun_monto(db: Session, bono: SellInBonoMarca) -> None:
    """A per-unit invoice bonus with no amount of its own needs an item with one (its own or its group's): otherwise
    it gives nothing. Read after the list is written: an edit may leave the list out and keep the stored one."""
    if bono.tipo != "por_unidad" or bono.monto_unit is not None:
        return
    i = SellInBonoItem
    con_monto = or_(i.monto_unit.isnot(None), i.porcentaje.isnot(None), i.grupo_id.isnot(None))
    if db.query(i.id).filter(i.bono_id == bono.id, con_monto).first() is None:
        raise SellInBonoError(SIN_NINGUN_MONTO)


def _guardar_lista(db: Session, bono: SellInBonoMarca, lista: Optional[Lista], era_factura: bool) -> None:
    """Writes an invoice bonus's item list, only the difference (rows that stay are kept, so their triggers queue only
    a real change). `lista` None (an edit that left it out) keeps the stored list; a bonus that was not an invoice
    bonus loses its former rows (models are not an item list)."""
    if lista is None:
        if era_factura:
            return
        lista = Lista({}, {})
    actuales = {item.item_id: item for item in db.query(SellInBonoItem).filter(SellInBonoItem.bono_id == bono.id)}
    grupos = {g.nombre: g for g in db.query(SellInBonoGrupo).filter(SellInBonoGrupo.bono_id == bono.id)}
    for nombre, fila in list(grupos.items()):
        if nombre not in lista.grupos:
            # Its items go with it (the FK's cascade): forget them here, the list writes them again if they stay.
            for item_id in [i for i, item in actuales.items() if item.grupo_id == fila.id]:
                db.expunge(actuales.pop(item_id))
            db.delete(grupos.pop(nombre))
    db.flush()
    cambiados: set[str] = set()  # groups whose value or criterion changed (new ones too): their shares are redone
    for nombre, valido in lista.grupos.items():
        fila = grupos.get(nombre)
        if fila is None:
            fila = grupos[nombre] = SellInBonoGrupo(bono_id=bono.id, nombre=nombre)
            db.add(fila)
        valores = (valido.tipo, valido.porcentaje, valido.monto_unit, valido.monto_total, valido.reparto_criterio)
        if (fila.tipo, fila.porcentaje, fila.monto_unit, fila.monto_total, fila.reparto_criterio) != valores:
            fila.tipo, fila.porcentaje, fila.monto_unit, fila.monto_total, fila.reparto_criterio = valores
            cambiados.add(nombre)
    db.flush()
    forzar = frozenset(grupos[nombre].id for nombre in cambiados)
    for item_id, item in actuales.items():
        if item_id not in lista.items:
            db.delete(item)
    db.flush()
    for item_id, valido in lista.items.items():
        valores = (
            valido.porcentaje,
            valido.monto_unit,
            grupos[valido.grupo].id if valido.grupo is not None else None,
            valido.sin_descuento,
        )
        item = actuales.get(item_id)
        if item is None:
            item = SellInBonoItem(bono_id=bono.id, item_id=item_id)
            db.add(item)
        elif (item.porcentaje, item.monto_unit, item.grupo_id, bool(item.sin_descuento)) == valores:
            continue
        item.porcentaje, item.monto_unit, item.grupo_id, item.sin_descuento = valores
        item.cuota = None  # a member that moved takes its share again (`fijar_cuotas`)
    db.flush()
    fijar_cuotas(db, bono, forzar)


def fijar_cuotas(db: Session, bono: SellInBonoMarca, forzar: frozenset[int] = frozenset()) -> None:
    """Each `iguales` / `costo` group total's fixed shares over its listed members, written on their rows: what a
    total over several products does today (`_asignar`, owner L2 Q3 "Igual que ahora"), so the reconcile never splits
    it again with later costs or rates (verifier B1). Redone for a group in `forzar` (its total or criterion changed)
    or whose members changed (one with no share, or shares that no longer add up to its total); kept otherwise. A
    member of any other group has none. A split that cannot be made (no cost loaded, no rate) refuses the save."""
    grupos = {g.id: g for g in db.query(SellInBonoGrupo).filter(SellInBonoGrupo.bono_id == bono.id)}
    miembros: dict[int, list[SellInBonoItem]] = {}
    for item in db.query(SellInBonoItem).filter(SellInBonoItem.bono_id == bono.id, SellInBonoItem.grupo_id.isnot(None)):
        miembros.setdefault(item.grupo_id, []).append(item)
    tasa: Optional[Decimal] = None
    for grupo_id, grupo in sorted(grupos.items()):
        filas = miembros.get(grupo_id, [])
        if grupo.tipo != MONTO_TOTAL or grupo.reparto_criterio not in criterio_reparto.FIJOS:
            for fila in filas:
                fila.cuota = None
            continue
        cuotas = [fila.cuota for fila in filas]
        if grupo_id not in forzar and filas and None not in cuotas and sum(cuotas) == Decimal(grupo.monto_total):
            continue
        if grupo.reparto_criterio == criterio_reparto.COSTO and tasa is None:
            tasa = criterio_reparto.tasa_bna(db)
        try:
            nuevas = criterio_reparto.cuotas_fijas(
                db,
                sorted(fila.item_id for fila in filas),
                Decimal(grupo.monto_total),
                grupo.reparto_criterio,
                bono.moneda,
                tasa,
                criterio_reparto.Textos(
                    sin_alcance=f"El grupo {grupo.nombre} no tiene ítems: no hay entre quiénes repartir",
                    sin_costo=f"Ningún ítem del grupo {grupo.nombre} tiene costo cargado: no se puede repartir por costo",
                    sin_tasa=f"No hay tipo de cambio para pasar los costos del grupo {grupo.nombre}: no se puede repartir",
                ),
            )
        except criterio_reparto.CriterioError as exc:
            raise SellInBonoError(str(exc)) from exc
        for fila in filas:
            fila.cuota = nuevas.get(fila.item_id, Decimal("0"))
    db.flush()


def _repartir(db: Session, bono: SellInBonoMarca) -> bool:
    """Writes the fixed shares of a total bonus split `iguales` / `costo` over its scope as it stands (none for
    `unidades` or any other kind), only the difference; True when a share changed."""
    deseadas: dict[int, Decimal] = {}
    if bono.tipo == MONTO_TOTAL and bono.reparto_criterio in criterio_reparto.FIJOS:
        alcanzados = {
            i for (i,) in db.query(ProductoERP.item_id).filter(del_alcance(db, bono, ProductoERP.item_id, None))
        }
        # Combos get no share (their sales pay through their components); a PC is its own product (`combos.pcs`).
        item_ids = sorted(alcanzados - set(sin_pcs(db, componentes_de(db, alcanzados))))
        tasa = criterio_reparto.tasa_bna(db) if bono.reparto_criterio == criterio_reparto.COSTO else None
        try:
            deseadas = criterio_reparto.cuotas_fijas(
                db, item_ids, Decimal(bono.monto_total), bono.reparto_criterio, "ARS", tasa, _TEXTOS_BONO
            )
        except criterio_reparto.CriterioError as exc:
            raise SellInBonoError(str(exc)) from exc
    actuales = {r.item_id: r for r in db.query(SellInBonoReparto).filter(SellInBonoReparto.bono_id == bono.id)}
    cambio = False
    for item_id, fila in actuales.items():
        if item_id not in deseadas:
            db.delete(fila)
            cambio = True
        elif Decimal(fila.monto) != deseadas[item_id]:
            fila.monto = deseadas[item_id]
            cambio = True
    nuevas = [SellInBonoReparto(bono_id=bono.id, item_id=i, monto=m) for i, m in deseadas.items() if i not in actuales]
    db.add_all(nuevas)
    db.flush()
    return cambio or bool(nuevas)


def _encolar(db: Session, bono: SellInBonoMarca) -> None:
    """Queues the bonus for the `sell_in.bono` drain (its total, criterion or shares changed), like its triggers. The
    queue is Postgres's (a new bonus is queued by its insert trigger too)."""
    if db.get_bind().dialect.name != "postgresql":
        return
    db.execute(_ENCOLAR_BONO, {"ref": bono.id})
    db.execute(text("SELECT pg_notify(:canal, '')"), {"canal": bono_queue.CHANNEL})


def _valor_nuevo(campos: Campos, item_id: int) -> dict:
    monto_unit, porcentaje = campos.valores_modelos.get(item_id, (None, None))
    return {"monto_unit": monto_unit, "porcentaje": porcentaje}


def _exigir_pedido_vivo(db: Session, pedido_id: Optional[int]) -> None:
    """Refuses a cancelled or rejected operation, naming it (`pedidos_anulados`)."""
    mensaje = pedidos_anulados.rechazo(db, [pedido_id], lock=True)
    if mensaje is not None:
        raise SellInBonoError(mensaje)


def crear_bono(
    db: Session,
    data: SellInBonoIn,
    usuario_id: int,
    *,
    offset_origen_id: Optional[int] = None,
    estado: str = "activa",
) -> SellInBonoMarca:
    """`offset_origen_id`: the legacy offset a migration loads this bonus from (the offsets script only; the API
    never takes it), set before the first flush so the audit row carries it. `estado`: `pendiente` for a load that
    waits for approval (the API, tacticals approval S6)."""
    _exigir_pedido_vivo(db, data.pedido_id)
    bono = crear_bono_sin_commit(db, data, usuario_id, offset_origen_id=offset_origen_id, estado=estado)
    db.commit()
    db.refresh(bono)
    return bono


def crear_bono_sin_commit(
    db: Session,
    data: SellInBonoIn,
    usuario_id: int,
    *,
    offset_origen_id: Optional[int] = None,
    tactical: Optional[tuple[int, int]] = None,
    estado: str = "activa",
    heredado: bool = False,
) -> SellInBonoMarca:
    """The create step without committing: validation, the row, its models and one audit row. Shared by the single
    create and a tactical's lines (`app.services.tacticals`, several in one transaction). `tactical`: the
    `(tactical_id, tactical_linea)` it is a line of, set before the first flush. `estado`: `pendiente` for a load
    waiting for approval (`app.services.sell_in.aprobacion`): its INSERT queues no reconcile (`bono_queue` fires on
    an active bonus only) and every money reader skips it. `heredado`: a tactical line created again by a full edit
    that already was a lump sum (`validar`'s `nuevo`)."""
    campos = validar(db, data, de_tactical=tactical is not None, nuevo=not heredado)
    tactical_id, tactical_linea = tactical or (None, None)
    bono = SellInBonoMarca(
        usuario_id=usuario_id,
        estado=estado,
        offset_origen_id=offset_origen_id,
        tactical_id=tactical_id,
        tactical_linea=tactical_linea,
    )
    db.add(bono)
    _asignar(db, bono, data, campos)
    _audit(db, TipoAccion.SELL_IN_BONO_CREADO, usuario_id, None, _valores(db, bono))
    return bono


def bloquear_bonos(db: Session, bono_ids: list[int]) -> None:
    """Bulk void: lock every bonus row up front, in id order, so two bulk voids of the same bonuses never wait on each
    other; each single void then re-takes its own row without waiting."""
    db.query(SellInBonoMarca.id).filter(SellInBonoMarca.id.in_(list(bono_ids))).order_by(
        SellInBonoMarca.id
    ).with_for_update().all()


def _bloquear(db: Session, bono_id: int) -> Optional[SellInBonoMarca]:
    bono = db.query(SellInBonoMarca).filter(SellInBonoMarca.id == bono_id).with_for_update().first()
    if bono is not None and bono.estado == "anulada":
        raise SellInBonoYaAnulado(f"El bono {bono_id} está anulado")
    return bono


def editar_bono(db: Session, bono_id: int, data: SellInBonoIn, usuario_id: int) -> Optional[SellInBonoMarca]:
    """Full replace of an active bonus. None when it does not exist; `SellInBonoYaAnulado` when voided."""
    bono = editar_bono_sin_commit(db, bono_id, data, usuario_id, a_pendiente_si_cambia=True)
    if bono is None:
        return None
    db.commit()
    db.refresh(bono)
    return bono


def editar_bono_sin_commit(
    db: Session, bono_id: int, data: SellInBonoIn, usuario_id: int, *, a_pendiente_si_cambia: bool = False
) -> Optional[SellInBonoMarca]:
    """THE edit step, without committing: lock, validation, full replace and one audit row. Shared by the single edit
    and a tactical's edit (`app.services.tacticals.editar`, several in one transaction). `a_pendiente_si_cambia`
    (the single edit; a tactical's edit decides for the whole tactical): an approved bonus whose money changed goes
    back to pending (tacticals approval S4, S5; a tactical's line takes its whole tactical back); a description edit
    keeps it approved."""
    bono = _bloquear(db, bono_id)
    if bono is None:
        return None
    if "base" in data.model_fields_set and data.base != bono.base:
        raise SellInBonoError(
            "La base del bono no se puede cambiar: lo que ya generó se contaría dos veces; anulalo y cargá otro"
        )
    incluye_iva = data.incluye_iva if "incluye_iva" in data.model_fields_set else bono.incluye_iva
    campos = validar(
        db, data, bono.base, incluye_iva, de_tactical=bono.tactical_id is not None, nuevo=bono.tipo != MONTO_TOTAL
    )
    if data.moneda != bono.moneda and bono.tope_monto is not None and "tope_monto" not in data.model_fields_set:
        # The stored money cap is in the old currency: kept as is it would silently mean another amount.
        raise SellInBonoError("Al cambiar la moneda hay que volver a indicar el tope de monto")
    if campos.pedido_id != bono.pedido_id:  # the operation it already has stays, cancelled later or not
        _exigir_pedido_vivo(db, campos.pedido_id)
    antes = _valores(db, bono)
    _asignar(db, bono, data, campos)
    despues = _valores(db, bono)
    _audit(db, TipoAccion.SELL_IN_BONO_EDITADO, usuario_id, antes, despues)
    if a_pendiente_si_cambia:
        aprobacion.a_pendiente_si_cambia(db, bono, antes, despues, ("bono_id", "descripcion"), usuario_id)
    return bono


def entrada_guardada(db: Session, bono: SellInBonoMarca) -> SellInBonoIn:
    """The bonus's stored values as an edit body: every field, its models as bare ids (each keeps its stored value)
    and no caps (a cap left out keeps the stored one, `_asignar`), nor an invoice bonus's item list (left out keeps the
    stored one)."""
    return SellInBonoIn(
        alcance=bono.alcance,
        marca=bono.marca,
        categoria=bono.categoria,
        modelos=[item_id for item_id, _, _ in _modelos(db, [bono.id]).get(bono.id, [])],
        pedido_id=bono.pedido_id,
        tipo=bono.tipo,
        monto_unit=bono.monto_unit,
        porcentaje=bono.porcentaje,
        monto_total=bono.monto_total,
        reparto_criterio=bono.reparto_criterio,
        moneda=bono.moneda,
        fecha_desde=bono.fecha_desde,
        fecha_hasta=bono.fecha_hasta,
        descripcion=bono.descripcion,
        base=bono.base,
        incluye_iva=bono.incluye_iva,
        acumulable=bono.acumulable,
    )


def anular_bono(db: Session, bono_id: int, usuario_id: int, motivo: Optional[str]) -> Optional[SellInBonoMarca]:
    """Void a bonus (the worker then voids what it generated). None when it does not exist;
    `SellInBonoYaAnulado` on a second call."""
    bono = anular_bono_sin_commit(db, bono_id, usuario_id, motivo)
    if bono is None:
        return None
    db.commit()
    db.refresh(bono)
    return bono


def anular_bono_sin_commit(
    db: Session, bono_id: int, usuario_id: int, motivo: Optional[str], es_masivo: bool = False
) -> Optional[SellInBonoMarca]:
    """THE void step, without committing (the single void and the bulk one, `anular_masivo`, commit; `es_masivo`
    marks its audit row). None when it does not exist; `SellInBonoYaAnulado` before any change when it is already
    voided."""
    bono = _bloquear(db, bono_id)
    if bono is None:
        return None
    bono.estado = "anulada"
    db.flush()
    _audit(
        db,
        TipoAccion.SELL_IN_BONO_ANULADO,
        usuario_id,
        None,
        _valores(db, bono),
        motivo,
        es_masivo,
    )
    return bono


@dataclass(frozen=True)
class FiltrosBonos:
    """The bonus list's filters, the Sell in tab's top filters but `aplica`. Every field is optional (None = no
    filter)."""

    estado: Optional[str] = None
    marca: Optional[str] = None  # exact
    q: Optional[str] = None  # the bonus's description or brand, case-insensitive substring
    marcas: Optional[list[str]] = None  # bonuses whose scope reaches a product of any of them (alcanza_marcas)
    moneda: Optional[str] = None
    fecha_desde: Optional[date] = None  # the bonus's own range overlaps the period, inclusive
    fecha_hasta: Optional[date] = None


def listar_bonos(
    db: Session, filtros: FiltrosBonos, *, page: int = 1, page_size: int = 50
) -> tuple[list[SellInBonoMarca], int]:
    """One page of bonuses, newest first.

    The period keeps a bonus whose `fecha_desde`..`fecha_hasta` (purchase invoice dates, a 'costo_venta'
    bonus too) overlaps it, bounds included; one bound alone keeps those that reach past it. `marcas` keeps the
    bonuses whose scope reaches a product of those brands, whatever the scope (`bonos_alcance.alcanza_marcas`);
    the exact `marca` stays the bonus's own brand."""
    query = db.query(SellInBonoMarca)
    if filtros.estado is not None:
        query = query.filter(SellInBonoMarca.estado == filtros.estado)
    if filtros.marca:
        query = query.filter(SellInBonoMarca.marca == filtros.marca.strip())
    q = (filtros.q or "").strip()
    if q:
        query = query.filter(or_(contiene(SellInBonoMarca.descripcion, q), contiene(SellInBonoMarca.marca, q)))
    if filtros.marcas:
        query = query.filter(alcanza_marcas(filtros.marcas))
    if filtros.moneda is not None:
        query = query.filter(SellInBonoMarca.moneda == filtros.moneda)
    if filtros.fecha_desde is not None:
        query = query.filter(SellInBonoMarca.fecha_hasta >= filtros.fecha_desde)
    if filtros.fecha_hasta is not None:
        query = query.filter(SellInBonoMarca.fecha_desde <= filtros.fecha_hasta)
    total = query.count()
    bonos = query.order_by(SellInBonoMarca.id.desc()).offset((page - 1) * page_size).limit(page_size).all()
    return bonos, total


def serializar(db: Session, bonos: list[SellInBonoMarca]) -> list[dict]:
    """Bonuses with their models (code and description), operation number and what they generated (active
    purchases, units, amount per currency; a cost bonus's from what costo SI took off its invoices,
    `costo_si.generado`) and a cost bonus's purchased total and amount owed (`sell_in.amount_owed`): at most 8
    queries per page."""
    if not bonos:
        return []
    ids = [b.id for b in bonos]
    activa = SellInCompra.estado == "activa"
    compras = dict(
        db.query(SellInCompra.bono_id, func.count(SellInCompra.id))
        .filter(SellInCompra.bono_id.in_(ids), activa)
        .group_by(SellInCompra.bono_id)
        .all()
    )
    unidades: dict[int, int] = {}
    montos: dict[int, dict[str, Decimal]] = {}
    for bono_id, moneda, cantidad, monto in (
        db.query(
            SellInCompra.bono_id,
            SellInCompra.moneda,
            func.coalesce(func.sum(SellInCompraItem.cantidad), 0),
            func.coalesce(func.sum(SellInCompraItem.monto_asignado), 0),
        )
        .join(SellInCompraItem, SellInCompraItem.compra_id == SellInCompra.id)
        .filter(SellInCompra.bono_id.in_(ids), activa)
        .group_by(SellInCompra.bono_id, SellInCompra.moneda)
    ):
        unidades[bono_id] = unidades.get(bono_id, 0) + int(cantidad)
        montos.setdefault(bono_id, {})[moneda] = Decimal(str(monto)).quantize(Decimal("0.01"))
    # A cost bonus generates no purchase: what costo SI took off the invoices of its period (T5 PR B, L26), in each
    # currency it is in (an uncapped % in its steps' currency, sell in incident S1), one query when the page has any.
    # Set explicitly: none of its purchase numbers count, and an invoice no step got generated nothing.
    costo = {b.id: b for b in bonos if b.base == BASE_COSTO_VENTA}
    for bono_id in costo:
        compras[bono_id] = 0
        unidades[bono_id] = 0
        montos[bono_id] = {}
    for bono_id, (cantidad, por_moneda) in generado.de_bonos(db, costo).items():
        unidades[bono_id] = cantidad
        montos[bono_id] = {m: v.quantize(Decimal("0.01")) for m, v in por_moneda.items()}
    # Only an active one: costo SI applies active bonuses only, and a voided one owes nothing (no credit-note-only
    # negative amount).
    debidos = amount_owed.for_bonuses(db, [i for i, b in costo.items() if b.estado == "activa"])
    modelos = _modelos(db, ids)
    repartos = _repartos_de(db, [b.id for b in bonos if b.tipo == MONTO_TOTAL])
    listas = _listas(db, [b.id for b in bonos if b.alcance == "factura"])
    productos = {
        p.item_id: p
        for p in db.query(ProductoERP.item_id, ProductoERP.codigo, ProductoERP.descripcion).filter(
            ProductoERP.item_id.in_(
                {i for items in modelos.values() for i, _, _ in items}
                | {i for items in repartos.values() for i, _ in items}
                | {i["item_id"] for _, items in listas.values() for i in items}
            )
        )
    }
    pedido_ids = {b.pedido_id for b in bonos if b.pedido_id is not None}
    numeros = (
        dict(db.query(PedidoCompra.id, PedidoCompra.numero).filter(PedidoCompra.id.in_(pedido_ids)))
        if pedido_ids
        else {}
    )
    filas = []
    for bono in bonos:
        por_moneda = montos.get(bono.id, {})
        en_su_moneda = por_moneda.get(bono.moneda, Decimal("0.00"))
        # What it generated is in one currency: that one (a % of a USD product's cost, or a purchase in its
        # invoice's currency, sell in incident S1/S3); several or none: its own, `montos_generados` lists them all.
        moneda_generado = next(iter(por_moneda)) if len(por_moneda) == 1 else bono.moneda
        monto_generado = por_moneda.get(moneda_generado, Decimal("0.00"))
        filas.append(
            {
                **{col: getattr(bono, col) for col in _COLUMNAS},
                "modelos": [
                    {
                        "item_id": i,
                        "codigo": productos[i].codigo if i in productos else None,
                        "descripcion": productos[i].descripcion if i in productos else None,
                        "monto_unit": monto_unit,
                        "porcentaje": porcentaje,
                    }
                    for i, monto_unit, porcentaje in modelos.get(bono.id, [])
                ],
                "repartos": [
                    {
                        "item_id": i,
                        "codigo": productos[i].codigo if i in productos else None,
                        "descripcion": productos[i].descripcion if i in productos else None,
                        "monto": monto,
                    }
                    for i, monto in repartos.get(bono.id, [])
                ],
                "pedido_numero": numeros.get(bono.pedido_id),
                # An invoice bonus's item list (sell in factura items); empty without one.
                "grupos": listas.get(bono.id, ([], []))[0],
                "items": [
                    {
                        **i,
                        "codigo": productos[i["item_id"]].codigo if i["item_id"] in productos else None,
                        "descripcion": productos[i["item_id"]].descripcion if i["item_id"] in productos else None,
                    }
                    for i in listas.get(bono.id, ([], []))[1]
                ],
                "compras_activas": int(compras.get(bono.id, 0)),
                "unidades": unidades.get(bono.id, 0),
                # In `moneda_generado`; amounts in different currencies are listed apart, never added.
                "monto_generado": monto_generado,
                "moneda_generado": moneda_generado,
                "montos_generados": [{"moneda": m, "monto": v} for m, v in sorted(por_moneda.items())],
                # A cost bonus's purchased total and amount owed (owner 18/12, `sell_in.amount_owed`).
                "amount_owed": debidos.get(bono.id),
                # A money cap is in the bonus's own currency: only what was generated in it counts against it.
                **_restante(bono, unidades.get(bono.id, 0), en_su_moneda),
            }
        )
    return filas


def _repartos_de(db: Session, bono_ids: list[int]) -> dict[int, list[tuple[int, Decimal]]]:
    """Each total bonus's fixed shares as `(item_id, monto)`, by item id; no query without one."""
    salida: dict[int, list[tuple[int, Decimal]]] = {}
    if bono_ids:
        t = SellInBonoReparto
        for bono_id, item_id, monto in (
            db.query(t.bono_id, t.item_id, t.monto).filter(t.bono_id.in_(bono_ids)).order_by(t.bono_id, t.item_id)
        ):
            salida.setdefault(bono_id, []).append((item_id, monto))
    return salida


def _restante(bono: SellInBonoMarca, unidades: int, monto: Decimal) -> dict:
    """What is left of each cap after what the bonus generated. The reconcile never generates past the cap
    (`bonos._aplicar_topes`), so it is below zero only between lowering a cap and the worker applying it: shown as 0."""
    return {
        "tope_unidades_restantes": max(bono.tope_unidades - unidades, 0) if bono.tope_unidades is not None else None,
        "tope_monto_restante": max(Decimal(bono.tope_monto) - monto, Decimal("0.00")).quantize(Decimal("0.01"))
        if bono.tope_monto is not None
        else None,
    }


_COLUMNAS = (
    "id",
    "alcance",
    "marca",
    "categoria",
    "pedido_id",
    "tipo",
    "monto_unit",
    "porcentaje",
    "monto_total",
    "reparto_criterio",
    "moneda",
    "fecha_desde",
    "fecha_hasta",
    "descripcion",
    "estado",
    "tope_unidades",
    "tope_monto",
    "base",
    "incluye_iva",
    "acumulable",
    "offset_origen_id",
    "usuario_id",
    "tactical_id",  # a tactical's line is approved with its tactical (tacticals approval S6)
    "created_at",
    "updated_at",
)
