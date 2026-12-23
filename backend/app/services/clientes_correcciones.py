"""Contact data of a GBP customer corrected in Pricing, field by field (`cliente_correcciones`).

Owner, 23/12: a correction stands while GBP keeps the value it had then; if GBP changes that field afterwards, the
newer one enters and the correction stays listed as replaced. `clientes_condicion_iva` follows the same rule for the
IVA condition.

GBP dates the customer, not each field, and we read it every few minutes: a change dated before our correction was
made before it, only not read yet, and the correction stands. If GBP changed that field before the correction and
another one after it, all between two reads, the field is taken as changed after: GBP's enters, and it is listed.

- `registrar`: what Clientes > Editar saves.
- `fusionar`: a GBP read about to be saved, with the corrections in force applied.
- `reconocer`: customers edited before this table existed. Nothing says which field was edited nor what GBP had, only
  that `tb_customer.updated_at` moved; the weekly full, which reads every customer, compares them with GBP once.

No sync nor edit moves `updated_at` any more: it is only that old mark, cleared once the customer is compared.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, Date, and_, case, cast, func, or_, select, update
from sqlalchemy.orm import Session

from app.core.constants import BUSINESS_TIMEZONE
from app.models.cliente_correccion import CAMPOS_EDITABLES, ClienteCorreccion
from app.models.tb_customer import TBCustomer
from app.models.usuario import Usuario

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


def registrar(
    db: Session, cliente: TBCustomer, cambios: dict[str, Any], usuario_id: int, corte: datetime, al_dia: bool
) -> None:
    """Saves the fields a user edited; one left as it was is not a correction. `cliente` is locked by the caller,
    which commits. `al_dia`: our copy holds what GBP has (`clientes_gbp_sync.copia_al_dia`)."""
    nuevos = {c: v for c, v in cambios.items() if _texto(v) != _texto(getattr(cliente, c))}
    if not nuevos:
        return
    clave = and_(_T.c.comp_id == cliente.comp_id, _T.c.cust_id == cliente.cust_id)
    if cliente.comp_id == COMP_ID:
        # What we hold is GBP's value, except before its first read or if it was already edited without a record.
        gbp_conocido = (
            al_dia and cliente.cust_lastupdate is not None and not db.scalar(select(editado_antes(corte)).where(clave))
        )
        vigentes = _vigentes(db, [cliente.cust_id]).get(cliente.cust_id, {})
        for campo, valor in nuevos.items():
            correccion = vigentes.get(campo)
            if correccion is None:
                correccion = ClienteCorreccion(
                    cust_id=cliente.cust_id,
                    campo=campo,
                    valor_gbp=_texto(getattr(cliente, campo)) if gbp_conocido else None,
                )
                db.add(correccion)
            correccion.valor, correccion.editado_por, correccion.editado_el = valor, usuario_id, func.now()
    db.execute(update(_T).where(clave).values(**nuevos, updated_at=_T.c.updated_at))


def fusionar(db: Session, filas: list[dict[str, Any]], corte: datetime) -> list[dict[str, Any]]:
    """The `tb_customer` rows of a GBP read with our corrections applied, and those GBP replaced closed. Locks the
    customers, so an edit saved meanwhile waits. Does not commit."""
    nuestros = {
        c.cust_id: c
        for c in db.execute(
            select(_T, editado_antes(corte).label("editado_antes"))
            .where(_T.c.comp_id == COMP_ID, _T.c.cust_id.in_([f["cust_id"] for f in filas if f["comp_id"] == COMP_ID]))
            .order_by(_T.c.cust_id)
            .with_for_update()
        )
    }
    vigentes = _vigentes(db, nuestros)
    fusionadas = []
    for fila in filas:
        nuestro = nuestros.get(fila["cust_id"]) if fila["comp_id"] == COMP_ID else None
        cambio = fila["cust_lastupdate"]
        if nuestro and cambio and (nuestro.cust_lastupdate is None or cambio > nuestro.cust_lastupdate):
            correcciones = vigentes.get(nuestro.cust_id, {})
            propios = {}
            for campo in CAMPOS_EDITABLES:
                correccion = correcciones.get(campo)
                # Edited without a record: nothing says which field, so all of them stay.
                if _sigue_vigente(db, correccion, _texto(fila[campo]), cambio) if correccion else nuestro.editado_antes:
                    propios[campo] = getattr(nuestro, campo)
            fila = fila | propios
        fusionadas.append(fila)
    db.flush()
    return fusionadas


def _sigue_vigente(db: Session, correccion: ClienteCorreccion, de_gbp: str, cambio: Optional[datetime]) -> bool:
    """Whether the correction stands over `de_gbp`, GBP's value in a customer it last changed on `cambio`."""
    if de_gbp == _texto(correccion.valor):
        db.delete(correccion)  # GBP has our value: nothing to correct
        return False
    conocido = correccion.valor_gbp
    # GBP writes Argentina's time.
    anterior = cambio is not None and cambio.replace(tzinfo=ZoneInfo(BUSINESS_TIMEZONE)) <= correccion.editado_el
    if conocido is None or conocido == de_gbp or anterior:
        correccion.valor_gbp = de_gbp
        return True
    if _texto(correccion.valor) == conocido:
        db.delete(correccion)  # someone had put GBP's value back
    else:
        correccion.valor_gbp_nuevo, correccion.reemplazada_el = de_gbp, func.now()
    return False


