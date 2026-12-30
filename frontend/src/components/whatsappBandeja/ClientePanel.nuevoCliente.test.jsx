/**
 * "Crear cliente" from an unlinked WhatsApp chat (cargador-clientes S9a; owner 23/12), only with whatsapp.vincular and
 * clientes.crear. The "Nuevo cliente" window opens with the chat's phone, name and seller, and offers what the customer
 * wrote. The create links the chat by itself, also when it ends later; a failed link is offered again and never
 * creates the customer twice. Invented data.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, render, screen, waitFor, within } from '@testing-library/react';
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
let alta; // what POST /clientes/alta answers
let vinculo; // what POST .../vincular answers

const errorHttp = (status, data) => Object.assign(new Error(`HTTP ${status}`), { response: { status, data } });
const responder = (valor) => (valor instanceof Error ? Promise.reject(valor) : Promise.resolve({ data: valor }));
const CREADO = { cust_id: 90001, nombre: 'Martín Prueba', documento: '30111222', odoo_estado: 'creado', chat_vinculado: 1 };
// A create of the chat's number still going on, as the backend tells everybody.
const EN_CURSO = { documento_tipo: 'DNI', documento: '30111222', estado: 'en_curso', creado_por: 'Carla Prueba', creado_el: '2026-12-15T14:55:00Z' };
const POR_CONFIRMAR = { ...EN_CURSO, estado: 'por_confirmar' };
const llamadas = (url) => api.post.mock.calls.filter(([u]) => u === url);

function panel(chat = {}, extra = {}) {
  const detalle = { ...SIN_VINCULAR, ...extra, chat: { ...SIN_VINCULAR.chat, ...chat } };
  const props = { detalle, abierto: false, onCerrar: vi.fn(), onCambio: vi.fn(), onRevisar: vi.fn(), onElegir: vi.fn(), ahora: AHORA };
  const { rerender } = render(<ClientePanel {...props} />, { wrapper: MemoryRouter });
  return { ...props, rerender: (cambios) => rerender(<ClientePanel {...props} {...cambios} />) };
}

beforeEach(() => {
  perms.granted = ['whatsapp.vincular', 'clientes.crear'];
  existentes = [];
  sugerencias = { clientes: [], documentos: [], emails: [], alta_pendiente: null };
  alta = CREADO;
  vinculo = {};
  for (const m of [api.get, api.post, api.put, api.delete]) m.mockReset();
  api.get.mockImplementation((url) => {
    if (url === '/whatsapp/chats/1/productos') return Promise.resolve({ data: { items: [] } });
    if (url === '/whatsapp/clientes') return Promise.resolve({ data: [{ cust_id: 48213, cust_name: 'Electricidad Quiroga SRL' }] });
    if (url === '/whatsapp/chats/1/suggested-customers') return Promise.resolve({ data: [] });
    if (url === '/whatsapp/chats/1/alta') return responder(sugerencias);
    if (url === '/clientes/alta/padron') return Promise.resolve({ data: { documento: '30111222', personas: [], motivo: 'ARCA no tiene datos' } });
    if (url === '/clientes/alta/opciones') return Promise.resolve({ data: OPCIONES });
    if (url === '/clientes/alta/buscar') return Promise.resolve({ data: { documento: '30111222', existentes, alta_pendiente: false } });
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

  it('a create left to GBP reloads the chat, so its state is shown', async () => {
    alta = errorHttp(503, { codigo: 'gbp_incierto', detail: 'No se pudo confirmar el alta en GBP.' });
    const user = userEvent.setup();
    const { onCambio } = panel();
    await crear(user);
    await screen.findByRole('button', { name: 'Revisar en GBP' });
    expect(onCambio).toHaveBeenCalledTimes(1);
  });

  describe('one create at a time per chat', () => {
    it('shows everybody who is creating it, also after a reload, and offers no other', () => {
      panel({}, { alta_pendiente: EN_CURSO });
      expect(screen.getByText(/Carla Prueba está creando el cliente de este chat \(DNI 30111222\)/)).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Crear cliente' })).toBeNull();
      expect(screen.queryByRole('button', { name: 'Revisar en GBP' })).toBeNull();
    });

    it('left to GBP: says so, and anyone who creates customers can check it there', async () => {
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
      panel({}, { alta_pendiente: POR_CONFIRMAR });
      expect(screen.getByText(/Carla Prueba creó el cliente de este chat.*falta que GBP lo confirme/)).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Crear cliente' })).toBeNull();
      await user.click(screen.getByRole('button', { name: 'Revisar en GBP' }));
      await user.click(await screen.findByRole('button', { name: 'Vincular N° 90001' }));
      expect(await screen.findByText(/Vinculado a Martín Prueba/)).toBeInTheDocument();
      expect(llamadas('/clientes/alta')).toEqual([]);
    });

    it('without clientes.crear it only tells the state', () => {
      perms.granted = ['whatsapp.vincular'];
      panel({}, { alta_pendiente: POR_CONFIRMAR });
      expect(screen.getByText(/Carla Prueba creó el cliente/)).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Revisar en GBP' })).toBeNull();
    });

    it('started by someone else since the panel loaded: the window closes and the chat is asked again', async () => {
      sugerencias = { ...sugerencias, alta_pendiente: EN_CURSO };
      const user = userEvent.setup();
      const { onCambio } = panel();
      await user.click(screen.getByRole('button', { name: 'Crear cliente' }));
      await waitFor(() => expect(onCambio).toHaveBeenCalledTimes(1));
      expect(screen.queryByRole('heading', TITULO)).toBeNull();
    });

    it('the same document at once: keeps the window, says so and reloads the chat', async () => {
      alta = errorHttp(409, { codigo: 'alta_en_curso', detail: 'Otro usuario está dando de alta este documento' });
      const user = userEvent.setup();
      const { onCambio } = panel();
      await crear(user);
      expect(await screen.findByRole('alert')).toHaveTextContent('Otro usuario está dando de alta este documento');
      expect(screen.getByRole('heading', TITULO)).toBeInTheDocument();
      expect(onCambio).toHaveBeenCalledTimes(1);
    });

    it.each(['chat_con_alta_pendiente', 'chat_ya_vinculado'])('refused with %s: closes, says why and reloads', async (codigo) => {
      alta = errorHttp(409, { codigo, detail: 'Carla Prueba está creando el cliente de este chat. No se creó otro.' });
      const user = userEvent.setup();
      const { onCambio } = panel();
      await crear(user);
      expect(await screen.findByRole('alert')).toHaveTextContent('Carla Prueba está creando');
      expect(screen.queryByRole('heading', TITULO)).toBeNull();
      expect(onCambio).toHaveBeenCalledTimes(1);
    });
  });

  describe('a create that ends later', () => {
    beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
    afterEach(() => vi.useRealTimers());
    const pasan = (ms) => act(() => vi.advanceTimersByTimeAsync(ms));
    const pendiente = () => {
      const props = panel({}, { alta_pendiente: POR_CONFIRMAR });
      return { ...props, termina: (chat = {}) => props.rerender({ detalle: { ...props.detalle, alta_pendiente: null, chat: { ...props.detalle.chat, ...chat } } }) };
    };

    it('asks for the chat until it ends, and shows the customer once it is linked', async () => {
      const { onCambio, onRevisar, termina } = pendiente();
      await pasan(30_000);
      expect(onRevisar).toHaveBeenCalledTimes(1);
      termina({ cust_id: 90001, cliente: 'Martín Prueba', estado: 'vinculado' });
      expect(screen.getByRole('heading', { name: 'Martín Prueba' })).toBeInTheDocument();
      expect(screen.queryByText(/se vincula solo/)).toBeNull();
      await pasan(120_000);
      expect(onRevisar).toHaveBeenCalledTimes(1);
      expect(onCambio).not.toHaveBeenCalled(); // the inbox list is told by itself
      expect(screen.queryByRole('button', { name: 'Vincular N° 90001' })).toBeNull();
    });

    it('confirmed but still not linked: offers "Vincular"', async () => {
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      const { termina } = pendiente();
      existentes = [{ cust_id: 90001, nombre: 'Martín Prueba', documento: '30111222' }];
      termina();
      const vincular = await screen.findByRole('button', { name: 'Vincular N° 90001' });
      expect(screen.queryByRole('button', { name: 'Crear cliente' })).toBeNull();
      await user.click(vincular);
      expect(await screen.findByText(/Vinculado a Martín Prueba/)).toBeInTheDocument();
      expect(llamadas('/clientes/alta')).toEqual([]);
    });

    it('ended while the window was open: "Vincular" is offered when it closes', async () => {
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      const props = panel();
      await abrir(user);
      props.rerender({ detalle: { ...props.detalle, alta_pendiente: POR_CONFIRMAR } });
      props.rerender({});
      existentes = [{ cust_id: 90001, nombre: 'Martín Prueba', documento: '30111222' }];
      await user.click(within(await ventana()).getByRole('button', { name: 'Cerrar' }));
      expect(await screen.findByRole('button', { name: 'Vincular N° 90001' })).toBeInTheDocument();
    });

    it('asks again how it ended when that answer fails', async () => {
      const previo = api.get.getMockImplementation();
      let caido = true;
      api.get.mockImplementation((url, config) =>
        url === '/clientes/alta/buscar' && caido ? Promise.reject(errorHttp(500, {})) : previo(url, config),
      );
      existentes = [{ cust_id: 90001, nombre: 'Martín Prueba', documento: '30111222' }];
      const { termina } = pendiente();
      termina();
      await pasan(1_000);
      expect(screen.queryByRole('button', { name: 'Vincular N° 90001' })).toBeNull();
      caido = false;
      await pasan(30_000);
      expect(screen.getByRole('button', { name: 'Vincular N° 90001' })).toBeInTheDocument();
    });

    it('never made in GBP: says so and lets create it again', async () => {
      const { termina } = pendiente();
      termina();
      expect(await screen.findByText(/El cliente no se creó/)).toBeInTheDocument();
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
