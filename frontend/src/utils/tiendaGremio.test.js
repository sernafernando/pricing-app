import { describe, expect, it } from 'vitest';
import { costoSiArs, markupGremioDesdePrecio, precioGremioDesdeMarkup } from './tiendaGremio';

// Costo SI T3 PR 6 (S13, D1, interfaz §6/§7): the markup shown for a manual Gremio price is over costo SI in pesos
// (`producto.costo_si.costo_ars`), never the list cost (`producto.costo_ars`). Invented data.
const conSi = { costo_ars: 100000, iva: 21, costo_si: { costo: 80, moneda: 'USD', fuente: 'costo_si', costo_ars: 80000 } };

describe('costoSiArs', () => {
  it('reads costo SI in pesos, not the list cost', () => {
    expect(costoSiArs(conSi)).toBe(80000);
  });

  it('is null without costo SI, without pesos or with no positive cost (never the list cost, never 0)', () => {
    expect(costoSiArs({ costo_ars: 100000 })).toBeNull();
    expect(costoSiArs({ costo_ars: 100000, costo_si: null })).toBeNull();
    expect(costoSiArs({ costo_ars: 100000, costo_si: { costo: 80, moneda: 'USD', costo_ars: null } })).toBeNull();
    expect(costoSiArs({ costo_si: { costo: 0, moneda: 'ARS', costo_ars: 0 } })).toBeNull();
  });

  it('an ARS costo SI is its pesos as given', () => {
    expect(costoSiArs({ costo_si: { costo: 50000, moneda: 'ARS', costo_ars: 50000 } })).toBe(50000);
  });
});

// Audit (handoffs/tienda-sell-out-auditoria.md §4): varios is the `pricing_constants` value (7.2 in prod), never a
// hardcoded 7, so a Gremio price built at 10% reads back as 10%, not 9.79%.
const VARIOS = 7.2;

describe('markupGremioDesdePrecio', () => {
  it('is over costo SI and inverts the price with the given varios', () => {
    expect(markupGremioDesdePrecio(80000, 80000 * 1.072 * 1.2, VARIOS)).toBeCloseTo(20, 6);
  });

  it('uses the varios it is given, not a fixed 7', () => {
    expect(markupGremioDesdePrecio(80000, 80000 * 1.072 * 1.1, 7.2)).toBeCloseTo(10, 6);
    expect(markupGremioDesdePrecio(80000, 80000 * 1.065 * 1.1, 6.5)).toBeCloseTo(10, 6);
  });

  it('is null without a cost', () => {
    expect(markupGremioDesdePrecio(null, 100000, VARIOS)).toBeNull();
  });

  it('is null while varios is unknown (never a made-up constant)', () => {
    expect(markupGremioDesdePrecio(80000, 100000, null)).toBeNull();
    expect(markupGremioDesdePrecio(80000, 100000, undefined)).toBeNull();
  });
});

// Owner L20 (option B): the Gremio price built from a markup is over costo SI in pesos too.
describe('precioGremioDesdeMarkup', () => {
  it('builds the price over costo SI, not the list cost', () => {
    const precio = precioGremioDesdeMarkup(costoSiArs(conSi), 20, conSi.iva, VARIOS);
    expect(precio.sin_iva).toBeCloseTo(80000 * 1.072 * 1.2, 6);
    expect(precio.con_iva).toBeCloseTo(80000 * 1.072 * 1.2 * 1.21, 6);
  });

  it('round-trips with markupGremioDesdePrecio', () => {
    const precio = precioGremioDesdeMarkup(80000, 35, 21, VARIOS);
    expect(markupGremioDesdePrecio(80000, precio.sin_iva, VARIOS)).toBeCloseTo(35, 6);
  });

  it('is null without a cost: never a price of 0, never over the list cost', () => {
    expect(precioGremioDesdeMarkup(costoSiArs({ costo_ars: 100000, iva: 21 }), 20, 21, VARIOS)).toBeNull();
    expect(precioGremioDesdeMarkup(null, 20, 21, VARIOS)).toBeNull();
  });

  it('is null while varios is unknown (never a made-up constant)', () => {
    expect(precioGremioDesdeMarkup(80000, 20, 21, null)).toBeNull();
  });

  it('defaults the IVA to 21', () => {
    expect(precioGremioDesdeMarkup(1000, 0, undefined, VARIOS).con_iva).toBeCloseTo(1000 * 1.072 * 1.21, 6);
  });
});
