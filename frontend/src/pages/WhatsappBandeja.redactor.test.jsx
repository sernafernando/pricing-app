/**
 * WhatsApp inbox, reply box (W2): the user answers from the chat's line through
 * `POST /whatsapp/chats/{id}/mensajes` (W1 contract, mocked here). The box shows sending / sent / error, keeps the
 * text after an error so the same attempt (same `client_id`) can be retried, quotes a message, and is replaced by a
 * note when the user cannot answer on this line. Invented numbers and names.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import api from '../services/api';
import WhatsappBandeja from './WhatsappBandeja';
import { useChatDrafts } from '../store/whatsappDraftsStore';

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
  estado: 'pendiente',
  volvio_a_escribir: false,
  ultimo_mensaje: '2026-12-03T13:42:00Z',
  sin_responder_desde: '2026-12-03T13:42:00Z',
  ultimo: { de_mi: false, tipo: 'chat', texto: '¿Tienen stock?', tiene_media: false, eliminado: false },
  cust_id: null,
  cliente: null,
  vendedor: { sm_id: null, nombre: null, fuente: null },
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
  mensaje({ id: 8, ts: '2026-12-03T13:30:00Z', de_mi: true, ack: 3, texto: 'Hola, ¿en qué te ayudo?', enviado_por: null }),
  mensaje({ id: 9, ts: '2026-12-03T13:35:00Z', de_mi: true, ack: 3, texto: 'Te paso la lista', enviado_por: { usuario_id: 7, nombre: 'Lucía Ferreyra' } }),
  mensaje({ id: 10, ts: '2026-12-03T13:42:00Z', texto: '¿Tienen stock del router?' }),
];
const ENVIADO = mensaje({
  id: 11,
  ts: '2026-12-03T13:50:00Z',
  de_mi: true,
  ack: 1,
  texto: 'Sí, hay 4 unidades',
  enviado_por: { usuario_id: 5, nombre: 'Ana Gómez' },
});

function respuestas({ puede = true, extra = {} } = {}) {
  api.get.mockImplementation((url) => {
    if (url === '/whatsapp/chats') {
      return Promise.resolve({
        data: {
          items: [CHAT],
          total: 1,
          conteos: { todos: 1, mios: null, sin_responder: 1, por_vincular: 1, internos: 0 },
          lineas: [{ phone_id: 1, linea: 'Ventas general' }],
        },
      });
    }
    if (url === '/whatsapp/chats/1') {
      return Promise.resolve({ data: { chat: CHAT, cliente: null, otros_chats: [], puede_responder: puede, ...extra } });
    }
    if (url === '/whatsapp/chats/1/mensajes') return Promise.resolve({ data: { items: MENSAJES, hay_mas: false } });
    return Promise.reject(new Error(url));
  });
}

const falla = (status, detail) => Object.assign(new Error(String(status)), { response: { status, data: { detail } } });
const envios = () => api.post.mock.calls.map(([url, body]) => ({ url, ...body }));

async function abrir() {
  const user = userEvent.setup();
  render(<WhatsappBandeja />, { wrapper: MemoryRouter });
  await user.click(await screen.findByRole('button', { name: /Martín/ }));
  const conv = await screen.findByRole('region', { name: 'Conversación' });
  await within(conv).findByText('¿Tienen stock del router?');
  return { user, conv };
}

beforeEach(() => {
  useChatDrafts.setState({ chats: {} }); // what is written stays with its chat, also between tests
  telefono.es = false;
  api.get.mockReset();
  api.post.mockReset();
  respuestas();
});

describe('WhatsappBandeja reply box', () => {
  it('sends the text: "Enviando…", then the message in the thread, the box empty and "Enviado"', async () => {
    let resolver;
    api.post.mockReturnValue(new Promise((r) => (resolver = r)));
    const { user, conv } = await abrir();
    const caja = within(conv).getByRole('textbox', { name: 'Responder' });
    expect(caja).toBeEnabled();
    expect(within(conv).queryByText(/próxima entrega/)).not.toBeInTheDocument();
    await user.type(caja, '  Sí, hay 4 unidades  ');
    await user.click(within(conv).getByRole('button', { name: 'Enviar' }));
    expect(within(conv).getByRole('status')).toHaveTextContent('Enviando…');
    expect(within(conv).getByRole('button', { name: 'Enviar' })).toBeDisabled();
    expect(envios()).toEqual([{ url: '/whatsapp/chats/1/mensajes', texto: 'Sí, hay 4 unidades', client_id: expect.any(String) }]);
    resolver({ status: 201, data: ENVIADO });
    expect(await within(conv).findByText('Sí, hay 4 unidades')).toBeInTheDocument();
    expect(within(conv).getByRole('status')).toHaveTextContent('Enviado');
    expect(caja).toHaveValue('');
  });

  it('Enter sends and Shift+Enter adds a line on the computer; an empty box cannot send', async () => {
    api.post.mockResolvedValue({ status: 201, data: ENVIADO });
    const { user, conv } = await abrir();
    const caja = within(conv).getByRole('textbox', { name: 'Responder' });
    expect(within(conv).getByRole('button', { name: 'Enviar' })).toBeDisabled();
    await user.type(caja, '   ');
    expect(within(conv).getByRole('button', { name: 'Enviar' })).toBeDisabled();
    await user.keyboard('{Enter}');
    expect(api.post).not.toHaveBeenCalled();
    await user.clear(caja);
    await user.type(caja, 'Sí,{Shift>}{Enter}{/Shift}hay 4');
    expect(caja).toHaveValue('Sí,\nhay 4');
    await user.keyboard('{Enter}');
    await waitFor(() => expect(envios()).toEqual([expect.objectContaining({ texto: 'Sí,\nhay 4' })]));
  });

  it('keeps the text after a failure and retries the same attempt; an edited text is a new attempt', async () => {
    api.post
      .mockRejectedValueOnce(falla(502, 'WhatsApp no respondió. No se envió nada.'))
      .mockRejectedValueOnce(falla(502, 'WhatsApp no respondió. No se envió nada.'))
      .mockResolvedValueOnce({ status: 201, data: ENVIADO });
    const { user, conv } = await abrir();
    const caja = within(conv).getByRole('textbox', { name: 'Responder' });
    await user.type(caja, 'Sí, hay 4 unidades');
    await user.click(within(conv).getByRole('button', { name: 'Enviar' }));
    expect(await within(conv).findByRole('alert')).toHaveTextContent('No se envió: WhatsApp no respondió. No se envió nada.');
    expect(caja).toHaveValue('Sí, hay 4 unidades');
    await user.click(within(conv).getByRole('button', { name: 'Reintentar' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(2));
    const [primero, segundo] = envios();
    expect(segundo.client_id).toBe(primero.client_id);
    await within(conv).findByRole('alert');
    await user.type(caja, '!');
    await user.click(within(conv).getByRole('button', { name: 'Enviar' }));
    expect(await within(conv).findByText('Sí, hay 4 unidades')).toBeInTheDocument();
    const tercero = envios()[2];
    expect(tercero.texto).toBe('Sí, hay 4 unidades!');
    expect(tercero.client_id).not.toBe(primero.client_id);
    expect(within(conv).queryByRole('alert')).not.toBeInTheDocument();
  });

  it('after an uncertain send (504) says it may have gone out and reloads the thread', async () => {
    api.post.mockRejectedValueOnce(falla(504, 'WhatsApp tardó demasiado.'));
    const { user, conv } = await abrir();
    await user.type(within(conv).getByRole('textbox', { name: 'Responder' }), 'Sí, hay 4 unidades');
    const pedidosAntes = api.get.mock.calls.filter(([url]) => url === '/whatsapp/chats/1/mensajes').length;
    await user.click(within(conv).getByRole('button', { name: 'Enviar' }));
    expect(await within(conv).findByRole('alert')).toHaveTextContent('Puede que se haya enviado. Revisá el chat antes de reintentar.');
    await waitFor(() =>
      expect(api.get.mock.calls.filter(([url]) => url === '/whatsapp/chats/1/mensajes').length).toBe(pedidosAntes + 1),
    );
    expect(within(conv).getByRole('textbox', { name: 'Responder' })).toHaveValue('Sí, hay 4 unidades');
    expect(within(conv).queryByRole('button', { name: 'Reintentar' })).not.toBeInTheDocument();
    expect(api.post).toHaveBeenCalledTimes(1);
  });

  it('a 502 envio_incierto is uncertain too: it says so and reloads the thread, with no retry', async () => {
    api.post.mockRejectedValueOnce(
      Object.assign(new Error('502'), {
        response: { status: 502, data: { codigo: 'envio_incierto', detail: 'El mensaje puede haberse enviado: mirá el chat en unos minutos antes de enviarlo de nuevo' } },
      }),
    );
    const { user, conv } = await abrir();
    await user.type(within(conv).getByRole('textbox', { name: 'Responder' }), 'Sí, hay 4 unidades');
    const pedidosAntes = api.get.mock.calls.filter(([url]) => url === '/whatsapp/chats/1/mensajes').length;
    await user.click(within(conv).getByRole('button', { name: 'Enviar' }));
    expect(await within(conv).findByRole('alert')).toHaveTextContent('Puede que se haya enviado. Revisá el chat antes de reintentar.');
    await waitFor(() =>
      expect(api.get.mock.calls.filter(([url]) => url === '/whatsapp/chats/1/mensajes').length).toBe(pedidosAntes + 1),
    );
    expect(within(conv).queryByRole('button', { name: 'Reintentar' })).not.toBeInTheDocument();
  });

  it('the box is read-only while sending, so nothing typed then is lost when it clears', async () => {
    let resolver;
    api.post.mockReturnValue(new Promise((r) => (resolver = r)));
    const { user, conv } = await abrir();
    const caja = within(conv).getByRole('textbox', { name: 'Responder' });
    await user.type(caja, 'Sí, hay 4 unidades');
    await user.click(within(conv).getByRole('button', { name: 'Enviar' }));
    expect(caja).toHaveAttribute('readonly');
    await user.type(caja, ' y más');
    expect(caja).toHaveValue('Sí, hay 4 unidades');
    resolver({ status: 201, data: ENVIADO });
    await within(conv).findByText('Sí, hay 4 unidades');
    expect(caja).toHaveValue('');
    expect(caja).not.toHaveAttribute('readonly');
  });

  it('Enter pressed twice sends once', async () => {
    api.post.mockReturnValue(new Promise(() => {}));
    const { user, conv } = await abrir();
    await user.type(within(conv).getByRole('textbox', { name: 'Responder' }), 'Sí, hay 4 unidades');
    await user.keyboard('{Enter}{Enter}');
    expect(api.post).toHaveBeenCalledTimes(1);
  });

  it('a 409 shows its reason as is, without "Reintentar"', async () => {
    api.post.mockRejectedValueOnce(falla(409, 'El mensaje puede haberse enviado. Revisá el chat.'));
    const { user, conv } = await abrir();
    await user.type(within(conv).getByRole('textbox', { name: 'Responder' }), 'Sí, hay 4 unidades');
    await user.click(within(conv).getByRole('button', { name: 'Enviar' }));
    expect(await within(conv).findByRole('alert')).toHaveTextContent(/^El mensaje puede haberse enviado\. Revisá el chat\.$/);
    expect(within(conv).queryByRole('button', { name: 'Reintentar' })).not.toBeInTheDocument();
    expect(api.post).toHaveBeenCalledTimes(1);
  });

  it('a 422 with FastAPI\'s list shows its messages, not "[object Object]"', async () => {
    api.post.mockRejectedValueOnce({
      response: { status: 422, data: { detail: [{ loc: ['body', 'texto'], msg: 'Value error, El mensaje está vacío', type: 'value_error' }] } },
    });
    const { user, conv } = await abrir();
    await user.type(within(conv).getByRole('textbox', { name: 'Responder' }), 'Hola');
    await user.click(within(conv).getByRole('button', { name: 'Enviar' }));
    const alerta = await within(conv).findByRole('alert');
    expect(alerta).toHaveTextContent('No se envió: El mensaje está vacío');
    expect(alerta).not.toHaveTextContent('[object Object]');
    expect(within(conv).queryByRole('button', { name: 'Reintentar' })).not.toBeInTheDocument();
  });

  it('a 202 (sent, not stored yet) clears the box and says it shows up in minutes, with no empty bubble', async () => {
    api.post.mockResolvedValueOnce({ status: 202, data: { detail: 'Mensaje enviado; aparece en el chat en unos minutos' } });
    const { user, conv } = await abrir();
    const caja = within(conv).getByRole('textbox', { name: 'Responder' });
    await user.type(caja, 'Sí, hay 4 unidades');
    await user.click(within(conv).getByRole('button', { name: 'Enviar' }));
    await waitFor(() =>
      expect(within(conv).getByRole('status')).toHaveTextContent('Enviado. Aparece en el chat en unos minutos.'),
    );
    expect(caja).toHaveValue('');
    expect(within(conv).queryByText('Sí, hay 4 unidades')).not.toBeInTheDocument();
    expect(within(conv).queryByRole('alert')).not.toBeInTheDocument();
  });

  it('quotes a message: the quote shows above the box, goes with the send and can be removed', async () => {
    api.post.mockResolvedValue({ status: 201, data: { ...ENVIADO, cita: { de_mi: false, texto: '¿Tienen stock del router?' } } });
    const { user, conv } = await abrir();
    const citar = () =>
      within(within(conv).getByText('¿Tienen stock del router?').closest('[data-mensaje]')).getByRole('button', {
        name: 'Responder este mensaje',
      });
    await user.click(citar());
    const cita = within(conv).getByRole('group', { name: 'Respondiendo a' });
    expect(cita).toHaveTextContent('Cliente');
    expect(cita).toHaveTextContent('¿Tienen stock del router?');
    await user.click(within(cita).getByRole('button', { name: 'Quitar cita' }));
    expect(within(conv).queryByRole('group', { name: 'Respondiendo a' })).not.toBeInTheDocument();
    await user.click(citar());
    await user.type(within(conv).getByRole('textbox', { name: 'Responder' }), 'Sí, hay 4 unidades');
    await user.click(within(conv).getByRole('button', { name: 'Enviar' }));
    await waitFor(() => expect(envios()).toEqual([expect.objectContaining({ texto: 'Sí, hay 4 unidades', cita_id: 10 })]));
    expect(await within(conv).findByText('Sí, hay 4 unidades')).toBeInTheDocument();
    expect(within(conv).queryByRole('group', { name: 'Respondiendo a' })).not.toBeInTheDocument();
  });

  // Owner L3: "que cuando quiera mandar el mensaje le avise que el cliente no es de él, y si quiere escribir igual."
  const AJENO = 'Este cliente es de Carla Méndez. ¿Querés escribirle igual?';
  // W1's 409, at the body's root (`codigo`, so the global handler does not wrap it).
  const ajeno = () =>
    Object.assign(new Error('409'), {
      response: {
        status: 409,
        data: { codigo: 'cliente_de_otro_vendedor', vendedor: 'Carla Méndez', detail: 'Este cliente es de Carla Méndez.' },
      },
    });

  it('a 409 "cliente_de_otro_vendedor" asks; "Escribir igual" resends the same client_id with the confirmation', async () => {
    api.post.mockRejectedValueOnce(ajeno()).mockResolvedValueOnce({ status: 201, data: ENVIADO });
    const { user, conv } = await abrir();
    await user.type(within(conv).getByRole('textbox', { name: 'Responder' }), 'Sí, hay 4 unidades');
    await user.click(within(conv).getByRole('button', { name: 'Enviar' }));
    expect(await screen.findByText(AJENO)).toBeInTheDocument();
    expect(within(conv).queryByRole('alert')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Escribir igual' }));
    expect(await within(conv).findByText('Sí, hay 4 unidades')).toBeInTheDocument();
    const [primero, segundo] = envios();
    expect(primero.confirmar_cliente_ajeno).toBeUndefined();
    expect(segundo).toEqual({ ...primero, confirmar_cliente_ajeno: true });
    expect(screen.queryByText(AJENO)).not.toBeInTheDocument();
  });

  it('"Cancelar" closes the question, sends nothing more and keeps the text', async () => {
    api.post.mockRejectedValueOnce(ajeno());
    const { user, conv } = await abrir();
    const caja = within(conv).getByRole('textbox', { name: 'Responder' });
    await user.type(caja, 'Sí, hay 4 unidades');
    await user.click(within(conv).getByRole('button', { name: 'Enviar' }));
    await screen.findByText(AJENO);
    await user.click(screen.getByRole('button', { name: 'Cancelar' }));
    expect(screen.queryByText(AJENO)).not.toBeInTheDocument();
    expect(caja).toHaveValue('Sí, hay 4 unidades');
    expect(caja).not.toHaveAttribute('readonly');
    expect(api.post).toHaveBeenCalledTimes(1);
    expect(within(conv).queryByRole('alert')).not.toBeInTheDocument();
  });

  it('when the chat says the customer is another seller\'s, asks before sending, once per chat', async () => {
    respuestas({ extra: { cliente_de_otro_vendedor: 'Carla Méndez' } });
    api.post
      .mockResolvedValueOnce({ status: 201, data: ENVIADO })
      .mockResolvedValueOnce({ status: 201, data: { ...ENVIADO, id: 12, texto: 'Te paso el link' } });
    const { user, conv } = await abrir();
    const caja = within(conv).getByRole('textbox', { name: 'Responder' });
    await user.type(caja, 'Sí, hay 4 unidades');
    await user.click(within(conv).getByRole('button', { name: 'Enviar' }));
    expect(await screen.findByText(AJENO)).toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: 'Escribir igual' }));
    expect(await within(conv).findByText('Sí, hay 4 unidades')).toBeInTheDocument();
    await user.type(caja, 'Te paso el link');
    await user.click(within(conv).getByRole('button', { name: 'Enviar' }));
    expect(await within(conv).findByText('Te paso el link')).toBeInTheDocument();
    expect(envios().map((e) => e.confirmar_cliente_ajeno)).toEqual([true, true]);
    expect(screen.queryByText(AJENO)).not.toBeInTheDocument();
  });

  // Owner L4: "podemos agregarle a los mensajes del chat si salieron de nuestro sistema el nombre de quién lo mandó".
  it('shows who sent each message from Pricing, and nothing for one sent from the phone', async () => {
    api.post.mockResolvedValueOnce({ status: 201, data: ENVIADO });
    const { user, conv } = await abrir();
    const burbuja = (texto) => within(conv).getByText(texto).closest('[data-mensaje]');
    expect(within(burbuja('Te paso la lista')).getByText('Lucía Ferreyra')).toBeInTheDocument();
    expect(burbuja('Hola, ¿en qué te ayudo?').querySelector('[data-remitente]')).toBeNull();
    expect(burbuja('¿Tienen stock del router?').querySelector('[data-remitente]')).toBeNull();
    await user.type(within(conv).getByRole('textbox', { name: 'Responder' }), 'Sí, hay 4 unidades');
    await user.click(within(conv).getByRole('button', { name: 'Enviar' }));
    await within(conv).findByText('Sí, hay 4 unidades');
    expect(within(burbuja('Sí, hay 4 unidades')).getByText('Ana Gómez')).toBeInTheDocument();
  });

  it('without permission on this line: a note instead of the box', async () => {
    respuestas({ puede: false });
    const { conv } = await abrir();
    expect(within(conv).queryByRole('textbox', { name: 'Responder' })).not.toBeInTheDocument();
    expect(within(conv).queryByRole('button', { name: 'Responder este mensaje' })).not.toBeInTheDocument();
    expect(within(conv).getByText('No podés responder desde esta línea.')).toBeInTheDocument();
  });

  it('on the phone Enter adds a line and the button sends', async () => {
    telefono.es = true;
    api.post.mockResolvedValue({ status: 201, data: ENVIADO });
    const { user, conv } = await abrir();
    const caja = within(conv).getByRole('textbox', { name: 'Responder' });
    await user.type(caja, 'Sí,{Enter}hay 4');
    expect(api.post).not.toHaveBeenCalled();
    expect(caja).toHaveValue('Sí,\nhay 4');
    await user.click(within(conv).getByRole('button', { name: 'Enviar' }));
    await waitFor(() => expect(envios()).toEqual([expect.objectContaining({ texto: 'Sí,\nhay 4' })]));
  });
});
