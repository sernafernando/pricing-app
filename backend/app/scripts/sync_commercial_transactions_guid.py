"""
Sync de commercial transactions usando GUID Approach.

Este script implementa el enfoque GUID para tb_commercial_transactions:
1. Traer transacciones del período (ej: último mes)
2. Comparar con ct_guid para detectar cambios
3. Si GUID existe → UPDATE
4. Si GUID no existe → INSERT
5. Detecta AMBOS: inserts Y updates
6. Marca `borrado_en_gbp_at` (NUNCA borra) en los comprobantes de venta que GBP dejó de devolver; ver
   `marcar_borrados_en_gbp`. Un comprobante que GBP vuelve a devolver queda desmarcado en el UPDATE.

Ejecutar:
    python -m app.scripts.sync_commercial_transactions_guid
    python -m app.scripts.sync_commercial_transactions_guid --days 30
    # Read-only: what the flag would set/clear per day, GBP read one day at a time, nothing written
    python -m app.scripts.sync_commercial_transactions_guid --dry-run --from-date 2025-11-01 --to-date 2026-12-02
"""

import sys
from pathlib import Path

backend_dir = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_dir))

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
import httpx
from sqlalchemy.orm import Session
from sqlalchemy import and_, text
from app.core.database import SessionLocal
from app.models.commercial_transaction import CommercialTransaction
from app.scripts._single_run import record_failure, record_rows, single_run
from app.services.gbp.lectura import DIAS_SIEMPRE_CON_DATOS, erp_rows
from app.services.ct_cabecera_gbp import cabecera_desde_gbp, insertar_si_falta
import logging
from uuid import UUID

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

# URL del gbp-parser
WORKER_URL = "http://localhost:8002/api/gbp-parser"

# The sale documents the ventas readers count (Fc/Nd +1, Nc -1: `SD_VENTAS + SD_DEVOLUCIONES` of ventas_fuera_ml.py):
# the only ones judged by absence. Receipts, purchases and the rest are never flagged.
SD_COMPROBANTES_VENTA = (1, 4, 21, 56, 3, 6, 23, 66)

# Study §7.8 guard: a run that would flag more than this share of a day's sale documents flags nothing that day.
TOPE_BORRADOS_POR_DIA = 0.20


def parse_datetime(value: Any) -> datetime | None:
    """Parsea un valor de fecha/hora desde el ERP."""
    if not value:
        return None
    try:
        if "T" in str(value):
            return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        else:
            return datetime.strptime(str(value), "%m/%d/%Y %I:%M:%S %p")
    except (ValueError, TypeError, AttributeError) as e:
        logger.warning(f"Error parseando datetime '{value}': {e}")
        return None


