-- =============================================================================
-- Backfill historico: ml_ventas_metricas.mlp_official_store_id en NULL
-- =============================================================================
-- Causa: el backfill nocturno `agregar_metricas_ml_local` insertaba las ventas
-- posteriores a las 21 h (cuando los crons incremental/diario ya no corren) sin
-- `mlp_official_store_id`. El fix hacia adelante esta en ese script; este SQL
-- corrige las filas historicas ya insertadas.
--
-- NO es una migracion Alembic: se corre a mano, cuando lo decida quien opera la DB.
-- Es idempotente: solo toca filas con la columna en NULL y solo si la publicacion
-- tiene tienda; correrlo dos veces no cambia nada la segunda vez.
--
-- Cruce: ml_ventas_metricas.mla_id guarda str(mlp_id) (id interno de
-- tb_mercadolibre_items_publicados.mlp_id), NO el codigo MLA.
--
-- Uso:  psql -U <user> -d <db> -f backend/migrations/backfill_ml_ventas_metricas_official_store.sql
-- (el UPDATE corre dentro de una transaccion que termina en ROLLBACK: revisar los
--  conteos y cambiar el ROLLBACK final por COMMIT para aplicar).
-- =============================================================================

-- 1) Conteo previo: cuantas filas son corregibles y cuantas quedan sin solucion
SELECT
    COUNT(*)                                                           AS filas_null_total,
    COUNT(*) FILTER (WHERE p.mlp_official_store_id IS NOT NULL)        AS corregibles,
    COUNT(*) FILTER (WHERE p.mlp_id IS NULL)                           AS sin_publicacion,
    COUNT(*) FILTER (WHERE p.mlp_id IS NOT NULL
                       AND p.mlp_official_store_id IS NULL)            AS publicacion_sin_tienda
FROM ml_ventas_metricas m
LEFT JOIN tb_mercadolibre_items_publicados p ON p.mlp_id::text = m.mla_id
WHERE m.mlp_official_store_id IS NULL;

-- 1b) Guarda: un mlp_id con mas de una fila de publicacion haria ambiguo el UPDATE ... FROM.
--     Debe devolver 0 filas.
SELECT p.mlp_id, COUNT(DISTINCT p.mlp_official_store_id) AS tiendas_distintas
FROM tb_mercadolibre_items_publicados p
GROUP BY p.mlp_id
HAVING COUNT(*) > 1 AND COUNT(DISTINCT p.mlp_official_store_id) > 1;

-- 2) Respaldo recomendado ANTES del UPDATE (solo las filas que se van a tocar)
--    Cambiar la fecha del nombre si ya existe una tabla de respaldo.
-- CREATE TABLE bkp_ml_ventas_metricas_official_store_20261221 AS
-- SELECT m.id_operacion, m.mlp_official_store_id
-- FROM ml_ventas_metricas m
-- JOIN tb_mercadolibre_items_publicados p ON p.mlp_id::text = m.mla_id
-- WHERE m.mlp_official_store_id IS NULL AND p.mlp_official_store_id IS NOT NULL;

-- 3) UPDATE idempotente (transaccion; termina en ROLLBACK por defecto)
BEGIN;

UPDATE ml_ventas_metricas m
SET mlp_official_store_id = p.mlp_official_store_id
FROM tb_mercadolibre_items_publicados p
WHERE p.mlp_id::text = m.mla_id
  AND m.mlp_official_store_id IS NULL
  AND p.mlp_official_store_id IS NOT NULL;

-- 3b) Verificacion posterior: debe dar 0 corregibles pendientes
SELECT COUNT(*) AS corregibles_pendientes
FROM ml_ventas_metricas m
JOIN tb_mercadolibre_items_publicados p ON p.mlp_id::text = m.mla_id
WHERE m.mlp_official_store_id IS NULL AND p.mlp_official_store_id IS NOT NULL;

ROLLBACK;  -- cambiar por COMMIT para aplicar

-- =============================================================================
-- 4) SOLO LECTURA - tablas de consumo de offsets con tienda vacia
-- =============================================================================
-- `recalcular_consumo_offsets.py` copia tienda_oficial desde
-- ml_ventas_metricas.mlp_official_store_id. Si se recalculo el consumo mientras la
-- columna estaba en NULL, esas filas de consumo quedaron con tienda_oficial NULL.
-- Este SELECT solo mide el impacto (correrlo DESPUES de aplicar el UPDATE con COMMIT,
-- para que cuente los consumos cuya metrica ya tiene tienda); NO se corrige aca
-- (requiere decidir si se recalcula el consumo, ver el PR).
SELECT 'offset_grupo_consumo' AS tabla, COUNT(*) AS consumos_sin_tienda_con_tienda_en_metrica
FROM offset_grupo_consumo c
JOIN ml_ventas_metricas m ON m.id_operacion = c.id_operacion
WHERE c.tipo_venta = 'ml' AND c.tienda_oficial IS NULL AND m.mlp_official_store_id IS NOT NULL
UNION ALL
SELECT 'offset_individual_consumo', COUNT(*)
FROM offset_individual_consumo c
JOIN ml_ventas_metricas m ON m.id_operacion = c.id_operacion
WHERE c.tipo_venta = 'ml' AND c.tienda_oficial IS NULL AND m.mlp_official_store_id IS NOT NULL;
