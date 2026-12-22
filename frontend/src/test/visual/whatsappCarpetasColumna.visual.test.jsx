/**
 * WhatsApp inbox folders column (owner 22/12: "en el whatsapp se puede ordenar las columnas noes la de carpetas, y
 * tampoco se puede achicar para no verla todo el tiempo"), in real Chromium at 1366 and 1920 next to the expanded
 * sidebar, both themes: the folders are one more grid column (200 px), fold to a 52 px rail of icons and move from
 * the Secciones menu. Invented names and numbers. Screenshots with VITE_WA_CARPETAS_SHOTS_DIR (review aid, never a
 * committed baseline):
 *
 *   VITE_WA_CARPETAS_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/whatsappCarpetasColumna.visual.test.jsx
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

const SHOTS_DIR = import.meta.env.VITE_WA_CARPETAS_SHOTS_DIR;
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
beforeEach(() => {
  localStorage.clear();
  guardado = { columns: null, preset_activo_id: null };
  vi.spyOn(api, 'put').mockImplementation((url, body) => Promise.resolve({ data: body }));
  vi.spyOn(api, 'get').mockImplementation((url) => {
    if (url === LAYOUT) return Promise.resolve({ data: guardado });
    if (url === '/whatsapp/chats') return Promise.resolve({ data: { ...LISTA, carpetas: CONTEOS } });
    if (url === '/whatsapp/carpetas') return Promise.resolve({ data: CARPETAS });
    if (url === '/whatsapp/etiquetas') return Promise.resolve({ data: [] });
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
const RIEL = 'nav[aria-label="Carpetas"]';
const LISTA_SEL = 'section[aria-label="Chats"]';
const abrirChat = async () => {
  await page.getByText('Electricidad Demo SRL').first().click();
  await expect.element(page.getByText('Sí, hay stock')).toBeVisible();
};
const shot = async (name) => {
  if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/${name}.png`, element: document.getElementById(ROOT_ID) });
};

describe.each([
  [1366, 'light'],
  [1366, 'dark'],
  [1920, 'light'],
  [1920, 'dark'],
])('WhatsApp folders column at %i, %s theme', (ancho, theme) => {
  beforeEach(async () => {
    await page.viewport(ancho, 900);
    setTheme(theme);
  });

  it('is a 200 px column left of the list, folds to a 52 px rail of icons and unfolds', async () => {
    renderBandeja();
    await expect.element(page.getByRole('button', { name: 'Plegar carpetas' })).toBeVisible();
    await abrirChat();
    expect(Math.round(caja(RIEL).width)).toBe(200);
    expect(caja(RIEL).right).toBeLessThanOrEqual(caja(LISTA_SEL).left + 0.5);
    await shot(`01-carpetas-${ancho}-${theme}`);
    await userEvent.click(page.getByRole('button', { name: 'Plegar carpetas' }));
    await vi.waitFor(() => {
      if (Math.round(caja(RIEL).width) !== 52) throw new Error('not folded yet');
    });
    // Nothing spills out of the rail: every folder button fits inside it.
    const riel = caja(RIEL);
    for (const b of document.querySelectorAll(`${RIEL} button`)) {
      const r = b.getBoundingClientRect();
      expect(r.left).toBeGreaterThanOrEqual(riel.left - 0.5);
      expect(r.right).toBeLessThanOrEqual(riel.right + 0.5);
    }
    expect(caja('section[aria-label="Conversación"]').width).toBeGreaterThanOrEqual(360);
    await shot(`02-plegada-${ancho}-${theme}`);
    await userEvent.click(page.getByRole('button', { name: 'Desplegar carpetas' }));
    await vi.waitFor(() => {
      if (Math.round(caja(RIEL).width) !== 200) throw new Error('not unfolded yet');
    });
  });

  it('moves right of the list from the Secciones menu', async () => {
    renderBandeja();
    await expect.element(page.getByRole('button', { name: 'Plegar carpetas' })).toBeVisible();
    await abrirChat();
    await userEvent.click(page.getByRole('button', { name: 'Secciones' }));
    await userEvent.click(page.getByRole('button', { name: 'Mover Carpetas a la derecha' }));
    await vi.waitFor(() => {
      if (caja(RIEL).left < caja(LISTA_SEL).right - 0.5) throw new Error('not moved yet');
    });
    await shot(`03-movida-${ancho}-${theme}`);
  });
});