def parse_bool(value: Any) -> bool | None:
    """Parsea un valor booleano desde el ERP."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.lower() in ("true", "1", "yes")
    return bool(value)


def parse_decimal(value: Any) -> float | None:
    """Parsea un valor decimal desde el ERP."""
    if value is None:
        return None
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


def parse_int(value: Any) -> int | None:
    """Parsea un valor entero desde el ERP."""
    if value is None:
        return None
    try:
        return int(value)
    except (ValueError, TypeError):
        return None


def parse_uuid(value: Any) -> UUID | None:
    """Parsea un UUID desde el ERP."""
    if not value:
        return None
    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError) as e:
        logger.warning(f"Error parseando UUID '{value}': {e}")
        return None


def _notificar_admin_catalogo_vacio(db: Session, *, mensaje: str) -> None:
    """Crea 1 Notificacion para cada usuario autorizado a gestionar compras
    cuando el catálogo `tb_sale_document` está vacío y abortamos el hook de
    matching.

    Defensivo: cualquier fallo acá se loggea y se traga. NO debe tumbar
    el sync aunque falle el sistema de notificaciones.

    Commitea su propia transacción.

    Sub-batch 2: migrado del fan-out manual por rol (ADMIN+SUPERADMIN) al
    helper unificado `crear_notificaciones_para_permisos` que resuelve
    destinatarios por permiso efectivo (rol base + overrides). Esto
    respeta el principio de granularidad del sistema híbrido.
    """
    from app.models.notificacion import SeveridadNotificacion  # noqa: PLC0415
    from app.services.notificacion_service import (  # noqa: PLC0415
        crear_notificaciones_para_permisos,
    )

    notifs = crear_notificaciones_para_permisos(
        db,
        permisos_requeridos=["administracion.gestionar_ordenes_compra"],
        tipo="compras_catalogo_vacio",
        mensaje=mensaje,
        severidad=SeveridadNotificacion.CRITICAL,
    )
    db.commit()
    logger.warning(
        "[compras.matching] Notificación enviada a %d destinatario(s): catálogo vacío",
        len(notifs),
    )


async def _leer_gbp(fecha_desde: datetime, fecha_hasta: datetime) -> list[dict]:
    """`scriptCommercial` for [fecha_desde, fecha_hasta] through the gbp-parser. An empty answer is `[]`."""
    async with httpx.AsyncClient(timeout=300.0) as client:  # 5 min timeout
        response = await client.get(
            WORKER_URL,
            params={
                "strScriptLabel": "scriptCommercial",
                "fromDate": fecha_desde.strftime("%Y-%m-%d %H:%M:%S"),
                "toDate": fecha_hasta.strftime("%Y-%m-%d %H:%M:%S"),
            },
        )
        response.raise_for_status()
        ventana = (fecha_hasta - fecha_desde).days
        data = erp_rows(response.json(), always_has_data=ventana >= DIAS_SIEMPRE_CON_DATOS)
    return data


@dataclass
class DiaBorrados:
    """What the flag does to one day: `marcar` gets `borrado_en_gbp_at`, `desmarcar` gets it cleared."""

    dia: date
    locales: int
    marcar: list[int] = field(default_factory=list)
    desmarcar: list[int] = field(default_factory=list)
    bloqueado: bool = False


def _dias_cubiertos(fecha_desde: datetime, fecha_hasta: datetime) -> list[date]:
    """The days wholly inside [fecha_desde, fecha_hasta]: a day cut by the window is not judged."""
    dia = fecha_desde.date() if fecha_desde.time() == datetime.min.time() else fecha_desde.date() + timedelta(days=1)
    dias = []
    while datetime.combine(dia, datetime.max.time()).replace(microsecond=0) <= fecha_hasta:
        dias.append(dia)
        dia += timedelta(days=1)
    return dias


def _tiene_flag(db: Session) -> bool:
    """False before the migration (a dry-run in prod): every local document then counts as not flagged."""
    # Through the session, so a dry-run asks inside its READ ONLY transaction
    fila = db.execute(
        text(
            "SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema()"
            " AND table_name = 'tb_commercial_transactions' AND column_name = 'borrado_en_gbp_at'"
        )
    ).first()
    return fila is not None


def decidir_borrados_en_gbp(
    db: Session, data: list[dict], fecha_desde: datetime, fecha_hasta: datetime, ultimo_devuelto: int | None = None
) -> list[DiaBorrados]:
    """Per day of the run, the local sale documents GBP's answer `data` no longer holds. Reads only.

    Study §7.2/§7.8 (owner: "si empezamos a borrar cosas que no devuelve vamos a vaciar por error nuestras copias"):
    - only days wholly inside the run's window, and only a day GBP answered with at least one row in `data`;
    - only sale documents (`SD_COMPROBANTES_VENTA`) not newer than the newest one GBP returned: a header the
      incremental sync inserted after GBP answered is not judged;
    - if more than `TOPE_BORRADOS_POR_DIA` of a day's sale documents would be flagged, nothing is flagged that day;
    - a flagged document GBP returned again goes to `desmarcar`.

    `ultimo_devuelto`: the newest `ct_transaction` GBP returned, when `data` is only part of the answer (the dry-run
    reads one day at a time); default: the newest in `data`.
    """
    devueltos: set[int] = set()
    dias_con_filas: set[date] = set()
    for record in data:
        ct = parse_int(record.get("ct_transaction"))
        fecha = parse_datetime(record.get("ct_date"))
        if ct:
            devueltos.add(ct)
        if fecha:
            dias_con_filas.add(fecha.date())
    dias = [d for d in _dias_cubiertos(fecha_desde, fecha_hasta) if d in dias_con_filas]
    if not dias or not devueltos:
        return []
    ultimo_devuelto = ultimo_devuelto or max(devueltos)

    flag = "borrado_en_gbp_at" if _tiene_flag(db) else "NULL::timestamp"
    filas = db.execute(
        text(
            f"SELECT ct_transaction, ct_date::date AS dia, {flag} AS flag FROM tb_commercial_transactions"
            " WHERE ct_date >= :desde AND ct_date < :hasta AND sd_id = ANY(:sd)"
        ),
        {"desde": min(dias), "hasta": max(dias) + timedelta(days=1), "sd": list(SD_COMPROBANTES_VENTA)},
    ).all()

    resultado = []
    for dia in dias:
        del_dia = [f for f in filas if f.dia == dia]
        decision = DiaBorrados(dia=dia, locales=len(del_dia))
        decision.marcar = sorted(
            f.ct_transaction
            for f in del_dia
            if f.flag is None and f.ct_transaction not in devueltos and f.ct_transaction <= ultimo_devuelto
        )
        decision.desmarcar = sorted(
            f.ct_transaction for f in del_dia if f.flag is not None and f.ct_transaction in devueltos
        )
        if len(decision.marcar) > TOPE_BORRADOS_POR_DIA * len(del_dia):
            logger.warning(
                "[borrado_en_gbp] %s: GBP no devuelve %d/%d comprobantes de venta (> %d%%): no se marca nada ese dia",
                dia.isoformat(),
                len(decision.marcar),
                len(del_dia),
                int(TOPE_BORRADOS_POR_DIA * 100),
            )
            decision.bloqueado = True
            decision.marcar = []
        resultado.append(decision)
    return resultado


def marcar_borrados_en_gbp(db: Session, data: list[dict], fecha_desde: datetime, fecha_hasta: datetime) -> int:
    """Sets `borrado_en_gbp_at` on what `decidir_borrados_en_gbp` decided and commits. NEVER deletes a row.

    Clearing happens in the sync's UPDATE of every document GBP returns (any day), this only covers the window."""
    ahora = datetime.now()
    marcados = 0
    for decision in decidir_borrados_en_gbp(db, data, fecha_desde, fecha_hasta):
        for cts, valor in ((decision.marcar, ahora), (decision.desmarcar, None)):
            if cts:
                db.query(CommercialTransaction).filter(CommercialTransaction.ct_transaction.in_(cts)).update(
                    {CommercialTransaction.borrado_en_gbp_at: valor}, synchronize_session=False
                )
        if decision.marcar:
            logger.info("[borrado_en_gbp] %s: marcados %s", decision.dia.isoformat(), decision.marcar)
        marcados += len(decision.marcar)
    db.commit()
    return marcados


