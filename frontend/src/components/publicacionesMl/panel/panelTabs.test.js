/**
 * The panel's tab registry (publicaciones-ml-vista P13b): which tabs exist for
 * which data and permission, in which order.
 */
import { describe, it, expect } from 'vitest';
import { PANEL_TABS, visibleTabs } from './panelTabs';
import { readDetail } from './detailModel';
import { DETAIL_RESPONSE, PRODUCT, makeDetail } from '../../../test/visual/publicacionesMlFixtures';

const keysFor = (raw, context = {}) => visibleTabs(PANEL_TABS, { detail: readDetail(raw), canSeeMargin: false, canManage: false, ...context }).map((tab) => tab.key);

describe('the registry', () => {
  it('puts Promos, then Precios, before Resumen, and the history tabs after the data ones (S1)', () => {
    const raw = makeDetail({ row: { ...DETAIL_RESPONSE.row, variations_count: 3, is_full: true }, product: PRODUCT });
    expect(keysFor(raw, { canViewPromos: true, canViewPrices: true })).toEqual([
      'promociones',
      'precios',
      'resumen',
      'datos',
      'variaciones',
      'full',
      'eventos',
      'historial',
      'auditoria',
      'producto',
    ]);
    expect(keysFor(raw)).toEqual(['resumen', 'datos', 'variaciones', 'full', 'eventos', 'historial', 'auditoria', 'producto']);
  });

  it('keeps Eventos, Historial and Producto vinculado for every publication, with or without margin', () => {
    const raw = makeDetail({ row: { ...DETAIL_RESPONSE.row, variations_count: 0, is_full: false }, replenishment: null });
    expect(keysFor(raw)).toEqual(['resumen', 'datos', 'eventos', 'historial', 'producto']);
    expect(keysFor(raw, { canSeeMargin: true })).toEqual(['resumen', 'datos', 'eventos', 'historial', 'producto']);
  });

  it('labels them in Spanish', () => {
    const labels = Object.fromEntries(PANEL_TABS.map((tab) => [tab.key, tab.label]));
    expect(labels).toMatchObject({
      datos: 'Datos',
      eventos: 'Eventos',
      historial: 'Historial',
      auditoria: 'Auditoría',
      producto: 'Producto',
    });
  });
});

describe('Promociones', () => {
  const raw = makeDetail({ row: { ...DETAIL_RESPONSE.row, variations_count: 0, is_full: false }, replenishment: null });

  it('exists only for who can read promotions, first', () => {
    expect(keysFor(raw, { canViewPromos: false })).not.toContain('promociones');
    expect(keysFor(raw, { canViewPromos: true })).toEqual(['promociones', 'resumen', 'datos', 'eventos', 'historial', 'producto']);
  });

  it('is labelled "Promos" so the strip keeps its slack', () => {
    expect(PANEL_TABS.find((tab) => tab.key === 'promociones').label).toBe('Promos');
  });
});

describe('Precios', () => {
  const raw = makeDetail({ row: { ...DETAIL_RESPONSE.row, variations_count: 0, is_full: false }, replenishment: null, product: PRODUCT });

  it('exists only for who can see products, before Resumen', () => {
    expect(keysFor(raw, { canViewPrices: false })).not.toContain('precios');
    expect(keysFor(raw, { canViewPrices: true })).toEqual([
      'precios',
      'resumen',
      'datos',
      'eventos',
      'historial',
      'auditoria',
      'producto',
    ]);
  });

  it('does not exist without a linked product', () => {
    expect(keysFor(makeDetail({ ...raw, product: null }), { canViewPrices: true })).not.toContain('precios');
  });
});

describe('Auditoría (auditoria-pestana S1)', () => {
  const sin = makeDetail({ row: { ...DETAIL_RESPONSE.row, variations_count: 0, is_full: false }, replenishment: null, product: null });

  it("exists only with a linked product, right after ML's Historial, whatever the permissions", () => {
    const con = makeDetail({ ...sin, product: PRODUCT });
    expect(keysFor(sin)).not.toContain('auditoria');
    expect(keysFor(con)).toEqual(['resumen', 'datos', 'eventos', 'historial', 'auditoria', 'producto']);
  });
});
