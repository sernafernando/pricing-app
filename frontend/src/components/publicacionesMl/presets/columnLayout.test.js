/**
 * The column layout's merge rules (pubml-columnas-presets S1, S2): a saved order never hides a column nor moves the
 * first one, whatever the server kept; every other column goes where the user put it, across groups (owner 09/12).
 */
import { describe, it, expect } from 'vitest';
import {
  layoutMatches,
  layoutPayload,
  resolveOrder,
  resolveVisibility,
  resolveWidths,
  sanitizeLayout,
} from './columnLayout';

const COLUMNS = [
  { key: 'titulo' },
  { key: 'tipo' },
  { key: 'precio' },
  { key: 'unidades_7d', group: 'Ventas' },
  { key: 'unidades_30d', group: 'Ventas' },
  { key: 'stock_erp', group: 'Stock' },
  { key: 'stock_full', group: 'Stock' },
  { key: 'codigo' },
];

describe('resolveOrder', () => {
  it('with nothing saved, is the default order', () => {
    expect(resolveOrder(COLUMNS, null)).toEqual(COLUMNS.map((column) => column.key));
  });

  it('keeps the first column first and every other column where the save puts it, across groups (owner 09/12)', () => {
    // "si yo quiero poner el costo adelante de todo": a column of a group right after the first one stays there.
    expect(resolveOrder(COLUMNS, ['titulo', 'stock_full', 'tipo', 'precio', 'unidades_7d', 'unidades_30d', 'stock_erp', 'codigo'])).toEqual([
      'titulo',
      'stock_full',
      'tipo',
      'precio',
      'unidades_7d',
      'unidades_30d',
      'stock_erp',
      'codigo',
    ]);
    // A column dropped in the middle of another group stays there; the first column never moves.
    expect(resolveOrder(COLUMNS, ['stock_full', 'unidades_7d', 'titulo', 'stock_erp', 'precio', 'unidades_30d'])).toEqual([
      'titulo',
      // Tipo and Código are not in the save: each goes right after the column it follows by default.
      'tipo',
      'stock_full',
      'codigo',
      'unidades_7d',
      'stock_erp',
      'precio',
      'unidades_30d',
    ]);
  });

  it('loads an order saved while groups moved as a block exactly as before', () => {
    const grouped = ['titulo', 'stock_erp', 'stock_full', 'tipo', 'codigo', 'precio', 'unidades_30d', 'unidades_7d'];
    expect(resolveOrder(COLUMNS, grouped)).toEqual(grouped);
  });

  it('ignores unknown or removed keys and inserts new columns at their default position', () => {
    expect(resolveOrder(COLUMNS, ['ya_no_existe', 'codigo', 'precio', 'tipo'])).toEqual([
      'titulo',
      'codigo',
      'precio',
      'unidades_7d',
      'unidades_30d',
      'stock_erp',
      'stock_full',
      'tipo',
    ]);
  });

  it('a column the save lacks joins its group wherever the group was put', () => {
    // Stock ERP moved first, Stock Full new: it goes right after Stock ERP, not after Ventas 30D (its default predecessor).
    expect(resolveOrder(COLUMNS, ['titulo', 'stock_erp', 'tipo', 'precio', 'unidades_7d', 'unidades_30d', 'codigo'])).toEqual([
      'titulo',
      'stock_erp',
      'stock_full',
      'tipo',
      'precio',
      'unidades_7d',
      'unidades_30d',
      'codigo',
    ]);
  });

  it('ignores a saved order that is not a list of names', () => {
    expect(resolveOrder(COLUMNS, 'roto')).toEqual(COLUMNS.map((column) => column.key));
    expect(resolveOrder(COLUMNS, [3, null, { key: 'tipo' }, 'codigo'])).toEqual(COLUMNS.map((column) => column.key));
  });
});

