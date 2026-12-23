/** What a line sends to be calculated and saved: the text as it was typed, or the exact price the server gave. */
import { describe, expect, it } from 'vitest';
import { aValor, cantidadNueva, cuerpoDeLinea, nuevaLinea, precioEscrito, problemaDe } from './ventaFueraPedido';

const linea = (datos) => nuevaLinea({ item_id: 1, iva: '21.00', motivo: null }, datos);

describe('ventaFueraPedido', () => {
  it.each([
    ['con_iva', '1.234,5', '1234.50'],
    ['con_iva', '12.5', null],
    ['sin_iva', '82,644', null], // two decimals: a third one is refused, not cut
    ['sin_iva', '0', null],
    ['markup', '-3,5 %', '-3.50'],
    ['markup', '-100', null],
    ['markup', '1.000', null],
  ])('%s typed as %s is %s', (modo, texto, valor) => {
    expect(aValor(modo, texto)).toBe(valor);
    expect(problemaDe(linea(precioEscrito(modo, texto))) === null).toBe(valor !== null);
  });

  it('sends the exact price the server gave, and only the number of a saved one', () => {
    const exacta = linea({ modo: 'markup', texto: '12,35', valor: '12.345679' });
    expect(cuerpoDeLinea(exacta)).toEqual({ item_id: 1, cantidad: 1, fijo: false, modo: 'markup', valor: '12.345679' });
    expect(cuerpoDeLinea({ ...exacta, lineaId: 9 })).toEqual({ item_id: 1, cantidad: 1, fijo: false, linea_id: 9 });
    expect(cuerpoDeLinea(linea({ cantidad: '0' }))).toBeNull();
  });

  it('an amount of the whole line becomes its unit price when the quantity changes', () => {
    const del = linea({ cantidad: '3', modo: 'importe_con_iva', valor: '100.00', texto: '100', lineaId: 4 });
    expect(cantidadNueva(del, '6')).toMatchObject({
      cantidad: '6',
      modo: 'con_iva',
      texto: '33,33',
      valor: null,
      lineaId: null,
    });
    // Opened again, its amount is only in the text.
    expect(cantidadNueva({ ...del, valor: null, modo: 'importe_sin_iva' }, '')).toMatchObject({ modo: 'sin_iva', texto: '33,33' });
    expect(cantidadNueva(linea({ modo: 'markup', texto: '30', lineaId: 4 }), '6')).toEqual({ cantidad: '6', delPedido: null });
  });
});
