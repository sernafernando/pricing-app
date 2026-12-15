"""Print claims and the print log of Preparación → Etiquetas ML (etiquetas-preset-log-duplicada S2, S3).

A non-reprint print claims each shipment in `preparacion_impresion_envios` before downloading its label from ML. The
claim is an `INSERT ... ON CONFLICT` against the partial unique index on `shipment_id WHERE reimpresion = false`, never
a read-then-write check: two users or two clicks on the same shipment cannot both claim it, whatever the lag of the
ML ingestion sync that moves the shipment to `printed`.

A claim is `pendiente` while ML is downloading and `impreso` afterwards. "impreso" means the label bytes were
delivered to the client: the Zebra prints in the browser after the download. If the Zebra fails, the user uses
Reimprimir, which asks for confirmation and is logged with `reimpresion = true`; the server does nothing more in that
case. The claims of shipments ML did not return are deleted (they can be printed again), and so are all the pending
claims of a print whose ML call raised. A live print refreshes its pending claims before every ML call (`renovar`),
so a `pendiente` claim older than `RECLAMO_VENCIDO` belongs to a request that died mid-download: the next print takes
it over atomically. Every step after the claim acts only on the print's own claims: one it lost anyway is detected
when it closes (`cerrar`), and its label is not delivered.

None of these functions commit: the caller owns the transaction.
"""

import uuid
from datetime import date, datetime, time, timedelta
from typing import Iterable, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import and_, delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.constants import BUSINESS_TIMEZONE
from app.models.preparacion_impresion import IMPRESO, PENDIENTE, PreparacionImpresion, PreparacionImpresionEnvio
from app.models.usuario import Usuario

# A live print refreshes its pending claims before every ML call (`renovar`), and one ML call takes seconds (15 s at
# worst for a single retried shipment): a pending claim not refreshed for this long belongs to a dead request.
RECLAMO_VENCIDO = timedelta(minutes=2)

Envio = PreparacionImpresionEnvio


def reclamar(db: Session, impresion_id: uuid.UUID, shipment_ids: list[str], reimpresion: bool) -> list[str]:
    """Claim `shipment_ids` for print `impresion_id` as `pendiente`; returns the claimed ones, in the order asked.

    A reprint claims everything (its rows are outside the unique index). A non-reprint gets only the shipments with
    no non-reprint claim yet, or whose claim is a stale `pendiente` (taken over: it moves to this print); a live
    `pendiente` claim or an `impreso` one stays refused. Concurrent claims of the same shipment block on the index
    until the first transaction ends, so exactly one of them gets it. Rows are inserted sorted by shipment id, so two
    overlapping selections asked in different orders lock in the same order and never deadlock."""
    pedidos = list(dict.fromkeys(shipment_ids))
    if not pedidos:
        return []
    filas = [{"impresion_id": impresion_id, "shipment_id": sid, "reimpresion": reimpresion} for sid in sorted(pedidos)]
    stmt = insert(Envio).values(filas)
    if not reimpresion:
        stmt = stmt.on_conflict_do_update(
            index_elements=[Envio.shipment_id],
            # Same predicate text as the partial unique index, so Postgres infers it as the arbiter.
            index_where=text("reimpresion = false"),
            set_={"impresion_id": stmt.excluded.impresion_id, "estado": PENDIENTE, "claimed_at": func.now()},
            where=and_(Envio.estado == PENDIENTE, Envio.claimed_at < func.now() - RECLAMO_VENCIDO),
        )
    reclamados = set(db.execute(stmt.returning(Envio.shipment_id)).scalars())
    return [sid for sid in pedidos if sid in reclamados]


def _pendientes_propios(impresion_id: uuid.UUID, shipment_ids: Optional[list[str]] = None):
    """The ids of this print's own `pendiente` claims, locked in shipment id order (the order `reclamar` locks in)."""
    q = select(Envio.id).where(Envio.impresion_id == impresion_id, Envio.estado == PENDIENTE)
    if shipment_ids is not None:
        q = q.where(Envio.shipment_id.in_(shipment_ids))
    return q.order_by(Envio.shipment_id).with_for_update()


