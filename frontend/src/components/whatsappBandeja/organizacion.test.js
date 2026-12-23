/**
 * WhatsApp folders and flags (owner L6-L8, handoffs/whatsapp-carpetas-plan.md): the folder a list asks for, the
 * flags' order and colors, and the client-side checks that mirror the backend (unique names, who edits a global flag).
 * Invented names.
 */
import { describe, it, expect } from 'vitest';
import {
  BANDEJA,
  COLORES,
  TODOS,
  conteoDe,
  editable,
  nombreRepetido,
  ordenarEtiquetas,
  paramsOrganizacion,
  intercambio,
} from './organizacion';

const etiqueta = (id, nombre, global = false, color = 'azul') => ({ id, nombre, color, global });

describe('paramsOrganizacion', () => {
  it('asks for every chat by default, as the inbox did before folders', () => {
    expect(paramsOrganizacion(TODOS, null)).toEqual({});
  });

  it('asks for the inbox (chats in none of my folders) or one folder', () => {
    expect(paramsOrganizacion(BANDEJA, null)).toEqual({ carpeta: 'bandeja' });
    expect(paramsOrganizacion(7, null)).toEqual({ carpeta: 7 });
  });

  it('adds the flag filter, with or without a folder', () => {
    expect(paramsOrganizacion(TODOS, 3)).toEqual({ etiqueta: 3 });
    expect(paramsOrganizacion(7, 3)).toEqual({ carpeta: 7, etiqueta: 3 });
  });
});

describe('conteoDe', () => {
  const carpetas = [
    { carpeta_id: null, total: 12, sin_responder: 2 },
    { carpeta_id: 7, total: 3, sin_responder: 0 },
  ];

  it('finds the inbox (null) and a folder', () => {
    expect(conteoDe(carpetas, BANDEJA)).toEqual({ total: 12, sin_responder: 2 });
    expect(conteoDe(carpetas, 7)).toEqual({ total: 3, sin_responder: 0 });
  });

  it('is null when the list does not bring counts', () => {
    expect(conteoDe(undefined, 7)).toBeNull();
  });

  it('is 0 for a folder the counts do not name yet (new, so empty)', () => {
    expect(conteoDe(carpetas, 99)).toEqual({ total: 0, sin_responder: 0 });
  });
});

describe('ordenarEtiquetas', () => {
  it('puts the global flags first, then by name ignoring case and accents', () => {
    const lista = [etiqueta(1, 'zona sur'), etiqueta(2, 'Urgente', true), etiqueta(3, 'Ánimo'), etiqueta(4, 'Postventa', true)];
    expect(ordenarEtiquetas(lista).map((e) => e.nombre)).toEqual(['Postventa', 'Urgente', 'Ánimo', 'zona sur']);
  });
});

describe('nombreRepetido', () => {
  const lista = [etiqueta(1, 'Urgente', true), etiqueta(2, 'Mayorista')];

  it('ignores case and surrounding spaces, like the backend', () => {
    expect(nombreRepetido(lista, '  mayorista ')).toBe(true);
    expect(nombreRepetido(lista, 'Minorista')).toBe(false);
  });

  it('does not count the item being renamed', () => {
    expect(nombreRepetido(lista, 'mayorista', 2)).toBe(false);
  });

  it('compares a global flag only with the globals and a personal one only with mine', () => {
    expect(nombreRepetido(lista, 'urgente', null, false)).toBe(false);
    expect(nombreRepetido(lista, 'urgente', null, true)).toBe(true);
  });
});

describe('editable', () => {
  it('lets me edit my flags, and the global ones only with whatsapp.etiquetas_globales', () => {
    expect(editable(etiqueta(1, 'Mía'), false)).toBe(true);
    expect(editable(etiqueta(2, 'Urgente', true), false)).toBe(false);
    expect(editable(etiqueta(2, 'Urgente', true), true)).toBe(true);
  });
});

describe('intercambio', () => {
  const carpetas = [
    { id: 1, nombre: 'Clientes grandes', orden: 1 },
    { id: 2, nombre: 'Licitaciones', orden: 2 },
    { id: 3, nombre: 'Seguimiento', orden: 3 },
  ];

  it('swaps the order with the neighbour above or below', () => {
    expect(intercambio(carpetas, 2, -1)).toEqual([
      { id: 2, orden: 1 },
      { id: 1, orden: 2 },
    ]);
    expect(intercambio(carpetas, 2, 1)).toEqual([
      { id: 2, orden: 3 },
      { id: 3, orden: 2 },
    ]);
  });

  it('past a folder that shares its order (ties go by name), numbers them all 0..n in the new order', () => {
    const empatadas = [
      { id: 1, nombre: 'A', orden: 1 },
      { id: 2, nombre: 'B', orden: 1 },
      { id: 3, nombre: 'C', orden: 4 },
    ];
    expect(intercambio(empatadas, 2, -1)).toEqual([
      { id: 2, orden: 0 },
      { id: 3, orden: 2 },
    ]);
    expect(intercambio(empatadas, 1, 1)).toEqual([
      { id: 2, orden: 0 },
      { id: 3, orden: 2 },
    ]);
  });

  it('never sends a negative order (the backend refuses it)', () => {
    const arriba = [
      { id: 1, nombre: 'A', orden: 0 },
      { id: 2, nombre: 'B', orden: 0 },
    ];
    const cambios = intercambio(arriba, 2, -1);
    expect(cambios).toEqual([{ id: 1, orden: 1 }]); // B keeps 0 and now goes first; A steps down to 1
    expect(cambios.every((c) => c.orden >= 0)).toBe(true);
  });

  it('does nothing at either end', () => {
    expect(intercambio(carpetas, 1, -1)).toEqual([]);
    expect(intercambio(carpetas, 3, 1)).toEqual([]);
  });
});

describe('COLORES', () => {
  it('is the backend palette, in order', () => {
    expect(COLORES.map((c) => c.key)).toEqual(['rojo', 'naranja', 'amarillo', 'verde', 'azul', 'violeta', 'gris']);
  });
});
