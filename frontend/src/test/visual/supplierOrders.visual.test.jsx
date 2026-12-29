/** The new purchases, with invented data. Screenshots with `VITE_ORDERS_SHOTS_DIR`. */
import { beforeEach, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { cdp, page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import ComprasNuevas from '../../pages/ComprasNuevas';
import { answer, detailOf, NEW_IN_ODOO, ORDERS, PESOS_ORDER, RECEPTIONS, withSerials } from '../supplierOrdersFixtures';
import api from '../../services/api';

vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));
vi.mock('../../services/api', async (original) => ({
  ...(await original()),
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn() },
}));

const DIR = import.meta.env.VITE_ORDERS_SHOTS_DIR;
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const ALL = [...RECEPTIONS, ...ORDERS];
const tab = (name) => userEvent.click(page.getByRole('tab', { name, exact: true }));
const press = (name) => userEvent.click(page.getByRole('button', { name, exact: true }));

beforeEach(() => {
  api.get.mockImplementation(async (url, config) => ({ data: answer(url, ALL, config?.params) }));
  api.post.mockReset();
  document.head.append(Object.assign(document.createElement('style'), { textContent: '*{box-sizing:border-box}' })); // the app's own reset
  Object.assign(document.body.style, { background: 'var(--cf-bg-app)', margin: '0' });
});

const approved = detailOf(PESOS_ORDER);
const NOT_SENT = {
  ...approved,
  events: [{ ...approved.events[0], id: 4, kind: 'no_enviado_a_odoo', data: { reason: 'El proveedor: no está en Odoo.' } }, ...approved.events],
};

const SCREENS = [
  ['1-pedidos', '/', async () => {}],
  ['2-nuevo-pedido', '/', async () => {
    await press('Nuevo pedido');
    await userEvent.selectOptions(page.getByLabelText('Moneda *'), 'USD');
    await userEvent.fill(page.getByLabelText('Agregar producto'), 'teclado');
    await userEvent.click(page.getByRole('button', { name: /Teclado de prueba/ }));
    await userEvent.fill(page.getByLabelText('Costo de Teclado de prueba'), '12.5');
  }],
  ['3-detalle-aprobado', '/?pedido=12', async () => {}],
  ['4-cargar-tc', '/?pedido=11', async () => press('Editar TC')],
  ['5-corregir', '/?pedido=12', async () => {
    await press('Corregir');
    await userEvent.fill(page.getByLabelText('Cantidad de Monitor de prueba 24"'), '8');
  }],
  ['7-cuenta-corriente', '/', async () => userEvent.click(page.getByRole('button', { name: 'Cuenta corriente', exact: true }).first())],
  ['8-resolver-faltantes', '/?pedido=25', async () => {}],
  ['9-deposito-recibir', '/?tab=deposito', async () => userEvent.click(page.getByRole('button', { name: new RegExp(`^#${RECEPTIONS[1].number}`) }))],
  ['10-deposito-controlar', '/?tab=deposito', async () => {
    await tab('Sin controlar');
    await userEvent.click(page.getByRole('button', { name: new RegExp(`^#${RECEPTIONS[2].number}`) }));
  }],
  ['11-faltantes-con-resolucion', '/?tab=deposito', async () => {
    await tab('Faltantes con resolución');
    await userEvent.click(page.getByRole('button', { name: new RegExp(`^#${RECEPTIONS[4].number}`) }));
  }],
  ['12-papelera', '/?tab=papelera', async () => {}],
  ['13-sin-clave-pedidos', '/', async () => {}],
  ['14-sin-clave-detalle', '/?pedido=12', async () => {}],
  ['15-sin-clave-deposito', '/?tab=deposito', async () => {}],
  ['16-pago-anulado-deposito', '/?tab=deposito', async () => userEvent.click(page.getByRole('button', { name: new RegExp(`^#${RECEPTIONS[6].number}`) }))],
  ['17-factura-y-pagos', '/?pedido=15', async () => {}],
  ['18-cancelacion-por-la-mitad', '/?pedido=15', async () => {}],
  ['19-aprobacion-lenta', '/', async () => {
    api.post.mockReturnValue(new Promise(() => {}));
    await press('Aprobar');
    await wait(2200);
  }],
  ['20-aprobado-sin-llegar-a-odoo', '/', async () => {
    api.post.mockResolvedValue({ data: NOT_SENT });
    await press('Aprobar');
  }],
  ['21-detalle-sin-llegar-a-odoo', '/?pedido=15', async () => {}],
  ['22-registrar-pago', '/?pedido=15', async () => {
    await press('Registrar pago');
    await userEvent.selectOptions(page.getByLabelText('Fuente de fondos *'), '46');
  }],
  ['23-deposito-con-series', '/?tab=deposito', async () => {
    api.get.mockImplementation(async (url, config) => ({
      data: url.endsWith('/26/recepcion') ? withSerials([6, 0, 0], [2, 0, null]) : answer(url, ALL, config?.params),
    }));
    await tab('Sin controlar');
    await userEvent.click(page.getByRole('button', { name: new RegExp(`^#${RECEPTIONS[2].number}`) }));
    await userEvent.fill(page.getByLabelText('Recibidas de Memoria de prueba 8 GB'), '4');
  }],
];

