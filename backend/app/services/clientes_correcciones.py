"""Contact data of a GBP customer corrected in Pricing, field by field (`cliente_correcciones`).

Owner, 23/12: a correction stands while GBP keeps the value it had then; if GBP changes that field afterwards, the
newer one enters and the correction stays listed as replaced. `clientes_condicion_iva` follows the same rule for the
IVA condition.

- `registrar`: what Clientes > Editar saves.
- `fusionar`: a GBP read about to be saved, with the corrections in force applied.
- `reconocer`: customers edited before this table existed. Nothing says which field was edited nor what GBP had, only
  that `tb_customer.updated_at` moved; the weekly full, which reads every customer, compares them with GBP once.

No sync nor edit moves `updated_at` any more: it is only that old mark, cleared once the customer is compared.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, Date, and_, case, cast, func, select, update
from sqlalchemy.orm import Session

from app.models.cliente_correccion import CAMPOS_EDITABLES, ClienteCorreccion
from app.models.tb_customer import TBCustomer

# The GBP company whose customers have corrections.
COMP_ID = 1

# Two old bulk loads (UTC days) moved `updated_at` too, and the old sync did it up to 30 minutes after the creation
# (23/12: 228 customers, none corrected; the 55 edited by hand are all past the hour).
CARGAS_MASIVAS = (datetime(2025, 12, 11).date(), datetime(2026, 1, 13).date())
MARGEN_ALTA = timedelta(minutes=35)

_T = TBCustomer.__table__


def editado_antes(corte: datetime) -> ColumnElement[bool]:
    """Edited in Pricing before corrections were kept, and not compared with GBP yet. `corte`: from when the sync no
    longer moves `updated_at` (`clientes_gbp_sync.leer_corte`)."""
    return and_(
        _T.c.updated_at > _T.c.created_at + case((_T.c.created_at < corte, MARGEN_ALTA), else_=timedelta(0)),
        cast(func.timezone("UTC", _T.c.updated_at), Date).not_in(CARGAS_MASIVAS),
    )


def _texto(valor: Any) -> str:
    return "" if valor is None else str(valor).strip()


def _vigentes(db: Session, cust_ids: Iterable[int]) -> dict[int, dict[str, ClienteCorreccion]]:
    por_cliente: dict[int, dict[str, ClienteCorreccion]] = {}
    for c in db.scalars(
        select(ClienteCorreccion).where(
            ClienteCorreccion.cust_id.in_(list(cust_ids)), ClienteCorreccion.reemplazada_el.is_(None)
        )
    ):
        por_cliente.setdefault(c.cust_id, {})[c.campo] = c
    return por_cliente


def registrar(db: Session, cliente: TBCustomer, cambios: dict[str, Any], usuario_id: int, corte: datetime) -> None:
    """Saves the fields a user edited; one left as it was is not a correction. `cliente` is locked by the caller,
    which commits."""
    clave = and_(_T.c.comp_id == cliente.comp_id, _T.c.cust_id == cliente.cust_id)
    # What we hold is GBP's value, except before its first read or if it was already edited without a record.
    gbp_conocido = cliente.cust_lastupdate is not None and not db.scalar(select(editado_antes(corte)).where(clave))
    vigentes = _vigentes(db, [cliente.cust_id]).get(cliente.cust_id, {})
    nuevos = {c: v for c, v in cambios.items() if _texto(v) != _texto(getattr(cliente, c))}
    for campo, valor in nuevos.items():
        correccion = vigentes.get(campo)
        if correccion is None:
            db.add(
                ClienteCorreccion(
                    cust_id=cliente.cust_id,
                    campo=campo,
                    valor=valor,
                    valor_gbp=_texto(getattr(cliente, campo)) if gbp_conocido else None,
                    editado_por=usuario_id,
                )
            )
        elif correccion.valor_gbp is not None and _texto(valor) == correccion.valor_gbp:
            db.delete(correccion)
        else:
            correccion.valor, correccion.editado_por, correccion.editado_el = valor, usuario_id, func.now()
    if nuevos:
        db.execute(update(_T).where(clave).values(**nuevos, updated_at=_T.c.updated_at))


def fusionar(db: Session, filas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The `tb_customer` rows of a GBP read with the corrections in force applied, and those GBP replaced closed.
    Locks the customers, so an edit saved meanwhile waits. Does not commit."""
    ids = [f["cust_id"] for f in filas if f["comp_id"] == COMP_ID]
    nuestros = {
        cust_id: cambio
        for cust_id, cambio in db.execute(
            select(_T.c.cust_id, _T.c.cust_lastupdate)
            .where(_T.c.comp_id == COMP_ID, _T.c.cust_id.in_(ids))
            .order_by(_T.c.cust_id)
            .with_for_update()
        )
    }
    vigentes = _vigentes(db, nuestros)
    fusionadas = []
    for fila in filas:
        correcciones = vigentes.get(fila["cust_id"]) if fila["comp_id"] == COMP_ID else None
        cambio = fila["cust_lastupdate"]
        if correcciones and cambio is not None:
            nuestro = nuestros[fila["cust_id"]]
            if nuestro is None or cambio > nuestro:
                fila = fila | {
                    campo: c.valor for campo, c in correcciones.items() if _sigue_vigente(db, c, _texto(fila[campo]))
                }
        fusionadas.append(fila)
    db.flush()
    return fusionadas


def _sigue_vigente(db: Session, correccion: ClienteCorreccion, de_gbp: str) -> bool:
    if de_gbp == _texto(correccion.valor):
        db.delete(correccion)  # GBP has our value now: nothing to correct
        return False
    if correccion.valor_gbp is None:
        correccion.valor_gbp = de_gbp
    elif correccion.valor_gbp != de_gbp:
        correccion.valor_gbp_nuevo, correccion.reemplazada_el = de_gbp, func.now()
        return False
    return True


def reconocer(db: Session, filas: dict[int, dict[str, Any]], corte: datetime) -> tuple[int, list[int]]:
    """Compares the customers edited before corrections were kept with GBP's rows (`filas`, by number): a field that
    differs is a correction made over what GBP has now. Commits. Returns how many corrections it added and the
    customers to look at: GBP changed them after our copy, and nothing says whether it changed that field."""
    clientes = db.execute(
        select(_T).where(_T.c.comp_id == COMP_ID, _T.c.cust_id.in_(list(filas)), editado_antes(corte)).with_for_update()
    ).all()
    vigentes = _vigentes(db, [c.cust_id for c in clientes])
    agregadas, a_revisar = 0, []
    for cliente in clientes:
        fila = filas[cliente.cust_id]
        previas = vigentes.get(cliente.cust_id, {})
        nuevas = 0
        for campo in CAMPOS_EDITABLES:
            nuestro, de_gbp = getattr(cliente, campo), _texto(fila[campo])
            if campo in previas:
                _sigue_vigente(db, previas[campo], de_gbp)
            elif _texto(nuestro) != de_gbp:
                db.add(ClienteCorreccion(cust_id=cliente.cust_id, campo=campo, valor=nuestro, valor_gbp=de_gbp))
                nuevas += 1
        agregadas += nuevas
        cambio = fila["cust_lastupdate"]
        if nuevas and cambio and cliente.cust_lastupdate and cambio > cliente.cust_lastupdate:
            a_revisar.append(cliente.cust_id)
        db.execute(
            update(_T)
            .where(_T.c.comp_id == COMP_ID, _T.c.cust_id == cliente.cust_id)
            .values(updated_at=_T.c.created_at)
        )
    db.commit()
    return agregadas, a_revisar
