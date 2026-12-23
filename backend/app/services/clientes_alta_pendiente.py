"""A customer create whose GBP outcome is unknown, resolved by a person from "Nuevo cliente" (review #2829 R5-1).

The `odoo.clientes` worker settles most of them alone; it stops when GBP has several customers with the document, or
one Pricing already holds. Until then the document stays blocked. Here a person with `clientes.crear`:
- `revisar`: sees the customers GBP has with that document, by the same LIVE read the worker does. Changes nothing;
- `resolver`: links one of them, or releases the document. GBP is read again at that moment, so nothing is decided on
  what the screen showed. Linking needs the chosen number to be in that read; it saves the customer as the create would
  have (`agregar_cliente`), or only closes the claim when Pricing already holds it. Releasing needs GBP to answer, OK,
  that it has none, that GBP never gave this create a number (`clientes_alta.numero_gbp`: then the customer exists,
  only that number can be linked, and the document is never released), and `PLAZO_AUSENCIA` since the claim (the
  worker's rule: GBP may still be finishing the create).

GBP is only read, never written. A read that fails or answers an error row decides nothing (503). The claim is locked
and compared by its creation time after the read, so a claim renewed meanwhile is never settled with an old answer.
Each resolution is audited in the same commit.
"""

from __future__ import annotations

import logging
import math
from datetime import datetime
from typing import Any, Optional

from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.database import release_connection
from app.models.auditoria import Auditoria, TipoAccion, de_entidad
from app.models.odoo_cliente import AltaClienteEnCurso, OdooCliente
from app.services import clientes_alta, whatsapp_alta
from app.services.clientes_alta import AltaError
from app.services.odoo import clientes as partner

logger = logging.getLogger(__name__)

MENSAJE_SIN_PENDIENTE = "Ya no hay un alta por confirmar de ese documento. Buscalo de nuevo."
MENSAJE_SIN_LECTURA = "GBP no respondió bien, así que no se cambió nada. Probá de nuevo en unos minutos."


def hay_pendiente(db: Session, documento: str) -> bool:
    """Whether an earlier create of this document is waiting to be confirmed."""
    reclamo = db.get(AltaClienteEnCurso, documento)
    return reclamo is not None and not clientes_alta.en_curso(reclamo)


def del_chat(db: Session, chat_id: int) -> Optional[dict[str, Any]]:
    """The create still going on for this chat's number, from any of our lines: who is creating it and its state."""
    reclamo = whatsapp_alta.reclamo_del_numero(db, chat_id)
    if reclamo is None:
        return None
    return {
        "documento_tipo": (reclamo.datos or {}).get("documento_tipo"),
        "documento": reclamo.documento,
        "estado": "en_curso" if clientes_alta.en_curso(reclamo) else "por_confirmar",
        "creado_por": clientes_alta.nombre_creador(db, reclamo),
        "creado_el": clientes_alta.como_utc(reclamo.creado_el),
    }


def _exigir(reclamo: Optional[AltaClienteEnCurso]) -> AltaClienteEnCurso:
    if reclamo is None:
        raise AltaError(404, "alta_no_pendiente", MENSAJE_SIN_PENDIENTE)
    if clientes_alta.en_curso(reclamo):
        raise AltaError(409, "alta_en_curso", clientes_alta.MENSAJE_EN_CURSO)
    return reclamo


async def _leer(db: Session, documento: str) -> tuple[datetime, Optional[int], dict[int, dict[str, Any]]]:
    """The claim's creation time, the number GBP gave it (if known) and GBP's customers it can be linked to, read live
    with no transaction open."""
    reclamo = _exigir(db.get(AltaClienteEnCurso, documento))
    creado_el, numero = reclamo.creado_el, clientes_alta.numero_gbp(reclamo)
    release_connection(db)
    try:
        encontrados = await clientes_alta.leer_gbp_por_documento(documento, creado_el)
        return creado_el, numero, clientes_alta.solo_el_creado(reclamo, encontrados)
    except Exception as error:  # noqa: BLE001 - any failure means GBP did not answer
        logger.warning("clientes.alta: GBP check of a pending create failed (%s)", type(error).__name__)
        raise AltaError(503, "gbp_sin_lectura", MENSAJE_SIN_LECTURA) from error


def _minutos_para_liberar(creado_el: datetime) -> int:
    falta = clientes_alta.como_utc(creado_el) + clientes_alta.PLAZO_AUSENCIA - clientes_alta.ahora_utc()
    return max(0, math.ceil(falta.total_seconds() / 60))


async def revisar(db: Session, documento: str) -> dict[str, Any]:
    """What GBP has with the document of a pending create, and whether it can be released."""
    creado_el, numero, encontrados = await _leer(db, documento)
    en_pricing: set[int] = set()
    if encontrados:
        filas = db.query(OdooCliente.pricing_cust_id).filter(OdooCliente.pricing_cust_id.in_(encontrados))
        en_pricing = {int(cust_id) for (cust_id,) in filas}
    minutos = _minutos_para_liberar(creado_el)
    return {
        "documento": documento,
        "coincidencias": [
            {"cust_id": cust_id, "nombre": encontrados[cust_id].get("cust_name"), "en_pricing": cust_id in en_pricing}
            for cust_id in sorted(encontrados)
        ],
        "puede_liberar": numero is None and not encontrados and minutos == 0,
        "minutos_para_liberar": minutos,
        "cust_id_gbp": numero,
    }


