"""
Script para agregar métricas de ventas fuera de ML - INCREMENTAL
Versión incremental que procesa los últimos N minutos de datos
Diseñado para ejecutarse cada 5 minutos en cron

Ejecutar:
    python app/scripts/agregar_metricas_fuera_ml.py
    python app/scripts/agregar_metricas_fuera_ml.py --full  # Para reprocesar todo
    python app/scripts/agregar_metricas_fuera_ml.py --days 30  # Últimos 30 días
"""

import sys
import argparse
from pathlib import Path

# Add backend directory to path
backend_dir = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_dir))

from dotenv import load_dotenv

env_path = backend_dir / ".env"
load_dotenv(dotenv_path=env_path)

from datetime import datetime, date, timedelta
from decimal import Decimal
from typing import Any, Optional
from sqlalchemy.orm import Session
from sqlalchemy import text

from dataclasses import dataclass
from types import SimpleNamespace

from app.core.database import SessionLocal
from app.scripts._single_run import error_text, record_failure, single_run
from app.services import costo_d
from app.services import ventas_gbp_costo_si as costo_si_gbp
from app.services.costo_si import deriva
from app.services.ventas_fuera_gbp.guardia import Descuadre, verificar_documentos
from app.services.ventas_fuera_gbp.lineas import fila_a_escribir, filas_de_lineas, monto_por_documento
from app.models.venta_fuera_ml_metrica import VentaFueraMLMetrica
from app.services.ventas_fuera_gbp.borrado_en_gbp import documento_presente


# Constantes de filtrado (igual que en ventas_fuera_ml.py)
SD_VENTAS = [1, 4, 21, 56]
SD_DEVOLUCIONES = [3, 6, 23, 66]
SD_TODOS = SD_VENTAS + SD_DEVOLUCIONES

DF_PERMITIDOS = [
    1,
    2,
    3,
    4,
    5,
    6,
    63,
    85,
    86,
    87,
    65,
    67,
    68,
    69,
    70,
    71,
    72,
    73,
    74,
    81,
    103,
    105,
    106,
    109,
    111,
    115,
    116,
    117,
    118,
    122,
    124,
    125,
    126,
    127,
]

CLIENTES_EXCLUIDOS = [11, 3900]

ITEMS_EXCLUIDOS = [16, 460]

VENDEDORES_EXCLUIDOS_DEFAULT = [10, 11, 12]

# The connection's limit is 60 s, made for a page: it cancelled the 30-day read twice.
STATEMENT_TIMEOUT = "5min"


def get_vendedores_excluidos_str(db: Session) -> str:
    """Obtiene vendedores excluidos de BD + default"""
    from app.models.vendedor_excluido import VendedorExcluido

    excluidos_bd = db.query(VendedorExcluido.sm_id).all()
    excluidos_ids = {e.sm_id for e in excluidos_bd}
    todos_excluidos = excluidos_ids.union(set(VENDEDORES_EXCLUIDOS_DEFAULT))

    if not todos_excluidos:
        return "0"
    return ",".join(map(str, sorted(todos_excluidos)))


