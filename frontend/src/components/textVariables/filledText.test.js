import { describe, expect, it } from 'vitest';
import { changed, dataIn, draftOf, edited, filled, missingIn, put } from './filledText';
import { allData, meantName, openBrace, searchData, systemData } from './variables';

const VARIABLES = [
  { id: 1, name: 'dirección', value: 'Av. Siempreviva 742', mine: true },
  { id: 2, name: 'Direccion', value: 'Otra 123', mine: false, shared_by: 'Carla' },
  { id: 3, name: 'alias', value: 'demo.alias', mine: false, shared_by: 'Carla' },
];
const DATA = allData(systemData({ contact: 'Martín', customer: 'Demo SRL', me: 'Carla' }), VARIABLES);
const original = (d) => d.original;
const reply = (body, start = draftOf(''), data = DATA) => put(start, 0, 0, body, data, original, { ask: true });

describe('the variables', () => {
  it('fill the name with the chat’s, else the customer’s, else nothing', () => {
    const name = (chat) => systemData(chat)[0];
    expect(name({ contact: 'Martín', customer: 'Demo SRL' })).toMatchObject({ original: 'Martín', from: 'Del chat' });
    expect(name({ customer: 'Demo SRL' })).toMatchObject({ original: 'Demo SRL', from: 'Del cliente' });
    expect(name({})).toMatchObject({ original: '', options: [] });
  });
  it('are once each: the system’s, then mine, then the shared ones', () => {
    expect(DATA.map((d) => d.key)).toEqual(['nombre', 'mi_nombre', 'fecha', 'v1', 'v3']);
  });
  it('are offered while a brace is open before the cursor', () => {
    expect(openBrace('Hola {no', 8)).toEqual({ start: 5, query: 'no' });
    expect(openBrace('Hola {no', 5)).toBeNull();
    expect(openBrace('Hola {nombre} y', 15)).toBeNull();
    expect(openBrace('a {\nb', 5)).toBeNull();
    expect(searchData(DATA, 'NOM').map((d) => d.name)).toEqual(['nombre', 'mi_nombre']);
    expect(searchData(DATA, '"a": 1')).toEqual([]);
  });
  it('say which one was meant', () => {
    expect(meantName(DATA, 'nombres')).toBe('nombre');
    expect(meantName(DATA, 'direcion')).toBe('dirección');
    expect(meantName(DATA, 'Nombre')).toBeNull();
    expect(meantName(DATA, 'número de pedido')).toBeNull();
  });
});

describe('a text with its variables', () => {
  it('replaces the valid ones, whatever their capitals and accents, and asks for the rest of a reply', () => {
    const { draft, caret } = reply('Hola {Nombre}, {DIRECCION}. Pedido {número}.');
    expect(draft.text).toBe('Hola Martín, Av. Siempreviva 742. Pedido {número}.');
    expect(caret).toBe(draft.text.length);
    expect(dataIn(draft).map((d) => d.name)).toEqual(['nombre', 'dirección', 'número']);
    expect(missingIn(draft).map((d) => d.name)).toEqual(['número']);
  });
  it('changes a variable everywhere without touching what was written by hand', () => {
    let { draft } = reply('Hola {nombre}. Chau {nombre}, {mi_nombre}');
    draft = edited(draft, draft.text.replace('Hola', 'Buen día'));
    draft = edited(draft, draft.text.replace('Chau', 'Hasta luego'));
    draft = changed(draft, 'nombre', 'Lucía');
    expect(draft.text).toBe('Buen día Lucía. Hasta luego Lucía, Carla');
    expect(changed(draft, 'mi_nombre', 'Caro').text).toBe('Buen día Lucía. Hasta luego Lucía, Caro');
  });
  it('leaves alone a value that was retouched by hand', () => {
    let { draft } = reply('Hola {nombre}. Chau {nombre}');
    draft = edited(draft, 'Hola Martincito. Chau Martín');
    expect(changed(draft, 'nombre', 'Lucía').text).toBe('Hola Martincito. Chau Lucía');
    draft = edited(draft, 'Hola');
    expect(dataIn(draft)).toEqual([]);
  });
  it('goes back to asking when the value is emptied, and takes one again', () => {
    let { draft } = reply('Pedido {número}, gracias');
    draft = changed(draft, 'ask:numero', '12');
    expect([draft.text, missingIn(draft).length]).toEqual(['Pedido 12, gracias', 0]);
    draft = changed(draft, 'ask:numero', '');
    expect([draft.text, missingIn(draft).length]).toEqual(['Pedido {número}, gracias', 1]);
    expect(changed(draft, 'ask:numero', '34').text).toBe('Pedido 34, gracias');
  });
  it('typed or pasted by hand: replaces the valid ones, keeps the cursor and leaves other braces as they are', () => {
    const text = 'a {nombre} b {"x": 1} {cualquiera}';
    const { draft, caret } = filled(edited(draftOf(''), text), DATA, original, { caret: 10 });
    expect(draft.text).toBe('a Martín b {"x": 1} {cualquiera}');
    expect(caret).toBe(8);
    expect(missingIn(draft)).toEqual([]);
    expect(filled(draft, DATA, original).draft).toEqual(draft); // nothing left to replace
  });
  it('a value is never read again as a variable, and one with no value stays pending', () => {
    const data = allData(systemData({ contact: '{fecha}', me: '' }), []);
    const { draft } = filled(draftOf('{nombre} {mi_nombre}'), data, original);
    expect(filled(draft, data, original).draft.text).toBe('{fecha} {mi_nombre}');
    expect(missingIn(draft).map((d) => d.name)).toEqual(['mi_nombre']);
  });
  it('puts one where the cursor is, among what was already there', () => {
    const { draft } = reply('Hola {nombre}');
    const next = put(draft, 5, 5, '{alias} ', DATA, original);
    expect(next.draft.text).toBe('Hola demo.alias Martín');
    expect(changed(next.draft, 'nombre', 'Ana').text).toBe('Hola demo.alias Ana');
  });
});