def _auditar(
    db: Session, tipo: TipoAccion, entidad_id: int, usuario_id: int, reclamo: AltaClienteEnCurso, cust_id: Optional[int]
) -> None:
    db.add(
        Auditoria(
            **de_entidad(tipo, entidad_id),
            usuario_id=usuario_id,
            tipo_accion=tipo,
            valores_anteriores={
                "estado": reclamo.estado,
                "creado_el": clientes_alta.como_utc(reclamo.creado_el).isoformat(),
                "creado_por_usuario_id": reclamo.creado_por_usuario_id,
                "ultimo_error": reclamo.ultimo_error,
            },
            valores_nuevos={"documento": reclamo.documento, "cust_id": cust_id},
        )
    )


def _vincular(db: Session, reclamo: AltaClienteEnCurso, cust_id: int, usuario_id: int) -> dict[str, Any]:
    _auditar(db, TipoAccion.CLIENTE_ALTA_VINCULADA, cust_id, usuario_id, reclamo, cust_id)
    documento = reclamo.documento
    fila = db.get(OdooCliente, cust_id)
    if fila is not None:
        db.delete(reclamo)
    else:
        alta = clientes_alta.alta_del_reclamo(reclamo)
        creador = reclamo.creado_por_usuario_id
        fila = clientes_alta.agregar_cliente(db, alta, cust_id, creador, clientes_alta.ahora_utc())
        partner.notificar(db)
        db.flush()  # SessionLocal has autoflush off: the column defaults of the answer (odoo_estado) are set here
    return {"cust_id": cust_id, "nombre": fila.nombre, "documento": documento, "odoo_estado": fila.odoo_estado}


async def resolver(db: Session, documento: str, accion: str, cust_id: Optional[int], usuario_id: int) -> dict[str, Any]:
    """Link (`vincular`) or release (`liberar`) a pending create, on a fresh GBP read. Raises `AltaError`."""
    creado_el, numero, encontrados = await _leer(db, documento)
    if accion == "vincular" and cust_id not in encontrados:
        raise AltaError(409, "cliente_no_coincide", "GBP no tiene ese cliente con este documento. Revisalo de nuevo.")
    if accion == "liberar":
        if encontrados:
            raise AltaError(409, "existe_en_gbp", "GBP ya tiene un cliente con este documento: vinculalo.")
        if numero is not None:
            raise AltaError(
                409, "creado_en_gbp", f"GBP creó este cliente con el número {numero}: el documento no se puede liberar."
            )
        minutos = _minutos_para_liberar(creado_el)
        if minutos:
            raise AltaError(
                409, "liberar_muy_pronto", f"GBP todavía puede estar creándolo. Probá de nuevo en {minutos} min."
            )

    try:
        reclamo = (
            db.query(AltaClienteEnCurso)
            .filter(AltaClienteEnCurso.documento == documento)
            .populate_existing()
            .with_for_update()
            .first()
        )
        if reclamo is not None and (reclamo.creado_el, clientes_alta.numero_gbp(reclamo)) != (creado_el, numero):
            reclamo = None  # taken again, or given its GBP number, while GBP was read: this answer is not about it
        reclamo = _exigir(reclamo)
        # The chat it was created from is linked as its creator would have.
        chat_id, creador = clientes_alta.chat_del_reclamo(reclamo), reclamo.creado_por_usuario_id
        cliente = None
        if accion == "vincular":
            cliente = _vincular(db, reclamo, cust_id, usuario_id)
            cliente["chat_vinculado"] = whatsapp_alta.vincular_chat(db, chat_id, cust_id, creador or usuario_id)
        else:
            _auditar(db, TipoAccion.CLIENTE_ALTA_LIBERADA, int(documento), usuario_id, reclamo, None)
            db.delete(reclamo)
        db.commit()
    except AltaError:
        db.rollback()
        raise
    except Exception as error:  # noqa: BLE001 - nothing was saved: the claim is still there
        db.rollback()
        logger.error("clientes.alta: pending create not resolved (%s, %s)", accion, type(error).__name__)
        raise AltaError(
            500, "resolucion_fallida", "No se pudo guardar. El alta sigue pendiente: probá de nuevo en unos minutos."
        ) from error
    if cliente is not None:
        await run_in_threadpool(whatsapp_alta.avisar_vinculo, db, cliente["chat_vinculado"])
    logger.info("clientes.alta: pending create resolved by user %s (%s, cust_id %s)", usuario_id, accion, cust_id)
    return {"resultado": "vinculado" if accion == "vincular" else "liberado", "cliente": cliente}
