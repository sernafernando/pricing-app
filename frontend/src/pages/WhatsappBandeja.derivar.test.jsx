/**
 * WhatsApp inbox, "Pasar a mi WhatsApp" (W5, plan Design §2): the seller tells the customer, from the chat's own line,
 * that he continues from his own WhatsApp (W4 contract, mocked here). The button is disabled with the reason as its
 * hint; it opens a preview of exactly what the customer gets, sends only on confirm (one `client_id` per hand-off,
 * reused on retry), and the chat then shows the "Derivado a …" banner. Invented numbers and names.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import api from '../services/api';
import WhatsappBandeja from './WhatsappBandeja';

vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));
vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(async () => ({ data: null })) } }));
vi.mock('../hooks/useDebounce', () => ({ useDebounce: (v) => v }));
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => false }) }));
const telefono = vi.hoisted(() => ({ es: false }));
vi.mock('../hooks/useIsPhone', () => ({ default: () => telefono.es }));

const CHAT = {
  chat_id: 1,
  telefono: '5491155550142',
  nombre: 'Martín',
  phone_id: 1,
  linea: 'Ventas general',
  estado: 'vinculado',
  volvio_a_escribir: false,
  ultimo_mensaje: '2026-12-03T13:42:00Z',
  sin_responder_desde: null,
  ultimo: { de_mi: false, tipo: 'chat', texto: '¿Tienen stock?', tiene_media: false, eliminado: false },
  cust_id: 100,
  cliente: 'Electricidad Quiroga SRL',
  vendedor: { sm_id: 30, nombre: 'Ana Gómez', fuente: 'gbp' },
};
const MENSAJES = [
  {
    id: 10,
    de_mi: false,
    ts: '2026-12-03T13:42:00Z',
    tipo: 'chat',
    texto: '¿Tienen stock del router?',
    ack: null,
    tiene_media: false,
    media_tipo: null,
    media_bytes: null,
    editado: false,
    eliminado: false,
    cita: null,
  },
];
const PUEDE = { puede: true, motivo: null };
const TEXTO =
  'Hola Martín, soy Ana Gómez de Gauss. Sigo tu consulta desde mi WhatsApp: https://wa.me/5491166660000. Si preferís, escribime ahí.';
// 2026-12-03 15:10 in Buenos Aires.
const DERIVACION = { vendedor: 'Ana Gómez', usuario_id: 5, fecha: '2026-12-03T18:10:00Z' };
// A past day: the day (dd/mm) and the Buenos Aires time.
const BANNER = /^Derivado a Ana Gómez · 0?3\/12 15:10$/;

function respuestas({ derivar = PUEDE, derivacion = null, sinCampos = false } = {}) {
  api.get.mockImplementation((url) => {
    if (url === '/whatsapp/chats') {
      return Promise.resolve({
        data: {
          items: [CHAT],
          total: 1,
          conteos: { todos: 1, mios: null, sin_responder: 0, por_vincular: 0, internos: 0 },
          lineas: [{ phone_id: 1, linea: 'Ventas general' }],
        },
      });
    }
    if (url === '/whatsapp/chats/1') {
      const base = { chat: CHAT, cliente: null, otros_chats: [] };
      return Promise.resolve({ data: sinCampos ? base : { ...base, derivar, derivacion } });
    }
    if (url === '/whatsapp/chats/1/mensajes') return Promise.resolve({ data: { items: MENSAJES, hay_mas: false } });
    if (url === '/whatsapp/chats/1/derivar/vista-previa') return Promise.resolve({ data: { texto: TEXTO } });
    if (url === '/whatsapp/chats/1/history') return Promise.resolve({ data: { generic: false, sources: [] } });
    return Promise.reject(new Error(url));
  });
}

const falla = (status, data) => Object.assign(new Error(String(status)), { response: { status, data } });
const derivaciones = () => api.post.mock.calls.filter(([url]) => url === '/whatsapp/chats/1/derivar').map(([, body]) => body);
const pedidos = (url) => api.get.mock.calls.filter(([u]) => u === url).length;

async function abrir() {
  const user = userEvent.setup();
  render(<WhatsappBandeja />, { wrapper: MemoryRouter });
  await user.click(await screen.findByRole('button', { name: /Martín/ }));
  const conv = await screen.findByRole('region', { name: 'Conversación' });
  await within(conv).findByText('¿Tienen stock del router?');
  return { user, conv };
}

async function abrirVistaPrevia() {
  const ctx = await abrir();
  await ctx.user.click(within(ctx.conv).getByRole('button', { name: 'Pasar a mi WhatsApp' }));
  await screen.findByText(TEXTO);
  return ctx;
}

beforeEach(() => {
  telefono.es = false;
  api.get.mockReset();
  api.post.mockReset();
  respuestas();
});

describe('WhatsappBandeja: Pasar a mi WhatsApp', () => {
  it('shows the exact text the customer gets and sends only after "Enviar y derivar"; then the banner', async () => {
    api.post.mockResolvedValueOnce({ status: 201, data: { derivacion: DERIVACION, mensaje: null } });
    const { user, conv } = await abrirVistaPrevia();
    expect(api.post).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: 'Enviar y derivar' }));
    await waitFor(() => expect(derivaciones()).toEqual([{ client_id: expect.any(String) }]));
    expect(await within(conv).findByRole('status', { name: 'Derivación' })).toHaveTextContent(BANNER);
    expect(screen.queryByText(TEXTO)).not.toBeInTheDocument();
  });

  it('"Cancelar" closes the preview and sends nothing', async () => {
    const { user, conv } = await abrirVistaPrevia();
    await user.click(screen.getByRole('button', { name: 'Cancelar' }));
    expect(screen.queryByText(TEXTO)).not.toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();
    expect(within(conv).queryByRole('status', { name: 'Derivación' })).not.toBeInTheDocument();
  });

  it('disabled with the reason as its hint when the user cannot hand off', async () => {
    respuestas({ derivar: { puede: false, motivo: 'Cargá tu WhatsApp en tu legajo' } });
    const { user, conv } = await abrir();
    const boton = within(conv).getByRole('button', { name: 'Pasar a mi WhatsApp' });
    expect(boton).toBeDisabled();
    expect(boton).toHaveAccessibleDescription('Cargá tu WhatsApp en tu legajo');
    expect(within(conv).getByText('Cargá tu WhatsApp en tu legajo')).toBeInTheDocument();
    await user.click(boton);
    expect(pedidos('/whatsapp/chats/1/derivar/vista-previa')).toBe(0);
  });

  it('no button while the backend has no hand-off (no `derivar` in the chat)', async () => {
    respuestas({ sinCampos: true });
    const { conv } = await abrir();
    expect(within(conv).queryByRole('button', { name: 'Pasar a mi WhatsApp' })).not.toBeInTheDocument();
  });

  it('an already derived chat opens with the banner', async () => {
    respuestas({ derivacion: DERIVACION });
    const { conv } = await abrir();
    expect(within(conv).getByRole('status', { name: 'Derivación' })).toHaveTextContent(BANNER);
  });

  it('a failure keeps the preview open and "Reintentar" sends the same hand-off again', async () => {
    api.post
      .mockRejectedValueOnce(falla(502, { detail: 'WhatsApp no respondió. No se envió nada.' }))
      .mockResolvedValueOnce({ status: 201, data: { derivacion: DERIVACION, mensaje: null } });
    const { user, conv } = await abrirVistaPrevia();
    await user.click(screen.getByRole('button', { name: 'Enviar y derivar' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('No se envió: WhatsApp no respondió. No se envió nada.');
    expect(screen.getByText(TEXTO)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Reintentar' }));
    expect(await within(conv).findByRole('status', { name: 'Derivación' })).toBeInTheDocument();
    const [primero, segundo] = derivaciones();
    expect(segundo.client_id).toBe(primero.client_id);
  });

  it('a timeout (504) says it may have been sent, asks the chat again and offers no retry', async () => {
    api.post.mockRejectedValueOnce(falla(504, { detail: 'WhatsApp tardó demasiado.' }));
    const { user } = await abrirVistaPrevia();
    const antes = pedidos('/whatsapp/chats/1');
    await user.click(screen.getByRole('button', { name: 'Enviar y derivar' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Puede que se haya enviado. Revisá el chat antes de reintentar.');
    await waitFor(() => expect(pedidos('/whatsapp/chats/1')).toBe(antes + 1));
    expect(screen.queryByRole('button', { name: 'Reintentar' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Enviar y derivar' })).toBeDisabled();
    expect(api.post).toHaveBeenCalledTimes(1);
  });

  // W1 answers 502 too when the send may have gone out: the body's `codigo` says so, not the status.
  it('an uncertain send (502 envio_incierto) says it may have been sent, asks the chat again and offers no retry', async () => {
    api.post.mockRejectedValueOnce(
      falla(502, { codigo: 'envio_incierto', detail: 'El mensaje puede haberse enviado: mirá el chat en unos minutos antes de enviarlo de nuevo' }),
    );
    const { user } = await abrirVistaPrevia();
    const antes = pedidos('/whatsapp/chats/1');
    await user.click(screen.getByRole('button', { name: 'Enviar y derivar' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Puede que se haya enviado. Revisá el chat antes de reintentar.');
    expect(screen.getByRole('alert')).not.toHaveTextContent('No se envió');
    await waitFor(() => expect(pedidos('/whatsapp/chats/1')).toBe(antes + 1));
    expect(screen.queryByRole('button', { name: 'Reintentar' })).not.toBeInTheDocument();
    expect(api.post).toHaveBeenCalledTimes(1);
  });

  it('on the phone the reason of a disabled button is shown, not only as a tooltip', async () => {
    telefono.es = true;
    respuestas({ derivar: { puede: false, motivo: 'Cargá tu WhatsApp en tu legajo' } });
    const { conv } = await abrir();
    // jsdom applies no CSS module: the visually hidden class is what hid it.
    for (const pista of within(conv).getAllByText('Cargá tu WhatsApp en tu legajo')) expect(pista.className).not.toMatch(/oculto/);
  });

  it('another seller\'s customer: asks, and "Derivar igual" resends the same client_id with the confirmation', async () => {
    api.post
      .mockRejectedValueOnce(
        falla(409, { codigo: 'cliente_de_otro_vendedor', vendedor: 'Carla Méndez', detail: 'Este cliente es de Carla Méndez.' }),
      )
      .mockResolvedValueOnce({ status: 201, data: { derivacion: DERIVACION, mensaje: null } });
    const { user, conv } = await abrirVistaPrevia();
    await user.click(screen.getByRole('button', { name: 'Enviar y derivar' }));
    expect(await screen.findByText('Este cliente es de Carla Méndez. ¿Querés derivarlo igual?')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Derivar igual' }));
    expect(await within(conv).findByRole('status', { name: 'Derivación' })).toBeInTheDocument();
    const [primero, segundo] = derivaciones();
    expect(segundo).toEqual({ ...primero, confirmar_cliente_ajeno: true });
  });

  it('a preview that cannot be built says why and sends nothing', async () => {
    const base = api.get.getMockImplementation();
    api.get.mockImplementation((url, config) =>
      url === '/whatsapp/chats/1/derivar/vista-previa'
        ? Promise.reject(falla(422, { detail: 'Cargá tu WhatsApp en tu legajo' }))
        : base(url, config),
    );
    const { user, conv } = await abrir();
    await user.click(within(conv).getByRole('button', { name: 'Pasar a mi WhatsApp' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Cargá tu WhatsApp en tu legajo');
    expect(screen.getByRole('button', { name: 'Enviar y derivar' })).toBeDisabled();
    expect(api.post).not.toHaveBeenCalled();
  });

  it('on the phone the button is in the conversation header too', async () => {
    telefono.es = true;
    api.post.mockResolvedValueOnce({ status: 201, data: { derivacion: DERIVACION, mensaje: null } });
    const { user, conv } = await abrirVistaPrevia();
    await user.click(screen.getByRole('button', { name: 'Enviar y derivar' }));
    expect(await within(conv).findByRole('status', { name: 'Derivación' })).toHaveTextContent('Derivado a Ana Gómez');
  });
});
