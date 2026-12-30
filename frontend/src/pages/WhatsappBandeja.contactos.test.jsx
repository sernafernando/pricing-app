/**
 * WhatsApp inbox, contacts (owner 28/12): the clip's menu, choosing contacts of the line's phone and sending them as
 * cards, and reading the cards that arrive. Invented data.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import api from '../services/api';
import WhatsappBandeja from './WhatsappBandeja';
import { useChatDrafts } from '../store/whatsappDraftsStore';

vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));
vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));
vi.mock('../hooks/useDebounce', () => ({ useDebounce: (v) => v }));
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => false }) }));
vi.mock('../hooks/useIsPhone', () => ({ default: () => false }));

const AHORA = new Date().toISOString();
const CONTACTOS = '/whatsapp/chats/1/contactos';
const mensaje = (extra) => ({
  de_mi: false, ts: AHORA, tipo: 'conversation', texto: null, ack: null, tiene_media: false, media_tipo: null, media_bytes: null,
  editado: false, eliminado: false, cita: null, editable_hasta: null, contactos: null, ...extra,
});
const CHAT = {
  chat_id: 1, telefono: '5491155550142', nombre: 'Martín', phone_id: 1, linea: 'Ventas general', estado: 'pendiente',
  volvio_a_escribir: false, ultimo_mensaje: AHORA, sin_responder_desde: null, cust_id: null, cliente: null, vendedor: null,
  ultimo: { de_mi: false, tipo: 'contactMessage', texto: null, tiene_media: false, eliminado: false },
};
const AGENDA = [
  { nombre: 'Depósito Demo', telefono: '5491100000211' },
  { nombre: 'Diego Técnico', telefono: '5491100000355' },
  { nombre: 'Taller Norte', telefono: '5491100000468' },
];
const enviada = mensaje({ id: 90, de_mi: true, ack: 1, tipo: 'contactMessage', contactos: [{ nombre: 'Diego Técnico', telefonos: ['5491100000355'] }] });

let agenda;
let enviar;
let ajeno;
let mensajes;
const falla = (status, data) => Object.assign(new Error(String(status)), { response: { status, data } });
const envios = () => api.post.mock.calls.filter(([url]) => url === CONTACTOS).map(([, cuerpo]) => cuerpo);

beforeEach(() => {
  useChatDrafts.setState({ chats: {} }); // what is written stays with its chat, also between tests
  vi.clearAllMocks();
  localStorage.clear();
  ajeno = null;
  agenda = () => Promise.resolve({ data: { linea: 'Ventas general', items: AGENDA } });
  enviar = () => Promise.resolve({ status: 201, data: enviada });
  mensajes = [
    mensaje({ id: 10, texto: 'Hola, ¿a quién le escribo?' }),
    mensaje({ id: 11, tipo: 'contactMessage', contactos: [{ nombre: 'Compras Demo', telefonos: ['5491100000677', '011 0000-0400'] }] }),
    mensaje({ id: 12, tipo: 'contactMessage' }),
  ];
  api.get.mockImplementation((url) => {
    if (url === CONTACTOS) return agenda();
    const data = {
      '/whatsapp/vinculacion': [],
      '/whatsapp/chats': { items: [CHAT], total: 1, conteos: { todos: 1, mios: 0, sin_responder: 0, por_vincular: 1, internos: 0 }, lineas: [], carpetas: [] },
      '/whatsapp/chats/1': { chat: CHAT, cliente: null, otros_chats: [], puede_responder: true, cliente_de_otro_vendedor: ajeno },
      '/whatsapp/chats/1/mensajes': { items: mensajes, hay_mas: false },
      '/whatsapp/carpetas': [],
      '/whatsapp/etiquetas': [],
    }[url];
    return Promise.resolve({ data: data ?? {} });
  });
  api.put.mockResolvedValue({ data: {} });
  api.post.mockImplementation((url) => (url === CONTACTOS ? enviar() : Promise.resolve({ data: {} })));
});

async function abrir() {
  const user = userEvent.setup();
  render(<WhatsappBandeja />, { wrapper: MemoryRouter });
  await user.click(await screen.findByRole('button', { name: /Martín/ }));
  const conv = await screen.findByRole('region', { name: 'Conversación' });
  await within(conv).findByText('Hola, ¿a quién le escribo?');
  return { user, conv };
}
async function eligiendo() {
  const { user, conv } = await abrir();
  await user.click(within(conv).getByRole('button', { name: 'Adjuntar' }));
  await user.click(within(conv).getByRole('menuitem', { name: 'Contacto' }));
  const dialogo = await screen.findByRole('dialog', { name: 'Compartir contacto' });
  return { user, conv, dialogo };
}

describe('received cards', () => {
  it('show the name and every phone, and one stored without them says where to look', async () => {
    const { conv } = await abrir();
    const tarjeta = within(conv).getByRole('group', { name: 'Contacto Compras Demo' });
    expect(tarjeta).toHaveTextContent('+54 9 11 0000-0677');
    expect(tarjeta).toHaveTextContent('011 0000-0400');
    expect(within(conv).getByText('Abrilo en el celular para ver los datos')).toBeInTheDocument();
    // a card cannot be forwarded: only the text can
    expect(within(conv).getAllByRole('button', { name: 'Reenviar este mensaje' })).toHaveLength(1);
  });

  it('quoting one says it is a contact, also one stored without its data', async () => {
    const { user, conv } = await abrir();
    for (const i of [1, 2]) {
      await user.click(within(conv).getAllByRole('button', { name: 'Responder este mensaje' })[i]);
      expect(within(conv).getByRole('group', { name: 'Respondiendo a' })).toHaveTextContent('ClienteContacto');
    }
  });

  it('the list says the last message is a contact', async () => {
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    expect(await screen.findByRole('button', { name: /Martín/ })).toHaveTextContent('Contacto');
  });
});

describe('the clip', () => {
  it('opens a menu the keyboard can use, and Escape goes back to it', async () => {
    const { user, conv } = await abrir();
    const clip = within(conv).getByRole('button', { name: 'Adjuntar' });
    await user.click(clip);
    expect(within(conv).getByRole('menuitem', { name: 'Foto o documento' })).toHaveFocus();
    await user.keyboard('{ArrowDown}');
    expect(within(conv).getByRole('menuitem', { name: 'Contacto' })).toHaveFocus();
    await user.keyboard('{Escape}');
    expect(within(conv).queryByRole('menu')).not.toBeInTheDocument();
    expect(clip).toHaveFocus();
    expect(api.get.mock.calls.some(([url]) => url === CONTACTOS)).toBe(false);
  });

  it('"Foto o documento" still opens the file picker', async () => {
    const { user, conv } = await abrir();
    const abrirArchivo = vi.spyOn(within(conv).getByLabelText('Adjuntar archivo'), 'click');
    await user.click(within(conv).getByRole('button', { name: 'Adjuntar' }));
    await user.click(within(conv).getByRole('menuitem', { name: 'Foto o documento' }));
    expect(abrirArchivo).toHaveBeenCalledTimes(1);
  });
});

describe('sharing', () => {
  it('searches by name without accents or by number, sends the chosen ones and keeps what was being written', async () => {
    const { user, conv } = await abrir();
    await user.type(within(conv).getByRole('textbox', { name: 'Responder' }), 'Te paso');
    await user.click(within(conv).getByRole('button', { name: 'Adjuntar' }));
    await user.click(within(conv).getByRole('menuitem', { name: 'Contacto' }));
    const dialogo = await screen.findByRole('dialog', { name: 'Compartir contacto' });
    expect(screen.getByText('Contactos del celular de Ventas general')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Enviar contacto' })).toBeDisabled();
    const buscar = within(dialogo).getByRole('searchbox', { name: 'Buscar contacto' });
    await user.type(buscar, 'tecnico');
    expect(within(dialogo).getAllByRole('checkbox')).toHaveLength(1);
    await user.click(within(dialogo).getByRole('checkbox', { name: /Diego Técnico/ }));
    await user.clear(buscar);
    await user.type(buscar, '0000-0211');
    await user.click(within(dialogo).getByRole('checkbox', { name: /Depósito Demo/ }));
    await user.click(screen.getByRole('button', { name: 'Enviar 2 contactos' }));
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Compartir contacto' })).not.toBeInTheDocument());
    expect(envios()).toEqual([{ telefonos: ['5491100000355', '5491100000211'], client_id: expect.any(String) }]);
    expect(within(conv).getByRole('group', { name: 'Contacto Diego Técnico' })).toBeInTheDocument();
    expect(within(conv).getByRole('textbox', { name: 'Responder' })).toHaveValue('Te paso');
  });

  it('a quote goes with the contact and is dropped after', async () => {
    const { user, conv } = await abrir();
    await user.click(within(conv).getAllByRole('button', { name: 'Responder este mensaje' })[0]);
    await user.click(within(conv).getByRole('button', { name: 'Adjuntar' }));
    await user.click(within(conv).getByRole('menuitem', { name: 'Contacto' }));
    await user.click(await screen.findByRole('checkbox', { name: /Diego Técnico/ }));
    await user.click(screen.getByRole('button', { name: 'Enviar contacto' }));
    await waitFor(() => expect(envios()[0]?.cita_id).toBe(10));
    await waitFor(() => expect(within(conv).queryByRole('group', { name: 'Respondiendo a' })).not.toBeInTheDocument());
  });

  it('a refusal says why and the retry is the same attempt; another choice is a new one', async () => {
    enviar = () => Promise.reject(falla(502, { detail: 'WhatsApp no pudo enviar el mensaje; probá de nuevo' }));
    const { user, dialogo } = await eligiendo();
    await user.click(await within(dialogo).findByRole('checkbox', { name: /Diego Técnico/ }));
    await user.click(screen.getByRole('button', { name: 'Enviar contacto' }));
    expect(await within(dialogo).findByRole('alert')).toHaveTextContent('WhatsApp no pudo enviar');
    await user.click(screen.getByRole('button', { name: 'Enviar contacto' }));
    await waitFor(() => expect(envios()).toHaveLength(2));
    await user.click(await within(dialogo).findByRole('checkbox', { name: /Taller Norte/ }));
    await user.click(screen.getByRole('button', { name: 'Enviar 2 contactos' }));
    await waitFor(() => expect(envios()).toHaveLength(3));
    const [a, b, c] = envios().map((x) => x.client_id);
    expect(a).toBe(b);
    expect(c).not.toBe(a);
  });

  it('a contact sent whose copy is not stored yet says it will show in a few minutes', async () => {
    enviar = () => Promise.resolve({ status: 202, data: { detail: 'x' } });
    const { user, conv, dialogo } = await eligiendo();
    await user.click(await within(dialogo).findByRole('checkbox', { name: /Diego Técnico/ }));
    await user.click(screen.getByRole('button', { name: 'Enviar contacto' }));
    expect(await within(conv).findByText('Enviado. Aparece en el chat en unos minutos.')).toBeInTheDocument();
    expect(screen.queryByRole('dialog', { name: 'Compartir contacto' })).not.toBeInTheDocument();
  });

  it('up to 20: one more cannot be picked, and one picked can be left out', async () => {
    const items = Array.from({ length: 21 }, (_, i) => ({ nombre: `Demo ${i}`, telefono: String(5491100000100 + i) }));
    agenda = () => Promise.resolve({ data: { linea: 'Ventas general', items } });
    const { user, dialogo } = await eligiendo();
    const casillas = await within(dialogo).findAllByRole('checkbox');
    for (const c of casillas.slice(0, 20)) await user.click(c);
    expect(screen.getByRole('button', { name: 'Enviar 20 contactos' })).toBeEnabled();
    expect(casillas[20]).toBeDisabled();
    await user.click(casillas[0]);
    expect(casillas[20]).toBeEnabled();
  });

  it('an uncertain send is not offered again', async () => {
    enviar = () => Promise.reject(falla(502, { codigo: 'envio_incierto', detail: 'x' }));
    const { user, dialogo } = await eligiendo();
    await user.click(await within(dialogo).findByRole('checkbox', { name: /Diego Técnico/ }));
    await user.click(screen.getByRole('button', { name: 'Enviar contacto' }));
    expect(await within(dialogo).findByRole('alert')).toHaveTextContent('Puede que se haya enviado');
    expect(screen.queryByRole('button', { name: /^Enviar contacto/ })).not.toBeInTheDocument();
    expect(within(dialogo).getByRole('checkbox', { name: /Diego Técnico/ })).toBeDisabled();
  });

  it.each([true, false])("another seller's customer is asked about first (known before: %s)", async (sabido) => {
    if (sabido) ajeno = 'Ana Demo';
    else {
      enviar = () =>
        envios().at(-1).confirmar_cliente_ajeno
          ? Promise.resolve({ status: 201, data: enviada })
          : Promise.reject(falla(409, { codigo: 'cliente_de_otro_vendedor', vendedor: 'Ana Demo', detail: 'x' }));
    }
    const { user, dialogo } = await eligiendo();
    await user.click(await within(dialogo).findByRole('checkbox', { name: /Diego Técnico/ }));
    await user.click(screen.getByRole('button', { name: 'Enviar contacto' }));
    expect(await within(dialogo).findByRole('alert')).toHaveTextContent('Este cliente es de Ana Demo');
    expect(envios()).toHaveLength(sabido ? 0 : 1);
    await user.click(screen.getByRole('button', { name: 'Enviar igual' }));
    await waitFor(() => expect(envios().at(-1)).toMatchObject({ confirmar_cliente_ajeno: true }));
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Compartir contacto' })).not.toBeInTheDocument());
  });

  it('the contacts that cannot be read say why and can be asked again', async () => {
    agenda = () => Promise.reject(falla(409, { detail: 'La línea está desconectada: no se pueden leer sus contactos' }));
    const { user, dialogo } = await eligiendo();
    expect(await within(dialogo).findByRole('alert')).toHaveTextContent('La línea está desconectada');
    agenda = () => Promise.resolve({ data: { linea: 'Ventas general', items: [] } });
    await user.click(within(dialogo).getByRole('button', { name: 'Reintentar' }));
    expect(await within(dialogo).findByText('No hay contactos con teléfono en ese celular')).toBeInTheDocument();
  });

  it('a phone with thousands of contacts shows the first ones and says so', async () => {
    const items = Array.from({ length: 1500 }, (_, i) => ({ nombre: `Demo ${i}`, telefono: String(5491100000000 + i) }));
    agenda = () => Promise.resolve({ data: { linea: 'Ventas general', items } });
    const { dialogo } = await eligiendo();
    expect(await within(dialogo).findByText(/Se ven 100 de 1500/)).toBeInTheDocument();
    expect(within(dialogo).getAllByRole('checkbox')).toHaveLength(100);
  });
});
