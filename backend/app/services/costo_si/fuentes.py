"""What the costo SI engine reads, per product (S2-S7, S11; queries from handoffs/sell-in-costo-si-t1.md).

- Start (S2): the first sell-in date: the earliest brand bonus that reaches the product (`fecha_desde`) or the earliest
  purchase invoice a Compras sell in reaches. Its cost: the `tb_item_cost_list_history` row (list 1, USD) in force at
  00:00 of that day, i.e. the last row of an earlier day, so a same-day typo corrected minutes later never counts.
- Purchases (S4): every purchase invoice (`v_facturas_compra_vigentes`, 'FACTURA') of the product, dated by the
  supplier invoice date `ct_date`, at its net unit price. FX for ARS: a PM correction (`costo_si_factura_tc`), else
  the linked Compras operation's TC (manual first), else `tipo_cambio.venta` on the invoice date (or the latest
  before it).
- Sell ins (S5, S6): the active Compras sell ins (`sell_in_compras`) of the operations the invoice is linked to, as a
  % of the item's net base; plus every active sell-in line of the sale-cost kind (`sell_in_bonos_marca`, a tactical's
  included: "si algo se cargo por sell in, es sell in, no se discute", L4.2), % or per unit, on the purchases of its
  scope dated in its range, from any supplier and linked to Compras or not (S7). Without topes it is the loyalty
  (L5, L7.2: every invoice); with `tope_unidades` / `tope_monto` it covers only the first units / amount, used up over
  the scope's stock on hand and then its invoices in date order (`aplicar_topes`). A per-unit amount is taken as the
  % of the invoice's net it is. A lump sum (`monto_total`) is a per-unit amount: the total over its `tope_unidades`
  (L25). Sell-out lines (`sell_out_campanas`) are on the sale, never here (L12).
- Stock on hand (owner L41, "todo aplica igual"): every such line also lands on the product's available stock at 00:00
  of its first day, the starting stock when it starts with the product, valued at the average in force (`Aplicacion`).
  Its units come first in the line's walk, before any invoice, so they use up its topes like invoice units.
- Available stock at 00:00 of a day (S3): principal = GBP depot 1 physical minus the units of sale orders generated
  and not invoiced at that instant (pending transfers to Full, customer 2849, do not count: the units still exist).
  Full = Mercado Libre's Full available stock, NOT GBP depot 17 (L8): walked back from the next ML reading the app
  stores (the Auditoría's daily photo, else today's ML stock) with the stored Full sales and the GBP remitos into
  Full (`full_ml`, L11; no Mercado Libre call). A day with a costo SI photo (`costo_si_stock_diario`) reads it
  instead.
- Pricing overrides (owner L69-L74, `overrides_vigentes`): each one in force (from the product's start through today,
  in its cost currency) is a reset at 00:00 of its day, or from the instant it was typed when typed on its own day
  (`Lista.override`). While it governs, the sell ins it excludes (by load mode or by line; every one when fijo) are
  not netted on this product's purchases or stock on hand. A Compras sell in an invoice-based line generated answers
  to that line's Alcance and id (`Lineas`), one loaded directly to Factura. This product's units are left out of the
  excluded sale-cost lines' walks, so they do not use up a cap: exactly as if the product were outside the line's
  scope (`porcentajes_de_bonos`); an invoice-based line's cap does the same in its reconcile
  (`sell_in.bonos._fuera_del_tope`). The other products of such a capped line are requeued by the service that loads
  or removes the override (`overrides.encolar_lineas`).
- Combos (S11, L7.1) have no stock, purchases or sell ins of their own: the engine never computes one (`es_combo`);
  their cost is their components' at read time. A PC (cat 47) with a bill of materials too (L22: "las pcs son la suma
  de sus componentes el costo"); the base product's own costo SI is the one its part takes. A PC WITHOUT a bill of
  materials is a product like any other and its own invoices make its costo SI (L-TAPO-2, owner: "una AIO HP no es un
  combo, es una PC All in One producida por HP ... ahí debería sumar las partes, el sell in aplica a la aio base").
"""

from __future__ import annotations

import calendar
import logging
from bisect import bisect_right
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Dict, FrozenSet, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Session
from sqlalchemy.types import BigInteger

from app.services.pricing_calculator import moneda_de
from app.services.costo_si import full_ml
from app.services.costo_si import overrides_vigentes, sospechas
from app.services.costo_si.overrides_vigentes import OverrideVigente, vigente_en
from app.services.costo_si.engine import (
    Aplicacion,
    Compra,
    Inicio,
    Lista,
    SellIn,
    neto_neto,
    redondear,
    resolver,
    sospechoso,
)

logger = logging.getLogger(__name__)

ZONA = ZoneInfo("America/Argentina/Buenos_Aires")
DEPOSITO_PRINCIPAL = 1
CLIENTE_TRANSFERENCIA_FULL = 2849
CURR_ARS = 1
CURR_USD = 2
MONEDAS = {CURR_ARS: "ARS", CURR_USD: "USD"}  # the purchase currencies costo SI knows how to convert
CURRS = {moneda: curr for curr, moneda in MONEDAS.items()}


class MonedaNoSoportada(ValueError):
    """An invoice in a currency costo SI cannot convert (or mixing currencies): the product is reported, not
    guessed."""


# Invoices dated before the start can still be entering stock after it (GBP loads them up to ~2 weeks late).
VENTANA_PREVIAS = timedelta(days=90)

# L21 (owner: "pero costo si tiene que ponderar las facturas por mas que no tengan s8" / "arranquemos desde el 01/11 y
# listo"): a product no sell in ever reached starts its average here, 00:00, with that instant's list cost and
# available stock (S2/S3), then every purchase invoice (S4) with no discount. A product with a sell in keeps its own.
INICIO_SIN_SELL_IN = date(2026, 11, 1)


def inicio_del_dia(dia: date) -> datetime:
    """00:00 of `dia`, naive, as GBP's mirror stores its timestamps (local time)."""
    return datetime.combine(dia, time.min)


def es_combo(db: Session, item_id: int) -> bool:
    """A combo, a PC included: its costo SI is its components' sum, read at read time (S11; L22 "las pcs son la suma
    de sus componentes el costo")."""
    combo = db.execute(text("SELECT 1 FROM combo_componentes WHERE combo_item_id = :i LIMIT 1"), {"i": item_id}).first()
    return combo is not None


def sin_historia(db: Session, item_id: int) -> bool:
    """No history of its own: a combo, a PC with a bill of materials included (L22). A PC without one has its own
    (L-TAPO-2)."""
    return es_combo(db, item_id)


# ---------------------------------------------------------------------------------------------------------- start

# Whether a tactical created it or not (the loyalty is bono 94, a line of tactical 38). A model's own value replaces
# the line's (`sell_in_bono_items`).
_BONOS_SQL = text("""
    SELECT b.id, b.tipo, COALESCE(bi.porcentaje, b.porcentaje) AS pct, COALESCE(bi.monto_unit, b.monto_unit) AS unit,
           b.fecha_desde, b.fecha_hasta, b.moneda, b.incluye_iva, b.tope_unidades, b.tope_monto, p.iva, b.monto_total,
           b.alcance
    FROM sell_in_bonos_marca b
    JOIN productos_erp p ON p.item_id = :i
    LEFT JOIN sell_in_bono_items bi ON bi.bono_id = b.id AND bi.item_id = :i
    WHERE b.estado = 'activa' AND b.base = 'costo_venta' AND b.tipo IN ('porcentaje', 'por_unidad', 'monto_total')
      AND ((b.alcance = 'marca' AND p.marca = b.marca AND (b.categoria IS NULL OR p.categoria = b.categoria))
        OR (b.alcance = 'categoria' AND p.categoria = b.categoria)
        OR (b.alcance = 'modelos' AND bi.id IS NOT NULL))
    ORDER BY b.id
""")


