"""Read, pre-load and edit the specs of notebooks and PCs (abm-specs-productos S3, S4, S6).

The products are the ERP items of category 46 (notebooks, minus the FUNDAS and BASE REFRIGERANTE subcategories) and
47 (PCs), read from `tb_item`. Their specs live in `producto_specs`, one typed column per field.

Pre-load, per field, the first source that says it wins (owner, 29/12; `precedencia`):
  1. what a person loaded, an empty value too;
  2. in a variant, what its own code names (`codigo`) and its base's screen (`base`), never the screen of its own ads;
  3. `ml`: the attributes of the product's winning linked ML publication (`normalize.ganador`: most fields read, then
     most recently updated on ML, then lowest MLA id), without what the title decides or another ad contradicts;
  4. what the row already took from ML, without what the title decides;
  5. `erp_name`: the ERP product name;
  6. `combo` (PCs): the combo components whose category is a PC part (48-55);
  7. anything else the row already has: a pre-load never empties a value because its source stopped saying it;
  8. the winning ad again, for a field its ads contradict each other on and nothing above says.
The title decides, against the ads, the RAM and disk size, the system, and any other field the ads contradict each other
on; every field against an ad that is closed or deleted, unless a live one says the same (owner, 28/12). Where the ads
agree, the rest is theirs.
A GBP title that says FDOS / FreeDOS is FreeDOS, over the rest of the sources (owner, 28/12).
A 15" screen with a 16:9 resolution is stored as 15.6 (`normalize.pulgadas_reales`).
A notebook variant then follows its base (`herencia`): pre-loading or editing a base also updates its variants, in the
same transaction. Rows with `hereda` false (older than the rule) stay out of it.
A field whose origin is `manual` or `no_aplica` is never touched, value or emptiness. Running it twice with the same
data writes nothing the second time. Categorical values go through the field's normalized list
(`producto_spec_valores`): an existing value with the same identity (case and spacing folded) is reused as it is
spelled there; a new one is added.

Postgres only: rows are locked while a product is pre-loaded or edited, so a manual edit is never lost to a pre-load
that read the row before it. A family is always locked in `item_id` order, so an edit and a pre-load never deadlock.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Mapping, Optional, Sequence

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.producto_spec import MAX_VALOR_LENGTH, ProductoSpec, ProductoSpecValor
from app.services.producto_specs import normalize, precedencia
from app.services.producto_specs.familias import CAMPOS_DEL_CODIGO, CAMPOS_DEL_SISTEMA, Familias, Vinculo
from app.services.producto_specs.familias import cargar as cargar_familias
from app.services.producto_specs.herencia import heredar
from app.services.producto_specs.campos import (
    CATEGORIAS,
    CATEGORICO,
    NOMBRES,
    NOTEBOOK,
    ORIGEN_BASE,
    ORIGEN_CODIGO,
    ORIGEN_COMBO,
    ORIGEN_MANUAL,
    ORIGEN_ML,
    ORIGEN_NO_APLICA,
    ORIGENES_A_MANO,
    ORIGEN_NOMBRE_ERP,
    PANTALLA,
    PC,
    POR_NOMBRE,
    SUBCATEGORIAS_EXCLUIDAS,
    campos_de,
    clave,
    en_rango,
)

_SPECS = ProductoSpec.__table__
_VALORES = ProductoSpecValor.__table__
_PANTALLA = tuple(c.nombre for c in campos_de(NOTEBOOK) if c.grupo == PANTALLA)

_PRODUCTOS_SQL = """
    SELECT t.item_id, t.cat_id, COALESCE(p.descripcion, t.item_desc) AS descripcion, p.codigo, p.marca, p.stock
    FROM tb_item t
    LEFT JOIN productos_erp p ON p.item_id = t.item_id
    WHERE t.cat_id IN (46, 47)
      AND NOT (t.cat_id = 46 AND t.subcat_id IN :excluidas)
