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
from app.services.preparacion_etiquetas.zpl import ETIQUETA, ids_en_zpl

logger = logging.getLogger(__name__)

# A block of printer settings and nothing else: only these commands, with short plain arguments. Anything unknown could
# print something, so it does not count as settings.
_AJUSTES = re.compile(
    r"\s*\^XA\s*(?:[\^~](?:MC|CI|PW|LL|LH|LT|LS|LR|PR|MD|SD|MM|MN|MT|MU|PO|PM|PQ|JM|JU|JZ|CF|FW)[A-Z0-9,.+-]{0,15}\s*)*\^XZ\s*"
)
# What may come before a label's own `^XA`: nothing, or the graphics it uses (`~DG`, `~DY`).
_GRAFICOS = re.compile(r"\s*(?:~D[GY][^\^~]*)*")


def _envio_de(bloque: str) -> str | None:
    """The shipment a block is of, only when it is whole and names a single one: a label cut before its `^XZ` runs into
    the next one, and that text has two buyers."""
    ids = ids_en_zpl(bloque)
    antes, *etiquetas = re.split(r"\^XA", bloque, flags=re.IGNORECASE)
    entera = len(etiquetas) == 1 and _GRAFICOS.fullmatch(antes)
    return ids.pop() if entera and len(ids) == 1 else None


def separar(zpl: str) -> tuple[dict[str, str], int]:
    """The text of each shipment in what ML returned, and how many pieces are left out of every copy.

    A copy with another buyer's label is the worst case, so in doubt there is no copy: a piece goes in only if it is a
    whole label that names one shipment (`_envio_de`), or plain printer settings. ML sends each label with its settings
    block BEHIND it (seen in real files, 28/12), so settings go with the label before them; the ones at the start, with
    the first. When nothing is left out, the copies joined in order are the same text ML gave."""
    copias: dict[str, str] = {}
    inicio, fin, dudosas = "", 0, 0
    # The shipment the next settings are of: None before the first label, "" after a piece left out.
    actual: str | None = None
    for encontrado in ETIQUETA.finditer(zpl):
        fin = encontrado.end()
        bloque = encontrado.group()
        if _AJUSTES.fullmatch(bloque):
            if actual is None:
                inicio += bloque
            elif actual:
                copias[actual] += bloque
        elif envio := _envio_de(bloque):
            copias[envio] = copias.get(envio, "") + inicio + bloque
            inicio, actual = "", envio
        else:
            dudosas += 1
            inicio, actual = "", ""
    resto = zpl[fin:]
    if resto.strip():
        dudosas += 1
    elif actual:
        copias[actual] += resto
    return copias, dudosas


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
        dudosas = 0
        for texto in zpls:
            separadas, sueltas = separar(texto)
            etiquetas.update({sid: zpl for sid, zpl in separadas.items() if sid in impresos})
            dudosas += sueltas
        if dudosas:
            logger.warning("Etiquetas ML: %s etiquetas sin número de envío legible o cortadas, sin copia", dudosas)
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
