import { describe, expect, it } from 'vitest';
import { statusQuoGanaCatalogo } from './statusQuoGanaCatalogo';

const fresh = new Date().toISOString();

describe('statusQuoGanaCatalogo', () => {
  it('full list: our price strictly under every checked rival', () => {
    const snap = {
      fetch_status: 'ok',
      fecha_consulta: fresh,
      our_price: 900,
      same_bucket: [{ item_id: 'R1', price_ars: 950 }],
    };
    expect(statusQuoGanaCatalogo(snap, { mla: 'MLA1' })).toBe(true);
  });

  it('base data: winning or sharing first place', () => {
    const base = { fetch_status: 'ok', fecha_consulta: fresh, source: 'price_to_win', same_bucket: [] };
    expect(statusQuoGanaCatalogo({ ...base, ptw_status: 'winning' }, { mla: 'MLA1' })).toBe(true);
    expect(statusQuoGanaCatalogo({ ...base, ptw_status: 'sharing_first_place' }, { mla: 'MLA1' })).toBe(true);
    expect(statusQuoGanaCatalogo({ ...base, ptw_status: 'competing' }, { mla: 'MLA1' })).toBe(false);
  });
});