"""


@dataclass(frozen=True)
class Producto:
    item_id: int
    tipo: str
    descripcion: Optional[str]
    codigo: Optional[str]
    marca: Optional[str]
    stock: Optional[int]


class ProductoNoEncontrado(LookupError):
    """The item is not a notebook or a PC of the ERP."""


class ValorNoValido(ValueError):
    def __init__(self, campo: str, detalle: str) -> None:
        super().__init__(f"{campo}: {detalle}")
        self.campo = campo
        self.detalle = detalle


def productos(db: Session, item_ids: Optional[Iterable[int]] = None) -> list[Producto]:
    sql = _PRODUCTOS_SQL
    params: dict[str, Any] = {"excluidas": SUBCATEGORIAS_EXCLUIDAS}
    binds = [bindparam("excluidas", expanding=True)]
    if item_ids is not None:
        sql += " AND t.item_id IN :ids"
        params["ids"] = sorted(set(item_ids)) or [-1]
        binds.append(bindparam("ids", expanding=True))
    rows = db.execute(text(sql + " ORDER BY t.item_id").bindparams(*binds), params).all()
    seen: dict[int, Producto] = {}
    for row in rows:  # tb_item is keyed by (comp_id, item_id): keep one row per item
        seen.setdefault(
            row.item_id,
            Producto(row.item_id, CATEGORIAS[row.cat_id], row.descripcion, row.codigo, row.marca, row.stock),
        )
    return list(seen.values())


def producto(db: Session, item_id: int) -> Producto:
    found = productos(db, [item_id])
    if not found:
        raise ProductoNoEncontrado(item_id)
    return found[0]


# ---------------------------------------------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------------------------------------------


def _ml_candidatos(db: Session, prods: list[Producto]) -> dict[int, list[normalize.CandidatoMl]]:
    if not prods:
        return {}
    tipos = {p.item_id: p.tipo for p in prods}
    rows = db.execute(
        text(
            """
            SELECT DISTINCT ON (l.producto_item_id, m.item_id)
                   l.producto_item_id, m.item_id, m.ml_last_updated, m.raw -> 'attributes' AS attributes,
                   (COALESCE(m.status, '') = 'closed' OR m.gone_at IS NOT NULL
                    OR 'deleted' = ANY(COALESCE(m.sub_status, '{}'))) AS cerrada
            FROM ml_item_product_links l
            JOIN ml_items m ON m.item_id = l.item_id
            WHERE l.match_status = 'linked' AND l.producto_item_id IN :ids
            ORDER BY l.producto_item_id, m.item_id
            """
        ).bindparams(bindparam("ids", expanding=True)),
        {"ids": list(tipos)},
    ).all()
    out: dict[int, list[normalize.CandidatoMl]] = {}
    for row in rows:
        specs = normalize.ml_specs(row.attributes or [], tipos[row.producto_item_id])
        out.setdefault(row.producto_item_id, []).append(
            normalize.CandidatoMl(row.item_id, row.ml_last_updated, specs, row.cerrada)
        )
    return out


def _componentes(db: Session, prods: list[Producto]) -> dict[int, list[normalize.Componente]]:
    pcs = [p.item_id for p in prods if p.tipo == PC]
    if not pcs:
        return {}
    rows = db.execute(
        text(
            """
            SELECT DISTINCT c.combo_item_id, t.cat_id, COALESCE(p.descripcion, t.item_desc) AS descripcion, p.marca,
                   c.cantidad, c.componente_item_id
            FROM combo_componentes c
            JOIN tb_item t ON t.item_id = c.componente_item_id
            LEFT JOIN productos_erp p ON p.item_id = c.componente_item_id
            WHERE c.combo_item_id IN :ids AND t.cat_id IN :cats AND c.cantidad > 0
            """
        ).bindparams(bindparam("ids", expanding=True), bindparam("cats", expanding=True)),
        {"ids": pcs, "cats": list(normalize.CATEGORIAS_COMPONENTE)},
    ).all()
    out: dict[int, list[normalize.Componente]] = {}
    for row in rows:
        out.setdefault(row.combo_item_id, []).append(
            normalize.Componente(row.cat_id, row.descripcion, row.marca, Decimal(row.cantidad or 1))
        )
    return out


# ---------------------------------------------------------------------------------------------------------------
# Normalized lists
# ---------------------------------------------------------------------------------------------------------------


class Listas:
    """The normalized lists, loaded once; `resolver` maps a value to its list spelling, adding it when new (with
    `solo_lectura` a new value is used but not added)."""

    def __init__(self, db: Session, *, solo_lectura: bool = False) -> None:
        self._db = db
        self._solo_lectura = solo_lectura
        self._por_clave: dict[tuple[str, str], str] = {
            (row.campo, row.clave): row.valor
            for row in db.execute(text("SELECT campo, clave, valor FROM producto_spec_valores"))
        }

    def existente(self, campo: str, valor: str) -> Optional[str]:
        """The list spelling of `valor`, or None when the field's list does not have it."""
        return self._por_clave.get((campo, clave(valor)))

    def resolver(self, campo: str, valor: str, *, usuario_id: Optional[int] = None) -> str:
        key = clave(valor)
        existing = self._por_clave.get((campo, key))
        if existing is not None:
            return existing
        display = " ".join(valor.split())
        if self._solo_lectura:
            return display
        stored = self._db.execute(
            pg_insert(_VALORES)
            .values(campo=campo, clave=key, valor=display, created_by=usuario_id)
            .on_conflict_do_update(index_elements=["campo", "clave"], set_={"campo": _VALORES.c.campo})
            .returning(_VALORES.c.valor)
        ).scalar_one()
        self._por_clave[(campo, key)] = stored
        return stored


