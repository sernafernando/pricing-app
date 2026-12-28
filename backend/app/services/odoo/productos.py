"""Pricing products -> Odoo products (odoo-roadmap track C, slice P3).

`ejecutar` compares every product with what Odoo last accepted (`odoo_productos.hash_enviado`) and creates or updates
only the ones that differ, as the Pricing system operator (`ODOO_SISTEMA_*`). Callers: `scripts/odoo_productos.py` (dry
run by default) and the `odoo.productos` worker, which stays idle until the first full load turns it on (`activa`).

Idempotent and restartable:
- Each run first reads the `pricing_item_id` of every Odoo product (unique there, addon `pricing_bridge_links` 1.4.0).
  That list, not our table, says what exists: a create whose answer was lost is linked, never repeated, and a product
  missing after an Odoo restore is created again.
- A product that lost only its number (the addon reinstalled) is found by the id our table keeps, and gets it back when
  its Internal Reference is still ours; when it is not, it is `observado` for a person, never created again.
- Batches of `LOTE`, each saved in its own transaction. A refused batch is retried one product at a time, so a bad
  product stops nobody. When Odoo does not answer or refuses the operator, the run stops (`Interrumpida`).
- One run at a time (advisory lock). No database transaction is open during an Odoo call, except the lock's own.

What is sent (`valores`): the Pricing master's name, EAN, brand and category (GBP's when not overridden), the GBP code,
the sale and purchase VAT, type, serial tracking and active. No cost and no price. Special cases:
- VAT: a product with no rate, several rates or 0 % (zero, exempt and untaxed are different taxes) is `observado` and
  not sent: a guessed VAT would end in an invoice.
- Barcode: only a code that is a real GTIN; the code itself always goes as the Internal Reference. Odoo refuses a
  repeated barcode, so of the products sharing one only the single enabled one gets it; with several, none does.
- Combos: a plain product with no stock of its own. Services: GBP category 67.
- Trial products (`services/trial_products`): only with their own switch on, whichever run it is. As they are in their own table, with no GBP number, category nor brand. An
  unlimited one is a service, and one with parts a combo.
- GBP categories 1 (unclassified) and 72 (PRODUCCIÓN) are not for sale: never created, archived if already in Odoo.
- Serial tracking exists in Odoo only with the `stock` module, and the brand only with OCA's `product_brand`: each is
  sent once its field is there, and the changed hash then sends every product again by itself. Brands go by name.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections import Counter, defaultdict
from collections.abc import Collection, Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.database import get_background_db
from app.models.configuracion import Configuracion
from app.models.odoo_producto import OBSERVADO, PENDIENTE, SINCRONIZADO, OdooProducto
from app.models.trial_product import TrialProduct, TrialProductPart
from app.services.combos.componentes import CombosNoSincronizados, exigir_combos_disponibles
from app.services.ml_publicar_padron import DEFAULT_COMP_ID, _parse_gbp_bool
from app.services.odoo.cumpleanos import identidad_sistema
from app.services.odoo.rpc import (
    OdooCredencialesInvalidas,
    OdooError,
    OdooNoConfigurado,
    OdooNoResponde,
    OdooPermiso,
    cliente,
)
from app.services.trial_products import goes_to_odoo, is_trial
from app.utils.text import decode_html_entities
from app.workers.handlers.odoo_sync import _descripcion_error, backoff

logger = logging.getLogger(__name__)

PRODUCTO = "product.product"
PLANTILLA = "product.template"
CATEGORIA = "product.category"
MARCA = "product.brand"
IMPUESTO = "account.tax"
SIN_MAILS = {"tracking_disable": True, "mail_create_nolog": True, "mail_create_nosubscribe": True}
CON_ARCHIVADOS = {"active_test": False}

LOTE = 50
# A run stops when more linked products than this vanish from Odoo, or lose their VAT, at once: that is a broken source
# (addon reinstalled, empty tax mirror), not work to do.
SALTO_MINIMO = 20
SALTO_PORCENTAJE = 5
RUN_LOCK_KEY = 84_217_042  # next free key of the project's 84_217_xxx series
CLAVE_ACTIVA = "odoo.productos_sync"
ACTIVA = "activa"

CATEGORIA_SERVICIOS = 67
CATEGORIAS_NO_VENTA = (1, 72)
# ARCA VAT codes with a rate above zero: 10.5, 21, 27, 5 and 2.5 %.
CODIGOS_IVA = ["4", "5", "6", "8", "9"]

SIN_NOMBRE = "sin_nombre"
SIN_IVA = "sin_iva"
VARIOS_IVA = "varios_iva"
IVA_CERO = "iva_cero"
IVA_NO_ESTA_EN_ODOO = "iva_no_esta_en_odoo"
NUMERO_PERDIDO = "numero_perdido_en_odoo"
NO_SE_VENDE = "no_se_vende"


class OtraCorridaEnCurso(RuntimeError):
    """Another run holds the lock."""


class CambioSospechoso(RuntimeError):
    """Too many products changed at once; nothing was sent. `aceptar_cambios` goes on anyway."""


class Interrumpida(RuntimeError):
    """Odoo stopped answering, or refused the operator: what was done is saved, the next run goes on."""

    def __init__(self, resumen: "Resumen", causa: OdooError) -> None:
        self.resumen = resumen
        super().__init__(_descripcion_error(causa))


@dataclass(frozen=True)
class Producto:
    """One product as Pricing knows it. `ean` is None unless it is a real GTIN."""

    item_id: int
    codigo: Optional[str]
    nombre: Optional[str]
    ean: Optional[str]
    marca: Optional[str]
    categoria_id: Optional[int]
    subcategoria_id: Optional[int]
    ivas: tuple[Decimal, ...]
    servicio: bool
    combo: bool
    con_serie: bool
    activo: bool
    vendible: bool
    fuera_de_venta: bool  # its GBP category is not for sale


@dataclass(frozen=True)
class Categoria:
    clave: str  # C<id> for a category, S<id> for a subcategory
    nombre: str
    padre: Optional[str] = None


@dataclass(frozen=True)
class EnOdoo:
    product_id: int
    template_id: int
    activo: bool
    barcode: Optional[str] = None
    codigo: Optional[str] = None


@dataclass(frozen=True)
class Tarea:
    item_id: int
    valores: dict[str, Any]
    hash: str
    odoo: Optional[EnOdoo]  # None: to be created


@dataclass
class Resumen:
    productos: int = 0
    a_crear: int = 0
    a_actualizar: int = 0
    sin_cambios: int = 0
    a_archivar: int = 0  # observed products whose disabling is sent anyway
    perdidos: int = 0  # linked here, and their number is no longer in Odoo
    a_reenlazar: int = 0  # of those, still there without it: they get it back
    no_corresponde: int = 0
    creados: int = 0
    actualizados: int = 0
    fallidos: int = 0
    pendientes: int = 0  # planned and not tried (limit, or out of time)
    categorias_nuevas: int = 0
    observados: dict[int, str] = field(default_factory=dict)
    ean_repetidos: dict[str, list[int]] = field(default_factory=dict)
    errores: dict[int, str] = field(default_factory=dict)

    def contadores(self) -> dict[str, Any]:
        """Counts only, for the job's detail and the log."""
        numeros = {clave: valor for clave, valor in vars(self).items() if isinstance(valor, int)}
        return {
            **numeros,
            "observados": dict(Counter(self.observados.values())),
            "ean_repetidos": len(self.ean_repetidos),
        }


