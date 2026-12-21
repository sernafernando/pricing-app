/**
 * The Tienda screen's Gremio price <-> markup math (Costo SI T3 PR 6).
 *
 * The cost is the product's costo SI in pesos (`producto.costo_si.costo_ars`, the `/productos/tienda` payload): S13
 * "costo SI is THE cost for everything", D1 markups over costo SI, owner L20 "los precios de gremio y sugerido toman
 * costo si". Without it (no `costo_si`, a USD cost without a rate, or no positive cost) the cost is unknown: no markup
 * and no price, never over the list cost (`producto.costo_ars`), never over 0 (interfaz §7).
 */

// `costoDPorcentaje` is the current `pricing_constants.costo_d_porcentaje` (`/pricing-constants/actual`; Tienda prices use
// Costo D where they used varios, owner 21/12), the same one
// the backend builds these prices with; null while unknown gives no markup and no price, never a made-up constant.
const conocido = (v) => v != null && Number.isFinite(Number(v));

export function costoSiArs(producto) {
  const pesos = producto?.costo_si?.costo_ars;
  return pesos != null && pesos > 0 ? Number(pesos) : null;
}

export function markupGremioDesdePrecio(costoArs, precioSinIva, costoDPorcentaje) {
  if (costoArs == null || !conocido(costoDPorcentaje)) return null;
  return ((precioSinIva / (1 + Number(costoDPorcentaje) / 100)) / costoArs - 1) * 100;
}

// Price = cost x (1 + Costo D%) x (1 + markup%); null without a cost or Costo D.
export function precioGremioDesdeMarkup(costoArs, markupPorcentaje, iva, costoDPorcentaje) {
  if (costoArs == null || !conocido(costoDPorcentaje)) return null;
  const sinIva = costoArs * (1 + Number(costoDPorcentaje) / 100) * (1 + Number(markupPorcentaje) / 100);
  return { sin_iva: sinIva, con_iva: sinIva * (1 + (iva || 21) / 100) };
}
