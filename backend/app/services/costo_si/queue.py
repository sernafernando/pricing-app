"""The `costo_si_dirty` queue: which products must have their costo SI recomputed, and from which date (S8).

No cron: row triggers queue the product (earliest date wins, NULL = whole history) and `pg_notify('sell_dirty')`, the
channel `sell.drain` already listens on; the drain recomputes them after the sale lines (`drenar`). Writers:

- a Compras sell in: `sell_in_compra_items` (insert / update / delete), `sell_in_compras` (update: voided, amounts)
  and its operations `sell_in_compra_pedidos`; from the purchase date;
- a brand bonus of the sale-cost kind (the loyalty, S6) and its models: `sell_in_bonos_marca`, `sell_in_bono_items`;
  every product of its scope, from `fecha_desde`;
- a purchase link: `pedido_compra_facturas` (an invoice linked to or unlinked from a Compras operation, S7) and a PM
  FX correction `costo_si_factura_tc`; the invoice's products, from its date;
- the GBP sync (`app.scripts.sync_all_incremental`, every 5 minutes) bringing a purchase document or an annulment
  (owner L45: "tiene que actualizarse el costo de un producto puntual cuando entra una factura"): a purchase line in
  `tb_item_transactions` queues its product from the invoice date; a purchase header in `tb_commercial_transactions`
  queues the lines already synced (a line can arrive in an earlier run than its header); an annulment header queues the
  products of the documents it annuls (same `supp_id` + `ct_docnumber`, as `v_facturas_compra_vigentes` matches it).
  These two never raise: the line sync rolls back its uncommitted batch on any error and then resumes after
  `max(it_transaction)`, so an error here would lose ERP lines for good. A skipped enqueue is logged as a WARNING.
- a list 1 cost row the GBP sync writes to `tb_item_cost_list_history` (L45: "se modifica el costo manualmente en el
  ERP"): its product, from the row's day; every product resets from a manual row's timestamp (L23, L62).

- a combo's bill of materials (`combos.store.apply`, every `combos.sync`): a combo's costo SI is its components' sum
  read with the CURRENT bill of materials on every date, so a changed combo is queued with `bom_desde` = today (ART):
  a bill of materials has no history, its change is effective today and never re-costs an earlier sale (owner
  L0212-gbp-18) (`encolar_combos`). Its recompute stores nothing (S11), so the drain dispatches its follow-ups from
  `bom_desde` (`drenar`). A combo queued by anything else (a brand bonus, a list cost row, the daily pass) carries no
  `bom_desde` and dispatches nothing: its components' own changes already reach it (`lote.combos_con`).

The daily `stock.snapshot` job still queues every product, sell in or not (L21) (`encolar_vigentes`): the safety net
for whatever the sync triggers missed or skipped.

`UPGRADE_SQL`/`DOWNGRADE_SQL` are the live definition; the migration `20261125_costo_si` carries a frozen copy, then
`20261125_costo_si_bono_unidad` and `20261126_costo_si_triggers_erp` change it.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.costo_si import despues, recompute

logger = logging.getLogger(__name__)

CHANNEL = "sell_dirty"
MAX_ATTEMPTS = 5

_ENCOLAR = """
CREATE OR REPLACE FUNCTION costo_si_encolar(p_item integer, p_desde date) RETURNS void AS $f$
BEGIN
    IF p_item IS NULL THEN
        RETURN;
    END IF;
    INSERT INTO costo_si_dirty (item_id, desde) VALUES (p_item, p_desde)
    ON CONFLICT (item_id) DO UPDATE
    SET desde = CASE WHEN costo_si_dirty.desde IS NULL OR EXCLUDED.desde IS NULL THEN NULL
                     ELSE LEAST(costo_si_dirty.desde, EXCLUDED.desde) END,
        enqueued_at = now(), attempts = 0, last_error = NULL;
    PERFORM pg_notify('sell_dirty', '');
END
$f$ LANGUAGE plpgsql
"""

_COMPRA_ITEM = """
CREATE OR REPLACE FUNCTION costo_si_trg_compra_item() RETURNS TRIGGER AS $t$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        PERFORM costo_si_encolar(OLD.item_id, (SELECT fecha_compra FROM sell_in_compras WHERE id = OLD.compra_id));
    END IF;
    IF TG_OP <> 'DELETE' THEN
        PERFORM costo_si_encolar(NEW.item_id, (SELECT fecha_compra FROM sell_in_compras WHERE id = NEW.compra_id));
    END IF;
    RETURN NULL;
