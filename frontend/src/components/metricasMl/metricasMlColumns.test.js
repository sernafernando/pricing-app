import { describe, it, expect } from 'vitest';
import { buildBoardColumns, COLUMN_GROUPS, MARGIN_COLUMNS } from './metricasMlColumns';

const ids = (options) =>
  buildBoardColumns({ canSeeMargin: true, periodLabel: 'mes', groupBy: 'product', dimension: 'marca', ...options }).map(
    (column) => column.id,
  );

describe('buildBoardColumns: the base margin of the old ML dashboard pair (vpf-pdf-metricas L26 A)', () => {
  const idsOf = (cols) => cols.map((col) => col.id);
  const base = buildBoardColumns({ canSeeMargin: true, margenCompleto: false, periodLabel: '30D', groupBy: 'product' });

  it('shows Total Gauss and the markup columns, never as a sort', () => {
    for (const id of ['total_gauss', 'markup', 'markup_delta', 'markup_trend', 'markup_range']) {
      const col = base.find((c) => c.id === id);
      expect(col, id).toBeDefined();
      expect(col.sortable, id).toBe(false);
    }
  });

  it('drops the profit columns the old dashboard never had (cost, costo SI, sell out)', () => {
    for (const id of ['costo', 'costo_si', 'sell_out', 'total_gauss_sell', 'markup_sell', 'total_tp', 'ads_cost']) {
      expect(idsOf(base), id).not.toContain(id);
    }
  });

  it('keeps the full profit view as it was when margenCompleto is not given', () => {
    const full = buildBoardColumns({ canSeeMargin: true, periodLabel: '30D', groupBy: 'product' });
    expect(idsOf(full)).toContain('sell_out');
    expect(full.find((c) => c.id === 'markup').sortable).toBeUndefined();
  });
});

describe('buildBoardColumns: ads column', () => {
  it('has no ads column with the toggle off', () => {
    expect(ids({ adsOn: false })).not.toContain('ads_cost');
    expect(ids({})).not.toContain('ads_cost');
  });

  it('adds the ads cost column, in its own group after the financial result, once ads are subtracted', () => {
    const columns = buildBoardColumns({ canSeeMargin: true, periodLabel: 'mes', groupBy: 'product', adsOn: true });
    const column = columns.find((col) => col.id === 'ads_cost');
    expect(column).toMatchObject({ group: 'publicidad', header: 'Publicidad restada (neta de aportes)' });
    expect(columns.findIndex((col) => col.id === 'ads_cost')).toBeGreaterThan(columns.findIndex((col) => col.id === 'total_gauss'));
  });

  it('never shows it without the margin permission', () => {
    expect(ids({ canSeeMargin: false, adsOn: true })).not.toContain('ads_cost');
  });
});

describe('buildBoardColumns: Costos TP', () => {
  it('has no Total TP column with the toggle off', () => {
    expect(ids({})).not.toContain('total_tp');
  });

  it('puts Total TP right after Total Gauss, in the financial result, ahead of the ads column', () => {
    const order = ids({ tpOn: true, adsOn: true });
    expect(order.indexOf('total_tp')).toBe(order.indexOf('total_gauss') + 1);
    const columns = buildBoardColumns({ canSeeMargin: true, periodLabel: 'mes', groupBy: 'product', tpOn: true });
    expect(columns.find((col) => col.id === 'total_tp')).toMatchObject({ group: 'resultado', header: 'Total TP' });
  });

  it('says the markup uses the TP cost while the toggle is on', () => {
    const markup = (tpOn) =>
      buildBoardColumns({ canSeeMargin: true, periodLabel: 'mes', groupBy: 'product', tpOn }).find((col) => col.id === 'markup');
    expect(markup(true).title).toBe('Usa el costo TP en las operaciones de la tienda TP-Link');
    expect(markup(false).title).toBeUndefined();
  });

  it('never shows it without the margin permission', () => {
    expect(ids({ canSeeMargin: false, tpOn: true })).not.toContain('total_tp');
  });
});

describe('buildBoardColumns for a tplink.solo user', () => {
  const tpSolo = (options) =>
    buildBoardColumns({ canSeeMargin: true, periodLabel: 'mes', groupBy: 'product', tpOn: true, tpSolo: true, ...options });

  it('has Total and no Total Gauss column at all', () => {
    const order = tpSolo().map((col) => col.id);
    expect(order).not.toContain('total_gauss');
    // Owner 21/12: the TP cost as "Costo" between Facturado and Total.
    expect(order.slice(order.indexOf('gross'), order.indexOf('gross') + 3)).toEqual(['gross', 'costo_tp', 'total_tp']);
  });

  it('shows Total TP even before the first answer says TP is on', () => {
    expect(tpSolo({ tpOn: false }).map((col) => col.id)).toContain('total_tp');
  });

  it('labels the markup as Markup, with no TP wording nor the TP hint tooltip', () => {
    const markup = tpSolo().find((col) => col.id === 'markup');
    expect(markup.header).toBe('Markup');
    expect(markup.title).toBeUndefined();
  });

  it('names the Total column without TP', () => {
    expect(tpSolo().find((col) => col.id === 'total_tp').header).toBe('Total');
    expect(tpSolo().some((col) => /TP/.test(String(col.header)))).toBe(false);
  });
});