def valores(db: Session, campo: str) -> list[Any]:
    """The values a field can take: the normalized list for a categorical field, the stored numbers for a numeric
    one."""
    definicion = POR_NOMBRE[campo]
    if definicion.tipo == CATEGORICO:
        rows = db.execute(
            text("SELECT valor FROM producto_spec_valores WHERE campo = :c ORDER BY lower(valor)"), {"c": campo}
        )
        return [row.valor for row in rows]
    column = _SPECS.c[campo]
    rows = db.execute(
        text(f"SELECT DISTINCT {column.name} AS v FROM producto_specs WHERE {column.name} IS NOT NULL ORDER BY 1")
    )
    return [numero_json(row.v) for row in rows]


def agregar_valor(db: Session, campo: str, valor: str, usuario_id: int) -> str:
    definicion = POR_NOMBRE.get(campo)
    if definicion is None or definicion.tipo != CATEGORICO:
        raise ValorNoValido(campo, "solo los campos de lista aceptan valores nuevos")
    limpio = " ".join((valor or "").split())
    if not limpio:
        raise ValorNoValido(campo, "el valor está vacío")
    if len(limpio) > MAX_VALOR_LENGTH:
        raise ValorNoValido(campo, f"el valor supera {MAX_VALOR_LENGTH} caracteres")
    return Listas(db).resolver(campo, limpio, usuario_id=usuario_id)


def numero_json(value):
    """A stored number as JSON shows it: 15.6 stays a float, 16 (or 15.0 from a Numeric) an int."""
    if isinstance(value, Decimal):
        return float(value) if value != value.to_integral_value() else int(value)
    return value


# ---------------------------------------------------------------------------------------------------------------
# Pre-load
# ---------------------------------------------------------------------------------------------------------------


def _propios(
    prod: Producto,
    actual: Optional[dict],
    candidatos: list[normalize.CandidatoMl],
    componentes: list[normalize.Componente],
    vinculo: Optional[Vinculo],
    base: Mapping[str, Any],
    hereda: bool,
    listas: Listas,
) -> tuple[dict[str, Any], dict[str, str]]:
    """The product's own (values, origins), from its sources in the order this module's docstring gives. `base`: the
    values of the base it is a variant of; `hereda`: it follows it, so what it had from it is not its own."""
    fila = {c: (actual or {}).get(c) for c in NOMBRES}
    guardados = (actual or {}).get("origenes") or {}
    a_mano = {c: o for c, o in guardados.items() if o in ORIGENES_A_MANO}
    nombre = normalize.nombre_erp_specs(prod.descripcion, prod.tipo)
    combo = normalize.combo_specs(componentes) if prod.tipo == PC else {}
    freedos = normalize.titulo_freedos(prod.descripcion)

    codigo, pantalla, ajenos = {}, {}, set(CAMPOS_DEL_SISTEMA) if freedos else set()
    if vinculo is not None:
        codigo = {c: v for c, v in (vinculo.dice or {}).items() if c not in ajenos}
        pantalla = {c: base.get(c) for c in _PANTALLA if base.get(c) is not None}

    def sin_ajenos(specs: dict) -> dict:
        return {c: v for c, v in specs.items() if c not in ajenos}

    decide = precedencia.lo_que_decide(nombre, [sin_ajenos(c.specs) for c in candidatos])

    vivas = [sin_ajenos(c.specs) for c in candidatos if not c.cerrada]

    def leido(aviso: normalize.CandidatoMl) -> dict:
        specs, manda = sin_ajenos(aviso.specs), decide
        if aviso.cerrada:
            manda = precedencia.lo_que_decide_ante_una_cerrada(nombre, decide, specs, vivas)
        return precedencia.sin_contradecir_el_titulo(specs, manda)

    winner = normalize.ganador(candidatos)
    ml = leido(winner) if winner else {}
    disputa = precedencia.en_disputa(leido(c) for c in candidatos)
    firme = {c: v for c, v in ml.items() if c not in disputa}
    de_ml = precedencia.sin_contradecir_el_titulo(
        sin_ajenos({c: fila[c] for c, o in guardados.items() if o == ORIGEN_ML and fila.get(c) is not None}),
        decide if vivas or not candidatos else nombre,
    )
    de_la_familia = (ORIGEN_BASE, ORIGEN_CODIGO) if vinculo is not None and hereda else ()
    resto = {
        c: o
        for c, o in guardados.items()
        if fila.get(c) is not None and c not in ajenos and o not in (*ORIGENES_A_MANO, *de_la_familia)
    }
    if vinculo is not None:
        ml, firme = ({c: v for c, v in s.items() if c not in _PANTALLA} for s in (ml, firme))

    def de(origen: str, specs: dict) -> precedencia.Fuente:
        return {c: origen for c, v in specs.items() if v is not None}, specs

    values, origenes = precedencia.elegir(
        (
            (a_mano, {c: fila.get(c) for c in a_mano}),
            de(ORIGEN_CODIGO, codigo),
            de(ORIGEN_BASE, pantalla),
            de(ORIGEN_ML, firme),
            de(ORIGEN_ML, de_ml),
            de(ORIGEN_NOMBRE_ERP, nombre),
            de(ORIGEN_COMBO, {c: v for c, v in combo.items() if c not in ajenos}),
            (resto, {**{c: fila[c] for c in resto}, **{c: fila[c] for c in a_mano}}),
        ),
        de(ORIGEN_ML, ml),
        [c.nombre for c in campos_de(prod.tipo)],
    )
    for campo, value in values.items():
        if value is not None and campo not in a_mano and POR_NOMBRE[campo].tipo == CATEGORICO:
            values[campo] = listas.resolver(campo, str(value)[:MAX_VALOR_LENGTH])
    return {c: values.get(c) for c in NOMBRES}, origenes


