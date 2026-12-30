/** Lending a customer's WhatsApp chats or a whole line, against the approved mockup 2. Invented data. PNGs: VITE_LEND_SHOTS_DIR. */
import { it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import api from '../../services/api';
import WhatsappBandeja from '../../pages/WhatsappBandeja';
import Sidebar from '../../components/Sidebar';
import layout from '../../components/AppLayout.module.css';
import { useAuthStore } from '../../store/authStore';

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: (c) => ['whatsapp.ver', 'whatsapp.responder'].includes(c), tieneAlgunPermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));

const DIR = import.meta.env.VITE_LEND_SHOTS_DIR;
const chat = (extra) => ({
  telefono: '5491100000142', nombre: 'Martín', phone_id: 2, linea: 'Ventas Carla', estado: 'vinculado', volvio_a_escribir: false,
  ultimo_mensaje: '2026-12-09T13:42:00Z', sin_responder_desde: null,
  ultimo: { de_mi: false, tipo: 'chat', texto: '¿Tienen la cámara domo en stock?', tiene_media: false, eliminado: false },
  cust_id: 100, cliente: 'Electricidad Demo SRL', vendedor: { sm_id: 30, nombre: 'Carla Demo', fuente: 'gbp' }, ...extra,
});
const CHATS = [chat({ chat_id: 1 }), chat({ chat_id: 2, telefono: '5491100000333', nombre: 'Taller Norte', cliente: 'Taller Norte SA', cust_id: 101 })];
const HASTA = '2027-01-16T02:59:59Z'; // the end of 15/01 in Buenos Aires
const LENT = {
  id: 5, linea_entera: true, otorgado_por: 'Carla Demo', vendedor: 'Carla Demo', linea: 'Ventas Carla', motivo: 'Vacaciones', desde: '2027-01-04T12:00:00Z', hasta: HASTA,
  responde: true, otra_linea: false, responde_linea: 'Ventas Carla', responde_numero: '5491100000200', problema: null,
};
const OTHER = { ...LENT, otra_linea: true, responde_linea: 'Ventas general', responde_numero: '5491100000100' };
const BROKEN = { ...OTHER, responde_linea: 'Ventas Beto', problema: 'Este chat se responde con la línea Ventas Beto, que ahora no podés usar: no se envía nada' };
const mensaje = (extra) => ({ de_mi: false, tipo: 'chat', texto: null, ack: null, tiene_media: false, media_tipo: null, media_bytes: null, editado: false, eliminado: false, cita: null, ...extra });
const MENSAJES = [
  mensaje({ id: 10, ts: '2026-12-09T13:38:00Z', texto: 'Hola, ¿cómo va?' }),
  mensaje({ id: 11, ts: '2026-12-09T13:40:00Z', de_mi: true, ack: 3, texto: 'Todo bien, decime' }),
  mensaje({ id: 12, ts: '2026-12-09T13:42:00Z', texto: '¿Tienen la cámara domo en stock?' }),
];
const GENERAL = { phone_id: 1, linea: 'Ventas general', numero: '5491100000100' };
const CARLAS = { phone_id: 2, linea: 'Ventas Carla', vendedor: 'Carla Demo', numero: '5491100000200' };
const BETOS = { phone_id: 3, linea: 'Ventas Beto', vendedor: 'Beto Demo', numero: '5491100000300' };
const PEOPLE = [
  { usuario_id: 2, nombre: 'Beto Demo', puede_responder: true, responder_con: [GENERAL, BETOS] },
  { usuario_id: 3, nombre: 'Lucía Demo', puede_responder: true, responder_con: [GENERAL] },
  { usuario_id: 4, nombre: 'Raúl Demo', puede_responder: false, responder_con: [] },
];
const REPLIED = [
  mensaje({ id: 13, ts: '2026-12-09T14:05:00Z', de_mi: true, ack: 3, texto: 'Hola Martín, soy Beto. Sí, hay stock.', enviado_por: { nombre: 'Beto Demo' } }),
  mensaje({ id: 14, ts: '2026-12-09T14:06:00Z', de_mi: true, ack: 2, texto: 'Te paso el precio en un rato.', enviado_por: { nombre: 'Beto Demo' }, via_linea: 'Ventas general' }),
];
const loan = (extra) => ({
  usuario_id: 2, usuario: 'Beto Demo', cust_id: null, cliente: null, phone_id: 2, linea: 'Ventas Carla', vendedor: 'Carla Demo', responde: true, responder_phone_id: null,
  responde_linea: null, responde_numero: null, motivo: null, otorgado_por: 'Carla Demo', desde: '2027-01-04T12:00:00Z', hasta: HASTA, estado: 'activo', ...extra,
});
const VACACIONES = { responder_phone_id: 1, responde_linea: 'Ventas general', motivo: 'Vacaciones' };
const LOANS = [
  loan({ id: 5, ...VACACIONES }),
  loan({ id: 6, usuario_id: 3, usuario: 'Lucía Demo', cust_id: 101, cliente: 'Taller Norte SA', desde: '2027-01-11T03:00:00Z', estado: 'por_empezar', motivo: 'Vacaciones' }),
  loan({ id: 7, cust_id: 103, cliente: 'Redes Demo SA', hasta: null, responde: false }),
  loan({ id: 8, usuario_id: 1, usuario: 'Carla Demo', cust_id: 109, cliente: 'Hotel Demo SRL', phone_id: 4, linea: 'Ventas Lucía', vendedor: 'Lucía Demo', hasta: '2027-01-09T02:59:59Z' }),
];
const BETO_LINE = loan({ id: 9, usuario_id: 1, usuario: 'Carla Demo', phone_id: 3, linea: 'Ventas Beto', vendedor: 'Beto Demo', desde: '2027-02-01T03:00:00Z', hasta: '2027-02-13T02:59:59Z', estado: 'por_empezar' });
const READ_ONLY = loan({ id: 7, cust_id: 100, cliente: 'Electricidad Demo SRL', hasta: null, responde: false });
let lines, borrowed, loans, messages, deleted;
beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'], now: new Date('2027-01-04T13:00:00Z') });
  localStorage.clear();
  lines = [CARLAS];
  deleted = [];
  borrowed = null;
  loans = LOANS;
  messages = MENSAJES;
  useAuthStore.setState({ user: { id: 1, nombre: 'Carla Demo' } });
  vi.spyOn(api, 'put').mockImplementation((url, data) => Promise.resolve({ data }));
  vi.spyOn(api, 'post').mockImplementation((url, data) => {
    if (url === '/whatsapp/accesos') loans = [loan({ id: 20, ...data, usuario: 'Beto Demo', hasta: HASTA, desde: '2027-01-04T12:00:00Z', responde_linea: data.responder_phone_id ? 'Ventas general' : null }), ...loans.filter((l) => l.id !== 7)];
    return Promise.resolve({ data: {} });
  });
  vi.spyOn(api, 'delete').mockImplementation((url) => {
    deleted.push(url);
    loans = loans.filter((l) => !url.endsWith(`/${l.id}`));
    return Promise.resolve({ data: null });
  });
  vi.spyOn(api, 'get').mockImplementation((url, options) => {
    const chats = borrowed ? [chat({ chat_id: 1, prestado: true, prestado_de: 'Carla Demo', prestado_hasta: borrowed.hasta }), chat({ chat_id: 3, phone_id: 1, linea: 'Ventas general', telefono: '5491100000718', nombre: 'Lucía', cliente: 'Redes Demo SA', cust_id: 103, vendedor: { sm_id: 31, nombre: 'Beto Demo', fuente: 'gbp' } })] : CHATS;
    if (url === '/ml-publications/layouts/whatsapp') return Promise.resolve({ data: { columns: null, preset_activo_id: null } });
    if (url === '/whatsapp/chats')
      return Promise.resolve({ data: { items: chats, total: 2, conteos: { todos: 2, mios: 1, sin_responder: 0, por_vincular: 0, internos: 0 }, lineas: [{ phone_id: 1, linea: 'Ventas general' }, { phone_id: 2, linea: 'Ventas Carla' }] } });
    if (url === '/whatsapp/chats/1')
      return Promise.resolve({ data: { chat: chats[0], cliente: { vendedor: { nombre: 'Carla Demo' }, telefonos: [], emails: [] }, otros_chats: [], puede_responder: !borrowed?.problema, prestamo: borrowed, puede_prestar: !borrowed } });
    if (url === '/whatsapp/chats/1/mensajes') return Promise.resolve({ data: { items: messages, hay_mas: false } });
    if (url === '/whatsapp/accesos/opciones') return Promise.resolve({ data: { lineas: lines, personas: lines.length ? PEOPLE : [] } });
    if (url === '/whatsapp/accesos') {
      const cust = options?.params?.cust_id;
      return Promise.resolve({ data: cust ? loans.filter((l) => l.cust_id == null || l.cust_id === cust) : loans });
    }
    if (url === '/whatsapp/chats/1/productos') return Promise.resolve({ data: { items: [] } });
    return Promise.resolve({ data: {} });
  });
});

