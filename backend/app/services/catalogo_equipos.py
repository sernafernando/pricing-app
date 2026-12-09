"""The Notebooks and PCs views of Tienda (catalogo-notebooks-pcs L3-L6): one column per spec, rows grouped by the item
base with its variants under it, and per-component filters that cascade.

Owner L3: "una vista que tenga cada columna como procesador, mother, ram, disco, so, entonces ves por columnas que es
cada uno, agrupados por el item base y cada variante dentro de un spoiler". The specs are the ABM's (`producto_specs`).

The item base is read from the combo bill of materials (`combo_componentes`, the mirror of the ERP's
`tb_item_association`) with the same rule as Auditoría de stock (`stock_audit.classify_combos`): a notebook combo with
one notebook component is a variant of that notebook (with two, of the most expensive one). A PC is one row even
when it is built as a combo of its parts (owner: "las pcs que son un combo persé pero en realidad es un item solo").

Owner L4 filters: "es procesador, marca y eso deriva en modelo también, lo mismo con el resto de componentes
disponibles". Each spec field is a facet counted over the items (bases and variants) that match every OTHER selected
filter, so the options of a field keep their siblings (multi-select: values of one field add up, fields narrow) and a
model's options follow the brand picked (the cascade). A group is listed when its base or any variant matches; each
member says whether it matched. Prices, stock figures and cost permissions are not here: the view asks Tienda's own
listing for these products (`GET /productos/tienda?item_ids=`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Iterable, Optional

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from app.services.ml_publications.view.filters import erp_categories_select
from app.services.ml_publications.view.stock_audit import VARIANTE, classify_combos
from app.services.producto_specs import store
from app.models.producto_spec import MAX_VALOR_LENGTH
from app.services.producto_specs.campos import NOTEBOOK, NUMERICO, Campo, campos_de, clave, en_rango

MAX_FILTROS = 100


class FiltroNoValido(ValueError):
    """A `campo:valor` filter on a field the type does not have, or a number that is not one."""


@dataclass
class Equipo:
    item_id: int
    codigo: Optional[str]
    descripcion: Optional[str]
    marca: Optional[str]
    stock: Optional[int]
    specs: dict[str, Any]


@dataclass
class Grupo:
    base: Equipo
    variantes: list[Equipo] = field(default_factory=list)

    def miembros(self) -> list[Equipo]:
        return [self.base, *self.variantes]


def _orden(e: Equipo) -> tuple[str, int]:
    return ((e.descripcion or "").casefold(), e.item_id)


def _specs(db: Session, ids: list[int], campos: tuple[Campo, ...]) -> dict[int, dict[str, Any]]:
    if not ids:
        return {}
    columns = ", ".join(c.nombre for c in campos)
    rows = db.execute(
        text(f"SELECT item_id, {columns} FROM producto_specs WHERE item_id IN :ids").bindparams(
            bindparam("ids", expanding=True)
        ),
        {"ids": ids},
    ).mappings()
    return {r["item_id"]: {c.nombre: r[c.nombre] for c in campos} for r in rows}


def _bases(db: Session, ids: set[int]) -> dict[int, int]:
    """variant -> its item base, both among `ids` (the notebooks)."""
    components: dict[int, list[tuple[int, Decimal]]] = {}
    rows = db.execute(
        text(
            "SELECT combo_item_id, componente_item_id, cantidad FROM combo_componentes "
            "WHERE combo_item_id IN :ids AND cantidad > 0"
        ).bindparams(bindparam("ids", expanding=True)),
        {"ids": sorted(ids) or [-1]},
    ).all()
    for combo, item, qty in rows:
        components.setdefault(combo, []).append((item, Decimal(qty)))
    involved = sorted(set(components) | {item for parts in components.values() for item, _ in parts})
    if not involved:
        return {}
    categories = {i: (cat, sub) for i, cat, sub in db.execute(erp_categories_select(involved)).all()}
    costs = dict(
        db.execute(
            text("SELECT item_id, costo FROM productos_erp WHERE item_id IN :ids").bindparams(
                bindparam("ids", expanding=True)
            ),
            {"ids": involved},
        ).all()
    )
    kinds = classify_combos(components, categories, costs)
    direct = {
        combo: kind.base
        for combo, kind in kinds.items()
        if kind.kind == VARIANTE and kind.base in ids and kind.base != combo
    }
    return {combo: raiz for combo in direct if (raiz := _raiz(combo, direct)) is not None}


def _raiz(combo: int, direct: dict[int, int]) -> Optional[int]:
    """The root base of a variant: a combo built on another variant (the 16 GB one plus Windows) belongs to the
    notebook that one is built on. None for a cycle, which then stays a row of its own."""
    seen = {combo}
    base = direct[combo]
    while base in direct:
        if base in seen:
            return None
        seen.add(base)
        base = direct[base]
    return base


def cargar(db: Session, tipo: str) -> list[Grupo]:
    """Every notebook (or PC) of the ERP as groups: each item base with its variants, by name."""
    campos = campos_de(tipo)
    prods = [p for p in store.productos(db) if p.tipo == tipo]
    specs = _specs(db, [p.item_id for p in prods], campos)
    equipos = {
        p.item_id: Equipo(p.item_id, p.codigo, p.descripcion, p.marca, p.stock, specs.get(p.item_id, {})) for p in prods
    }
    base_of = _bases(db, set(equipos)) if tipo == NOTEBOOK else {}
    grupos = {i: Grupo(e) for i, e in equipos.items() if i not in base_of}
    for variant, base in base_of.items():
        grupos[base].variantes.append(equipos[variant])
    for g in grupos.values():
        g.variantes.sort(key=_orden)
    return sorted(grupos.values(), key=lambda g: _orden(g.base))


def _numero(valor: Any) -> Decimal:
    return Decimal(str(valor)).normalize()


def _ident(campo: Campo, valor: Any) -> Any:
    """What makes two values of a field one option: the number, or the case- and spacing-folded text."""
    return _numero(valor) if campo.tipo == NUMERICO else clave(str(valor))


def parsear_filtros(tipo: str, filtros: Iterable[str]) -> dict[str, dict]:
    """`campo:valor` strings -> {field: {value identity: value as picked}}; a field the type lacks or a non-number
    is FiltroNoValido."""
    por_nombre = {c.nombre: c for c in campos_de(tipo)}
    filtros = list(filtros)
    if len(filtros) > MAX_FILTROS:
        raise FiltroNoValido(f"como máximo {MAX_FILTROS} filtros")
    out: dict[str, dict] = {}
    for f in filtros:
        nombre, sep, valor = f.partition(":")
        campo = por_nombre.get(nombre)
        if campo is None or not sep or not valor.strip() or len(valor) > MAX_VALOR_LENGTH:
            raise FiltroNoValido(f"filtro inválido: {f[:60]}")
        try:
            ident = _ident(campo, valor.strip())
            # the field's own range (as the ABM stores it): never a value no product can have, nor a huge exponent
            if campo.tipo == NUMERICO and not (ident.is_finite() and en_rango(campo, ident)):
                raise FiltroNoValido(f"filtro inválido: {f[:60]} fuera del rango de {campo.etiqueta}")
            out.setdefault(nombre, {})[ident] = _json(ident) if campo.tipo == NUMERICO else valor.strip()
        except ArithmeticError:  # every decimal error (InvalidOperation, Overflow of a huge exponent, ...)
            raise FiltroNoValido(f"filtro inválido: {f[:60]} no es un número") from None
    return out


def _json(valor: Any) -> Any:
    if isinstance(valor, Decimal):
        return int(valor) if valor == valor.to_integral_value() else float(valor)
    return valor


@dataclass
class Consulta:
    tipo: str
    q: Optional[str] = None
    con_stock: bool = False
    filtros: dict[str, dict] = field(default_factory=dict)  # {field: {value identity: value as picked}}

    def __post_init__(self) -> None:
        self._campos = {c.nombre: c for c in campos_de(self.tipo)}

    def coincide(self, e: Equipo, *, salvo: Optional[str] = None) -> bool:
        if self.con_stock and not (e.stock or 0) > 0:
            return False
        if self.q:
            texto = f"{e.codigo or ''} {e.descripcion or ''}".casefold()
            if any(token not in texto for token in self.q.casefold().split()):
                return False
        for nombre, valores in self.filtros.items():
            if nombre == salvo:
                continue
            valor = e.specs.get(nombre)
            if valor is None or _ident(self._campos[nombre], valor) not in valores:
                return False
        return True


def _miembro(e: Equipo, consulta: Consulta) -> dict:
    return {
        "item_id": e.item_id,
        "codigo": e.codigo,
        "descripcion": e.descripcion,
        "marca": e.marca,
        "stock": e.stock,
        "specs": {k: _json(v) for k, v in e.specs.items()},
        "coincide": consulta.coincide(e),
    }


def _facetas(grupos: list[Grupo], consulta: Consulta) -> list[dict]:
    items = [e for g in grupos for e in g.miembros()]
    out = []
    for campo in campos_de(consulta.tipo):
        elegidos = consulta.filtros.get(campo.nombre, {})
        opciones: dict[Any, dict] = {}
        for e in items:
            valor = e.specs.get(campo.nombre)
            if valor is None or not consulta.coincide(e, salvo=campo.nombre):
                continue
            ident = _ident(campo, valor)
            opcion = opciones.setdefault(ident, {"valor": _json(valor), "cantidad": 0})
            opcion["cantidad"] += 1
        if not opciones and not elegidos:
            continue  # a component without data in the visible set has no filter block
        for ident in set(elegidos) - set(opciones):  # a picked value the other filters emptied stays, at 0
            opciones[ident] = {"valor": elegidos[ident], "cantidad": 0}
        listado = [{**o, "seleccionado": ident in elegidos} for ident, o in opciones.items()]
        listado.sort(key=lambda o: (o["valor"],) if campo.tipo == NUMERICO else (str(o["valor"]).casefold(),))
        out.append({"campo": campo.nombre, "grupo": campo.grupo, "etiqueta": campo.etiqueta, "opciones": listado})
    return out


def consultar(grupos: list[Grupo], consulta: Consulta, page: int, page_size: int) -> dict:
    visibles = [g for g in grupos if any(consulta.coincide(e) for e in g.miembros())]
    pagina = visibles[(page - 1) * page_size : page * page_size]
    return {
        "total": len(visibles),
        "page": page,
        "page_size": page_size,
        "columnas": [
            {"nombre": c.nombre, "grupo": c.grupo, "etiqueta": c.etiqueta, "tipo": c.tipo, "unidad": c.unidad}
            for c in campos_de(consulta.tipo)
        ],
        "grupos": [
            {"base": _miembro(g.base, consulta), "variantes": [_miembro(v, consulta) for v in g.variantes]}
            for g in pagina
        ],
        "facetas": _facetas(grupos, consulta),
    }
