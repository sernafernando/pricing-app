"""A person makes notebook variants follow their base, or stop following it (owner, 28/12: the "Sigue a la base" check).

`previa` says what following would change, field by field, and writes nothing; `aplicar` does it only while that is
still what would happen (its code), every variant of the request or none. What a variant gets is the one rule of
`herencia`, computed by `store.calcular`; the owner's list (`app.scripts.herencia_specs`) reads it from here too.

A variant that stops following keeps every value it has: they become its own, so no pre-load changes them, and it can
be edited by itself again. Each confirmation leaves one `auditoria` row with the rows as they were, to undo it.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import astuple, dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Mapping, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.auditoria import ENTIDAD_SPECS_BASE, Auditoria, TipoAccion, de_entidad
from app.models.producto_spec import ProductoSpec
from app.models.usuario import Usuario
from app.services.producto_specs import normalize, store
from app.services.producto_specs.campos import (
    NOMBRES,
    NOTEBOOK,
    ORIGEN_BASE,
    ORIGEN_MANUAL,
    ORIGEN_NO_APLICA,
    ORIGENES_A_MANO,
    campos_de,
)
from app.services.producto_specs.familias import CAMPOS_DEL_CODIGO

# Owner, 28/12: «abms freedos sobrantes 197961375732». The variants with these codes whose GBP title says FreeDOS
# are leftovers: they never start following the base. By their own code: other codes hang from the same base.
SOBRANTES_DE = ("197961375732",)

SOBRANTE = "sobrante"
SIN_ENTENDER = "sin_entender"

HISTORIAL = 20  # the confirmations a base shows


class NoPuedeSeguir(ValueError):
    """A variant of the request cannot start, or stop, following its base."""


class YaCambio(RuntimeError):
    """The data is no longer what the person saw when they confirmed."""


@dataclass(frozen=True)
class Cambio:
    base: Optional[str]
    codigo: Optional[str]
    descripcion: Optional[str]
    campo: str
    hoy: Any
    nuevo: Any
    origen_hoy: Optional[str]
    origen: Optional[str]


def cambios_de(c: store.Calculo, notebooks: Mapping[int, store.Producto]) -> list[Cambio]:
    """The fields a pre-load would leave with another value."""
    origenes = c.actual.get("origenes") or {}
    out = []
    for campo in campos_de(c.producto.tipo):
        hoy, nuevo = (store.numero_json(v.get(campo.nombre)) for v in (c.actual, c.values))
        if hoy != nuevo:
            out.append(
                Cambio(
                    notebooks[c.vinculo.base].codigo if c.vinculo else None,
                    c.producto.codigo,
                    c.producto.descripcion,
                    campo.nombre,
                    hoy,
                    nuevo,
                    origenes.get(campo.nombre),
                    c.origenes.get(campo.nombre),
                )
            )
    return out


def es_sobrante(prod: store.Producto) -> bool:
    propio = (prod.codigo or "").partition("-")[0]
    return propio in SOBRANTES_DE and normalize.titulo_freedos(prod.descripcion)


@dataclass(frozen=True)
class Resumen:
    """The families of notebooks, as the ABM's list filters them."""

    bases: dict[int, int]  # base -> how many variants its table shows
    variantes: set[int]
    sin_seguir: dict[int, int]  # base -> how many of them could follow it and do not (a leftover never does)


def resumen(db: Session) -> Resumen:
    """A base is a notebook with variants that is not itself a variant; without variants it is not a base."""
    notebooks = {p.item_id: p for p in store.productos(db) if p.tipo == NOTEBOOK}
    raices = store.familias_de(db, notebooks.values()).raices()
    tabla = ProductoSpec.__table__
    sueltas = set(db.execute(select(tabla.c.item_id).where(tabla.c.hereda.is_(False))).scalars())
    pendientes = (base for v, base in raices.items() if v in sueltas and not es_sobrante(notebooks[v]))
    return Resumen(dict(Counter(raices.values())), set(raices), dict(Counter(pendientes)))


@dataclass(frozen=True)
class VariantePrevia:
    item_id: int
    codigo: Optional[str]
    pedida: bool  # False: it follows its base already, and changes because that base does
    bloqueo: Optional[str]  # SOBRANTE / SIN_ENTENDER: why it cannot follow its base
    cambios: list[Cambio]


@dataclass(frozen=True)
class Previa:
    variantes: list[VariantePrevia]

    @property
    def codigo(self) -> str:
        datos = json.dumps(
            [[v.item_id, v.pedida, v.bloqueo, [astuple(c) for c in v.cambios]] for v in self.variantes],
            default=str,
            ensure_ascii=False,
        )
        return hashlib.sha256(datos.encode()).hexdigest()[:12]


