/** Mail templates with editable placeholders in the composer (owner 17/12: "templates con placeholders editables como
 * tiene rrhh en las sanciones"). Invented data. */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import Redactar from './Redactar';
import api from '../../services/api';

vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));
vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => false }) }));
vi.mock('../../store/authStore', () => ({ useAuthStore: (pick) => pick({ user: { nombre: 'Ana Vendedora' } }) }));

const BUZONES = [{ id: 1, direccion: 'ventas@example.com', nombre: 'Ventas' }];
const SPANISH = {
  subject: 'Resumen {año}',
  body: 'Hola { nombre y apellido }, tu teléfono es {teléfono} y pagás {precio/unidad 😀}. {}{ }',
};
const LOOSE = { subject: 'Oferta {', body: 'Hola } { nombre }' };
const own = (t) => ({ mine: true, for_me: true, can_edit: true, shared_by: null, user_ids: [], role_ids: [], ...t });
const QUOTE = own({
  id: 1,
  name: 'Presupuesto',
  subject: 'Presupuesto {numero}',
  body: 'Hola {nombre}:\nVa el {numero}, vence en {dias_validez} días.\n{mi_nombre}',
});
const THANKS = own({ id: 2, name: 'Gracias', subject: '', body: 'Gracias por escribir.', mine: false, shared_by: 'Jefa' });
const NATURAL = own({ id: 4, name: 'Resumen', ...SPANISH });
const BRACES = own({ id: 5, name: 'Llaves sueltas', ...LOOSE });
const FOREIGN = own({ id: 3, name: 'De otro equipo', subject: '', body: 'x', mine: false, for_me: false });

const message = () => screen.getByLabelText('Mensaje');
const lines = () => [...message().querySelectorAll('p')].map((p) => p.textContent);
const subject = () => screen.getByLabelText('Asunto');
const labelled = (name) => ({ name: (label) => label.toLowerCase() === name });
const field = (name) => within(screen.getByRole('group', { name: 'Datos del mensaje' })).getByRole('textbox', labelled(name));
const noField = (name) => expect(screen.queryByRole('textbox', labelled(name))).not.toBeInTheDocument();
const fill = (name, value) => fireEvent.change(field(name), { target: { value } });
const pick = (id) => fireEvent.change(screen.getByLabelText('Plantilla'), { target: { value: String(id) } });
const write = (text) => act(() => message().editor.chain().focus('end').insertContent(text).run());
const send = () => fireEvent.click(screen.getByRole('button', { name: 'Enviar' }));

const VARIABLES = { '/text-variables': { my_name: null, variables: [] }, '/mail/text-values': { contact: null, company: null, nombre: null, variables: {} } };

const compose = async (initial = {}) => {
  render(<Redactar buzones={BUZONES} inicial={{ buzon_id: 1, ...initial }} onCerrar={vi.fn()} onEnviado={vi.fn()} />);
  await screen.findByRole('option', { name: 'Presupuesto' });
  await act(async () => {}); // the variables
};

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation((url) => {
    if (VARIABLES[url]) return Promise.resolve({ data: VARIABLES[url] });
    if (url === '/mail/templates') return Promise.resolve({ data: [QUOTE, THANKS, NATURAL, FOREIGN] });
    if (url === '/mail/sugerencias') {
      return Promise.resolve({ data: [{ direccion: 'laura@example.org', nombre: 'Laura', empresa: 'López SA', tipo: 'cliente' }] });
    }
    return new Promise(() => {}); // no signature: the mail goes as before
  });
  api.post.mockResolvedValue({ data: { copia_en_enviados: true } });
});