def sql_tc_factura(ct: str, fecha: str) -> str:
    """The rate (ARS per USD) of the purchase invoice `ct` dated `fecha` (SQL expressions), in S4 order: the PM's
    correction, the Compras operation's TC, the last rate on or before its date. The one source for what a line's caps
    used (`_LINEAS_SQL`) and what reading its amounts back uses (`generado`), so a cap left never drifts. Plain SQL
    both Postgres and SQLite run."""
    return f"""COALESCE(
             (SELECT m.tipo_cambio FROM costo_si_factura_tc m WHERE m.ct_transaction = {ct}),
             (SELECT COALESCE(pc.tipo_cambio_manual, pc.tipo_cambio) FROM pedido_compra_facturas pf
              JOIN pedidos_compra pc ON pc.id = pf.pedido_id
              WHERE pf.ct_transaction_id = {ct} AND COALESCE(pc.tipo_cambio_manual, pc.tipo_cambio) > 0
              ORDER BY pf.pedido_id LIMIT 1),
             (SELECT tc.venta FROM tipo_cambio tc WHERE tc.moneda = 'USD' AND tc.venta > 0
              AND tc.fecha <= {fecha} ORDER BY tc.fecha DESC LIMIT 1))"""


# The purchase lines a capped or per-unit line walks, oldest first: every invoice of its scope (`:solo` NULL) or of
# one product, dated in its range, with its own value per model, the product's VAT and the invoice's rate
# (`sql_tc_factura`).
_ALCANCE = """
    WITH alcance AS (
        SELECT p.item_id, COALESCE(bi.porcentaje, b.porcentaje) AS pct, COALESCE(bi.monto_unit, b.monto_unit) AS unit,
               p.iva
        FROM sell_in_bonos_marca b
        JOIN productos_erp p
          ON (b.alcance = 'marca' AND p.marca = b.marca AND (b.categoria IS NULL OR p.categoria = b.categoria))
          OR (b.alcance = 'categoria' AND p.categoria = b.categoria)
          OR b.alcance = 'modelos'
        LEFT JOIN sell_in_bono_items bi ON bi.bono_id = b.id AND bi.item_id = p.item_id
        WHERE b.id = :b AND (b.alcance <> 'modelos' OR bi.id IS NOT NULL)
          AND (CAST(:solo AS integer) IS NULL OR p.item_id = :solo)
    )
"""
_LINEAS_SQL = text(f"""{_ALCANCE}
    SELECT ct.ct_transaction, it.item_id, sum(it.it_qty) AS cantidad,
           sum(it.it_qty * it.it_price) / NULLIF(sum(it.it_qty), 0) AS precio, min(it.curr_id) AS curr_id,
           a.pct, a.unit, a.iva,
           {sql_tc_factura("ct.ct_transaction", "ct.ct_date::date")} AS tc, ct.ct_date::date AS fecha,
           min(it.it_cd) AS entrada
    FROM alcance a
    JOIN tb_item_transactions it ON it.item_id = a.item_id
    JOIN tb_commercial_transactions ct ON ct.ct_transaction = it.ct_transaction
    JOIN v_facturas_compra_vigentes v ON v.ct_transaction = ct.ct_transaction AND v.clasificacion = 'FACTURA'
    WHERE ct.ct_date >= :desde AND ct.ct_date < :hasta
    GROUP BY ct.ct_transaction, ct.ct_date, it.item_id, a.pct, a.unit, a.iva
    ORDER BY ct.ct_date, min(it.it_transaction), it.item_id
""")
# The products a line reaches (`:solo` alone, when given), with their own value, for their starting stock.
_ALCANCE_SQL = text(f"{_ALCANCE} SELECT item_id, pct, unit, iva FROM alcance ORDER BY item_id")
_TC_DIA_SQL = text("""
    SELECT venta FROM tipo_cambio WHERE moneda = 'USD' AND venta > 0 AND fecha <= :d ORDER BY fecha DESC LIMIT 1
""")

_PRIMERA_FACTURA_CON_SELL_IN_SQL = text("""
    SELECT min(ct.ct_date)::date
    FROM sell_in_compra_items ci
    JOIN sell_in_compras c ON c.id = ci.compra_id AND c.estado = 'activa'
    JOIN pedido_compra_facturas pf
      ON pf.pedido_id = c.bono_pedido_id
      OR pf.pedido_id IN (SELECT cp.pedido_compra_id FROM sell_in_compra_pedidos cp WHERE cp.compra_id = c.id)
    -- only the invoices that enter the average (S4): never a credit note or a voided invoice
    JOIN v_facturas_compra_vigentes v ON v.ct_transaction = pf.ct_transaction_id AND v.clasificacion = 'FACTURA'
    JOIN tb_commercial_transactions ct ON ct.ct_transaction = pf.ct_transaction_id
    JOIN tb_item_transactions it ON it.ct_transaction = ct.ct_transaction AND it.item_id = ci.item_id
    WHERE ci.item_id = :i
""")

_COSTO_LISTA_SQL = text("""
    SELECT iclh_price FROM tb_item_cost_list_history
    WHERE item_id = :i AND coslis_id = 1 AND COALESCE(curr_id, 1) = :curr AND iclh_cd < :t
    ORDER BY iclh_cd DESC, iclh_id DESC LIMIT 1
""")

# The same row as `_COSTO_LISTA_SQL`, with its timestamp: L58 compares its day with the last pre-start invoice's.
_LISTA_VIGENTE_SQL = text("""
    SELECT iclh_cd, iclh_price, iclh_id FROM tb_item_cost_list_history
    WHERE item_id = :i AND coslis_id = 1 AND COALESCE(curr_id, 1) = :curr AND iclh_cd < :t
    ORDER BY iclh_cd DESC, iclh_id DESC LIMIT 1
""")

# L23 + L45 + L62: every MANUAL list 1 row since `t0` (00:00 of the start) is a change in force from its own timestamp
# ("tiene que actualizarse el costo de un producto puntual cuando ... se modifica el costo manualmente en el ERP"),
# in its order, up to the end of `hoy`; naive local time like GBP's timestamps. The start itself keeps S2 (the row in
# force at its 00:00, `_COSTO_LISTA_SQL`).
# Not manual: GBP's own rewrite when it loads a purchase document of the item (`supp_id` set), written within
# `SEGUNDOS_REESCRITURA` of that document's load (`ct_cd`) by the same user. L-TAPO-2 (owner: "Un cambio de lista
# pegado a una factura no es manual"): the same minute, either side; Jukebox 981618's 45 rows were written 1.09 s before
# its `ct_cd` and a 1 s window reset them. Any such document counts, an invoice annulled later included (the
# row was still GBP's), and a NULL user on either side matches by time alone (nothing proves another person).
SEGUNDOS_REESCRITURA = 60
_CAMBIOS_LISTA_SQL = text(f"""
    SELECT h.iclh_cd, h.iclh_price FROM tb_item_cost_list_history h
    WHERE h.item_id = :i AND h.coslis_id = 1 AND COALESCE(h.curr_id, 1) = :curr AND h.iclh_cd >= :t0
      AND h.iclh_cd < CAST(:hoy AS timestamp) + interval '1 day'
      AND NOT EXISTS (
          SELECT 1 FROM tb_commercial_transactions ct
          JOIN tb_item_transactions it ON it.ct_transaction = ct.ct_transaction AND it.item_id = h.item_id
          WHERE ct.supp_id IS NOT NULL
            AND (ct.user_id = h.user_id_lastupdate OR ct.user_id IS NULL OR h.user_id_lastupdate IS NULL)
            AND ct.ct_cd BETWEEN h.iclh_cd - interval '{SEGUNDOS_REESCRITURA} second'
                             AND h.iclh_cd + interval '{SEGUNDOS_REESCRITURA} second'
      )
    ORDER BY h.iclh_cd, h.iclh_id
""")

# §7 at the start: the first list 1 cost > 0 on or after `t` (00:00 of the start), in the product's currency.
_PRIMER_COSTO_LISTA_SQL = text("""
    SELECT iclh_price, iclh_id FROM tb_item_cost_list_history
    WHERE item_id = :i AND coslis_id = 1 AND COALESCE(curr_id, 1) = :curr AND iclh_cd >= :t AND iclh_price > 0
    ORDER BY iclh_cd, iclh_id LIMIT 1
""")

_MONEDA_SQL = text("SELECT moneda_costo FROM productos_erp WHERE item_id = :i")


@dataclass(frozen=True)
class Bono:
    id: int
    porcentaje: Optional[Decimal]  # a % line; None on a per-unit one
    desde: date
    hasta: date
    monto_unit: Optional[Decimal] = None  # a per-unit line, in `moneda`
    moneda: str = "ARS"
    incluye_iva: bool = False
    tope_unidades: Optional[int] = None
    tope_monto: Optional[Decimal] = None  # in `moneda`
    alcance: str = "marca"  # its load mode as stored: what an override excludes it by (`excluye_bono`)

    @property
    def plano(self) -> bool:
        """The loyalty's shape: a % with no topes, the same % on every invoice."""
        return self.porcentaje is not None and self.tope_unidades is None and self.tope_monto is None