def obtener_lineas_fuera_ml(
    db: Session,
    from_date,
    to_date,
    transacciones: Optional[list[int]] = None,
    df_ids: Optional[list[int]] = None,
    incluir_envios: bool = False,
) -> list:
    """The eligible GBP lines of por fuera documents (every filter of the metrics: df, sd, customer, salesperson,
    excluded items, "envío" lines), one per `it_transaction` (the JOINs may fan out), each with its own amounts and
    costo SI. `transacciones`: only these GBP transactions (`ct_transaction`). `df_ids`: the series to read
    (default `DF_PERMITIDOS`; the live loader adds the ML series, `ventas_fuera_gbp.canales`). `incluir_envios`: keep
    the "envío" lines (the live loader: owner 11/12, shipping counts as venta por fuera); the metrics leave them out.
    """
    vendedores_excluidos_str = get_vendedores_excluidos_str(db)
    vendedores_excluidos = [int(x) for x in vendedores_excluidos_str.split(",")]

    item = costo_si_gbp.GBP_ITEM.format(t="tit")
    filtro = " AND tct.ct_transaction = ANY(:cts)" if transacciones is not None else ""
    filtro += " AND " + documento_presente("tct")  # a document gone from GBP is not aggregated (study §7.2)
    query = text(f"""
    SELECT
        tit.it_transaction,
        tit.ct_transaction,
        COALESCE(tit.item_id, tit.it_item_id_origin, tit.item_idfrompreinvoice) as item_id,
        ti.item_code as codigo,
        COALESCE(ti.item_desc, titd.itm_desc) as descripcion,
        tbd.brand_desc as marca,
        tcc.cat_desc as categoria,
        tsc.subcat_desc as subcategoria,
        tct.bra_id,
        tb.bra_desc as sucursal,
        tct.sm_id,
        tsm.sm_name as vendedor,
        tct.cust_id,
        tc.cust_name as cliente,
        tct.df_id,
        tdf.df_desc as tipo_comprobante,
        tct.ct_docnumber as numero_comprobante,
        tct.ct_date as fecha_venta,
        tct.sd_id,
        CASE
            WHEN tct.sd_id IN (1, 4, 21, 56) THEN 1
            WHEN tct.sd_id IN (3, 6, 23, 66) THEN -1
            ELSE 1
        END as signo,

        -- Cantidad
        tit.it_qty as cantidad,

        -- IVA: Primero tb_tax_name, fallback productos_erp
        COALESCE(ttn.tax_percentage, pe.iva, 21.0) as iva_porcentaje,

        -- How the line becomes a row (`ventas_fuera_gbp.lineas`): its own amounts and cost; a combo folds its block
        tit.it_order,
        tit.it_price,
        tit.it_pricewithoothers as precio_sin_recargo,  -- the price without the cheque surcharge (live loader)
        COALESCE(tit.it_isassociationgroup, false) as en_grupo,
        tit.it_priceofcost,
        EXISTS (SELECT 1 FROM combo_componentes cc WHERE cc.combo_item_id = {item}) as es_item_combo,
        -- a Servicios line (discount, shipping): no cost, ganancia = monto (`ventas_gbp_costo_si.es_servicio`)
        {costo_si_gbp.es_servicio(item)} as es_servicio,
        tit.it_price as monto_unitario,
        tit.it_price * tit.it_qty as monto_total,

        -- Costo SI en pesos (costo_si.lote), con Costo D (el % vigente a la fecha, app/services/costo_d.py) encima
        {costo_si_gbp.costo_unitario_ars("cs", item, "tit.comp_id", "tit.ct_transaction")} * {
        costo_d.factor_sql_texto("tct.ct_date")
    } as costo_unitario,
        {costo_si_gbp.costo_unitario_ars("cs", item, "tit.comp_id", "tit.ct_transaction")} * {
        costo_d.factor_sql_texto("tct.ct_date")
    } * tit.it_qty as costo_total,

        -- Moneda del costo SI (owner L18) y cotización del día
        COALESCE(cs.costo_si_moneda, 'ARS') as moneda_costo,
        ceh.ceh_exchange as cotizacion_dolar

    FROM tb_item_transactions tit
    INNER JOIN tb_commercial_transactions tct
        ON tct.comp_id = tit.comp_id AND tct.ct_transaction = tit.ct_transaction
    LEFT JOIN tb_item ti
        ON ti.comp_id = tit.comp_id AND ti.item_id = COALESCE(tit.item_id, tit.it_item_id_origin, tit.item_idfrompreinvoice)
    LEFT JOIN productos_erp pe
        ON pe.item_id = COALESCE(tit.item_id, tit.it_item_id_origin, tit.item_idfrompreinvoice)
    LEFT JOIN tb_item_transaction_details titd
        ON titd.comp_id = tit.comp_id AND titd.bra_id = tit.bra_id AND titd.it_transaction = tit.it_transaction
    LEFT JOIN tb_brand tbd ON tbd.comp_id = ti.comp_id AND tbd.brand_id = ti.brand_id
    LEFT JOIN tb_category tcc ON tcc.comp_id = ti.comp_id AND tcc.cat_id = ti.cat_id
    LEFT JOIN tb_subcategory tsc ON tsc.comp_id = ti.comp_id AND tsc.cat_id = ti.cat_id AND tsc.subcat_id = ti.subcat_id
    LEFT JOIN tb_branch tb ON tb.comp_id = tit.comp_id AND tb.bra_id = tct.bra_id
    LEFT JOIN tb_salesman tsm ON tsm.sm_id = tct.sm_id
    LEFT JOIN tb_customer tc ON tc.comp_id = tct.comp_id AND tc.cust_id = tct.cust_id
    LEFT JOIN tb_document_file tdf ON tdf.comp_id = tct.comp_id AND tdf.bra_id = tct.bra_id AND tdf.df_id = tct.df_id
    LEFT JOIN tb_item_taxes titx ON titx.comp_id = tit.comp_id AND titx.item_id = COALESCE(tit.item_id, tit.it_item_id_origin, tit.item_idfrompreinvoice)
    LEFT JOIN tb_tax_name ttn ON ttn.comp_id = tit.comp_id AND ttn.tax_id = titx.tax_id
    {costo_si_gbp.join("cs", item, "tct.ct_date::date")}
    LEFT JOIN LATERAL (
        -- TC: the costo SI reader's own rate rule (one rate per row: the cost and cotizacion_dolar)
        SELECT {costo_si_gbp.tipo_cambio_en("tct.ct_date::date")} as ceh_exchange
    ) ceh ON true

    WHERE tct.ct_date BETWEEN :from_date AND :to_date{filtro}
        AND tct.df_id = ANY(:df_ids)
        AND (tit.item_id != ALL(:items_excluidos) OR tit.item_id IS NULL)
        AND tct.cust_id != ALL(:clientes_excluidos)
        AND tct.sm_id != ALL(:vendedores_excluidos)
        AND tit.it_qty <> 0
        AND tct.sd_id = ANY(:sd_ids)
        -- Excluir items "Envio" (lógica igual a query original), salvo incluir_envios
        AND (:incluir_envios OR NOT (
            CASE
                WHEN tit.item_id IS NULL AND tit.it_item_id_origin IS NULL
                THEN COALESCE(titd.itm_desc, '')
                ELSE COALESCE(ti.item_desc, '')
            END ILIKE '%envio%'
        ))
    ORDER BY tct.ct_date, tit.it_transaction
    """)

    result = db.execute(
        query,
        {
            "from_date": from_date,
            "to_date": to_date,
            "df_ids": DF_PERMITIDOS if df_ids is None else list(df_ids),
            "items_excluidos": ITEMS_EXCLUIDOS,
            "clientes_excluidos": CLIENTES_EXCLUIDOS,
            "vendedores_excluidos": vendedores_excluidos,
            "sd_ids": SD_TODOS,
            "cts": transacciones or [],
            "incluir_envios": incluir_envios,
        },
    )

    vistas: set[int] = set()
    lineas = []
    for linea in result.fetchall():
        if linea.it_transaction not in vistas:
            vistas.add(linea.it_transaction)
            lineas.append(linea)
    return lineas