async def simular_borrados_en_gbp(db: Session, desde: date, hasta: date) -> list[DiaBorrados]:
    """Dry-run of the flag: reads GBP one day at a time from `desde` to `hasta`, then decides each day like a run
    covering it whose window ends at `hasta` (the newest document returned in the whole range bounds what is judged,
    as today's newest does in a real run). Never writes: every transaction is `READ ONLY` and rolled back. A day GBP
    failed to answer is logged and skipped."""
    respuestas: list[tuple[datetime, datetime, list[dict]]] = []
    dia = desde
    while dia <= hasta:
        inicio = datetime.combine(dia, datetime.min.time())
        fin = datetime.combine(dia, datetime.max.time()).replace(microsecond=0)
        try:
            data = await _leer_gbp(inicio, fin)
            # only what the decision reads, so a long range stays small in memory
            respuestas.append((inicio, fin, [{k: r.get(k) for k in ("ct_transaction", "ct_date")} for r in data]))
        except (httpx.HTTPError, ValueError) as e:
            logger.error("[borrado_en_gbp] %s: GBP fallo, dia omitido: %s", dia.isoformat(), e)
        dia += timedelta(days=1)
    devueltos = [parse_int(r["ct_transaction"]) or 0 for _, _, data in respuestas for r in data]
    ultimo_devuelto = max(devueltos, default=None)

    resultado = []
    for inicio, fin, data in respuestas:
        try:
            db.rollback()
            db.execute(text("SET TRANSACTION READ ONLY"))
            resultado.extend(decidir_borrados_en_gbp(db, data, inicio, fin, ultimo_devuelto=ultimo_devuelto))
        finally:
            db.rollback()
    return resultado