def sin_iva(valor: Decimal, iva: Optional[Decimal], bono_id: int, item_id: int) -> Decimal:
    """A line's value net of the product's VAT when the line says it includes it, % or per unit alike: the sale-cost
    path's rule (S33, `bonos_costo.valor_neto`). A product with no VAT rate fails: never guessed."""
    if iva is None:
        raise ValueError(f"bono {bono_id}: product {item_id} has no VAT rate")
    return valor / (1 + iva / 100)


def _dec(value) -> Optional[Decimal]:
    return Decimal(str(value)) if value is not None else None


def bonos_de(db: Session, item_id: int) -> List[Bono]:
    out = []
    for bid, tipo, pct, unit, desde, hasta, moneda, iva, tope_u, tope_m, alicuota, total, alcance in db.execute(
        _BONOS_SQL, {"i": item_id}
    ):
        if tipo == "porcentaje" and pct:
            pct = Decimal(pct)
            if iva and tope_u is None and tope_m is None:  # a plain line's % is used as it is: net of VAT here
                pct = sin_iva(pct, _dec(alicuota), bid, item_id).quantize(Decimal("0.0001"))
            out.append(Bono(bid, pct, desde, hasta, None, moneda, bool(iva), tope_u, _dec(tope_m), alcance))
        elif tipo == "por_unidad" and unit:
            out.append(Bono(bid, None, desde, hasta, Decimal(unit), moneda, bool(iva), tope_u, _dec(tope_m), alcance))
        elif tipo == "monto_total" and total and tope_u:
            # L25 "si es sell in y se divide se divide por una cantidad establecida": per unit, on that many units.
            out.append(Bono(bid, None, desde, hasta, _dec(total) / tope_u, moneda, bool(iva), tope_u, None, alcance))
        elif tipo == "monto_total":
            logger.warning("costo SI: bono %s is a lump sum with no tope_unidades to divide it by (L25); left out", bid)
    return out


# The key of a product's stock on hand among the lines a bonus walks (no invoice is 0).
EN_MANO = 0
CUATRO = Decimal("0.0001")


@dataclass(frozen=True)
class Linea:
    """One product's units on one purchase invoice, or its stock on hand on the line's first day (`ct_transaction`
    `EN_MANO`, in the product's currency), as a capped or per-unit line walks them."""

    ct_transaction: int
    item_id: int
    cantidad: int
    # Unit net, in the invoice's currency. On hand: its cost then, only to measure a money cap; None: unknown (§7).
    precio: Optional[Decimal]
    curr_id: Optional[int]
    porcentaje: Optional[Decimal]
    monto_unit: Optional[Decimal]
    iva: Optional[Decimal]
    tc: Optional[Decimal]  # ARS per USD
    fecha: Optional[date] = None  # the invoice's date; on hand: None (the line's first day)
    entrada: Optional[datetime] = None  # its goods entry (`Factura.entrada`); on hand: None (00:00 of the first day)


def _convertir(valor: Decimal, de: str, a: str, tc: Optional[Decimal], que: str) -> Decimal:
    """An amount from currency `de` to `a` at `tc` (ARS per USD); no rate fails, never guessed."""
    if de == a:
        return valor
    if not tc:
        raise ValueError(f"{que}: no exchange rate to bring it to {a}")
    return valor / tc if a == "USD" else valor * tc


def _en_moneda(valor: Decimal, curr_id: Optional[int], moneda: str, tc: Optional[Decimal], ct: int) -> Decimal:
    """An invoice amount in the line's currency."""
    return _convertir(valor, MONEDAS.get(curr_id, ""), moneda, tc, f"invoice {ct}")


def _sobre_stock(bono: Bono, ln: Linea, unidades: int, quedan_m: Optional[Decimal]) -> Tuple[Optional[SellIn], Decimal]:
    """(what the stock on hand of `ln` gets, the money it uses up in the line's currency). `unidades` of its stock are
    covered; a product with no stock gets what one unit would. A % is cut to the share of the stock covered; a per-unit
    amount is spread over the stock, in the product's currency, for the engine to turn into a % of its average."""
    cantidad = max(ln.cantidad, 0)
    parte = Decimal(unidades) / cantidad if cantidad else Decimal(1)
    unidades_m = unidades if cantidad else 1  # a product with no stock: one unit, to measure the money cap
    if ln.porcentaje is not None:
        pct = sin_iva(ln.porcentaje, ln.iva, bono.id, ln.item_id) if bono.incluye_iva else ln.porcentaje
        if quedan_m is None:
            return SellIn("bono", bono.id, (pct * parte).quantize(CUATRO, ROUND_HALF_UP)), Decimal(0)
        if ln.precio is None or ln.precio <= 0:
            raise ValueError(f"bono {bono.id}: product {ln.item_id} has no cost to measure its money cap on")
        precio = _convertir(ln.precio, MONEDAS[ln.curr_id], bono.moneda, ln.tc, f"bono {bono.id}")
        monto = min(precio * pct / 100 * unidades_m, quedan_m)
        pct = (monto / (precio * unidades_m) * 100) * parte if unidades_m else Decimal(0)
        return SellIn("bono", bono.id, pct.quantize(CUATRO, ROUND_HALF_UP)), (monto if cantidad else Decimal(0))
    unit = ln.monto_unit if ln.monto_unit is not None else (bono.monto_unit or Decimal(0))
    if bono.incluye_iva:
        unit = sin_iva(unit, ln.iva, bono.id, ln.item_id)
    monto = unit * unidades_m if quedan_m is None else min(unit * unidades_m, quedan_m)
    por_unidad = monto / unidades_m * parte if unidades_m else Decimal(0)
    en_producto = _convertir(por_unidad, bono.moneda, MONEDAS[ln.curr_id], ln.tc, f"bono {bono.id}")
    return SellIn("bono", bono.id, Decimal(0), en_producto), (monto if cantidad else Decimal(0))


def aplicar_topes(bono: Bono, lineas: Sequence[Linea]) -> Tuple[Dict[Tuple[int, int], Decimal], Dict[int, SellIn]]:
    """Pure: walking the lines in the given order (every product's stock on hand first, then the invoices oldest first)
    and using up the line's topes (units, then amount, in its currency) as it goes, so a cap can run out in the middle
    of an invoice: (the % of each (invoice, product)'s net it takes off, what each product's stock on hand gets)."""
    quedan_u = bono.tope_unidades
    quedan_m = bono.tope_monto
    out: Dict[Tuple[int, int], Decimal] = {}
    en_mano: Dict[int, SellIn] = {}
    for ln in lineas:
        mano = ln.ct_transaction == EN_MANO
        if ln.cantidad <= 0 and not mano:
            continue
        cantidad = max(ln.cantidad, 0)
        unidades = cantidad if quedan_u is None else max(min(cantidad, quedan_u), 0)
        if mano:
            con_lugar = (quedan_u is None or quedan_u > 0) and (quedan_m is None or quedan_m > 0)
            if con_lugar and (unidades or not cantidad):
                sell_in, usado = _sobre_stock(bono, ln, unidades, quedan_m)
                if sell_in is not None and (sell_in.porcentaje > 0 or (sell_in.monto_unit or 0) > 0):
                    en_mano[ln.item_id] = sell_in
                quedan_m = None if quedan_m is None else quedan_m - usado
            quedan_u = None if quedan_u is None else quedan_u - unidades
            continue
        # A % with no money cap needs no rate: it is the same % in any currency.
        if ln.porcentaje is not None and quedan_m is None:
            precio = ln.precio
        else:
            precio = _en_moneda(ln.precio, ln.curr_id, bono.moneda, ln.tc, ln.ct_transaction)
        if ln.porcentaje is not None:
            por_unidad = precio * ln.porcentaje / 100
        else:
            por_unidad = ln.monto_unit if ln.monto_unit is not None else (bono.monto_unit or Decimal(0))
        if bono.incluye_iva:
            por_unidad = sin_iva(por_unidad, ln.iva, bono.id, ln.item_id)
        neto = precio * cantidad
        # Never more than the purchase itself, so a money cap counts only what was really taken off.
        monto = min(por_unidad * unidades, neto)
        if quedan_m is not None:
            monto = max(min(monto, quedan_m), Decimal(0))
            quedan_m -= monto
        if quedan_u is not None:
            quedan_u -= unidades
        if monto > 0 and neto > 0:
            out[(ln.ct_transaction, ln.item_id)] = (monto / neto * 100).quantize(CUATRO)
    return out, en_mano