afterEach(() => vi.useRealTimers());

const press = (name) => userEvent.click(page.getByRole('button', { name, exact: true }).first());
const sees = (text) => expect.element(page.getByText(text).first()).toBeVisible();
const openChat = async () => { await userEvent.click(page.getByText('Electricidad Demo SRL').first()); await sees('Todo bien, decime'); };
const openPanel = async () => {
  await openChat();
  if (window.innerWidth < 768) {
    await userEvent.click(document.querySelector('[aria-haspopup="dialog"][aria-controls]'));
    await userEvent.click(page.getByRole('tab', { name: 'Contacto' }));
  } else if (document.querySelector('[aria-label="Ver cliente"]')?.offsetParent) await press('Ver cliente');
  await expect.element(page.getByRole('heading', { name: 'Prestar chats' })).toBeVisible();
  page.getByRole('region', { name: 'Prestar chats' }).element().scrollIntoView({ block: 'nearest' });
};
const fill = async () => {
  await expect.element(page.getByRole('option', { name: 'Beto Demo' })).toBeInTheDocument();
  await userEvent.selectOptions(page.getByLabelText('¿A quién?'), 'Beto Demo');
  await userEvent.fill(page.getByLabelText('Hasta', { exact: true }), '2027-01-15');
  await userEvent.fill(page.getByLabelText('Motivo (opcional)'), 'Vacaciones');
};
const other = async () => {
  await userEvent.click(page.getByLabelText('Responder con otra línea'));
  await userEvent.selectOptions(page.getByLabelText('¿Con cuál?'), 'Ventas general');
};
const confirm = () => userEvent.click([...document.querySelectorAll('.modal-tesla button')].find((b) => b.textContent === 'Prestar'));
const lentLast = () => api.post.mock.calls.filter(([url]) => url === '/whatsapp/accesos').at(-1)[1];
const fromPanel = async () => { await openPanel(); await press('Prestar'); await fill(); };
const NOTE = 'Avisale a Carla Demo.';