def filas_ventas_fuera_ml(db: Session, lineas: list) -> list[SimpleNamespace]:
    """The rows of `lineas` (`ventas_fuera_gbp.lineas`): a combo is one row at the combo price, every other line its
    own row; unknown costs and partly broken-down combos are logged."""
    filas = [fila_a_escribir(f) for f in filas_de_lineas(lineas)]
    costo_si_gbp.avisar_combos_parciales(db, lineas, origen="ventas_fuera_ml")
    costo_si_gbp.avisar_costos_desconocidos(filas, origen="ventas_fuera_ml")
    return filas


def obtener_ventas_fuera_ml(db: Session, from_date, to_date, transacciones: Optional[list[int]] = None):
    """The rows the metrics store for the por fuera documents of the period (one per `it_transaction`).

    `transacciones`: only these GBP transactions (`ct_transaction`), for the costo SI follow-up
    (`costo_si.despues.metricas_fuera_tn`) that re-costs the stored rows of one product.
    """
    return filas_ventas_fuera_ml(db, obtener_lineas_fuera_ml(db, from_date, to_date, transacciones))


def es_servicio(row: Any) -> bool:
    """The row is a GBP Servicios line (a discount or shipping item, not a combo): it has no product cost."""
    return bool(getattr(row, "es_servicio", False)) and not getattr(row, "es_combo", False)