# --- Pricing side --------------------------------------------------------------------------------------------------

_FUENTE_SQL = text("""
    SELECT t.item_id, t.item_code, t.item_desc, t.cat_id AS cat_gbp, t.item_expser,
           t.raw ->> 'item_disabled' AS deshabilitado,
           COALESCE(t.raw ->> 'item_not4Sale', t.raw ->> 'item_not4sale') AS no_vender,
           p.nombre, p.ean,
           COALESCE(p.categoria_id, t.cat_id) AS categoria_id,
           COALESCE(p.subcategoria_id, t.subcat_id) AS subcategoria_id,
           COALESCE(m.nombre, b.brand_desc) AS marca,
           ARRAY(SELECT DISTINCT n.tax_percentage FROM tb_item_taxes i
                 JOIN tb_tax_name n ON n.comp_id = i.comp_id AND n.tax_id = i.tax_id
                 WHERE i.comp_id = t.comp_id AND i.item_id = t.item_id AND n.tax_percentage IS NOT NULL
                 ORDER BY 1) AS ivas,
           EXISTS (SELECT 1 FROM combo_componentes c WHERE c.combo_item_id = t.item_id AND c.cantidad > 0) AS combo
    FROM tb_item t
    LEFT JOIN productos_propios p ON p.item_id = t.item_id
    LEFT JOIN producto_marcas m ON m.id = COALESCE(p.marca_id, t.brand_id)
    LEFT JOIN tb_brand b ON b.comp_id = t.comp_id AND b.brand_id = COALESCE(p.marca_id, t.brand_id)
    WHERE t.comp_id = :comp_id AND t.item_id > 0
    ORDER BY t.item_id
""")

_CATEGORIAS_SQL = text("""
    SELECT c.id, COALESCE(c.nombre, (SELECT MIN(g.cat_desc) FROM tb_category g WHERE g.cat_id = c.id)) AS nombre
    FROM producto_categorias c
""")

_SUBCATEGORIAS_SQL = text("""
    SELECT s.id, s.categoria_id,
           COALESCE(s.nombre, (SELECT MIN(g.subcat_desc) FROM tb_subcategory g WHERE g.subcat_id = s.id)) AS nombre
    FROM producto_subcategorias s
""")


def es_gtin(codigo: Optional[str]) -> bool:
    """True for an EAN-8, UPC-A, EAN-13 or GTIN-14 with a valid check digit."""
    if not codigo or not (codigo.isascii() and codigo.isdigit()) or len(codigo) not in (8, 12, 13, 14):
        return False
    if not int(codigo):
        return False
    suma = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(codigo[:-1])))
    return (10 - suma % 10) % 10 == int(codigo[-1])


