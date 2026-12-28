"""The copies of the printed ML labels (`preparacion_etiqueta_copias`): split a print into its shipments, keep, read and
delete. Only `guardar_impresas` has a transaction of its own; for the rest the caller owns it. A label is never logged."""

import logging
import re
from datetime import datetime, timedelta
from typing import Iterable

from sqlalchemy import Engine, delete, func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.preparacion_etiqueta_copia import PreparacionEtiquetaCopia as Copia
from app.services.preparacion_etiquetas.zpl import ids_en_zpl

logger = logging.getLogger(__name__)

# A `^XA...^XZ` block with the line break after it.
_BLOQUE = re.compile(r".*?\^XZ\s*", re.DOTALL)


def separar(zpl: str) -> tuple[dict[str, str], int]:
    """The text of each shipment in what ML returned (joined in order, they are that same text), and how many labels name
    no shipment: those go in nobody's copy, because they may be another buyer's.

    A `^XA...^XZ` block that prints nothing (printer settings) goes with the label after it; whatever is left after
    the last label, with the last one."""
    copias: dict[str, str] = {}
    previo, ultimo, fin, sin_numero = "", None, 0, 0
    for bloque in _BLOQUE.finditer(zpl):
        fin = bloque.end()
        ids = ids_en_zpl(bloque.group())
        if not ids and "^FD" in bloque.group():
            sin_numero += 1
            continue
        previo += bloque.group()
        if ids:
            ultimo = min(ids)
            copias[ultimo] = copias.get(ultimo, "") + previo
            previo = ""
    if ultimo is not None:
        copias[ultimo] += previo + zpl[fin:]
    return copias, sin_numero


def guardar(db: Session, etiquetas: dict[str, str]) -> None:
    """Keep the label of each shipment, over the one it had. Sorted, so two prints lock the rows in the same order."""
    if not etiquetas:
        return
    stmt = insert(Copia).values([{"shipment_id": sid, "zpl": etiquetas[sid].encode()} for sid in sorted(etiquetas)])
    db.execute(
        stmt.on_conflict_do_update(
            index_elements=[Copia.shipment_id], set_={"zpl": stmt.excluded.zpl, "guardada_at": func.now()}
        )
    )


def guardar_impresas(engine: Engine, zpls: list[str], impresos: list[str]) -> None:
    """Keep the copy of each printed label, in its own short transaction. Nothing here may stop the print: a failure is
    logged by its type only, because a database error's text carries the label (the buyer's name and address)."""
    try:
        etiquetas: dict[str, str] = {}
        sin_numero = 0
        for texto in zpls:
            separadas, sueltas = separar(texto)
            etiquetas.update({sid: zpl for sid, zpl in separadas.items() if sid in impresos})
            sin_numero += sueltas
        if sin_numero:
            logger.warning("Etiquetas ML: %s etiquetas sin número de envío legible, sin copia", sin_numero)
        with Session(bind=engine) as corta:
            corta.execute(text("SET LOCAL lock_timeout = '3s'"))
            guardar(corta, etiquetas)
            corta.commit()
    except Exception as exc:
        logger.error("Etiquetas ML: no se pudo guardar la copia de %s: %s", impresos, type(exc).__name__)


def leer(db: Session, shipment_ids: Iterable[str]) -> dict[str, str]:
    """The copies there are of these shipments, in the order asked."""
    ids = list(dict.fromkeys(shipment_ids))
    if not ids:
        return {}
    filas = {
        sid: zpl.decode()
        for sid, zpl in db.execute(select(Copia.shipment_id, Copia.zpl).where(Copia.shipment_id.in_(ids)))
    }
    return {sid: filas[sid] for sid in ids if sid in filas}


def con_copia(db: Session, shipment_ids: Iterable[str]) -> set[str]:
    ids = list(set(shipment_ids))
    return set(db.execute(select(Copia.shipment_id).where(Copia.shipment_id.in_(ids))).scalars()) if ids else set()


def borrar_vencidas(db: Session, ahora: datetime, dias: int) -> int:
    return db.execute(delete(Copia).where(Copia.guardada_at < ahora - timedelta(days=dias))).rowcount