def _para_sus_variantes(
    values: Mapping[str, Any], origenes: Mapping[str, str], ads: list[normalize.CandidatoMl]
) -> tuple[Mapping[str, Any], Mapping[str, str]]:
    """What a base passes on: all but a VA panel none of its ads says. HP's "SVA" used to be read as VA, and what a
    base already has stays there until a person corrects it (owner, 29/12)."""
    if values.get("pantalla_panel") != "VA" or origenes.get("pantalla_panel") != ORIGEN_ML:
        return values, origenes
    if any(ad.specs.get("pantalla_panel") == "VA" for ad in ads):
        return values, origenes
    return {**values, "pantalla_panel": None}, origenes


def _pulgadas(values: dict, completo: dict) -> None:
    """Put the real screen size in `values`, seen with the rest of the row (`completo`)."""
    actual = completo.get("pantalla_pulgadas")
    real = normalize.pulgadas_reales(actual, completo.get("pantalla_resolucion"))
    if real != actual:
        values["pantalla_pulgadas"] = real


def _row_dict(row) -> dict:
    return dict(row._mapping)


def _same(actual: dict, values: dict, origenes: dict, fuente_mla: Optional[str]) -> bool:
    if (actual.get("origenes") or {}) != origenes or actual.get("fuente_mla") != fuente_mla:
        return False
    for campo, value in values.items():
        stored = actual.get(campo)
        if isinstance(stored, Decimal) or isinstance(value, Decimal):
            if (stored is None) != (value is None) or (stored is not None and Decimal(stored) != Decimal(value)):
                return False
        elif stored != value:
            return False
    return True


def filas(db: Session, item_ids: Iterable[int], *, bloquear: bool = False) -> dict[int, dict]:
    ids = sorted(set(item_ids))
    if not ids:
        return {}
    sql = "SELECT * FROM producto_specs WHERE item_id IN :ids ORDER BY item_id" + (" FOR UPDATE" if bloquear else "")
    return {
        row.item_id: _row_dict(row)
        for row in db.execute(text(sql).bindparams(bindparam("ids", expanding=True)), {"ids": ids})
    }


def familias_de(db: Session, prods: Optional[Iterable[Producto]] = None) -> Familias:
    prods = productos(db) if prods is None else prods
    return cargar_familias(db, ((p.item_id, p.codigo) for p in prods if p.tipo == NOTEBOOK))


@dataclass(frozen=True)
class Calculo:
    """What a pre-load leaves in one product's row (`actual`: the row as it is; None when there is none)."""

    producto: Producto
    vinculo: Optional[Vinculo]
    actual: Optional[dict]
    values: dict[str, Any]
    origenes: dict[str, str]
    fuente_mla: Optional[str]
    hereda: bool


