/**
 * WhatsApp quick replies and variables in the reply box (owner 30/12): "/" puts a saved reply in the box and "{" a
 * variable, never sending by itself; the panel changes the values, and a changed one stays for the chat. Invented data.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, render, screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import api from '../services/api';
import WhatsappBandeja from './WhatsappBandeja';
import { useChatDrafts } from '../store/whatsappDraftsStore';

vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));
vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));
vi.mock('../hooks/useDebounce', () => ({ useDebounce: (v) => v }));
const perms = vi.hoisted(() => ({ share: false }));
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: (c) => perms.share && c === 'whatsapp.share_quick_replies' }) }));
vi.mock('../store/authStore', () => ({ useAuthStore: Object.assign((pick) => pick({ user: { id: 5, nombre: 'Ana' } }), { subscribe: () => () => {} }) }));
vi.mock('../hooks/useIsPhone', () => ({ default: () => false }));

const VALUES = '/whatsapp/chats/1/text-values';
const own = { mine: true, for_me: true, can_edit: true, shared_by: null, user_ids: [], role_ids: [] };
const shared = { ...own, mine: false, can_edit: false, shared_by: 'Lucía' };
const THEIR_ADDRESS = { id: 9, name: 'direccion', value: 'La de Lucía', mine: false, shared_by: 'Lucía' };
let server;
let chat;

const message = (extra) => ({
  de_mi: false, tipo: 'chat', texto: null, ack: null, tiene_media: false, media_tipo: null, media_bytes: null, editado: false, eliminado: false, cita: null, ...extra,
});
const MESSAGES = [
  message({ id: 10, ts: '2026-12-30T13:42:00Z', texto: '¿Tienen stock?' }),
  message({ id: 11, ts: new Date().toISOString(), texto: 'Sí, hay.', de_mi: true, tipo: 'conversation', editable_hasta: new Date(Date.now() + 600000).toISOString() }),
];

beforeEach(() => {
  useChatDrafts.setState({ chats: {} }); // what is written stays with its chat, also between tests
  perms.share = false;
  chat = {
    chat_id: 1, telefono: '5491155550142', nombre: 'Martín', phone_id: 1, linea: 'Ventas general', estado: 'vinculado', volvio_a_escribir: false,
    ultimo_mensaje: '2026-12-30T13:42:00Z', sin_responder_desde: null, cust_id: 7, cliente: 'Demo SRL', vendedor: { sm_id: null, nombre: null, fuente: null },
    ultimo: { de_mi: false, tipo: 'chat', texto: '¿Tienen stock?', tiene_media: false, eliminado: false },
  };
  server = {
    replies: [
      { id: 1, shortcut: 'precio', body: 'Hola {nombre}, es con IVA.', variables: [], ...own },
      { id: 2, shortcut: 'presupuesto', body: 'Hola {nombre}, va el {número}. {mi_nombre}', variables: [], ...own },
      { id: 3, shortcut: 'local', body: 'Estamos en {direccion}', variables: [THEIR_ADDRESS], ...shared },
      { id: 4, shortcut: 'retiro', body: 'Retirás en {direccion}', variables: [{ ...THEIR_ADDRESS, id: 1, value: 'La mía', mine: true }], ...own },
    ],
    variables: [{ id: 1, name: 'direccion', value: 'La mía', ...own }],
    values: { nombre: null, variables: {} },
    myName: null,
  };
  api.get.mockReset().mockImplementation(async (url) => {
    const data = {
      '/whatsapp/chats': { items: [chat], total: 1, conteos: { todos: 1, mios: null, sin_responder: 0, por_vincular: 0, internos: 0 }, lineas: [{ phone_id: 1, linea: 'Ventas general' }] },
      '/whatsapp/chats/1': { chat, cliente: null, otros_chats: [], puede_responder: true },
      '/whatsapp/chats/1/mensajes': { items: MESSAGES, hay_mas: false },
      '/whatsapp/chats/1/history': { generic: false, sources: [] },
      '/whatsapp/quick-replies': server.replies,
      '/text-variables': { my_name: server.myName, variables: server.variables },
      '/text-variables/recipients': { users: [{ id: 8, name: 'Lucía' }], roles: [] },
      [VALUES]: server.values,
    }[url];
    if (data === undefined) throw new Error(url);
    return { data: structuredClone(data) };
  });
  api.put.mockReset().mockImplementation(async (url, { variable_id, value } = {}) => {
    if (url === VALUES) {
      if (variable_id === null) server.values.nombre = value;
      else server.values.variables[variable_id] = value;
    } else if (url === '/text-variables/my-name') server.myName = value;
    return { data: null };
  });
  api.post.mockReset().mockResolvedValue({ status: 202, data: null });
  api.delete.mockReset().mockResolvedValue({ data: null });
});

async function open() {
  const user = userEvent.setup();
  render(<WhatsappBandeja />, { wrapper: MemoryRouter });
  await user.click(await screen.findByRole('button', { name: /Martín/ }));
  await screen.findByRole('region', { name: 'Conversación' });
  const box = await screen.findByRole('textbox', { name: 'Responder' });
  await waitFor(() => expect(api.get).toHaveBeenCalledWith(VALUES));
  return { user, box };
}
const pick = async (user, box, shortcut) => {
  await user.clear(box);
  await user.type(box, `/${shortcut}`);
  await screen.findByRole('option', { name: new RegExp(`/${shortcut}`) });
  await user.keyboard('{Enter}');
};
const panel = () => screen.queryByRole('group', { name: 'Datos del mensaje' });
const field = (name) => within(panel()).getByRole('textbox', { name });
const change = async (user, name, value) => {
  await user.clear(field(name));
  await user.type(field(name), value);
  await user.tab();
};
const sent = () => api.post.mock.calls.filter(([url]) => url === '/whatsapp/chats/1/mensajes').map(([, body]) => body.texto);
const saves = () => api.put.mock.calls.filter(([url]) => !url.endsWith('/read'));

describe('quick replies', () => {
  it('"/" and Enter put it in the box, with its data, and nothing is sent until "Enviar"', async () => {
    const { user, box } = await open();
    await pick(user, box, 'precio');
    await waitFor(() => expect(box).toHaveValue('Hola Martín, es con IVA.'));
    expect(sent()).toEqual([]);
    expect(field('Nombre')).toHaveValue('Martín');
    expect(within(panel()).getByText('Del chat')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Enviar' }));
    expect(sent()).toEqual(['Hola Martín, es con IVA.']);
    await waitFor(() => expect(panel()).toBeNull());
  });

  it('a changed name stays for the chat and the next reply uses it, without touching what was written by hand', async () => {
    const { user, box } = await open();
    await pick(user, box, 'precio');
    await user.type(box, ' Saludos');
    await change(user, 'Nombre', 'Martina');
    expect(box).toHaveValue('Hola Martina, es con IVA. Saludos');
    expect(saves()).toEqual([[VALUES, { variable_id: null, value: 'Martina' }]]); // once, not on every key
    await pick(user, box, 'presupuesto');
    expect(box).toHaveValue('Hola Martina, va el {número}. Ana');
    expect(within(panel()).getByText('Cambiado a mano')).toBeInTheDocument();
    await user.click(within(panel()).getByRole('button', { name: 'Del chat: Martín' }));
    expect(box).toHaveValue('Hola Martín, va el {número}. Ana');
    await waitFor(() => expect(saves().at(-1)).toEqual([VALUES, { variable_id: null, value: null }]));
  });

  it('offers the customer’s name at a touch, and says when it could not be kept', async () => {
    const { user, box } = await open();
    await pick(user, box, 'precio');
    api.put.mockRejectedValueOnce(new Error('500'));
    await user.click(within(panel()).getByRole('button', { name: 'Del cliente: Demo SRL' }));
    expect(box).toHaveValue('Hola Demo SRL, es con IVA.');
    expect(await within(panel()).findByRole('alert')).toHaveTextContent('Vale solo para este mensaje');
  });

  it('my own name stays for me and goes back to the original', async () => {
    const { user, box } = await open();
    await pick(user, box, 'presupuesto');
    await change(user, 'Mi nombre', 'Anita');
    expect(saves()).toEqual([['/text-variables/my-name', { value: 'Anita' }]]);
    await user.click(await within(panel()).findByRole('button', { name: 'Volver al original' }));
    expect(box).toHaveValue('Hola Martín, va el {número}. Ana');
    expect(saves().at(-1)).toEqual(['/text-variables/my-name', { value: null }]);
  });

  it('asks before sending without what the reply lacks, which is only for this message', async () => {
    const { user, box } = await open();
    await pick(user, box, 'presupuesto');
    await user.click(screen.getByRole('button', { name: 'Enviar' }));
    expect(screen.getByText('Falta completar {número}.')).toBeInTheDocument();
    expect(sent()).toEqual([]);
    await user.click(screen.getByRole('button', { name: 'Enviar igual' }));
    expect(sent()).toEqual(['Hola Martín, va el {número}. Ana']);
    await waitFor(() => expect(box).toHaveValue(''));
    await pick(user, box, 'presupuesto');
    await change(user, 'Número', '1234');
    await user.click(screen.getByRole('button', { name: 'Enviar' }));
    expect(sent().at(-1)).toBe('Hola Martín, va el 1234. Ana');
    expect(saves()).toEqual([]);
  });

  it('after a failed send, a change in the panel is another message: a new attempt and no old error', async () => {
    const { user, box } = await open();
    await pick(user, box, 'precio');
    api.post.mockRejectedValue({ response: { status: 503, data: { detail: 'Sin conexión' } } });
    await user.click(screen.getByRole('button', { name: 'Enviar' }));
    expect(await screen.findByText(/No se envió/)).toBeInTheDocument();
    await change(user, 'Nombre', 'Martina');
    expect(screen.queryByText(/No se envió/)).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Enviar' }));
    expect(sent()).toEqual(['Hola Martín, es con IVA.', 'Hola Martina, es con IVA.']);
    const [first, second] = api.post.mock.calls.map(([, body]) => body.client_id);
    expect(second).not.toBe(first);
  });

  it('going back while the change is still being saved leaves the original', async () => {
    const { user, box } = await open();
    await pick(user, box, 'precio');
    const answer = api.put.getMockImplementation();
    let release;
    api.put.mockImplementationOnce(async (...call) => { await new Promise((r) => { release = r; }); return answer(...call); });
    await user.clear(field('Nombre'));
    await user.type(field('Nombre'), 'Martina');
    await user.click(within(panel()).getByRole('button', { name: 'Del chat: Martín' })); // leaving the field saves it
    expect(saves()).toHaveLength(1); // the second one waits its turn
    release();
    await waitFor(() => expect(saves().at(-1)).toEqual([VALUES, { variable_id: null, value: null }]));
    await waitFor(() => expect(server.values.nombre).toBeNull());
    await pick(user, box, 'precio');
    expect(box).toHaveValue('Hola Martín, es con IVA.');
  });

  it('"Enviar igual" is not asked again after the other seller’s question nor on "Reintentar"', async () => {
    chat = { ...chat, vendedor: { sm_id: 9, nombre: 'Otra Persona', fuente: 'gbp' } };
    const { user, box } = await open();
    await pick(user, box, 'presupuesto');
    api.post.mockRejectedValueOnce({ response: { status: 409, data: { codigo: 'cliente_de_otro_vendedor', vendedor: 'Otra Persona' } } });
    api.post.mockRejectedValueOnce({ response: { status: 503, data: { detail: 'Sin conexión' } } });
    await user.click(screen.getByRole('button', { name: 'Enviar' }));
    await user.click(screen.getByRole('button', { name: 'Enviar igual' }));
    await user.click(await screen.findByRole('button', { name: 'Escribir igual' }));
    await user.click(await screen.findByRole('button', { name: 'Reintentar' }));
    expect(screen.queryByText(/Falta completar/)).toBeNull();
    expect(sent()).toHaveLength(3);
    await waitFor(() => expect(box).toHaveValue(''));
    await pick(user, box, 'presupuesto');
    await user.click(screen.getByRole('button', { name: 'Enviar' }));
    expect(screen.getByText('Falta completar {número}.')).toBeInTheDocument(); // another message asks again
  });

  it('a shortcut nobody has is not sent with Enter, and says how to close the list', async () => {
    const { user, box } = await open();
    await user.type(box, '/nada{Enter}');
    expect(sent()).toEqual([]);
    expect(screen.getByText('Ninguna respuesta con «nada»')).toBeInTheDocument();
    expect(screen.getByText('Esc para cerrar')).toBeInTheDocument();
    await user.keyboard('{Escape}{Enter}');
    expect(sent()).toEqual(['/nada']);
  });

  it('when they could not be read it says so, and they can be read again', async () => {
    const answer = api.get.getMockImplementation();
    api.get.mockImplementation((url) => (url === '/whatsapp/quick-replies' ? Promise.reject(new Error('red')) : answer(url)));
    const { user, box } = await open();
    await user.type(box, '/');
    expect(await screen.findByText(/No se pudieron leer tus respuestas/)).toBeInTheDocument();
    expect(screen.queryByText(/Todavía no tenés/)).toBeNull();
    api.get.mockImplementation(answer);
    await user.click(screen.getByRole('button', { name: 'Reintentar' }));
    expect(await screen.findByRole('option', { name: /precio/ })).toBeInTheDocument();
  });

  it('an old read doesn’t undo on screen what was just changed', async () => {
    const { user, box } = await open();
    await pick(user, box, 'precio');
    const answer = api.get.getMockImplementation();
    let release;
    api.get.mockImplementation(async (url) => {
      const old = await answer(url);
      if (url === VALUES) await new Promise((r) => { release = r; });
      return old;
    });
    await user.type(box, ' {{'); // opening the list reads again
    await waitFor(() => expect(release).toBeTypeOf('function'));
    await user.keyboard('{Escape}{Backspace}');
    await change(user, 'Nombre', 'Martina');
    await waitFor(() => expect(server.values.nombre).toBe('Martina'));
    await user.click(screen.getByRole('button', { name: 'Enviar' }));
    await waitFor(() => expect(box).toHaveValue('')); // the next message has only what was kept
    api.get.mockImplementation(() => new Promise(() => {}));
    await act(async () => release());
    await pick(user, box, 'precio');
    expect(box).toHaveValue('Hola Martina, es con IVA.');
  });

  it('the box names the option the arrows are on', async () => {
    const { user, box } = await open();
    await user.type(box, '/');
    await screen.findAllByRole('option');
    await user.keyboard('{ArrowDown}');
    expect(document.getElementById(box.getAttribute('aria-activedescendant'))).toHaveAttribute('aria-selected', 'true');
    await user.keyboard('{Escape}{Backspace}{{');
    expect(document.getElementById(box.getAttribute('aria-activedescendant'))).toHaveTextContent('{nombre}');
    expect(box).toHaveAttribute('aria-controls', screen.getByRole('listbox').id);
  });

  it('a shared reply uses its author’s variable, and mine uses mine', async () => {
    const { user, box } = await open();
    await pick(user, box, 'local');
    expect(box).toHaveValue('Estamos en La de Lucía');
    await pick(user, box, 'retiro');
    expect(box).toHaveValue('Retirás en La mía');
  });

  it('nothing opens with a date or a link', async () => {
    const { user, box } = await open();
    await user.type(box, 'El 10/12 en https://ejemplo.com/');
    expect(screen.queryByRole('listbox')).toBeNull();
  });
});

describe('variables without a reply', () => {
  it('"{" offers them with their value; Enter puts the value and does not send', async () => {
    const { user, box } = await open();
    await user.type(box, 'Hola {{');
    expect(within(await screen.findByRole('listbox', { name: 'Variables' })).getAllByRole('option')).toHaveLength(4);
    await user.keyboard('dire');
    expect(screen.getAllByRole('option')).toHaveLength(1);
    expect(screen.getByRole('option')).toHaveTextContent('La mía');
    await user.keyboard('{Enter}');
    await waitFor(() => expect(box).toHaveValue('Hola La mía'));
    expect(sent()).toEqual([]);
    expect(field('Direccion')).toHaveValue('La mía');
  });

  it('Escape closes the list, and the braces of any other text go as they are', async () => {
    const { user, box } = await open();
    await user.type(box, 'a {{');
    await screen.findByRole('listbox');
    await user.keyboard('{Escape}n');
    expect(screen.queryByRole('listbox')).toBeNull();
    await user.keyboard('ada}');
    await user.keyboard('{Enter}');
    expect(sent()).toEqual(['a {nada}']);
  });

  it('typed whole or pasted, it is replaced in sight before sending', async () => {
    const { user, box } = await open();
    await user.type(box, 'Hola {{nombre}!');
    expect(box).toHaveValue('Hola Martín!');
    await user.paste(' De {MI_NOMBRE} {"x": 1}');
    expect(box).toHaveValue('Hola Martín! De Ana {"x": 1}');
    expect(panel()).not.toBeNull();
  });

  it('one without a value never goes with its braces', async () => {
    chat = { ...chat, nombre: null, cliente: null, telefono: 'Martín' };
    const { user, box } = await open();
    await user.type(box, 'Hola {{nombre}');
    await user.click(screen.getByRole('button', { name: 'Enviar' }));
    expect(screen.getByText('Falta completar {nombre}.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Enviar igual' })).toBeNull();
    await change(user, 'Nombre', 'Lu');
    await user.click(screen.getByRole('button', { name: 'Enviar' }));
    expect(sent()).toEqual(['Hola Lu']);
  });

  it('they work when editing a sent message too', async () => {
    const { user } = await open();
    await user.click(screen.getByRole('button', { name: 'Editar este mensaje' }));
    const box = screen.getByRole('textbox', { name: 'Editar mensaje' });
    await waitFor(() => expect(api.get.mock.calls.filter(([url]) => url === VALUES).length).toBeGreaterThan(1));
    await user.type(box, ' Es en {{dir');
    await user.keyboard('{Enter}');
    await waitFor(() => expect(box).toHaveValue('Sí, hay. Es en La mía'));
    expect(saves()).toEqual([]);
  });
});

describe('the window of replies and variables', () => {
  const manage = async (user, box) => {
    await user.type(box, '/');
    await user.click(screen.getByRole('button', { name: 'Mis respuestas' }));
  };

  it('pastes many, and replaces a repeated one only when marked', async () => {
    const { user, box } = await open();
    await manage(user, box);
    await user.click(screen.getByRole('button', { name: 'Pegar varias' }));
    await user.click(screen.getByLabelText('Pegá tus respuestas'));
    await user.paste('/Precio\nNuevo texto\n/envio\nVa mañana\n/vacia');
    expect(screen.getByText('Le falta el texto: no se guarda')).toBeInTheDocument();
    await user.click(screen.getByRole('checkbox', { name: /Reemplazarla/ }));
    await user.click(screen.getByRole('button', { name: 'Guardar 2 respuestas' }));
    expect(api.post).toHaveBeenCalledWith('/whatsapp/quick-replies/many', [
      { shortcut: 'Precio', body: 'Nuevo texto', replace: true },
      { shortcut: 'envio', body: 'Va mañana', replace: false },
    ]);
  });

  it('a new variable: the reserved names are refused at once, and the server’s reason is shown', async () => {
    const { user, box } = await open();
    await manage(user, box);
    await user.click(screen.getByRole('tab', { name: 'Variables' }));
    await user.click(screen.getByRole('button', { name: 'Nueva variable' }));
    const name = screen.getByLabelText('Nombre de la variable');
    await user.type(name, 'Nombre');
    await user.type(screen.getByLabelText('Qué pone'), 'Texto');
    expect(screen.getByText(/ya existe y se completa sola/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Guardar variable' })).toBeDisabled();
    await user.clear(name);
    await user.type(name, 'Dirección');
    api.post.mockRejectedValueOnce({ response: { status: 409, data: { detail: 'Ya tenés una variable {Dirección}' } } });
    await user.click(screen.getByRole('button', { name: 'Guardar variable' }));
    expect(await screen.findByText('Ya tenés una variable {Dirección}')).toBeInTheDocument();
    expect(screen.queryByText('Compartir con')).toBeNull();
  });

  it('says which replies use a variable before deleting it', async () => {
    const { user, box } = await open();
    await manage(user, box);
    await user.click(screen.getByRole('tab', { name: 'Variables' }));
    await user.click(screen.getByRole('button', { name: 'Borrar {direccion}' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Está en /retiro. Si la borrás, ahí te va a pedir el dato.');
    await user.click(screen.getByRole('button', { name: 'Sí, borrar' }));
    expect(api.delete).toHaveBeenCalledWith('/text-variables/1');
  });

  it('who can share is told that they will be asked about their variable', async () => {
    perms.share = true;
    const { user, box } = await open();
    await manage(user, box);
    await user.click(screen.getByRole('button', { name: 'Editar retiro' }));
    expect(screen.queryByText(/Al guardar te preguntamos/)).toBeNull();
    await user.click(await screen.findByRole('checkbox', { name: 'Lucía' }));
    expect(screen.getByText(/Al guardar te preguntamos si compartís lo que pone \{direccion\}/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Guardar' }));
    expect(saves()).toEqual([['/whatsapp/quick-replies/4', { shortcut: 'retiro', body: 'Retirás en {direccion}', user_ids: [8], role_ids: [] }]]);
  });

  it('Enter in a new variable or in the search of people doesn’t save the reply', async () => {
    perms.share = true;
    const { user, box } = await open();
    await manage(user, box);
    await user.click(screen.getByRole('button', { name: 'Editar retiro' }));
    await user.type(await screen.findByLabelText('Buscar usuario o rol'), 'Lu{Enter}');
    await user.click(screen.getByRole('button', { name: 'Crear una variable' }));
    await user.type(screen.getByLabelText('Nombre de la variable'), 'horario{Enter}');
    expect(saves()).toEqual([]);
    expect(screen.getByLabelText('Nombre de la variable')).toHaveValue('horario');
  });

  it('saving twice in a row sends one', async () => {
    const { user, box } = await open();
    await manage(user, box);
    await user.click(screen.getByRole('button', { name: 'Editar precio' }));
    api.put.mockImplementation(() => new Promise(() => {}));
    await user.dblClick(screen.getByRole('button', { name: 'Guardar' }));
    expect(saves()).toHaveLength(1);
    expect(screen.getByRole('button', { name: 'Guardar' })).toBeDisabled();
  });

  it('deleting a variable twice in a row sends one', async () => {
    const { user, box } = await open();
    await manage(user, box);
    await user.click(screen.getByRole('tab', { name: 'Variables' }));
    await user.click(screen.getByRole('button', { name: 'Borrar {direccion}' }));
    api.delete.mockImplementation(() => new Promise(() => {}));
    await user.dblClick(screen.getByRole('button', { name: 'Sí, borrar' }));
    expect(api.delete).toHaveBeenCalledTimes(1);
  });

  it('says when the people to share with could not be read', async () => {
    perms.share = true;
    const answer = api.get.getMockImplementation();
    api.get.mockImplementation((url) => (url === '/text-variables/recipients' ? Promise.reject(new Error('red')) : answer(url)));
    const { user, box } = await open();
    await manage(user, box);
    expect(await screen.findByText(/No se pudo leer con quién se puede compartir/)).toBeInTheDocument();
  });

  it('what is written while a new variable is being saved stays', async () => {
    const { user, box } = await open();
    await manage(user, box);
    await user.click(screen.getAllByRole('button', { name: 'Nueva' }).at(-1));
    await user.click(screen.getByRole('button', { name: 'Crear una variable' }));
    await user.type(screen.getByLabelText('Nombre de la variable'), 'horario');
    await user.type(screen.getByLabelText('Qué pone'), 'De 9 a 18');
    let answer;
    api.post.mockImplementationOnce(() => new Promise((r) => { answer = r; }));
    await user.click(screen.getByRole('button', { name: 'Guardar variable' }));
    await user.type(screen.getByLabelText('Mensaje'), 'Abrimos ');
    await act(async () => answer({ data: { id: 3, name: 'horario', value: 'De 9 a 18', ...own } }));
    expect(screen.getByLabelText('Mensaje')).toHaveValue('Abrimos {horario}');
  });

  it('a variable that is saved after leaving the reply is offered all the same', async () => {
    let release;
    api.post.mockImplementation(() => new Promise((resolve) => {
      release = () => { server.variables.push({ id: 7, name: 'horario', value: 'De 9 a 18', ...own }); resolve({ data: { id: 7, name: 'horario', value: 'De 9 a 18', ...own } }); };
    }));
    const { user, box } = await open();
    await user.type(box, '/');
    await user.click(await screen.findByRole('button', { name: 'Nueva' }));
    await user.click(screen.getByRole('button', { name: 'Crear una variable' }));
    await user.type(screen.getByLabelText('Nombre de la variable'), 'horario');
    await user.type(screen.getByLabelText('Qué pone'), 'De 9 a 18');
    await user.click(screen.getByRole('button', { name: 'Guardar variable' }));
    await user.click(screen.getAllByRole('button', { name: 'Cancelar' }).at(-1));
    await act(async () => release());
    await user.click(screen.getByRole('tab', { name: 'Variables' }));
    expect(await screen.findByText('{horario}')).toBeInTheDocument();
  });

  it('says when the variables could not be read, and reads them again', async () => {
    const answer = api.get.getMockImplementation();
    api.get.mockImplementation((url) => (url === '/text-variables' ? Promise.reject(new Error('red')) : answer(url)));
    const { user, box } = await open();
    await manage(user, box);
    await user.click(screen.getByRole('tab', { name: 'Variables' }));
    expect(await screen.findByText(/No se pudieron leer tus variables/)).toBeInTheDocument();
    expect(screen.queryByText('Todavía no creaste ninguna.')).toBeNull();
    api.get.mockImplementation(answer);
    await user.click(screen.getByRole('button', { name: 'Reintentar' }));
    expect(await screen.findByText('{direccion}')).toBeInTheDocument();
  });

  it('a reply that could not be deleted says so', async () => {
    const { user, box } = await open();
    await manage(user, box);
    api.delete.mockRejectedValueOnce(new Error('red'));
    await user.click(screen.getByRole('button', { name: 'Borrar retiro' }));
    await user.click(screen.getByRole('button', { name: 'Sí, borrar' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo borrar. Probá de nuevo.');
  });

  describe('a private variable of mine in a reply I share', () => {
    const CLAVE = { id: 6, name: 'clave', shared: null, user_ids: [8], role_ids: [], to: ['Lucía'] };
    const ANSWER = '/whatsapp/quick-replies/1/variables/6';
    beforeEach(() => {
      server.replies[0] = { ...server.replies[0], user_ids: [8], own_variables: [CLAVE] };
      const put = api.put.getMockImplementation();
      api.put.mockImplementation(async (url, body) => {
        if (url !== ANSWER) return put(url, body);
        server.replies[0].own_variables = [{ ...CLAVE, shared: body.share }];
        return { data: null };
      });
    });
    const manage = async (user, box) => {
      await user.type(box, '/');
      await user.click(await screen.findByRole('button', { name: '1 dato tuyo por confirmar' }));
      return screen.findByRole('group', { name: '¿Compartir {clave}?' });
    };

    it('asks me, says who gets it, and the answer can be changed later', async () => {
      const { user, box } = await open();
      const question = await manage(user, box);
      expect(question).toHaveTextContent('/precio es para Lucía');
      await user.click(within(question).getByRole('button', { name: 'Sí, compartir' }));
      expect(api.put).toHaveBeenCalledWith(ANSWER, { share: true, user_ids: [8], role_ids: [] });
      await waitFor(() => expect(screen.queryByRole('group', { name: '¿Compartir {clave}?' })).toBeNull());
      await user.click(await screen.findByRole('button', { name: 'Dejar de compartir {clave} en /precio' }));
      expect(api.put).toHaveBeenLastCalledWith(ANSWER, { share: false, user_ids: [8], role_ids: [] });
      expect(await screen.findByRole('button', { name: 'Compartir {clave} en /precio' })).toBeInTheDocument();
    });

    it('no is an answer too', async () => {
      const { user, box } = await open();
      await user.click(within(await manage(user, box)).getByRole('button', { name: 'No' }));
      expect(api.put).toHaveBeenCalledWith(ANSWER, { share: false, user_ids: [8], role_ids: [] });
      await waitFor(() => expect(screen.queryByRole('group', { name: '¿Compartir {clave}?' })).toBeNull());
    });

    it('when others receive it now, it says so and asks again', async () => {
      const { user, box } = await open();
      const question = await manage(user, box);
      server.replies[0].own_variables = [{ ...CLAVE, user_ids: [8, 9], to: ['Lucía', 'Nora'] }];
      api.put.mockRejectedValueOnce({ response: { status: 409, data: { detail: 'Cambió quiénes reciben la respuesta: recargá y contestá de nuevo' } } });
      await user.click(within(question).getByRole('button', { name: 'Sí, compartir' }));
      expect(await screen.findByRole('alert')).toHaveTextContent('Cambió quiénes reciben la respuesta');
      expect(await screen.findByText(/Lucía, Nora/)).toBeInTheDocument();
    });

    it('asks after making the variable, in the tab where it is made', async () => {
      server.replies[0].own_variables = [];
      api.post.mockImplementation(async () => {
        server.replies[0].own_variables = [CLAVE];
        return { data: { id: 6, name: 'clave', value: 'x', ...own } };
      });
      const { user, box } = await open();
      await user.type(box, '/');
      await user.click(await screen.findByRole('button', { name: 'Mis respuestas' }));
      await user.click(screen.getByRole('tab', { name: 'Variables' }));
      await user.click(screen.getByRole('button', { name: 'Nueva variable' }));
      await user.type(screen.getByLabelText('Nombre de la variable'), 'clave');
      await user.type(screen.getByLabelText('Qué pone'), 'x');
      await user.click(screen.getByRole('button', { name: 'Guardar variable' }));
      expect(await screen.findByRole('group', { name: '¿Compartir {clave}?' })).toBeInTheDocument();
    });
  });

  describe('what could not be read', () => {
    /** `url` answers when `release` is called. */
    const hold = (url) => {
      const get = api.get.getMockImplementation();
      let release;
      const wait = new Promise((resolve) => { release = resolve; });
      api.get.mockImplementation(async (asked, ...more) => {
        if (asked === url) await wait;
        return get(asked, ...more);
      });
      return release;
    };
    const fail = (url) => {
      const get = api.get.getMockImplementation();
      let broken = true;
      api.get.mockImplementation(async (asked, ...more) => {
        if (asked === url && broken) throw new Error('500');
        return get(asked, ...more);
      });
      return () => { broken = false; };
    };

    it('without my variables {direccion} is not sent with its braces: it says so by the box, and reads them again', async () => {
      const repair = fail('/text-variables');
      const { user, box } = await open();
      await user.type(box, 'Estamos en {{direccion}');
      const notice = await screen.findByRole('alert');
      expect(notice).toHaveTextContent('No se pudieron leer tus variables');
      await user.keyboard('{Enter}');
      expect(sent()).toEqual([]);
      repair();
      await user.click(within(notice).getByRole('button', { name: 'Reintentar' }));
      await waitFor(() => expect(box).toHaveValue('Estamos en La mía'));
      expect(screen.queryByRole('alert')).toBeNull();
      await user.type(box, '{Enter}');
      expect(sent()).toEqual(['Estamos en La mía']);
    });

    it('any other braces can go as they are, asked once', async () => {
      fail('/text-variables');
      const { user, box } = await open();
      await user.type(box, 'Código {{ABC}{Enter}');
      expect(sent()).toEqual([]);
      await user.click(await screen.findByRole('button', { name: 'Enviar igual' }));
      expect(sent()).toEqual(['Código {ABC}']);
    });

    it('a text without braces goes at once, whatever could not be read', async () => {
      fail('/text-variables');
      fail(VALUES);
      const { user, box } = await open();
      await user.type(box, 'Hola{Enter}');
      expect(sent()).toEqual(['Hola']);
      expect(screen.queryByRole('alert')).toBeNull();
    });

    it('the name corrected in this chat that arrives late takes its place, not what was written by hand', async () => {
      server.values.nombre = 'Martina';
      const release = hold(VALUES);
      const { user, box } = await open();
      await pick(user, box, 'precio');
      await user.type(box, ' Saludos{Enter}');
      expect(sent()).toEqual([]);
      expect(await screen.findByRole('alert')).toHaveTextContent('Todavía se está leyendo');
      await act(async () => release());
      await waitFor(() => expect(box).toHaveValue('Hola Martina, es con IVA. Saludos'));
      expect(within(panel()).getByText('Cambiado a mano')).toBeInTheDocument();
      expect(screen.queryByRole('alert')).toBeNull();
    });

    it('one saved while the first answer was on its way is not lost with it, nor are the others it brings', async () => {
      server.values.variables = { 1: 'La de este chat' };
      server.myName = 'Fer';
      const get = api.get.getMockImplementation();
      const waiting = [];
      api.get.mockImplementation(async (asked, ...more) => {
        const answer = await get(asked, ...more); // as it was when asked
        if (asked === VALUES || asked === '/text-variables') await new Promise((resolve) => waiting.push(resolve));
        return answer;
      });
      const { user, box } = await open();
      await pick(user, box, 'precio');
      await change(user, 'Nombre', 'Tino');
      await waitFor(() => expect(saves()).toHaveLength(1));
      await act(async () => waiting.forEach((resolve) => resolve()));
      await user.type(box, '{Enter}');
      await waitFor(() => expect(box).toHaveValue(''));
      await user.type(box, 'Hola {{nombre}, {{direccion}. {{mi_nombre}');
      expect(box).toHaveValue('Hola Tino, La de este chat. Fer');
    });

    it('one saved and taken back before the first answer is taken back in the server too', async () => {
      const release = hold(VALUES);
      const { user, box } = await open();
      await pick(user, box, 'precio');
      await change(user, 'Nombre', 'Tino');
      await waitFor(() => expect(server.values.nombre).toBe('Tino'));
      await user.click(within(panel()).getByRole('button', { name: /Martín|Volver al original/ }));
      await waitFor(() => expect(server.values.nombre).toBeNull());
      await act(async () => release());
      expect(box).toHaveValue('Hola Martín, es con IVA.');
    });

    it('an answer that arrives after a newer one changes nothing', async () => {
      const get = api.get.getMockImplementation();
      const waiting = [];
      api.get.mockImplementation(async (asked, ...more) => {
        const answer = await get(asked, ...more); // as it was when asked
        if (asked === VALUES && waiting.length === 0) await new Promise((resolve) => waiting.push(resolve));
        return answer;
      });
      const { user, box } = await open();
      await pick(user, box, 'precio');
      await change(user, 'Nombre', 'Tino');
      await waitFor(() => expect(server.values.nombre).toBe('Tino'));
      await user.type(box, ' {{'); // the list reads them again
      await screen.findByRole('listbox', { name: 'Variables' });
      await act(async () => waiting[0]());
      fail(VALUES); // and nothing newer comes to fix it
      await user.type(box, '{Escape}{Enter}');
      await waitFor(() => expect(box).toHaveValue(''));
      await user.type(box, 'Hola {{nombre}');
      expect(box).toHaveValue('Hola Tino');
    });

    it('one changed before the late answer stays', async () => {
      server.values.nombre = 'Martina';
      const release = hold(VALUES);
      const { user, box } = await open();
      await pick(user, box, 'precio');
      await change(user, 'Nombre', 'Tino');
      await act(async () => release());
      expect(box).toHaveValue('Hola Tino, es con IVA.');
      await user.click(screen.getByRole('button', { name: 'Enviar' }));
      expect(sent()).toEqual(['Hola Tino, es con IVA.']);
    });

    it('when the corrected name could not be read it says so, and it goes only if I say so', async () => {
      fail(VALUES);
      const { user, box } = await open();
      await pick(user, box, 'precio');
      expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo leer si alguien corrigió {nombre} en este chat');
      await user.click(screen.getByRole('button', { name: 'Enviar' }));
      expect(sent()).toEqual([]);
      await user.click(screen.getByRole('button', { name: 'Enviar igual' }));
      expect(sent()).toEqual(['Hola Martín, es con IVA.']);
    });

    it('editing a sent message asks too', async () => {
      fail('/text-variables');
      const { user } = await open();
      await user.click(screen.getByRole('button', { name: 'Editar este mensaje' }));
      const edit = screen.getByRole('textbox', { name: 'Editar mensaje' });
      await user.type(edit, ' En {{direccion}{Enter}');
      expect(api.put).not.toHaveBeenCalledWith('/whatsapp/mensajes/11', expect.anything());
      await user.click(await screen.findByRole('button', { name: 'Guardar igual' }));
      expect(api.put).toHaveBeenCalledWith('/whatsapp/mensajes/11', { texto: 'Sí, hay. En {direccion}' });
    });
  });
});
