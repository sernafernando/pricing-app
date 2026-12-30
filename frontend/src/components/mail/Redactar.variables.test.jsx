/** Variables with "{" while writing a mail (owner 30/12: "hacelo en mails también"). Invented data. */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import Redactar from './Redactar';
import api from '../../services/api';

vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));
vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => false }) }));
vi.mock('../../store/authStore', () => ({ useAuthStore: (pick) => pick({ user: { nombre: 'Ana Vendedora' } }) }));

const BUZONES = [{ id: 1, direccion: 'ventas@example.com', nombre: 'Ventas' }];
const LAURA = 'laura@example.org';
const OTRA = 'otra@example.org';
const mine = { mine: true, for_me: true, can_edit: true, shared_by: null, user_ids: [], role_ids: [] };
const ADDRESS = { id: 6, name: 'direccion', value: 'Av. Siempreviva 742\nPlanta baja', ...mine };

// jsdom doesn't measure text; the list only needs somewhere to go.
Range.prototype.getClientRects = () => [new DOMRect(0, 0, 1, 16)];
Range.prototype.getBoundingClientRect = () => new DOMRect(0, 0, 1, 16);

let server;
let failing;
const VALUES = '/mail/text-values';
const nothing = { contact: null, company: null, nombre: null, variables: {} };

beforeEach(() => {
  vi.clearAllMocks();
  failing = [];
  server = {
    variables: [ADDRESS],
    my_name: null,
    templates: [],
    values: { [LAURA]: { ...nothing, contact: 'Laura Gómez', company: 'López SA' }, [OTRA]: { ...nothing, contact: 'Otto' } },
  };
  api.get.mockImplementation((url, { params } = {}) => {
    if (failing.includes(url)) return Promise.reject(new Error('caído'));
    if (url === '/mail/templates') return Promise.resolve({ data: server.templates });
    if (url === '/text-variables') return Promise.resolve({ data: { my_name: server.my_name, variables: server.variables } });
    if (url === VALUES) return Promise.resolve({ data: server.values[params.address] ?? nothing });
    return new Promise(() => {});
  });
  api.post.mockResolvedValue({ data: { copia_en_enviados: true } });
  api.put.mockResolvedValue({ data: {} });
});

const message = () => screen.getByLabelText('Mensaje');
const editor = () => message().editor;
const lines = () => [...message().querySelectorAll('p')].map((p) => p.innerText ?? p.textContent);
const subject = () => screen.getByLabelText('Asunto');
const panel = () => screen.getByRole('group', { name: 'Datos del mensaje' });
const row = (name) => within(panel()).getByLabelText(name);
const list = () => screen.queryByRole('listbox', { name: 'Variables' });
/** As the keyboard does: one letter at a time. */
const type = (text) => act(() => { [...text].forEach((c) => editor().commands.insertContent(c)); });
const typeSubject = (value) => { act(() => subject().focus()); fireEvent.change(subject(), { target: { value, selectionStart: value.length } }); };
const send = (name = 'Enviar') => fireEvent.click(screen.getByRole('button', { name }));
const sent = () => api.post.mock.calls.find(([url]) => url === '/mail/enviar')?.[1];
const read = () => waitFor(() => expect(api.get.mock.calls.map(([url]) => url)).toEqual(expect.arrayContaining(['/text-variables'])));

const compose = async (initial = {}) => {
  render(<Redactar buzones={BUZONES} inicial={{ buzon_id: 1, para: [LAURA], ...initial }} onCerrar={vi.fn()} onEnviado={vi.fn()} />);
  await read();
  await act(async () => {});
  act(() => { editor().commands.focus('start'); });
  await waitFor(() => expect(editor().isFocused).toBe(true)); // a frame later
};