def _limpio(valor: Optional[str]) -> Optional[str]:
    return (decode_html_entities(valor) or "").strip() or None


def _producto(fila: Any) -> Producto:
    codigo = _limpio((fila["item_code"] or "").replace('"', ""))
    ean = _limpio(fila["ean"]) or codigo
    servicio = fila["cat_gbp"] == CATEGORIA_SERVICIOS
    fuera = fila["cat_gbp"] in CATEGORIAS_NO_VENTA
    return Producto(
        item_id=int(fila["item_id"]),
        codigo=codigo,
        # Upper case as the rest of Pricing shows GBP's names (`erp_sync`); an own name is kept as typed.
        nombre=_limpio(fila["nombre"]) or _limpio((fila["item_desc"] or "").upper()),
        ean=ean if es_gtin(ean) else None,
        marca=_limpio(fila["marca"]),
        categoria_id=fila["categoria_id"],
        subcategoria_id=fila["subcategoria_id"],
        ivas=tuple(Decimal(str(iva)).normalize() for iva in fila["ivas"]),
        servicio=servicio,
        combo=bool(fila["combo"]),
        # An empty flag needs a serial, as in Prearmado. A combo's serials are its components'.
        con_serie=fila["item_expser"] is not False and not servicio and not fila["combo"],
        activo=not _parse_gbp_bool(fila["deshabilitado"]) and not fuera,
        vendible=not _parse_gbp_bool(fila["no_vender"]),
        fuera_de_venta=fuera,
    )


def leer_productos(db: Session) -> list[Producto]:
    """Every product of the company. Raises `CombosNoSincronizados` when combos cannot be told from plain items."""
    exigir_combos_disponibles(db)
    reales = [_producto(fila) for fila in db.execute(_FUENTE_SQL, {"comp_id": DEFAULT_COMP_ID}).mappings()]
    return reales + _de_prueba(db) if goes_to_odoo(db) else reales


def _de_prueba(db: Session) -> list[Producto]:
    con_partes = {item_id for (item_id,) in db.query(TrialProductPart.item_id)}
    return [
        Producto(
            item_id=p.item_id,
            codigo=p.code,
            nombre=p.name,
            ean=p.ean if es_gtin(p.ean) else None,
            marca=None,
            categoria_id=None,
            subcategoria_id=None,
            ivas=(Decimal(p.vat).normalize(),),
            servicio=p.units is None and p.item_id not in con_partes,
            combo=p.item_id in con_partes,
            con_serie=p.needs_serial,
            activo=p.active,
            vendible=True,
            fuera_de_venta=False,
        )
        for p in db.query(TrialProduct).order_by(TrialProduct.item_id)
    ]


def leer_categorias(db: Session) -> dict[str, Categoria]:
    categorias = {
        f"C{fila.id}": Categoria(f"C{fila.id}", _limpio(fila.nombre) or f"Categoría {fila.id}")
        for fila in db.execute(_CATEGORIAS_SQL)
    }
    for fila in db.execute(_SUBCATEGORIAS_SQL):
        nombre = _limpio(fila.nombre) or f"Subcategoría {fila.id}"
        categorias[f"S{fila.id}"] = Categoria(f"S{fila.id}", nombre, f"C{fila.categoria_id}")
    return categorias


def clave_categoria(producto: Producto, categorias: dict[str, Categoria]) -> Optional[str]:
    """The subcategory when it belongs to the product's category, else the category, else None (Odoo's default)."""
    categoria, subcategoria = f"C{producto.categoria_id}", f"S{producto.subcategoria_id}"
    if subcategoria in categorias and categorias[subcategoria].padre == categoria:
        return subcategoria
    return categoria if categoria in categorias else None


def observacion(producto: Producto) -> Optional[str]:
    """Why the product cannot be sent, or None."""
    if not producto.nombre:
        return SIN_NOMBRE
    if not producto.ivas:
        return SIN_IVA
    if len(producto.ivas) > 1:
        return VARIOS_IVA
    return IVA_CERO if producto.ivas[0] <= 0 else None


def repartir_ean(productos: Iterable[Producto]) -> tuple[dict[int, str], dict[str, list[int]]]:
    """`{item_id: barcode}` with no repeated barcode, and the repeated ones with every product that has them."""
    por_ean: dict[str, list[Producto]] = defaultdict(list)
    for producto in productos:
        if producto.ean:
            por_ean[producto.ean].append(producto)
    asignados: dict[int, str] = {}
    repetidos: dict[str, list[int]] = {}
    for ean, duenios in por_ean.items():
        if len(duenios) > 1:
            repetidos[ean] = [p.item_id for p in duenios]
            duenios = [p for p in duenios if p.activo]
        if len(duenios) == 1:
            asignados[duenios[0].item_id] = ean
    return asignados, repetidos


# --- Odoo side -----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Catalogo:
    """What Odoo has at the start of the run."""

    productos: dict[int, EnOdoo]
    impuestos: dict[tuple[str, Decimal], int]
    categorias: dict[str, dict[str, Any]]
    marcas: Optional[dict[str, int]]  # by name; None without `product_brand`
    con_stock: bool

    def impuestos_de(self, producto: Producto) -> tuple[Optional[int], Optional[int]]:
        """The sale and purchase taxes of its only VAT rate."""
        iva = producto.ivas[0]
        return self.impuestos.get(("sale", iva)), self.impuestos.get(("purchase", iva))


