"""Fixing one spec by hand and releasing it (owner, 30/12): a fixed one is never touched by the automatic load.

Fixed means origin `manual` (`campos`), so fixing is saving by hand the value on screen, and whatever a person typed is
fixed too. Every change made by a person leaves an audit row with each field's (value, origin) before and after: it
says who fixed it, and what the field had before. What a script loaded has no row, so it names nobody.

Releasing gives the field back to its sources, which say its value at once. It never leaves a datum empty.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Mapping, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.auditoria import ENTIDAD_SPECS_PRODUCTO, Auditoria, TipoAccion, de_entidad
from app.models.producto_spec import ProductoSpec
from app.models.usuario import Usuario
from app.services.producto_specs import store
from app.services.producto_specs.campos import ORIGEN_MANUAL, ORIGENES_A_MANO

_SPECS = ProductoSpec.__table__


@dataclass(frozen=True)
class Fijo:
    usuario: Optional[str]  # None: the user was deleted
    fecha: datetime


def _dato(row: Mapping[str, Any], campo: str) -> list:
    return [store.numero_json(row.get(campo)), (row.get("origenes") or {}).get(campo)]


def _mismo(campo: str, registrado: list, hoy: list) -> bool:
    """A 15" screen is the 15.6 one: a resolution that came later only corrected how it is written."""
    return registrado == hoy or (campo == "pantalla_pulgadas" and registrado == [15, hoy[1]] and hoy[0] == 15.6)


def _anotar(
    db: Session, tipo: TipoAccion, item_id: int, usuario_id: int, antes: Mapping[str, Any], campos: set[str]
) -> None:
    despues = store.filas(db, [item_id])[item_id]
    cambios = {c: (_dato(antes, c), _dato(despues, c)) for c in sorted(campos)}
    cambios = {c: (a, d) for c, (a, d) in cambios.items() if a != d}
    if not cambios:
        return
    db.add(
        Auditoria(
            **de_entidad(tipo, item_id),
            usuario_id=usuario_id,
            tipo_accion=tipo,
            valores_anteriores={c: a for c, (a, _) in cambios.items()},
            valores_nuevos={c: d for c, (_, d) in cambios.items()},
        )
    )
    db.flush()


def _registro(db: Session, item_id: int) -> list:
    """The changes people made to this product's specs, the last one first: (audit row, user's name)."""
    return db.execute(
        select(Auditoria, Usuario.nombre)
        .outerjoin(Usuario, Usuario.id == Auditoria.usuario_id)
        .where(Auditoria.entidad_tipo == ENTIDAD_SPECS_PRODUCTO, Auditoria.entidad_id == item_id)
        .order_by(Auditoria.id.desc())
    ).all()


def editar(
    db: Session, item_id: int, cambios: dict[str, Any], usuario_id: int, no_aplica: Optional[dict[str, bool]] = None
) -> None:
    """`store.editar` by a person, on record. The caller commits."""
    antes = store.editar(db, item_id, cambios, usuario_id, no_aplica)
    _anotar(db, TipoAccion.SPECS_DATO_EDITADO, item_id, usuario_id, antes, {*cambios, *(no_aplica or {})})


def fijos(db: Session, item_id: int, row: Mapping[str, Any]) -> dict[str, Fijo]:
    """Who fixed each fixed field and when. A field whose last record is not what it has today is left out."""
    faltan = {c for c, origen in (row.get("origenes") or {}).items() if origen == ORIGEN_MANUAL}
    out: dict[str, Fijo] = {}
    if not faltan:
        return out
    for a, usuario in _registro(db, item_id):
        for campo in faltan & set(a.valores_nuevos):
            faltan.discard(campo)
            if _mismo(campo, a.valores_nuevos[campo], _dato(row, campo)):
                out[campo] = Fijo(usuario, a.fecha.replace(tzinfo=UTC))
    return out


def soltar(db: Session, item_id: int, campo: str, usuario_id: int) -> None:
    """Give a fixed field back to the automatic load, which says its value now. When no source says it any more, it
    goes back to the automatic value it had. The caller commits."""
    antes = store.bloquear_familia(db, item_id).get(item_id, {})
    valor, origen = _dato(antes, campo)
    if origen != ORIGEN_MANUAL:
        raise store.ValorNoValido(campo, "no está fijo")
    previo = next(
        (
            a.valores_anteriores[campo]
            for a, _ in _registro(db, item_id)
            if campo in a.valores_anteriores and a.valores_anteriores[campo][1] not in ORIGENES_A_MANO
        ),
        [None, None],
    )
    origenes = {c: o for c, o in antes["origenes"].items() if c != campo}
    if previo[1] is not None:
        origenes[campo] = previo[1]
    db.execute(
        _SPECS.update()
        .where(_SPECS.c.item_id == item_id)
        .values(
            **{campo: Decimal(str(previo[0])) if isinstance(previo[0], float) else previo[0]},
            origenes=origenes,
            updated_by=usuario_id,
            updated_at=datetime.now(UTC),
        )
    )
    store.precargar(db, [item_id])
    if valor is not None and store.filas(db, [item_id])[item_id][campo] is None:
        raise store.ValorNoValido(
            campo, "no se puede soltar: ninguna fuente dice este dato y quedaría vacío. Si está mal, corregilo a mano"
        )
    _anotar(db, TipoAccion.SPECS_DATO_SOLTADO, item_id, usuario_id, antes, {campo})
