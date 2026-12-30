/**
 * Customer panel of the WhatsApp inbox (WAHA bandeja B4, artboard 01 right pane): a linked chat shows the customer,
 * its contacts and vendedor, its history and calls (each with its permission), other chats and Desvincular;
 * an unlinked one shows the customer search, Prospecto, Descartar and Marcar como interno. Invented data.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import userEvent from '@testing-library/user-event';
import api from '../../services/api';
import ClientePanel from './ClientePanel';
import { olvidarLegajos } from '../rrhh/legajosPorVendedor';

vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));
vi.mock('../../hooks/useDebounce', () => ({ useDebounce: (v) => v }));
const perms = vi.hoisted(() => ({ granted: [] }));
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => perms.granted.includes(code) }),
}));

const AHORA = new Date('2026-12-03T15:00:00Z');
const chat = (extra) => ({
  chat_id: 1,
  telefono: '5491155550142',
  nombre: 'Martín',
  phone_id: 1,
  linea: 'Ventas general',
  estado: 'pendiente',
  volvio_a_escribir: false,
  ultimo_mensaje: '2026-12-03T13:42:00Z',
  cust_id: null,
  cliente: null,
  vendedor: { sm_id: null, nombre: null, fuente: null },
  ...extra,
});
const VINCULADO = {
  chat: chat({ estado: 'vinculado', cust_id: 48213, cliente: 'Electricidad Quiroga SRL' }),
  cliente: {
    telefonos: [{ id: null, valor: '011 5555-0877', fuente: 'gbp' }],
    emails: [{ id: 3, valor: 'compras@quiroga.test', fuente: 'manual' }],
    vendedor: { sm_id: 30, nombre: 'Carla Méndez', fuente: 'gbp', gbp_sm_id: 30, gbp_nombre: 'Carla Méndez', asignable: false },
  },
  otros_chats: [chat({ chat_id: 7, telefono: '5491155550999', nombre: 'Seba', linea: 'Beto', cust_id: 48213, cliente: 'Electricidad Quiroga SRL' })],
};
const PRODUCTO = {
  item_id: 456,
  codigo: 'ARCHER-AX55',
  descripcion: 'ROUTER ARCHER AX55',
  precio_lista_ml: 129900,
  stock: 3,
  mlas: ['MLA1100000001'],
  menciones: 1,
  ultima_mencion: '2026-12-03T13:00:00Z',
};
const SIN_VINCULAR = { chat: chat(), cliente: null, otros_chats: [] };
function panel(detalle, extra = {}) {
  const props = { detalle, abierto: false, onCerrar: vi.fn(), onCambio: vi.fn(), onElegir: vi.fn(), ahora: AHORA, ...extra };
  render(<ClientePanel {...props} />, { wrapper: MemoryRouter });
  return props;
}

beforeEach(() => {
  perms.granted = ['whatsapp.vincular'];
  for (const m of [api.get, api.post, api.put, api.delete]) m.mockReset();
  api.get.mockImplementation((url) => {
    if (url === '/whatsapp/chats/1/history') return Promise.resolve({ data: { generic: false, sources: [] } });
    if (url === '/ml-metricas/board/clientes/llamadas') return Promise.resolve({ data: { llamadas: [], ultimo_contacto: null, dias_sin_contacto: null } });
    if (url === '/whatsapp/chats/1/productos') return Promise.resolve({ data: { items: [PRODUCTO] } });
    if (url === '/whatsapp/chats/1/suggested-customers') return Promise.resolve({ data: [] });
    if (url === '/whatsapp/clientes') return Promise.resolve({ data: [{ cust_id: 48213, cust_name: 'Electricidad Quiroga SRL' }] });
    return Promise.reject(new Error(url));
  });
  api.post.mockResolvedValue({ data: {} });
  api.put.mockResolvedValue({ data: {} });
  api.delete.mockResolvedValue({ data: {} });
});

describe('ClientePanel', () => {
  it('shows the linked customer, its contacts and vendedor, and its other chats', async () => {
    const { onElegir } = panel(VINCULADO);
    const aside = screen.getByRole('complementary', { name: 'Cliente' });
    expect(within(aside).getByRole('heading', { name: 'Electricidad Quiroga SRL' })).toBeInTheDocument();
    expect(aside).toHaveTextContent('Cód. 48213');
    expect(within(aside).getByText('011 5555-0877')).toBeInTheDocument();
    expect(within(aside).getByText('compras@quiroga.test')).toBeInTheDocument();
    expect(aside).toHaveTextContent('Carla Méndez');
    await userEvent.click(within(aside).getByRole('button', { name: /5555-0999/ }));
    expect(onElegir).toHaveBeenCalledWith(7);
  });

  it('there is no "Crear en Odoo" in a familiar chat: nothing of it goes to Odoo', () => {
    perms.granted = ['whatsapp.vincular', 'odoo.calendario_tareas', 'clientes.ver'];
    panel({ ...VINCULADO, familiar: true });
    expect(screen.queryByRole('button', { name: 'Crear en Odoo' })).not.toBeInTheDocument();
    cleanup();

    panel({ ...SIN_VINCULAR, familiar: true });
    expect(screen.queryByRole('button', { name: 'Crear en Odoo' })).not.toBeInTheDocument();
  });

  it('Escape in the Odoo dialog closes the dialog, not the WhatsApp sheet', async () => {
    const user = userEvent.setup();
    perms.granted = ['whatsapp.vincular', 'odoo.calendario_tareas'];
    const props = panel(VINCULADO, { hoja: true, abierto: true });
    await user.click(screen.getByRole('button', { name: 'Crear en Odoo' }));
    await screen.findByRole('dialog', { name: 'Crear en Odoo' });
    await user.keyboard('{Escape}');

    expect(screen.queryByRole('dialog', { name: 'Crear en Odoo' })).not.toBeInTheDocument();
    expect(props.onCerrar).not.toHaveBeenCalled();
  });

  it('there is no "Crear en Odoo" without odoo.calendario_tareas', () => {
    panel(VINCULADO);
    expect(screen.queryByRole('button', { name: 'Crear en Odoo' })).not.toBeInTheDocument();
  });

  it('"Crear en Odoo" creates a task tied to the chat customer, with the chat link', async () => {
    const user = userEvent.setup();
    perms.granted = ['whatsapp.vincular', 'odoo.calendario_tareas', 'clientes.ver'];
    const get = api.get.getMockImplementation();
    api.get.mockImplementation((url) =>
      url === '/odoo/tareas/proyectos' ? Promise.resolve({ data: [{ id: 3, nombre: 'Ventas', mis_abiertas: 0 }] }) : get(url),
    );
    panel(VINCULADO);
    await user.click(screen.getByRole('button', { name: 'Crear en Odoo' }));
    const dialogo = await screen.findByRole('dialog', { name: 'Crear en Odoo' });
    expect(within(dialogo).getByLabelText('Título')).toHaveValue('Seguir a Electricidad Quiroga SRL');
    await user.selectOptions(await within(dialogo).findByLabelText('Proyecto'), '3');
    await user.click(within(dialogo).getByRole('button', { name: 'Crear tarea' }));

    expect(api.post).toHaveBeenCalledWith('/odoo/tareas', {
      proyecto_id: 3,
      nombre: 'Seguir a Electricidad Quiroga SRL',
      asignados: [1],
      descripcion: `Chat de WhatsApp con Electricidad Quiroga SRL (Ventas general)\nAbrir en Pricing: ${window.location.origin}/whatsapp?chat=1`,
      cust_id: 48213,
      ref: '/whatsapp?chat=1',
    });
  });

  it("the customer's vendedor opens their legajo (with rrhh.gestionar, when it hangs from one)", async () => {
    olvidarLegajos();
    perms.granted = ['whatsapp.vincular', 'rrhh.gestionar'];
    const get = api.get.getMockImplementation();
    api.get.mockImplementation((url) =>
      url === '/rrhh/unificacion/opciones'
        ? Promise.resolve({
            data: {
              vendedores: [{ sm_id: 30, nombre: 'MENDEZ CARLA', legajo: { empleado_id: 8, legajo: '0008', nombre: 'Méndez, Carla' } }],
              whatsapp: [],
              anura: [],
            },
          })
        : get(url),
    );
    render(
      <MemoryRouter>
        <ClientePanel detalle={VINCULADO} abierto={false} onCerrar={vi.fn()} onCambio={vi.fn()} onElegir={vi.fn()} ahora={AHORA} />
      </MemoryRouter>,
    );

    expect(await screen.findByRole('link', { name: 'Carla Méndez' })).toHaveAttribute('href', '/rrhh/empleados?empleado=8');
  });

  it('shows the history and the calls each with its own permission', async () => {
    const previo = api.get.getMockImplementation();
    panel(VINCULADO);
    await waitFor(() => expect(api.get).toHaveBeenCalledWith('/whatsapp/chats/1/history'));
    expect(screen.queryByRole('heading', { name: /Historial/ })).not.toBeInTheDocument();
    expect(api.get).not.toHaveBeenCalledWith('/ml-metricas/board/clientes/llamadas', expect.anything());
    cleanup();

    perms.granted = ['ventas_fuera.ver_metricas_pdf'];
    const page = { rows: [], count: 0, total: 0, purchases: 0, last_purchase: null };
    api.get.mockImplementation((url) => {
      if (url === '/whatsapp/chats/1/history') return Promise.resolve({ data: { generic: false, sources: ['guarantees'] } });
      if (url === '/whatsapp/chats/1/history/guarantees') return Promise.resolve({ data: page });
      return previo(url);
    });
    panel(VINCULADO);
    expect(await screen.findByRole('heading', { name: 'Historial · últimos 12 meses' })).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledWith('/ml-metricas/board/clientes/llamadas', expect.anything());
  });

  it('asks no history for a chat without a customer, and says why a shared number has none', async () => {
    panel(SIN_VINCULAR);
    expect(api.get).not.toHaveBeenCalledWith('/whatsapp/chats/1/history');
    cleanup();
    const previo = api.get.getMockImplementation();
    api.get.mockImplementation((url) =>
      url === '/whatsapp/chats/1/history' ? Promise.resolve({ data: { generic: true, sources: [] } }) : previo(url),
    );
    panel(VINCULADO);
    expect(await screen.findByText(/lo comparten muchas personas/)).toBeInTheDocument();
  });

  it('says that the history did not load and asks it again', async () => {
    const previo = api.get.getMockImplementation();
    let falla = true;
    api.get.mockImplementation((url) => (url === '/whatsapp/chats/1/history' && falla ? Promise.reject(new Error('x')) : previo(url)));
    panel(VINCULADO);
    expect(await screen.findByText('No se pudo cargar el historial.')).toBeInTheDocument();
    falla = false;
    await userEvent.click(screen.getByRole('button', { name: 'Reintentar' }));
    await waitFor(() => expect(screen.queryByText('No se pudo cargar el historial.')).not.toBeInTheDocument());
  });

  it('links the customer to his ficha in Clientes only with clientes.ver', () => {
    perms.granted = ['whatsapp.vincular', 'clientes.ver'];
    const { unmount } = render(<ClientePanel detalle={VINCULADO} abierto onCerrar={vi.fn()} onCambio={vi.fn()} onElegir={vi.fn()} ahora={AHORA} />, {
      wrapper: MemoryRouter,
    });
    expect(screen.getByRole('link', { name: 'Ver ficha de Electricidad Quiroga SRL' })).toHaveAttribute('href', '/clientes?cliente=48213');
    unmount();
    perms.granted = ['whatsapp.vincular'];
    panel(VINCULADO);
    expect(screen.queryByRole('link', { name: /Ver ficha/ })).not.toBeInTheDocument();
  });

  it('unlinks the chat and reloads', async () => {
    const { onCambio } = panel(VINCULADO);
    await userEvent.click(screen.getByRole('button', { name: 'Desvincular' }));
    expect(api.delete).toHaveBeenCalledWith('/whatsapp/chats/1/vinculo');
    await waitFor(() => expect(onCambio).toHaveBeenCalled());
    expect(screen.getByRole('status')).toHaveTextContent('Chat desvinculado');
  });

  it('links an unlinked chat to the customer found, or marks it prospect, discarded or internal', async () => {
    perms.granted = ['whatsapp.vincular', 'whatsapp.config'];
    const user = userEvent.setup();
    const { onCambio } = panel(SIN_VINCULAR);
    await user.type(screen.getByRole('searchbox', { name: /Buscar cliente/ }), 'quiroga');
    await user.click(await screen.findByRole('button', { name: /Elegir 48213/ }));
    expect(api.post).toHaveBeenCalledWith('/whatsapp/chats/1/vincular', { cust_id: 48213 });
    await user.click(await screen.findByRole('button', { name: 'Deshacer' }));
    expect(api.delete).toHaveBeenCalledWith('/whatsapp/chats/1/vinculo', { params: { quitar_contacto: true } });
    expect(await screen.findByRole('status')).toHaveTextContent('Vínculo deshecho');
    await user.click(screen.getByRole('button', { name: 'Prospecto' }));
    expect(api.put).toHaveBeenCalledWith('/whatsapp/chats/1/estado', { estado: 'prospecto' });
    await user.click(screen.getByRole('button', { name: 'Descartar' }));
    expect(api.put).toHaveBeenCalledWith('/whatsapp/chats/1/estado', { estado: 'no_cliente' });
    await user.click(screen.getByRole('button', { name: 'Marcar como interno' }));
    expect(api.post).toHaveBeenCalledWith('/whatsapp/chats/1/interno', {});
    await waitFor(() => expect(onCambio).toHaveBeenCalledTimes(5));
  });

  it('suggests the customer the chat matches and links it only when picked', async () => {
    const previo = api.get.getMockImplementation();
    api.get.mockImplementation((url) =>
      url === '/whatsapp/chats/1/suggested-customers'
        ? Promise.resolve({ data: [{ cust_id: 310, cust_name: 'GOMEZ ANA', por: [{ dato: 'CUIT', valor: '20123456786' }] }] })
        : previo(url),
    );
    panel(SIN_VINCULAR);
    const sugerido = await screen.findByRole('region', { name: 'Puede ser este cliente' });
    expect(sugerido).toHaveTextContent('Coincide por CUIT 20123456786');
    expect(api.post).not.toHaveBeenCalled();
    await userEvent.click(within(sugerido).getByRole('button', { name: 'Elegir 310 GOMEZ ANA, sugerido' }));
    expect(api.post).toHaveBeenCalledWith('/whatsapp/chats/1/vincular', { cust_id: 310 });
  });

  it('offers to bring a discarded chat back, and hides "Marcar como interno" without whatsapp.config', async () => {
    panel({ ...SIN_VINCULAR, chat: chat({ estado: 'no_cliente' }) });
    expect(screen.queryByRole('button', { name: 'Marcar como interno' })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Volver a Por vincular' }));
    expect(api.put).toHaveBeenCalledWith('/whatsapp/chats/1/estado', { estado: 'pendiente' });
  });

  it('shows no linking actions without whatsapp.vincular, nor for an internal number', () => {
    perms.granted = [];
    const { unmount } = render(<ClientePanel detalle={SIN_VINCULAR} onCerrar={vi.fn()} onCambio={vi.fn()} onElegir={vi.fn()} ahora={AHORA} />);
    expect(screen.queryByRole('searchbox')).not.toBeInTheDocument();
    expect(screen.getByText('Sin vincular a un cliente.')).toBeInTheDocument();
    unmount();
    perms.granted = ['whatsapp.vincular'];
    panel({ ...SIN_VINCULAR, chat: chat({ estado: 'interno' }) });
    expect(screen.queryByRole('button', { name: 'Prospecto' })).not.toBeInTheDocument();
    expect(screen.getByText(/Es un número interno/)).toBeInTheDocument();
  });

  it('shows the API reason when a change is refused', async () => {
    api.put.mockRejectedValue({ response: { data: { error: { message: 'El chat cambió mientras tanto' } } } });
    const { onCambio } = panel(SIN_VINCULAR);
    await userEvent.click(screen.getByRole('button', { name: 'Prospecto' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('El chat cambió mientras tanto');
    expect(onCambio).not.toHaveBeenCalled();
  });

  it("shows the products the chat mentions to whoever reads the chat, without productos.ver, linked or not, also in the phone sheet", async () => {
    // Owner 2026-12-11: sellers need no product permission; only the Tienda link needs productos.ver_tienda.
    perms.granted = [];
    panel(VINCULADO);
    const sinTienda = await screen.findByRole('region', { name: 'Productos mencionados' });
    expect(api.get).toHaveBeenCalledWith('/whatsapp/chats/1/productos');
    expect(within(sinTienda).getByText('ROUTER ARCHER AX55')).toBeInTheDocument();
    expect(within(sinTienda).queryByRole('link')).not.toBeInTheDocument();
    cleanup();

    perms.granted = ['productos.ver_tienda'];
    panel(SIN_VINCULAR);
    const seccion = await screen.findByRole('region', { name: 'Productos mencionados' });
    expect(within(seccion).getByRole('link', { name: 'ROUTER ARCHER AX55' })).toHaveAttribute('href', '/tienda?search=ARCHER-AX55');
    cleanup();

    panel(VINCULADO, { hoja: true, abierto: true });
    expect(await screen.findByRole('region', { name: 'Productos mencionados' })).toBeInTheDocument();
  });
});