def _pierde_lo_manual(antes: dict[str, str], despues: dict[str, str]) -> bool:
    """Following its base for the first time would drop something a person loaded."""
    if any(o in (ORIGEN_BASE, ORIGEN_CODIGO) for o in antes.values()):
        return False
    return any(o in ORIGENES_A_MANO and despues.get(campo) != o for campo, o in antes.items())


def calcular(
    db: Session, item_ids: Optional[Iterable[int]] = None, *, solo_lectura: bool = False, heredan: Sequence[int] = ()
) -> list[Calculo]:
    """The specs of the given products and of every variant of theirs, each variant after its base. Locks their rows,
    unless `solo_lectura`, which writes nothing at all. `heredan`: variants taken as following their base already.

    A notebook edited by hand before its base arrived does not follow it by itself: it waits in the list, as the ones
    older than the rule."""
    todos = {p.item_id: p for p in productos(db)}
    familias = familias_de(db, todos.values())
    pedidos = set(todos) if item_ids is None else set(item_ids) & set(todos)
    pedidos |= {v for i in pedidos for v in familias.descendientes(i)}
    vinculos = {i: v for i in pedidos if (v := familias.vinculo(i)) is not None}
    con_specs = set(db.execute(text("SELECT item_id FROM producto_specs")).scalars())
    # A base without specs yet is loaded with its variant.
    pendientes = [v.base for v in vinculos.values()]
    while pendientes:
        base = pendientes.pop()
        if base in con_specs or base in pedidos:
            continue
        pedidos.add(base)
        if (vinculo := familias.vinculo(base)) is not None:
            vinculos[base] = vinculo
            pendientes.append(vinculo.base)
    # Every row at once, in order.
    actuales = filas(db, pedidos | {v.base for v in vinculos.values()}, bloquear=not solo_lectura)

    prods = [todos[i] for i in sorted(pedidos, key=lambda i: (familias.profundidad(i), i))]
    # Their bases' ads too: `_para_sus_variantes` looks at them.
    candidatos = _ml_candidatos(db, [*prods, *(todos[b] for b in {v.base for v in vinculos.values()} - pedidos)])
    componentes = _componentes(db, prods)
    listas = Listas(db, solo_lectura=solo_lectura)
    hechos: dict[int, Calculo] = {}
    for prod in prods:
        actual = actuales.get(prod.item_id)
        vinculo = vinculos.get(prod.item_id)
        aprobada = prod.item_id in heredan
        hereda = actual is None or actual["hereda"] or aprobada
        base: tuple[dict, dict] = ({}, {})
        if vinculo is not None and vinculo.base in hechos:
            base = (hechos[vinculo.base].values, hechos[vinculo.base].origenes)
        elif vinculo is not None:
            base = (actuales[vinculo.base], actuales[vinculo.base].get("origenes") or {})
        if vinculo is not None:
            base = _para_sus_variantes(*base, candidatos.get(vinculo.base, []))
        ads = candidatos.get(prod.item_id, [])
        values, origenes = _propios(
            prod, actual, ads, componentes.get(prod.item_id, []), vinculo, base[0], hereda, listas
        )
        if vinculo is not None and hereda:
            heredado = heredar(vinculo, base, (values, origenes), freedos=normalize.titulo_freedos(prod.descripcion))
            guardados = (actual or {}).get("origenes") or {}
            if aprobada or not _pierde_lo_manual(guardados, heredado[1]):
                values, origenes = heredado
            else:
                hereda = False
        _pulgadas(values, values)
        winner = normalize.ganador(ads)
        de_ml = [c for c, o in origenes.items() if o == ORIGEN_ML]
        fuente_mla = (actual or {}).get("fuente_mla") if de_ml else None  # what stayed was read from that ad
        if winner and any(winner.specs.get(c) is not None for c in de_ml):
            fuente_mla = winner.mla
        hechos[prod.item_id] = Calculo(prod, vinculo, actual, values, origenes, fuente_mla, hereda)
    return list(hechos.values())


