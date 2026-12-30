/**
 * The open chat's header with "Contactado por mail" / "Listo" (owner 30/12), measured in real Chromium with every
 * section open: on a laptop the two buttons sat on top of the customer's number and line, and the name was 0 px wide.
 * Now they have their own row. Invented names and numbers. Screenshots with VITE_WA_CIERRE_SHOTS_DIR (review aid):
 *
 *   VITE_WA_CIERRE_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/whatsappCierre.visual.test.jsx
 */
import { describe, it, expect, vi, beforeEach, afterAll } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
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

const SHOTS_DIR = import.meta.env.VITE_WA_CIERRE_SHOTS_DIR;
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
  chat({ chat_id: 1, nombre: 'Martín Rodríguez Demo', linea: 'Línea de Carla' }),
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
let marca; // the open chat's closing mark, if any
const conMarca = () => ({ ...CHATS[0], ...marca });
beforeEach(() => {
  marca = {};
  localStorage.clear();
  vi.spyOn(api, 'put').mockImplementation((url, body) => Promise.resolve({ data: body }));
  vi.spyOn(api, 'get').mockImplementation((url) => {
    if (url === LAYOUT) return Promise.resolve({ data: { columns: null, preset_activo_id: null } });
    if (url === '/whatsapp/chats') return Promise.resolve({ data: { ...LISTA, items: [conMarca(), ...CHATS.slice(1)] } });
    if (url === '/whatsapp/chats/1') return Promise.resolve({ data: { chat: conMarca(), cliente: null, otros_chats: [], puede_responder: true, derivar: { puede: true, motivo: null } } });
    if (url === '/whatsapp/chats/1/mensajes') return Promise.resolve({ data: { items: MENSAJES, hay_mas: false } });
    if (url === '/whatsapp/carpetas') return Promise.resolve({ data: [{ id: 1, nombre: 'Pendientes', orden: 1 }] });
    if (url === '/whatsapp/etiquetas') return Promise.resolve({ data: [] });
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

const box = (element) => element.getBoundingClientRect();
const overlap = (a, b) => a.left < b.right - 0.5 && b.left < a.right - 0.5 && a.top < b.bottom - 0.5 && b.top < a.bottom - 0.5;

/** Every piece inside the header, none on top of another. */
const expectNoOverlap = (header, pieces) =>
  pieces.forEach((piece, i) => {
    expect(box(piece).left).toBeGreaterThanOrEqual(box(header).left);
    expect(box(piece).right).toBeLessThanOrEqual(box(header).right + 0.5);
    pieces.slice(i + 1).forEach((other) => {
      expect(overlap(box(piece), box(other)), `${piece.textContent} / ${other.textContent}`).toBe(false);
    });
  });

// 640: the phone layout (one section at a time).
describe.each([640, 819, 1024, 1181, 1280, 1366, 1440, 1920])('the open chat header at %i px', (width) => {
  it('shows the name, the number, the line and every button, none on top of another', async () => {
    await page.viewport(width, 800);
    setTheme('light');
    renderBandeja();
    await page.getByRole('region', { name: 'Chats' }).getByRole('button', { name: /Electricidad Demo/ }).click();
    await expect.element(page.getByText('Sí, hay stock')).toBeVisible();
    const header = document.querySelector('section[aria-label="Conversación"] header');
    const name = header.querySelector('h2');
    const texts = [name, ...name.nextElementSibling.children];
    const buttons = [...header.querySelectorAll('button')].filter((b) => box(b).width > 0);
    expect(buttons.map((b) => b.textContent)).toEqual(
      expect.arrayContaining(['Contactado por mail', 'Listo (no requiere respuesta)']),
    );
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/cierre-${width}.png`, element: document.getElementById(ROOT_ID) });
    expect(box(name).width).toBeGreaterThanOrEqual(120);
    expectNoOverlap(header, [...texts, ...buttons]);
  });
});

describe.each([640, 1024, 1366])('a chat the system marked, at %i px', (width) => {
  it('says so whole, in the header and in the list', async () => {
    marca = { cierre: 'no_correspondia', closed_by_system: true };
    await page.viewport(width, 800);
    setTheme('light');
    renderBandeja();
    const lista = page.getByRole('region', { name: 'Chats' });
    await expect.element(lista.getByText('Listo · lo marcó el sistema')).toBeVisible();
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/sistema-lista-${width}.png`, element: document.getElementById(ROOT_ID) });
    const enLista = lista.getByText('Listo · lo marcó el sistema').element();
    expect(enLista.scrollWidth).toBeLessThanOrEqual(enLista.clientWidth + 1);
    await lista.getByRole('button', { name: /Electricidad Demo/ }).click();
    await expect.element(page.getByText('Sí, hay stock')).toBeVisible();
    const header = document.querySelector('section[aria-label="Conversación"] header');
    const chip = [...header.querySelectorAll('span')].find((s) => s.textContent === 'Listo · lo marcó el sistema');
    const buttons = [...header.querySelectorAll('button')].filter((b) => box(b).width > 0);
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/sistema-chat-${width}.png`, element: document.getElementById(ROOT_ID) });
    expect(buttons.map((b) => b.textContent)).toContain('Deshacer');
    expect(chip.scrollWidth).toBeLessThanOrEqual(chip.clientWidth + 1);
    expectNoOverlap(header, [header.querySelector('h2'), chip, ...buttons]);
  });
});
