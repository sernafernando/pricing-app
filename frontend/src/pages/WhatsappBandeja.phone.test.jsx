/**
 * WhatsApp inbox on a phone (WAHA bandeja B5, artboard 02): the list, or the conversation with a back arrow and a
 * one-line customer bar that opens the customer bottom sheet (Historial / Contacto / Chats tabs). Invented data.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import api from '../services/api';
import WhatsappBandeja from './WhatsappBandeja';

vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));
vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));
vi.mock('../hooks/useDebounce', () => ({ useDebounce: (v) => v }));
vi.mock('../hooks/useIsPhone', () => ({ default: () => true }));
const FUERA = 'ventas_fuera.ver_metricas_pdf';
const perms = vi.hoisted(() => ({ granted: [] }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => perms.granted.includes(code) }),
}));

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
const DETALLE = {
  chat: CHATS[0],
  cliente: { telefonos: [{ id: null, valor: '011 5555-0877', fuente: 'gbp' }], emails: [], vendedor: { sm_id: 30, nombre: 'Carla Méndez', fuente: 'gbp', asignable: false } },
  otros_chats: [],
};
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
  mensaje({ id: 10, ts: '2026-11-27T19:05:00Z', texto: '¿Me pasás la factura?' }),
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
    if (url.endsWith('/history')) return Promise.resolve({ data: { generic: false, sources: perms.granted.includes(FUERA) ? ['fuera'] : [] } });
    if (url.endsWith('/history/fuera')) return Promise.resolve({ data: { rows: [], count: 0, total: 0, purchases: 0, last_purchase: null } });
    if (url === '/ml-metricas/board/clientes/llamadas') return Promise.resolve({ data: { llamadas: [], ultimo_contacto: null, dias_sin_contacto: null } });
    return Promise.reject(new Error(url));
  });
}

beforeEach(() => {
  perms.granted = [];
  for (const m of [api.get, api.post, api.put, api.delete]) m.mockReset();
  api.put.mockResolvedValue({ data: null });
  respuestas();
});

async function abrirChat(user) {
  render(<WhatsappBandeja />, { wrapper: MemoryRouter });
  await user.click(await screen.findByRole('button', { name: /Electricidad Quiroga SRL/ }));
  return screen.findByRole('button', { name: /Electricidad Quiroga SRL · Carla Méndez/ });
}

describe('WhatsappBandeja on a phone', () => {
  it('opens a chat full screen with a back arrow back to the list', async () => {
    const user = userEvent.setup();
    await abrirChat(user);
    expect(screen.queryByRole('button', { name: 'Ver cliente' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Volver a los chats' }));
    expect(screen.getByText('Elegí un chat para ver la conversación')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Volver a los chats' })).not.toBeInTheDocument();
  });

  it('opens the customer sheet from the customer bar, with Contacto and Chats tabs', async () => {
    const user = userEvent.setup();
    const barra = await abrirChat(user);
    expect(barra).toHaveTextContent('Vinculado');
    expect(screen.queryByRole('dialog', { name: 'Cliente' })).not.toBeInTheDocument();
    await user.click(barra);
    const hoja = screen.getByRole('dialog', { name: 'Cliente' });
    expect(within(hoja).queryByRole('tab', { name: 'Historial' })).not.toBeInTheDocument();
    expect(within(hoja).getByRole('tab', { name: 'Contacto', selected: true })).toBeInTheDocument();
    expect(within(hoja).getByText('011 5555-0877')).toBeInTheDocument();
    within(hoja).getByRole('tab', { name: 'Contacto' }).focus();
    await user.keyboard('{ArrowRight}');
    expect(within(hoja).getByRole('tab', { name: 'Chats (0)', selected: true })).toHaveFocus();
    expect(within(hoja).getByRole('tabpanel', { name: 'Chats (0)' })).toBeInTheDocument();
    expect(within(hoja).getByText('Sin otros chats de este cliente.')).toBeInTheDocument();
    expect(within(hoja).queryByText('011 5555-0877')).not.toBeInTheDocument();
    await user.click(within(hoja).getByRole('button', { name: 'Cerrar panel del cliente' }));
    expect(screen.queryByRole('dialog', { name: 'Cliente' })).not.toBeInTheDocument();
    await user.click(barra);
    expect(screen.getByRole('dialog', { name: 'Cliente' })).toHaveFocus();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog', { name: 'Cliente' })).not.toBeInTheDocument();
    expect(barra).toHaveFocus();
  });

  it('starts on Historial with the Métricas permission', async () => {
    perms.granted = [FUERA];
    const user = userEvent.setup();
    await user.click(await abrirChat(user));
    const hoja = screen.getByRole('dialog', { name: 'Cliente' });
    expect(within(hoja).getByRole('tab', { name: 'Historial', selected: true })).toBeInTheDocument();
    expect(await within(hoja).findByText('Sin operaciones en los últimos 12 meses.')).toBeInTheDocument();
  });

  it('keeps the focus in the sheet search while typing', async () => {
    perms.granted = ['whatsapp.vincular'];
    api.get.mockImplementation((url, config) => {
      if (url === '/whatsapp/chats') return Promise.resolve({ data: LISTA });
      if (url === '/whatsapp/chats/2') return Promise.resolve({ data: { chat: CHATS[1], cliente: null, otros_chats: [] } });
      if (url === '/whatsapp/chats/2/mensajes') return Promise.resolve({ data: { items: [], hay_mas: false } });
      if (url.endsWith('/suggested-customers')) return Promise.resolve({ data: [] });
      if (url === '/whatsapp/clientes') return Promise.resolve({ data: [] });
      return Promise.reject(new Error(`${url} ${JSON.stringify(config)}`));
    });
    const user = userEvent.setup();
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    await user.click(await screen.findByRole('button', { name: /5555-0718/ }));
    await user.click(await screen.findByRole('button', { name: /Sin cliente vinculado/ }));
    const buscar = within(screen.getByRole('dialog', { name: 'Cliente' })).getByRole('searchbox', { name: /Buscar cliente/ });
    await user.type(buscar, 'quiroga');
    expect(buscar).toHaveFocus();
    expect(buscar).toHaveValue('quiroga');
  });

  it('keeps Tab inside the open sheet', async () => {
    const user = userEvent.setup();
    const barra = await abrirChat(user);
    await user.click(barra);
    const hoja = screen.getByRole('dialog', { name: 'Cliente' });
    for (let i = 0; i < 8; i += 1) {
      await user.tab();
      expect(hoja.contains(document.activeElement)).toBe(true);
    }
    await user.tab({ shift: true });
    expect(hoja.contains(document.activeElement)).toBe(true);
  });

  it('keeps the back arrow when a chat is loading or fails to open', async () => {
    const rechazos = [];
    api.get.mockImplementation((url) => {
      if (url === '/whatsapp/chats') return Promise.resolve({ data: LISTA });
      return new Promise((_, reject) => {
        rechazos.push(() => reject({ response: { data: { error: { message: 'Chat no encontrado' } } } }));
      });
    });
    const user = userEvent.setup();
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    await user.click(await screen.findByRole('button', { name: /Electricidad Quiroga SRL/ }));
    expect(screen.getByRole('button', { name: 'Volver a los chats' })).toBeInTheDocument();
    rechazos.forEach((fallar) => fallar());
    expect(await screen.findByRole('alert')).toHaveTextContent('Chat no encontrado');
    await user.click(screen.getByRole('button', { name: 'Volver a los chats' }));
    expect(screen.getByText('Elegí un chat para ver la conversación')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Volver a los chats' })).not.toBeInTheDocument();
  });

  it('keeps Escape and Tab working inside the sheet after unlinking unmounts the focused button', async () => {
    perms.granted = ['whatsapp.vincular'];
    let desvinculado = false;
    api.get.mockImplementation((url) => {
      if (url === '/whatsapp/chats') return Promise.resolve({ data: LISTA });
      if (url === '/whatsapp/chats/1') {
        const detalle = desvinculado
          ? { chat: { ...CHATS[0], estado: 'pendiente', cust_id: null, cliente: null }, cliente: null, otros_chats: [] }
          : DETALLE;
        return Promise.resolve({ data: detalle });
      }
      if (url === '/whatsapp/chats/1/mensajes') return Promise.resolve({ data: { items: MENSAJES, hay_mas: false } });
      return Promise.reject(new Error(url));
    });
    api.delete.mockImplementation(() => {
      desvinculado = true;
      return Promise.resolve({ data: {} });
    });
    const user = userEvent.setup();
    const barra = await abrirChat(user);
    await user.click(barra);
    const hoja = screen.getByRole('dialog', { name: 'Cliente' });
    await user.click(within(hoja).getByRole('button', { name: 'Desvincular' }));
    expect(await within(hoja).findByRole('searchbox', { name: /Buscar cliente/ })).toBeInTheDocument();
    expect(hoja.contains(document.activeElement)).toBe(true);
    for (let i = 0; i < 6; i += 1) {
      await user.tab();
      expect(hoja.contains(document.activeElement)).toBe(true);
    }
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog', { name: 'Cliente' })).not.toBeInTheDocument();
    expect(barra).toHaveFocus();
  });
});