END
$t$ LANGUAGE plpgsql
"""

_COMPRA = """
CREATE OR REPLACE FUNCTION costo_si_trg_compra() RETURNS TRIGGER AS $t$
BEGIN
    PERFORM costo_si_encolar(ci.item_id, LEAST(OLD.fecha_compra, NEW.fecha_compra))
    FROM sell_in_compra_items ci WHERE ci.compra_id = NEW.id;
    RETURN NULL;
END
$t$ LANGUAGE plpgsql
"""

# A link added, removed or moved (UPDATE: both the old and the new sell in) re-dates its products.
_COMPRA_PEDIDO = """
CREATE OR REPLACE FUNCTION costo_si_encolar_compra(p_compra bigint) RETURNS void AS $f$
BEGIN
    PERFORM costo_si_encolar(ci.item_id, c.fecha_compra)
    FROM sell_in_compra_items ci JOIN sell_in_compras c ON c.id = ci.compra_id WHERE ci.compra_id = p_compra;
END
$f$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION costo_si_trg_compra_pedido() RETURNS TRIGGER AS $t$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        PERFORM costo_si_encolar_compra(OLD.compra_id);
    END IF;
    IF TG_OP <> 'DELETE' THEN
        PERFORM costo_si_encolar_compra(NEW.compra_id);
    END IF;
    RETURN NULL;
END
$t$ LANGUAGE plpgsql
"""

# A Compras operation's TC (S4: the pedido TC, manual first) feeds the FX of every invoice linked to it.
_PEDIDO_TC = """
CREATE OR REPLACE FUNCTION costo_si_trg_pedido_tc() RETURNS TRIGGER AS $t$
BEGIN
    PERFORM costo_si_encolar_factura(pf.ct_transaction_id) FROM pedido_compra_facturas pf WHERE pf.pedido_id = NEW.id;
    RETURN NULL;
END
$t$ LANGUAGE plpgsql
"""

# A product's brand or category decides which loyalty bonuses reach it (S6): its whole history again.
# `productos_erp` is written by the ERP master sync (`erp_sync`): same never-raise, never-wait-past-1-s rule as `_ERP`.
_PRODUCTO = """
CREATE OR REPLACE FUNCTION costo_si_trg_producto() RETURNS TRIGGER
SET lock_timeout = '1s'
AS $t$
BEGIN
    IF current_setting('costo_si.erp_sin_cola', true) = 'on' THEN
        RETURN NULL;
    END IF;
    BEGIN
        PERFORM costo_si_encolar(NEW.item_id, NULL);
    EXCEPTION WHEN OTHERS THEN
        IF SQLSTATE = '55P03' THEN
            PERFORM set_config('costo_si.erp_sin_cola', 'on', true);
        END IF;
        RAISE WARNING 'costo_si: product % not queued after its brand/category change: % %', NEW.item_id, SQLSTATE, SQLERRM;
    END;
    RETURN NULL;
END
$t$ LANGUAGE plpgsql
"""

# The products a sale-cost % bonus reaches (`fuentes._BONOS_SQL`'s scope rule), for OLD and NEW.
_BONO = """
CREATE OR REPLACE FUNCTION costo_si_encolar_bono(r sell_in_bonos_marca) RETURNS void AS $f$
BEGIN
    IF r.base = 'costo_venta' AND r.tipo IN ('porcentaje', 'por_unidad', 'monto_total') THEN
        PERFORM costo_si_encolar(p.item_id, r.fecha_desde)
        FROM productos_erp p
        WHERE (r.alcance = 'marca' AND p.marca = r.marca AND (r.categoria IS NULL OR p.categoria = r.categoria))
           OR (r.alcance = 'categoria' AND p.categoria = r.categoria)
           OR (r.alcance = 'modelos' AND p.item_id IN (SELECT bi.item_id FROM sell_in_bono_items bi WHERE bi.bono_id = r.id));
    END IF;
END
$f$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION costo_si_trg_bono() RETURNS TRIGGER AS $t$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        PERFORM costo_si_encolar_bono(OLD);
    END IF;
    IF TG_OP <> 'DELETE' THEN
        PERFORM costo_si_encolar_bono(NEW);
    END IF;
    RETURN NULL;
