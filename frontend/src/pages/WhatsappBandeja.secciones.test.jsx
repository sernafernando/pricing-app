/**
 * WhatsApp inbox sections (owner 04/12: "la vista de whatsapp tendría que poderse mover cada sección a gusto del que
 * la usa, si querés guardala como cookie, lo que sea"): on a desktop screen each user reorders the chat list, the
 * conversation and the customer panel, resizes the list and the panel, and finds them as he left them (saved per user
 * through `/ml-publications/layouts/whatsapp`, with a copy in the browser for when the server cannot be reached).
 * On a phone nothing changes.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import api from '../services/api';
import WhatsappBandeja from './WhatsappBandeja';

vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));
vi.mock('../services/api', () => ({ default: { get: vi.fn(), put: vi.fn() } }));
vi.mock('../hooks/useDebounce', () => ({ useDebounce: (v) => v }));
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => false }) }));
let usuario = { id: 7 };
vi.mock('../store/authStore', () => ({ useAuthStore: Object.assign((elegir) => elegir({ user: usuario }), { subscribe: () => () => {} }) }));

const LAYOUT = '/ml-publications/layouts/whatsapp';
const CLAVE = 'whatsapp.secciones.7';
const PENDIENTE = 'whatsapp.secciones.pendiente.7';
const LISTA = {
  items: [],
  hay_mas: false,
  conteos: { todos: 0, mios: 0, sin_responder: 0, por_vincular: 0, internos: 0 },
  lineas: [],
};

let escritorio = true;
let guardado = null;

beforeEach(() => {
  localStorage.clear();
  escritorio = true;
  usuario = { id: 7 };
  guardado = { columns: null, preset_activo_id: null };
  window.matchMedia = vi.fn().mockImplementation((query) => ({
    matches: query.includes('min-width: 1181px') ? escritorio : false,
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    addListener: vi.fn(),
    removeListener: vi.fn(),
  }));
  api.get.mockReset();
  api.put.mockReset();
  api.get.mockImplementation((url) => {
    if (url === LAYOUT) return Promise.resolve({ data: guardado });
    if (url === '/whatsapp/chats') return Promise.resolve({ data: LISTA });
    return Promise.reject(new Error(url));
  });
  api.put.mockImplementation((url, body) => Promise.resolve({ data: body }));
});


const CHAT = {
  chat_id: 1,
  telefono: '5491100000142',
  nombre: 'Martín',
  phone_id: 1,
  linea: 'Ventas general',
  estado: 'vinculado',
  volvio_a_escribir: false,
  ultimo_mensaje: '2026-12-09T13:42:00Z',
  sin_responder_desde: null,
  ultimo: { de_mi: false, tipo: 'chat', texto: 'Hola', tiene_media: false, eliminado: false },
  cust_id: 100,
  cliente: 'Electricidad Demo SRL',
  vendedor: { sm_id: null, nombre: null, fuente: null },
};

/** The list holds one chat, with its detail and messages, so it can be opened. */
function abrirUnChat() {
  api.get.mockImplementation((url) => {
    if (url === LAYOUT) return Promise.resolve({ data: guardado });
    if (url === '/whatsapp/chats') return Promise.resolve({ data: { ...LISTA, items: [CHAT] } });
    if (url === '/whatsapp/chats/1') return Promise.resolve({ data: { chat: CHAT, cliente: null, otros_chats: [] } });
    if (url === '/whatsapp/chats/1/mensajes') return Promise.resolve({ data: { items: [], hay_mas: false } });
    return Promise.resolve({ data: {} });
  });
}

const pagina = () => document.querySelector('[data-secciones]');
const columnas = () => pagina().style.getPropertyValue('--wa-columnas');
const ultimoGuardado = () => api.put.mock.calls.filter(([url]) => url === LAYOUT).at(-1)?.[1];

