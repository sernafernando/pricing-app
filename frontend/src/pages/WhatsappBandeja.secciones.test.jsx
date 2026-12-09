/**
 * WhatsApp inbox sections (owner 04/12: "la vista de whatsapp tendría que poderse mover cada sección a gusto del que
 * la usa, si querés guardala como cookie, lo que sea"): on a desktop screen the chat list, the conversation and the
 * customer panel follow the order and widths the user saved (saved per user
 * through `/ml-publications/layouts/whatsapp`, with a copy in the browser for when the server cannot be reached).
 * On a phone nothing changes.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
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