END
$t$ LANGUAGE plpgsql
"""

_BONO_ITEM = """
CREATE OR REPLACE FUNCTION costo_si_trg_bono_item() RETURNS TRIGGER AS $t$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        PERFORM costo_si_encolar(OLD.item_id, (SELECT fecha_desde FROM sell_in_bonos_marca WHERE id = OLD.bono_id));
    END IF;
    IF TG_OP <> 'DELETE' THEN
        PERFORM costo_si_encolar(NEW.item_id, (SELECT fecha_desde FROM sell_in_bonos_marca WHERE id = NEW.bono_id));
    END IF;
    RETURN NULL;
END
$t$ LANGUAGE plpgsql
"""

# Both `pedido_compra_facturas` (ct_transaction_id) and `costo_si_factura_tc` (ct_transaction) point at an invoice.
_FACTURA = """
CREATE OR REPLACE FUNCTION costo_si_encolar_factura(p_ct bigint) RETURNS void AS $f$
BEGIN
    PERFORM costo_si_encolar(it.item_id, ct.ct_date::date)
    FROM tb_item_transactions it JOIN tb_commercial_transactions ct ON ct.ct_transaction = it.ct_transaction
    WHERE it.ct_transaction = p_ct;
END
$f$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION costo_si_trg_factura() RETURNS TRIGGER AS $t$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        PERFORM costo_si_encolar_factura((to_jsonb(OLD) ->> TG_ARGV[0])::bigint);
    END IF;
    IF TG_OP <> 'DELETE' THEN
        PERFORM costo_si_encolar_factura((to_jsonb(NEW) ->> TG_ARGV[0])::bigint);
    END IF;
    RETURN NULL;
END
$t$ LANGUAGE plpgsql
"""

# The GBP sync (owner L45). Each body runs in its own exception block: whatever fails (a lock, a missing row, a bug)
# is a WARNING and the ERP row still lands. Purchase = `tb_sale_document.sd_ispurchase` (a credit note too: queuing it
# costs one idempotent recompute); never the view `v_facturas_compra_vigentes`, too costly per row.
#
# Never a wait the block cannot catch: a `statement_timeout` (57014 query_canceled, 60 s on the app role) escapes
# `WHEN OTHERS`, rolls the sync batch back and loses its ERP lines. The enqueue can wait on a `costo_si_dirty` row:
# the one the drain holds `FOR UPDATE` while it recomputes that product, or every row of the 06:00
# `encolar_vigentes` upsert until it commits. So each body waits at most `lock_timeout` (1 s, 55P03, caught), and
# the first such timeout turns the enqueue off for the rest of that sync transaction (`costo_si.erp_sin_cola`): the
# ORM sends up to 100 lines as ONE multi-row INSERT, so 1 s per line would add up past the statement timeout. What
# is skipped is logged and the daily pass brings it in.
_ERP = """
CREATE OR REPLACE FUNCTION costo_si_trg_erp_item() RETURNS TRIGGER
SET lock_timeout = '1s'
AS $t$
BEGIN
    IF current_setting('costo_si.erp_sin_cola', true) = 'on' THEN
        RETURN NULL;
    END IF;
    BEGIN
        PERFORM costo_si_encolar(NEW.item_id, ct.ct_date::date)
        FROM tb_commercial_transactions ct JOIN tb_sale_document sd ON sd.sd_id = ct.sd_id
        WHERE ct.ct_transaction = NEW.ct_transaction AND sd.sd_ispurchase AND NOT sd.sd_isannulment;
    EXCEPTION WHEN OTHERS THEN
        IF SQLSTATE = '55P03' THEN
            PERFORM set_config('costo_si.erp_sin_cola', 'on', true);
        END IF;
        RAISE WARNING 'costo_si: ERP line % (product %) not queued: % %', NEW.it_transaction, NEW.item_id, SQLSTATE, SQLERRM;
    END;
    RETURN NULL;
END
$t$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION costo_si_trg_erp_ct() RETURNS TRIGGER
SET lock_timeout = '1s'
AS $t$
DECLARE
    doc tb_sale_document%ROWTYPE;
