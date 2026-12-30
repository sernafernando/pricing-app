/**
 * WhatsApp folders and flags in the inbox list (owner 09/12 L6-L7: "un sistema de carpetas, o sea, como las distintas
 * bandejas de un mail" / "las etiquetas las usamos para filtros y ahí también se vería sin la vista de carpeta"):
 * my folders beside the list like a mailbox (a select below the desktop width), the flags as filters with or without
 * a folder, and each chat's flags on its row, which filter by that flag too. API mocked per
 * handoffs/whatsapp-carpetas-plan.md §Frontend contract. Invented names and numbers.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import api from '../services/api';
import WhatsappBandeja from './WhatsappBandeja';

vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));
vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));
vi.mock('../hooks/useDebounce', () => ({ useDebounce: (v) => v }));
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => false }) }));
vi.mock('../store/authStore', () => ({ useAuthStore: Object.assign((elegir) => elegir({ user: { id: 7 } }), { subscribe: () => () => {} }) }));

const URGENTE = { id: 1, nombre: 'Urgente', color: 'rojo', global: true };
const COTIZAR = { id: 2, nombre: 'Para cotizar', color: 'amarillo', global: true };
const MAYORISTA = { id: 9, nombre: 'Mayorista', color: 'verde', global: false };
const CARPETAS = [
  { id: 20, nombre: 'Licitaciones', orden: 2 },
  { id: 10, nombre: 'Clientes grandes', orden: 1 },
];
const chat = (chat_id, extra) => ({
  chat_id,
  telefono: `54911555500${chat_id}0`,
  nombre: `Contacto ${chat_id}`,
  phone_id: 1,
  linea: 'Ventas general',
  estado: 'pendiente',
  volvio_a_escribir: false,
  ultimo_mensaje: '2026-12-09T13:42:00Z',
  sin_responder_desde: null,
  ultimo: { de_mi: false, tipo: 'chat', texto: 'Hola', tiene_media: false, eliminado: false },
  cust_id: null,
  cliente: null,
  vendedor: { sm_id: null, nombre: null, fuente: null },
  carpeta_id: null,
  etiquetas: [],
  ...extra,
});
const LISTA = {
  items: [chat(1, { carpeta_id: 10, etiquetas: [URGENTE, MAYORISTA] }), chat(2)],
  total: 2,
  conteos: { todos: 2, mios: null, sin_responder: 1, por_vincular: 2, internos: 0 },
  lineas: [{ phone_id: 1, linea: 'Ventas general' }],
  carpetas: [
    { carpeta_id: null, total: 14, sin_responder: 3 },
    { carpeta_id: 10, total: 5, sin_responder: 1 },
    { carpeta_id: 20, total: 0, sin_responder: 0 },
  ],
};

let escritorio = true;
let organizacion = true;

function respuestasOriginal(url) {
  if (url === '/whatsapp/chats') return Promise.resolve({ data: LISTA });
  if (url === '/whatsapp/carpetas') {
    return organizacion ? Promise.resolve({ data: CARPETAS }) : Promise.reject({ response: { status: 404 } });
  }
  if (url === '/whatsapp/etiquetas') return Promise.resolve({ data: [MAYORISTA, COTIZAR, URGENTE] });
  if (url === '/ml-publications/layouts/whatsapp') return Promise.resolve({ data: { columns: null } });
  return Promise.reject(new Error(url));
}

function respuestas() {
  api.get.mockImplementation(respuestasOriginal);
}

const pedidosLista = () => api.get.mock.calls.filter(([url]) => url === '/whatsapp/chats').map(([, c]) => c.params);
const ultimoPedido = () => pedidosLista().at(-1);

beforeEach(() => {
  localStorage.clear();
  escritorio = true;
  organizacion = true;
  window.matchMedia = vi.fn().mockImplementation((query) => ({
    matches: query.includes('min-width: 1181px') ? escritorio : false,
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  api.get.mockReset();
  api.put.mockReset();
  api.put.mockResolvedValue({ data: {} });
  respuestas();
});

describe('WhatsApp folders rail', () => {
  it('lists every chat, the inbox and my folders in my order, with their counts and the ones waiting an answer', async () => {
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    const riel = await screen.findByRole('navigation', { name: 'Carpetas' });
    const entradas = within(riel).getAllByRole('button', { name: /Todos los chats|Bandeja de entrada|Clientes grandes|Licitaciones/ });
    expect(entradas.map((b) => b.textContent)).toEqual([
      'Todos los chats',
      expect.stringMatching(/^Bandeja de entrada14.*3/),
      expect.stringMatching(/^Clientes grandes5.*1/),
      'Licitaciones0',
    ]);
    expect(within(riel).getByRole('button', { name: /Todos los chats/ })).toHaveAttribute('aria-current', 'true');
    expect(within(riel).getByTitle('3 sin responder')).toBeInTheDocument();
    // Today's view stays as it was: no folder asked for.
    expect(pedidosLista()[0]).not.toHaveProperty('carpeta');
  });

  it('asks the list for the inbox or one folder, and back to every chat', async () => {
    const user = userEvent.setup();
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    const riel = await screen.findByRole('navigation', { name: 'Carpetas' });

    await user.click(within(riel).getByRole('button', { name: /Bandeja de entrada/ }));
    await waitFor(() => expect(ultimoPedido()).toMatchObject({ carpeta: 'bandeja', offset: 0 }));
    expect(within(riel).getByRole('button', { name: /Bandeja de entrada/ })).toHaveAttribute('aria-current', 'true');

    await user.click(within(riel).getByRole('button', { name: /Clientes grandes/ }));
    await waitFor(() => expect(ultimoPedido()).toMatchObject({ carpeta: 10 }));

    await user.click(within(riel).getByRole('button', { name: /Todos los chats/ }));
    await waitFor(() => expect(ultimoPedido()).not.toHaveProperty('carpeta'));
  });

  it('keeps the folder when loading more chats', async () => {
    api.get.mockImplementation((url, config) => {
      if (url === '/whatsapp/chats') return Promise.resolve({ data: { ...LISTA, total: 3 } });
      if (url === '/whatsapp/carpetas') return Promise.resolve({ data: CARPETAS });
      if (url === '/whatsapp/etiquetas') return Promise.resolve({ data: [URGENTE] });
      return Promise.reject(new Error(url ?? config));
    });
    const user = userEvent.setup();
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    const riel = await screen.findByRole('navigation', { name: 'Carpetas' });
    await user.click(within(riel).getByRole('button', { name: /Licitaciones/ }));
    await user.click(await screen.findByRole('button', { name: /Ver más/ }));
    await waitFor(() => expect(ultimoPedido()).toMatchObject({ carpeta: 20, offset: 2 }));
  });

  it('is a folder select below the desktop width', async () => {
    escritorio = false;
    const user = userEvent.setup();
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    const select = await screen.findByRole('combobox', { name: 'Carpeta' });
    expect(screen.queryByRole('navigation', { name: 'Carpetas' })).not.toBeInTheDocument();
    expect(within(select).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Todos los chats',
      'Bandeja de entrada (14)',
      'Clientes grandes (5)',
      'Licitaciones (0)',
    ]);
    await user.selectOptions(select, 'Clientes grandes (5)');
    await waitFor(() => expect(ultimoPedido()).toMatchObject({ carpeta: 10 }));
  });

  it('leaves the inbox as it was when folders cannot be read', async () => {
    organizacion = false;
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    await screen.findByRole('button', { name: /Contacto 2/ });
    expect(screen.queryByRole('navigation', { name: 'Carpetas' })).not.toBeInTheDocument();
    expect(screen.queryByRole('group', { name: 'Etiquetas' })).not.toBeInTheDocument();
  });
});

describe('WhatsApp flags as filters', () => {
  it('shows the flags, global first, and filters by one with or without a folder', async () => {
    const user = userEvent.setup();
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    const grupo = await screen.findByRole('group', { name: 'Etiquetas' });
    expect(within(grupo).getAllByRole('button').map((b) => b.textContent)).toEqual(['Para cotizar', 'Urgente', 'Mayorista']);

    await user.click(within(grupo).getByRole('button', { name: 'Urgente' }));
    await waitFor(() => expect(ultimoPedido()).toMatchObject({ etiqueta: 1 }));
    expect(ultimoPedido()).not.toHaveProperty('carpeta');
    expect(within(grupo).getByRole('button', { name: 'Urgente' })).toHaveAttribute('aria-pressed', 'true');

    await user.click(within(screen.getByRole('navigation', { name: 'Carpetas' })).getByRole('button', { name: /Clientes grandes/ }));
    await waitFor(() => expect(ultimoPedido()).toMatchObject({ carpeta: 10, etiqueta: 1 }));

    await user.click(within(grupo).getByRole('button', { name: 'Urgente' }));
    await waitFor(() => expect(ultimoPedido()).not.toHaveProperty('etiqueta'));
  });

  it("shows each chat's flags on its row; clicking one filters by it", async () => {
    const user = userEvent.setup();
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    const lista = await screen.findByRole('region', { name: 'Chats' });
    const enFila = await within(lista).findByRole('group', { name: 'Etiquetas de Contacto 1' });
    expect(within(enFila).getAllByRole('button').map((b) => b.textContent)).toEqual(['Urgente', 'Mayorista']);

    await user.click(within(enFila).getByRole('button', { name: 'Mayorista' }));
    await waitFor(() => expect(ultimoPedido()).toMatchObject({ etiqueta: 9 }));
    // Filtering never opens the chat.
    expect(screen.getByText('Elegí un chat para ver la conversación')).toBeInTheDocument();
  });
});

describe('WhatsApp folder and flags of the open chat', () => {
  beforeEach(() => {
    api.get.mockImplementation((url) => {
      if (url === '/whatsapp/chats') return Promise.resolve({ data: LISTA });
      if (url === '/whatsapp/carpetas') return Promise.resolve({ data: CARPETAS });
      if (url === '/whatsapp/etiquetas') return Promise.resolve({ data: [URGENTE, MAYORISTA] });
      if (url === '/whatsapp/chats/1') return Promise.resolve({ data: { chat: LISTA.items[0], cliente: null, otros_chats: [] } });
      if (url === '/whatsapp/chats/1/mensajes') return Promise.resolve({ data: { items: [], hay_mas: false } });
      if (url === '/whatsapp/chats/1/organizacion') return Promise.resolve({ data: { carpeta_id: 10, etiquetas: [URGENTE, MAYORISTA] } });
      return Promise.reject(new Error(url));
    });
    api.put.mockImplementation((url, body) =>
      Promise.resolve({ data: url.endsWith('/carpeta') ? { carpeta_id: body.carpeta_id, etiquetas: [URGENTE, MAYORISTA] } : {} }),
    );
  });

  it('shows them under the conversation header; moving the chat refreshes the list and its counts', async () => {
    const user = userEvent.setup();
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    await user.click(await screen.findByRole('button', { name: /Contacto 1/ }));
    const conversacion = screen.getByRole('region', { name: 'Conversación' });
    const grupo = await within(conversacion).findByRole('group', { name: 'Carpeta y etiquetas del chat' });
    expect(within(grupo).getByRole('button', { name: 'Mover a… (ahora en Clientes grandes)' })).toBeInTheDocument();
    const antes = pedidosLista().length;

    await user.click(within(grupo).getByRole('button', { name: /Mover a…/ }));
    await user.click(within(grupo).getByRole('menuitemradio', { name: 'Licitaciones' }));

    expect(api.put).toHaveBeenCalledWith('/whatsapp/chats/1/carpeta', { carpeta_id: 20 });
    await waitFor(() => expect(pedidosLista().length).toBeGreaterThan(antes));
  });

  it("filters the list by a flag from the open chat's chip", async () => {
    const user = userEvent.setup();
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    await user.click(await screen.findByRole('button', { name: /Contacto 1/ }));
    const grupo = await screen.findByRole('group', { name: 'Carpeta y etiquetas del chat' });
    await user.click(within(grupo).getByRole('button', { name: 'Mayorista' }));
    await waitFor(() => expect(ultimoPedido()).toMatchObject({ etiqueta: 9 }));
  });

  it('opens the manager from the rail', async () => {
    const user = userEvent.setup();
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    const riel = await screen.findByRole('navigation', { name: 'Carpetas' });
    await user.click(within(riel).getByRole('button', { name: 'Carpetas y etiquetas' }));
    expect(screen.getByRole('heading', { name: 'Carpetas y etiquetas' })).toBeInTheDocument();
  });
});

/**
 * The folders column (owner 22/12: "en el whatsapp se puede ordenar las columnas noes la de carpetas, y tampoco se
 * puede achicar para no verla todo el tiempo"): it moves from the Secciones menu like the other sections and folds to
 * a thin rail of icons, both kept for the user in the saved layout.
 */
