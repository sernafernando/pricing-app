/** WhatsApp's floating window over a page: inside the screen, beside Mail's, its thread at the end, the customer's data
 * inside it. Invented data. */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import api from '../../services/api';
import { ThemeProvider } from '../../contexts/ThemeContext';
import { useAuthStore } from '../../store/authStore';
import { emptyCompose, useMailComposeStore } from '../../store/mailComposeStore';
import { useChatDrafts } from '../../store/whatsappDraftsStore';
import { useWhatsappWindow } from '../../store/whatsappWindowStore';
import { useWhatsappWindowChoice } from '../../store/whatsappWindowChoiceStore';
import TopBar from '../../components/TopBar';
import ComposeWindow from '../../components/mail/ComposeWindow';
import WhatsappWindow from '../../components/whatsappVentana/WhatsappWindow';
import { setTheme } from './visualHelpers';

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], rol: null, tienePermiso: (p) => /^(whatsapp\.(ver|responder)|mail\.)/.test(p), tieneAlgunPermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));
vi.mock('../../contexts/SSEContext', () => ({ useSSE: () => ({ isDegraded: () => false }) }));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: () => {} }));
vi.mock('../../hooks/useWeather', () => ({ useWeather: () => ({ weather: null }) }));

const DIR = import.meta.env.VITE_WA_WINDOW_SHOTS_DIR;
const last = (texto) => ({ de_mi: false, tipo: 'chat', texto, tiene_media: false, eliminado: false });
const chat = (extra) => ({
  telefono: '5491100000142', nombre: 'Martín', phone_id: 1, linea: 'Ventas general', estado: 'vinculado', volvio_a_escribir: false,
  ultimo_mensaje: '2026-12-30T13:42:00Z', sin_responder_desde: null, ultimo: last('¿Me pasás precio por 10 cámaras C500?'), cust_id: 100,
  cliente: 'Electricidad Demo del Oeste SRL', vendedor: { sm_id: 30, nombre: 'Carla Demo', fuente: 'gbp' }, unread: 0, marked_unread: false, ...extra,
});
const CHATS = [
  chat({ chat_id: 1, unread: 2 }),
  chat({ chat_id: 2, telefono: '5491100000718', nombre: 'Lucía', cliente: null, cust_id: null, estado: 'pendiente', vendedor: null, ultimo: last('Hola, ¿hacen envíos a Rosario?') }),
];
const MESSAGES = Array.from({ length: 30 }, (_, i) => ({
  id: i + 1, ts: `2026-12-30T12:${String(i + 10)}:00Z`, de_mi: i % 3 === 1, tipo: 'chat', texto: `Mensaje número ${i + 1} de una charla larga con un cliente`, ack: i % 3 === 1 ? 3 : null,
  tiene_media: false, media_tipo: null, media_bytes: null, editado: false, eliminado: false, cita: null,
}));
const ANSWERS = {
  '/whatsapp/chats': { items: CHATS, total: 2, conteos: { todos: 2, mios: 1, sin_responder: 1, por_vincular: 1, internos: 0 }, lineas: [{ phone_id: 1, linea: 'Ventas general' }] },
  '/whatsapp/chats/1': { chat: CHATS[0], cliente: null, otros_chats: [], puede_responder: true, derivar: { puede: false, motivo: null } },
  '/whatsapp/chats/1/mensajes': { items: MESSAGES, hay_mas: false },
  '/whatsapp/chats/1/history': { generic: false, sources: ['fuera'] },
  '/whatsapp/chats/1/history/fuera': {
    rows: [
      { key: 'fuera:2', day: '2026-12-18', title: 'Factura A 0001-00001234', amount: 1245300, detail: ['5 productos', 'Reemplaza a la Factura A 0001-00001200'], tags: [{ text: 'Misma venta, refacturada', tone: 'neutro' }], doubt: null, void: false },
      { key: 'fuera:1', day: '2026-11-27', title: 'Factura A 0001-00001190', amount: 386900, detail: ['1 producto'], tags: [], doubt: null, void: false },
    ],
    count: 2, total: 1632200, purchases: 2, last_purchase: '2026-12-18',
  },
  '/whatsapp/unread-chats': { available: true, mine: 2, shared: 1, chats: CHATS },
  '/ml-publications/layouts/whatsapp_ventana': { columns: null, preset_activo_id: null },
  '/mail/mensajes': { no_leidos: 0, mensajes: [] },
  '/notificaciones/stats': { total: 0, no_leidas: 0 },
  '/odoo/calendario/resumen': { hoy: 0, nuevos: 0, eventos_hoy: [], eventos_nuevos: [] },
};