BEGIN
    IF current_setting('costo_si.erp_sin_cola', true) = 'on' THEN
        RETURN NULL;
    END IF;
    BEGIN
        SELECT * INTO doc FROM tb_sale_document WHERE sd_id = NEW.sd_id;
        IF doc.sd_isannulment THEN
            PERFORM costo_si_encolar_factura(a.ct_transaction)
            FROM tb_commercial_transactions a
            WHERE a.supp_id = NEW.supp_id AND a.ct_docnumber = NEW.ct_docnumber
              AND a.ct_transaction <> NEW.ct_transaction;
        ELSIF doc.sd_ispurchase THEN
            PERFORM costo_si_encolar_factura(NEW.ct_transaction);
        END IF;
    EXCEPTION WHEN OTHERS THEN
        IF SQLSTATE = '55P03' THEN
            PERFORM set_config('costo_si.erp_sin_cola', 'on', true);
        END IF;
        RAISE WARNING 'costo_si: ERP document % not queued: % %', NEW.ct_transaction, SQLSTATE, SQLERRM;
    END;
    RETURN NULL;
END
$t$ LANGUAGE plpgsql
"""

# A list 1 cost row from the GBP sync (L45: "se modifica el costo manualmente en el ERP"): the product from that row's
# day; an UPDATE that changes the price or the timestamp, from the earlier of both days. The sync re-writes rows it
# already has, so an UPDATE that changes neither queues nothing (the trigger's WHEN). Same never-raise rule as `_ERP`.
_LISTA = """
CREATE OR REPLACE FUNCTION costo_si_trg_lista() RETURNS TRIGGER
SET lock_timeout = '1s'
AS $t$
BEGIN
    IF current_setting('costo_si.erp_sin_cola', true) = 'on' THEN
        RETURN NULL;
    END IF;
    BEGIN
        IF TG_OP = 'UPDATE' THEN
            PERFORM costo_si_encolar(NEW.item_id, LEAST(OLD.iclh_cd, NEW.iclh_cd)::date);
            IF OLD.item_id IS DISTINCT FROM NEW.item_id THEN
                PERFORM costo_si_encolar(OLD.item_id, OLD.iclh_cd::date);
            END IF;
        ELSE
            PERFORM costo_si_encolar(NEW.item_id, NEW.iclh_cd::date);
        END IF;
    EXCEPTION WHEN OTHERS THEN
        IF SQLSTATE = '55P03' THEN
            PERFORM set_config('costo_si.erp_sin_cola', 'on', true);
        END IF;
        RAISE WARNING 'costo_si: list cost row % (product %) not queued: % %', NEW.iclh_id, NEW.item_id, SQLSTATE, SQLERRM;
    END;
    RETURN NULL;