def reconocer(db: Session, filas: dict[int, dict[str, Any]], corte: datetime) -> tuple[int, list[int]]:
    """Fills in what GBP has (`filas`, its rows by number) where it was not known. For a correction, its `valor_gbp`.
    For a customer edited before corrections were kept, a field that differs is a correction made over what GBP has
    now. Before saving those rows. Commits. Returns how many corrections it added and the customers to look at: GBP
    changed them after our copy, and nothing says whether it changed that field."""
    sin_saber = (
        select(ClienteCorreccion.id)
        .where(
            ClienteCorreccion.cust_id == _T.c.cust_id,
            ClienteCorreccion.reemplazada_el.is_(None),
            ClienteCorreccion.valor_gbp.is_(None),
        )
        .exists()
    )
    clientes = db.execute(
        select(_T, editado_antes(corte).label("editado_antes"))
        .where(_T.c.comp_id == COMP_ID, _T.c.cust_id.in_(list(filas)), or_(editado_antes(corte), sin_saber))
        .order_by(_T.c.cust_id)
        .with_for_update()
    ).all()
    vigentes = _vigentes(db, [c.cust_id for c in clientes])
    agregadas, a_revisar = 0, []
    for cliente in clientes:
        fila = filas[cliente.cust_id]
        cambio = fila["cust_lastupdate"]
        previas = vigentes.get(cliente.cust_id, {})
        for correccion in previas.values():
            if correccion.valor_gbp is None:
                _sigue_vigente(db, correccion, _texto(fila[correccion.campo]), cambio)
        if not cliente.editado_antes:
            continue
        nuevas = [
            ClienteCorreccion(
                cust_id=cliente.cust_id,
                campo=campo,
                valor=getattr(cliente, campo),
                valor_gbp=_texto(fila[campo]),
                editado_el=cliente.updated_at,
            )
            for campo in CAMPOS_EDITABLES
            if campo not in previas and _texto(getattr(cliente, campo)) != _texto(fila[campo])
        ]
        db.add_all(nuevas)
        agregadas += len(nuevas)
        if nuevas and cambio and cliente.cust_lastupdate and cambio > cliente.cust_lastupdate:
            a_revisar.append(cliente.cust_id)
        db.execute(
            update(_T)
            .where(_T.c.comp_id == COMP_ID, _T.c.cust_id == cliente.cust_id)
            .values(updated_at=_T.c.created_at)
        )
    db.commit()
    return agregadas, a_revisar


def reemplazadas(db: Session, cust_id: int) -> list[dict[str, Any]]:
    """The corrections GBP replaced, newest first, for the customer's card."""
    filas = db.execute(
        select(
            ClienteCorreccion.campo,
            ClienteCorreccion.valor,
            ClienteCorreccion.valor_gbp_nuevo,
            ClienteCorreccion.editado_el,
            Usuario.nombre.label("editado_por"),
            ClienteCorreccion.reemplazada_el,
        )
        .outerjoin(Usuario, Usuario.id == ClienteCorreccion.editado_por)
        .where(ClienteCorreccion.cust_id == cust_id, ClienteCorreccion.reemplazada_el.is_not(None))
        .order_by(ClienteCorreccion.id.desc())
    )
    return [dict(f) for f in filas.mappings()]
