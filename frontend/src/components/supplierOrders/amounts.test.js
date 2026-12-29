import { describe, expect, it } from 'vitest';
import { sameProducts, totals } from './amounts';

const line = (quantity, unit_cost, discount, vat_rate) => ({ item_id: 1, quantity, unit_cost, discount, vat_rate });

describe('totals: the same rounding as the server', () => {
  it('adds the lines with their VAT', () => {
    const found = totals([line('6', '95', '', '10.50'), line('4', '22.5', '5', '10.50'), line('5', '6.4', '0', '21.00')]);
    expect(found.nets).toEqual(['570.00', '85.50', '32.00']);
    expect(found).toMatchObject({ net: '687.50', total: '763.05' });
    expect(found.vat).toEqual([{ rate: '10.50', amount: '68.83' }, { rate: '21.00', amount: '6.72' }]);
  });

  it('rounds halves up, exactly: no floating point', () => {
    expect(totals([line('1', '1.005', '', '0')]).net).toBe('1.01');
    expect(totals([line('100000', '100000000', '', '21.00')]).total).toBe('12100000000000.00');
  });

  it('leaves out a line not finished', () => {
    const found = totals([line('1', '', '', '21.00'), line('2', '10', '', '21.00')]);
    expect(found.nets).toEqual([null, '20.00']);
    expect(found.total).toBe('24.20');
  });
});

it('sameProducts looks at what is bought, not at how it is written nor its order', () => {
  const a = { item_id: 1, quantity: 6, unit_cost: '95.0000', discount: '0.00' };
  const b = { item_id: 2, quantity: 1, unit_cost: '5.0000', discount: '5.00' };
  expect(sameProducts([a, b], [{ ...b, unit_cost: '5', discount: '5' }, { ...a, quantity: '6', unit_cost: '95', discount: '' }])).toBe(true);
  expect(sameProducts([a, b], [a])).toBe(false);
  expect(sameProducts([a], [{ ...a, quantity: '8' }])).toBe(false);
});