END
$t$ LANGUAGE plpgsql
"""

_TRIGGERS_LISTA = [
    ("tb_item_cost_list_history", "costo_si_lista", "INSERT", "costo_si_trg_lista()", "NEW.coslis_id = 1"),
    (
        "tb_item_cost_list_history",
        "costo_si_lista_cambio",
        "UPDATE",
        "costo_si_trg_lista()",
        "(OLD.coslis_id = 1 OR NEW.coslis_id = 1) AND (OLD.iclh_price IS DISTINCT FROM NEW.iclh_price "
        "OR OLD.iclh_cd IS DISTINCT FROM NEW.iclh_cd OR OLD.item_id IS DISTINCT FROM NEW.item_id "
        "OR OLD.coslis_id IS DISTINCT FROM NEW.coslis_id OR OLD.curr_id IS DISTINCT FROM NEW.curr_id)",
    ),
]

_TRIGGERS_ERP = [
    ("tb_commercial_transactions", "costo_si_erp_ct", "INSERT", "costo_si_trg_erp_ct()"),
    ("tb_item_transactions", "costo_si_erp_item", "INSERT", "costo_si_trg_erp_item()"),
]

_FUNCIONES_ERP = ["costo_si_trg_erp_ct()", "costo_si_trg_erp_item()"]

_TRIGGERS = [
    ("sell_in_compra_items", "costo_si_compra_item", "INSERT OR UPDATE OR DELETE", "costo_si_trg_compra_item()"),
    ("sell_in_compras", "costo_si_compra", "UPDATE", "costo_si_trg_compra()"),
    (
        "sell_in_compra_pedidos",
        "costo_si_compra_pedido",
        "INSERT OR UPDATE OR DELETE",
        "costo_si_trg_compra_pedido()",
    ),
    ("sell_in_bonos_marca", "costo_si_bono", "INSERT OR UPDATE OR DELETE", "costo_si_trg_bono()"),
    ("sell_in_bono_items", "costo_si_bono_item", "INSERT OR UPDATE OR DELETE", "costo_si_trg_bono_item()"),
    (
        "pedido_compra_facturas",
        "costo_si_factura",
        "INSERT OR UPDATE OR DELETE",
        "costo_si_trg_factura('ct_transaction_id')",
    ),
    (
        "costo_si_factura_tc",
        "costo_si_factura_tc",
        "INSERT OR UPDATE OR DELETE",
        "costo_si_trg_factura('ct_transaction')",
    ),
    (
        "pedidos_compra",
        "costo_si_pedido_tc",
        "UPDATE OF tipo_cambio, tipo_cambio_manual",
        "costo_si_trg_pedido_tc()",
        "OLD.tipo_cambio IS DISTINCT FROM NEW.tipo_cambio "
        "OR OLD.tipo_cambio_manual IS DISTINCT FROM NEW.tipo_cambio_manual",
    ),
    (
        "productos_erp",
        "costo_si_producto",
        "UPDATE OF marca, categoria",
        "costo_si_trg_producto()",
        "OLD.marca IS DISTINCT FROM NEW.marca OR OLD.categoria IS DISTINCT FROM NEW.categoria",
    ),
]

_FUNCIONES = [
    "costo_si_trg_producto()",
    "costo_si_trg_pedido_tc()",
    "costo_si_encolar_compra(bigint)",
    "costo_si_trg_factura()",
    "costo_si_encolar_factura(bigint)",
    "costo_si_trg_bono_item()",
    "costo_si_trg_bono()",
    "costo_si_encolar_bono(sell_in_bonos_marca)",
    "costo_si_trg_compra_pedido()",
    "costo_si_trg_compra()",
    "costo_si_trg_compra_item()",
    "costo_si_encolar(integer, date)",
]


def _crear(table: str, name: str, events: str, fn: str, cuando: str = "") -> str:
    when = f" WHEN ({cuando})" if cuando else ""
    return f"CREATE TRIGGER {name} AFTER {events} ON {table} FOR EACH ROW{when} EXECUTE FUNCTION {fn}"


UPGRADE_SQL: List[str] = [
    _ENCOLAR,
    _COMPRA_ITEM,
    _COMPRA,
    _COMPRA_PEDIDO,
    _BONO,
    _BONO_ITEM,
    _FACTURA,
    _PEDIDO_TC,
    _PRODUCTO,
] + [_crear(*t) for t in _TRIGGERS]

# `20261126_costo_si_triggers_erp`: the GBP sync triggers, after the rest (they call `costo_si_encolar_factura`).
UPGRADE_SQL_ERP: List[str] = [_ERP] + [_crear(*t) for t in _TRIGGERS_ERP]
DOWNGRADE_SQL_ERP: List[str] = [f"DROP TRIGGER IF EXISTS {t[1]} ON {t[0]}" for t in _TRIGGERS_ERP] + [
    f"DROP FUNCTION IF EXISTS {fn}" for fn in _FUNCIONES_ERP
]

# `20261126_costo_si_lista_mismo_dia`: the list-cost trigger (L45).
UPGRADE_SQL_LISTA: List[str] = [_LISTA] + [_crear(*t) for t in _TRIGGERS_LISTA]
DOWNGRADE_SQL_LISTA: List[str] = [f"DROP TRIGGER IF EXISTS {t[1]} ON {t[0]}" for t in _TRIGGERS_LISTA] + [
    "DROP FUNCTION IF EXISTS costo_si_trg_lista()"
]

UPGRADE_SQL = UPGRADE_SQL + UPGRADE_SQL_ERP + UPGRADE_SQL_LISTA

DOWNGRADE_SQL: List[str] = (
    DOWNGRADE_SQL_LISTA
    + DOWNGRADE_SQL_ERP
    + [f"DROP TRIGGER IF EXISTS {t[1]} ON {t[0]}" for t in _TRIGGERS]
    + [f"DROP FUNCTION IF EXISTS {fn}" for fn in _FUNCIONES]
)


_VIGENTES_SQL = """
    SELECT DISTINCT item_id FROM costo_si_pasos
    UNION SELECT ci.item_id FROM sell_in_compra_items ci
          JOIN sell_in_compras c ON c.id = ci.compra_id AND c.estado = 'activa'
    UNION SELECT p.item_id FROM sell_in_bonos_marca b JOIN productos_erp p
            ON (b.alcance = 'marca' AND p.marca = b.marca AND (b.categoria IS NULL OR p.categoria = b.categoria))
            OR (b.alcance = 'categoria' AND p.categoria = b.categoria)
          WHERE b.estado = 'activa' AND b.base = 'costo_venta' AND b.tipo IN ('porcentaje', 'por_unidad', 'monto_total')
    UNION SELECT bi.item_id FROM sell_in_bono_items bi JOIN sell_in_bonos_marca b ON b.id = bi.bono_id
          WHERE b.estado = 'activa' AND b.base = 'costo_venta' AND b.tipo IN ('porcentaje', 'por_unidad', 'monto_total')
    UNION SELECT item_id FROM productos_erp
