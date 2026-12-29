/** The amounts of an order while it is written, with the server's rounding (`services/supplier_orders`): each line and
 * its VAT to the cent, halves up. In whole numbers: with floating point the total could differ by a cent. */

/** "95.5" with `places` decimals as a whole number; null if it is not one. */
function whole(text, places) {
  const [, units, decimals = ''] = String(text ?? '').match(/^(\d+)(?:\.(\d+))?$/) ?? [];
  if (units === undefined || decimals.length > places) return null;
  return BigInt(units + decimals.padEnd(places, '0'));
}

const divided = (n, by) => (n + by / 2n) / by;
const asText = (cents) => `${cents / 100n}.${String(cents % 100n).padStart(2, '0')}`;

function netOf(line) {
  const [quantity, cost, discount] = [whole(line.quantity, 0), whole(line.unit_cost, 4), whole(line.discount || '0', 2)];
  if (quantity === null || cost === null || discount === null || discount > 10000n) return null;
  return divided(quantity * cost * (10000n - discount), 1_000_000n);
}

/** `nets` has a null for each line not finished, that is not added. */
export function totals(lines) {
  const nets = lines.map(netOf);
  const byRate = new Map();
  nets.forEach((net, i) => {
    if (net === null) return;
    const rate = lines[i].vat_rate;
    byRate.set(rate, (byRate.get(rate) ?? 0n) + divided(net * whole(rate, 2), 10000n));
  });
  const net = nets.reduce((sum, one) => sum + (one ?? 0n), 0n);
  const vat = [...byRate].sort(([a], [b]) => a - b);
  return {
    nets: nets.map((one) => (one === null ? null : asText(one))),
    net: asText(net),
    vat: vat.map(([rate, amount]) => ({ rate, amount: asText(amount) })),
    total: asText(vat.reduce((sum, [, amount]) => sum + amount, net)),
  };
}

/** Whether two sets of lines buy the same: if not, a correction is approved again. The warehouse doesn't count. */
export function sameProducts(one, other) {
  const bought = (lines) =>
    lines.map((l) => [l.item_id, l.quantity, l.unit_cost, l.discount || 0].map(Number).join('|')).sort().join();
  return bought(one) === bought(other);
}

export const percent = (rate) => `${String(Number(rate)).replace('.', ',')} %`;

/** A cost keeps up to its 4 decimals. */
export const costText = (value, currency) =>
  `${currency === 'USD' ? 'US$' : '$'}${Number(value).toLocaleString('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 4 })}`;
