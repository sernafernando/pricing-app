/**
 * "Números para vincular" (WAHA stage 1 PR3, linker B; owner L13, L15, L17-L19): the WhatsApp chat numbers not linked
 * yet, one tab per state with its count. For each number the customer is searched by any field (DNI, CUIT, name,
 * address, code) and linked with a click; it can also be marked prospect, discarded or sent back to pending. The
 * Internos tab lists our own numbers and the "¿interno?" suggestions; with `whatsapp.config` the internal list is
 * edited there. Invented numbers and names.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import api from '../services/api';
import WhatsappNumeros from './WhatsappNumeros';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() } }));
const perms = vi.hoisted(() => ({ granted: [] }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => perms.granted.includes(code) }),
}));

const CONTEOS = { pendiente: 2, prospecto: 1, no_cliente: 1, interno: 1 };
const fila = (extra) => ({
  telefono_whatsapp: 'Ventas',
  estado: 'pendiente',
  volvio_a_escribir: false,
  nota: null,
  ultimo_mensaje: '2026-12-03T12:00:00Z',
  interno: null,
  sugerido_interno: false,
  ...extra,
});
const PENDIENTES = [
  fila({ chat_id: 1, telefono: '5491100000001', nombre: 'José Pérez' }),
  fila({ chat_id: 2, telefono: '5491100000002', nombre: 'Volvió', volvio_a_escribir: true }),
];
const INTERNOS_TAB = [
  fila({ chat_id: 7, telefono: '5491100000007', nombre: 'Depósito', estado: 'interno', interno: 'Depósito' }),
  fila({ chat_id: 8, telefono: '5491100000008', nombre: 'Juan de Gauss', sugerido_interno: true }),
];
const LISTA_INTERNOS = [{ id: 3, telefono: '1100000007', etiqueta: 'Depósito' }];
const CLIENTES = [{ cust_id: 202, cust_name: 'PEREZ JUAN', cust_taxnumber: '23.456.789', cust_address: 'Calle Falsa 123', cust_city: 'Rosario' }];

function respuestas({ items = PENDIENTES } = {}) {
  api.get.mockImplementation((url, config) => {
    if (url === '/whatsapp/numeros-para-vincular') {
      const { estado } = config.params;
      const datos = estado === 'interno' ? INTERNOS_TAB : items.map((n) => ({ ...n, estado, volvio_a_escribir: estado === 'pendiente' && n.volvio_a_escribir }));
      return Promise.resolve({ data: { items: datos, total: datos.length, conteos: CONTEOS } });
    }
    if (url === '/whatsapp/internos') return Promise.resolve({ data: LISTA_INTERNOS });
    if (url === '/whatsapp/clientes') return Promise.resolve({ data: CLIENTES });
    return Promise.reject(new Error(url));
  });
}

beforeEach(() => {
  perms.granted = ['whatsapp.vincular'];
  for (const fn of [api.get, api.post, api.put, api.patch, api.delete]) fn.mockReset();
  respuestas();
});

const filas = () => within(screen.getByRole('table', { name: 'Números' })).getAllByRole('row').slice(1);

describe('WhatsappNumeros', () => {
  it('shows one tab per state with its count, pending first, and marks the ones that wrote again', async () => {
    render(<WhatsappNumeros />);
    expect(await screen.findByText('+5491100000001')).toBeInTheDocument();
    const tabs = screen.getAllByRole('tab').map((t) => t.textContent);
    expect(tabs).toEqual(['Pendientes2', 'Prospectos1', 'Descartados1', 'Internos1']);
    expect(api.get).toHaveBeenCalledWith('/whatsapp/numeros-para-vincular', {
      params: { estado: 'pendiente', q: undefined, limit: 50, offset: 0 },
    });
    expect(within(filas()[1]).getByText('Volvió a escribir')).toBeInTheDocument();
  });

  it('finds the customer by any field through the WhatsApp search (never /clientes) and links the number', async () => {
    api.post.mockResolvedValue({ data: {} });
    render(<WhatsappNumeros />);
    await userEvent.click(await screen.findByRole('button', { name: 'Vincular +5491100000001' }));
    await userEvent.type(screen.getByRole('searchbox', { name: 'Buscar cliente por DNI, CUIT, nombre, dirección o código' }), 'falsa 123');
    await waitFor(() =>
      expect(api.get).toHaveBeenCalledWith('/whatsapp/clientes', { params: { q: 'falsa 123', limit: 10 } }),
    );
    expect(api.get.mock.calls.some(([url]) => url === '/clientes')).toBe(false);
    await userEvent.click(await screen.findByRole('button', { name: 'Elegir 202 PEREZ JUAN' }));
    expect(api.post).toHaveBeenCalledWith('/whatsapp/chats/1/vincular', { cust_id: 202 });
    expect(await screen.findByRole('status')).toHaveTextContent('+5491100000001 vinculado a 202 PEREZ JUAN');
  });

  it('shows the last message time in Buenos Aires whatever the browser zone', async () => {
    vi.stubEnv('TZ', 'UTC');
    try {
      render(<WhatsappNumeros />);
      const tabla = await screen.findByRole('table', { name: 'Números' });
      expect((await within(tabla).findAllByText(/^3\/12\/26, 9:00/)).length).toBeGreaterThan(0);
      expect(within(tabla).queryByText(/12:00/)).toBeNull();
    } finally {
      vi.unstubAllEnvs();
    }
  });

  it('marks a prospect, discards and sends back to pending', async () => {
    api.put.mockResolvedValue({ data: {} });
    render(<WhatsappNumeros />);
    await userEvent.click(await screen.findByRole('button', { name: 'Prospecto +5491100000001' }));
    expect(api.put).toHaveBeenCalledWith('/whatsapp/chats/1/estado', { estado: 'prospecto' });
    await userEvent.click(screen.getByRole('button', { name: 'Descartar +5491100000002' }));
    expect(api.put).toHaveBeenCalledWith('/whatsapp/chats/2/estado', { estado: 'no_cliente' });
    await userEvent.click(screen.getByRole('tab', { name: /Descartados/ }));
    await userEvent.click(await screen.findByRole('button', { name: 'A pendientes +5491100000001' }));
    expect(api.put).toHaveBeenCalledWith('/whatsapp/chats/1/estado', { estado: 'pendiente' });
  });

  it('says why an action failed', async () => {
    api.put.mockRejectedValue({ response: { data: { error: { message: 'Otro usuario acaba de cambiar este chat: recargá la vista' } } } });
    render(<WhatsappNumeros />);
    await userEvent.click(await screen.findByRole('button', { name: 'Descartar +5491100000001' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Otro usuario acaba de cambiar este chat');
  });

  it('lists internal numbers and suggestions; marking and editing need whatsapp.config', async () => {
    render(<WhatsappNumeros />);
    await userEvent.click(await screen.findByRole('tab', { name: /Internos/ }));
    expect(await screen.findByText('+5491100000008')).toBeInTheDocument();
    expect(screen.getByText('¿Interno?')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Marcar como interno/ })).toBeNull();
    expect(screen.queryByRole('table', { name: 'Lista de números internos' })).toBeNull();
  });

  it('with whatsapp.config: marks a suggestion internal and edits the internal list', async () => {
    perms.granted = ['whatsapp.vincular', 'whatsapp.config'];
    api.post.mockResolvedValue({ data: {} });
    api.patch.mockResolvedValue({ data: {} });
    api.delete.mockResolvedValue({ data: {} });
    render(<WhatsappNumeros />);
    await userEvent.click(await screen.findByRole('tab', { name: /Internos/ }));
    await userEvent.click(await screen.findByRole('button', { name: 'Marcar como interno +5491100000008' }));
    expect(api.post).toHaveBeenCalledWith('/whatsapp/chats/8/interno', {});

    const lista = await screen.findByRole('table', { name: 'Lista de números internos' });
    expect(within(lista).getByText('1100000007')).toBeInTheDocument();
    const etiqueta = within(lista).getByRole('textbox', { name: 'Etiqueta de 1100000007' });
    await userEvent.clear(etiqueta);
    await userEvent.type(etiqueta, 'Depósito central');
    await userEvent.click(within(lista).getByRole('button', { name: 'Guardar 1100000007' }));
    expect(api.patch).toHaveBeenCalledWith('/whatsapp/internos/3', { etiqueta: 'Depósito central' });
    await userEvent.click(within(lista).getByRole('button', { name: 'Quitar 1100000007' }));
    expect(api.delete).toHaveBeenCalledWith('/whatsapp/internos/3');

    await userEvent.type(screen.getByRole('textbox', { name: 'Teléfono interno' }), '11 0000-0009');
    await userEvent.type(screen.getByRole('textbox', { name: 'Etiqueta' }), 'Soporte');
    await userEvent.click(screen.getByRole('button', { name: 'Agregar interno' }));
    expect(api.post).toHaveBeenCalledWith('/whatsapp/internos', { telefono: '11 0000-0009', etiqueta: 'Soporte' });
  });

  it('clears a load error once a later load works', async () => {
    api.get.mockRejectedValueOnce({ response: { data: { error: { message: 'Falló la carga' } } } });
    render(<WhatsappNumeros />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Falló la carga');
    await userEvent.click(screen.getByRole('tab', { name: /Prospectos/ }));
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull());
  });

  it('with whatsapp.config alone: only the Internos tab, to mark and edit internal numbers', async () => {
    perms.granted = ['whatsapp.config'];
    render(<WhatsappNumeros />);
    expect(await screen.findByText('+5491100000008')).toBeInTheDocument();
    expect(screen.getAllByRole('tab').map((t) => t.textContent)).toEqual(['Internos1']);
    expect(api.get).toHaveBeenCalledWith('/whatsapp/numeros-para-vincular', {
      params: { estado: 'interno', q: undefined, limit: 50, offset: 0 },
    });
    expect(screen.getByRole('button', { name: 'Marcar como interno +5491100000008' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Vincular|^Prospecto|^Descartar/ })).toBeNull();
    expect(await screen.findByRole('table', { name: 'Lista de números internos' })).toBeInTheDocument();
  });
});