beforeEach(() => {
  localStorage.clear();
  vi.spyOn(api, 'put').mockImplementation((_, data) => Promise.resolve({ data }));
  vi.spyOn(api, 'get').mockImplementation((url) => Promise.resolve({ data: ANSWERS[url] ?? [] }));
  useAuthStore.setState({ user: { id: 17, nombre: 'Carla Demo', username: 'cdemo', rol: 'VENTAS' } });
  useMailComposeStore.setState({ ...emptyCompose, mailboxes: [{ id: 1, direccion: 'ventas@example.com' }] });
  useWhatsappWindowChoice.setState({ floating: true, size: {} });
  useWhatsappWindow.getState().close();
  useChatDrafts.setState({ chats: {} });
});

const win = () => page.getByRole('region', { name: 'Ventana de WhatsApp' });
const rect = (locator) => locator.element().getBoundingClientRect();
const mail = () => page.getByRole('form', { name: 'Redactar mail' });
const openMail = async () => {
  useMailComposeStore.getState().open({ buzon_id: 1, para: ['laura@example.org'], asunto: 'Presupuesto' });
  await expect.element(mail()).toBeVisible();
};
const thread = () => win().element().querySelector('[aria-live="polite"]');
const fromEnd = () => Math.round(thread().scrollHeight - thread().scrollTop - thread().clientHeight);
const mount = async (width, height, theme = 'light') => {
  await page.viewport(width, height);
  localStorage.setItem('theme', theme);
  setTheme(theme);
  await render(
    <MemoryRouter initialEntries={['/tienda']}>
      <ThemeProvider>
        <TopBar />
        <ComposeWindow />
        <WhatsappWindow />
      </ThemeProvider>
    </MemoryRouter>,
  );
};
const openChat = async () => {
  useWhatsappWindow.getState().show(1);
  await expect.element(win().getByText('Mensaje número 30 de')).toBeVisible();
};

describe.each([[1366, 768, 'light'], [1440, 900, 'dark'], [390, 844, 'light'], [390, 844, 'dark']])('at %i x %i, %s', (width, height, theme) => {
  const shot = (name) => DIR && page.screenshot({ path: `${DIR}/${name}-${width}-${theme}.png` });
  const inside = () => {
    const r = rect(win());
    expect(r.left).toBeGreaterThanOrEqual(0);
    expect(r.right).toBeLessThanOrEqual(width);
    expect(r.top).toBeGreaterThanOrEqual(56);
    expect(Math.round(r.bottom)).toBeLessThanOrEqual(height);
    expect(win().element().scrollWidth).toBeLessThanOrEqual(win().element().clientWidth);
  };

  it('from the top bar to a chat, its customer, the bar, with a mail, and the list', async () => {
    await mount(width, height, theme);
    await page.getByRole('button', { name: /^WhatsApp sin leer/ }).click();
    const menu = page.getByRole('dialog', { name: 'WhatsApp sin leer' });
    await expect.element(menu.getByRole('checkbox', { name: 'Abrir los chats en ventana flotante' })).toBeChecked();
    expect(rect(menu).left).toBeGreaterThanOrEqual(0);
    await shot('1-menu');
    await menu.getByRole('link', { name: /Electricidad Demo/ }).click();
    await expect.element(win().getByText('Mensaje número 30 de')).toBeVisible();
    inside();
    expect(fromEnd()).toBeLessThanOrEqual(1);
    await userEvent.fill(win().getByRole('textbox', { name: 'Responder' }), 'Dale, te lo paso');
    const send = rect(win().getByRole('button', { name: 'Enviar', exact: true }));
    expect(send.bottom).toBeLessThanOrEqual(height);
    expect(send.right).toBeLessThanOrEqual(rect(win()).right);
    await shot('2-chat');

    await win().getByRole('button', { name: /Electricidad Demo del Oeste SRL · Carla/ }).click();
    const customer = win().getByRole('dialog', { name: 'Cliente' });
    await expect.element(customer).toBeVisible();
    const [outer, sheet] = [rect(win()), rect(customer)];
    expect(sheet.left).toBeGreaterThanOrEqual(outer.left);
    expect(sheet.right).toBeLessThanOrEqual(outer.right);
    expect(sheet.top).toBeGreaterThan(outer.top);
    expect(sheet.bottom).toBeLessThanOrEqual(outer.bottom);
    await expect.element(customer.getByText('Factura A 0001-00001234')).toBeInTheDocument();
    for (const el of customer.element().querySelectorAll('*')) expect(el.getBoundingClientRect().right).toBeLessThanOrEqual(outer.right);
    await shot('3-cliente');
    await customer.getByRole('button', { name: 'Ver todo' }).click();
    await expect.element(page.getByText('Reemplaza a la Factura A 0001-00001200')).toBeVisible();
    const all = document.querySelector('.modal-tesla');
    const at = all.getBoundingClientRect();
    expect(at.right).toBeLessThanOrEqual(window.innerWidth);
    // Over the floating window, not under it: what is touched at its corners and centre is the modal itself.
    for (const [x, y] of [[at.left + 20, at.top + 20], [at.right - 20, at.bottom - 20], [(at.left + at.right) / 2, (at.top + at.bottom) / 2]]) {
      expect(all.contains(document.elementFromPoint(x, y))).toBe(true);
    }
    await shot('3b-ver-todo');
    all.querySelector('button').click();
    await expect.poll(() => document.querySelector('.modal-tesla')).toBeNull();
    await customer.getByRole('button', { name: 'Cerrar panel del cliente' }).click();

    await win().getByRole('button', { name: 'Minimizar' }).click();
    expect(rect(win()).height).toBeLessThan(60);
    inside();
    await shot('4-minimizada');
    await win().getByRole('button', { name: 'Restaurar' }).click();
    await openMail();
    inside();
    if (width >= 1004) {
      expect(rect(win()).right).toBeLessThanOrEqual(rect(mail()).left);
      await expect.element(win().getByRole('button', { name: 'Minimizar' })).toBeVisible();
    } else {
      await expect.element(win().getByRole('button', { name: 'Restaurar' })).toBeVisible();
    }
    await shot('5-con-mail');
    useMailComposeStore.setState(emptyCompose);
    useWhatsappWindow.getState().show();
    await expect.element(win().getByText('Lucía')).toBeVisible();
    inside();
    await shot('6-lista');
  });
});

