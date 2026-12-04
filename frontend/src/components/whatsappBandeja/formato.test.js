import { describe, it, expect } from 'vitest';
import { cuando, dia, espera, iniciales, partes, tamano, telefono, titulo } from './formato';

// 2026-12-03 15:00 in Buenos Aires (UTC-3).
const AHORA = new Date('2026-12-03T18:00:00Z');

describe('whatsappBandeja/formato', () => {
  it('shows the list time as HH:MM today, Ayer, else dd/mm (Buenos Aires days)', () => {
    expect(cuando('2026-12-03T13:42:00Z', AHORA)).toBe('10:42');
    expect(cuando('2026-12-03T02:00:00Z', AHORA)).toBe('Ayer'); // 23:00 of the 2nd in Buenos Aires
    expect(cuando('2026-11-27T19:00:00Z', AHORA)).toBe('27/11');
    expect(cuando(null, AHORA)).toBe('');
  });

  it('names the thread day', () => {
    expect(dia('2026-12-03T12:00:00Z', AHORA)).toBe('Hoy');
    expect(dia('2026-12-02T12:00:00Z', AHORA)).toBe('Ayer');
    expect(dia('2026-11-27T19:00:00Z', AHORA)).toBe('Viernes 27 de noviembre');
  });

  it('formats the waiting time', () => {
    expect(espera('2026-12-03T17:42:00Z', AHORA)).toBe('18 min');
    expect(espera('2026-12-03T16:55:00Z', AHORA)).toBe('1 h 05');
    expect(espera('2026-12-03T13:00:00Z', AHORA)).toBe('5 h');
    expect(espera('2026-12-01T12:00:00Z', AHORA)).toBe('2 d');
  });

  it('formats Argentine mobiles and leaves other numbers as digits', () => {
    expect(telefono('5491155550142')).toBe('+54 9 11 5555-0142');
    expect(telefono('5493515552280')).toBe('+54 9 351 555-2280');
    expect(telefono('34600111222')).toBe('+34600111222');
  });

  it('titles, initials and sizes', () => {
    expect(titulo({ cliente: 'Electricidad Quiroga SRL', nombre: 'Martín', telefono: '1' })).toBe('Electricidad Quiroga SRL');
    expect(titulo({ cliente: null, nombre: null, telefono: '5491155550718' })).toBe('+54 9 11 5555-0718');
    expect(iniciales({ cliente: 'Electricidad Quiroga SRL' })).toBe('EQ');
    expect(iniciales({ nombre: null, cliente: null })).toBe('');
    expect(tamano(188416)).toBe('184 KB');
    expect(tamano(3 * 1024 * 1024)).toBe('3,0 MB');
  });

  it('splits http(s) links out of a text, leaving the closing punctuation and other schemes as text', () => {
    expect(partes('Mirá https://ejemplo.test/a?b=1, y http://otro.test.')).toEqual([
      { texto: 'Mirá ' },
      { url: 'https://ejemplo.test/a?b=1' },
      { texto: ', y ' },
      { url: 'http://otro.test' },
      { texto: '.' },
    ]);
    expect(partes('(ver https://es.wikipedia.test/wiki/Fuente_(electricidad)).')).toEqual([
      { texto: '(ver ' },
      { url: 'https://es.wikipedia.test/wiki/Fuente_(electricidad)' },
      { texto: ').' },
    ]);
    expect(partes('javascript:alert(1) data:text/html,x www.sin-esquema.test')).toEqual([
      { texto: 'javascript:alert(1) data:text/html,x www.sin-esquema.test' },
    ]);
  });
});