const SCREENS = [
  ['01-en-el-panel-del-cliente', openPanel],
  ['02-prestar-un-cliente', fromPanel],
  ['03-prestar-la-linea-entera', async () => { await fromPanel(); await userEvent.click(page.getByLabelText(/La línea entera/)); await sees(/también los nuevos/); }],
  ['04-responder-con-otra-linea', async () => { await fromPanel(); await other(); await sees(/Lo que el cliente conteste entra en Ventas general/); page.getByLabelText('¿Con cuál?').element().scrollIntoView({ block: 'center' }); }],
  ['05-prestado', async () => { await fromPanel(); await other(); await confirm(); await sees('Lee, y responde desde Ventas general, hasta el 15/01'); expect(lentLast()).toEqual({ alcance: 'cliente', cust_id: 100, phone_id: 2, usuario_id: 2, responder_phone_id: 1, motivo: 'Vacaciones', desde: null, hasta: '2027-01-15', reemplazar: false }); }],
  ['06-todos-los-prestados', async () => { await press('Prestados'); await sees('Los que presté'); }],
  ['07-quitar', async () => { await press('Prestados'); await press('Quitar a Beto Demo'); await sees('Beto Demo deja de ver y de responder ahora.'); }],
  ['08-daniela-presta-cualquier-linea', async () => {
    await press('Prestados');
    await sees('Prestados ahora');
    await press('Prestar una línea');
    await expect.element(page.getByLabelText('¿Qué línea?')).toBeVisible();
    await userEvent.selectOptions(page.getByLabelText('¿Qué línea?'), 'Ventas Carla');
    await fill();
  }],
  ['09-quien-cubre-la-lista', async () => { await sees('Cubrís a Carla Demo hasta el 15/01'); }],
  ['10-quien-cubre-responde', async () => { await openChat(); await sees(/Respondés desde Ventas Carla/); }],
  ['11-quien-cubre-responde-con-otra', async () => { await openChat(); await sees(/lo que conteste entra ahí/); }],
  ['12-sin-linea-valida', async () => { await openChat(); await sees(new RegExp(NOTE)); }],
  ['13-al-volver', async () => { await openChat(); await sees(/Salió por Ventas general/); }],
  ['14-panel-con-la-linea-entera', async () => { await openPanel(); await sees('Beto Demo · toda la línea'); }],
  ['15-reemplazar-uno-de-solo-lectura', async () => {
    await openPanel();
    await press('Reemplazar el de Beto Demo');
    await expect.element(page.getByLabelText('¿A quién?')).toHaveDisplayValue('Beto Demo');
    await userEvent.fill(page.getByLabelText('Hasta', { exact: true }), '2027-01-15');
    await sees('Hoy ya los tiene, solo para leer: este préstamo reemplaza al anterior.');
  }],
];
const SETUP = {
  '01': () => { loans = []; },
  '02': () => { loans = []; },
  '03': () => { loans = []; },
  '04': () => { loans = []; },
  '05': () => { loans = []; },
  '08': () => { loans = [...LOANS.slice(0, 3), BETO_LINE]; lines = [BETOS, CARLAS]; useAuthStore.setState({ user: { id: 40, nombre: 'Daniela Demo' } }); },
  '09': () => { borrowed = LENT; },
  10: () => { borrowed = LENT; },
  11: () => { borrowed = OTHER; },
  12: () => { borrowed = BROKEN; },
  13: () => { loans = []; messages = [...MENSAJES, ...REPLIED]; },
  14: () => { loans = [loan({ id: 5, ...VACACIONES })]; },
  15: () => { loans = [READ_ONLY]; },
};

