/**
 * WhatsApp inbox sections (owner 04/12: "la vista de whatsapp tendría que poderse mover cada sección a gusto del que
 * la usa"), measured in real Chromium at 1440 next to the expanded sidebar, both themes: the saved order and widths
 * are the painted ones, the conversation takes the rest, and the drag handles sit on the edges facing it. Invented
 * names and numbers. Screenshots with VITE_WA_SECCIONES_SHOTS_DIR (review aid, never a committed baseline):
 *
 *   VITE_WA_SECCIONES_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/whatsappSecciones.visual.test.jsx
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
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));

const SHOTS_DIR = import.meta.env.VITE_WA_SECCIONES_SHOTS_DIR;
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
  chat({ chat_id: 2, telefono: '5491100000718', nombre: 'Lucía', cliente: null, cust_id: null, estado: 'pendiente' }),
  chat({ chat_id: 3, telefono: '5491100000333', nombre: 'Taller Norte', cliente: 'Taller Norte SA', cust_id: 101 }),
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
const MENSAJES = [
  mensaje({ id: 10, ts: '2026-12-08T19:05:00Z', texto: '¿Tienen la cámara domo en stock?' }),
  mensaje({ id: 11, ts: '2026-12-09T13:40:00Z', de_mi: true, ack: 3, texto: 'Sí, hay stock', cita: { de_mi: false, texto: '¿Tienen la cámara domo en stock?' } }),
];
const PERSONALIZADO = {
  visibility: { lista: true, conversacion: true, panel: true },
  order: ['panel', 'conversacion', 'lista'],
  widths: { lista: 380, panel: 400 },
};

let guardado;
beforeEach(() => {
  localStorage.clear();
  guardado = { columns: null, preset_activo_id: null };
  vi.spyOn(api, 'put').mockImplementation((url, body) => Promise.resolve({ data: body }));
  vi.spyOn(api, 'get').mockImplementation((url) => {
    if (url === LAYOUT) return Promise.resolve({ data: guardado });
    if (url === '/whatsapp/chats') return Promise.resolve({ data: LISTA });
    if (url === '/whatsapp/chats/1') return Promise.resolve({ data: { chat: CHATS[0], cliente: null, otros_chats: [] } });
    if (url === '/whatsapp/chats/1/mensajes') return Promise.resolve({ data: { items: MENSAJES, hay_mas: false } });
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

const caja = (selector) => document.querySelector(selector).getBoundingClientRect();
const abrirChat = async () => {
  await page.getByText('Electricidad Demo SRL').first().click();
  await expect.element(page.getByText('Sí, hay stock')).toBeVisible();
};
const shot = async (name) => {
  if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/${name}.png`, element: document.getElementById(ROOT_ID) });
};

describe.each(['light', 'dark'])('WhatsApp inbox sections at 1440, %s theme', (theme) => {
  beforeEach(async () => {
    await page.viewport(1440, 900);
    setTheme(theme);
  });

  it('paints the default sections: list 320 px, the conversation the rest, panel 340 px', async () => {
    renderBandeja();
    await abrirChat();
    const lista = caja('section[aria-label="Chats"]');
    const conversacion = caja('section[aria-label="Conversación"]');
    const panel = caja('aside[aria-label="Cliente"]');
    expect(Math.round(lista.width)).toBe(320);
    expect(Math.round(panel.width)).toBe(340);
    expect(lista.right).toBeLessThanOrEqual(conversacion.left + 0.5);
    expect(conversacion.right).toBeLessThanOrEqual(panel.left + 0.5);
    await shot(`01-predeterminado-1440-${theme}`);
  });

  it('paints the saved order and widths, with each handle on the edge facing the conversation', async () => {
    guardado = { columns: PERSONALIZADO, preset_activo_id: null };
    renderBandeja();
    await abrirChat();
    await vi.waitFor(() => {
      if (Math.round(caja('aside[aria-label="Cliente"]').width) !== 400) throw new Error('saved layout not applied yet');
    });
    const panel = caja('aside[aria-label="Cliente"]');
    const conversacion = caja('section[aria-label="Conversación"]');
    const lista = caja('section[aria-label="Chats"]');
    expect(panel.right).toBeLessThanOrEqual(conversacion.left + 0.5);
    expect(conversacion.right).toBeLessThanOrEqual(lista.left + 0.5);
    expect(Math.round(lista.width)).toBe(380);
    expect(conversacion.width).toBeGreaterThanOrEqual(360);
    const borde = (nombre) => caja(`[role="separator"][aria-label="Ancho de ${nombre}"]`);
    expect(Math.abs(borde('Cliente').left + borde('Cliente').width / 2 - panel.right)).toBeLessThanOrEqual(1);
    expect(Math.abs(borde('Chats').left + borde('Chats').width / 2 - lista.left)).toBeLessThanOrEqual(1);
    await shot(`02-personalizado-1440-${theme}`);
    await userEvent.click(page.getByRole('button', { name: 'Secciones' }));
    await expect.element(page.getByRole('button', { name: 'Restablecer' })).toBeVisible();
    await shot(`03-menu-secciones-1440-${theme}`);
  });

  it('without an open chat the saved order holds: the empty conversation takes the rest, the list keeps its place', async () => {
    guardado = { columns: PERSONALIZADO, preset_activo_id: null };
    renderBandeja();
    await expect.element(page.getByText('Elegí un chat para ver la conversación')).toBeVisible();
    await vi.waitFor(() => {
      if (Math.round(caja('section[aria-label="Chats"]').width) !== 380) throw new Error('saved layout not applied yet');
    });
    const vacia = caja('section[aria-label="Conversación"]');
    const lista = caja('section[aria-label="Chats"]');
    expect(vacia.right).toBeLessThanOrEqual(lista.left + 0.5);
    expect(vacia.width).toBeGreaterThan(lista.width);
    expect(document.querySelector('[role="separator"][aria-label="Ancho de Cliente"]')).toBeNull();
    await shot(`04-sin-chat-1440-${theme}`);
  });
});