describe('resolveVisibility', () => {
  it('a saved choice wins over the default, an unknown key is ignored and the first column always shows', () => {
    expect(resolveVisibility(COLUMNS, { codigo: false }, { codigo: true, tipo: false, titulo: false, fantasma: true, precio: 'si' })).toEqual({
      titulo: true,
      tipo: false,
      precio: true,
      unidades_7d: true,
      unidades_30d: true,
      stock_erp: true,
      stock_full: true,
      codigo: true,
    });
  });
});

describe('layoutPayload within the server limit of 200 keys', () => {
  const stale = Array.from({ length: 250 }, (_, index) => `vieja_${index}`);
  const saved = { visibility: Object.fromEntries(stale.map((key) => [key, false])), order: stale };
  const visibility = { titulo: true, tipo: false, precio: true };
  const order = ['titulo', 'tipo', 'precio'];

  it('keeps every current column visibility when old saved keys fill the cap', () => {
    const payload = layoutPayload(saved, visibility, order);
    expect(Object.keys(payload.visibility)).toHaveLength(200);
    expect(payload.visibility).toMatchObject(visibility);
  });

  it('keeps every current column in the order when old saved keys fill the cap', () => {
    const payload = layoutPayload(saved, visibility, order);
    expect(payload.order).toHaveLength(200);
    expect(order.every((key) => payload.order.includes(key))).toBe(true);
    expect(payload.order.filter((key) => order.includes(key))).toEqual(order);
  });
});

describe('widths (L60)', () => {
  it('sanitizeLayout keeps whole widths inside 40..2000 under valid keys, and no widths key when none is left', () => {
    expect(
      sanitizeLayout({
        visibility: {},
        order: [],
        widths: { titulo: 520, tipo: 39, precio: 2001, codigo: 120.5, stock_erp: '90', stock_full: true, Bad: 100, unidades_7d: 40 },
      }),
    ).toEqual({ visibility: {}, order: [], widths: { titulo: 520, unidades_7d: 40 } });
    expect(sanitizeLayout({ visibility: {}, order: [], widths: { tipo: 10 } })).toEqual({ visibility: {}, order: [] });
    expect(sanitizeLayout({ visibility: {}, order: [] })).toEqual({ visibility: {}, order: [] });
  });

  it('resolveWidths reads only the columns the view has', () => {
    expect(resolveWidths(COLUMNS, { tipo: 90, ya_no_existe: 300 })).toEqual({ tipo: 90 });
    expect(resolveWidths(COLUMNS, undefined)).toEqual({});
  });

  it('layoutPayload saves the widths given (the saved ones by default) and leaves the key out with none', () => {
    const saved = { visibility: {}, order: [], widths: { tipo: 90 } };
    expect(layoutPayload(saved, { titulo: true }, ['titulo']).widths).toEqual({ tipo: 90 });
    expect(layoutPayload(saved, { titulo: true }, ['titulo'], { tipo: 90, precio: 150 }).widths).toEqual({ tipo: 90, precio: 150 });
    expect(layoutPayload(saved, { titulo: true }, ['titulo'], {})).not.toHaveProperty('widths');
    expect(layoutPayload(null, { titulo: true }, ['titulo'])).not.toHaveProperty('widths');
  });

  it('layoutMatches compares the widths too; an old layout without them matches columns at their default width', () => {
    const visibility = resolveVisibility(COLUMNS);
    const order = resolveOrder(COLUMNS, []);
    const old = { visibility: {}, order: [] };
    expect(layoutMatches(COLUMNS, {}, old, visibility, order)).toBe(true);
    expect(layoutMatches(COLUMNS, {}, old, visibility, order, { tipo: 90 })).toBe(false);
    expect(layoutMatches(COLUMNS, {}, { ...old, widths: { tipo: 90 } }, visibility, order, { tipo: 90 })).toBe(true);
    expect(layoutMatches(COLUMNS, {}, { ...old, widths: { tipo: 90 } }, visibility, order)).toBe(false);
  });
});