def precargar(
    db: Session,
    item_ids: Optional[Iterable[int]] = None,
    *,
    now: Optional[datetime] = None,
    heredan: Sequence[int] = (),
) -> dict:
    """Pre-load the given products (all notebooks and PCs when None) and their variants. Idempotent; never touches
    manual or no-aplica fields, but in a variant of `heredan` (approved), where the base wins. Returns the counts
    {productos, creados, actualizados, sin_cambios}. The caller commits."""
    now = now or datetime.now(UTC)
    calculos = calcular(db, item_ids, heredan=heredan)
    counts = {"productos": len(calculos), "creados": 0, "actualizados": 0, "sin_cambios": 0}
    for c in calculos:
        item_id, tipo = c.producto.item_id, c.producto.tipo
        campos = {
            **c.values,
            "origenes": c.origenes,
            "fuente_mla": c.fuente_mla,
            "precargado_at": now,
            "hereda": c.hereda,
        }
        if c.actual is None:
            inserted = db.execute(
                pg_insert(_SPECS)
                .values(item_id=item_id, tipo=tipo, **campos)
                .on_conflict_do_nothing(index_elements=["item_id"])
            )
            # A row created meanwhile (a manual edit) wins: it is pre-loaded on the next run, under its lock.
            counts["creados" if inserted.rowcount else "sin_cambios"] += 1
            continue
        igual = c.actual["tipo"] == tipo and c.actual["hereda"] == c.hereda
        if igual and _same(c.actual, c.values, c.origenes, c.fuente_mla):
            counts["sin_cambios"] += 1
            continue
        db.execute(_SPECS.update().where(_SPECS.c.item_id == item_id).values(tipo=tipo, **campos))
        counts["actualizados"] += 1
    return counts


def nuevas(db: Session) -> list[int]:
    """Notebooks that are already in Pricing, with their code, and have no specs row yet."""
    con_specs = set(db.execute(text("SELECT item_id FROM producto_specs")).scalars())
    return [p.item_id for p in productos(db) if p.tipo == NOTEBOOK and p.codigo and p.item_id not in con_specs]


def activar_herencia(db: Session, item_ids: Sequence[int]) -> None:
    """These variants follow their base from now on. The caller commits."""
    if item_ids:
        precargar(db, item_ids, heredan=item_ids)


# ---------------------------------------------------------------------------------------------------------------
# Read and manual edit
# ---------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Variante:
    """A variant as its base shows it. `nombra`: the fields its code names; `faltan`: the ones a person has to load."""

    producto: Producto
    vinculo: Vinculo
    row: dict

    @property
    def hereda(self) -> bool:
        return self.row.get("hereda", True)

    @property
    def nombra(self) -> list[str]:
        return list(self.vinculo.dice or ())

    @property
    def editables(self) -> list[str]:
        return editables(self.producto, self.vinculo, self.hereda)

    @property
    def fijos(self) -> list[str]:
        return self.vinculo.fijos(normalize.titulo_freedos(self.producto.descripcion))

    @property
    def contradice(self) -> bool:
        return self.vinculo.contradice(normalize.titulo_freedos(self.producto.descripcion))

    @property
    def faltan(self) -> list[str]:
        origenes = self.row.get("origenes") or {}
        # The edition goes with the system: a FreeDOS has none.
        pedidos = [c for c in self.editables if c in CAMPOS_DEL_CODIGO and c != "so_edicion"] if self.hereda else []
        return [c for c in pedidos if self.row.get(c) is None and origenes.get(c) != ORIGEN_NO_APLICA]


def editables(prod: Producto, vinculo: Optional[Vinculo], hereda: bool) -> list[str]:
    """The fields that can be loaded by hand in a notebook: every one, but in a variant that follows its base only the
    ones neither its code nor its base settles."""
    if vinculo is None or not hereda:
        return [c.nombre for c in campos_de(NOTEBOOK)]
    return vinculo.editables(normalize.titulo_freedos(prod.descripcion))


def leer_familia(db: Session, item_id: int) -> tuple[Optional[tuple[Producto, Vinculo]], list[Variante]]:
    """(the base this notebook is a variant of, its own variants by code). PCs have neither."""
    notebooks = {p.item_id: p for p in productos(db) if p.tipo == NOTEBOOK}
    familias = familias_de(db, notebooks.values())
    vinculo = familias.vinculo(item_id)
    ids = familias.descendientes(item_id)
    rows = filas(db, ids)
    variantes = [Variante(notebooks[i], familias.vinculo(i), rows.get(i, {})) for i in ids]
    variantes.sort(key=lambda v: (v.producto.codigo or "", v.producto.item_id))
    return (notebooks[vinculo.base], vinculo) if vinculo else None, variantes


def leer(db: Session, item_id: int) -> tuple[Producto, Optional[dict]]:
    prod = producto(db, item_id)
    row = db.execute(text("SELECT * FROM producto_specs WHERE item_id = :i"), {"i": item_id}).first()
    return prod, (_row_dict(row) if row else None)