def imprimir_simulacion(db: Session, dias: list[DiaBorrados]) -> None:
    """Prints the dry-run: one TSV line per document it would flag (`MARCAR`) or clear (`DESMARCAR`), one per day the
    guard blocked (`BLOQUEADO`), and the totals. Reads only. No customer names."""
    cts = sorted({ct for d in dias for ct in d.marcar + d.desmarcar})
    detalle = {}
    if cts:
        db.rollback()
        db.execute(text("SET TRANSACTION READ ONLY"))
        detalle = {
            r.ct_transaction: r
            for r in db.execute(
                text(
                    "SELECT tct.ct_transaction, tct.ct_date, tct.df_id, tct.sd_id, tct.ct_kindof, tct.ct_pointofsale,"
                    " tct.ct_docnumber, tct.sm_id, tct.ct_total, tct.ct_iscancelled,"
                    " (SELECT count(*) FROM tb_item_transactions tit WHERE tit.ct_transaction = tct.ct_transaction)"
                    " AS lineas,"
                    " (SELECT sum(m.monto_total * m.signo) FROM ventas_fuera_ml_metricas m"
                    " WHERE m.ct_transaction = tct.ct_transaction) AS metricas_fuera,"
                    " (SELECT sum(t.monto_total * t.signo) FROM ventas_tienda_nube_metricas t"
                    " WHERE t.ct_transaction = tct.ct_transaction) AS metricas_tn"
                    " FROM tb_commercial_transactions tct WHERE tct.ct_transaction = ANY(:cts)"
                ),
                {"cts": cts},
            )
        }
        db.rollback()
    print(
        "accion\tct\tfecha\tdf_id\tsd_id\tletra\tpto_venta\tnumero\tsm_id\tct_total\tct_iscancelled\tlineas"
        "\tmetricas_fuera\tmetricas_tn"
    )
    for d in dias:
        if d.bloqueado:
            print(f"BLOQUEADO\t\t{d.dia.isoformat()}\t\t\t\t\t\t\t\t\t{d.locales}")
        for accion, lista in (("MARCAR", d.marcar), ("DESMARCAR", d.desmarcar)):
            for ct in lista:
                r = detalle.get(ct)
                campos = (
                    [r.ct_date, r.df_id, r.sd_id, r.ct_kindof, r.ct_pointofsale, r.ct_docnumber, r.sm_id, r.ct_total]
                    + [r.ct_iscancelled, r.lineas, r.metricas_fuera, r.metricas_tn]
                    if r
                    else []
                )
                print("\t".join([accion, str(ct)] + ["" if c is None else str(c) for c in campos]))
    marcar = sum(len(d.marcar) for d in dias)
    print(
        f"TOTAL\tdias={len(dias)}\tmarcar={marcar}\tdesmarcar={sum(len(d.desmarcar) for d in dias)}"
        f"\tbloqueados={sum(d.bloqueado for d in dias)}"
    )