def ganancia_y_markup(
    monto_total: float, costo_total: Optional[float], *, servicio: bool = False
) -> tuple[Optional[Decimal], Optional[Decimal]]:
    """Stored ganancia and markup of a row: none without a known cost; markup only for a positive cost
    (Markup = (monto / costo) - 1), limited to the column's range. A service line (`servicio`) has no cost by rule:
    its ganancia is its monto (a discount reduces profit one for one), no markup."""
    if servicio:
        return costo_si_gbp.ganancia_servicio(monto_total), None
    if costo_total is None:
        return None, None
    ganancia = Decimal(str(monto_total - costo_total))
    if costo_total <= 0:
        return ganancia, None
    markup = ((monto_total / costo_total) - 1) * 100
    markup = max(min(markup, 99999999.99), -99999999.99)
    return ganancia, Decimal(str(markup))


def datos_fila(row, fecha_calculo: date) -> dict:
    """The `ventas_fuera_ml_metricas` columns of one row (`obtener_ventas_fuera_ml`): IVA, ganancia and markup."""
    # Calcular valores derivados
    monto_total = float(row.monto_total or 0)
    # None = unknown cost (no costo SI / list cost or no USD rate, interface §7): stored NULL, with no
    # ganancia or markup, never as 0 (logged by obtener_ventas_fuera_ml). A service line has no cost by rule.
    servicio = es_servicio(row)
    costo_total = None if servicio or row.costo_total is None else float(row.costo_total)
    iva_porcentaje = float(row.iva_porcentaje or 21)
    signo = row.signo

    monto_iva = monto_total * (iva_porcentaje / 100)
    monto_con_iva = monto_total * (1 + iva_porcentaje / 100)
    ganancia, markup_porcentaje = ganancia_y_markup(monto_total, costo_total, servicio=servicio)

    return {
        "it_transaction": row.it_transaction,
        "ct_transaction": row.ct_transaction,
        "item_id": row.item_id,
        "codigo": row.codigo,
        "descripcion": row.descripcion[:500] if row.descripcion else None,
        "marca": row.marca,
        "categoria": row.categoria,
        "subcategoria": row.subcategoria,
        "bra_id": row.bra_id,
        "sucursal": row.sucursal,
        "sm_id": row.sm_id,
        "vendedor": row.vendedor,
        "cust_id": row.cust_id,
        "cliente": row.cliente,
        "df_id": row.df_id,
        "tipo_comprobante": row.tipo_comprobante,
        "numero_comprobante": row.numero_comprobante,
        "fecha_venta": row.fecha_venta,
        "fecha_calculo": fecha_calculo,
        "sd_id": row.sd_id,
        "signo": signo,
        "cantidad": Decimal(str(row.cantidad or 0)),
        "monto_unitario": Decimal(str(row.monto_unitario or 0)),
        "monto_total": Decimal(str(monto_total)),
        "iva_porcentaje": Decimal(str(iva_porcentaje)),
        "monto_iva": Decimal(str(monto_iva)),
        "monto_con_iva": Decimal(str(monto_con_iva)),
        "costo_unitario": None if servicio or row.costo_unitario is None else Decimal(str(row.costo_unitario)),
        "costo_total": None if costo_total is None else Decimal(str(costo_total)),
        "moneda_costo": row.moneda_costo,
        "cotizacion_dolar": Decimal(str(row.cotizacion_dolar)) if row.cotizacion_dolar else None,
        "ganancia": ganancia,
        "markup_porcentaje": markup_porcentaje,
        "es_combo": bool(row.es_combo),
        "combo_group_id": row.combo_group_id,
    }


