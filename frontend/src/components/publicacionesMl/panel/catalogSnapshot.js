/**
 * Catalog snapshot helpers for C2 (status-quo win / rival price).
 */

/** Mirror of backend `CATALOG_SNAPSHOT_MAX_AGE_SECONDS` (24h). */
export const CATALOG_SNAPSHOT_MAX_AGE_MS = 24 * 60 * 60 * 1000;

/**
 * True when the catalog API payload is usable for C2 (fetch ok + within max age).
 * Missing ``fecha_consulta`` on an ok payload → treated as fresh (legacy).
 */
export function catalogSnapshotIsFresh(snapshot, { now = Date.now() } = {}) {
  if (!snapshot || snapshot.fetch_status !== 'ok') return false;
  const raw = snapshot.fecha_consulta;
  if (raw == null || raw === '') return true;
  const ms = Date.parse(raw);
  if (!Number.isFinite(ms)) return false;
  return now - ms <= CATALOG_SNAPSHOT_MAX_AGE_MS;
}

export function minRivalPriceArs(sameBucket, ourMla, sellersExcluidos = []) {
  const excluded = new Set((sellersExcluidos || []).map(String));
  const prices = [];
  for (const row of sameBucket || []) {
    const id = row?.item_id != null ? String(row.item_id) : '';
    const sellerId = row?.seller_id != null ? String(row.seller_id) : '';
    if (!id || id === ourMla) continue;
    if ((sellerId && excluded.has(sellerId)) || (id && excluded.has(id))) continue;
    const price = row.price_ars ?? row.price;
    if (price == null || Number.isNaN(Number(price))) continue;
    prices.push(Number(price));
  }
  return prices.length ? Math.min(...prices) : null;
}

/** price_to_win v2 statuses where our listing already holds the buy box (mirror of backend PTW_ALREADY_WINS). */
export const PTW_ALREADY_WINS = ['winning', 'sharing_first_place'];

/** BASE data: ML blocks the competitor list, the snapshot has price_to_win + the buy-box winner only. */
export function isBaseSnapshot(snapshot) {
  return snapshot?.source === 'price_to_win';
}

/**
 * C2 inputs from a fresh snapshot (same rules as backend `evaluar_mejores_candidatas`).
 * Full list: the cheapest checked rival, beaten strictly under it.
 * Base data: ML's price to win, reached at or under it; an excluded winner seller keeps C2 inert.
 */
export function c2DesdeSnapshot(snapshot, ourMla, sellersExcluidos = [], comparePrice) {
  if (isBaseSnapshot(snapshot)) {
    const excluded = new Set((sellersExcluidos || []).map(String));
    const winner = snapshot.winner;
    const sellerId = winner?.seller_id != null && winner.seller_id !== '' ? String(winner.seller_id) : '';
    // No winner, or an unknown winner seller, cannot be checked against the exclusions: fail closed.
    const winnerExcluded =
      winner == null
        ? excluded.size > 0
        : (excluded.size > 0 && !sellerId) ||
          excluded.has(sellerId) ||
          (winner.item_id != null && excluded.has(String(winner.item_id)));
    const price = snapshot.price_to_win_ars;
    const minRivalPrice = winnerExcluded || price == null || !Number.isFinite(Number(price)) ? null : Number(price);
    const yaGanamos = PTW_ALREADY_WINS.includes(snapshot.ptw_status);
    return { minRivalPrice, c2Inclusive: true, c2BuscaGanar: minRivalPrice != null && !yaGanamos };
  }
  const minRivalPrice = minRivalPriceArs(snapshot?.same_bucket || [], ourMla, sellersExcluidos);
  return {
    minRivalPrice,
    c2Inclusive: false,
    c2BuscaGanar: minRivalPrice != null && !(comparePrice < minRivalPrice),
  };
}
