import { describe, it, expect } from 'vitest';
import { ivaAplica, ivaLabel, ivaRows, ivaSortKey, ivaSubRows, ivaView } from './metricasMlIva';
import { FUERA_BOARD_RESPONSE, FUERA_SIN_IVA, TODO_BOARD_RESPONSE } from '../test/visual/metricasMlCanalFixtures';
import { BOARD_RESPONSE } from '../test/visual/metricasMlFixtures';

describe('metricasMlIva: Por fuera without VAT by default (metricas-fuera-iva)', () => {
  it('sin IVA: Facturado, its series and delta, the ticket and the sin producto amount are the ones without VAT', () => {
    const shown = ivaView(FUERA_BOARD_RESPONSE, true);

    expect(shown.kpis.gross).toEqual(FUERA_SIN_IVA.gross);
    expect(shown.kpis.ticket).toEqual(FUERA_SIN_IVA.ticket);
    expect(shown.kpis.fuera.sin_producto).toEqual({ lineas: 12, monto: FUERA_SIN_IVA.sin_producto_monto });
    expect(shown.rows.map((row) => row.gross)).toEqual(FUERA_BOARD_RESPONSE.rows.map((row) => row.gross_sin_iva));
  });

  it('never touches Total Gauss, costs, markup nor units', () => {
    const shown = ivaView(FUERA_BOARD_RESPONSE, true);
    const { kpis } = FUERA_BOARD_RESPONSE;

    for (const key of ['total_gauss', 'markup', 'units', 'operations', 'rows_with_sales']) expect(shown.kpis[key]).toBe(kpis[key]);
    expect(shown.kpis.fuera.otro_costo).toBe(kpis.fuera.otro_costo);
    shown.rows.forEach((row, i) => {
      const before = FUERA_BOARD_RESPONSE.rows[i];
      expect([row.total_gauss, row.costo, row.markup_pct, row.units]).toEqual([before.total_gauss, before.costo, before.markup_pct, before.units]);
    });
  });

  it('con IVA is the board as it came', () => {
    expect(ivaView(FUERA_BOARD_RESPONSE, false)).toBe(FUERA_BOARD_RESPONSE);
  });

  it('a board without figures without VAT (ML, Todo) stays as it is', () => {
    expect(ivaView(BOARD_RESPONSE, true)).toBe(BOARD_RESPONSE);
    expect(ivaView(TODO_BOARD_RESPONSE, true)).toBe(TODO_BOARD_RESPONSE);
    expect(ivaView(null, true)).toBeNull();
  });

  it('the opened nodes children follow too', () => {
    const subRows = { a: { loading: false, rows: FUERA_BOARD_RESPONSE.rows }, b: { loading: true } };

    const shown = ivaSubRows(subRows, true);

    expect(shown.a.rows.map((row) => row.gross)).toEqual(FUERA_BOARD_RESPONSE.rows.map((row) => row.gross_sin_iva));
    expect(shown.b).toBe(subRows.b);
    expect(ivaSubRows(subRows, false)).toBe(subRows);
    expect(ivaRows(BOARD_RESPONSE.rows, true)).toEqual(BOARD_RESPONSE.rows);
  });

  it('the Facturado column sorts by the figure it shows; other sorts as they are', () => {
    expect(ivaSortKey('gross', true)).toBe('gross_sin_iva');
    expect(ivaSortKey('gross', false)).toBe('gross');
    expect(ivaSortKey('markup', true)).toBe('markup');
  });

  it('only Por fuera has the button; its words', () => {
    expect([ivaAplica('fuera'), ivaAplica('ml'), ivaAplica('todo')]).toEqual([true, false, false]);
    expect([ivaLabel(false), ivaLabel(true)]).toEqual(['sin IVA', 'con IVA']);
  });
});