it('minimized and back, the thread is where it was: at the end, or further up', async () => {
  await mount(1366, 768);
  await openChat();
  await win().getByRole('button', { name: 'Minimizar' }).click();
  await win().getByRole('button', { name: 'Restaurar' }).click();
  expect(fromEnd()).toBeLessThanOrEqual(1);
  thread().scrollTop = 200;
  await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)));
  await win().getByRole('button', { name: 'Minimizar' }).click();
  await win().getByRole('button', { name: 'Restaurar' }).click();
  expect(Math.round(thread().scrollTop)).toBe(200);
});

it('where both do not fit, the one just opened minimizes the other, and so does a screen that gets smaller', async () => {
  await mount(900, 768);
  await openChat();
  await openMail();
  await expect.element(win().getByRole('button', { name: 'Restaurar' })).toBeVisible();
  await win().getByRole('button', { name: 'Restaurar' }).click();
  await expect.element(mail().getByRole('button', { name: 'Restaurar' })).toBeVisible();
  await expect.element(win().getByRole('button', { name: 'Minimizar' })).toBeVisible();

  await page.viewport(1366, 768);
  await mail().getByRole('button', { name: 'Restaurar' }).click();
  await expect.element(win().getByRole('button', { name: 'Minimizar' })).toBeVisible();
  await page.viewport(900, 768);
  await expect.element(win().getByRole('button', { name: 'Restaurar' })).toBeVisible();
  await expect.element(mail().getByRole('button', { name: 'Minimizar' })).toBeVisible();
});

it('the size the user drags is saved with the tick', async () => {
  await mount(1366, 768);
  await openChat();
  win().element().parentElement.querySelector('[aria-label="Ancho de la ventana"]').focus();
  await userEvent.keyboard('{ArrowLeft}');
  const { width } = rect(win());
  expect(width).toBeGreaterThan(400);
  await vi.waitFor(() =>
    expect(api.put).toHaveBeenCalledWith('/ml-publications/layouts/whatsapp_ventana', {
      columns: { visibility: { flotante: true }, order: [], widths: { ancho: Math.round(width) } },
      preset_activo_id: null,
    }),
  );
});