async def sync_commercial_transactions_guid(
    db: Session, days: int = 30, fecha_desde: datetime = None, fecha_hasta: datetime = None
) -> dict[str, int | str]:
    """
    Sincroniza commercial transactions usando enfoque GUID.

    Implementa el GUID approach para tb_commercial_transactions:
    1. Traer transacciones de los últimos X días
    2. Comparar con ct_guid en DB
    3. Si GUID existe y es diferente → UPDATE
    4. Si GUID no existe → INSERT

    Args:
        db: Sesión de base de datos
        days: Días hacia atrás para traer (default 30)

    Returns:
        dict: {"nuevos": int, "actualizados": int, "error": str (optional)}
    """
    try:
        # 1. Calcular rango de fechas
        if fecha_desde and fecha_hasta:
            # Usar rango específico
            pass
        else:
            # Usar days - siempre días completos (00:00:00 a 23:59:59)
            hoy = datetime.now().date()
            fecha_hasta = datetime.combine(hoy, datetime.max.time()).replace(microsecond=0)  # Hoy 23:59:59
            fecha_desde = datetime.combine(hoy - timedelta(days=days), datetime.min.time())  # N días atrás 00:00:00

        fecha_desde_str = fecha_desde.strftime("%Y-%m-%d %H:%M:%S")
        fecha_hasta_str = fecha_hasta.strftime("%Y-%m-%d %H:%M:%S")

        logger.info(f"🏢 Commercial Transactions: {fecha_desde_str} hasta {fecha_hasta_str}")

        # 2. Consultar ERP
        data = await _leer_gbp(fecha_desde, fecha_hasta)

        # 3. Validar respuesta (vacía: nada que sincronizar ni marcar)
        if not data:
            logger.info("✓ (sin transacciones en el período)")
            return {"nuevos": 0, "actualizados": 0}

        logger.info(f"Recibidas {len(data)} transacciones del ERP")

        # 4. Bulk fetch - Traer todos los GUIDs existentes de una vez (evita N+1)
        incoming_guids = []
        for record in data:
            guid = parse_uuid(record.get("ct_guid"))
            if guid:
                incoming_guids.append(guid)

        logger.info(f"Consultando {len(incoming_guids)} GUIDs en DB...")
        existing_records = (
            db.query(CommercialTransaction).filter(CommercialTransaction.ct_guid.in_(incoming_guids)).all()
        )

        # Crear mapa GUID → registro para lookup O(1)
        existing_map = {str(record.ct_guid): record for record in existing_records}
        logger.info(f"Encontrados {len(existing_map)} registros existentes en DB")

        nuevos = 0
        actualizados = 0
        errores = 0
        cts_synced: list[int] = []  # IDs procesados para el hook de matching (F3)

        # 5. Procesar transacciones
        # Ascending, as every writer of this table: two jobs never wait for each other.
        for record in sorted(data, key=lambda r: parse_int(r.get("ct_transaction")) or 0):
            try:
                ct_transaction = parse_int(record.get("ct_transaction"))
                ct_guid = parse_uuid(record.get("ct_guid"))

                if not ct_transaction:
                    logger.warning(f"Registro sin ct_transaction: {record}")
                    errores += 1
                    continue

                if not ct_guid:
                    logger.warning(f"Registro sin ct_guid (ct_transaction={ct_transaction})")
                    errores += 1
                    continue

                # 5. Buscar en el mapa (O(1) lookup, no query a DB)
                existente = existing_map.get(str(ct_guid))

                # 6. Preparar datos
                datos = {
                    "comp_id": parse_int(record.get("comp_id")),
                    "bra_id": parse_int(record.get("bra_id")),
                    "ct_transaction": ct_transaction,
                    "ct_pointOfSale": parse_int(record.get("ct_pointOfSale")),
                    "ct_kindOf": record.get("ct_kindOf"),
                    "ct_docNumber": record.get("ct_docNumber"),
                    # Fechas
                    "ct_date": parse_datetime(record.get("ct_date")),
                    "ct_taxDate": parse_datetime(record.get("ct_taxDate")),
                    "ct_payDate": parse_datetime(record.get("ct_payDate")),
                    "ct_deliveryDate": parse_datetime(record.get("ct_deliveryDate")),
                    "ct_processingDate": parse_datetime(record.get("ct_processingDate")),
                    "ct_lastPayDate": parse_datetime(record.get("ct_lastPayDate")),
                    "ct_cd": parse_datetime(record.get("ct_cd")),
                    # Relaciones
                    "supp_id": parse_int(record.get("supp_id")),
                    "cust_id": parse_int(record.get("cust_id")),
                    "cust_id_related": parse_int(record.get("cust_id_related")),
                    "cust_id_guarantor": parse_int(record.get("cust_id_guarantor")),
                    "custf_id": parse_int(record.get("custf_id")),
                    "ba_id": parse_int(record.get("ba_id")),
                    "cb_id": parse_int(record.get("cb_id")),
                    "user_id": parse_int(record.get("user_id")),
                    # Montos
                    "ct_subtotal": parse_decimal(record.get("ct_subtotal")),
                    "ct_total": parse_decimal(record.get("ct_total")),
                    "ct_discount": parse_decimal(record.get("ct_discount")),
                    "ct_adjust": parse_decimal(record.get("ct_adjust")),
                    "ct_taxes": parse_decimal(record.get("ct_taxes")),
                    "ct_ATotal": parse_decimal(record.get("ct_ATotal")),
                    "ct_ABalance": parse_decimal(record.get("ct_ABalance")),
                    "ct_AAdjust": parse_decimal(record.get("ct_AAdjust")),
                    "ct_inCash": parse_decimal(record.get("ct_inCash")),
                    "ct_optionalValue": parse_decimal(record.get("ct_optionalValue")),
                    "ct_documentTotal": parse_decimal(record.get("ct_documentTotal")),
                    # Monedas
                    "curr_id_transaction": parse_int(record.get("curr_id_transaction")),
                    "ct_ACurrency": parse_int(record.get("ct_ACurrency")),
                    "ct_ACurrencyExchange": parse_decimal(record.get("ct_ACurrencyExchange")),
                    "ct_CompanyCurrency": parse_int(record.get("ct_CompanyCurrency")),
                    "ct_Branch2CompanyCurrencyExchange": parse_decimal(record.get("ct_Branch2CompanyCurrencyExchange")),
                    # Estados
                    "ct_Pending": parse_bool(record.get("ct_Pending")),
                    "ct_isCancelled": parse_bool(record.get("ct_isCancelled")),
                    "ct_isSelected": parse_bool(record.get("ct_isSelected")),
                    "ct_isMigrated": parse_bool(record.get("ct_isMigrated")),
                    # GUID
                    "ct_guid": ct_guid,
                    # Otros campos importantes
                    "ct_note": record.get("ct_note"),
                    "hacc_transaction": parse_int(record.get("hacc_transaction")),
                    "sm_id": parse_int(record.get("sm_id")),
                    "country_id": parse_int(record.get("country_id")),
                    "state_id": parse_int(record.get("state_id")),
                    # FIX: Agregar df_id y sd_id que estaban faltando
                    "df_id": parse_int(record.get("df_id")),
                    "sd_id": parse_int(record.get("sd_id")),
                    "dl_id": parse_int(record.get("dl_id")),
                    "st_id": parse_int(record.get("st_id")),
                }

                if existente:
                    # 7. UPDATE - Actualizar todos los campos
                    for key, value in datos.items():
                        if key != "ct_transaction":  # No cambiar PK
                            setattr(existente, key, value)
                    # GBP returns it: it is not gone (any day, even outside the flagging window)
                    existente.borrado_en_gbp_at = None
                    actualizados += 1
                else:
                    # 8. INSERT - the whole row: nothing fills the other columns later
                    nuevo = cabecera_desde_gbp(record)
                    for key, value in datos.items():
                        setattr(nuevo, key, value)
                    if insertar_si_falta(db, nuevo):
                        nuevos += 1

                # Track para el hook de matching (F3 modulo-compras)
                cts_synced.append(ct_transaction)

                # 9. Commit cada 500 registros
                if (nuevos + actualizados) % 500 == 0:
                    db.commit()
                    logger.info(f"  Procesados: {nuevos + actualizados} ({nuevos} nuevos, {actualizados} actualizados)")

            except (ValueError, KeyError, AttributeError) as e:
                logger.error(
                    f"Error procesando registro (ct_transaction={record.get('ct_transaction')}): {e}", exc_info=True
                )
                errores += 1
                continue

        # 10. Commit final
        db.commit()
        logger.info(f"✓ ({nuevos} nuevos, {actualizados} actualizados, {errores} errores)")
        record_rows("transacciones", errores, len(data))

        # 11. Sale documents GBP stopped returning: flagged, never deleted (study §7.2, §7.8). Own scope after the
        # sync's commit: a failure here rolls back only the flags and never breaks the sync.
        try:
            marcar_borrados_en_gbp(db, data, fecha_desde, fecha_hasta)
        except Exception as borrado_exc:  # noqa: BLE001 — nunca tumbar el sync
            db.rollback()
            logger.error("[borrado_en_gbp] Marcado falló — el sync sigue OK: %s", borrado_exc, exc_info=True)
            record_failure(f"marcado de borrados en GBP: {str(borrado_exc)[:200]}")

        # ──────────────────────────────────────────────────────────────
        # Hook módulo Compras (F3): matching pedido ↔ factura ERP.
        # Design §5 / tasks COMPRAS-3.5.
        #
        # REGLAS DE SEGURIDAD (críticas — este cron es la fuente única
        # de verdad de tb_commercial_transactions):
        #   1. TODO wrapped en try/except. Cualquier bug en el matching
        #      NO puede tumbar el sync de cts.
        #   2. Corre DESPUÉS del commit final del sync, así si falla el
        #      matching los cts ya están persistidos en DB.
        #   3. El matching usa su propio scope transaccional: si algo
        #      va mal hace rollback solo del matching, no de los cts.
        #   4. Pre-check defensivo: si tb_sale_document está vacío,
        #      abortamos ruidoso (RuntimeError) y notificamos admin.
        # ──────────────────────────────────────────────────────────────
        try:
            # Import local para evitar acoplar el sync a modulo-compras
            # (si modulo-compras no está instalado, el sync sigue andando).
            from app.services.erp_matching_service import (  # noqa: PLC0415
                match_backward,
                match_ncs_backward,
                reconciliar_lineas_facturadas,
                refrescar_fechas_factura,
                validar_catalogo_populado,
            )

            validar_catalogo_populado(db)

            if cts_synced:
                resumen_match = match_backward(db, cts_synced=cts_synced)
                # Compras v2: matching paralelo de NCs locales contra
                # NCs sincronizadas del ERP. Independiente de pedidos —
                # pueden matchear ambos, ninguno o solo uno por ct.
                resumen_ncs = match_ncs_backward(db, cts_synced=cts_synced)
                db.commit()
                logger.info(
                    "[compras.matching] backward: pedidos_asociados=%s ncs_asociadas=%s "
                    "cts_procesadas=%s errores_pedidos=%s errores_ncs=%s",
                    resumen_match["pedidos_asociados"],
                    resumen_ncs["ncs_asociadas"],
                    resumen_match["cts_procesadas"],
                    resumen_match["errores"],
                    resumen_ncs["errores"],
                )
                # fecha_factura follows ct_date changes/annulments of already
                # linked invoices. Own scope after the matching commit, so a
                # failure here rolls back only the refresh.
                try:
                    refrescar_fechas_factura(db)
                    db.commit()
                except Exception as refresco_exc:  # noqa: BLE001 — nunca tumbar el sync
                    db.rollback()
                    logger.error(
                        "[compras.matching] Refresco de fecha_factura falló — el sync sigue OK: %s",
                        refresco_exc,
                        exc_info=True,
                    )
                    record_failure(f"fechas de factura de Compras: {str(refresco_exc)[:200]}")
                # Invoiced-units snapshot: late or edited ERP lines, annulled
                # invoices. Own scope too, so it never undoes the dates.
                try:
                    reconciliar_lineas_facturadas(db)
                    db.commit()
                except Exception as lineas_exc:  # noqa: BLE001 — nunca tumbar el sync
                    db.rollback()
                    logger.error(
                        "[compras.matching] Reconciliación de líneas facturadas falló — el sync sigue OK: %s",
                        lineas_exc,
                        exc_info=True,
                    )
                    record_failure(f"líneas facturadas de Compras: {str(lineas_exc)[:200]}")
        except RuntimeError as mismatch_exc:
            # Catálogo vacío — aborta ruidoso pero NO tumba el sync.
            # Creamos una notificación de admin para que alguien lo vea.
            db.rollback()
            record_failure(f"facturas de Compras: {str(mismatch_exc)[:200]}")
            logger.error(
                "[compras.matching] Hook abortado: %s",
                mismatch_exc,
                exc_info=True,
            )
            try:
                _notificar_admin_catalogo_vacio(db, mensaje=str(mismatch_exc))
            except Exception as notif_exc:  # noqa: BLE001
                logger.exception(
                    "[compras.matching] No se pudo notificar al admin: %s",
                    notif_exc,
                )
        except Exception as exc:  # noqa: BLE001 — nunca tumbar el sync
            record_failure(f"facturas de Compras: {str(exc)[:200]}")
            logger.error(
                "[compras.matching] Hook de matching falló — el sync sigue OK: %s",
                exc,
                exc_info=True,
            )
            try:
                db.rollback()
            except Exception:  # noqa: BLE001
                pass

        return {"nuevos": nuevos, "actualizados": actualizados, "errores": errores}

    except httpx.HTTPError as e:
        logger.error(f"Error HTTP consultando ERP: {e}", exc_info=True)
        db.rollback()
        record_failure(f"transacciones: {e}")
        return {"nuevos": 0, "actualizados": 0, "errores": 0, "error": f"HTTP Error: {str(e)}"}
    except (ValueError, KeyError, TypeError) as e:
        logger.error(f"Error procesando respuesta del ERP: {e}", exc_info=True)
        db.rollback()
        record_failure(f"transacciones: {e}")
        return {"nuevos": 0, "actualizados": 0, "errores": 0, "error": f"Parse Error: {str(e)}"}
    except Exception as e:
        logger.error(f"Error inesperado en sync_commercial_transactions_guid: {e}", exc_info=True)
        db.rollback()
        record_failure(f"transacciones: {e}")
        return {"nuevos": 0, "actualizados": 0, "errores": 0, "error": str(e)}