"""
# The last branch is L21: a product no sell in reaches has a costo SI too (from `fuentes.INICIO_SIN_SELL_IN`), and
# its purchase invoices outside Compras queue nothing, so the daily pass brings them in for every product. A combo
# is queued as well and the recompute stores nothing for it (S11).


def productos_vigentes(db: Session) -> List[int]:
    """Every product: with a costo SI, a Compras sell in, a sale-cost % bonus, or none of them (L21)."""
    return sorted(int(r[0]) for r in db.execute(text(_VIGENTES_SQL)))


def encolar_vigentes(db: Session) -> int:
    """Queues every product of `productos_vigentes` for a whole recompute (the daily pass that brings new purchase
    invoices in). Returns how many products were queued."""
    return (
        db.execute(
            text(f"""
        WITH encolados AS (
            INSERT INTO costo_si_dirty (item_id, desde) SELECT item_id, NULL FROM ({_VIGENTES_SQL}) productos
            ON CONFLICT (item_id) DO UPDATE SET desde = NULL, enqueued_at = now(), attempts = 0, last_error = NULL
            RETURNING 1
        )
        SELECT count(*) FROM encolados
    """)
        ).scalar()
        or 0
    )


# The longest `encolar_combos` waits for a combo row the drain holds `FOR UPDATE` (a whole recompute and its
# follow-ups). Past it the caller's transaction fails and rolls back, its bill of materials included: `combos.sync`
# retries next interval, never a bill of materials written without its follow-ups queued.
LOCK_TIMEOUT_COMBOS = "5s"

_ENCOLAR_COMBOS_SQL = text("""
    WITH encolados AS (
        INSERT INTO costo_si_dirty (item_id, desde, bom_desde)
        SELECT DISTINCT combo, CAST(NULL AS date), CAST(:hoy AS date) FROM unnest(CAST(:c AS integer[])) AS v(combo)
        ON CONFLICT (item_id) DO UPDATE
        SET bom_desde = LEAST(COALESCE(costo_si_dirty.bom_desde, EXCLUDED.bom_desde), EXCLUDED.bom_desde),
            enqueued_at = now(), attempts = 0, last_error = NULL
        RETURNING 1
    )
    SELECT count(*) FROM encolados