def process_and_insert(db: Session, rows):
    """Procesa los registros y los inserta en ventas_fuera_ml_metricas"""

    if not rows:
        print("  ⚠️  No hay datos para procesar")
        return 0, 0, 0

    print(f"\n📊 Procesando {len(rows)} registros...")

    # PASO 1: Deduplicar resultados de la query (la query puede traer duplicados por los JOINs)
    seen_it_transactions = set()
    rows_deduplicated = []
    duplicados_query = 0

    for row in rows:
        if row.it_transaction not in seen_it_transactions:
            seen_it_transactions.add(row.it_transaction)
            rows_deduplicated.append(row)
        else:
            duplicados_query += 1

    if duplicados_query > 0:
        print(f"  ⚠️  Detectados {duplicados_query} duplicados en la query (se ignoran)")

    print(f"  Registros únicos a procesar: {len(rows_deduplicated)}")

    # PASO 2: Bulk fetch - Traer todos los it_transaction existentes de una vez (evita N+1)
    incoming_ids = [row.it_transaction for row in rows_deduplicated]

    existing_records = db.query(VentaFueraMLMetrica).filter(VentaFueraMLMetrica.it_transaction.in_(incoming_ids)).all()

    # Crear mapa it_transaction → registro para lookup O(1)
    existing_map = {record.it_transaction: record for record in existing_records}
    print(f"  Encontrados {len(existing_map)} registros existentes en DB")

    total_insertados = 0
    total_actualizados = 0
    total_errores = 0
    fecha_calculo = date.today()

    for row in rows_deduplicated:
        try:
            # Buscar en el mapa (O(1) lookup, no query a DB)
            existente = existing_map.get(row.it_transaction)

            data = datos_fila(row, fecha_calculo)
            # Owner L0212-gbp-18: a sale is re-costed only by a real change of the cost in force on its date; the
            # cents drift of a recomputed costo SI (same currency and rate) keeps the stored cost
            # A cost typed by hand on the row (`costo_manual`) is kept as is.
            mismo_costo = (existente is not None and existente.costo_manual) or deriva.mismo_costo(
                existente, {campo: data[campo] for campo in deriva.CAMPOS_COSTO}
            )
            if mismo_costo:
                data.update({campo: getattr(existente, campo) for campo in deriva.CAMPOS_COSTO})
                costo_total = None if data["costo_total"] is None else float(data["costo_total"])
                data["ganancia"], data["markup_porcentaje"] = ganancia_y_markup(
                    float(data["monto_total"]), costo_total, servicio=es_servicio(row)
                )

            if mismo_costo and data["monto_total"] == existente.monto_total:
                # the same sale at the same cost: its ganancia and markup stay as stored (no rounding churn)
                data["ganancia"], data["markup_porcentaje"] = existente.ganancia, existente.markup_porcentaje

            if existente:
                for key, value in data.items():
                    if key != "it_transaction":
                        setattr(existente, key, value)
                total_actualizados += 1
            else:
                nueva_metrica = VentaFueraMLMetrica(**data)
                db.add(nueva_metrica)
                total_insertados += 1

            # Commit cada 500 registros
            if (total_insertados + total_actualizados) % 500 == 0:
                db.commit()
                print(f"  📊 Progreso: {total_insertados + total_actualizados}/{len(rows)}")

        except Exception as e:
            total_errores += 1
            print(f"  ⚠️  Error procesando transacción {row.it_transaction}: {error_text(e)}")
            db.rollback()
            continue

    # Commit final
    db.commit()

    if total_errores:  # the rollback also drops the good rows since the last commit
        record_failure(f"métricas fuera de ML: {total_errores} filas con error, y se perdió lo que iba en su lote")

    return total_insertados, total_actualizados, total_errores