if __name__ == "__main__":
    with single_run(__file__):
        import argparse
        import asyncio
        from datetime import datetime

        parser = argparse.ArgumentParser(description="Sync GUID de commercial transactions")
        parser.add_argument("--days", type=int, default=None, help="Días hacia atrás para traer (default 30)")
        parser.add_argument("--from-date", type=str, default=None, help="Fecha desde (YYYY-MM-DD)")
        parser.add_argument("--to-date", type=str, default=None, help="Fecha hasta (YYYY-MM-DD)")
        parser.add_argument(
            "--chunk-days", type=int, default=None, help="Dividir en chunks de N días para no saturar memoria"
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Solo lectura: lista por dia que marcaria/desmarcaria borrado_en_gbp_at (requiere --from-date/--to-date)",
        )

        args = parser.parse_args()

        if args.dry_run:
            if not (args.from_date and args.to_date):
                parser.error("--dry-run requiere --from-date y --to-date")
            db = SessionLocal()
            try:
                dias = asyncio.run(
                    simular_borrados_en_gbp(
                        db,
                        datetime.strptime(args.from_date, "%Y-%m-%d").date(),
                        datetime.strptime(args.to_date, "%Y-%m-%d").date(),
                    )
                )
                imprimir_simulacion(db, dias)
            finally:
                db.rollback()
                db.close()
            sys.exit(0)

        # Validar parámetros
        if args.from_date and args.to_date:
            # Modo rango específico
            fecha_desde = datetime.strptime(args.from_date, "%Y-%m-%d")
            fecha_hasta = datetime.strptime(args.to_date, "%Y-%m-%d")
            days = (fecha_hasta - fecha_desde).days

            if args.chunk_days and days > args.chunk_days:
                # Dividir en chunks
                logger.info(f"Dividiendo {days} días en chunks de {args.chunk_days} días")

                db = SessionLocal()
                try:
                    total_nuevos = 0
                    total_actualizados = 0
                    total_errores = 0

                    current_date = fecha_desde
                    chunk_num = 1
                    while current_date < fecha_hasta:
                        chunk_end = min(current_date + timedelta(days=args.chunk_days), fecha_hasta)

                        logger.info(f"\n{'=' * 60}")
                        logger.info(f"CHUNK {chunk_num}: {current_date.date()} a {chunk_end.date()}")
                        logger.info(f"{'=' * 60}")

                        chunk_days_count = (chunk_end - current_date).days
                        result = asyncio.run(
                            sync_commercial_transactions_guid(
                                db, chunk_days_count, fecha_desde=current_date, fecha_hasta=chunk_end
                            )
                        )

                        total_nuevos += result.get("nuevos", 0)
                        total_actualizados += result.get("actualizados", 0)
                        total_errores += result.get("errores", 0)

                        current_date = chunk_end
                        chunk_num += 1

                    logger.info(f"\n{'=' * 60}")
                    logger.info(
                        f"TOTAL: {total_nuevos} nuevos, {total_actualizados} actualizados, {total_errores} errores"
                    )
                    logger.info(f"{'=' * 60}")
                finally:
                    db.close()
            else:
                # Sin chunks
                db = SessionLocal()
                try:
                    result = asyncio.run(
                        sync_commercial_transactions_guid(db, days, fecha_desde=fecha_desde, fecha_hasta=fecha_hasta)
                    )
                    logger.info(f"Resultado final: {result}")
                finally:
                    db.close()
        elif args.days:
            # Modo --days (legacy)
            db = SessionLocal()
            try:
                result = asyncio.run(sync_commercial_transactions_guid(db, args.days))
                logger.info(f"Resultado final: {result}")
            finally:
                db.close()
        else:
            # Default: 30 días
            logger.info("Usando default: últimos 30 días")
            db = SessionLocal()
            try:
                result = asyncio.run(sync_commercial_transactions_guid(db, 30))
                logger.info(f"Resultado final: {result}")
            finally:
                db.close()
