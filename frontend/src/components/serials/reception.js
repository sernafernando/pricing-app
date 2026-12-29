/** A line of the reception with what is being counted now: `counts`, by line, on top of what was counted before. */
export function arrival(line, counts) {
  const before = Number(line.cantidad_recibida_total);
  const left = Number(line.saldo_pendiente);
  const now = Number(counts[line.pod_id] || 0);
  const arrived = before + now;
  const serials = line.serials ?? null;
  return {
    podId: line.pod_id,
    name: line.item_nombre || `Ítem #${line.item_id}`,
    code: line.item_code ?? line.item_id,
    ordered: Number(line.pod_qty),
    before,
    left,
    arrived,
    over: now > left,
    missing: Math.max(0, left - now),
    serials,
    pending: serials === null ? 0 : Math.max(0, arrived - serials),
    inStock: serials ?? arrived,
  };
}