def lineas_de(db: Session, bono: Bono, item_id: Optional[int]) -> List[Linea]:
    """The purchase lines `bono` walks: its whole scope when it has topes (they are shared), else `item_id`'s."""
    filas = db.execute(
        _LINEAS_SQL,
        {
            "b": bono.id,
            "solo": item_id,
            "desde": inicio_del_dia(bono.desde),
            "hasta": inicio_del_dia(bono.hasta + timedelta(days=1)),
        },
    )
    return [
        Linea(
            ct,
            item,
            int(q or 0),
            Decimal(str(precio or 0)),
            curr,
            _dec(pct),
            _dec(unit),
            _dec(iva),
            _dec(tc),
            fecha,
            entrada,
        )
        for ct, item, q, precio, curr, pct, unit, iva, tc, fecha, entrada in filas
    ]


def lineas_en_mano(
    db: Session, bono: Bono, item_id: int, solo: Optional[int], propio: Dict[date, "EnMano"]
) -> List[Linea]:
    """The stock on hand on `bono`'s first day of every product it reaches (of `solo` alone, when given): what it walks
    before any invoice (owner L41: those units count toward its topes like invoice units). `propio`: `item_id`'s own,
    by day, already read; a combo or a PC has none. None before that day comes: the stock then is not known yet."""
    if bono.desde not in propio:
        return []
    tc = _dec(db.execute(_TC_DIA_SQL, {"d": bono.desde}).scalar())
    out = []
    for item, pct, unit, iva in db.execute(_ALCANCE_SQL, {"b": bono.id, "solo": solo}):
        m = propio[bono.desde] if item == item_id else en_mano(db, item, bono.desde, bono.tope_monto is not None)
        if m is not None:
            out.append(Linea(EN_MANO, item, m.stock, m.costo, CURRS[m.moneda], _dec(pct), _dec(unit), _dec(iva), tc))
    return out


def porcentajes_de_bonos(
    db: Session,
    item_id: int,
    bonos: Sequence[Bono],
    propio: Dict[date, "EnMano"],
    overrides: Optional[Sequence[OverrideVigente]] = None,
    hoy: Optional[date] = None,
) -> Tuple[Dict[int, Dict[int, Decimal]], Dict[int, SellIn]]:
    """({bono id: {ct_transaction: %}} for the lines that are not a plain % (capped or per unit), {bono id: what the
    product's stock on hand gets on its first day}). `propio`: the product's stock on hand on each bono's first day that
    has come (a bono starting later reaches no stock yet). `overrides`: the product's own (`overrides_de`); the other
    products a walk reaches are read here. A product's units an override excludes from a line are left out of its
    walk (owner L74: as if outside its scope), so they never use up its caps."""
    por_factura: Dict[int, Dict[int, Decimal]] = {}
    sobre_stock: Dict[int, SellIn] = {}
    recorridos: List[Tuple[Bono, List[Linea]]] = []
    for b in bonos:
        if b.plano:
            if b.desde in propio:
                sobre_stock[b.id] = SellIn("bono", b.id, b.porcentaje)
            continue
        solo = None if b.tope_unidades is not None or b.tope_monto is not None else item_id  # topes are shared
        recorridos.append((b, lineas_en_mano(db, b, item_id, solo, propio) + lineas_de(db, b, solo)))
    ventanas: Dict[int, List[OverrideVigente]] = {item_id: list(overrides)} if overrides else {}
    otros = {ln.item_id for _, lineas in recorridos for ln in lineas} - {item_id}
    if otros:
        ventanas.update(overrides_de(db, otros, hoy or datetime.now(ZONA).date()))
    for b, lineas in recorridos:
        if ventanas:
            lineas = [ln for ln in lineas if not _fuera_de_linea(ventanas.get(ln.item_id), b, ln)]
        pct, mano = aplicar_topes(b, lineas)
        por_factura[b.id] = {ct: v for (ct, item), v in pct.items() if item == item_id}
        if item_id in mano:
            sobre_stock[b.id] = mano[item_id]
    return por_factura, sobre_stock


def overrides_de(
    db: Session, item_ids, hoy: date, propios: Optional[Dict[int, Tuple[date, str]]] = None
) -> Dict[int, List[OverrideVigente]]:
    """The Pricing overrides (owner L69-L74) the engine honours, per product: the governing windows
    (`overrides_vigentes.de_items`, one query) of those dated from the product's start through `hoy` and in its cost
    currency, each window re-cut to end at the next one kept. One dated before the start (A2: the API refuses it, the
    start may move later), after today, or in another currency (the product's changed since: never a cost read in the
    wrong currency, logged) does not exist here. `propios`: {item: (start, currency)} already known; the others are
    read. Products with none are absent."""
    out: Dict[int, List[OverrideVigente]] = {}
    for item, ventanas in overrides_vigentes.de_items(db, item_ids).items():
        if propios and item in propios:
            inicio, moneda = propios[item]
        else:
            inicio = inicio_de(db, item)
            try:
                moneda = moneda_de_producto(db, item)
            except MonedaNoSoportada:
                continue  # its own recompute reports it
        if inicio is None:
            continue  # a combo or a PC: no costo SI of its own
        validas = []
        for v in ventanas:
            if v.moneda != moneda:
                logger.warning(
                    "costo SI: product %s override %s is in %s, its cost currency is %s: ignored",
                    item,
                    v.id,
                    v.moneda,
                    moneda,
                )
            elif inicio <= v.desde <= hoy:
                validas.append(v)
        if validas:
            out[item] = [
                replace(v, hasta=validas[k + 1].desde if k + 1 < len(validas) else None) for k, v in enumerate(validas)
            ]
    return out


# What an override excludes a sell in by (`_excluida`): a sale-cost line's stored Alcance per line id, and per Compras
# sell in the invoice-based line that generated it with that line's Alcance ((None, None): loaded directly).
@dataclass(frozen=True)
class Lineas:
    bonos: Dict[int, str] = field(default_factory=dict)
    compras: Dict[int, Tuple[Optional[int], Optional[str]]] = field(default_factory=dict)


def _excluida(v: Optional[OverrideVigente], origen: str, ref: int, lineas: Lineas) -> bool:
    """Whether a sell in (`SellIn.origen` / `ref`) does not apply under override `v`: every one under a fijo override,
    else the ones it excludes by load mode or by line (a Compras sell in an invoice-based line generated: by that
    line's, `excluye_compra`)."""
    if v is None:
        return False
    if not v.se_actualiza:
        return True
    if origen == "bono":
        return v.excluye_bono(ref, lineas.bonos.get(ref, ""))
    return v.excluye_compra(ref, *lineas.compras.get(ref, (None, None)))


def _fuera_de_linea(ventanas: Optional[Sequence[OverrideVigente]], b: Bono, ln: Linea) -> bool:
    """A product's units out of `b`'s walk: an override governing the invoice's goods entry (on hand: 00:00 of the
    line's first day) excludes the line (`vigente_en`)."""
    if not ventanas:
        return False
    if ln.ct_transaction == EN_MANO:
        v = vigente_en(ventanas, b.desde, inicio_del_dia(b.desde))
    else:
        v = vigente_en(ventanas, ln.fecha, ln.entrada)
    return v is not None and v.no_aplica_bono(b.id, b.alcance)


def _sin_excluidas(
    sell_ins: Sequence[SellIn],
    ventanas: Sequence[OverrideVigente],
    dia: date,
    lineas: Lineas,
    instante: Optional[datetime],
) -> Tuple[SellIn, ...]:
    """`sell_ins` applied on `dia` at `instante` (a purchase's goods entry; 00:00 on the stock on hand) less the ones
    the override governing that instant excludes (`vigente_en`: a same-day override from the instant it was typed)."""
    v = vigente_en(ventanas, dia, instante) if ventanas else None
    if v is None:
        return tuple(sell_ins)
    return tuple(s for s in sell_ins if not _excluida(v, s.origen, s.ref, lineas))


