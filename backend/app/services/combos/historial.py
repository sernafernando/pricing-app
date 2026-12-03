"""The dated history of the combo bill of materials (`combo_componentes_historial`), owner rule L0212-gbp-18.

A stored sale is re-costed only by a cost change in force on its date. A combo's cost is the sum of its components, so
the bill of materials it is summed with must also be the one in force on the sale date: a bill of materials edited
today must never re-cost yesterday's combo sale (handoffs/vpf-pdf-metricas-tarea.md).

A trigger on `combo_componentes` keeps the history: every row written (any writer: `combos.store.apply`, a script,
by hand) opens a version dated `CURRENT_DATE`, and a removed or changed row closes its version on that day. Two edits on
the same day keep the last one. The rows that already existed when the history started have `desde` NULL (in force
since always). The dated costo SI reader (`costo_si.lote.sql_en_fecha`) reads the version in force on the sale date; a
combo with no history at all (a database without the trigger) falls back to `combo_componentes`.

`UPGRADE_SQL`/`DOWNGRADE_SQL` are the live definition; the migration `20261210_combo_componentes_historial` carries a
frozen copy.
"""

TABLA = "combo_componentes_historial"

UPGRADE_SQL = """
CREATE OR REPLACE FUNCTION combo_componentes_historial_fn() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND OLD.combo_item_id = NEW.combo_item_id
       AND OLD.componente_item_id = NEW.componente_item_id AND OLD.cantidad = NEW.cantidad THEN
        RETURN NULL;  -- nothing the cost reads changed (e.g. only `updated_at`)
    END IF;
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        -- a version opened today is replaced, an older one ends today
        DELETE FROM combo_componentes_historial
        WHERE combo_item_id = OLD.combo_item_id AND componente_item_id = OLD.componente_item_id
          AND hasta IS NULL AND desde = CURRENT_DATE;
        UPDATE combo_componentes_historial SET hasta = CURRENT_DATE
        WHERE combo_item_id = OLD.combo_item_id AND componente_item_id = OLD.componente_item_id AND hasta IS NULL;
    END IF;
    IF TG_OP IN ('INSERT', 'UPDATE') THEN
        DELETE FROM combo_componentes_historial
        WHERE combo_item_id = NEW.combo_item_id AND componente_item_id = NEW.componente_item_id
          AND hasta IS NULL AND desde = CURRENT_DATE;
        UPDATE combo_componentes_historial SET hasta = CURRENT_DATE
        WHERE combo_item_id = NEW.combo_item_id AND componente_item_id = NEW.componente_item_id AND hasta IS NULL;
        INSERT INTO combo_componentes_historial (combo_item_id, componente_item_id, cantidad, desde)
        VALUES (NEW.combo_item_id, NEW.componente_item_id, NEW.cantidad, CURRENT_DATE);
    END IF;
    RETURN NULL;
END
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS combo_componentes_historial_trg ON combo_componentes;
CREATE TRIGGER combo_componentes_historial_trg
AFTER INSERT OR UPDATE OR DELETE ON combo_componentes
FOR EACH ROW EXECUTE FUNCTION combo_componentes_historial_fn();
"""

# The bill of materials that exists when the history starts: in force since always (`desde` NULL).
BACKFILL_SQL = """
INSERT INTO combo_componentes_historial (combo_item_id, componente_item_id, cantidad, desde)
SELECT combo_item_id, componente_item_id, cantidad, NULL FROM combo_componentes
"""

DOWNGRADE_SQL = """
DROP TRIGGER IF EXISTS combo_componentes_historial_trg ON combo_componentes;
DROP FUNCTION IF EXISTS combo_componentes_historial_fn();
"""
