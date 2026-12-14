/**
 * Pure helpers of the Tareas board (study §8.4): where a drop lands (`POST /odoo/tareas/{id}/mover` takes the target
 * column and the card it lands after), the optimistic reorder, and the deadline round-trip with the date input.
 */
import { describe, it, expect } from 'vitest';
import {
  aplicarMovimiento,
  destinoDeArrastre,
  diaCorto,
  enColumna,
  idColumna,
  idTarjeta,
  inputAVence,
  motivo,
  venceAInput,
} from './tablero';

const t = (id, etapa_id, orden) => ({ id, nombre: `T${id}`, etapa_id, orden });
// Column 1: 10, 11, 12 (in that order); column 2: 20.
const TAREAS = [t(11, 1, 2), t(10, 1, 1), t(20, 2, 1), t(12, 1, 3)];

describe('enColumna', () => {
  it('lists a column by orden, then id', () => {
    expect(enColumna(TAREAS, 1).map((x) => x.id)).toEqual([10, 11, 12]);
    expect(enColumna([t(3, 1, 1), t(2, 1, 1)], 1).map((x) => x.id)).toEqual([2, 3]);
  });
});

describe('destinoDeArrastre', () => {
  it('a card dropped on another column lands last in it', () => {
    expect(destinoDeArrastre(TAREAS, idTarjeta(11), idColumna(2))).toEqual({ tareaId: 11, etapaId: 2, despuesDeId: 20 });
  });

  it('a card dropped on an empty column lands first', () => {
    expect(destinoDeArrastre(TAREAS, idTarjeta(20), idColumna(3))).toEqual({ tareaId: 20, etapaId: 3, despuesDeId: null });
  });

  it('a card dropped on a card of another column lands before it', () => {
    expect(destinoDeArrastre(TAREAS, idTarjeta(20), idTarjeta(11))).toEqual({ tareaId: 20, etapaId: 1, despuesDeId: 10 });
    expect(destinoDeArrastre(TAREAS, idTarjeta(20), idTarjeta(10))).toEqual({ tareaId: 20, etapaId: 1, despuesDeId: null });
  });

  it('within its column, moving down lands after the card, moving up before it', () => {
    expect(destinoDeArrastre(TAREAS, idTarjeta(10), idTarjeta(12))).toEqual({ tareaId: 10, etapaId: 1, despuesDeId: 12 });
    expect(destinoDeArrastre(TAREAS, idTarjeta(12), idTarjeta(10))).toEqual({ tareaId: 12, etapaId: 1, despuesDeId: null });
    expect(destinoDeArrastre(TAREAS, idTarjeta(12), idTarjeta(11))).toEqual({ tareaId: 12, etapaId: 1, despuesDeId: 10 });
  });

  it('a drop that changes nothing, or lands nowhere, is no move', () => {
    expect(destinoDeArrastre(TAREAS, idTarjeta(11), idTarjeta(11))).toBeNull();
    expect(destinoDeArrastre(TAREAS, idTarjeta(12), idColumna(1))).toBeNull(); // already last
    expect(destinoDeArrastre(TAREAS, idTarjeta(11), null)).toBeNull();
    expect(destinoDeArrastre(TAREAS, idTarjeta(99), idColumna(2))).toBeNull();
  });
});

describe('aplicarMovimiento', () => {
  it('moves the card to its column after the given card and renumbers that column', () => {
    const nuevas = aplicarMovimiento(TAREAS, { tareaId: 20, etapaId: 1, despuesDeId: 10 });
    expect(enColumna(nuevas, 1).map((x) => x.id)).toEqual([10, 20, 11, 12]);
    expect(enColumna(nuevas, 2)).toEqual([]);
    expect(TAREAS.find((x) => x.id === 20).etapa_id).toBe(2); // the input is not changed
  });

  it('without a card to follow, the card goes first', () => {
    const nuevas = aplicarMovimiento(TAREAS, { tareaId: 12, etapaId: 1, despuesDeId: null });
    expect(enColumna(nuevas, 1).map((x) => x.id)).toEqual([12, 10, 11]);
  });
});

describe('deadline and the date input', () => {
  it('a deadline shows as its day in Buenos Aires', () => {
    expect(venceAInput('2026-12-12T02:59:59Z')).toBe('2026-12-11');
    expect(venceAInput(null)).toBe('');
  });

  it('a deadline shows short as dd/mm of its day in Buenos Aires', () => {
    expect(diaCorto('2026-12-08T23:59:59-03:00')).toBe('08/12');
    expect(diaCorto('2026-12-12T02:59:59Z')).toBe('11/12');
  });

  it('a day is sent as its end in Buenos Aires, with the offset', () => {
    expect(inputAVence('2026-12-11')).toBe('2026-12-11T23:59:59-03:00');
    expect(inputAVence('')).toBeNull();
  });
});

describe('motivo', () => {
  const fallo = (data) => ({ response: { status: 503, data } });

  it('reads the proxy envelope {error: {code, message}} first, then {detail}, then FastAPI 422 lists', () => {
    expect(motivo(fallo({ error: { code: 'odoo_no_responde', message: 'Odoo no responde.' } }), 'x')).toBe('Odoo no responde.');
    expect(motivo(fallo({ detail: 'Sin clave de Odoo' }), 'x')).toBe('Sin clave de Odoo');
    expect(motivo(fallo({ detail: [{ msg: 'Value error, no puede ser null' }, { msg: 'nombre muy largo' }] }), 'x')).toBe(
      'no puede ser null. nombre muy largo',
    );
  });

  it('anything else gives the default', () => {
    expect(motivo(new Error('red'), 'No se pudo.')).toBe('No se pudo.');
    expect(motivo(fallo({ error: { code: 'x' } }), 'No se pudo.')).toBe('No se pudo.');
  });
});