def _validar(campo: str, value: Any, tipo: str, listas: Listas) -> Any:
    definicion = POR_NOMBRE.get(campo)
    if definicion is None:
        raise ValorNoValido(campo, "no es un campo de specs")
    if not definicion.aplica(tipo):
        raise ValorNoValido(campo, f"no aplica a un producto de tipo {tipo}")
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if definicion.tipo == CATEGORICO:
        existing = listas.existente(campo, str(value))
        if existing is None:
            raise ValorNoValido(campo, f"'{value}' no está en la lista; agregalo primero")
        return existing
    try:
        number = Decimal(str(value).replace(",", "."))
    except InvalidOperation:
        raise ValorNoValido(campo, f"'{value}' no es un número") from None
    if not number.is_finite() or not en_rango(definicion, number):
        raise ValorNoValido(campo, f"debe estar entre {definicion.minimo} y {definicion.maximo} {definicion.unidad}")
    if definicion.decimales:
        return number.quantize(Decimal(1).scaleb(-definicion.decimales))
    if number != number.to_integral_value():
        raise ValorNoValido(campo, "debe ser un número entero")
    return int(number)


def bloquear_familia(db: Session, item_id: int) -> dict[int, dict]:
    """The rows a pre-load of this product locks, locked at once and in order: its own, its variants' and its base's."""
    ids = [item_id]
    if producto(db, item_id).tipo == NOTEBOOK:
        familias = familias_de(db)
        ids += familias.descendientes(item_id)
        if (vinculo := familias.vinculo(item_id)) is not None:
            ids.append(vinculo.base)
    return filas(db, ids, bloquear=True)


def editar(
    db: Session,
    item_id: int,
    cambios: dict[str, Any],
    usuario_id: Optional[int],
    no_aplica: Optional[dict[str, bool]] = None,
) -> dict:
    """Set the given fields by hand: each one becomes `manual` (an empty value too), so no pre-load changes it. Its
    variants follow in the same transaction; a variant itself only takes by hand what its code fails to say.

    `no_aplica` marks fields (True) as not applying to this product: empty, origin `no_aplica`, complete, never
    pre-loaded; or clears that mark (False): the field is empty again, without origin, so the next pre-load fills it.

    Returns the row as it was before.
    """
    no_aplica = no_aplica or {}
    prod = producto(db, item_id)
    aplicables = {c.nombre for c in campos_de(prod.tipo)}
    for campo, marcar in no_aplica.items():
        if campo not in aplicables:
            raise ValorNoValido(campo, f"no aplica a {prod.tipo}")
        if marcar and campo in cambios:
            raise ValorNoValido(campo, "no puede tener un valor y estar marcado como no aplica")
    familias = familias_de(db) if prod.tipo == NOTEBOOK else Familias({})
    variantes = familias.descendientes(item_id)
    # The whole family is locked first and in order: a pre-load that has some of it cannot wait for the rest.
    fila = filas(db, [item_id, *variantes], bloquear=True).get(item_id, {})
    vinculo = familias.vinculo(item_id)
    if vinculo is not None:
        permitidos = editables(prod, vinculo, fila.get("hereda", True))
        for campo in (*cambios, *no_aplica):
            if campo not in permitidos:
                base = producto(db, vinculo.base)
                raise ValorNoValido(
                    campo, f"en una variante sale de su código o de la base {base.codigo}: corregilo ahí"
                )
    listas = Listas(db)
    validated = {campo: _validar(campo, value, prod.tipo, listas) for campo, value in cambios.items()}
    if db.execute(text("SELECT 1 FROM producto_specs WHERE item_id = :i"), {"i": item_id}).first() is None:
        precargar(db, [item_id])  # the first edit of a product starts from its pre-load, not from an empty row
    db.execute(
        pg_insert(_SPECS).values(item_id=item_id, tipo=prod.tipo).on_conflict_do_nothing(index_elements=["item_id"])
    )
    row = filas(db, [item_id], bloquear=True)[item_id]
    origenes = dict(row["origenes"] or {})
    for campo in validated:
        origenes[campo] = ORIGEN_MANUAL
    for campo, marcar in no_aplica.items():
        if marcar:
            validated[campo] = None
            origenes[campo] = ORIGEN_NO_APLICA
        elif origenes.get(campo) == ORIGEN_NO_APLICA and campo not in cambios:
            validated[campo] = None
            del origenes[campo]
    _pulgadas(validated, {**row, **validated})
    db.execute(
        _SPECS.update()
        .where(_SPECS.c.item_id == item_id)
        .values(**validated, origenes=origenes, updated_by=usuario_id, updated_at=datetime.now(UTC))
    )
    if variantes:
        precargar(db, variantes)
    return row


