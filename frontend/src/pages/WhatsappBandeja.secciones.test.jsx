/**
 * WhatsApp inbox sections (owner 04/12: "la vista de whatsapp tendría que poderse mover cada sección a gusto del que
 * la usa, si querés guardala como cookie, lo que sea"): on a desktop screen each user reorders the chat list, the
 * conversation and the customer panel, resizes the list and the panel, and finds them as he left them (saved per user
 * through `/ml-publications/layouts/whatsapp`, with a copy in the browser for when the server cannot be reached).
 * On a phone nothing changes.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import api from '../services/api';
import WhatsappBandeja from './WhatsappBandeja';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), put: vi.fn() } }));
vi.mock('../hooks/useDebounce', () => ({ useDebounce: (v) => v }));
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => false }) }));

const LAYOUT = '/ml-publications/layouts/whatsapp';
const CLAVE = 'whatsapp.secciones';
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

afterEach(() => vi.useRealTimers());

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
    render(<WhatsappBandeja />);
    await waitFor(() => expect(columnas()).toBe('420px minmax(0, 1fr) 360px'));
    expect(pagina().style.getPropertyValue('--wa-orden-panel')).toBe('0');
    expect(pagina().style.getPropertyValue('--wa-orden-lista')).toBe('2');
  });

  it('moves a section from the Secciones menu and saves it for the user', async () => {
    const user = userEvent.setup();
    render(<WhatsappBandeja />);
    await waitFor(() => expect(columnas()).toBe('320px minmax(0, 1fr) 340px'));
    await user.click(screen.getByRole('button', { name: 'Secciones' }));
    await user.click(screen.getByRole('button', { name: 'Mover Cliente a la izquierda' }));
    expect(columnas()).toBe('320px 340px minmax(0, 1fr)');
    await waitFor(() =>
      expect(ultimoGuardado()).toEqual({
        columns: {
          visibility: { lista: true, conversacion: true, panel: true },
          order: ['lista', 'panel', 'conversacion'],
          widths: { lista: 320, panel: 340 },
        },
        preset_activo_id: null,
      }),
    );
    expect(JSON.parse(localStorage.getItem(CLAVE)).order).toEqual(['lista', 'panel', 'conversacion']);
    // The first section cannot move further left.
    expect(screen.getByRole('button', { name: 'Mover Chats a la izquierda' })).toBeDisabled();
  });

  it('resizes the list with the keyboard on its separator and saves the width', async () => {
    render(<WhatsappBandeja />);
    const separador = await screen.findByRole('separator', { name: 'Ancho de Chats' });
    expect(separador).toHaveAttribute('aria-valuenow', '320');
    fireEvent.keyDown(separador, { key: 'ArrowRight' });
    fireEvent.keyDown(separador, { key: 'ArrowRight' });
    expect(columnas()).toBe('360px minmax(0, 1fr) 340px');
    expect(separador).toHaveAttribute('aria-valuenow', '360');
    await waitFor(() => expect(ultimoGuardado().columns.widths).toEqual({ lista: 360, panel: 340 }));
  });

  it('resizes the panel by dragging its separator', async () => {
    render(<WhatsappBandeja />);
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
    render(<WhatsappBandeja />);
    await waitFor(() => expect(columnas()).toBe('340px minmax(0, 1fr) 320px'));
    await user.click(screen.getByRole('button', { name: 'Secciones' }));
    await user.click(screen.getByRole('button', { name: 'Restablecer' }));
    expect(columnas()).toBe('320px minmax(0, 1fr) 340px');
    await waitFor(() => expect(ultimoGuardado()).toEqual({ columns: null, preset_activo_id: null }));
    expect(localStorage.getItem(CLAVE)).toBeNull();
  });

  it('uses the copy in the browser when the saved layout cannot be read', async () => {
    localStorage.setItem(
      CLAVE,
      JSON.stringify({ visibility: { lista: true, conversacion: true, panel: true }, order: ['conversacion', 'lista', 'panel'], widths: { lista: 300, panel: 380 } }),
    );
    api.get.mockImplementation((url) =>
      url === LAYOUT ? Promise.reject(new Error('offline')) : Promise.resolve({ data: LISTA }),
    );
    render(<WhatsappBandeja />);
    await waitFor(() => expect(columnas()).toBe('minmax(0, 1fr) 300px 380px'));
  });

  it('on a phone there is no Secciones menu, no separator and no saved layout request', async () => {
    escritorio = false;
    render(<WhatsappBandeja />);
    await screen.findByLabelText('Chats');
    expect(screen.queryByRole('button', { name: 'Secciones' })).toBeNull();
    expect(screen.queryByRole('separator')).toBeNull();
    expect(pagina().style.getPropertyValue('--wa-columnas')).toBe('');
    expect(api.get).not.toHaveBeenCalledWith(LAYOUT);
  });
});