@dataclass(frozen=True)
class ResultadoAgregado:
    insertados: int
    actualizados: int
    errores: int
    descuadres: list[Descuadre]


def agregar(db: Session, from_date, to_date) -> ResultadoAgregado:
    """Write the period's rows, then the post-write guard (`ventas_fuera_gbp.guardia`) over its documents."""
    allow_long_statements = text(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'")  # until the next commit
    db.execute(allow_long_statements)
    lineas = obtener_lineas_fuera_ml(db, from_date, to_date)
    print(f"  ✓ Obtenidas {len(lineas)} líneas")
    insertados, actualizados, errores = process_and_insert(db, filas_ventas_fuera_ml(db, lineas))
    db.execute(allow_long_statements)
    descuadres = verificar_documentos(db, monto_por_documento(lineas))
    db.commit()
    return ResultadoAgregado(insertados, actualizados, errores, descuadres)


def imprimir_resumen(resultado: ResultadoAgregado) -> None:
    print("\n" + "=" * 60)
    print("✅ COMPLETADO")
    print("=" * 60)
    print(f"Insertados: {resultado.insertados}")
    print(f"Actualizados: {resultado.actualizados}")
    print(f"Errores: {resultado.errores}")
    print(f"Documentos que no cuadran: {len(resultado.descuadres)}")
    for d in resultado.descuadres:
        print(f"  ct {d.ct_transaction}: esperado {d.esperado:.2f}, escrito {d.escrito:.2f}")
    print()


def main():
    parser = argparse.ArgumentParser(description="Agregar métricas de ventas fuera de ML")
    parser.add_argument("--full", action="store_true", help="Reprocesar todo (último año)")
    parser.add_argument("--days", type=int, default=None, help="Procesar últimos N días")
    parser.add_argument("--minutes", type=int, default=10, help="Minutos hacia atrás (modo incremental)")
    parser.add_argument("--from-date", type=str, default=None, help="Fecha desde (YYYY-MM-DD)")
    parser.add_argument("--to-date", type=str, default=None, help="Fecha hasta (YYYY-MM-DD)")
    args = parser.parse_args()

    now = datetime.now()

    if args.from_date and args.to_date:
        # Modo fecha específica
        from_date = args.from_date
        to_date = args.to_date + " 23:59:59"
        mode = "PERÍODO ESPECÍFICO"
    elif args.full:
        # Modo completo: último año
        from_date = (now - timedelta(days=365)).strftime("%Y-%m-%d")
        to_date = now.strftime("%Y-%m-%d 23:59:59")
        mode = "COMPLETO (último año)"
    elif args.days:
        # Modo días específicos
        from_date = (now - timedelta(days=args.days)).strftime("%Y-%m-%d")
        to_date = now.strftime("%Y-%m-%d 23:59:59")
        mode = f"ÚLTIMOS {args.days} DÍAS"
    else:
        # Modo incremental (default)
        from_date = (now - timedelta(minutes=args.minutes)).strftime("%Y-%m-%d %H:%M:%S")
        to_date = now.strftime("%Y-%m-%d %H:%M:%S")
        mode = f"INCREMENTAL (últimos {args.minutes} minutos)"

    print("=" * 60)
    print(f"MÉTRICAS VENTAS FUERA ML - {mode}")
    print("=" * 60)
    print(f"Ejecutado: {now.strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"Rango: {from_date} a {to_date}")

    db = SessionLocal()

    try:
        print("\n🔍 Consultando ventas fuera de ML...")
        imprimir_resumen(agregar(db, from_date, to_date))

    except Exception as e:
        print(f"\n❌ Error crítico: {error_text(e)}")
        sys.exit(1)
    finally:
        db.close()


if __name__ == "__main__":
    with single_run(__file__):
        main()