def primera_fecha_sell_in(db: Session, item_id: int, bonos: Sequence[Bono]) -> Optional[date]:
    """S2: the date the first sell in applies, None when none does."""
    fechas = [b.desde for b in bonos]
    factura = db.execute(_PRIMERA_FACTURA_CON_SELL_IN_SQL, {"i": item_id}).scalar()
    if factura is not None:
        fechas.append(factura)
    return min(fechas) if fechas else None


def moneda_de_producto(db: Session, item_id: int) -> str:
    """The product's cost currency, where its costo SI lives (L18): `moneda_costo` as the screens read it (blank or
    missing is ARS, `pricing_calculator.moneda_de`)."""
    moneda = moneda_de(db.execute(_MONEDA_SQL, {"i": item_id}).scalar())
    if moneda not in CURRS:
        raise MonedaNoSoportada(f"product {item_id}: cost currency {moneda}; costo SI knows {sorted(CURRS)}")
    return moneda


def costo_lista(db: Session, item_id: int, dia: date, moneda: str = "USD") -> Optional[Decimal]:
    """The list 1 cost in force at 00:00 of `dia`, from the history rows in `moneda` only (S2 in the product's
    currency: a row in the other currency is never converted). A row <= 0 is no cost (None), like the reader."""
    value = db.execute(_COSTO_LISTA_SQL, {"i": item_id, "t": inicio_del_dia(dia), "curr": CURRS[moneda]}).scalar()
    return Decimal(value) if value is not None and value > 0 else None


def cambios_de_lista(db: Session, item_id: int, inicio: Inicio, moneda: str, hoy: Optional[date] = None) -> List[Lista]:
    """L23 + L62, for every product, with or without sell in: each manual list-cost change after its start resets the
    costo SI to that cost from its own timestamp (L45), in the product's currency only: a step dated that day, ordered
    against the day's purchases by instant (`engine`). A row repeating the cost in force still resets (the average may
    have moved since), and so does the row the start borrowed (§7). A row <= 0 (no cost) moves nothing, and GBP's
    rewrite at an invoice load is not manual (`_CAMBIOS_LISTA_SQL`). The ERP sync's trigger queues the product when the
    row lands (`queue._LISTA`)."""
    hoy = hoy or datetime.now(ZONA).date()
    listas = []
    params = {"i": item_id, "curr": CURRS[moneda], "t0": inicio_del_dia(inicio.fecha), "hoy": hoy}
    stock: Dict[date, int] = {}
    for momento, valor in db.execute(_CAMBIOS_LISTA_SQL, params):
        costo = Decimal(valor) if valor is not None and valor > 0 else None
        if costo is None:
            continue
        dia = momento.date()
        if dia not in stock:  # the stock at 00:00 of that day, a point-in-time reconstruction: one read per day
            stock[dia] = disponible(db, item_id, dia)
        listas.append(Lista(dia, costo, stock[dia], momento))
    return listas


# L65: a list row in force at the start is stale, and the last pre-start invoice replaces it, only when that invoice
# is dated more than this many months after the row (HP 714: a 2023 row against a 2026-10 invoice). A recent row
# (TP-Link: August/September 2026 rows against 09-25 invoices) keeps the start on the list.
MESES_LISTA_VENCIDA = 6


def _mas_meses(dia: date, meses: int) -> date:
    """`dia` plus `meses` calendar months, on the last day of the month when it has no such day (08-31 -> 02-28)."""
    total = dia.month - 1 + meses
    anio, mes = dia.year + total // 12, total % 12 + 1
    return date(anio, mes, min(dia.day, calendar.monthrange(anio, mes)[1]))


def lista_vencida(fecha_lista: date, fecha_factura: date) -> bool:
    """L65: the invoice is dated more than `MESES_LISTA_VENCIDA` months after the list row (exactly that many is not)."""
    return fecha_factura > _mas_meses(fecha_lista, MESES_LISTA_VENCIDA)


@dataclass(frozen=True)
class CostoInicio:
    """A start cost and where it came from (`Inicio.fuente` / `Inicio.ref`)."""

    costo: Optional[Decimal]
    fuente: Optional[str] = None
    ref: Optional[int] = None


def costo_de_inicio(db: Session, item_id: int, dia: date, moneda: str = "USD") -> Optional[Decimal]:
    """The start cost alone (`arranque_de` without its source): what the money caps value stock on hand at."""
    return arranque_de(db, item_id, dia, moneda).costo


def arranque_de(db: Session, item_id: int, dia: date, moneda: str = "USD") -> CostoInicio:
    """The start cost (S2 + L58 + L65): the list 1 row in force at 00:00 of `dia`, unless it is stale: the last purchase
    invoice dated before `dia` (`factura_previa`) replaces it when dated more than `MESES_LISTA_VENCIDA` months after
    that row (`lista_vencida`), or when no row > 0 was in force. A suspicious invoice price (L29's rule against that
    row) is skipped and logged. A late-loaded pre-start invoice counts once it lands (its trigger queues
    the product). Without either, the first list cost > 0 on or after `dia` (§7: 0 is never a cost), for sell-in and
    no-sell-in products alike. None when there is none yet: the start stays unknown and is logged."""
    fila = db.execute(_LISTA_VIGENTE_SQL, {"i": item_id, "t": inicio_del_dia(dia), "curr": CURRS[moneda]}).first()
    lista = Decimal(fila[1]) if fila is not None and fila[1] is not None and fila[1] > 0 else None
    previa = factura_previa(db, item_id, dia, moneda)
    if previa is not None and (lista is None or lista_vencida(fila[0].date(), previa.fecha)):
        if lista is not None and sospechoso(redondear(previa.precio), redondear(lista)):
            logger.warning(
                "costo SI: product %s start %s: pre-start invoice %s of %s at %s %s/u is suspicious against list %s; "
                "the list stays (check the invoice in Compras)",
                item_id,
                dia,
                previa.ct_transaction,
                previa.fecha,
                previa.precio,
                moneda,
                lista,
            )
        else:
            return CostoInicio(previa.costo, "factura", previa.ct_transaction)
    if lista is not None:
        return CostoInicio(lista, "lista", fila[2])
    primera = db.execute(
        _PRIMER_COSTO_LISTA_SQL, {"i": item_id, "t": inicio_del_dia(dia), "curr": CURRS[moneda]}
    ).first()
    if primera is None:
        logger.warning(
            "costo SI: product %s has no list cost > 0 on or after its start %s: start unknown", item_id, dia
        )
        return CostoInicio(None)
    return CostoInicio(Decimal(primera[0]), "lista_posterior", primera[1])


# ------------------------------------------------------------------------------------------------------ purchases

_FACTURAS_SQL = text("""
    SELECT ct.ct_transaction, ct.ct_date::date AS fecha, min(it.it_transaction) AS orden, min(it.it_cd) AS entrada,
           sum(it.it_qty) AS cantidad, sum(it.it_qty * it.it_price) / NULLIF(sum(it.it_qty), 0) AS precio,
           min(it.curr_id) AS curr_id, count(DISTINCT it.curr_id) AS monedas
    FROM v_facturas_compra_vigentes v
    JOIN tb_commercial_transactions ct ON ct.ct_transaction = v.ct_transaction
    JOIN tb_item_transactions it ON it.ct_transaction = ct.ct_transaction AND it.item_id = :i
    WHERE v.clasificacion = 'FACTURA' AND ct.ct_date >= :desde
    GROUP BY ct.ct_transaction, ct.ct_date
    ORDER BY ct.ct_date, min(it.it_transaction)
""")

# L58: the last purchase invoice dated before the start that brought units of the product (same shape as above).
_FACTURA_PREVIA_SQL = text("""
    SELECT ct.ct_transaction, ct.ct_date::date AS fecha, min(it.it_transaction) AS orden, min(it.it_cd) AS entrada,
           sum(it.it_qty) AS cantidad, sum(it.it_qty * it.it_price) / NULLIF(sum(it.it_qty), 0) AS precio,
           min(it.curr_id) AS curr_id, count(DISTINCT it.curr_id) AS monedas
    FROM v_facturas_compra_vigentes v
    JOIN tb_commercial_transactions ct ON ct.ct_transaction = v.ct_transaction
    JOIN tb_item_transactions it ON it.ct_transaction = ct.ct_transaction AND it.item_id = :i
    WHERE v.clasificacion = 'FACTURA' AND ct.ct_date < :t
    GROUP BY ct.ct_transaction, ct.ct_date
    HAVING sum(it.it_qty) > 0
    ORDER BY ct.ct_date DESC, min(it.it_transaction) DESC
    LIMIT 1
""")

