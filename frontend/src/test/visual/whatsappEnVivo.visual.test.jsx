/**
 * The live chat (owner 23/12: "entrar el mensaje como un chat") in real Chromium at 1366 and 1920, both themes, where
 * the thread really scrolls: at the bottom it follows a message that arrives, further up it stays put and offers
 * "1 mensaje nuevo", and "Info. del mensaje" shows the times. Invented names and numbers. Screenshots (review aid,
 * never a committed baseline):
 *
 *   VITE_WA_EN_VIVO_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/whatsappEnVivo.visual.test.jsx
 */
import { describe, it, expect, vi, beforeEach, afterAll } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import api from '../../services/api';
import WhatsappBandeja from '../../pages/WhatsappBandeja';
import Sidebar from '../../components/Sidebar';
import layout from '../../components/AppLayout.module.css';

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({
    permisos: [],
    tienePermiso: (codigo) => codigo.startsWith('whatsapp.'),
    tieneAlgunPermiso: () => true,
    cargandoPermisos: false,
  }),
  PermisosProvider: ({ children }) => children,
}));
const sse = vi.hoisted(() => ({ handlers: new Map() }));
vi.mock('../../hooks/useSSEChannel', async () => {
  const { useEffect, useId } = await import('react');
  return {
    useSSEChannel: (channel, handler) => {
      const id = useId();
      useEffect(() => {
        sse.handlers.set(id, { channel, handler });
        return () => sse.handlers.delete(id);
      });
    },
  };
});

const SHOTS_DIR = import.meta.env.VITE_WA_EN_VIVO_SHOTS_DIR;
const ROOT_ID = 'capturas-root';
const LAYOUT = '/ml-publications/layouts/whatsapp';

