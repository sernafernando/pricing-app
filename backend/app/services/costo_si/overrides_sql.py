"""Trigger SQL of `costo_si_overrides` (migration 20261201_costo_si_override keeps a frozen copy).

Any insert or update of an override (a new one, or one removed) requeues:
- the product's costo SI from the earlier of the old and new `fecha_desde` (`costo_si_encolar`): the recompute
  rebuilds the whole history and re-freezes the sales from the changed day, with backups;
- every active sell out campaign that reaches the product and ends on or after that day (`sell_out_alcance`), so
  the allocator rebuilds it with the product's sell out exclusions applied or lifted.
"""

from typing import List

from app.services.sell_out.queue import CHANNEL

UPGRADE_SQL: List[str] = [
    f"""
CREATE OR REPLACE FUNCTION costo_si_trg_override() RETURNS TRIGGER AS $t$
DECLARE
    desde DATE := NEW.fecha_desde;
BEGIN
    IF TG_OP = 'UPDATE' AND OLD.fecha_desde < desde THEN
        desde := OLD.fecha_desde;
    END IF;
    PERFORM costo_si_encolar(NEW.item_id, desde);
    INSERT INTO sell_out_dirty (campana_id)
    SELECT DISTINCT a.campana_id
    FROM productos_erp AS p
    CROSS JOIN LATERAL sell_out_alcance(p.item_id, p.marca, p.categoria, p.subcategoria_id) AS a
    WHERE p.item_id = NEW.item_id AND a.fecha_hasta >= desde
    ORDER BY 1
    ON CONFLICT (campana_id) DO UPDATE SET enqueued_at = now(), attempts = 0, last_error = NULL;
    IF FOUND THEN
        PERFORM pg_notify('{CHANNEL}', '');
    END IF;
    RETURN NULL;
END
$t$ LANGUAGE plpgsql
""",
    "CREATE TRIGGER costo_si_override AFTER INSERT OR UPDATE ON costo_si_overrides FOR EACH ROW "
    "EXECUTE FUNCTION costo_si_trg_override()",
]

DOWNGRADE_SQL: List[str] = [
    "DROP TRIGGER IF EXISTS costo_si_override ON costo_si_overrides",
    "DROP FUNCTION IF EXISTS costo_si_trg_override()",
]