_PEDIDOS_SQL = text("""
    SELECT pf.ct_transaction_id, pf.pedido_id, COALESCE(p.tipo_cambio_manual, p.tipo_cambio) AS tc
    FROM pedido_compra_facturas pf JOIN pedidos_compra p ON p.id = pf.pedido_id
    WHERE pf.ct_transaction_id = ANY(:cts)
    ORDER BY pf.ct_transaction_id, pf.pedido_id
""").bindparams(bindparam("cts", type_=ARRAY(BigInteger)))

_TC_MANUAL_SQL = text(
    "SELECT ct_transaction, tipo_cambio FROM costo_si_factura_tc WHERE ct_transaction = ANY(:cts)"
).bindparams(bindparam("cts", type_=ARRAY(BigInteger)))

# Every USD rate from the last one on or before :desde through :hasta; each invoice takes the last one on or before
# its date.
_TC_FECHAS_SQL = text("""
    SELECT fecha, venta FROM tipo_cambio
    WHERE moneda = 'USD' AND venta > 0 AND fecha <= :hasta
      AND fecha >= COALESCE(
        (SELECT max(fecha) FROM tipo_cambio WHERE moneda = 'USD' AND venta > 0 AND fecha <= :desde), :desde)
    ORDER BY fecha
""")

# The product's active Compras sell ins with the Compras operations each one covers (its own and its linked ones), and
# for one an invoice-based line generated, that line and its stored Alcance (what an override excludes it by). The
# item's own % (`sell_in_compra_items.porcentaje`, written by the bonus worker, sell in factura items) comes along.
_SELL_IN_COMPRAS_SQL = text("""
    SELECT c.id, c.tipo, c.porcentaje, ci.cantidad, ci.costo_base_unit, ci.monto_asignado, ci.porcentaje,
           array_remove(array_append(array_agg(cp.pedido_compra_id), c.bono_pedido_id), NULL) AS pedidos,
           b.id AS bono_id, b.alcance
    FROM sell_in_compras c
    JOIN sell_in_compra_items ci ON ci.compra_id = c.id AND ci.item_id = :i
    LEFT JOIN sell_in_compra_pedidos cp ON cp.compra_id = c.id
    LEFT JOIN sell_in_bonos_marca b ON b.id = c.bono_id AND c.origen = 'bono_marca'
    WHERE c.estado = 'activa'
    GROUP BY c.id, ci.id, b.id
    ORDER BY c.id
""")


@dataclass
class Factura:
    ct_transaction: int
    fecha: date
    orden: int
    entrada: datetime
    cantidad: int
    precio: Decimal
    curr_id: Optional[int]
    pedidos: List[int] = field(default_factory=list)
    tc_pedido: Optional[Decimal] = None


def facturas_de(db: Session, item_id: int, desde: date) -> List[Factura]:
    return _facturas(db, item_id, _FACTURAS_SQL, {"i": item_id, "desde": inicio_del_dia(desde)})


def _facturas(db: Session, item_id: int, sql, params: dict) -> List[Factura]:
    facturas = []
    for r in db.execute(sql, params):
        if r[7] > 1 or r[6] not in MONEDAS:
            raise MonedaNoSoportada(
                f"product {item_id}: invoice {r[0]} of {r[1]} is in currency {r[6]}"
                + (" mixed with others" if r[7] > 1 else "")
                + f"; costo SI converts only {sorted(MONEDAS.values())}"
            )
        facturas.append(Factura(r[0], r[1], r[2], r[3], int(r[4] or 0), Decimal(r[5] or 0), r[6]))
    por_ct = {f.ct_transaction: f for f in facturas}
    if por_ct:
        for ct, pedido, tc in db.execute(_PEDIDOS_SQL, {"cts": list(por_ct)}):
            f = por_ct[ct]
            f.pedidos.append(pedido)
            if f.tc_pedido is None and tc:
                f.tc_pedido = Decimal(tc)
    return facturas


@dataclass(frozen=True)
class SellInCompras:
    id: int
    porcentaje: Decimal
    pedidos: frozenset
    bono_id: Optional[int] = None  # the invoice-based line that generated it; None: loaded directly in Compras
    alcance: Optional[str] = None  # that line's stored Alcance


def tipos_de_cambio(db: Session, facturas: Sequence[Factura], moneda: str = "USD") -> List[Tuple[date, Decimal]]:
    """The USD rates the dates of the invoices not in `moneda` need, oldest first (one query for the whole entry)."""
    fechas = [f.fecha for f in facturas if MONEDAS[f.curr_id] != moneda]
    if not fechas:
        return []
    filas = db.execute(_TC_FECHAS_SQL, {"desde": min(fechas), "hasta": max(fechas)})
    return [(fecha, Decimal(str(venta))) for fecha, venta in filas]


def tipo_cambio_de(
    f: Factura, manuales: Dict[int, Decimal], tasas: Sequence[Tuple[date, Decimal]], moneda: str = "USD"
) -> Tuple[Optional[Decimal], str]:
    """S4 (L4.5): an invoice in the product's currency (`moneda`, L18) needs none ('usd' / 'ars'); else the PM's
    correction, else the Compras operation's TC, else the last rate on or before its date."""
    if MONEDAS[f.curr_id] == moneda:
        return None, moneda.lower()
    if f.ct_transaction in manuales:
        return manuales[f.ct_transaction], "manual"
    if f.tc_pedido is not None:
        return f.tc_pedido, "pedido"
    k = bisect_right([fecha for fecha, _ in tasas], f.fecha)
    return (tasas[k - 1][1] if k else None), "fecha_factura"


def sell_ins_compras(db: Session, item_id: int) -> List[SellInCompras]:
    """The product's active Compras sell ins as % of the net, with the operations they cover (one query). The item's
    own % first (sell in factura items: a purchase mixing kinds, or a models bonus's own % per model, G1); without one,
    the purchase's % for a % purchase, else its amount over the item's cost."""
    out: List[SellInCompras] = []
    for cid, tipo, pct, cantidad, base, monto, pct_item, pedidos, bono_id, alcance in db.execute(
        _SELL_IN_COMPRAS_SQL, {"i": item_id}
    ):
        if pct_item is not None:
            porcentaje = Decimal(pct_item)
        elif tipo == "porcentaje" and pct is not None:
            porcentaje = Decimal(pct)
        elif cantidad and base:
            porcentaje = Decimal(monto) / (Decimal(cantidad) * Decimal(base)) * 100
        else:
            continue
        out.append(
            SellInCompras(
                int(cid),
                porcentaje.quantize(Decimal("0.0001")),
                frozenset(pedidos or ()),
                int(bono_id) if bono_id is not None else None,
                alcance,
            )
        )
    return out


def sell_ins_de(
    f: Factura,
    compras: Sequence[SellInCompras],
    bonos: Sequence[Bono],
    por_bono: Optional[Dict[int, Dict[int, Decimal]]] = None,
) -> Tuple[SellIn, ...]:
    """S5/S6: the Compras sell ins of the invoice's operations, then the sell-in lines of its date: a plain % as it
    is, a capped or per-unit one as the % `porcentajes_de_bonos` worked out for this invoice."""
    pedidos = set(f.pedidos)
    out = [SellIn("compra", c.id, c.porcentaje) for c in compras if pedidos & c.pedidos]
    for b in bonos:
        if not b.desde <= f.fecha <= b.hasta:
            continue
        pct = b.porcentaje if b.plano else (por_bono or {}).get(b.id, {}).get(f.ct_transaction)
        if pct:
            out.append(SellIn("bono", b.id, pct))
    return tuple(out)


@dataclass(frozen=True)
class Previa:
    """L58: the last purchase invoice dated before the start, in the product's currency (S4 conversion)."""

    ct_transaction: int
    fecha: date
    precio: Decimal  # net unit price, before its sell ins: what L29's suspicious-price rule checks
    costo: Decimal  # net of its own sell-in % (S5): the start cost when it is the newest evidence