# ---------------------------------------------------------------------------------------------------------------
# List
# ---------------------------------------------------------------------------------------------------------------


def completos_sql(tipo: str) -> str:
    """How many of the type's fields are complete: with a value, or marked as not applying (there, or in its base)."""
    return " + ".join(
        f"(s.{c.nombre} IS NOT NULL OR COALESCE(s.origenes ->> '{c.nombre}', '') "
        f"IN ('{ORIGEN_NO_APLICA}', '{ORIGEN_BASE}'))::int"
        for c in campos_de(tipo)
    )


def listar(
    db: Session,
    *,
    tipo: Optional[str] = None,
    marca: Optional[str] = None,
    incompletos: bool = False,
    q: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[int, list[dict]]:
    """Notebooks and PCs with how many of their fields are complete (filled, or marked as not applying).
    `incompletos`: some applicable field still empty."""
    total_nb, total_pc = len(campos_de(NOTEBOOK)), len(campos_de(PC))
    sql = f"""
        WITH base AS (
            SELECT DISTINCT ON (t.item_id)
                   t.item_id,
                   CASE t.cat_id WHEN 46 THEN 'notebook' ELSE 'pc' END AS tipo,
                   COALESCE(p.descripcion, t.item_desc) AS descripcion, p.codigo, p.marca, p.stock
            FROM tb_item t
            LEFT JOIN productos_erp p ON p.item_id = t.item_id
            WHERE t.cat_id IN (46, 47) AND NOT (t.cat_id = 46 AND t.subcat_id IN :excluidas)
            ORDER BY t.item_id
        )
        SELECT b.*, s.updated_at,
               COALESCE(CASE WHEN b.tipo = 'pc' THEN {completos_sql(PC)} ELSE {completos_sql(NOTEBOOK)} END, 0)
                   AS completos,
               CASE WHEN b.tipo = 'pc' THEN {total_pc} ELSE {total_nb} END AS total
        FROM base b
        LEFT JOIN producto_specs s ON s.item_id = b.item_id
        WHERE (CAST(:tipo AS text) IS NULL OR b.tipo = :tipo)
          AND (CAST(:marca AS text) IS NULL OR upper(b.marca) = upper(:marca))
          AND (CAST(:q AS text) IS NULL OR b.descripcion ILIKE :like OR b.codigo ILIKE :like
               OR CAST(b.item_id AS text) = :q)
    """
    # Counted after the incomplete filter, so `total` pages exactly the rows the filter returns.
    sql = f"SELECT x.*, count(*) OVER () AS filas FROM ({sql}) x" + (" WHERE completos < total" if incompletos else "")
    sql += " ORDER BY COALESCE(stock, 0) DESC, descripcion, item_id LIMIT :limit OFFSET :offset"
    q_clean = (q or "").strip() or None
    rows = db.execute(
        text(sql).bindparams(bindparam("excluidas", expanding=True)),
        {
            "excluidas": SUBCATEGORIAS_EXCLUIDAS,
            "tipo": tipo,
            "marca": (marca or "").strip() or None,
            "q": q_clean,
            "like": f"%{q_clean}%" if q_clean else None,
            "limit": limit,
            "offset": offset,
        },
    ).all()
    total = rows[0].filas if rows else 0
    return total, [{k: v for k, v in row._mapping.items() if k != "filas"} for row in rows]


def marcas(db: Session, tipo: Optional[str] = None) -> list[str]:
    rows = db.execute(
        text(
            """
            SELECT DISTINCT upper(p.marca) AS marca
            FROM tb_item t JOIN productos_erp p ON p.item_id = t.item_id
            WHERE t.cat_id IN (46, 47) AND NOT (t.cat_id = 46 AND t.subcat_id IN :excluidas)
              AND p.marca IS NOT NULL AND p.marca <> ''
              AND (CAST(:tipo AS text) IS NULL OR (CASE t.cat_id WHEN 46 THEN 'notebook' ELSE 'pc' END) = :tipo)
            ORDER BY 1
            """
        ).bindparams(bindparam("excluidas", expanding=True)),
        {"excluidas": SUBCATEGORIAS_EXCLUIDAS, "tipo": tipo},
    )
    return [row.marca for row in rows]
