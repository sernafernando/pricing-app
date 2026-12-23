/** The figures of a sale as Odoo invoices them: prices of two decimals, IVA of each rate over its whole base. */
import { describe, expect, it } from 'vitest';
import { nuevaLinea, precioDe, totalesDe } from './ventaFueraPedido';

const linea = (iva, precio, cantidad = 1) => nuevaLinea({ item_id: 1, iva, motivo: null }, { precio, cantidad });

describe('ventaFueraPedido', () => {
  it('rounds the IVA once per rate, not line by line (that would be 69,75)', () => {
    const lineas = [1, 2, 3].flatMap(() => [linea('21.00', '10,03'), linea('10.50', '10,05')]);
    expect(totalesDe(lineas)).toEqual({
      neto: 60.24,
      iva: [
        { tasa: 10.5, importe: 3.17 },
        { tasa: 21, importe: 6.32 },
      ],
      total: 69.73,
    });
  });

  it.each([
    ['82,644628', 82.64],
    ['1.234,565', 1234.57],
    ['0,995', 1],
    ['0,004', null], // nothing is left of it
    ['12.5', null],
    ['1,2,345', null],
    ['82,64x', null],
  ])('a price typed as %s is %s', (texto, precio) => {
    expect(precioDe(linea('21.00', texto))).toBe(precio);
  });

  it('multiplies the rounded price', () => {
    expect(totalesDe([linea('21.00', '82,644628', 10000)])).toMatchObject({ neto: 826400, total: 999944 });
  });
});