def factura_previa(db: Session, item_id: int, dia: date, moneda: str = "USD") -> Optional[Previa]:
    """The last purchase invoice dated before `dia` with units of `item_id` and a price > 0, converted into `moneda`
    like a purchase after the start (S4: PM correction, else the Compras operation's TC, else the rate of its date),
    net of its own sell ins. None when there is none, or when it cannot be valued (another currency, no rate): the
    start then stays on the list, and the second case is logged."""
    try:
        facturas = _facturas(db, item_id, _FACTURA_PREVIA_SQL, {"i": item_id, "t": inicio_del_dia(dia)})
    except MonedaNoSoportada as e:
        logger.warning("costo SI: product %s start %s: pre-start invoice not used: %s", item_id, dia, e)
        return None
    if not facturas or facturas[0].precio <= 0:
        return None
    f = facturas[0]
    manuales = {ct: Decimal(tc) for ct, tc in db.execute(_TC_MANUAL_SQL, {"cts": [f.ct_transaction]})}
    tc, _ = tipo_cambio_de(f, manuales, tipos_de_cambio(db, [f], moneda), moneda)
    if MONEDAS[f.curr_id] == moneda:
        precio = f.precio
    elif not tc:
        logger.warning(
            "costo SI: product %s start %s: pre-start invoice %s has no exchange rate for %s; not used",
            item_id,
            dia,
            f.ct_transaction,
            f.fecha,
        )
        return None
    else:
        precio = f.precio / tc if moneda == "USD" else f.precio * tc
    # A pre-start invoice almost never has a sell in (one would have made it the start), but it is valued exactly
    # like any other purchase, so a rare one is not silently ignored.
    compras = sell_ins_compras(db, item_id) if f.pedidos else []
    sell_ins = sell_ins_de(f, compras, bonos_de(db, item_id))
    return Previa(f.ct_transaction, f.fecha, precio, neto_neto(precio, resolver(sell_ins, precio))[1])


# --------------------------------------------------------------------------------------------------------- stock

_FISICO_SQL = text("""
    SELECT it.it_storeprevious FROM tb_item_transactions it
    WHERE it.item_id = :i AND it.stor_id = :d AND it.it_cd >= :t
    ORDER BY it.it_transaction LIMIT 1
""")

_FISICO_ULTIMO_SQL = text("""
    SELECT COALESCE(it.it_storeprevious, 0) + CASE WHEN ct.sd_id IN (1, 2) THEN -it.it_qty ELSE it.it_qty END
    FROM tb_item_transactions it
    LEFT JOIN tb_commercial_transactions ct ON ct.ct_transaction = it.ct_transaction
    WHERE it.item_id = :i AND it.stor_id = :d
    ORDER BY it.it_transaction DESC LIMIT 1
""")

# Units of sale orders generated at :t and not invoiced yet at :t (T1 §1.1). Orders to the Full transfer customer
# do not count. Lines the sync flagged as superseded (GBP re-saved the order) are skipped; the max per order stays
# until the superseded backfill ran in production (stale lines not flagged yet), then it can become a sum.
_PENDIENTE_SQL = text("""
    SELECT
      (SELECT COALESCE(sum(it.it_qty), 0)
       FROM tb_item_transactions it
       JOIN tb_commercial_transactions ct ON ct.ct_transaction = it.ct_transaction AND ct.sd_id IN (1, 2)
       WHERE it.item_id = :i AND it.stor_id = :d AND it.it_cd > :t AND ct.cust_id IS DISTINCT FROM :full
         -- the order's creation: its first history row (correlated, only for this item's lines after t)
         AND (SELECT min(hh.soh_cd) FROM tb_sale_order_header_history hh
              WHERE hh.bra_id = it.bra_id AND hh.soh_id = it.it_soh_id) <= :t)
    + (SELECT COALESCE(sum(q), 0) FROM (
         SELECT max(d.sod_qty) AS q
         FROM tb_sale_order_detail d
         JOIN tb_sale_order_header h ON h.bra_id = d.bra_id AND h.soh_id = d.soh_id
         WHERE d.item_id = :i AND d.stor_id = :d AND h.soh_statusof IS NULL AND h.soh_cd <= :t
           AND h.cust_id IS DISTINCT FROM :full AND d.sod_superseded_at IS NULL AND h.soh_borrado_en_gbp_at IS NULL
         GROUP BY d.bra_id, d.soh_id) abiertos)
    + (SELECT COALESCE(sum(q), 0) FROM (
         SELECT dh.bra_id, dh.soh_id, max(dh.sod_qty) AS q, min(hh.soh_cd) AS creado, max(hh.sohh_cd) AS cerrado
         FROM tb_sale_order_detail_history dh
         JOIN tb_sale_order_header_history hh
           ON hh.sohh_id = dh.sohh_id AND hh.bra_id = dh.bra_id AND hh.soh_id = dh.soh_id
         WHERE dh.item_id = :i AND dh.stor_id = :d AND hh.cust_id IS DISTINCT FROM :full
         GROUP BY dh.bra_id, dh.soh_id) x
       WHERE x.creado <= :t AND x.cerrado > :t
         AND NOT EXISTS (SELECT 1 FROM tb_item_transactions i2
                         WHERE i2.bra_id = x.bra_id AND i2.it_soh_id = x.soh_id AND i2.item_id = :i)
         AND NOT EXISTS (SELECT 1 FROM tb_sale_order_header h2
                         WHERE h2.bra_id = x.bra_id AND h2.soh_id = x.soh_id AND h2.soh_statusof IS NULL
                           AND h2.soh_borrado_en_gbp_at IS NULL))
""")

_FOTO_SQL = text('SELECT principal, "full" FROM costo_si_stock_diario WHERE fecha = :f AND item_id = :i')


def principal_disponible(db: Session, item_id: int, t: datetime) -> int:
    """GBP depot 1 AVAILABLE stock at instant `t` (S3, L4.1): physical minus orders generated, not invoiced."""
    params = {"i": item_id, "d": DEPOSITO_PRINCIPAL, "t": t}
    fisico = db.execute(_FISICO_SQL, params).scalar()
    if fisico is None:
        fisico = db.execute(_FISICO_ULTIMO_SQL, params).scalar()
    pendiente = db.execute(_PENDIENTE_SQL, {**params, "full": CLIENTE_TRANSFERENCIA_FULL}).scalar()
    return int(fisico or 0) - int(pendiente or 0)


def disponible(db: Session, item_id: int, dia: date) -> int:
    """Principal + Full AVAILABLE stock at 00:00 of `dia` (S3): the day's photo when there is one."""
    foto = db.execute(_FOTO_SQL, {"f": dia, "i": item_id}).first()
    if foto is not None:
        return int(foto[0]) + int(foto[1])
    principal = principal_disponible(db, item_id, inicio_del_dia(dia))
    instante = datetime.combine(dia, time.min, tzinfo=ZONA)
    return principal + full_ml.full_disponible(db, item_id, instante)


def inicio_de(db: Session, item_id: int) -> Optional[date]:
    """The product's start: its first sell-in date, `INICIO_SIN_SELL_IN` when no sell in reaches it (L21), None for
    a combo or a PC with a bill of materials (S11, L22)."""
    if sin_historia(db, item_id):
        return None
    return primera_fecha_sell_in(db, item_id, bonos_de(db, item_id)) or INICIO_SIN_SELL_IN


# --------------------------------------------------------------------------------------------------------- inputs


@dataclass(frozen=True)
class EnMano:
    """A product's available stock at 00:00 of a day and the cost a money cap measures it at: its start cost on its
    start day, else its list cost that day (the average is not known before the walk; no line on prod has one)."""

    stock: int
    costo: Optional[Decimal]  # None: unknown, never a 0 (§7)
    moneda: str
    fuente: Optional[str] = None  # the start day only: where its cost came from (`CostoInicio`)
    ref: Optional[int] = None


def _stock_al(db: Session, item_id: int, dia: date, facturas: Sequence[Factura]) -> int:
    """Available stock at 00:00 of `dia`, plus the invoices before it already in the average whose goods had not
    entered yet (on the start day: valued at the start cost, like the stock then), minus the invoices dated on or
    after it whose goods had already entered (T1 §2): those average in as their own purchase, so their units are not
    on hand too and never get a bonus twice (on hand and on the invoice)."""
    t = inicio_del_dia(dia)
    stock = disponible(db, item_id, dia)
    stock += sum(g.cantidad for g in facturas if g.fecha < dia and g.entrada is not None and g.entrada >= t)
    stock -= sum(g.cantidad for g in facturas if g.fecha >= dia and g.entrada is not None and g.entrada < t)
    return stock


