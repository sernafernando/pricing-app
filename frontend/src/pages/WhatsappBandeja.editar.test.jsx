/**
 * WhatsApp inbox, editing a sent text (owner 28/12): the pencil on our own texts while WhatsApp still allows it
 * (`editable_hasta`), the box that changes it through `PUT /whatsapp/mensajes/{id}`, and "Editado". Invented data.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, render, screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import api from '../services/api';
import WhatsappBandeja from './WhatsappBandeja';
import { useChatDrafts } from '../store/whatsappDraftsStore';

vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));
vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));
vi.mock('../hooks/useDebounce', () => ({ useDebounce: (v) => v }));
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => false }) }));
const telefono = vi.hoisted(() => ({ es: false }));
vi.mock('../hooks/useIsPhone', () => ({ default: () => telefono.es }));

const EDITAR = 'Editar este mensaje';
const VIEJO = 'Podés pasar hasta las 17.';
const NUEVO = 'Podés pasar hasta las 18.';
const enMinutos = (n) => new Date(Date.now() + n * 60000).toISOString();
const CHAT = {
  chat_id: 1,
  telefono: '5491155550142',
  nombre: 'Martín',
  phone_id: 1,
  linea: 'Ventas general',
  estado: 'pendiente',
  volvio_a_escribir: false,
  ultimo_mensaje: enMinutos(-2),
  sin_responder_desde: null,
  ultimo: { de_mi: true, tipo: 'conversation', texto: VIEJO, tiene_media: false, eliminado: false },
  cust_id: null,
  cliente: null,
  vendedor: { sm_id: null, nombre: null, fuente: null },
};
const mensaje = (extra) => ({
  de_mi: true, tipo: 'conversation', texto: null, ack: 3, tiene_media: false, media_tipo: null, media_bytes: null,
  editado: false, eliminado: false, cita: null, editable_hasta: null, ...extra,
});
let mensajes;
let puede;
let guardar; // what the edit answers

const falla = (status, data) => Object.assign(new Error(String(status)), { response: { status, data } });
const ediciones = () => api.put.mock.calls.filter(([url]) => url.startsWith('/whatsapp/mensajes/'));
const lecturas = () => api.get.mock.calls.filter(([url]) => url === '/whatsapp/chats/1/mensajes').length;

async function abrir() {
  const user = userEvent.setup(vi.isFakeTimers() ? { advanceTimers: vi.advanceTimersByTime } : {});
  render(<WhatsappBandeja />, { wrapper: MemoryRouter });
  await user.click(await screen.findByRole('button', { name: /Martín/ }));
  const conv = await screen.findByRole('region', { name: 'Conversación' });
  await within(conv).findByText('¿Hasta qué hora están?');
  return { user, conv };
}
async function editando() {
  const { user, conv } = await abrir();
  await user.click(within(conv).getByRole('button', { name: EDITAR }));
  return { user, conv, caja: within(conv).getByRole('textbox', { name: 'Editar mensaje' }) };
}

beforeEach(() => {
  useChatDrafts.setState({ chats: {} }); // what is written stays with its chat, also between tests
  telefono.es = false;
  puede = true;
  guardar = () => Promise.resolve({ status: 200, data: { ...mensajes[1], texto: NUEVO, editado: true } });
  mensajes = [
    mensaje({ id: 10, ts: enMinutos(-5), de_mi: false, ack: null, texto: '¿Hasta qué hora están?' }),
    mensaje({ id: 11, ts: enMinutos(-2), texto: VIEJO, editable_hasta: enMinutos(13) }),
    mensaje({ id: 12, ts: enMinutos(-40), texto: 'Uno de antes', editable_hasta: enMinutos(-25) }),
  ];
  api.get.mockReset();
  api.post.mockReset();
  api.put.mockReset();
  api.put.mockImplementation((url) => (url.startsWith('/whatsapp/mensajes/') ? guardar() : Promise.resolve({ data: null })));
  api.get.mockImplementation((url) => {
    if (url === '/whatsapp/chats') {
      return Promise.resolve({
        data: {
          items: [CHAT],
          total: 1,
          conteos: { todos: 1, mios: null, sin_responder: 0, por_vincular: 1, internos: 0 },
          lineas: [{ phone_id: 1, linea: 'Ventas general' }],
        },
      });
    }
    if (url === '/whatsapp/chats/1') return Promise.resolve({ data: { chat: CHAT, cliente: null, otros_chats: [], puede_responder: puede } });
    if (url === '/whatsapp/chats/1/mensajes') return Promise.resolve({ data: { items: mensajes, hay_mas: false } });
    return Promise.reject(new Error(url));
  });
});
afterEach(() => vi.useRealTimers());

describe('editing a sent message', () => {
  it('offers the pencil only on a text of ours still in time, and only to who may answer', async () => {
    const { conv } = await abrir();
    const lapices = within(conv).getAllByRole('button', { name: EDITAR });
    expect(lapices.map((b) => b.closest('[data-mensaje]').dataset.mensaje)).toEqual(['11']);
  });

  it('no pencil for who may not answer on this line', async () => {
    puede = false;
    const { conv } = await abrir();
    expect(within(conv).queryByRole('button', { name: EDITAR })).not.toBeInTheDocument();
  });

  it('the pencil goes away by itself when the time is up', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { conv } = await abrir();
    expect(within(conv).getByRole('button', { name: EDITAR })).toBeInTheDocument();
    act(() => vi.advanceTimersByTime(14 * 60000));
    expect(within(conv).queryByRole('button', { name: EDITAR })).not.toBeInTheDocument();
  });

  it('changes the text in its place, says "Editado" and asks the list again', async () => {
    const { user, conv, caja } = await editando();
    expect(within(conv).getByRole('group', { name: 'Editando tu mensaje' })).toHaveTextContent(VIEJO);
    expect(caja).toHaveValue(VIEJO);
    expect(caja).toHaveFocus();
    expect(within(conv).getByText('Se puede editar hasta 15 minutos después de enviarlo.')).toBeInTheDocument();
    const boton = within(conv).getByRole('button', { name: 'Guardar cambios' });
    expect(boton).toBeDisabled(); // nothing changed yet
    await user.clear(caja);
    expect(boton).toBeDisabled();
    await user.type(caja, NUEVO);
    const listas = api.get.mock.calls.filter(([url]) => url === '/whatsapp/chats').length;
    await user.click(boton);
    expect(ediciones()).toEqual([['/whatsapp/mensajes/11', { texto: NUEVO }]]);
    const texto = await within(conv).findByText(NUEVO);
    expect(texto.closest('[data-mensaje]')).toHaveTextContent('Editado');
    expect(within(conv).queryByText(VIEJO)).not.toBeInTheDocument();
    expect(within(conv).queryByRole('textbox', { name: 'Editar mensaje' })).not.toBeInTheDocument();
    await waitFor(() => expect(api.get.mock.calls.filter(([url]) => url === '/whatsapp/chats').length).toBeGreaterThan(listas));
  });

  it('keeps the answer being written, and Escape or the X leave without changing anything', async () => {
    const { user, conv } = await abrir();
    await user.type(within(conv).getByRole('textbox', { name: 'Responder' }), 'Un borrador');
    await user.click(within(conv).getByRole('button', { name: EDITAR }));
    expect(within(conv).queryByRole('textbox', { name: 'Responder' })).not.toBeInTheDocument();
    await user.type(within(conv).getByRole('textbox', { name: 'Editar mensaje' }), ' Chau{Escape}');
    expect(within(conv).getByRole('textbox', { name: 'Responder' })).toHaveValue('Un borrador');
    await user.click(within(conv).getByRole('button', { name: EDITAR }));
    expect(within(conv).getByRole('textbox', { name: 'Editar mensaje' })).toHaveValue(VIEJO);
    await user.click(within(conv).getByRole('button', { name: 'Cancelar la edición' }));
    expect(within(conv).getByRole('textbox', { name: 'Responder' })).toHaveValue('Un borrador');
    expect(ediciones()).toEqual([]);
  });

  it('quoting a message leaves the edit', async () => {
    const { user, conv } = await editando();
    await user.click(within(conv).getAllByRole('button', { name: 'Responder este mensaje' })[0]);
    expect(within(conv).getByRole('group', { name: 'Respondiendo a' })).toBeInTheDocument();
    expect(within(conv).queryByRole('textbox', { name: 'Editar mensaje' })).not.toBeInTheDocument();
  });

  it('Enter saves on the computer', async () => {
    const { user, caja } = await editando();
    await user.type(caja, '!{Enter}');
    await waitFor(() => expect(ediciones()).toHaveLength(1));
  });

  it('on the phone Enter is a new line', async () => {
    telefono.es = true;
    const { user, caja } = await editando();
    await user.type(caja, '{Enter}Chau');
    expect(caja).toHaveValue(`${VIEJO}\nChau`);
    expect(ediciones()).toEqual([]);
  });

  it('while it saves, no other message can be edited or quoted; if it fails they are back', async () => {
    let fallar;
    guardar = () => new Promise((_, rechazar) => (fallar = rechazar));
    const { user, conv, caja } = await editando();
    await user.type(caja, '!{Enter}');
    expect(within(conv).getByText('Guardando…')).toBeInTheDocument();
    expect(within(conv).queryByRole('button', { name: EDITAR })).not.toBeInTheDocument();
    expect(within(conv).queryByRole('button', { name: 'Responder este mensaje' })).not.toBeInTheDocument();
    await act(async () => fallar(falla(502, { detail: 'WhatsApp no aceptó el cambio' })));
    expect(within(conv).getByRole('alert')).toHaveTextContent('No se editó: WhatsApp no aceptó el cambio');
    expect(within(conv).getByRole('button', { name: EDITAR })).toBeInTheDocument();
  });

  it('when WhatsApp refuses, the original stays and it says why', async () => {
    guardar = () => Promise.reject(falla(409, { detail: 'La línea está desconectada' }));
    const { user, conv, caja } = await editando();
    await user.type(caja, ' Chau');
    await user.click(within(conv).getByRole('button', { name: 'Guardar cambios' }));
    expect(await within(conv).findByRole('alert')).toHaveTextContent('No se editó: La línea está desconectada');
    expect(caja).toHaveValue(`${VIEJO} Chau`);
    expect(within(conv.querySelector('[data-mensaje="11"]')).getByText(VIEJO)).toBeInTheDocument();
  });

  it.each([
    ['the server does not know', () => falla(502, { codigo: 'envio_incierto', detail: 'x' })],
    ['a proxy gave up waiting', () => falla(504, '<html>')],
    ['the connection dropped', () => new Error('Network Error')],
  ])('says it may have been edited when %s, and reads the chat again', async (_caso, error) => {
    guardar = () => Promise.reject(error());
    const { user, conv, caja } = await editando();
    await user.type(caja, ' Chau');
    const antes = lecturas();
    await user.click(within(conv).getByRole('button', { name: 'Guardar cambios' }));
    expect(await within(conv).findByRole('alert')).toHaveTextContent('Puede que se haya editado. Revisá el chat antes de reintentar.');
    await waitFor(() => expect(lecturas()).toBe(antes + 1));
  });

  it("asks before writing to another seller's customer", async () => {
    guardar = vi
      .fn()
      .mockRejectedValueOnce(falla(409, { codigo: 'cliente_de_otro_vendedor', vendedor: 'Ana' }))
      .mockResolvedValue({ data: { ...mensajes[1], texto: `${VIEJO}!`, editado: true } });
    const { user, conv, caja } = await editando();
    await user.type(caja, '!{Enter}');
    expect(await screen.findByText(/Este cliente es de Ana/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Escribir igual' }));
    expect(await within(conv).findByText(`${VIEJO}!`)).toBeInTheDocument();
    expect(ediciones()[1][1]).toEqual({ texto: `${VIEJO}!`, confirmar_cliente_ajeno: true });
  });
});