describe('"{" in the message', () => {
  it('opens the list, the arrows and Enter choose, and its value goes in', async () => {
    await compose();
    type('Hola {');
    expect(within(list()).getAllByRole('option').map((o) => o.querySelector('code').textContent)).toEqual(
      ['{nombre}', '{empresa}', '{mail}', '{mi_nombre}', '{mi_mail}', '{fecha}', '{direccion}'],
    );
    type('no');
    fireEvent.keyDown(message(), { key: 'Enter' });
    expect(lines()).toEqual(['Hola Laura Gómez']);
    expect(list()).not.toBeInTheDocument();
    expect(row('Nombre')).toHaveValue('Laura Gómez');
  });

  it('a whole one typed is replaced in sight, with its lines, and what goes out is what is read', async () => {
    await compose();
    type('Estamos en {direccion}. Saludos');
    expect(message().querySelector('p').innerHTML).toBe('Estamos en Av. Siempreviva 742<br>Planta baja. Saludos');
    send();
    await waitFor(() => expect(sent()).toMatchObject({ cuerpo: 'Estamos en Av. Siempreviva 742\nPlanta baja. Saludos' }));
    expect(sent()).not.toHaveProperty('cuerpo_html');
  });

  it('Escape closes it and leaves the brace', async () => {
    await compose();
    type('{');
    fireEvent.keyDown(message(), { key: 'Escape' });
    expect(list()).not.toBeInTheDocument();
    type('ABC}');
    expect(lines()).toEqual(['{ABC}']);
    send();
    await waitFor(() => expect(sent().cuerpo).toBe('{ABC}')); // not a variable: as always
  });

  it('keeps the formatting it is in', async () => {
    await compose();
    act(() => { editor().commands.toggleBold(); });
    act(() => { editor().view.dispatch(editor().state.tr.insertText('Hola {nombre}')); });
    expect(message().querySelector('strong').textContent).toBe('Hola Laura Gómez');
  });

  it('changing it in the panel changes only its places, never what was written by hand', async () => {
    await compose();
    type('{nombre}, {nombre}: gracias');
    act(() => { editor().commands.insertContentAt(6, 'XX'); }); // inside the first one
    fireEvent.change(row('Nombre'), { target: { value: 'Lau' } });
    expect(lines()).toEqual(['LauraXX Gómez, Lau: gracias']);
  });

  it('one split in two paragraphs is written by hand too', async () => {
    await compose();
    type('{nombre} de {empresa}');
    act(() => { editor().chain().setTextSelection(7).splitBlock().run(); }); // after "Laura "
    fireEvent.change(row('Empresa'), { target: { value: 'Otra' } });
    expect(lines()).toEqual(['Laura ', 'Gómez de Otra']);
    expect(within(panel()).queryByLabelText('Nombre')).not.toBeInTheDocument();
  });
});

describe('"{" in the subject', () => {
  it('opens the same list and shares the value with the message', async () => {
    await compose();
    typeSubject('Para {empr');
    fireEvent.keyDown(subject(), { key: 'Enter' });
    expect(subject()).toHaveValue('Para López SA');
    type('{empresa}');
    fireEvent.change(row('Empresa'), { target: { value: 'López Hnos.' } });
    expect(subject()).toHaveValue('Para López Hnos.');
    expect(lines()).toEqual(['López Hnos.']);
    expect(within(panel()).getAllByLabelText('Empresa')).toHaveLength(1);
  });

  it('the list goes away with the focus', async () => {
    await compose();
    typeSubject('Para {empr');
    expect(list()).toBeInTheDocument();
    act(() => screen.getByRole('combobox', { name: 'Para' }).focus());
    expect(list()).not.toBeInTheDocument();
  });

  it('one with lines goes in a single one', async () => {
    await compose();
    typeSubject('{direccion}');
    expect(subject()).toHaveValue('Av. Siempreviva 742 Planta baja');
  });
});

describe('what was already there', () => {
  it('in a reply, the customer\'s braces stay whatever is written next to them', async () => {
    await compose({ asunto: 'Re: {nombre}', cuerpo: '\n\nEl cliente escribió:\nusá {nombre}', en_respuesta_a: 11 });
    type('Hola {nombre}');
    typeSubject('Re: {nombre} listo');
    expect(lines()).toEqual(['Hola Laura Gómez', '', 'El cliente escribió:', 'usá {nombre}']);
    expect(subject()).toHaveValue('Re: {nombre} listo');
    fireEvent.change(row('Nombre'), { target: { value: 'Lau' } });
    expect(lines()).toEqual(['Hola Lau', '', 'El cliente escribió:', 'usá {nombre}']);
  });
});