""")


def encolar_combos(db: Session, pares: Iterable[Tuple[int, int]]) -> int:
    """Queues every combo of `pares` (`(combo, component)`: the rows a bill-of-materials change wrote, removed ones
    included) with `bom_desde` = today (ART): a bill of materials has no history, so its change is effective today and
    only re-costs the combo's sales from today on; a sale before it keeps the cost of the day it was sold (owner
    L0212-gbp-18: "lo que puede pasar es que si hoy cambia el costo me recalcules una venta de ayer"). One row per
    combo, the earliest date wins; an already queued row keeps its `desde`. Waits at most `LOCK_TIMEOUT_COMBOS` for a
    row the drain holds, then raises (the caller rolls back and retries). Wakes the drain. Does not commit; returns the
    combos queued."""
    from app.services.costo_si import fuentes  # costo SI reads the combos package: import at call

    return _encolar_seguimientos(db, {int(c) for c, _ in pares}, datetime.now(fuentes.ZONA).date())


def encolar_seguimientos(db: Session, item_ids: Iterable[int], desde: date) -> int:
    """Queues `item_ids` so the drain dispatches their follow-ups (`despues.despachar`) from `desde` even when their
    costo SI does not change: the same `bom_desde` mark `encolar_combos` uses, for a change outside costo SI that the
    follow-ups must still re-cost (the dated Costo D %, `app.services.costo_d_recalculo`). The earliest date wins; an
    already queued row keeps its `desde`. Waits at most `LOCK_TIMEOUT_COMBOS` for a row the drain holds, then raises.
    Wakes the drain. Does not commit; returns the products queued."""
    return _encolar_seguimientos(db, {int(i) for i in item_ids}, desde)


def _encolar_seguimientos(db: Session, item_ids: Set[int], desde: date) -> int:
    if not item_ids:
        return 0
    params = {"c": sorted(item_ids), "hoy": desde}
    previo = db.execute(text("SHOW lock_timeout")).scalar()
    db.execute(text("SELECT set_config('lock_timeout', :t, true)"), {"t": LOCK_TIMEOUT_COMBOS})
    encolados = db.execute(_ENCOLAR_COMBOS_SQL, params).scalar() or 0
    db.execute(text("SELECT set_config('lock_timeout', :t, true)"), {"t": previo})  # the caller's, back
    db.execute(text(f"SELECT pg_notify('{CHANNEL}', '')"))
    return encolados


def hay_pendientes(db: Session) -> bool:
    return db.execute(
        text("SELECT EXISTS (SELECT 1 FROM costo_si_dirty WHERE attempts < :max)"), {"max": MAX_ATTEMPTS}
    ).scalar()


def _reclamar(db: Session, excluidos: Set[int]) -> Optional[tuple]:
    return db.execute(
        text("""
            SELECT item_id, desde, bom_desde FROM costo_si_dirty
            WHERE attempts < :max AND NOT (item_id = ANY(:excluidos))
            ORDER BY enqueued_at, item_id
            LIMIT 1 FOR UPDATE SKIP LOCKED
        """),
        {"max": MAX_ATTEMPTS, "excluidos": sorted(excluidos)},
    ).first()


def _cobrar(db: Session, item_id: int, error: str) -> int:
    return (
        db.execute(
            text(
                "UPDATE costo_si_dirty SET attempts = attempts + 1, last_error = :e WHERE item_id = :i RETURNING attempts"
            ),
            {"i": item_id, "e": error[:2000]},
        ).scalar()
        or 0
    )


@dataclass
class Drenado:
    productos: int = 0
    cambiados: int = 0
    fallidos: Dict[int, str] = field(default_factory=dict)


def drenar(
    session_factory: Callable[[], object],
    deadline: datetime,
    *,
    is_transient: Callable[[BaseException], bool],
) -> Drenado:
    """Recomputes the queued products, one per transaction, until the queue is empty or the deadline passes. A product
    that fails is charged in its own transaction and not retried in this run; it parks after `MAX_ATTEMPTS` until a
    new change re-queues it. A transient error charges nothing and stops the run. A recompute that changed the history
    calls `despues.despachar` before its commit (L15, Q3); so does a combo queued by its bill of materials, from its
    `bom_desde` (`encolar_combos`). One dispatch per product, from the earlier of the two."""
    out = Drenado()
    while datetime.now(timezone.utc) < deadline:
        item_id: Optional[int] = None
        try:
            with session_factory() as db:
                fila = _reclamar(db, set(out.fallidos))
                if fila is None:
                    break
                item_id, desde, bom_desde = int(fila[0]), fila[1], fila[2]
                motivo = f"recalculo desde {desde.isoformat()}" if desde else "recalculo completo"
                resultado = recompute.recalcular(db, item_id, motivo=motivo)
                # What follows the average (L15, Q3), in the same transaction, once: from the first date the history
                # changed, or a combo's bill of materials (`encolar_combos`; a combo's recompute stores nothing).
                seguir = [d for d in (resultado.desde, bom_desde) if d is not None]
                if seguir:
                    despues.despachar(db, item_id, min(seguir))
                db.execute(text("DELETE FROM costo_si_dirty WHERE item_id = :i"), {"i": item_id})
                db.commit()
            out.productos += 1
            out.cambiados += 1 if resultado.desde is not None else 0
        except Exception as exc:
            if item_id is None:
                raise  # nothing was claimed: not a product's fault
            if is_transient(exc):
                logger.warning("costo_si: transient error on product %s, nothing charged; stopping: %s", item_id, exc)
                break
            logger.exception("costo_si: product %s not recomputed", item_id)
            out.fallidos[item_id] = f"{type(exc).__name__}: {exc}"
            with session_factory() as db:
                attempts = _cobrar(db, item_id, out.fallidos[item_id])
                db.commit()
            if attempts >= MAX_ATTEMPTS:
                logger.error("costo_si: product %s parked after %s attempts: %s", item_id, attempts, exc)
    return out
