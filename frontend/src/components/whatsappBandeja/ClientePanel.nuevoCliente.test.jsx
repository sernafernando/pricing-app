/**
 * cargador-clientes S9/S9a: "Nuevo cliente" from an unlinked WhatsApp chat, only with whatsapp.vincular and
 * clientes.crear. The modal opens with the chat's phone (and name); the created customer, or an existing one picked
 * instead, is linked through the existing vincular call. Invented data.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import userEvent from '@testing-library/user-event';
import api from '../../services/api';
import ClientePanel from './ClientePanel';

vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));
vi.mock('../../hooks/useDebounce', () => ({ useDebounce: (v) => v }));
const perms = vi.hoisted(() => ({ granted: [] }));
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => perms.granted.includes(code) }),
}));

const AHORA = new Date('2026-12-15T15:00:00Z');
const SIN_VINCULAR = {
  chat: {
    chat_id: 1,
    telefono: '5491155550142',
    nombre: 'Martín',
    phone_id: 1,
    linea: 'Ventas general',
    estado: 'pendiente',
    volvio_a_escribir: false,
    ultimo_mensaje: '2026-12-15T13:42:00Z',
    cust_id: null,
    cliente: null,
    vendedor: { sm_id: null, nombre: null, fuente: null },
  },
  cliente: null,
  otros_chats: [],
};
const OPCIONES = {
  tipos_documento: ['DNI', 'CUIT', 'CUIL'],
  condiciones_fiscales: [{ fc_id: 2, fc_desc: 'Consumidor Final' }],
  provincias: [{ state_id: 1, state_desc: 'Buenos Aires' }],
  condicion_fiscal_dni: 2,
  habilitada: true,
  // The creator's own seller, fixed (gbp-ws-vendedores S1).
  vendedores: [{ sm_id: 7, nombre: 'Vendedora Prueba' }],
  vendedor: { sm_id: 7, nombre: 'Vendedora Prueba' },
  vendedor_editable: false,
};
let existentes;

function panel() {
  const props = { detalle: SIN_VINCULAR, abierto: false, onCerrar: vi.fn(), onCambio: vi.fn(), onElegir: vi.fn(), ahora: AHORA };
  render(<ClientePanel {...props} />, { wrapper: MemoryRouter });
  return props;
}

beforeEach(() => {
  perms.granted = ['whatsapp.vincular', 'clientes.crear'];
  existentes = [];
  for (const m of [api.get, api.post, api.put, api.delete]) m.mockReset();
  api.get.mockImplementation((url) => {
    if (url === '/whatsapp/chats/1/productos') return Promise.resolve({ data: { items: [] } });
    if (url === '/whatsapp/clientes') return Promise.resolve({ data: [{ cust_id: 48213, cust_name: 'Electricidad Quiroga SRL' }] });
    if (url === '/clientes/alta/opciones') return Promise.resolve({ data: OPCIONES });
    if (url === '/clientes/alta/buscar') return Promise.resolve({ data: { documento: '30111222', existentes } });
    return Promise.reject(new Error(url));
  });
  api.post.mockImplementation((url) => {
    if (url === '/clientes/alta') {
      return Promise.resolve({
        status: 201,
        data: { cust_id: 90001, nombre: 'Martín Prueba', documento: '30111222', odoo_estado: 'creado' },
      });
    }
    return Promise.resolve({ data: {} });
  });
});

const abrirYBuscar = async (user) => {
  await user.click(screen.getByRole('button', { name: 'Nuevo cliente' }));
  await user.type(await screen.findByLabelText('Número de documento'), '30111222');
  await user.click(screen.getByRole('button', { name: 'Buscar' }));
};

describe('ClientePanel: "Nuevo cliente"', () => {
  it('is offered only with clientes.crear', () => {
    perms.granted = ['whatsapp.vincular'];
    panel();
    expect(screen.queryByRole('button', { name: 'Nuevo cliente' })).toBeNull();
  });

  it('creates the customer with the chat phone and name, and links the chat to it', async () => {
    const user = userEvent.setup();
    const { onCambio } = panel();
    await abrirYBuscar(user);

    expect(await screen.findByLabelText('Nombre')).toHaveValue('Martín');
    expect(screen.getByLabelText('Teléfono')).toHaveValue('+54 9 11 5555-0142');
    await user.click(screen.getByRole('button', { name: 'Crear cliente' }));

    expect(await screen.findByText(/Vinculado a Martín Prueba/)).toBeInTheDocument();
    expect(api.post).toHaveBeenCalledWith('/whatsapp/chats/1/vincular', { cust_id: 90001 });
    expect(onCambio).toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Deshacer' })).toBeInTheDocument();
  });

  it('links the chat to an existing customer picked instead of creating one', async () => {
    existentes = [{ cust_id: 4512, nombre: 'Ferretería Sur', documento: '30111222' }];
    const user = userEvent.setup();
    panel();
    await abrirYBuscar(user);
    await user.click(await screen.findByRole('button', { name: 'Usar este cliente' }));

    expect(await screen.findByText(/Vinculado a Ferretería Sur/)).toBeInTheDocument();
    expect(api.post).toHaveBeenCalledWith('/whatsapp/chats/1/vincular', { cust_id: 4512 });
    expect(api.post).not.toHaveBeenCalledWith('/clientes/alta', expect.anything());
  });

  it('keeps the existing customer search that links the chat', async () => {
    const user = userEvent.setup();
    panel();
    await user.type(screen.getByRole('searchbox', { name: /Buscar cliente/ }), 'quiroga');
    await user.click(await screen.findByRole('button', { name: /Elegir 48213/ }));

    expect(api.post).toHaveBeenCalledWith('/whatsapp/chats/1/vincular', { cust_id: 48213 });
  });
});
