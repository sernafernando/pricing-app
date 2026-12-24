"""
Flags the orders GBP no longer returns (`tb_sale_order_header.soh_borrado_en_gbp_at`). NEVER deletes.

LOGIC:
GBP is the source of truth for which orders are open. Every local order created in the last N days (default 180) is
compared with the (comp_id, bra_id, soh_id) set `scriptSaleOrderHeader fromDate/toDate` returns for that window:

- a local order GBP did not return gets `soh_borrado_en_gbp_at = now` (if not flagged yet);
- a flagged order GBP returns again is un-flagged (the 5-minute header sync also clears it when it upserts the order);
- if GBP's answer is empty or not a list, nothing is flagged nor un-flagged.

The order and its lines stay in the mirror: GBP purges old data for space, so "not returned" must never empty our copy
(owner, handoffs/pedidos-doblados-tarea.md L3 and L5 b). Readers treat a flagged order, and its lines, as gone.

Orders older than the window are never compared. An order that exists in history may still be open: it is never
flagged only because history has it.

USAGE:
    python -m app.scripts.sync_archived_orders [--dry-run] [--days 180]
"""

import argparse
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx

backend_dir = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_dir))

import logging

from typing import Optional

from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.models.sale_order_header import SaleOrderHeader
from app.scripts._single_run import record_failure, single_run, write_turn
from app.services.gbp.lectura import erp_rows

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

GBP_PARSER_URL = "http://localhost:8002/api/gbp-parser"


def fetch_erp_soh_ids(days: int = 180) -> set[tuple[int, int, int]]:
    """Obtiene el set de (comp_id, bra_id, soh_id) que existen en el ERP."""
    from_date = (date.today() - timedelta(days=days)).isoformat()
    to_date = (date.today() + timedelta(days=1)).isoformat()

    logger.info(f"Consultando ERP (scriptSaleOrderHeader, {days} dias)...")

    with httpx.Client(timeout=300.0) as client:
        response = client.get(
            GBP_PARSER_URL,
            params={
                "strScriptLabel": "scriptSaleOrderHeader",
                "fromDate": from_date,
                "toDate": to_date,
            },
        )
        response.raise_for_status()
        data = erp_rows(response.json())

    erp_ids = set()
    for record in data:
        comp_id = record.get("comp_id")
        bra_id = record.get("bra_id")
        soh_id = record.get("soh_id")
        if comp_id and bra_id and soh_id:
            erp_ids.add((comp_id, bra_id, soh_id))

    logger.info(f"ERP devolvio {len(erp_ids)} pedidos activos")
    return erp_ids


def archive_missing_orders(dry_run: bool = True, days: int = 180, db: Optional[Session] = None) -> dict:
    """
    Flags the local orders GBP no longer returns and un-flags those it returns again.

    1. Reads every (comp_id, bra_id, soh_id) GBP returns for the last `days` days.
    2. Compares with the local orders created in that window.
    3. Missing from GBP -> `soh_borrado_en_gbp_at = now`; flagged and returned again -> NULL. Never deletes.
    """
    erp_ids = fetch_erp_soh_ids(days)
    if not erp_ids:
        logger.warning("No se obtuvieron IDs del ERP, abortando por seguridad (nada marcado)")
        record_failure("pedidos archivados: el ERP no devolvió pedidos; no se marcó nada")
        return {"archivados": 0, "desmarcados": 0, "error": "Sin datos del ERP"}

    own_session = db is None
    db = db or SessionLocal()
    try:
        fecha_limite = datetime.combine(date.today() - timedelta(days=days), datetime.min.time())
        locales = (
            db.query(
                SaleOrderHeader.comp_id,
                SaleOrderHeader.bra_id,
                SaleOrderHeader.soh_id,
                SaleOrderHeader.ssos_id,
                SaleOrderHeader.soh_cd,
                SaleOrderHeader.soh_borrado_en_gbp_at,
            )
            # Older orders than the window are never compared
            .filter(SaleOrderHeader.soh_cd >= fecha_limite)
            .all()
        )
        presentes = {(r.comp_id, r.bra_id, r.soh_id) for r in locales if r.soh_borrado_en_gbp_at is None}
        marcados = {(r.comp_id, r.bra_id, r.soh_id) for r in locales if r.soh_borrado_en_gbp_at is not None}
        logger.info(f"DB local tiene {len(locales)} pedidos en el rango de {days} dias ({len(marcados)} ya marcados)")

        a_marcar = sorted(presentes - erp_ids)
        a_desmarcar = sorted(marcados & erp_ids)
        logger.info(f"Pedidos a marcar (en DB pero no en ERP): {len(a_marcar)}")
        logger.info(f"Pedidos a desmarcar (marcados que el ERP volvio a devolver): {len(a_desmarcar)}")

        por_clave = {(r.comp_id, r.bra_id, r.soh_id): r for r in locales}
        for comp_id, bra_id, soh_id in a_marcar[:10]:
            row = por_clave[(comp_id, bra_id, soh_id)]
            fecha = str(row.soh_cd)[:10] if row.soh_cd else "NULL"
            logger.info(f"  comp={comp_id} bra={bra_id} soh={soh_id} estado={row.ssos_id} fecha={fecha}")

        if dry_run:
            logger.info(f"[DRY RUN] Se marcarian {len(a_marcar)} y desmarcarian {len(a_desmarcar)} pedidos")
            return {"archivados": len(a_marcar), "desmarcados": len(a_desmarcar), "dry_run": True}

        db.commit()  # no transaction stays open while it waits for its turn
        ahora = datetime.now()
        with write_turn(SaleOrderHeader.__tablename__):
            for comp_id, bra_id, soh_id in a_marcar:
                _set_flag(db, comp_id, bra_id, soh_id, ahora)
            for comp_id, bra_id, soh_id in a_desmarcar:
                _set_flag(db, comp_id, bra_id, soh_id, None)
            db.commit()
        logger.info(f"Marcados: {len(a_marcar)}, desmarcados: {len(a_desmarcar)} pedidos (ninguno borrado)")
        return {"archivados": len(a_marcar), "desmarcados": len(a_desmarcar)}

    except Exception as e:
        logger.error(f"Error: {e}", exc_info=True)
        db.rollback()
        record_failure(f"pedidos archivados: {e}")
        return {"archivados": 0, "desmarcados": 0, "error": str(e)}
    finally:
        if own_session:
            db.close()


def _set_flag(db: Session, comp_id: int, bra_id: int, soh_id: int, value: Optional[datetime]) -> None:
    """Sets or clears `soh_borrado_en_gbp_at` of one order. Its lines are not touched."""
    db.query(SaleOrderHeader).filter(
        SaleOrderHeader.comp_id == comp_id,
        SaleOrderHeader.bra_id == bra_id,
        SaleOrderHeader.soh_id == soh_id,
    ).update({SaleOrderHeader.soh_borrado_en_gbp_at: value}, synchronize_session=False)


if __name__ == "__main__":
    with single_run(__file__):
        parser = argparse.ArgumentParser(description="Marcar (nunca borrar) pedidos que el ERP ya no devuelve")
        parser.add_argument("--dry-run", action="store_true", default=False, help="Solo mostrar que se haria")
        parser.add_argument("--days", type=int, default=180, help="Rango de dias a comparar (default: 180)")
        args = parser.parse_args()

        if not args.dry_run:
            logger.info("=== APLICANDO CAMBIOS ===")
        else:
            logger.info("=== DRY RUN ===")

        result = archive_missing_orders(dry_run=args.dry_run, days=args.days)
        logger.info(f"Resultado: {result}")