describe('WhatsApp folders column', () => {
  const LAYOUT = '/ml-publications/layouts/whatsapp';
  const pagina = () => document.querySelector('[data-secciones]');
  const columnas = () => pagina().style.getPropertyValue('--wa-columnas');
  const orden = (k) => pagina().style.getPropertyValue(`--wa-orden-${k}`);
  const ultimoGuardado = () => api.put.mock.calls.filter(([url]) => url === LAYOUT).at(-1)?.[1];

  it('is a section of the grid, first by default, and moves from the Secciones menu', async () => {
    const user = userEvent.setup();
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    await screen.findByRole('navigation', { name: 'Carpetas' });
    await waitFor(() => expect(columnas()).toBe('200px 320px minmax(0, 1fr)'));
    expect(orden('carpetas')).toBe('0');
    await user.click(screen.getByRole('button', { name: 'Secciones' }));
    const menu = screen.getByRole('group', { name: 'Orden de las secciones' });
    expect(within(menu).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      'Carpetas',
      'Chats',
      'Conversación',
      'Cliente',
    ]);
    await user.click(screen.getByRole('button', { name: 'Mover Carpetas a la derecha' }));
    expect(columnas()).toBe('320px 200px minmax(0, 1fr)');
    expect(orden('lista')).toBe('0');
    expect(orden('carpetas')).toBe('1');
    await waitFor(() => expect(ultimoGuardado().columns.order).toEqual(['lista', 'carpetas', 'conversacion', 'panel']));
  });

  it('folds to a rail of icons that still filters and shows what waits an answer, and unfolds again', async () => {
    const user = userEvent.setup();
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    const riel = await screen.findByRole('navigation', { name: 'Carpetas' });
    await user.click(within(riel).getByRole('button', { name: 'Plegar carpetas' }));
    expect(columnas()).toBe('52px 320px minmax(0, 1fr)');
    expect(within(riel).queryByText('Licitaciones')).toBeNull();
    // Each folder stays a button, named for screen readers and on hover.
    const bandeja = within(riel).getByRole('button', { name: 'Bandeja de entrada' });
    expect(bandeja).toHaveAttribute('title', expect.stringContaining('Bandeja de entrada'));
    expect(within(bandeja).getByText('3')).toBeInTheDocument();
    await user.click(within(riel).getByRole('button', { name: 'Clientes grandes' }));
    await waitFor(() => expect(ultimoPedido()).toMatchObject({ carpeta: 10 }));
    await waitFor(() => expect(ultimoGuardado().columns.plegados).toEqual(['carpetas']));
    expect(JSON.parse(localStorage.getItem('whatsapp.secciones.7')).plegados).toEqual(['carpetas']);
    await user.click(within(riel).getByRole('button', { name: 'Desplegar carpetas' }));
    expect(columnas()).toBe('200px 320px minmax(0, 1fr)');
    expect(within(riel).getByText('Licitaciones')).toBeInTheDocument();
    await waitFor(() => expect(ultimoGuardado().columns.plegados).toEqual([]));
  });

  it('opens folded and where the user left it; a layout saved before the column existed puts it first', async () => {
    api.get.mockImplementation((url) => {
      if (url === LAYOUT) {
        return Promise.resolve({
          data: {
            columns: {
              visibility: { carpetas: true, lista: true, conversacion: true, panel: true },
              order: ['conversacion', 'lista', 'carpetas', 'panel'],
              widths: { lista: 300, panel: 340 },
              plegados: ['carpetas'],
            },
          },
        });
      }
      return respuestasOriginal(url);
    });
    const { unmount } = render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    await screen.findByRole('button', { name: 'Desplegar carpetas' });
    await waitFor(() => expect(columnas()).toBe('minmax(0, 1fr) 300px 52px'));
    unmount();

    localStorage.clear();
    api.get.mockImplementation((url) =>
      url === LAYOUT
        ? Promise.resolve({
            data: { columns: { visibility: { lista: true, conversacion: true, panel: true }, order: ['conversacion', 'lista', 'panel'], widths: { lista: 300, panel: 340 } } },
          })
        : respuestasOriginal(url),
    );
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    await screen.findByRole('navigation', { name: 'Carpetas' });
    await waitFor(() => expect(columnas()).toBe('200px minmax(0, 1fr) 300px'));
  });

  it('without folders (they cannot be read) the menu does not offer the column', async () => {
    const user = userEvent.setup();
    organizacion = false;
    respuestas();
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    await waitFor(() => expect(columnas()).toBe('320px minmax(0, 1fr)'));
    await user.click(screen.getByRole('button', { name: 'Secciones' }));
    expect(screen.queryByRole('button', { name: 'Mover Carpetas a la derecha' })).toBeNull();
    // Chats is the first section shown: it cannot move further left.
    expect(screen.getByRole('button', { name: 'Mover Chats a la izquierda' })).toBeDisabled();
  });
});
