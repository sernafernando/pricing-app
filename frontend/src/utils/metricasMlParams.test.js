import { describe, it, expect } from 'vitest';
import { buildMetricasMLParams } from './metricasMlParams';

const BASE = {
  fechaDesde: '2026-09-01',
  fechaHasta: '2026-09-30',
  compararCon: 'periodo_anterior',
  groupBy: 'product',
  searchQuery: '',
  productFilters: { marcas: [], categorias: [], subcategorias: [], pms: [] },
  storeFilter: '',
  pubStatus: [],
  pubType: [],
  alerts: [],
  soloConVentas: true,
};

describe('buildMetricasMLParams', () => {
  it('always sends the period, comparison, grouping and the "solo con ventas" toggle', () => {
    expect(buildMetricasMLParams(BASE)).toEqual({
      date_from: '2026-09-01',
      date_to: '2026-09-30',
      comparar_con: 'periodo_anterior',
      group_by: 'product',
      solo_con_ventas: true,
    });
  });

  it('sends the stock chips as include / exclude CSV, only when set', () => {
    expect(buildMetricasMLParams({ ...BASE, stock: [], stockExclude: [] })).not.toHaveProperty('stock');
    const params = buildMetricasMLParams({ ...BASE, stock: ['sin_stock', 'sin_dato'], stockExclude: ['con_stock'] });
    expect(params).toMatchObject({ stock: 'sin_stock,sin_dato', stock_exclude: 'con_stock' });
  });

  it('sends the ageing chips as include / exclude CSV, only when set', () => {
    expect(buildMetricasMLParams({ ...BASE, ageing: [], ageingExclude: [] })).not.toHaveProperty('ageing');
    const params = buildMetricasMLParams({ ...BASE, ageing: ['over_60'], ageingExclude: ['up_to_30'] });
    expect(params).toMatchObject({ ageing: 'over_60', ageing_exclude: 'up_to_30' });
  });

  it('sends the toggle explicitly when off, never relying on the backend default', () => {
    expect(buildMetricasMLParams({ ...BASE, soloConVentas: false }).solo_con_ventas).toBe(false);
  });

  it('sends every active filter as the CSV the endpoint takes', () => {
    const params = buildMetricasMLParams({
      ...BASE,
      searchQuery: 'epson',
      productFilters: { marcas: ['Epson', 'Sony'], categorias: ['Impresoras', 'Insumos'], subcategorias: [3], pms: [7] },
      storeFilter: '57997',
      pubStatus: ['active', 'paused'],
      pubType: ['full'],
      alerts: ['sin_ventas_30d'],
    });
    expect(params).toMatchObject({
      q: 'epson',
      marcas: 'Epson,Sony',
      categorias: 'Impresoras,Insumos',
      subcategorias: '3',
      pms: '7',
      stores: '57997',
      pub_status: 'active,paused',
      pub_type: 'full',
      alerts: 'sin_ventas_30d',
    });
  });

  it('sends the excluded statuses and types as their own CSV, only when set', () => {
    expect(buildMetricasMLParams({ ...BASE, pubStatusExclude: [], pubTypeExclude: [] })).not.toHaveProperty(
      'pub_status_exclude',
    );
    const params = buildMetricasMLParams({
      ...BASE,
      pubStatusExclude: ['paused', 'closed'],
      pubTypeExclude: ['catalogo'],
    });
    expect(params).toMatchObject({ pub_status_exclude: 'paused,closed', pub_type_exclude: 'catalogo' });
    expect(params).not.toHaveProperty('pub_status');
  });
});

describe('buildMetricasMLParams: the grouped view', () => {
  it('sends the dimension only under group_by=group', () => {
    expect(buildMetricasMLParams({ ...BASE, groupBy: 'group', dimension: 'tienda' })).toMatchObject({
      group_by: 'group',
      dimension: 'tienda',
    });
    expect(buildMetricasMLParams({ ...BASE, groupBy: 'product', dimension: 'tienda' })).not.toHaveProperty('dimension');
    expect(buildMetricasMLParams({ ...BASE, groupBy: 'publication', dimension: 'tienda' })).not.toHaveProperty(
      'dimension',
    );
  });

  it('never leaves the dimension to the backend default', () => {
    expect(buildMetricasMLParams({ ...BASE, groupBy: 'group' }).dimension).toBe('marca');
  });
});

describe('buildMetricasMLParams for a tplink.solo user', () => {
  it('never sends PMs, and groups "Agrupado" only by tienda', () => {
    const productFilters = { marcas: ['TP-LINK'], categorias: [], subcategorias: [], pms: [7] };
    const params = buildMetricasMLParams({ ...BASE, groupBy: 'group', dimension: 'pm', productFilters, tpSolo: true });
    expect(params).not.toHaveProperty('pms');
    expect(params.dimension).toBe('tienda');
    expect(params.marcas).toBe('TP-LINK');
  });

  it('sends no dimension outside "Agrupado"', () => {
    expect(buildMetricasMLParams({ ...BASE, dimension: 'marca', tpSolo: true })).not.toHaveProperty('dimension');
  });
});

describe('sin-costo-filtro: the "Sin costo" filter', () => {
  it('sends the "Sin costo" alert only while the board shows the TP costs (the backend refuses it otherwise)', () => {
    expect(buildMetricasMLParams({ ...BASE, alerts: ['sin_costo'] })).not.toHaveProperty('alerts');
    expect(buildMetricasMLParams({ ...BASE, alerts: ['sin_costo', 'ageing_60d'] }).alerts).toBe('ageing_60d');
    expect(buildMetricasMLParams({ ...BASE, alerts: ['sin_costo'], costosTp: true }).alerts).toBe('sin_costo');
    expect(buildMetricasMLParams({ ...BASE, alerts: ['sin_costo'], tpSolo: true }).alerts).toBe('sin_costo');
  });
});