for (const [name, act] of SCREENS) {
  for (const width of [1440, 1366, 390]) {
    for (const theme of ['light', 'dark']) {
      it(`${name} ${width} ${theme}`, async () => {
        SETUP[name.slice(0, 2)]?.();
        await page.viewport(width, { 1440: 900, 1366: 768, 390: 844 }[width]);
        setTheme(theme);
        await render(
          <MemoryRouter initialEntries={['/whatsapp']}>
            <div className={layout.appLayout} style={{ height: '100vh', overflow: 'hidden' }}>
              {width > 390 && <Sidebar />}
              <div className={layout.mainWrapper} data-sidebar-expanded="true" data-sidebar-hidden={String(width === 390)}>
                <main className={layout.mainContent} style={{ marginTop: 0 }}><WhatsappBandeja /></main>
              </div>
            </div>
          </MemoryRouter>,
        );
        await sees('Electricidad Demo SRL');
        try {
          await act();
          expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
        } finally {
          if (DIR) await page.screenshot({ path: `${DIR}/${name}-${width}-${theme}.png` });
        }
      });
    }
  }
}

const show = async () => {
  await page.viewport(1440, 900);
  setTheme('light');
  await render(
    <MemoryRouter initialEntries={['/whatsapp']}>
      <WhatsappBandeja />
    </MemoryRouter>,
  );
  await sees('Electricidad Demo SRL');
};
const buttons = (name) => page.getByRole('button', { name, exact: true }).elements().length;

it('removes a loan and says what stops', async () => {
  await show();
  await press('Prestados');
  await press('Quitar a Lucía Demo');
  await sees('El préstamo no va a empezar.');
  await press('Sí, quitar');
  await expect.element(page.getByText('Taller Norte SA · Lucía Demo')).not.toBeInTheDocument();
  expect(deleted).toEqual(['/whatsapp/accesos/6']);
});

it('replaces a read-only loan in one go', async () => {
  loans = [READ_ONLY];
  await show();
  await openPanel();
  await press('Reemplazar el de Beto Demo');
  await userEvent.click(page.getByLabelText('Sin fecha: hasta que lo quite'));
  await userEvent.click([...document.querySelectorAll('.modal-tesla button')].find((b) => b.textContent === 'Reemplazar'));
  await sees('Lee y responde, hasta el 15/01');
  expect(lentLast()).toMatchObject({ alcance: 'cliente', cust_id: 100, usuario_id: 2, hasta: null, reemplazar: true });
});

it('says why a loan was not made and keeps the form', async () => {
  loans = [];
  await show();
  await openPanel();
  await press('Prestar');
  await fill();
  api.post.mockRejectedValueOnce({ response: { status: 409, data: { error: { message: 'Esa persona ya tiene ese préstamo' } } } });
  await confirm();
  await expect.element(page.getByRole('alert')).toHaveTextContent('Esa persona ya tiene ese préstamo');
  await expect.element(page.getByLabelText('¿A quién?')).toHaveDisplayValue('Beto Demo');
});

it('shows only what I cover to who lends nothing', async () => {
  lines = [];
  loans = [LOANS[3]];
  await show();
  await press('Prestados');
  await sees('Los que me prestaron');
  expect([buttons('Prestar una línea'), buttons('Quitar a Carla Demo')]).toEqual([0, 0]);
});

it('answering by another line offers no quote nor edit of the lent chat', async () => {
  borrowed = OTHER;
  await show();
  await openChat();
  await sees(/lo que conteste entra ahí/);
  expect(document.querySelectorAll('[aria-label^="Responder este mensaje"], [aria-label^="Editar este mensaje"]').length).toBe(0);
});

it('a loan that ends with the chat open closes it', async () => {
  borrowed = { ...LENT, hasta: '2027-01-04T13:00:01Z' };
  await show();
  await openChat();
  const get = api.get.getMockImplementation();
  api.get.mockImplementation((url, options) => (url.startsWith('/whatsapp/chats/1') ? Promise.reject({ response: { status: 404, data: { detail: 'Chat no encontrado' } } }) : get(url, options)));
  vi.setSystemTime(new Date('2027-01-04T13:00:10Z'));
  await expect.element(page.getByText('Chat no encontrado'), { timeout: 8000 }).toBeVisible();
  await expect.element(page.getByText('Todo bien, decime')).not.toBeInTheDocument();
}, 20000);