const NO_KEY = 'No tenés una clave de Odoo activa. Pedile a sistemas que te la habilite: en Odoo todo se hace a tu nombre.';
const withoutKey = async (url, config) => {
  if (config?.params?.process === 'por_recibir') {
    const list = answer(url, ALL, config.params);
    const items = list.items.map((o) => (o.arrival_stopped ? { ...o, arrival_stopped: null, payment_unknown: NO_KEY } : o));
    return { data: { ...list, items, notice: NO_KEY } };
  }
  return { data: answer(url, ALL.map((o) => (o.status === 'aprobado' && !o.reception ? { ...o, process: null, payment_unknown: NO_KEY } : o)), config?.params) };
};

const overlap = (a, b) => a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1;

it.each([1440, 390].flatMap((width) => ['light', 'dark'].flatMap((theme) => SCREENS.map((one) => [width, theme, ...one]))))(
  '%i %s %s',
  async (width, theme, name, path, open) => {
    await page.viewport(1440, 1000);
    setTheme(theme);
    if (name.includes('sin-clave')) api.get.mockImplementation(withoutKey);
    if (name.startsWith('18-')) {
      api.get.mockImplementation(async (url) => ({ data: url.endsWith('/odoo') ? { ...NEW_IN_ODOO, status: 'cancelled' } : answer(url) }));
    }
    if (name.startsWith('21-')) {
      const absent = { ...NEW_IN_ODOO, status: 'absent' };
      api.get.mockImplementation(async (url) => ({ data: url.endsWith('/odoo') ? absent : url.endsWith('/15') ? NOT_SENT : answer(url) }));
    }
    await render(<MemoryRouter initialEntries={[path]}><ComprasNuevas /></MemoryRouter>);
    await wait(400);
    await open();
    await page.viewport(width, 1000);
    await wait(300);
    const box = [...document.querySelectorAll('[role=dialog]')].at(-1);
    const inner = box?.querySelector('[class*=modalBody]');
    const height = box
      ? Math.ceil((box.scrollHeight + (inner ? inner.scrollHeight - inner.clientHeight : 0)) / 0.88) + 40
      : document.body.scrollHeight;
    await page.viewport(width, Math.max(height, 700));
    await wait(200);
    if (DIR) await page.screenshot({ path: `${DIR}/${name}-${width}-${theme}.png` });
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
    const buttons = [...(box?.querySelectorAll('[class*=formActions] button') ?? [])].map((b) => b.getBoundingClientRect());
    buttons.forEach((a, i) => buttons.slice(i + 1).forEach((b) => expect(overlap(a, b)).toBe(false)));
  },
);

it('on paper there is only the sheet, black on white in the dark theme too', async () => {
  vi.spyOn(window, 'print').mockImplementation(() => {});
  await page.viewport(794, 900);
  setTheme('dark');
  await render(<MemoryRouter initialEntries={['/?pedido=12']}><ComprasNuevas /></MemoryRouter>);
  await press('Imprimir');
  const sheet = document.querySelector('[data-print-sheet]');
  expect(getComputedStyle(sheet).display).toBe('none');
  const shown = () => [...document.body.children].filter((e) => e !== sheet && !['SCRIPT', 'STYLE'].includes(e.tagName) && getComputedStyle(e).display !== 'none');
  await cdp().send('Emulation.setEmulatedMedia', { media: 'print' });
  try {
    expect(getComputedStyle(sheet).color).toBe('rgb(0, 0, 0)');
    expect(getComputedStyle(sheet.querySelector('td')).color).toBe('rgb(0, 0, 0)');
    expect(getComputedStyle(document.body).backgroundColor).toBe('rgb(255, 255, 255)');
    expect(shown()).toEqual([]);
    expect(sheet.textContent).toContain(ORDERS[2].number);
    if (DIR) await page.screenshot({ path: `${DIR}/6-imprimir.png` });
    // Once it closes, any other screen prints as always.
    window.dispatchEvent(new Event('afterprint'));
    await expect.poll(() => sheet.isConnected).toBe(false);
    expect(shown().length).toBeGreaterThan(0);
  } finally {
    await cdp().send('Emulation.setEmulatedMedia', { media: '' });
  }
});