class _Odoo:
    """The operator's calls. Resolving them raises `OdooNoConfigurado` when Odoo or the operator is not set."""

    def __init__(self) -> None:
        self._identidad = identidad_sistema()
        self._rpc = cliente()

    def llamar(self, modelo: str, metodo: str, *args: Any, **kwargs: Any) -> Any:
        return self._rpc.execute_kw(self._identidad, modelo, metodo, args, kwargs)

    def catalogo(self) -> Catalogo:
        campos = self.llamar(PRODUCTO, "fields_get", [], attributes=["type"])
        if "pricing_item_id" not in campos:
            raise OdooNoConfigurado("pricing_bridge_links 18.0.1.4.0 is not installed in Odoo")
        productos = {
            int(fila["pricing_item_id"]): _en_odoo(fila) for fila in self._productos([("pricing_item_id", ">", 0)])
        }
        categorias = {
            fila["pricing_clave"]: fila
            for fila in self.llamar(
                CATEGORIA,
                "search_read",
                [("pricing_clave", "!=", False)],
                fields=["pricing_clave", "name", "parent_id"],
            )
        }
        marcas = None
        if "product_brand_id" in campos:
            # Lowest id first in the end: a name repeated by hand in Odoo always gives the same brand.
            filas = self.llamar(MARCA, "search_read", [], fields=["name"], order="id desc")
            marcas = {fila["name"]: int(fila["id"]) for fila in filas}
        con_stock = "tracking" in campos and "is_storable" in campos
        return Catalogo(productos, self._impuestos(), categorias, marcas, con_stock)

    def _productos(self, dominio: list[tuple[str, str, Any]]) -> list[dict[str, Any]]:
        campos = ["pricing_item_id", "product_tmpl_id", "active", "barcode", "default_code"]
        return self.llamar(PRODUCTO, "search_read", dominio, fields=campos, context=CON_ARCHIVADOS)

    def sin_numero(self, product_ids: Sequence[int]) -> dict[int, EnOdoo]:
        """Of these Odoo ids, the products that are there without a Pricing number."""
        if not product_ids:
            return {}
        filas = self._productos([("id", "in", list(product_ids)), ("pricing_item_id", "in", [False, 0])])
        return {int(fila["id"]): _en_odoo(fila) for fila in filas}

    def devolver_numero(self, item_id: int, odoo: EnOdoo) -> None:
        self.llamar(PRODUCTO, "write", [odoo.product_id], {"pricing_item_id": item_id}, context=SIN_MAILS)

    def _impuestos(self) -> dict[tuple[str, Decimal], int]:
        filas = self.llamar(
            IMPUESTO,
            "search_read",
            [
                ("type_tax_use", "in", ["sale", "purchase"]),
                ("amount_type", "=", "percent"),
                ("tax_group_id.l10n_ar_vat_afip_code", "in", CODIGOS_IVA),
            ],
            fields=["type_tax_use", "amount"],
        )
        impuestos: dict[tuple[str, Decimal], int] = {}
        for fila in filas:
            clave = (fila["type_tax_use"], Decimal(str(fila["amount"])).normalize())
            if clave in impuestos:
                raise OdooNoConfigurado(f"Odoo has two {clave[0]} VAT taxes of {clave[1]:f} %: archive one")
            impuestos[clave] = int(fila["id"])
        return impuestos

    def asegurar_categorias(self, necesarias: Sequence[Categoria], existentes: dict[str, dict[str, Any]]) -> None:
        """Create or correct the categories, parents first; `existentes` ends with all of them."""
        for categoria in sorted(necesarias, key=lambda c: c.padre is not None):
            padre = existentes[categoria.padre]["id"] if categoria.padre else False
            valores = {"name": categoria.nombre, "parent_id": padre}
            actual = existentes.get(categoria.clave)
            if actual is None:
                creada = self.llamar(
                    CATEGORIA, "create", [{**valores, "pricing_clave": categoria.clave}], context=SIN_MAILS
                )
                existentes[categoria.clave] = {"id": int(creada[0]), "name": categoria.nombre, "parent_id": [padre]}
            elif actual["name"] != categoria.nombre or (actual["parent_id"] or [False])[0] != padre:
                self.llamar(CATEGORIA, "write", [actual["id"]], valores, context=SIN_MAILS)
                actual.update(name=categoria.nombre, parent_id=[padre] if padre else False)

    def asegurar_marcas(self, nombres: Sequence[str], existentes: dict[str, int]) -> None:
        """Create the brands Odoo does not have; `existentes` ends with all of them."""
        faltan = [nombre for nombre in nombres if nombre not in existentes]
        if faltan:
            ids = self.llamar(MARCA, "create", [{"name": nombre} for nombre in faltan])
            existentes.update(zip(faltan, map(int, ids), strict=True))

    def crear(self, tareas: Sequence[Tarea]) -> list[int]:
        # Odoo's own default list price is 1.00: a product nobody priced must not sell for a peso.
        nuevos = [
            {**_sin_active(t.valores), "pricing_item_id": t.item_id, "list_price": 0.0} for t in tareas
        ]  # archived in `terminar`: a new template is always active, whatever its variant says
        return [int(i) for i in self.llamar(PRODUCTO, "create", nuevos, context=SIN_MAILS)]

    def terminar(self, tareas: Sequence[Tarea], ids: Sequence[int]) -> list[EnOdoo]:
        """The template of each product just created, archiving the disabled ones."""
        plantillas = {
            int(fila["id"]): int(fila["product_tmpl_id"][0])
            for fila in self.llamar(PRODUCTO, "read", list(ids), fields=["product_tmpl_id"])
        }
        archivar = [plantillas[i] for t, i in zip(tareas, ids, strict=True) if not t.valores["active"]]
        if archivar:
            self.archivar(archivar)
        return [EnOdoo(i, plantillas[i], bool(t.valores["active"])) for t, i in zip(tareas, ids, strict=True)]

    def archivar(self, template_ids: Sequence[int]) -> None:
        self.llamar(PLANTILLA, "write", list(template_ids), {"active": False}, context=SIN_MAILS)

    def liberar_barcodes(self, tareas: Sequence[Tarea], elegidas: Sequence[Tarea]) -> None:
        """Clear each barcode `elegidas` need that another product is about to give up: Odoo refuses a barcode another
        product still has, and two products may be swapping theirs."""
        pedidos = {t.valores["barcode"]: t.item_id for t in elegidas if t.valores["barcode"]}
        ceden = [
            t.odoo.product_id
            for t in tareas
            if t.odoo and t.odoo.barcode != t.valores["barcode"] and pedidos.get(t.odoo.barcode, t.item_id) != t.item_id
        ]
        if ceden:
            self.llamar(PRODUCTO, "write", ceden, {"barcode": False}, context=SIN_MAILS)

    def actualizar(self, tarea: Tarea) -> EnOdoo:
        actual = tarea.odoo
        assert actual is not None
        self.llamar(PRODUCTO, "write", [actual.product_id], _sin_active(tarea.valores), context=SIN_MAILS)
        activo = bool(tarea.valores["active"])
        if activo != actual.activo:
            # On the template: it carries its variant both ways, the variant alone would leave an empty template.
            self.llamar(PLANTILLA, "write", [actual.template_id], {"active": activo}, context=SIN_MAILS)
        return EnOdoo(actual.product_id, actual.template_id, activo)