describe('buildBoardColumns: sell out c/ SO (Costo SI T3 D1)', () => {
  // L75: the product's current unit costo SI, informative, next to the period's cost.
  const SELL = ['costo', 'costo_si', 'sell_out', 'total_gauss_sell', 'markup_sell'];

  it('has no sell in column nor cost with sell in, and labels the figures c/ SO', () => {
    const columns = buildBoardColumns({ canSeeMargin: true, periodLabel: 'mes', groupBy: 'product' });
    const sell = columns.filter((col) => col.group === 'sellin');
    expect(sell.map((col) => col.header)).toEqual(['Costo', 'Costo SI unit.', 'Sell out', 'Total c/ SO', 'Markup c/ SO']);
    expect(columns.some((col) => ['sell_in', 'costo_sell_in'].includes(col.id))).toBe(false);
    expect([...MARGIN_COLUMNS].some((id) => ['sell_in', 'costo_sell_in'].includes(id))).toBe(false);
    expect(COLUMN_GROUPS.find((g) => g.id === 'sellin').label).toBe('Sell out');
  });

  it('fills its group with our figures, in place of the placeholders', () => {
    const columns = buildBoardColumns({ canSeeMargin: true, periodLabel: 'mes', groupBy: 'product' });
    expect(columns.filter((col) => col.group === 'sellin').map((col) => col.id)).toEqual(SELL);
    expect(ids({})).not.toEqual(expect.arrayContaining(['compras_30d']));
    // The old placeholders are gone (Cobertura is now the Auditoría's own figure, in the Rotación group).
    expect(ids({}).some((id) => ['compras_30d', 'sell_through'].includes(id))).toBe(false);
  });

  it('never shows them without the margin permission nor to tplink.solo', () => {
    expect(ids({ canSeeMargin: false }).some((id) => SELL.includes(id))).toBe(false);
    expect(ids({ tpSolo: true }).some((id) => SELL.includes(id))).toBe(false);
  });
});

describe('buildBoardColumns: coupon campaigns (ml-coupon-campaigns S5b)', () => {
  const CUPONES = ['total_gauss_cupones', 'markup_cupones'];

  it('adds the total and markup c/ SO y cupones in their own group, after sell out', () => {
    const columns = buildBoardColumns({ canSeeMargin: true, periodLabel: 'mes', groupBy: 'product' });
    const cupones = columns.filter((col) => col.group === 'cupones');
    expect(cupones.map((col) => [col.id, col.header])).toEqual([
      ['total_gauss_cupones', 'Total c/ SO y cupones'],
      ['markup_cupones', 'Markup c/ SO y cupones'],
    ]);
    expect(COLUMN_GROUPS.find((g) => g.id === 'cupones').label).toBe('Cupones');
    const order = columns.map((col) => col.id);
    expect(order.indexOf('total_gauss_cupones')).toBeGreaterThan(order.indexOf('markup_sell'));
  });

  it('are margin columns: never without the permission, the base margin pair, nor for tplink.solo', () => {
    expect(CUPONES.every((id) => MARGIN_COLUMNS.has(id))).toBe(true);
    expect(ids({ canSeeMargin: false }).some((id) => CUPONES.includes(id))).toBe(false);
    expect(ids({ margenCompleto: false }).some((id) => CUPONES.includes(id))).toBe(false);
    expect(ids({ tpSolo: true }).some((id) => CUPONES.includes(id))).toBe(false);
  });

  it('stay with Costos TP and in the Agrupado view', () => {
    expect(ids({ tpOn: true })).toEqual(expect.arrayContaining(CUPONES));
    expect(ids({ groupBy: 'group' })).toEqual(expect.arrayContaining(CUPONES));
  });
});

describe('buildBoardColumns: units of the period', () => {
  it('opens the sales group with the units of the chosen period, before the fixed windows', () => {
    const columns = buildBoardColumns({ canSeeMargin: false, periodLabel: 'mes', groupBy: 'product' });
    const ventas = columns.filter((col) => col.group === 'ventas').map((col) => col.id);

    expect(ventas.slice(0, 2)).toEqual(['units', 'units_24h']);
    expect(columns.find((col) => col.id === 'units')).toMatchObject({ header: 'Unidades mes' });
  });
});

describe('buildBoardColumns: the Auditoría de stock rotation figures (metricas-rotacion L1)', () => {
  it('adds Cobertura and Veces to the Rotación group, after Stock, explained and never as a sort', () => {
    const cols = buildBoardColumns({ canSeeMargin: true, periodLabel: 'mes', groupBy: 'product', canal: 'ml' });
    const at = (id) => cols.findIndex((c) => c.id === id);
    expect(cols.map((c) => c.id).slice(at('stock'), at('stock') + 3)).toEqual(['stock', 'cobertura', 'rotacion']);
    for (const id of ['cobertura', 'rotacion']) {
      const col = cols[at(id)];
      expect(col.group, id).toBe('rotacion');
      expect(col.sortable, id).toBe(false);
      expect(col.title, id).toMatch(/30 días/);
      expect(col.title, id).toMatch(/hasta hoy, no del período/);
    }
    // The window is not the board's period: the headers say so.
    expect(cols[at('cobertura')].header).toBe('Cobertura 30D a hoy');
    expect(cols[at('rotacion')].header).toBe('Veces 30D a hoy');
  });

  it('only on the ML board: they are ML sales over ERP + Full stock', () => {
    expect(ids({ canal: 'fuera' })).not.toContain('cobertura');
    expect(ids({ canal: 'todo' })).not.toContain('rotacion');
  });
});