const chat = (extra) => ({
  telefono: '5491100000142',
  nombre: 'Martín',
  phone_id: 1,
  linea: 'Ventas general',
  estado: 'vinculado',
  volvio_a_escribir: false,
  ultimo_mensaje: '2026-12-09T13:42:00Z',
  sin_responder_desde: null,
  ultimo: { de_mi: false, tipo: 'chat', texto: '¿Tienen la cámara domo en stock?', tiene_media: false, eliminado: false },
  cust_id: 100,
  cliente: 'Electricidad Demo SRL',
  vendedor: { sm_id: 30, nombre: 'Carla Demo', fuente: 'gbp' },
  ...extra,
});
const CHATS = [
  chat({ chat_id: 1 }),
  chat({ chat_id: 2, telefono: '5491100000718', nombre: 'Lucía', cliente: null, cust_id: null, estado: 'pendiente', unread: 3 }),
  chat({ chat_id: 3, telefono: '5491100000333', nombre: 'Taller Norte', cliente: 'Taller Norte SA', cust_id: 101, marked_unread: true }),
];
const LISTA = {
  items: CHATS,
  total: 3,
  conteos: { todos: 3, mios: 1, sin_responder: 0, por_vincular: 1, internos: 0 },
  lineas: [{ phone_id: 1, linea: 'Ventas general' }],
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
const HOY = new Date().toISOString().slice(0, 10);
const MENSAJES = [
  ...Array.from({ length: 24 }, (_, i) =>
    mensaje({ id: 10 + i, ts: `2026-12-09T13:${String(10 + i)}:00Z`, texto: `Consulta número ${i + 1} por la cámara domo` }),
  ),
  mensaje({
    id: 40,
    ts: `${HOY}T03:10:00Z`,
    de_mi: true,
    ack: 3,
    texto: 'Sí, hay stock',
    delivered_at: `${HOY}T03:11:00Z`,
    read_at: `${HOY}T03:12:00Z`,
  }),
];
const CARPETAS = [
  { id: 10, nombre: 'Clientes grandes', orden: 1 },
  { id: 20, nombre: 'Licitaciones', orden: 2 },
];
const CONTEOS = [
  { carpeta_id: null, total: 14, sin_responder: 3 },
  { carpeta_id: 10, total: 5, sin_responder: 1 },
  { carpeta_id: 20, total: 0, sin_responder: 0 },
];

let guardado;
let mensajes;
beforeEach(() => {
  localStorage.clear();
  mensajes = MENSAJES;
  guardado = { columns: null, preset_activo_id: null };
  vi.spyOn(api, 'put').mockImplementation((url, body) => Promise.resolve({ data: body }));
  vi.spyOn(api, 'get').mockImplementation((url) => {
    if (url === LAYOUT) return Promise.resolve({ data: guardado });
    if (url === '/whatsapp/chats') return Promise.resolve({ data: { ...LISTA, carpetas: CONTEOS } });
    if (url === '/whatsapp/carpetas') return Promise.resolve({ data: CARPETAS });
    if (url === '/whatsapp/etiquetas') return Promise.resolve({ data: [] });
    if (url === '/whatsapp/chats/1') return Promise.resolve({ data: { chat: CHATS[0], cliente: null, otros_chats: [] } });
    if (url === '/whatsapp/chats/1/mensajes') return Promise.resolve({ data: { items: [...mensajes], hay_mas: false } });
    return Promise.resolve({ data: {} });
  });
});

afterAll(() => {
  vi.restoreAllMocks();
  localStorage.clear();
});

const renderBandeja = () =>
  render(
    <MemoryRouter initialEntries={['/whatsapp']}>
      <div id={ROOT_ID} className={layout.appLayout} style={{ height: '100vh', overflow: 'hidden' }}>
        <Sidebar />
        <div className={layout.mainWrapper} data-sidebar-expanded="true" data-sidebar-hidden="false">
          <main className={layout.mainContent} style={{ marginTop: 0 }}>
            <WhatsappBandeja />
          </main>
        </div>
      </div>
    </MemoryRouter>,
  );

const hilo = () => document.querySelector('[aria-live="polite"]');
const distancia = () => hilo().scrollHeight - hilo().scrollTop - hilo().clientHeight;
const llega = (id, texto) => {
  mensajes = [...mensajes, mensaje({ id, ts: `${HOY}T03:${id - 30}:00Z`, texto })];
  sse.handlers.forEach(({ channel, handler }) => {
    if (channel === 'whatsapp:changed') handler({ data: { chats: [{ chat_id: 1, message_ids: [id], new: true }] } });
  });
};
const shot = async (name) => {
  if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/${name}.png` });
};

describe.each([
  [1366, 'light'],
  [1366, 'dark'],
  [1920, 'light'],
  [1920, 'dark'],
])('WhatsApp live chat at %i, %s theme', (ancho, theme) => {
  beforeEach(async () => {
    await page.viewport(ancho, 700);
    setTheme(theme);
  });

  it('follows from the bottom, stays put further up, and shows the times', async () => {
    renderBandeja();
    await page.getByText('Electricidad Demo SRL').first().click();
    await expect.element(page.getByText('Sí, hay stock')).toBeVisible();
    expect(hilo().scrollHeight).toBeGreaterThan(hilo().clientHeight);
    expect(distancia()).toBeLessThan(2);
    // The unread badges stay inside the row, and so does the button that marks the chat as unread.
    const lista = document.querySelector('section[aria-label="Chats"]').getBoundingClientRect();
    for (const texto of ['3 mensajes sin leer', 'Marcado como no leído']) {
      expect(page.getByLabelText(texto).element().getBoundingClientRect().right).toBeLessThanOrEqual(lista.right);
    }
    const noLeido = page.getByRole('button', { name: 'Marcar como no leído' });
    await expect.element(noLeido).toBeVisible();
    const cabecera = noLeido.element().closest('header');
    expect(cabecera.scrollWidth).toBeLessThanOrEqual(cabecera.clientWidth);

    llega(41, 'Perfecto, paso a buscarla');
    await expect.element(page.getByText('Perfecto, paso a buscarla')).toBeVisible();
    expect(distancia()).toBeLessThan(2);
    await vi.waitFor(() => expect(api.get.mock.calls.some(([, c]) => c?.params?.chat_ids)).toBe(true));
    expect(document.querySelectorAll('section[aria-label="Chats"] li')).toHaveLength(3);

    hilo().scrollTop = 120;
    await vi.waitFor(() => {
      if (hilo().scrollTop !== 120) throw new Error('not scrolled yet');
    });
    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    llega(42, '¿Hacen factura A?');
    const boton = page.getByRole('button', { name: '1 mensaje nuevo' });
    await expect.element(boton).toBeVisible();
    expect(hilo().scrollTop).toBe(120);
    const b = boton.element().getBoundingClientRect();
    const h = hilo().getBoundingClientRect();
    expect(b.bottom).toBeLessThanOrEqual(h.bottom);
    expect(b.right).toBeLessThanOrEqual(h.right);
    await shot(`01-nuevos-${ancho}-${theme}`);

    await userEvent.click(boton);
    await vi.waitFor(() => {
      if (distancia() > 1) throw new Error('not at the end yet');
    });
    await userEvent.hover(page.getByText('Sí, hay stock'));
    await shot(`02-abajo-${ancho}-${theme}`);
    await userEvent.click(page.getByRole('button', { name: 'Info. del mensaje' }));
    await expect.element(page.getByText('Entregado', { exact: true })).toBeVisible();
    await shot(`03-info-${ancho}-${theme}`);
  });
});