describe('Redactar templates', () => {
  it('offers mine and the ones shared with me, not the ones I only manage', async () => {
    await compose();
    const select = screen.getByLabelText('Plantilla');
    expect(within(select).getAllByRole('option').map((o) => o.textContent)).toEqual(['Elegir plantilla…', 'Presupuesto', 'Resumen', 'Gracias']);
    expect(within(select).getAllByRole('group').map((g) => g.label)).toEqual(['Mías', 'Compartidas conmigo']);
  });

  it('fills subject and message live from the fields, and sends the result', async () => {
    await compose({ para: ['laura@example.org'] });
    pick(1);
    expect(subject()).toHaveValue('Presupuesto {numero}');
    expect(lines()).toEqual(['Hola {nombre}:', 'Va el {numero}, vence en {dias_validez} días.', 'Ana Vendedora']);
    expect(field('mi nombre')).toHaveValue('Ana Vendedora');
    fill('nombre', 'Laura');
    fill('numero', '0012');
    fill('dias validez', '7');
    expect(subject()).toHaveValue('Presupuesto 0012');
    expect(lines()).toEqual(['Hola Laura:', 'Va el 0012, vence en 7 días.', 'Ana Vendedora']);
    fill('mi nombre', 'Ana V.'); // an automatic one can be changed
    send();
    await waitFor(() => expect(api.post).toHaveBeenCalled());
    expect(api.post.mock.calls[0][1]).toMatchObject({
      asunto: 'Presupuesto 0012',
      cuerpo: 'Hola Laura:\nVa el 0012, vence en 7 días.\nAna V.',
    });
    expect(api.post.mock.calls[0][1]).not.toHaveProperty('cuerpo_html');
  });

  it('never sends a field still to fill; saving the draft is fine', async () => {
    await compose({ para: ['laura@example.org'] });
    pick(1);
    fill('numero', '0012');
    send();
    expect(await screen.findByRole('alert')).toHaveTextContent('Completá o borrá estos campos: {nombre}, {dias_validez}');
    expect(api.post).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: /Guardar borrador/ }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/mail/borradores', expect.objectContaining({ asunto: 'Presupuesto 0012' })));
  });

  it('accents, ñ, spaces and signs make fields like any other', async () => {
    await compose({ para: ['laura@example.org'] });
    pick(4);
    send();
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Completá o borrá estos campos: {año}, {nombre y apellido}, {teléfono}, {precio/unidad 😀}',
    );
    expect(api.post).not.toHaveBeenCalled();
    act(() => message().editor.commands.setTextSelection({ from: 8, to: 14 })); // a part of the name
    fireEvent.click(screen.getByRole('button', { name: 'Negrita' }));
    fill('año', '2026');
    fill('nombre y apellido', 'Laura Gómez');
    fill('teléfono', '11');
    fill('precio/unidad 😀', '$ 5');
    expect(subject()).toHaveValue('Resumen 2026');
    expect(lines()).toEqual(['Hola Laura Gómez, tu teléfono es 11 y pagás $ 5. {}{ }']);
    send();
    await waitFor(() => expect(api.post).toHaveBeenCalled());
  });

  it('the warning always lists what "Enviar igual" lets through', async () => {
    await compose({ para: ['laura@example.org'] });
    pick(1);
    fill('numero', '1');
    fill('dias validez', '7');
    send();
    expect(await screen.findByRole('alert')).toHaveTextContent('campos: {nombre}Enviar igual');
    pick(4); // another template, with the warning still there
    fill('año', '2026');
    expect(screen.getByRole('alert')).toHaveTextContent('{nombre y apellido}, {teléfono}, {precio/unidad 😀}Enviar igual');
    ['nombre y apellido', 'teléfono', 'precio/unidad 😀'].forEach((name) => fill(name, 'X'));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();
  });

  it('a loose brace in the subject and another in the message are not a field; the formatting is the name\'s', async () => {
    api.get.mockImplementation((url) => Promise.resolve({ data: VARIABLES[url] ?? (url === '/mail/templates' ? [QUOTE, BRACES] : []) }));
    await compose({ para: ['laura@example.org'] });
    pick(5);
    send();
    expect(await screen.findByRole('alert')).toHaveTextContent('campos: {nombre}Enviar igual');
    act(() => message().editor.commands.setTextSelection({ from: 10, to: 16 })); // "nombre", without its spaces
    fireEvent.click(screen.getByRole('button', { name: 'Negrita' }));
    fill('nombre', 'Laura');
    expect(message().querySelector('p').innerHTML).toBe('Hola } <strong>Laura</strong>');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('only spaces do not fill a field', async () => {
    await compose({ para: ['laura@example.org'] });
    pick(1);
    ['nombre', 'numero'].forEach((name) => fill(name, 'X'));
    fill('dias validez', '  ');
    send();
    expect(await screen.findByRole('alert')).toHaveTextContent('{dias_validez}');
  });

  it('writing in the message keeps what was written, and the fields left still work', async () => {
    await compose();
    pick(1);
    fill('nombre', 'Laura');
    write(' (Ventas)');
    fill('nombre', 'Lau'); // what was filled in can still be changed
    fill('dias validez', '7');
    expect(lines()).toEqual(['Hola Lau:', 'Va el {numero}, vence en 7 días.', 'Ana Vendedora (Ventas)']);
    fireEvent.change(subject(), { target: { value: 'Otro asunto' } });
    fill('numero', '0012');
    expect(subject()).toHaveValue('Otro asunto');
  });

  it('keeps the formatting when a field is filled after it', async () => {
    await compose({ para: ['laura@example.org'] });
    pick(1);
    act(() => message().editor.commands.selectAll());
    fireEvent.click(screen.getByRole('button', { name: 'Negrita' }));
    ['nombre', 'numero', 'dias validez'].forEach((name) => fill(name, 'X'));
    send();
    await waitFor(() => expect(api.post).toHaveBeenCalled());
    expect(api.post.mock.calls[0][1].cuerpo_html).toContain('<strong>Hola X:</strong>');
  });

  it('fills a field with formatting on only a part of it', async () => {
    await compose();
    pick(1);
    act(() => message().editor.commands.setTextSelection({ from: 7, to: 13 })); // "nombre", without its braces
    fireEvent.click(screen.getByRole('button', { name: 'Negrita' }));
    fill('nombre', 'Laura');
    expect(message().querySelector('p').innerHTML).toBe('Hola <strong>Laura</strong>:');
  });

  it('a template without a subject leaves the one already completed', async () => {
    await compose();
    pick(1);
    fill('numero', '0012');
    pick(2);
    expect(subject()).toHaveValue('Presupuesto 0012');
    noField('numero');
  });

  it('a value is only text, never HTML', async () => {
    await compose();
    pick(1);
    fill('nombre', '<img src=x>');
    expect(lines()[0]).toBe('Hola <img src=x>:');
    expect(message().querySelector('img')).toBeNull();
  });

  it('asks before replacing what was written, and only then', async () => {
    await compose();
    write('Mi texto');
    pick(1);
    expect(lines()).toEqual(['Mi texto']);
    fireEvent.click(screen.getByRole('button', { name: 'Cancelar' }));
    expect(screen.getByLabelText('Plantilla')).toHaveValue('');
    pick(1);
    fireEvent.click(screen.getByRole('button', { name: 'Reemplazar' }));
    expect(lines()[0]).toBe('Hola {nombre}:');
    pick(2); // nothing of mine to lose
    expect(lines()).toEqual(['Gracias por escribir.']);
  });

  it('a subject written by hand is not lost either', async () => {
    await compose();
    fireEvent.change(subject(), { target: { value: 'Mi asunto' } });
    pick(2); // it has no subject: mine stays
    expect(subject()).toHaveValue('Mi asunto');
    pick(1);
    expect(subject()).toHaveValue('Mi asunto');
    fireEvent.click(screen.getByRole('button', { name: 'Reemplazar' }));
    expect(subject()).toHaveValue('Presupuesto {numero}');
  });

  it('a reply keeps its subject, whatever braces the customer wrote there', async () => {
    await compose({ para: ['laura@example.org'], asunto: 'Re: {urgente}', en_respuesta_a: 11 });
    pick(1);
    expect(subject()).toHaveValue('Re: {urgente}');
    noField('urgente');
    ['nombre', 'numero', 'dias validez'].forEach((name) => fill(name, 'X'));
    send();
    await waitFor(() => expect(api.post).toHaveBeenCalled());
  });

  it('knows who it is for when the address was picked from the suggestions', async () => {
    await compose();
    pick(1);
    const to = screen.getByRole('combobox', { name: 'Para' });
    act(() => to.focus());
    fireEvent.change(to, { target: { value: 'lau' } });
    fireEvent.click(await screen.findByRole('option', { name: /Laura/ }));
    expect(field('nombre')).toHaveValue('Laura');
    expect(lines()[0]).toBe('Hola Laura:');
    fireEvent.click(screen.getByRole('button', { name: 'Quitar laura@example.org' }));
    expect(lines()[0]).toBe('Hola {nombre}:'); // never the name of somebody else
  });

  it('a reopened draft still asks for the fields it was saved without', async () => {
    await compose({ borrador_id: 5, para: ['laura@example.org'], asunto: 'Presupuesto', cuerpo: 'Hola {nombre}' });
    send();
    expect(await screen.findByRole('alert')).toHaveTextContent('{nombre}');
    fill('nombre', 'Laura');
    expect(lines()).toEqual(['Hola Laura']);
  });

  it('a draft that says {codigo} on purpose can still be sent, and nothing in it is filled in by itself', async () => {
    api.put.mockResolvedValue({ data: {} });
    await compose({ borrador_id: 5, para: ['laura@example.org'], cuerpo: 'Usá {codigo} y {fecha}, escribí a {mail}' });
    fireEvent.click(screen.getByRole('button', { name: 'Quitar laura@example.org' }));
    fireEvent.change(screen.getByRole('combobox', { name: 'Para' }), { target: { value: 'otra@example.org,' } });
    expect(lines()).toEqual(['Usá {codigo} y {fecha}, escribí a {mail}']);
    send();
    expect(await screen.findByRole('alert')).toHaveTextContent('{codigo}, {fecha}, {mail}');
    expect(api.post).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Enviar igual' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/mail/enviar', { borrador_id: 5 }));
    expect(api.put.mock.calls[0][1].cuerpo).toBe('Usá {codigo} y {fecha}, escribí a {mail}');
  });

  it('braces in a mail without a template are plain text', async () => {
    await compose({ para: ['laura@example.org'] });
    write('El código es {ABC}');
    send();
    await waitFor(() => expect(api.post).toHaveBeenCalled());
  });

  it('without templates the composer works as always', async () => {
    api.get.mockImplementation((url) =>
      VARIABLES[url] ? Promise.resolve({ data: VARIABLES[url] }) : url === '/mail/templates' ? Promise.reject(new Error('caído')) : new Promise(() => {}),
    );
    render(<Redactar buzones={BUZONES} inicial={{ buzon_id: 1, para: ['a@example.org'] }} onCerrar={vi.fn()} onEnviado={vi.fn()} />);
    expect(await screen.findByText('No se pudieron cargar las plantillas')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Mis plantillas' }));
    await waitFor(() => expect(api.get.mock.calls.filter(([url]) => url === '/mail/templates')).toHaveLength(2)); // tries again
    expect(screen.queryByText(/Todavía no tenés plantillas/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Cerrar modal' }));
    send();
    await waitFor(() => expect(api.post).toHaveBeenCalled());
  });
});
