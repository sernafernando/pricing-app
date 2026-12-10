/**
 * Tienda prices in pesos or dollars (Gremio and Sugerido, Daniela D3e): each has a toggle that shows it in dollars
 * at the day's dollar (`dolarVenta`). One conversion and one format for both, so the same pesos always give the same
 * dollars: "$ 40.470,00" or "U$S 40,47".
 */
const DOS_DECIMALES = { minimumFractionDigits: 2, maximumFractionDigits: 2 };

/** Whether a price is shown in dollars: its toggle is on and there is a dollar to convert with (0 is none). */
export function enDolares(toggle, dolarVenta) {
  return Boolean(toggle && dolarVenta);
}

/** A price in pesos, shown in dollars when `usd` (see `enDolares`); a missing amount is a dash. */
export function monto(valor, usd, dolarVenta) {
  if (valor == null) return '—';
  if (usd) return `U$S ${(valor / dolarVenta).toLocaleString('es-AR', DOS_DECIMALES)}`;
  return `$ ${valor.toLocaleString('es-AR', DOS_DECIMALES)}`;
}

/** The same price in the currency the toggle is not showing (the row panel shows both); null without a dollar. */
export function montoOtraMoneda(valor, usd, dolarVenta) {
  if (valor == null || !dolarVenta) return null;
  return monto(valor, !usd, dolarVenta);
}
