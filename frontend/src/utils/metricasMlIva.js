/**
 * Por fuera with or without VAT (metricas-fuera-iva). Owner, verbatim: "métricas por fuera, debe verse por default los
 * precios sin IVA y con un botón ponerlos con IVA, pero la vista default debe verse sin IVA."
 *
 * The board answers both Ventas with canal=fuera: the con IVA ones where they always were (`kpis.gross`,
 * `kpis.ticket`, `kpis.fuera.sin_producto.monto`, `rows[].gross`) and the sin IVA ones next to them (`kpis.sin_iva`,
 * `rows[].gross_sin_iva`). `ivaView` puts the chosen figures where every component already reads them, so the strip,
 * the chart, the table and the phone cards follow the button without knowing about it. Total Gauss, costs and markup
 * are always without VAT and never change. ML has no Venta without VAT: canal=ml and canal=todo stay as they are.
 */

/** Whether the board shows the "Con IVA" button: Por fuera only. */
export const ivaAplica = (canal) => canal === 'fuera';

/** The words next to a Venta figure of Por fuera. */
export const ivaLabel = (conIva) => (conIva ? 'con IVA' : 'sin IVA');

/** A row with its Venta without VAT in `gross` (a row without that figure stays as it is). */
const rowSinIva = (row) => (row?.gross_sin_iva == null ? row : { ...row, gross: row.gross_sin_iva });

/** `rows` (board rows or a tree node's children) as the screen shows them. */
export function ivaRows(rows, sinIva) {
  if (!sinIva || !Array.isArray(rows)) return rows;
  return rows.map(rowSinIva);
}

/** The opened nodes' children (`{ [id]: { rows, ... } }`) as the screen shows them. */
export function ivaSubRows(subRows, sinIva) {
  if (!sinIva || !subRows) return subRows;
  return Object.fromEntries(
    Object.entries(subRows).map(([id, entry]) => [id, entry?.rows ? { ...entry, rows: ivaRows(entry.rows, true) } : entry]),
  );
}

/**
 * `board` as the screen shows it: with `sinIva` (Por fuera, the button off) its Venta figures are the ones without
 * VAT; otherwise `board` itself. A board without `kpis.sin_iva` (another channel, an older answer) stays as it is.
 */
export function ivaView(board, sinIva) {
  const net = board?.kpis?.sin_iva;
  if (!sinIva || !net) return board;
  const { kpis } = board;
  const fuera = kpis.fuera
    ? { ...kpis.fuera, sin_producto: { ...kpis.fuera.sin_producto, monto: net.sin_producto_monto } }
    : kpis.fuera;
  return {
    ...board,
    kpis: {
      ...kpis,
      gross: { ...kpis.gross, ...net.gross },
      ...(kpis.ticket ? { ticket: net.ticket } : {}),
      fuera,
    },
    rows: ivaRows(board.rows, true),
  };
}

/** The sort the board is asked for: the Facturado column sorts by the figure it shows. */
export const ivaSortKey = (sortKey, sinIva) => (sinIva && sortKey === 'gross' ? 'gross_sin_iva' : sortKey);
