/**
 * WhatsApp inbox: attach files, forward messages and reply like WhatsApp (owner 22/12: "no se puede reenviar msj",
 * "no se pueden adjuntar ni archivos ni documentos", "tiene que funcionar como whatsapp"). The backend contracts
 * (`POST /whatsapp/chats/{id}/adjuntos`, `POST /whatsapp/mensajes/{id}/reenviar`) are mocked. Invented data.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import api from '../services/api';
import WhatsappBandeja from './WhatsappBandeja';
import { useChatDrafts } from '../store/whatsappDraftsStore';

vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));
vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(async () => ({ data: null })) } }));
vi.mock('../hooks/useDebounce', () => ({ useDebounce: (v) => v }));
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => false }) }));
vi.mock('../hooks/useIsPhone', () => ({ default: () => false }));

const chat = (id, nombre, telefono) => ({
  chat_id: id,
  telefono,
  nombre,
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
});
const CHAT = chat(1, 'Martín', '5491155550142');
const OTROS = [chat(2, 'Lorena', '5491155550143'), chat(3, 'Pablo', '5491155550144')];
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
  mensaje({ id: 9, ts: '2026-12-03T13:35:00Z', de_mi: true, ack: 3, texto: 'Te paso la lista' }),
  mensaje({ id: 10, ts: '2026-12-03T13:42:00Z', texto: '¿Tienen stock del router?' }),
  mensaje({
    id: 11,
    ts: '2026-12-03T13:44:00Z',
    texto: 'Este de la foto',
    cita: { de_mi: true, texto: null, media_tipo: 'image/jpeg' },
  }),
];
const ADJUNTO = mensaje({
  id: 12,
  ts: '2026-12-03T13:50:00Z',
  de_mi: true,
  ack: 1,
  texto: 'La factura',
  tiene_media: true,
  tipo: 'documentMessage',
  media_tipo: 'application/pdf',
  media_bytes: 2048,
});

function respuestas({ extra = {} } = {}) {
  api.get.mockImplementation((url, config) => {
    if (url === '/whatsapp/chats') {
      const q = config?.params?.q;
      const items = q ? [CHAT, ...OTROS].filter((c) => c.nombre.toLowerCase().includes(q.toLowerCase())) : [CHAT, ...OTROS];
      return Promise.resolve({
        data: {
          items,
          total: items.length,
          conteos: { todos: 3, mios: null, sin_responder: 0, por_vincular: 3, internos: 0 },
          lineas: [{ phone_id: 1, linea: 'Ventas general' }],
        },
      });
    }
    if (url === '/whatsapp/chats/1') {
      return Promise.resolve({ data: { chat: CHAT, cliente: null, otros_chats: [], puede_responder: true, ...extra } });
    }
    if (url === '/whatsapp/chats/1/mensajes') return Promise.resolve({ data: { items: MENSAJES, hay_mas: false } });
    return Promise.reject(new Error(url));
  });
}

async function abrir() {
  const user = userEvent.setup();
  render(<WhatsappBandeja />, { wrapper: MemoryRouter });
  await user.click(await screen.findByRole('button', { name: /Martín/ }));
  const conv = await screen.findByRole('region', { name: 'Conversación' });
  await within(conv).findByText('¿Tienen stock del router?');
  return { user, conv };
}

const pdf = () => new File(['%PDF-1.4 factura'], 'factura.pdf', { type: 'application/pdf' });
const enviado = () => api.post.mock.calls.at(-1);
const burbuja = (conv, texto) => within(conv).getByText(texto).closest('[data-mensaje]');

beforeEach(() => {
  useChatDrafts.setState({ chats: {} }); // what is written stays with its chat, also between tests
  api.get.mockReset();
  api.post.mockReset();
  respuestas();
});

describe('WhatsappBandeja attachments', () => {
  it('picks a file, shows it, sends it with its caption as multipart and puts it in the thread', async () => {
    api.post.mockResolvedValue({ status: 201, data: ADJUNTO });
    const { user, conv } = await abrir();
    await user.upload(within(conv).getByLabelText('Adjuntar archivo'), pdf());
    const elegido = within(conv).getByRole('group', { name: 'Archivo adjunto' });
    expect(elegido).toHaveTextContent('factura.pdf');
    await user.type(within(conv).getByRole('textbox', { name: 'Responder' }), 'La factura');
    await user.click(within(conv).getByRole('button', { name: 'Enviar' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1));
    const [url, cuerpo, config] = enviado();
    expect(url).toBe('/whatsapp/chats/1/adjuntos');
    expect(cuerpo).toBeInstanceOf(FormData);
    expect(cuerpo.get('archivo').name).toBe('factura.pdf');
    expect(cuerpo.get('texto')).toBe('La factura');
    expect(cuerpo.get('client_id')).toEqual(expect.any(String));
    expect(config.onUploadProgress).toEqual(expect.any(Function));
    expect(await within(conv).findByText('La factura')).toBeInTheDocument();
    expect(within(conv).queryByRole('group', { name: 'Archivo adjunto' })).not.toBeInTheDocument();
  });

  it('a file alone (no caption) can be sent, and can be removed before sending', async () => {
    api.post.mockResolvedValue({ status: 201, data: { ...ADJUNTO, texto: null } });
    const { user, conv } = await abrir();
    const input = within(conv).getByLabelText('Adjuntar archivo');
    await user.upload(input, pdf());
    await user.click(within(conv).getByRole('button', { name: 'Quitar archivo' }));
    expect(within(conv).getByRole('button', { name: 'Enviar' })).toBeDisabled();
    await user.upload(input, pdf());
    await user.click(within(conv).getByRole('button', { name: 'Enviar' }));
    await waitFor(() => expect(enviado()[1].get('texto')).toBe(''));
  });

  it('shows the upload progress while sending', async () => {
    let config;
    api.post.mockImplementation((url, cuerpo, c) => {
      config = c;
      return new Promise(() => {});
    });
    const { user, conv } = await abrir();
    await user.upload(within(conv).getByLabelText('Adjuntar archivo'), pdf());
    await user.click(within(conv).getByRole('button', { name: 'Enviar' }));
    await waitFor(() => expect(config).toBeDefined());
    config.onUploadProgress({ loaded: 50, total: 100 });
    expect(await within(conv).findByRole('status')).toHaveTextContent('Subiendo… 50 %');
  });

  it('pasting or dropping a file attaches it', async () => {
    const { conv } = await abrir();
    const caja = within(conv).getByRole('textbox', { name: 'Responder' });
    fireEvent.paste(caja, { clipboardData: { files: [pdf()], items: [], types: ['Files'] } });
    expect(within(conv).getByRole('group', { name: 'Archivo adjunto' })).toHaveTextContent('factura.pdf');
    const foto = new File(['png'], 'foto.png', { type: 'image/png' });
    fireEvent.drop(caja.closest('footer'), { dataTransfer: { files: [foto], types: ['Files'] } });
    expect(within(conv).getByRole('group', { name: 'Archivo adjunto' })).toHaveTextContent('foto.png');
  });

  it('a file over the default 14 MB is refused before uploading', async () => {
    const { user, conv } = await abrir();
    const grande = new File(['x'], 'video.mp4', { type: 'video/mp4' });
    Object.defineProperty(grande, 'size', { value: 15 * 1024 * 1024 });
    await user.upload(within(conv).getByLabelText('Adjuntar archivo'), grande);
    expect(within(conv).getByRole('alert')).toHaveTextContent('supera 14 MB');
    expect(within(conv).queryByRole('group', { name: 'Archivo adjunto' })).not.toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();
  });

  it('the limit is the one the chat says (the backend\'s)', async () => {
    respuestas({ extra: { adjunto_max_mb: 1 } });
    const { user, conv } = await abrir();
    const mediano = new File(['x'], 'lista.xlsx', { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' });
    Object.defineProperty(mediano, 'size', { value: 2 * 1024 * 1024 });
    await user.upload(within(conv).getByLabelText('Adjuntar archivo'), mediano);
    expect(within(conv).getByRole('alert')).toHaveTextContent('supera 1 MB');
  });

  it('a 413 from the proxy (its own HTML page) says the file is too large, with the chat\'s limit', async () => {
    respuestas({ extra: { adjunto_max_mb: 14 } });
    api.post.mockRejectedValue(
      Object.assign(new Error('413'), { response: { status: 413, data: '<html><body>413 Request Entity Too Large</body></html>' } }),
    );
    const { user, conv } = await abrir();
    await user.upload(within(conv).getByLabelText('Adjuntar archivo'), pdf());
    await user.click(within(conv).getByRole('button', { name: 'Enviar' }));
    expect(await within(conv).findByRole('alert')).toHaveTextContent('El archivo supera 14 MB');
    expect(within(conv).queryByRole('button', { name: 'Reintentar' })).not.toBeInTheDocument();
  });

  it('a file can quote a message', async () => {
    api.post.mockResolvedValue({ status: 201, data: ADJUNTO });
    const { user, conv } = await abrir();
    await user.click(within(burbuja(conv, '¿Tienen stock del router?')).getByRole('button', { name: 'Responder este mensaje' }));
    await user.upload(within(conv).getByLabelText('Adjuntar archivo'), pdf());
    await user.click(within(conv).getByRole('button', { name: 'Enviar' }));
    await waitFor(() => expect(enviado()[1].get('cita_id')).toBe('10'));
  });
});

describe('WhatsappBandeja quotes like WhatsApp', () => {
  it('every message, ours and the customer\'s, can be answered', async () => {
    const { conv } = await abrir();
    for (const texto of ['Te paso la lista', '¿Tienen stock del router?']) {
      expect(within(burbuja(conv, texto)).getByRole('button', { name: 'Responder este mensaje' })).toBeInTheDocument();
    }
  });

  it('a quote of a photo without caption says it is a photo', async () => {
    const { conv } = await abrir();
    const cita = within(burbuja(conv, 'Este de la foto')).getByText('Imagen');
    expect(cita).toBeInTheDocument();
  });
});

describe('WhatsappBandeja forward', () => {
  const resultado = (chat_id, extra = {}) => ({ chat_id, estado: 'enviado', mensaje: null, ...extra });

  it('forwards a message to the chats picked in the search and says how each went', async () => {
    api.post.mockResolvedValue({ status: 200, data: { resultados: [resultado(2), resultado(3)] } });
    const { user, conv } = await abrir();
    await user.click(within(burbuja(conv, 'Te paso la lista')).getByRole('button', { name: 'Reenviar este mensaje' }));
    const dialogo = await screen.findByRole('dialog', { name: 'Reenviar mensaje' });
    await user.type(within(dialogo).getByRole('searchbox', { name: 'Buscar chat' }), 'lo');
    await user.click(await within(dialogo).findByRole('checkbox', { name: /Lorena/ }));
    await user.clear(within(dialogo).getByRole('searchbox', { name: 'Buscar chat' }));
    await user.click(await within(dialogo).findByRole('checkbox', { name: /Pablo/ }));
    await user.click(within(dialogo).getByRole('button', { name: 'Reenviar a 2 chats' }));
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/whatsapp/mensajes/9/reenviar', {
        chat_ids: [2, 3],
        client_id: expect.any(String),
        confirmar_cliente_ajeno: [],
      }),
    );
    expect(await within(dialogo).findAllByText('Enviado')).toHaveLength(2);
  });

  it('another seller\'s customer: asks, and "Enviar igual" resends that chat with the confirmation', async () => {
    api.post
      .mockResolvedValueOnce({
        status: 200,
        data: {
          resultados: [
            resultado(2, { estado: 'error', status: 409, codigo: 'cliente_de_otro_vendedor', vendedor: 'Carla Méndez', detail: 'Este cliente es de Carla Méndez.' }),
          ],
        },
      })
      .mockResolvedValueOnce({ status: 200, data: { resultados: [resultado(2)] } });
    const { user, conv } = await abrir();
    await user.click(within(burbuja(conv, 'Te paso la lista')).getByRole('button', { name: 'Reenviar este mensaje' }));
    const dialogo = await screen.findByRole('dialog', { name: 'Reenviar mensaje' });
    await user.click(await within(dialogo).findByRole('checkbox', { name: /Lorena/ }));
    await user.click(within(dialogo).getByRole('button', { name: 'Reenviar a 1 chat' }));
    expect(await within(dialogo).findByText('Este cliente es de Carla Méndez.')).toBeInTheDocument();
    await user.click(within(dialogo).getByRole('button', { name: 'Enviar igual' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(2));
    const [primero, segundo] = api.post.mock.calls.map((c) => c[1]);
    expect(segundo).toEqual({ ...primero, chat_ids: [2], confirmar_cliente_ajeno: [2] });
    expect(await within(dialogo).findByText('Enviado')).toBeInTheDocument();
  });

  it('a refusal of the whole forward (the file is gone) is shown', async () => {
    api.post.mockRejectedValue(
      Object.assign(new Error('410'), { response: { status: 410, data: { detail: 'El archivo ya no está disponible en WhatsApp' } } }),
    );
    const { user, conv } = await abrir();
    await user.click(within(burbuja(conv, 'Te paso la lista')).getByRole('button', { name: 'Reenviar este mensaje' }));
    const dialogo = await screen.findByRole('dialog', { name: 'Reenviar mensaje' });
    await user.click(await within(dialogo).findByRole('checkbox', { name: /Lorena/ }));
    await user.click(within(dialogo).getByRole('button', { name: 'Reenviar a 1 chat' }));
    expect(await within(dialogo).findByRole('alert')).toHaveTextContent('El archivo ya no está disponible en WhatsApp');
  });
});
