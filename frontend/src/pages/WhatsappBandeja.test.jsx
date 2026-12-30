/**
 * WhatsApp inbox (WAHA bandeja B3, artboard 01): the chat list with line tabs, search and filters with counts, and the
 * selected conversation (day rules, quotes, media cards, edited and deleted marks, ticks, older pages) with the
 * reply box (shown only when the user may answer; see WhatsappBandeja.redactor.test.jsx). Invented numbers and names.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Link, MemoryRouter, useLocation } from 'react-router-dom';
import api from '../services/api';
import WhatsappBandeja from './WhatsappBandeja';
import { useChatDrafts } from '../store/whatsappDraftsStore';

vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));
vi.mock('../services/api', () => ({ default: { get: vi.fn(), put: vi.fn(async () => ({ data: null })) } }));
vi.mock('../hooks/useDebounce', () => ({ useDebounce: (v) => v }));
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => false }) }));

const chat = (extra) => ({
  telefono: '5491155550142',
  nombre: 'Martín',
  phone_id: 1,
  linea: 'Ventas general',
  estado: 'pendiente',
  volvio_a_escribir: false,
  ultimo_mensaje: '2026-12-03T13:42:00Z',
  sin_responder_desde: null,
  ultimo: { de_mi: false, tipo: 'chat', texto: 'Hola', tiene_media: false, eliminado: false },
  cust_id: null,
  cliente: null,
  vendedor: { sm_id: null, nombre: null, fuente: null },
  ...extra,
});
const CHATS = [
  chat({
    chat_id: 1,
    estado: 'vinculado',
    cust_id: 100,
    cliente: 'Electricidad Quiroga SRL',
    sin_responder_desde: '2026-12-03T13:00:00Z',
    vendedor: { sm_id: 30, nombre: 'Carla Méndez', fuente: 'gbp' },
  }),
  chat({
    chat_id: 2,
    telefono: '5491155550718',
    nombre: null,
    volvio_a_escribir: true,
    ultimo: { de_mi: false, tipo: 'image', texto: null, tiene_media: true, eliminado: false },
  }),
];
const LISTA = {
  items: CHATS,
  total: 3,
  conteos: { todos: 3, mios: 1, sin_responder: 1, por_vincular: 2, internos: 0 },
  lineas: [
    { phone_id: 1, linea: 'Ventas general' },
    { phone_id: 2, linea: 'Beto' },
  ],
};
const DETALLE = { chat: CHATS[0], cliente: null, otros_chats: [] };
const mensaje = (extra) => ({
  de_mi: false,
  tipo: 'chat',
  texto: null,
  ack: null,
  tiene_media: false,
  media_tipo: null,
  media_bytes: null,
  editado: false,
  eliminado: false,
  cita: null,
  ...extra,
});
const MENSAJES = [
  mensaje({ id: 10, ts: '2026-11-27T19:05:00Z', texto: '¿Me pasás la factura? Está en https://tienda.test/f/12.' }),
  mensaje({ id: 11, ts: '2026-11-27T19:12:00Z', de_mi: true, ack: 3, tipo: 'document', tiene_media: true, media_tipo: 'application/pdf', media_bytes: 188416, texto: 'Ahí va' }),
  mensaje({ id: 12, ts: '2026-11-27T19:14:00Z', texto: 'Gracias', cita: { de_mi: true, texto: 'Ahí va' }, editado: true }),
  mensaje({ id: 13, ts: '2026-11-27T19:20:00Z', eliminado: true }),
];
const ANTERIORES = [mensaje({ id: 5, ts: '2026-11-20T15:00:00Z', texto: 'Primer mensaje' })];

function respuestas({ hayMas = false } = {}) {
  api.get.mockImplementation((url, config) => {
    if (url === '/whatsapp/chats') {
      if (config.params.offset > 0) return Promise.resolve({ data: { ...LISTA, items: [chat({ chat_id: 3, nombre: 'Tercero' })] } });
      return Promise.resolve({ data: LISTA });
    }
    if (url === '/whatsapp/chats/1') return Promise.resolve({ data: DETALLE });
    if (url === '/whatsapp/chats/1/mensajes') {
      const data = config.params.antes_de ? { items: ANTERIORES, hay_mas: false } : { items: MENSAJES, hay_mas: hayMas };
      return Promise.resolve({ data });
    }
    return Promise.reject(new Error(url));
  });
}

const pedidosLista = () => api.get.mock.calls.filter(([url]) => url === '/whatsapp/chats').map(([, c]) => c.params);

beforeEach(() => {
  useChatDrafts.setState({ chats: {} }); // what is written stays with its chat, also between tests
  api.get.mockReset();
  respuestas();
});

describe('WhatsappBandeja', () => {
  it('lists the chats with state, waiting time, vendedor and the filter counts', async () => {
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    const lista = await screen.findByRole('region', { name: 'Chats' });
    const fila = await within(lista).findByRole('button', { name: /Electricidad Quiroga SRL/ });
    expect(fila).toHaveTextContent('Martín · +54 9 11 5555-0142');
    expect(fila).toHaveTextContent('Vinculado');
    expect(fila).toHaveTextContent('Carla MéndezGBP');
    const otra = within(lista).getByRole('button', { name: /\+54 9 11 5555-0718/ });
    expect(otra).toHaveTextContent('Sin nombre de contacto');
    expect(otra).toHaveTextContent('Volvió a escribir');
    expect(otra).toHaveTextContent('Imagen');
    expect(otra).toHaveTextContent('Sin asignar');
    expect(screen.getByRole('button', { name: /Por vincular\s*2/ })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Todas', selected: true })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Ver más (2 de 3)' })).toBeInTheDocument();
  });

  it('filters by line, filter and search, and loads the next page', async () => {
    const user = userEvent.setup();
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    await screen.findByRole('button', { name: /Electricidad Quiroga SRL/ });
    await user.click(screen.getByRole('tab', { name: 'Beto' }));
    await user.click(screen.getByRole('button', { name: /Sin responder/ }));
    await user.type(screen.getByRole('searchbox', { name: /Buscar/ }), 'quiroga');
    await waitFor(() => expect(pedidosLista().at(-1)).toEqual({ limit: 50, offset: 0, phone_id: 2, filtro: 'sin_responder', q: 'quiroga' }));
    await user.click(screen.getByRole('button', { name: /Sin responder/ }));
    await waitFor(() => expect(pedidosLista().at(-1).filtro).toBeUndefined());
    await user.click(screen.getByRole('button', { name: /Ver más/ }));
    expect(await screen.findByRole('button', { name: /Tercero/ })).toBeInTheDocument();
  });

  it('hides "Míos" when the user is no GBP vendedor', async () => {
    api.get.mockImplementation(() => Promise.resolve({ data: { ...LISTA, conteos: { ...LISTA.conteos, mios: null } } }));
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    await screen.findByRole('button', { name: /Electricidad Quiroga SRL/ });
    expect(screen.queryByRole('button', { name: /Míos/ })).not.toBeInTheDocument();
  });

  it('opens a conversation with day rules, quotes, media, edited, deleted and ticks; no reply box without permission', async () => {
    const user = userEvent.setup();
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    expect(await screen.findByText('Elegí un chat para ver la conversación')).toBeInTheDocument();
    await user.click(await screen.findByRole('button', { name: /Electricidad Quiroga SRL/ }));
    const conv = await screen.findByRole('region', { name: 'Conversación' });
    expect(await within(conv).findByRole('heading', { name: 'Martín · Electricidad Quiroga SRL' })).toBeInTheDocument();
    expect(within(conv).getByText(/de noviembre/)).toBeInTheDocument();
    expect(within(conv).getByText('Documento PDF')).toBeInTheDocument();
    expect(within(conv).getByText('184 KB')).toBeInTheDocument();
    expect(within(conv).getByLabelText('Leído')).toBeInTheDocument();
    expect(within(conv).getByText('Vos')).toBeInTheDocument();
    expect(within(conv).getByText('Editado')).toBeInTheDocument();
    expect(within(conv).getByText('Mensaje eliminado')).toBeInTheDocument();
    const enlace = within(conv).getByRole('link', { name: 'https://tienda.test/f/12' });
    expect(enlace).toHaveAttribute('href', 'https://tienda.test/f/12');
    expect(enlace).toHaveAttribute('target', '_blank');
    expect(enlace).toHaveAttribute('rel', 'noopener noreferrer');
    const escribir = vi.fn().mockResolvedValue();
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: escribir }, configurable: true });
    await user.click(within(conv).getByRole('button', { name: 'Copiar enlace https://tienda.test/f/12' }));
    expect(escribir).toHaveBeenCalledWith('https://tienda.test/f/12');
    expect(await within(conv).findByRole('button', { name: 'Enlace copiado' })).toBeInTheDocument();
    // No `puede_responder` in the chat detail: the reply box gives way to a note (reply box: .redactor.test.jsx).
    expect(within(conv).queryByRole('textbox', { name: 'Responder' })).not.toBeInTheDocument();
    expect(within(conv).getByText('No podés responder desde esta línea.')).toBeInTheDocument();
  });

  it('brings older messages before the first one', async () => {
    respuestas({ hayMas: true });
    const user = userEvent.setup();
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    await user.click(await screen.findByRole('button', { name: /Electricidad Quiroga SRL/ }));
    await user.click(await screen.findByRole('button', { name: 'Ver mensajes anteriores' }));
    expect(await screen.findByText('Primer mensaje')).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledWith('/whatsapp/chats/1/mensajes', { params: { limit: 50, antes_de: 10 } });
    expect(screen.queryByRole('button', { name: 'Ver mensajes anteriores' })).not.toBeInTheDocument();
  });

  it('shows the API reason when a chat cannot be opened', async () => {
    api.get.mockImplementation((url) =>
      url === '/whatsapp/chats'
        ? Promise.resolve({ data: LISTA })
        : Promise.reject({ response: { data: { error: { message: 'Chat no encontrado' } } } }),
    );
    const user = userEvent.setup();
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    await user.click(await screen.findByRole('button', { name: /Electricidad Quiroga SRL/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Chat no encontrado');
  });

  // metricas-fuera-ranking-clientes L2: the Clientes ranking links a customer to its chat (`/whatsapp?chat=<id>`).
  it('opens the chat the link names and drops the link from the address', async () => {
    function Ubicacion() {
      return <output aria-label="ubicacion">{useLocation().search}</output>;
    }
    render(
      <MemoryRouter initialEntries={['/whatsapp?chat=1']}>
        <WhatsappBandeja />
        <Ubicacion />
      </MemoryRouter>,
    );
    const conv = await screen.findByRole('region', { name: 'Conversación' });
    expect(await within(conv).findByRole('heading', { name: 'Martín · Electricidad Quiroga SRL' })).toBeInTheDocument();
    expect(screen.queryByText('Elegí un chat para ver la conversación')).toBeNull();
    // Back to the list and reloading does not open it again.
    expect(screen.getByLabelText('ubicacion')).not.toHaveTextContent('chat=');
  });

  it('opens the chat of a link followed with the inbox already open (the top bar)', async () => {
    const user = userEvent.setup();
    render(
      <MemoryRouter initialEntries={['/whatsapp']}>
        <Link to="/whatsapp?chat=1">Aviso</Link>
        <WhatsappBandeja />
      </MemoryRouter>,
    );
    await screen.findByText('Elegí un chat para ver la conversación');
    await user.click(screen.getByRole('link', { name: 'Aviso' }));
    const conv = await screen.findByRole('region', { name: 'Conversación' });
    expect(await within(conv).findByRole('heading', { name: 'Martín · Electricidad Quiroga SRL' })).toBeInTheDocument();
  });

  // Inicio → Mis pendientes links its count to the inbox already filtered (`/whatsapp?filtro=sin_responder`).
  it('starts on the filter the link names, drops it from the address, and ignores an unknown one', async () => {
    function Ubicacion() {
      return <output aria-label="ubicacion">{useLocation().search}</output>;
    }
    const { unmount } = render(
      <MemoryRouter initialEntries={['/whatsapp?filtro=sin_responder']}>
        <WhatsappBandeja />
        <Ubicacion />
      </MemoryRouter>,
    );
    await screen.findByRole('button', { name: /Electricidad Quiroga SRL/ });
    expect(pedidosLista()).toEqual([{ limit: 50, offset: 0, filtro: 'sin_responder' }]);
    expect(screen.getByRole('button', { name: /Sin responder/ })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByLabelText('ubicacion')).not.toHaveTextContent('filtro=');
    unmount();

    api.get.mockClear();
    render(
      <MemoryRouter initialEntries={['/whatsapp?filtro=cualquiera']}>
        <WhatsappBandeja />
      </MemoryRouter>,
    );
    await screen.findByRole('button', { name: /Electricidad Quiroga SRL/ });
    expect(pedidosLista()[0].filtro).toBeUndefined();
  });

  it("a linked chat the user may not read says so, like any chat that cannot be opened", async () => {
    api.get.mockImplementation((url) =>
      url === '/whatsapp/chats'
        ? Promise.resolve({ data: LISTA })
        : Promise.reject({ response: { data: { error: { message: 'Chat no encontrado' } } } }),
    );
    render(
      <MemoryRouter initialEntries={['/whatsapp?chat=99']}>
        <WhatsappBandeja />
      </MemoryRouter>,
    );
    expect(await screen.findByRole('alert')).toHaveTextContent('Chat no encontrado');
  });

  it('drops a "Ver más" page that arrives after the filter changed', async () => {
    let soltar;
    api.get.mockImplementation((url, config) => {
      if (url === '/whatsapp/vinculacion') return Promise.resolve({ data: [] });
      if (config.params.offset > 0) return new Promise((resolve) => (soltar = () => resolve({ data: { ...LISTA, items: [chat({ chat_id: 9, nombre: 'Tarde' })] } })));
      return Promise.resolve({ data: LISTA });
    });
    const user = userEvent.setup();
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    await user.click(await screen.findByRole('button', { name: /Ver más/ }));
    await user.click(screen.getByRole('button', { name: /Internos/ }));
    await waitFor(() => expect(pedidosLista().at(-1).filtro).toBe('internos'));
    soltar();
    await waitFor(() => expect(screen.getByRole('button', { name: /Internos/ })).toHaveAttribute('aria-pressed', 'true'));
    expect(screen.queryByRole('button', { name: /Tarde/ })).not.toBeInTheDocument();
  });

  it("opens the chat customer panel, a drawer behind 'Ver cliente' on narrow screens", async () => {
    const user = userEvent.setup();
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    await user.click(await screen.findByRole('button', { name: /Electricidad Quiroga SRL/ }));
    const aside = await screen.findByRole('complementary', { name: 'Cliente' });
    expect(within(aside).getByText('Cód. 100')).toBeInTheDocument();
    const ver = screen.getByRole('button', { name: 'Ver cliente' });
    expect(ver).toHaveAttribute('aria-expanded', 'false');
    expect(ver).toHaveAttribute('aria-controls', aside.id);
    await user.click(ver);
    expect(ver).toHaveAttribute('aria-expanded', 'true');
    await user.click(within(aside).getByRole('button', { name: 'Cerrar panel del cliente' }));
    expect(ver).toHaveAttribute('aria-expanded', 'false');
  });
});
