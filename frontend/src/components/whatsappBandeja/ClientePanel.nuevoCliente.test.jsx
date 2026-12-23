/**
 * "Crear cliente" from an unlinked WhatsApp chat (cargador-clientes S9a; owner 23/12), only with whatsapp.vincular and
 * clientes.crear. The "Nuevo cliente" window opens with the chat's phone, name and seller, and offers what the customer
 * wrote. The create links the chat by itself, also when it ends later; a failed link is offered again and never
 * creates the customer twice. Invented data.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, render, screen, within } from '@testing-library/react';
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
let sugerencias;
let pendiente; // whether the document still waits for GBP
let alta; // what POST /clientes/alta answers
let vinculo; // what POST .../vincular answers

const errorHttp = (status, data) => Object.assign(new Error(`HTTP ${status}`), { response: { status, data } });
const responder = (valor) => (valor instanceof Error ? Promise.reject(valor) : Promise.resolve({ data: valor }));
const CREADO = { cust_id: 90001, nombre: 'Martín Prueba', documento: '30111222', odoo_estado: 'creado', chat_vinculado: 1 };
const llamadas = (url) => api.post.mock.calls.filter(([u]) => u === url);

function panel(chat = {}) {
  const detalle = { ...SIN_VINCULAR, chat: { ...SIN_VINCULAR.chat, ...chat } };
  const props = { detalle, abierto: false, onCerrar: vi.fn(), onCambio: vi.fn(), onElegir: vi.fn(), ahora: AHORA };
  const { rerender } = render(<ClientePanel {...props} />, { wrapper: MemoryRouter });
  return { ...props, rerender: (cambios) => rerender(<ClientePanel {...props} {...cambios} />) };
}

beforeEach(() => {
  perms.granted = ['whatsapp.vincular', 'clientes.crear'];
  existentes = [];
  sugerencias = { clientes: [], documentos: [], emails: [] };
  pendiente = false;
  alta = CREADO;
  vinculo = {};
  for (const m of [api.get, api.post, api.put, api.delete]) m.mockReset();
  api.get.mockImplementation((url) => {
    if (url === '/whatsapp/chats/1/productos') return Promise.resolve({ data: { items: [] } });
    if (url === '/whatsapp/clientes') return Promise.resolve({ data: [{ cust_id: 48213, cust_name: 'Electricidad Quiroga SRL' }] });
    if (url === '/whatsapp/chats/1/alta') return responder(sugerencias);
    if (url === '/clientes/alta/padron') return Promise.resolve({ data: { documento: '30111222', personas: [], motivo: 'ARCA no tiene datos' } });
    if (url === '/clientes/alta/opciones') return Promise.resolve({ data: OPCIONES });
    if (url === '/clientes/alta/buscar') return Promise.resolve({ data: { documento: '30111222', existentes, alta_pendiente: pendiente } });
    return Promise.reject(new Error(url));
  });
  api.post.mockImplementation((url) => {
    if (url === '/clientes/alta') return responder(alta);
    if (url === '/whatsapp/chats/1/vincular') return responder(vinculo);
    return Promise.reject(new Error(url));
  });
});

const TITULO = { name: 'Nuevo cliente' };
// The panel's button and the window's one share the name: this is the window.
const ventana = async () => (await screen.findByRole('heading', TITULO)).closest('.modal-tesla');
const abrir = async (user) => {
  await user.click(screen.getByRole('button', { name: 'Crear cliente' }));
  await screen.findByLabelText('Número de documento');
};
const abrirYBuscar = async (user) => {
  await abrir(user);
  await user.type(screen.getByLabelText('Número de documento'), '30111222');
  await user.click(screen.getByRole('button', { name: 'Buscar' }));
};
const crear = async (user) => {
  await abrirYBuscar(user);
  await screen.findByLabelText('Nombre');
  await user.click(within(await ventana()).getByRole('button', { name: 'Crear cliente' }));
};

describe('ClientePanel: "Crear cliente"', () => {
  it.each([
    ['clientes.crear', ['whatsapp.vincular']],
    ['whatsapp.vincular', ['clientes.crear']],
  ])('is not offered without %s', (_falta, permisos) => {
    perms.granted = permisos;
    panel();
    expect(screen.queryByRole('button', { name: 'Crear cliente' })).toBeNull();
  });

  it('creates the customer with the chat phone and name, and the create itself links the chat', async () => {
    const user = userEvent.setup();
    const { onCambio } = panel();
    await abrirYBuscar(user);

    expect(await screen.findByLabelText('Nombre')).toHaveValue('Martín');
    expect(screen.getByLabelText('Teléfono')).toHaveValue('+54 9 11 5555-0142');
    await user.click(within(await ventana()).getByRole('button', { name: 'Crear cliente' }));

    expect(await screen.findByText(/Vinculado a Martín Prueba/)).toBeInTheDocument();
    expect(api.post).toHaveBeenCalledWith('/clientes/alta', expect.objectContaining({ whatsapp_chat_id: 1 }));
    expect(llamadas('/whatsapp/chats/1/vincular')).toEqual([]);
    expect(onCambio).toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Deshacer' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', TITULO)).toBeNull();
  });

  it('preselects the seller of the chat', async () => {
    api.get.mockImplementation(((previo) => (url, config) =>
      url === '/clientes/alta/opciones'
        ? Promise.resolve({
            data: { ...OPCIONES, vendedor_editable: true, vendedores: [...OPCIONES.vendedores, { sm_id: 9, nombre: 'Beto' }] },
          })
        : previo(url, config))(api.get.getMockImplementation()));
    const user = userEvent.setup();
    panel({ vendedor: { sm_id: 9, nombre: 'Beto', fuente: 'telefono' } });
    await abrirYBuscar(user);
    expect(await screen.findByLabelText('Vendedor')).toHaveValue('9');
  });

  it('offers the document and the email the customer wrote, filled only when accepted', async () => {
    sugerencias = { clientes: [], documentos: [{ tipo: 'CUIT', numero: '20123456786' }], emails: ['ana@example.com'] };
    const user = userEvent.setup();
    panel();
    await abrir(user);

    const usar = await screen.findByRole('button', { name: 'Usar CUIT 20123456786' });
    expect(screen.getByLabelText('Número de documento')).toHaveValue('');
    await user.click(usar);
    expect(screen.getByLabelText('Tipo de documento')).toHaveValue('CUIT');
    expect(screen.getByLabelText('Número de documento')).toHaveValue('20123456786');

    await user.click(screen.getByRole('button', { name: 'Buscar' }));
    expect(await screen.findByLabelText('Email')).toHaveValue('');
    await user.click(screen.getByRole('button', { name: 'Usar ana@example.com' }));
    expect(screen.getByLabelText('Email')).toHaveValue('ana@example.com');
  });

  it('offers to link the customer that already has the phone instead of creating another', async () => {
    sugerencias = { clientes: [{ cust_id: 310, nombre: 'Ya Cliente SA' }], documentos: [], emails: [] };
    const user = userEvent.setup();
    panel();
    await abrir(user);

    expect(await screen.findByText(/ya es de un cliente/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Usar este cliente' }));

    expect(await screen.findByText(/Vinculado a Ya Cliente SA/)).toBeInTheDocument();
    expect(api.post).toHaveBeenCalledWith('/whatsapp/chats/1/vincular', { cust_id: 310 });
    expect(llamadas('/clientes/alta')).toEqual([]);
  });

  it('says it when the phone could not be checked, and still lets create', async () => {
    sugerencias = errorHttp(500, {});
    const user = userEvent.setup();
    panel();
    await abrirYBuscar(user);
    expect(await screen.findByText(/No se pudo revisar si este teléfono ya es de un cliente/)).toBeInTheDocument();
    expect(await screen.findByLabelText('Nombre')).toBeInTheDocument();
  });

  it('created but not linked: tries once more by itself', async () => {
    alta = { ...CREADO, chat_vinculado: null };
    const user = userEvent.setup();
    panel();
    await crear(user);
    expect(await screen.findByText(/Vinculado a Martín Prueba/)).toBeInTheDocument();
    expect(llamadas('/whatsapp/chats/1/vincular')).toEqual([['/whatsapp/chats/1/vincular', { cust_id: 90001 }]]);
  });

  it('created but the link fails: says so, offers "Vincular" and never creates again', async () => {
    alta = { ...CREADO, chat_vinculado: null };
    vinculo = errorHttp(409, { detail: 'Otro usuario acaba de cambiar este chat' });
    const user = userEvent.setup();
    const { onCambio } = panel();
    await crear(user);

    const aviso = await screen.findByRole('alert');
    expect(aviso).toHaveTextContent('El cliente N° 90001 · Martín Prueba se creó, pero el chat no se vinculó.');
    expect(aviso).toHaveTextContent('Otro usuario acaba de cambiar este chat');
    expect(onCambio).toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: 'Crear cliente' })).toBeNull();

    vinculo = {};
    await user.click(screen.getByRole('button', { name: 'Vincular N° 90001' }));
    expect(await screen.findByText(/Vinculado a Martín Prueba/)).toBeInTheDocument();
    expect(llamadas('/clientes/alta')).toHaveLength(1);
    expect(screen.queryByRole('button', { name: 'Vincular N° 90001' })).toBeNull();
  });

  it('a pending create resolved in the window links the chat', async () => {
    alta = errorHttp(503, { codigo: 'gbp_incierto', detail: 'No se pudo confirmar el alta en GBP.' });
    const previo = api.post.getMockImplementation();
    api.post.mockImplementation((url, cuerpo) => {
      if (url === '/clientes/alta/pendiente/revisar')
        return Promise.resolve({
          data: { documento: '30111222', coincidencias: [{ cust_id: 90001, nombre: 'Martín Prueba', en_pricing: false }], puede_liberar: false, minutos_para_liberar: 30, cust_id_gbp: null },
        });
      if (url === '/clientes/alta/pendiente/resolver') return Promise.resolve({ data: { resultado: 'vinculado', cliente: CREADO } });
      return previo(url, cuerpo);
    });
    const user = userEvent.setup();
    panel();
    await crear(user);
    await user.click(await screen.findByRole('button', { name: 'Revisar en GBP' }));
    await user.click(await screen.findByRole('button', { name: 'Vincular N° 90001' }));

    expect(await screen.findByText(/Vinculado a Martín Prueba/)).toBeInTheDocument();
    expect(llamadas('/clientes/alta')).toHaveLength(1);
    expect(screen.queryByText(/se vincula solo/)).toBeNull();
  });

  describe('a create that ends later', () => {
    beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
    afterEach(() => vi.useRealTimers());

    const dejarPendiente = async () => {
      alta = errorHttp(503, { codigo: 'gbp_incierto', detail: 'No se pudo confirmar el alta en GBP.' });
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      const props = panel();
      await crear(user);
      await screen.findByRole('button', { name: 'Revisar en GBP' });
      await user.click(within(await ventana()).getByRole('button', { name: 'Cerrar' }));
      expect(screen.getByText(/Cuando GBP confirme el alta, este chat se vincula solo/)).toBeInTheDocument();
      return { ...props, user };
    };
    const pasan = (ms) => act(() => vi.advanceTimersByTimeAsync(ms));

    it('says the chat links by itself, and shows the customer once it is linked', async () => {
      const { onCambio, detalle, rerender } = await dejarPendiente();
      pendiente = true;
      await pasan(30_000);
      expect(onCambio).not.toHaveBeenCalled();
      expect(screen.getByText(/se vincula solo/)).toBeInTheDocument();

      pendiente = false;
      existentes = [{ cust_id: 90001, nombre: 'Martín Prueba', documento: '30111222' }];
      await pasan(30_000);
      expect(onCambio).toHaveBeenCalledTimes(1);
      rerender({ detalle: { ...detalle, chat: { ...detalle.chat, cust_id: 90001, cliente: 'Martín Prueba', estado: 'vinculado' } } });
      expect(screen.getByRole('heading', { name: 'Martín Prueba' })).toBeInTheDocument();
      expect(screen.queryByText(/se vincula solo/)).toBeNull();
      expect(screen.queryByRole('button', { name: 'Vincular N° 90001' })).toBeNull();
      await pasan(120_000);
      expect(onCambio).toHaveBeenCalledTimes(1);
    });

    it('confirmed but still not linked: offers "Vincular"', async () => {
      existentes = [];
      const { user } = await dejarPendiente();
      existentes = [{ cust_id: 90001, nombre: 'Martín Prueba', documento: '30111222' }];
      await pasan(30_000);
      expect(screen.queryByText(/se vincula solo/)).toBeNull();
      expect(screen.queryByRole('button', { name: 'Crear cliente' })).toBeNull();
      await user.click(screen.getByRole('button', { name: 'Vincular N° 90001' }));
      expect(await screen.findByText(/Vinculado a Martín Prueba/)).toBeInTheDocument();
      expect(llamadas('/clientes/alta')).toHaveLength(1);
    });

    it('never made in GBP: says so and lets create it again', async () => {
      await dejarPendiente();
      await pasan(30_000);
      expect(screen.queryByText(/se vincula solo/)).toBeNull();
      expect(screen.getByText(/GBP no creó el cliente/)).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Crear cliente' })).toBeEnabled();
    });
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