def _en_mano(db: Session, item_id: int, dia: date, inicio: date, facturas: Sequence[Factura], moneda: str) -> EnMano:
    stock = _stock_al(db, item_id, dia, facturas)
    if dia == inicio:
        arranque = arranque_de(db, item_id, dia, moneda)
        return EnMano(stock, arranque.costo, moneda, arranque.fuente, arranque.ref)
    return EnMano(stock, costo_lista(db, item_id, dia, moneda), moneda)


_EN_MANO_GUARDADO_SQL = text("""
    SELECT tipo, cantidad, moneda FROM costo_si_pasos
    WHERE item_id = :i AND fecha = :d AND tipo IN ('inicio', 'sell_in') ORDER BY orden LIMIT 1
""")


def en_mano(db: Session, item_id: int, dia: date, con_costo: bool = False) -> Optional[EnMano]:
    """`item_id`'s stock on hand at 00:00 of `dia` as `entrada` reads it, None for a combo or a PC: what another model
    of a shared cap uses up before any invoice. Read from that product's own stored step of that day (no cap moves
    the stock, so it holds once written), so walking a scope costs one read per model; rebuilt in full only before
    the model's first recompute with the bonus. Its cost, for a money cap only (`con_costo`)."""
    fila = db.execute(_EN_MANO_GUARDADO_SQL, {"i": item_id, "d": dia}).first()
    if fila is not None:
        tipo, stock, moneda = fila
        costo = None
        if con_costo:
            costo = (
                costo_de_inicio(db, item_id, dia, moneda) if tipo == "inicio" else costo_lista(db, item_id, dia, moneda)
            )
        return EnMano(int(stock), costo, moneda)
    if sin_historia(db, item_id):
        return None
    inicio = primera_fecha_sell_in(db, item_id, bonos_de(db, item_id)) or INICIO_SIN_SELL_IN
    facturas = facturas_de(db, item_id, inicio - VENTANA_PREVIAS)
    return _en_mano(db, item_id, dia, inicio, facturas, moneda_de_producto(db, item_id))


@dataclass(frozen=True)
class Entrada:
    inicio: Inicio
    compras: List[Compra]
    moneda: str = "USD"  # the product's cost currency every amount is in (L18)
    listas: List[Lista] = field(default_factory=list)  # manual list-cost resets, every product (L23, L62)
    aceptadas: FrozenSet[int] = frozenset()  # suspicious purchases a reviewer let in (L29), by invoice
    aplicaciones: List[Aplicacion] = field(default_factory=list)  # bonuses on the stock on hand after the start (L41)


def entrada(db: Session, item_id: int, hoy: Optional[date] = None) -> Optional[Entrada]:
    """The engine's input for `item_id`, None for a combo or a PC with a bill of materials (S11, L22). The start is the first sell in's date (S2), or
    `INICIO_SIN_SELL_IN` for a product no sell in reaches (L21): no bonus then, so no invoice carries a discount. Every
    later manual list-cost change resets it, sell in or not (L23, L62)."""
    if sin_historia(db, item_id):
        return None
    bonos = bonos_de(db, item_id)
    primera = primera_fecha_sell_in(db, item_id, bonos)
    inicio_fecha = primera or INICIO_SIN_SELL_IN
    facturas = facturas_de(db, item_id, inicio_fecha - VENTANA_PREVIAS)
    previas = [f for f in facturas if f.fecha < inicio_fecha]
    posteriores = [f for f in facturas if f.fecha >= inicio_fecha]
    moneda = moneda_de_producto(db, item_id)
    # The stock on hand on the start and on each bonus's first day (L41): a bonus starts on or after the start.
    # A bonus starting after today reaches no stock yet: its day's recompute (the daily pass) brings it in.
    hoy = hoy or datetime.now(ZONA).date()
    # Pricing overrides (owner L69-L74): one query; with none, nothing below changes.
    mias = overrides_de(db, [item_id], hoy, {item_id: (inicio_fecha, moneda)}).get(item_id, [])
    lineas = Lineas(bonos={b.id: b.alcance for b in bonos})
    dias = {inicio_fecha} | {b.desde for b in bonos if b.desde <= hoy}
    propio = {d: _en_mano(db, item_id, d, inicio_fecha, facturas, moneda) for d in dias}
    por_bono, sobre_stock = porcentajes_de_bonos(
        db, item_id, bonos, {d: m for d, m in propio.items() if d <= hoy}, mias, hoy
    )
    # One step per first day, even when its caps left nothing: it keeps the stock the other models read (`en_mano`).
    por_dia: Dict[date, List[SellIn]] = {d: [] for d in dias}
    for b in bonos:
        if b.id in sobre_stock:
            por_dia[b.desde].append(sobre_stock[b.id])
    arranque = propio[inicio_fecha]
    inicio = Inicio(
        inicio_fecha,
        arranque.stock,
        arranque.costo,
        _sin_excluidas(por_dia.pop(inicio_fecha, ()), mias, inicio_fecha, lineas, inicio_del_dia(inicio_fecha)),
        arranque.fuente,
        arranque.ref,
    )
    aplicaciones = [
        Aplicacion(d, propio[d].stock, _sin_excluidas(v, mias, d, lineas, inicio_del_dia(d)))
        for d, v in sorted(por_dia.items())
    ]
    manuales = {}
    if posteriores:
        manuales = {
            ct: Decimal(tc) for ct, tc in db.execute(_TC_MANUAL_SQL, {"cts": [f.ct_transaction for f in posteriores]})
        }
    tasas = tipos_de_cambio(db, posteriores, moneda)
    del_compras = sell_ins_compras(db, item_id) if any(f.pedidos for f in posteriores) else []
    lineas.compras.update({c.id: (c.bono_id, c.alcance) for c in del_compras})
    compras = []
    # The stock before each invoice is a point-in-time reconstruction (its own instant): one read per invoice.
    for n, f in enumerate(posteriores):
        tc, fuente = tipo_cambio_de(f, manuales, tasas, moneda)
        if MONEDAS[f.curr_id] != moneda and not tc:
            raise ValueError(f"invoice {f.ct_transaction}: no exchange rate for {f.fecha}")
        # Into the product's currency (L18), at the invoice's own rate: never re-converted later.
        if MONEDAS[f.curr_id] == moneda:
            neto = f.precio
        elif moneda == "USD":
            neto = f.precio / tc
        else:
            neto = f.precio * tc
        compras.append(
            Compra(
                fecha=f.fecha,
                ct_transaction=f.ct_transaction,
                cantidad=f.cantidad,
                costo_neto_usd=neto,
                sell_ins=_sin_excluidas(sell_ins_de(f, del_compras, bonos, por_bono), mias, f.fecha, lineas, f.entrada),
                stock_antes=_stock_antes(db, item_id, f, previas + posteriores[:n], posteriores[n + 1 :]),
                tipo_cambio=tc,
                fuente_tc=fuente,
                en_compras=bool(f.pedidos),
                # L29: the reference when there is no average yet, only needed while the start has no cost.
                referencia_lista=costo_lista(db, item_id, f.fecha, moneda) if inicio.costo_usd is None else None,
                precio_factura=f.precio,
                moneda_factura=MONEDAS[f.curr_id],
                entrada=f.entrada,
            )
        )
    listas = cambios_de_lista(db, item_id, inicio, moneda)
    # Each override: a reset at 00:00 of its day, or from the instant it was typed when that was on its own day (like
    # a GBP manual change: the later one that day has the last word), with that day's 00:00 stock (display only).
    listas += [
        Lista(v.desde, v.costo, disponible(db, item_id, v.desde), v.momento, override=True, se_actualiza=v.se_actualiza)
        for v in mias
    ]
    return Entrada(inicio, compras, moneda, listas, sospechas.aceptadas(db, item_id, compras), aplicaciones)


def _stock_antes(db: Session, item_id: int, f: Factura, antes: Sequence[Factura], despues: Sequence[Factura]) -> int:
    """Available stock at 00:00 of the invoice date, plus the earlier invoices already in the average whose goods
    had not entered yet, minus the later ones whose goods had already entered (T1 §2)."""
    t = inicio_del_dia(f.fecha)
    stock = disponible(db, item_id, f.fecha)
    stock += sum(g.cantidad for g in antes if g.entrada is not None and g.entrada >= t)
    stock -= sum(g.cantidad for g in despues if g.entrada is not None and g.entrada < t)
    if f.entrada is not None and f.entrada < t:  # its own goods entered before its date: already in the stock
        stock -= f.cantidad
    return stock