describe('the subject of a reopened reply', () => {
  const alert = () => screen.findByRole('alert');
  const reopen = (asunto, more = {}) => {
    api.put.mockResolvedValue({ data: {} });
    return compose({ borrador_id: 5, en_respuesta_a: 11, para: [OTRA], asunto, cuerpo: 'Va', ...more });
  };
  const fill = (name, value) => fireEvent.change(row(name), { target: { value } });

  it('still asks for the variable it was saved without', async () => {
    api.post.mockResolvedValue({ data: { id: 5 } });
    await compose({ en_respuesta_a: 11, para: [OTRA], asunto: 'Re: x' });
    typeSubject('Re: x {empresa}'); // nobody knows it
    fireEvent.click(screen.getByRole('button', { name: /Guardar borrador/ }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/mail/borradores', expect.objectContaining({ asunto: 'Re: x {empresa}' })));
    cleanup();
    api.post.mockClear();

    await reopen('Re: x {empresa}');
    send();
    expect(await alert()).toHaveTextContent('Completá o borrá estos campos: {empresa}');
    expect(sent()).toBeUndefined();
    fill('Empresa', 'Otra SA');
    expect(subject()).toHaveValue('Re: x Otra SA');
    send();
    await waitFor(() => expect(sent()).toBeDefined());
    expect(api.put.mock.calls.find(([url]) => url === '/mail/borradores/5')[1].asunto).toBe('Re: x Otra SA');
  });

  it('one of mine too, and nothing is filled in by itself', async () => {
    await reopen('Re: {direccion} {fecha}');
    expect(subject()).toHaveValue('Re: {direccion} {fecha}');
    send();
    expect(await alert()).toHaveTextContent('{direccion}, {fecha}');
    fireEvent.click(screen.getByRole('button', { name: 'Enviar igual' }));
    await waitFor(() => expect(sent()).toBeDefined());
  });

  it('the customer\'s own braces stay and go without asking', async () => {
    await reopen('Re: {urgente}');
    send();
    await waitFor(() => expect(sent()).toBeDefined());
    expect(subject()).toHaveValue('Re: {urgente}');
  });

  it('while my variables could not be read, it says so before sending', async () => {
    failing = ['/text-variables'];
    await reopen('Re: {direccion}');
    send();
    expect(sent()).toBeUndefined();
    failing = [];
    fireEvent.click(screen.getByRole('button', { name: 'Reintentar' }));
    await waitFor(() => expect(row('Direccion')).toHaveValue(''));
    expect(subject()).toHaveValue('Re: {direccion}');
  });
});

describe('who it is for', () => {
  it('a corrected name is kept for that address', async () => {
    await compose();
    type('{nombre}');
    fireEvent.change(row('Nombre'), { target: { value: 'Lau' } });
    fireEvent.blur(row('Nombre'));
    await waitFor(() => expect(api.put).toHaveBeenCalledWith(VALUES, { variable_id: null, value: 'Lau' }, { params: { address: LAURA } }));
  });

  it('one already corrected is used, and the company when nobody knows the person', async () => {
    server.values[LAURA].nombre = 'Laurita';
    server.values[OTRA] = { ...nothing, company: 'Otra SA' };
    await compose();
    type('{nombre}');
    expect(lines()).toEqual(['Laurita']);
    fireEvent.click(screen.getByRole('button', { name: `Quitar ${LAURA}` }));
    expect(lines()).toEqual(['{nombre}']);
    fireEvent.change(screen.getByRole('combobox', { name: 'Para' }), { target: { value: `${OTRA},` } });
    await waitFor(() => expect(lines()).toEqual(['Otra SA']));
  });

  it('what was typed for one never goes to another', async () => {
    await compose();
    type('{nombre} {direccion}');
    fireEvent.change(row('Nombre'), { target: { value: 'Lau' } });
    fireEvent.click(screen.getByRole('button', { name: `Quitar ${LAURA}` }));
    fireEvent.change(screen.getByRole('combobox', { name: 'Para' }), { target: { value: `${OTRA},` } });
    await waitFor(() => expect(lines()[0]).toMatch(/^Otto /));
  });

  it('one typed before there is an address is kept for it when the mail goes', async () => {
    await compose({ para: [] });
    type('{nombre}');
    fireEvent.change(row('Nombre'), { target: { value: 'Lau' } });
    fireEvent.blur(row('Nombre'));
    fireEvent.change(screen.getByRole('combobox', { name: 'Para' }), { target: { value: `${LAURA},` } });
    await act(async () => {});
    expect(lines()).toEqual(['Lau']);
    expect(api.put).not.toHaveBeenCalled();
    send();
    await waitFor(() => expect(api.put).toHaveBeenCalledWith(VALUES, { variable_id: null, value: 'Lau' }, { params: { address: LAURA } }));
  });

  it('with many, it is the first one, and it says so', async () => {
    await compose({ para: [LAURA, OTRA] });
    type('{nombre}');
    expect(lines()).toEqual(['Laura Gómez']);
    expect(within(panel()).getByText(`Son los datos de ${LAURA}, la primera de Para.`)).toBeInTheDocument();
  });
});

describe('what could not be read', () => {
  it('a variable of mine is never sent with its braces without saying so, and is filled in when it is read', async () => {
    failing = ['/text-variables'];
    await compose();
    type('Estamos en {direccion}');
    expect(screen.getByRole('alert')).toHaveTextContent('No se pudieron leer tus variables');
    send();
    expect(sent()).toBeUndefined();
    expect(screen.getByRole('button', { name: 'Enviar igual' })).toBeInTheDocument();
    failing = [];
    fireEvent.click(screen.getByRole('button', { name: 'Reintentar' }));
    await waitFor(() => expect(message().textContent).toContain('Siempreviva'));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('a name that somebody may have corrected goes only if I say so', async () => {
    failing = [VALUES];
    await compose();
    type('Hola {mi_nombre}, {nombre}');
    fireEvent.change(row('Nombre'), { target: { value: 'Laura' } });
    fireEvent.click(within(panel()).getByRole('button', { name: /Volver al original/ }));
    send();
    expect(sent()).toBeUndefined();
  });

  it('without an address yet, the notice says what it is about', async () => {
    failing = ['/text-variables'];
    await compose({ para: [] });
    type('Soy {mi_nombre}');
    expect(screen.getByRole('alert')).toHaveTextContent('No se pudo leer si alguien corrigió {mi_nombre} en tus mensajes. Revisá el texto.');
  });

  it('braces that are nobody\'s go with one confirmation while it is not known', async () => {
    failing = ['/text-variables'];
    await compose();
    type('El código es {ABC}');
    send();
    fireEvent.click(await screen.findByRole('button', { name: 'Enviar igual' }));
    await waitFor(() => expect(sent().cuerpo).toBe('El código es {ABC}'));
  });
});

describe('with a template', () => {
  const T = { id: 1, name: 'Retiro', subject: 'Retiro en {direccion}', body: '{nombre}: estamos en {direccion}, clave {clave}', ...mine };
  const pick = () => fireEvent.change(screen.getByLabelText('Plantilla'), { target: { value: '1' } });

  it('uses its author\'s variables, and asks for the ones they did not share', async () => {
    const theirs = { id: 9, name: 'direccion', value: 'Otra sucursal', mine: false, shared_by: 'Jefa' };
    server.variables = [ADDRESS, { ...ADDRESS, id: 7, name: 'clave', value: 'la mía' }];
    server.templates = [{ ...T, mine: false, shared_by: 'Jefa', variables: [theirs], own_variables: [] }];
    await compose();
    await screen.findByRole('option', { name: 'Retiro' });
    pick();
    expect(subject()).toHaveValue('Retiro en Otra sucursal');
    expect(lines()).toEqual(['Laura Gómez: estamos en Otra sucursal, clave {clave}']);
    send();
    expect(await screen.findByRole('alert')).toHaveTextContent('Completá o borrá estos campos: {clave}');
    fireEvent.change(row('Clave'), { target: { value: '12' } });
    expect(lines()).toEqual(['Laura Gómez: estamos en Otra sucursal, clave 12']);
  });

  it('one undo takes the whole template away', async () => {
    server.templates = [{ ...T, variables: [], own_variables: [] }];
    await compose();
    await screen.findByRole('option', { name: 'Retiro' });
    pick();
    act(() => { editor().commands.undo(); });
    expect(lines()).toEqual(['']);
  });
});