def renovar(db: Session, impresion_id: uuid.UUID) -> set[str]:
    """Heartbeat, before every ML call: refresh `claimed_at` of this print's pending claims, so a live print never
    looks abandoned; returns the shipments it still owns (a claim it lost is not among them)."""
    stmt = (
        update(Envio)
        .where(Envio.id.in_(_pendientes_propios(impresion_id)))
        .values(claimed_at=func.now())
        .returning(Envio.shipment_id)
    )
    return set(db.execute(stmt).scalars())


def cerrar(db: Session, impresion: PreparacionImpresion, impresos: list[str]) -> set[str]:
    """After the ML download: mark `impreso` only the claims this print still owns (its own, still `pendiente`) among
    what ML returned, delete the rest of its pending claims (printable again), and keep in the log what it printed.

    Returns the shipments ML returned whose claim this print lost: their labels must NOT be delivered (the print that
    took them over delivers them)."""
    propios: set[str] = set()
    if impresos:
        stmt = (
            update(Envio)
            .where(Envio.id.in_(_pendientes_propios(impresion.id, list(impresos))))
            .values(estado=IMPRESO)
            .returning(Envio.shipment_id)
        )
        propios = set(db.execute(stmt).scalars())
    liberar(db, impresion.id)
    impresion.impresos = [sid for sid in impresos if sid in propios]
    return {sid for sid in impresos if sid not in propios}


def liberar(db: Session, impresion_id: uuid.UUID) -> None:
    """Release (delete) this print's own claims that are still `pendiente`: never another print's, never `impreso`."""
    db.execute(delete(Envio).where(Envio.id.in_(_pendientes_propios(impresion_id))))


def reclamados_de(db: Session, shipment_ids: Iterable[str]) -> set[str]:
    """The shipments with any claim (printed by us, or being printed right now): they are not pending anymore."""
    ids = list(set(shipment_ids))
    if not ids:
        return set()
    return set(db.execute(select(Envio.shipment_id).where(Envio.shipment_id.in_(ids)).distinct()).scalars())


def _inicio_del_dia(dia: date) -> datetime:
    return datetime.combine(dia, time.min, tzinfo=ZoneInfo(BUSINESS_TIMEZONE))


def _como_dict(impresion: PreparacionImpresion, nombre: Optional[str]) -> dict:
    return {
        "id": impresion.id,
        "usuario": {"id": impresion.usuario_id, "nombre": nombre},
        "created_at": impresion.created_at,
        "modo": impresion.modo,
        "reimpresion": impresion.reimpresion,
        "tipo": impresion.tipo,
        "filtros": impresion.filtros,
        "fecha_envio": impresion.fecha_envio,
        "cantidad": len(impresion.impresos or []),
        "pedidos": len(impresion.shipment_ids or []),
    }


def _consulta(db: Session):
    return db.query(PreparacionImpresion, Usuario.nombre).outerjoin(
        Usuario, Usuario.id == PreparacionImpresion.usuario_id
    )


def listar(
    db: Session,
    usuario_id: Optional[int] = None,
    desde: Optional[date] = None,
    hasta: Optional[date] = None,
    limit: int = 100,
) -> list[dict]:
    """The print log, newest first; `desde` / `hasta` are business days in Argentina, both included."""
    q = _consulta(db)
    if usuario_id is not None:
        q = q.filter(PreparacionImpresion.usuario_id == usuario_id)
    if desde is not None:
        q = q.filter(PreparacionImpresion.created_at >= _inicio_del_dia(desde))
    if hasta is not None:
        q = q.filter(PreparacionImpresion.created_at < _inicio_del_dia(hasta + timedelta(days=1)))
    filas = q.order_by(PreparacionImpresion.created_at.desc(), PreparacionImpresion.id).limit(limit).all()
    return [_como_dict(impresion, nombre) for impresion, nombre in filas]


def detalle(db: Session, impresion_id: uuid.UUID) -> Optional[dict]:
    """One print with each asked shipment and whether ML printed it; None when it does not exist."""
    fila = _consulta(db).filter(PreparacionImpresion.id == impresion_id).first()
    if fila is None:
        return None
    impresion, nombre = fila
    impresos = set(impresion.impresos or [])
    resultado = _como_dict(impresion, nombre)
    resultado["envios"] = [
        {"shipment_id": sid, "impreso": sid in impresos, "reimpresion": impresion.reimpresion}
        for sid in impresion.shipment_ids or []
    ]
    return resultado