def _bloqueo(c: store.Calculo, cambios: list[Cambio]) -> Optional[str]:
    if es_sobrante(c.producto):
        return SOBRANTE
    # Its code is never guessed: it can follow once nothing it says today would be lost.
    if c.vinculo.dice is None and any(x.nuevo is None and x.campo in CAMPOS_DEL_CODIGO for x in cambios):
        return SIN_ENTENDER
    return None


def _de_la_familia(db: Session, base_id: int, item_ids: Sequence[int]) -> list[int]:
    """Every variant of the base, after checking that the ones asked for are among them."""
    store.producto(db, base_id)
    descendientes = store.familias_de(db).descendientes(base_id)
    if ajenas := set(item_ids) - set(descendientes):
        raise NoPuedeSeguir(f"no es una variante de esta base: {', '.join(map(str, sorted(ajenas)))}")
    return descendientes


def previa(db: Session, base_id: int, item_ids: Sequence[int]) -> Previa:
    """What these variants of `base_id` would change by following it, all together. Writes and locks nothing."""
    _de_la_familia(db, base_id, item_ids)
    return _previa(db, item_ids)


def _previa(db: Session, item_ids: Sequence[int]) -> Previa:
    if not item_ids:
        return Previa([])
    pedidas = set(item_ids)
    notebooks = {p.item_id: p for p in store.productos(db) if p.tipo == NOTEBOOK}
    out = []
    for c in store.calcular(db, pedidas, solo_lectura=True, heredan=sorted(pedidas)):
        if c.vinculo is None or c.actual is None:
            continue
        pedida = c.producto.item_id in pedidas
        cambios = cambios_de(c, notebooks)
        if pedida or cambios:
            bloqueo = _bloqueo(c, cambios) if pedida else None
            out.append(VariantePrevia(c.producto.item_id, c.producto.codigo, pedida, bloqueo, cambios))
    out.sort(key=lambda v: (v.codigo or "", v.item_id))
    return Previa(out)


def _a_mano(fila: Mapping[str, Any]) -> dict[str, Any]:
    """What a person left in the row, as JSON keeps it."""
    origenes = fila.get("origenes") or {}
    return {c: [origenes[c], store.numero_json(fila.get(c))] for c in NOMBRES if origenes.get(c) in ORIGENES_A_MANO}


def _json(fila: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "hereda": fila["hereda"],
        "origenes": fila["origenes"] or {},
        "fuente_mla": fila["fuente_mla"],
        **{c: store.numero_json(fila[c]) for c in NOMBRES},
    }


def _guardar(db: Session, item_ids: Sequence[int], usuario_id: int, **valores: Any) -> None:
    tabla = ProductoSpec.__table__
    db.execute(
        tabla.update()
        .where(tabla.c.item_id.in_(item_ids))
        .values(**valores, updated_by=usuario_id, updated_at=datetime.now(UTC))
    )


def _soltar(db: Session, fila: Mapping[str, Any], usuario_id: int) -> None:
    """The variant stops following its base with every value it has, the empty ones too, as its own."""
    origenes = dict(fila["origenes"] or {})
    for campo in campos_de(NOTEBOOK):
        origen = origenes.get(campo.nombre)
        if origen not in ORIGENES_A_MANO:  # what came from its own ML publication or title too
            no_aplica = origen == ORIGEN_BASE and fila[campo.nombre] is None
            origenes[campo.nombre] = ORIGEN_NO_APLICA if no_aplica else ORIGEN_MANUAL
    _guardar(db, [fila["item_id"]], usuario_id, origenes=origenes, hereda=False)


def _anotar(
    db: Session,
    tipo: TipoAccion,
    base_id: int,
    usuario_id: int,
    antes: Mapping[int, dict],
    nuevos: dict[str, Any],
) -> None:
    db.add(
        Auditoria(
            **de_entidad(tipo, base_id),
            usuario_id=usuario_id,
            tipo_accion=tipo,
            valores_anteriores={"filas": {str(i): _json(f) for i, f in antes.items()}},
            valores_nuevos=nuevos,
            es_masivo=len(antes) > 1,
            productos_afectados=len(antes),
        )
    )
    db.flush()