def _en_odoo(fila: dict[str, Any]) -> EnOdoo:
    return EnOdoo(
        product_id=int(fila["id"]),
        template_id=int(fila["product_tmpl_id"][0]),
        activo=bool(fila["active"]),
        barcode=fila["barcode"] or None,
        codigo=fila["default_code"] or None,
    )


def _sin_active(valores: dict[str, Any]) -> dict[str, Any]:
    return {campo: valor for campo, valor in valores.items() if campo != "active"}


def valores(
    producto: Producto,
    barcode: Optional[str],
    impuestos: tuple[int, int],
    categ_id: Optional[int],
    catalogo: Catalogo,
) -> dict[str, Any]:
    """The Odoo fields Pricing keeps up to date."""
    campos: dict[str, Any] = {
        "name": producto.nombre,
        "default_code": producto.codigo or False,
        "barcode": barcode or False,
        "type": "service" if producto.servicio else "consu",
        "sale_ok": producto.vendible,
        "taxes_id": [[6, 0, [impuestos[0]]]],
        "supplier_taxes_id": [[6, 0, [impuestos[1]]]],
        "active": producto.activo,
    }
    if categ_id is not None:
        campos["categ_id"] = categ_id
    if catalogo.marcas is not None:
        # A dry run does not create the missing brands: 0 stands for them.
        campos["product_brand_id"] = catalogo.marcas.get(producto.marca, 0) if producto.marca else False
    if catalogo.con_stock:
        campos["is_storable"] = not producto.servicio and not producto.combo
        campos["tracking"] = "serial" if producto.con_serie else "none"
    return campos


