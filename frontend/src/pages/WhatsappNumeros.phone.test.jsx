/**
 * "Números para vincular" on the phone (artboard 04, waha-bandeja-plan A10): one card per number instead of the
 * table, the tabs as chips, and Vincular opens a bottom sheet with the customer search and "Es prospecto" /
 * "Descartar" at its foot. `useIsPhone` is forced on. Invented numbers and names.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import api from '../services/api';
import WhatsappNumeros from './WhatsappNumeros';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() } }));
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: (code) => code === 'whatsapp.vincular' }) }));
vi.mock('../hooks/useIsPhone', () => ({ default: () => true }));

const NUMERO = {
  chat_id: 1,
  telefono: '5491100000001',
  nombre: 'José Pérez',
  telefono_whatsapp: 'Ventas',
  estado: 'pendiente',
  volvio_a_escribir: true,
  nota: null,
  ultimo_mensaje: '2026-12-03T12:00:00Z',
  interno: null,
  sugerido_interno: false,
};

beforeEach(() => {
  for (const fn of [api.get, api.post, api.put, api.patch, api.delete]) fn.mockReset();
  api.get.mockImplementation((url) => {
    if (url === '/whatsapp/numeros-para-vincular') return Promise.resolve({ data: { items: [NUMERO], total: 1, conteos: { pendiente: 1 } } });
    if (url.endsWith('/suggested-customers')) return Promise.resolve({ data: [] });
    if (url === '/whatsapp/clientes') return Promise.resolve({ data: [{ cust_id: 202, cust_name: 'PEREZ JUAN' }] });
    return Promise.reject(new Error(url));
  });
});

describe('WhatsappNumeros on the phone', () => {
  it('shows one card per number, never the table', async () => {
    render(<WhatsappNumeros />);
    const tarjetas = await screen.findByRole('list', { name: 'Números' });
    expect(screen.queryByRole('table', { name: 'Números' })).toBeNull();
    const tarjeta = within(tarjetas).getAllByRole('listitem')[0];
    expect(within(tarjeta).getByText('José Pérez')).toBeInTheDocument();
    expect(within(tarjeta).getByText('+5491100000001')).toBeInTheDocument();
    expect(within(tarjeta).getByText('Volvió a escribir')).toBeInTheDocument();
  });

  it('Vincular opens a sheet with the search; Es prospecto marks it from there', async () => {
    api.put.mockResolvedValue({ data: {} });
    render(<WhatsappNumeros />);
    await userEvent.click(await screen.findByRole('button', { name: 'Vincular +5491100000001' }));
    const hoja = screen.getByRole('dialog', { name: 'Vincular +5491100000001' });
    expect(within(hoja).getByRole('searchbox', { name: 'Buscar cliente por DNI, CUIT, nombre, dirección o código' })).toBeInTheDocument();
    await userEvent.click(within(hoja).getByRole('button', { name: 'Es prospecto' }));
    expect(api.put).toHaveBeenCalledWith('/whatsapp/chats/1/estado', { estado: 'prospecto' });
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  });
});