describe('WhatsApp inbox sections', () => {
  it('opens with the sections the user saved', async () => {
    guardado = {
      columns: {
        visibility: { lista: true, conversacion: true, panel: true },
        order: ['panel', 'conversacion', 'lista'],
        widths: { lista: 360, panel: 420 },
      },
      preset_activo_id: null,
    };
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    // No chat open yet: no customer panel, so its column is left out and the empty conversation takes the rest.
    await waitFor(() => expect(columnas()).toBe('minmax(0, 1fr) 360px'));
    expect(pagina().style.getPropertyValue('--wa-orden-conversacion')).toBe('0');
    expect(pagina().style.getPropertyValue('--wa-orden-lista')).toBe('1');
  });

  it('moves a section from the Secciones menu and saves it for the user', async () => {
    const user = userEvent.setup();
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    await waitFor(() => expect(columnas()).toBe('320px minmax(0, 1fr)'));
    await user.click(screen.getByRole('button', { name: 'Secciones' }));
    await user.click(screen.getByRole('button', { name: 'Mover Conversación a la izquierda' }));
    expect(columnas()).toBe('minmax(0, 1fr) 320px');
    await user.click(screen.getByRole('button', { name: 'Mover Cliente a la izquierda' }));
    expect(screen.getAllByRole('listitem').map((li) => li.textContent)).toEqual(['Conversación', 'Cliente', 'Chats']);
    await waitFor(() =>
      expect(ultimoGuardado()).toEqual({
        columns: {
          visibility: { carpetas: true, lista: true, conversacion: true, panel: true },
          order: ['carpetas', 'conversacion', 'panel', 'lista'],
          widths: { lista: 320, panel: 340 },
          plegados: [],
        },
        preset_activo_id: null,
      }),
    );
    expect(JSON.parse(localStorage.getItem(CLAVE)).order).toEqual(['carpetas', 'conversacion', 'panel', 'lista']);
    // The first section cannot move further left, the last one further right.
    expect(screen.getByRole('button', { name: 'Mover Conversación a la izquierda' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Mover Chats a la derecha' })).toBeDisabled();
  });

  it('resizes the list with the keyboard on its separator and saves the width', async () => {
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    const separador = await screen.findByRole('separator', { name: 'Ancho de Chats' });
    expect(separador).toHaveAttribute('aria-valuenow', '320');
    fireEvent.keyDown(separador, { key: 'ArrowRight' });
    fireEvent.keyDown(separador, { key: 'ArrowRight' });
    expect(columnas()).toBe('360px minmax(0, 1fr)');
    expect(separador).toHaveAttribute('aria-valuenow', '360');
    await waitFor(() => expect(ultimoGuardado().columns.widths).toEqual({ lista: 360, panel: 340 }));
  });

  it("the list's separator announces its real maximum: the page width minus the conversation's 360 px", async () => {
    const ancho = vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(800);
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    const separador = await screen.findByRole('separator', { name: 'Ancho de Chats' });
    // No chat open, so the hidden panel does not count: 800 - 360 = 440.
    for (let i = 0; i < 10; i += 1) fireEvent.keyDown(separador, { key: 'ArrowRight' });
    expect(separador).toHaveAttribute('aria-valuemax', '440');
    expect(separador).toHaveAttribute('aria-valuenow', '440');
    expect(columnas()).toBe('440px minmax(0, 1fr)');
    ancho.mockRestore();
  });

  it('a wide list set without an open chat gives way when a chat opens: the conversation keeps 360 px', async () => {
    const user = userEvent.setup();
    guardado = {
      columns: { visibility: { lista: true, conversacion: true, panel: true }, order: ['lista', 'conversacion', 'panel'], widths: { lista: 560, panel: 600 } },
      preset_activo_id: null,
    };
    abrirUnChat();
    const ancho = vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(1200);
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    await waitFor(() => expect(columnas()).toBe('560px minmax(0, 1fr)'));
    await user.click(await screen.findByText('Electricidad Demo SRL'));
    // 560 + 600 + 360 does not fit in 1200: the panel is painted at 280, what was saved stays as it was.
    await waitFor(() => expect(columnas()).toBe('560px minmax(0, 1fr) 280px'));
    expect(screen.getByRole('separator', { name: 'Ancho de Cliente' })).toHaveAttribute('aria-valuenow', '280');
    expect(ultimoGuardado()).toBeUndefined();
    ancho.mockRestore();
  });

  it('a cancelled drag releases the handle: later pointer moves change nothing', async () => {
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    const separador = await screen.findByRole('separator', { name: 'Ancho de Chats' });
    fireEvent.pointerDown(separador, { clientX: 320, pointerId: 1 });
    fireEvent.pointerMove(window, { clientX: 340, pointerId: 1 });
    fireEvent.pointerCancel(window, { pointerId: 1 });
    expect(document.body.className).not.toMatch(/arrastrando/);
    fireEvent.pointerMove(window, { clientX: 420, pointerId: 1 });
    expect(columnas()).toBe('340px minmax(0, 1fr)');
  });

  it('leaving the page in the middle of a drag releases the handle', async () => {
    const { unmount } = render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    const separador = await screen.findByRole('separator', { name: 'Ancho de Chats' });
    fireEvent.pointerDown(separador, { clientX: 320, pointerId: 1 });
    unmount();
    expect(document.body.className).not.toMatch(/arrastrando/);
  });

  it('resizes the panel by dragging its separator, once a chat is open', async () => {
    const user = userEvent.setup();
    abrirUnChat();
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    // No chat open: no customer panel, so no handle for it.
    await screen.findByRole('separator', { name: 'Ancho de Chats' });
    expect(screen.queryByRole('separator', { name: 'Ancho de Cliente' })).toBeNull();
    await user.click(await screen.findByText('Electricidad Demo SRL'));
    const separador = await screen.findByRole('separator', { name: 'Ancho de Cliente' });
    // The panel sits right of the conversation: dragging its left edge 60 px left widens it by 60.
    fireEvent.pointerDown(separador, { clientX: 1000, pointerId: 1 });
    fireEvent.pointerMove(window, { clientX: 940, pointerId: 1 });
    fireEvent.pointerUp(window, { clientX: 940, pointerId: 1 });
    expect(columnas()).toBe('320px minmax(0, 1fr) 400px');
    await waitFor(() => expect(ultimoGuardado().columns.widths).toEqual({ lista: 320, panel: 400 }));
  });

  it('Restablecer returns to the default sections and clears what was saved', async () => {
    const user = userEvent.setup();
    guardado = {
      columns: { visibility: { lista: true, conversacion: true, panel: true }, order: ['panel', 'conversacion', 'lista'] },
      preset_activo_id: null,
    };
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    await waitFor(() => expect(columnas()).toBe('minmax(0, 1fr) 320px'));
    await user.click(screen.getByRole('button', { name: 'Secciones' }));
    await user.click(screen.getByRole('button', { name: 'Restablecer' }));
    expect(columnas()).toBe('320px minmax(0, 1fr)');
    await waitFor(() => expect(ultimoGuardado()).toEqual({ columns: null, preset_activo_id: null }));
    expect(localStorage.getItem(CLAVE)).toBeNull();
  });

  it('saves a pending change when the user leaves the page before it was sent', async () => {
    const user = userEvent.setup();
    const { unmount } = render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    await waitFor(() => expect(columnas()).toBe('320px minmax(0, 1fr)'));
    await user.click(screen.getByRole('button', { name: 'Secciones' }));
    await user.click(screen.getByRole('button', { name: 'Mover Chats a la derecha' }));
    unmount();
    expect(ultimoGuardado().columns.order).toEqual(['carpetas', 'conversacion', 'lista', 'panel']);
  });

  it('a change that never reached the server wins over the server copy and is sent again', async () => {
    const local = { visibility: { lista: true, conversacion: true, panel: true }, order: ['conversacion', 'lista', 'panel'], widths: { lista: 300, panel: 340 } };
    localStorage.setItem(CLAVE, JSON.stringify(local));
    localStorage.setItem(PENDIENTE, '1');
    guardado = { columns: { ...local, order: ['panel', 'conversacion', 'lista'] }, preset_activo_id: null };
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    await waitFor(() => expect(ultimoGuardado()).toEqual({ columns: local, preset_activo_id: null }));
    expect(columnas()).toBe('minmax(0, 1fr) 300px');
    await waitFor(() => expect(localStorage.getItem(PENDIENTE)).toBeNull());
  });

  it('a browser copy the server refuses is dropped and the server copy is used', async () => {
    localStorage.setItem(CLAVE, JSON.stringify({ visibility: { lista: true }, order: ['lista'], widths: { lista: 9999 } }));
    localStorage.setItem(PENDIENTE, '1');
    guardado = {
      columns: { visibility: { lista: true, conversacion: true, panel: true }, order: ['conversacion', 'lista', 'panel'], widths: { lista: 300, panel: 340 } },
      preset_activo_id: null,
    };
    api.put.mockImplementation(() => Promise.reject({ response: { status: 422 } }));
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    await waitFor(() => expect(columnas()).toBe('minmax(0, 1fr) 300px'));
    expect(localStorage.getItem(PENDIENTE)).toBeNull();
    expect(JSON.parse(localStorage.getItem(CLAVE)).order).toEqual(['conversacion', 'lista', 'panel']);
  });

  it("on a shared computer another user's sections are neither shown nor uploaded", async () => {
    // User 7 left a change in the browser that never reached the server; user 9 signs in on the same computer.
    const de7 = { visibility: { lista: true, conversacion: true, panel: true }, order: ['conversacion', 'lista', 'panel'], widths: { lista: 300, panel: 340 } };
    localStorage.setItem(CLAVE, JSON.stringify(de7));
    localStorage.setItem(PENDIENTE, '1');
    usuario = { id: 9 };
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    await waitFor(() => expect(api.get).toHaveBeenCalledWith(LAYOUT));
    expect(columnas()).toBe('320px minmax(0, 1fr)');
    expect(api.put).not.toHaveBeenCalled();
    expect(localStorage.getItem(PENDIENTE)).toBe('1'); // still waiting for user 7
  });

  it('uses the copy in the browser when the saved layout cannot be read', async () => {
    localStorage.setItem(
      CLAVE,
      JSON.stringify({ visibility: { lista: true, conversacion: true, panel: true }, order: ['conversacion', 'lista', 'panel'], widths: { lista: 300, panel: 380 } }),
    );
    api.get.mockImplementation((url) =>
      url === LAYOUT ? Promise.reject(new Error('offline')) : Promise.resolve({ data: LISTA }),
    );
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    await waitFor(() => expect(columnas()).toBe('minmax(0, 1fr) 300px'));
  });

  it('on a phone there is no Secciones menu, no separator and no saved layout request', async () => {
    escritorio = false;
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    await screen.findByLabelText('Chats');
    expect(screen.queryByRole('button', { name: 'Secciones' })).toBeNull();
    expect(screen.queryByRole('separator')).toBeNull();
    expect(pagina().style.getPropertyValue('--wa-columnas')).toBe('');
    expect(api.get).not.toHaveBeenCalledWith(LAYOUT);
  });
});
