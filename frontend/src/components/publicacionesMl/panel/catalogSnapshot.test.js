import { describe, expect, it } from 'vitest';
import {
  CATALOG_SNAPSHOT_MAX_AGE_MS,
  c2DesdeSnapshot,
  catalogSnapshotIsFresh,
  minRivalPriceArs,
} from './catalogSnapshot';

describe('catalog helpers (C2)', () => {
  it('ignores unchecked rivals for min price', () => {
    expect(
      minRivalPriceArs(
        [
          { item_id: 'MLA1', price_ars: 10000 },
          { item_id: 'R1', price_ars: 11000 },
          { item_id: 'R2', price_ars: 16000 },
        ],
        'MLA1',
        ['R1'],
      ),
    ).toBe(16000);
  });

  it('matches excluded sellers by seller_id', () => {
    expect(
      minRivalPriceArs(
        [
          { item_id: 'MLA1', price_ars: 10000 },
          { item_id: 'R1', seller_id: 'S1', price_ars: 11000 },
          { item_id: 'R2', seller_id: 'S2', price_ars: 16000 },
        ],
        'MLA1',
        ['S1'],
      ),
    ).toBe(16000);
  });

  it('treats stale catalog snapshots as not fresh', () => {
    const staleIso = new Date(Date.now() - CATALOG_SNAPSHOT_MAX_AGE_MS - 1000).toISOString();
    expect(catalogSnapshotIsFresh({ fetch_status: 'ok', fecha_consulta: staleIso })).toBe(false);
    expect(catalogSnapshotIsFresh({ fetch_status: 'ok', fecha_consulta: new Date().toISOString() })).toBe(true);
  });
});

describe('c2DesdeSnapshot (full list vs base data)', () => {
  const full = {
    fetch_status: 'ok',
    source: 'items_api',
    same_bucket: [
      { item_id: 'MLA1', price_ars: 1000 },
      { item_id: 'R1', seller_id: 5, price_ars: 950 },
    ],
  };
  const base = (over = {}) => ({
    fetch_status: 'ok',
    source: 'price_to_win',
    ptw_status: 'competing',
    price_to_win_ars: 950,
    winner: { item_id: 'MLA9', seller_id: '777' },
    same_bucket: [],
    ...over,
  });

  it('full list: cheapest checked rival, strict', () => {
    expect(c2DesdeSnapshot(full, 'MLA1', [], 1000)).toEqual({
      minRivalPrice: 950,
      c2Inclusive: false,
      c2BuscaGanar: true,
    });
  });

  it('base data: price to win, reached at or under it', () => {
    expect(c2DesdeSnapshot(base(), 'MLA1', [], 1000)).toEqual({
      minRivalPrice: 950,
      c2Inclusive: true,
      c2BuscaGanar: true,
    });
  });

  it('base data: winning or sharing first place already wins', () => {
    expect(c2DesdeSnapshot(base({ ptw_status: 'winning' }), 'MLA1', [], 1000).c2BuscaGanar).toBe(false);
    expect(c2DesdeSnapshot(base({ ptw_status: 'sharing_first_place' }), 'MLA1', [], 1000).c2BuscaGanar).toBe(
      false,
    );
  });

  it('base data: an unknown winner seller with exclusions keeps C2 inert (fail closed)', () => {
    const snap = base({ winner: { item_id: 'MLA9', seller_id: null } });
    expect(c2DesdeSnapshot(snap, 'MLA1', ['555'], 1000).minRivalPrice).toBeNull();
    expect(c2DesdeSnapshot(snap, 'MLA1', [], 1000).minRivalPrice).toBe(950);
  });

  it('base data: no winner entry with exclusions keeps C2 inert (fail closed)', () => {
    const snap = base({ winner: null });
    expect(c2DesdeSnapshot(snap, 'MLA1', ['555'], 1000).minRivalPrice).toBeNull();
    expect(c2DesdeSnapshot(snap, 'MLA1', [], 1000).minRivalPrice).toBe(950);
  });

  it('base data: an excluded winner seller keeps C2 inert', () => {
    expect(c2DesdeSnapshot(base(), 'MLA1', ['777'], 1000)).toEqual({
      minRivalPrice: null,
      c2Inclusive: true,
      c2BuscaGanar: false,
    });
  });
});