def _hash(campos: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(campos, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


# --- The run -------------------------------------------------------------------------------------------------------


@contextmanager
def _bloqueo() -> Iterator[None]:
    """One run at a time. The lock's session waits through the Odoo calls, so the pool's idle-in-transaction kill is off
    for that transaction only (as in the birthdays handler). SQLite unit tests have no other process to exclude."""
    with get_background_db() as db:
        if db.get_bind().dialect.name != "postgresql":
            yield
            return
        db.execute(text("SET LOCAL idle_in_transaction_session_timeout = 0"))
        if not db.execute(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": RUN_LOCK_KEY}).scalar():
            raise OtraCorridaEnCurso("another odoo.productos run is in progress")
        yield


def activa(db: Session) -> bool:
    """True once a full load finished: until then the worker sends nothing."""
    fila = db.get(Configuracion, CLAVE_ACTIVA)
    return fila is not None and fila.valor == ACTIVA


def _activar() -> None:
    with get_background_db() as db:
        db.merge(
            Configuracion(
                clave=CLAVE_ACTIVA,
                valor=ACTIVA,
                descripcion="El worker mantiene los productos de Odoo. Lo enciende la primera carga completa.",
                tipo="string",
            )
        )


def _planificar(
    productos: Sequence[Producto],
    categorias: dict[str, Categoria],
    catalogo: Catalogo,
    enviados: dict[int, tuple[str, Optional[str], Optional[int], Optional[int]]],
    resumen: Resumen,
) -> list[Tarea]:
    """What has to be sent, updates first."""
    barcodes, resumen.ean_repetidos = repartir_ean(productos)
    tareas: list[Tarea] = []
    for producto in productos:
        if producto.item_id in resumen.observados:
            continue
        venta, compra = catalogo.impuestos_de(producto)
        assert venta is not None and compra is not None  # else it is observed
        clave = clave_categoria(producto, categorias)
        # A dry run does not create the missing categories: 0 stands for them.
        categ_id = int(catalogo.categorias.get(clave, {}).get("id", 0)) if clave else None
        campos = valores(producto, barcodes.get(producto.item_id), (venta, compra), categ_id, catalogo)
        huella, odoo = _hash(campos), catalogo.productos.get(producto.item_id)
        if odoo and enviados.get(producto.item_id) == (SINCRONIZADO, huella, odoo.product_id, odoo.template_id):
            resumen.sin_cambios += 1
            continue
        tareas.append(Tarea(producto.item_id, campos, huella, odoo))
    resumen.a_crear = sum(1 for t in tareas if t.odoo is None)
    resumen.a_actualizar = len(tareas) - resumen.a_crear
    return sorted(tareas, key=lambda t: (t.odoo is None, t.item_id))


def _exigir_cambio_normal(
    enviados: dict[int, tuple[str, Optional[str], Optional[int], Optional[int]]], resumen: Resumen
) -> None:
    """Raise `CambioSospechoso` when too many linked products vanished from Odoo, or stopped being sendable."""
    vinculados = sum(1 for _, _, product_id, _ in enviados.values() if product_id is not None)
    maximo = max(SALTO_MINIMO, vinculados * SALTO_PORCENTAJE // 100)
    nuevos = sum(1 for item_id in resumen.observados if enviados.get(item_id, ("",))[0] == SINCRONIZADO)
    if resumen.perdidos > maximo:
        raise CambioSospechoso(f"{resumen.perdidos} linked products are no longer in Odoo, or lost their number")
    if nuevos > maximo:
        raise CambioSospechoso(f"{nuevos} synchronized products can no longer be sent (VAT or name)")


def _fila(db: Session, item_id: int) -> OdooProducto:
    fila = db.get(OdooProducto, item_id)
    if fila is None:
        fila = OdooProducto(
            pricing_item_id=item_id, gbp_item_id=None if is_trial(item_id) else item_id, estado=PENDIENTE, intentos=0
        )
        db.add(fila)
    return fila


def _soltar_perdidos(catalogo: Catalogo, observados: dict[int, str]) -> None:
    """Forget the Odoo ids Odoo no longer confirms (a restored backup may give the same id to another product)."""
    with get_background_db() as db:
        for fila in db.query(OdooProducto).filter(OdooProducto.odoo_product_id.isnot(None)):
            if observados.get(fila.pricing_item_id) == NUMERO_PERDIDO:
                continue  # its id is all that tells it apart from a product to create
            odoo = catalogo.productos.get(fila.pricing_item_id)
            if odoo is None or (odoo.product_id, odoo.template_id) != (fila.odoo_product_id, fila.odoo_template_id):
                fila.odoo_product_id = fila.odoo_template_id = fila.hash_enviado = None
                fila.estado = PENDIENTE


def _guardar_observados(observados: dict[int, str]) -> None:
    with get_background_db() as db:
        for item_id, motivo in observados.items():
            fila = _fila(db, item_id)
            fila.estado, fila.ultimo_error = OBSERVADO, motivo


def _guardar(hechos: Sequence[tuple[Tarea, EnOdoo]], fallos: Sequence[tuple[Tarea, OdooError]]) -> None:
    ahora = datetime.now(timezone.utc)
    with get_background_db() as db:
        for tarea, odoo in hechos:
            fila = _fila(db, tarea.item_id)
            fila.odoo_product_id, fila.odoo_template_id = odoo.product_id, odoo.template_id
            fila.hash_enviado, fila.estado = tarea.hash, SINCRONIZADO
            fila.intentos, fila.ultimo_error = 0, None
            fila.ultimo_intento_el = fila.sincronizado_el = ahora
        for tarea, exc in fallos:
            fila = _fila(db, tarea.item_id)
            fila.estado, fila.ultimo_error = PENDIENTE, _descripcion_error(exc)
            fila.intentos, fila.ultimo_intento_el = int(fila.intentos or 0) + 1, ahora


# Not one product's fault: going on would only repeat it for each of the others.
_GENERALES = (OdooNoResponde, OdooCredencialesInvalidas, OdooPermiso)


def _enviar(
    odoo: _Odoo,
    tareas: Sequence[Tarea],
    hechos: list[tuple[Tarea, EnOdoo]],
    fallos: list[tuple[Tarea, OdooError]],
    seguir: Callable[[], bool],
) -> None:
    """Send one batch, all creates or all updates, filling `hechos` and `fallos`. Raises only a `_GENERALES` error."""
    if tareas[0].odoo is not None:
        for tarea in tareas:
            if not seguir():
                return
            try:
                hechos.append((tarea, odoo.actualizar(tarea)))
            except _GENERALES:
                raise
            except OdooError as exc:
                fallos.append((tarea, exc))
        return
    try:
        ids = odoo.crear(tareas)
    except _GENERALES:
        raise
    except OdooError as exc:
        if len(tareas) == 1:
            fallos.append((tareas[0], exc))
            return
        for tarea in tareas:
            if not seguir():
                return
            _enviar(odoo, [tarea], hechos, fallos, seguir)
        return
    try:
        hechos.extend(zip(tareas, odoo.terminar(tareas, ids), strict=True))
    except _GENERALES:
        raise
    except OdooError as exc:  # already created: the next run finds and finishes them
        fallos.extend((tarea, exc) for tarea in tareas)


def _lotes(tareas: Sequence[Tarea]) -> Iterator[Sequence[Tarea]]:
    for grupo in ([t for t in tareas if t.odoo is not None], [t for t in tareas if t.odoo is None]):
        for inicio in range(0, len(grupo), LOTE):
            yield grupo[inicio : inicio + LOTE]


def ejecutar(
    *,
    aplicar: bool = False,
    limite: Optional[int] = None,
    solo_datos: bool = False,
    aceptar_cambios: bool = False,
    solo: Optional[Collection[int]] = None,
    seguir: Callable[[], bool] = lambda: True,
) -> Resumen:
    """One run. Without `aplicar` nothing is written, in Odoo or here; `solo_datos` does not call Odoo at all.

    `solo`: only these products are sent or written, here and in Odoo, though all are compared (a barcode is given among
    all of them). `limite` caps the products sent; `seguir` is asked before each batch and each update. A full run (all
    of them, no limit, nothing left, nothing failed) turns the worker on. Raises `OdooNoConfigurado`,
    `OtraCorridaEnCurso`, `CombosNoSincronizados`, `CambioSospechoso` (unless `aceptar_cambios`), an `OdooError` before
    the batches, or `Interrumpida` while sending them.
    """
    if aplicar and solo_datos:
        raise ValueError("solo_datos never writes")
    if limite is not None and limite <= 0:
        raise ValueError("limite must be positive")
    with _bloqueo():
        odoo = None if solo_datos else _Odoo()
        catalogo = odoo.catalogo() if odoo else None
        with get_background_db() as db:
            leidos = leer_productos(db)
            categorias = leer_categorias(db)
            filas = db.query(OdooProducto).all()
            enviados = {
                f.pricing_item_id: (f.estado, f.hash_enviado, f.odoo_product_id, f.odoo_template_id) for f in filas
            }
        en_odoo = catalogo.productos if catalogo else {}
        perdidos = {i: ids for i, (_, _, ids, _) in enviados.items() if ids is not None and i not in en_odoo}
        sin_numero = odoo.sin_numero(list(perdidos.values())) if odoo else {}
        reenlazar: dict[int, EnOdoo] = {}
        ajenos: set[int] = set()
        for p in leidos:
            hallado = sin_numero.get(perdidos.get(p.item_id, 0))
            if hallado is None:
                continue
            if hallado.codigo == p.codigo and hallado.template_id == enviados[p.item_id][3]:
                reenlazar[p.item_id] = en_odoo[p.item_id] = hallado
            else:
                ajenos.add(p.item_id)
        productos = [p for p in leidos if not p.fuera_de_venta or p.item_id in en_odoo]
        resumen = Resumen(productos=len(productos), no_corresponde=len(leidos) - len(productos))
        resumen.observados = {p.item_id: motivo for p in productos if (motivo := observacion(p))}
        if odoo is None or catalogo is None:
            _, resumen.ean_repetidos = repartir_ean(productos)
            return resumen

        resumen.observados.update((i, NUMERO_PERDIDO) for i in ajenos)
        if solo is not None:
            conocidos = {p.item_id for p in productos}
            resumen.observados.update((i, NO_SE_VENDE) for i in solo if i not in conocidos)
        for p in productos:
            if p.item_id not in resumen.observados and None in catalogo.impuestos_de(p):
                resumen.observados[p.item_id] = IVA_NO_ESTA_EN_ODOO
        resumen.perdidos, resumen.a_reenlazar = len(perdidos), len(reenlazar)
        if aplicar and solo is None and not aceptar_cambios:  # with `solo` nothing is written of the others
            _exigir_cambio_normal(enviados, resumen)  # before the first write, categories and brands included

        alcance = productos if solo is None else [p for p in productos if p.item_id in solo]
        claves = {clave_categoria(p, categorias) for p in alcance if p.item_id not in resumen.observados} - {None}
        claves |= {categorias[c].padre for c in claves if categorias[c].padre}
        resumen.categorias_nuevas = len(claves - set(catalogo.categorias))
        if aplicar:
            for item_id, hallado in reenlazar.items():
                if solo is None or item_id in solo:
                    odoo.devolver_numero(item_id, hallado)
            odoo.asegurar_categorias([categorias[c] for c in sorted(claves)], catalogo.categorias)
            if catalogo.marcas is not None:
                marcas = {p.marca for p in alcance if p.marca and p.item_id not in resumen.observados}
                odoo.asegurar_marcas(sorted(marcas), catalogo.marcas)
        tareas = _planificar(productos, categorias, catalogo, enviados, resumen)
        # Disabling needs no VAT: an observed product must not stay for sale in Odoo.
        archivar = [
            en_odoo[p.item_id].template_id
            for p in alcance
            if p.item_id in resumen.observados and not p.activo and p.item_id in en_odoo and en_odoo[p.item_id].activo
        ]
        resumen.a_archivar = len(archivar)
        if not aplicar:
            return resumen

        if solo is None:
            _soltar_perdidos(catalogo, resumen.observados)
            _guardar_observados(resumen.observados)
            mias = tareas
        else:
            _guardar_observados({i: motivo for i, motivo in resumen.observados.items() if i in solo})
            mias = [t for t in tareas if t.item_id in solo]
        elegidas = mias if limite is None else mias[:limite]
        if archivar:
            odoo.archivar(archivar)
        odoo.liberar_barcodes(tareas, elegidas)
        intentadas = 0
        for lote in _lotes(elegidas):
            if not seguir():
                break
            hechos: list[tuple[Tarea, EnOdoo]] = []
            fallos: list[tuple[Tarea, OdooError]] = []
            general: Optional[OdooError] = None
            try:
                _enviar(odoo, lote, hechos, fallos, seguir)
            except _GENERALES as exc:
                general = exc
            _guardar(hechos, fallos)
            intentadas += len(hechos) + len(fallos)
            if lote[0].odoo is None:
                resumen.creados += len(hechos)
            else:
                resumen.actualizados += len(hechos)
            resumen.fallidos += len(fallos)
            resumen.errores.update((t.item_id, _descripcion_error(exc)) for t, exc in fallos)
            resumen.pendientes = len(mias) - intentadas
            if general is not None:
                raise Interrumpida(resumen, general)
        resumen.pendientes = len(mias) - intentadas
        if solo is None and limite is None and not resumen.pendientes and not resumen.fallidos:
            _activar()
        logger.info("odoo.productos: %s", resumen.contadores())
        return resumen


# --- One by one, when it is chosen in a sale (`on_choice`) ----------------------------------------------------------


def _ahora() -> datetime:
    return datetime.now(timezone.utc)


def pasar_pendientes(seguir: Callable[[], bool] = lambda: True) -> dict[str, int]:
    """Send the products that wait for Odoo and are due, in one run for all of them, with the full load on or off. One
    that did not go, for any reason, is tried again after its backoff. Returns the counts, empty when nobody waits."""
    ahora = _ahora()
    with get_background_db() as db:
        filas = db.query(OdooProducto.pricing_item_id, OdooProducto.intentos, OdooProducto.ultimo_intento_el).filter(
            OdooProducto.odoo_product_id.is_(None)
        )
        # A failure `ejecutar` counts by itself is counted once.
        previos = {
            f.pricing_item_id: int(f.intentos)
            for f in filas
            if f.ultimo_intento_el is None or f.ultimo_intento_el + backoff(f.intentos) <= ahora
        }
        if not goes_to_odoo(db):  # they wait untouched for their switch
            previos = {i: intentos for i, intentos in previos.items() if not is_trial(i)}
    solo = previos.keys()
    if not solo:
        return {}
    error: Optional[str] = None
    try:
        ejecutar(aplicar=True, solo=solo, seguir=seguir)
    except OtraCorridaEnCurso:
        return {"products_waiting": len(solo)}
    except Interrumpida as exc:
        error = str(exc)
    except (OdooError, OdooNoConfigurado, CombosNoSincronizados) as exc:
        error = _descripcion_error(exc)
    except Exception as exc:
        # Whatever it is, it is written down and waits its turn: it would come back every 5 seconds.
        logger.exception("odoo.on_choice: products")
        error = type(exc).__name__
    if error:
        logger.warning("odoo.on_choice: products: %s", error)
    fallidos = 0
    with get_background_db() as db:
        for fila in db.query(OdooProducto).filter(
            OdooProducto.pricing_item_id.in_(solo), OdooProducto.odoo_product_id.is_(None)
        ):
            if error:
                fila.estado, fila.ultimo_error = PENDIENTE, error
            elif fila.ultimo_error is None:
                continue  # out of time before its turn
            fallidos += 1
            fila.intentos, fila.ultimo_intento_el = previos[fila.pricing_item_id] + 1, ahora
    return {"products": len(solo) - fallidos, "products_failed": fallidos}