def aplicar(
    db: Session,
    base_id: int,
    *,
    seguir: Sequence[int] = (),
    dejar: Sequence[int] = (),
    codigo: Optional[str] = None,
    usuario_id: int,
) -> None:
    """Make `seguir` follow their base and `dejar` stop, all or none. `codigo`: the preview of `seguir` the person
    confirmed. The caller commits."""
    pedidas = [*seguir, *dejar]
    if len(set(pedidas)) != len(pedidas):
        raise NoPuedeSeguir("una variante no puede empezar y dejar de seguir a la base a la vez")
    descendientes = _de_la_familia(db, base_id, pedidas)
    # The whole family first and in order, as an edit does: nobody changes it between the check and the change.
    filas = store.filas(db, [base_id, *descendientes], bloquear=True)
    if any(i not in filas or filas[i]["hereda"] for i in seguir) or any(
        i not in filas or not filas[i]["hereda"] for i in dejar
    ):
        raise YaCambio(base_id)
    antes = _previa(db, seguir)
    if frenadas := [v.codigo or str(v.item_id) for v in antes.variantes if v.bloqueo]:
        raise NoPuedeSeguir(f"no pueden seguir a la base: {', '.join(frenadas)}")
    if seguir and antes.codigo != codigo:
        raise YaCambio(base_id)
    for item_id in dejar:
        _soltar(db, filas[item_id], usuario_id)
    store.activar_herencia(db, seguir)
    if seguir:
        _guardar(db, seguir, usuario_id)
    codigos = {p.item_id: p.codigo or str(p.item_id) for p in store.productos(db, pedidas)}
    despues = store.filas(db, pedidas)
    _anotar(
        db,
        TipoAccion.SPECS_HERENCIA_CAMBIADA,
        base_id,
        usuario_id,
        {i: filas[i] for i in pedidas},
        {
            "siguen": [codigos[i] for i in seguir],
            "dejan": [codigos[i] for i in dejar],
            "despues": {str(i): {"hereda": f["hereda"], "a_mano": _a_mano(f)} for i, f in despues.items()},
        },
    )


@dataclass(frozen=True)
class Evento:
    id: int
    fecha: datetime
    usuario: Optional[str]
    siguen: list[str]
    dejan: list[str]
    deshace: bool  # the undo of an earlier one
    se_puede_deshacer: bool
    filas: dict[int, dict]


def historial(db: Session, base_id: int) -> list[Evento]:
    """Who made which variants of this base follow it, or stop, the last ones first. One can be undone while it is the
    last word on every variant it changed: no later one, and nothing loaded by hand since."""
    rows = db.execute(
        select(Auditoria, Usuario.nombre)
        .outerjoin(Usuario, Usuario.id == Auditoria.usuario_id)
        .where(Auditoria.entidad_tipo == ENTIDAD_SPECS_BASE, Auditoria.entidad_id == base_id)
        .order_by(Auditoria.id.desc())
        .limit(HISTORIAL)
    ).all()
    actuales = store.filas(db, {int(i) for a, _ in rows for i in a.valores_anteriores["filas"]})
    vistas: set[int] = set()
    out = []
    for a, usuario in rows:
        filas = {int(i): f for i, f in a.valores_anteriores["filas"].items()}
        despues = a.valores_nuevos.get("despues", {})
        deshace = a.tipo_accion == TipoAccion.SPECS_HERENCIA_DESHECHA
        igual = all(
            i in actuales and {"hereda": actuales[i]["hereda"], "a_mano": _a_mano(actuales[i])} == despues.get(str(i))
            for i in filas
        )
        out.append(
            Evento(
                a.id,
                a.fecha.replace(tzinfo=UTC),
                usuario,
                a.valores_nuevos.get("siguen", []),
                a.valores_nuevos.get("dejan", []),
                deshace,
                not deshace and igual and vistas.isdisjoint(filas),
                filas,
            )
        )
        vistas |= set(filas)
    return out


def soltadas_a_mano(db: Session) -> set[int]:
    """The variants whose last word is a person's stop, or undo, of following their base (one never changed is not)."""
    filas = Auditoria.__table__.c.valores_anteriores
    rows = db.execute(select(filas["filas"]).where(Auditoria.entidad_tipo == ENTIDAD_SPECS_BASE)).scalars()
    cambiadas = {int(i) for antes in rows for i in antes}
    return {i for i, fila in store.filas(db, cambiadas).items() if not fila["hereda"]}


def deshacer(db: Session, base_id: int, evento_id: int, usuario_id: int) -> None:
    """Put the variants of that confirmation back as they were before it. The caller commits."""
    descendientes = _de_la_familia(db, base_id, ())
    hoy = store.filas(db, [base_id, *descendientes], bloquear=True)
    evento = next((e for e in historial(db, base_id) if e.id == evento_id), None)
    if evento is None:
        raise LookupError(evento_id)
    if not evento.se_puede_deshacer or not set(evento.filas) <= set(hoy):
        raise YaCambio(base_id)
    for item_id, fila in evento.filas.items():
        valores = {c: Decimal(str(v)) if isinstance(v, float) else v for c, v in fila.items()}
        _guardar(db, [item_id], usuario_id, **valores)
    # One that follows its base again takes what the base says today, and so does whatever hangs from the ones put back.
    familias = store.familias_de(db)
    resto = {v for i in evento.filas for v in familias.descendientes(i)} - set(evento.filas)
    resto |= {i for i, f in evento.filas.items() if f["hereda"]}
    if resto:
        store.precargar(db, resto)
    _anotar(
        db,
        TipoAccion.SPECS_HERENCIA_DESHECHA,
        base_id,
        usuario_id,
        {i: hoy[i] for i in evento.filas},
        {"evento": evento.id, "siguen": evento.dejan, "dejan": evento.siguen},
    )
