/**
 * "ELITE no hace Cañuelas": the question of every screen that gives a shipment to a logistics, and the notice of the
 * mass assignment -- real CSS in Chromium, 1440 and phone, both themes. Invented data.
 *
 *   VITE_ASIGNAR_IGUAL_SHOTS_DIR=<dir> pnpm exec vitest run --project=visual asignarIgual
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import TabEnviosFlex from '../../components/TabEnviosFlex';
import TabPistoleado from '../../components/TabPistoleado';
import SaleShipments from '../../components/shipments/SaleShipments';
import api from '../../services/api';
import { SHIPMENTS } from '../saleShipmentsFixtures';

vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));
vi.mock('../../contexts/SSEContext', () => ({ useSSE: () => ({ isDegraded: () => false, subscribe: () => () => {} }) }));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: () => {} }));
vi.mock('../../components/MapaEnviosFlex', () => ({ default: () => null }));
vi.mock('../../services/zebraPrint', () => ({ printZpl: vi.fn() }));
vi.mock('../../services/api', () => ({
  documentTemplatesAPI: {},
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}));

const SHOTS_DIR = import.meta.env.VITE_ASIGNAR_IGUAL_SHOTS_DIR;
const ZONA = 'Cañuelas (CP 1814)';
const PREGUNTA = {
  response: {
    status: 409,
    data: { error: { code: 'FUERA_DE_ZONA', message: `ELITE no hace ${ZONA}.`, logistica: 'ELITE', zona: ZONA } },
  },
};
const envio = (n) => ({
  shipping_id: `4700000000${n}`,
  mlreceiver_name: `Persona Demo ${n}`,
  mlstreet_name: 'Calle Inventada',
  mlstreet_number: '742',
  mlzip_code: '1814',
  mlcity_name: 'Cañuelas',
  cordon: 'Cordón 3',
  mlstatus: 'ready_to_ship',
  fecha_envio: '2026-12-29',
  es_manual: false,
});
const ENVIOS = [envio(1), envio(2), envio(3)];
const OPERADOR = { operadorActivo: { id: 7, nombre: 'Operador Demo' }, registrarActividad: () => {} };

beforeEach(() => {
  vi.clearAllMocks();
  sessionStorage.clear();
  sessionStorage.setItem('pistoleado_logisticaId', JSON.stringify('3'));
  sessionStorage.setItem('pistoleado_cajaActiva', JSON.stringify('CAJA 1'));
  api.get.mockImplementation(async (url) => {
    if (url.startsWith('/etiquetas-envio?')) return { data: ENVIOS };
    if (url.startsWith('/logisticas')) return { data: [{ id: 3, nombre: 'ELITE', activa: true, pistoleado_asigna: true }] };
    if (url.endsWith('/envios')) return { data: { ...SHIPMENTS.none, logisticas: [{ id: 3, nombre: 'ELITE' }] } };
    if (url.endsWith('/cordon')) return { data: { cordon: 'Cordón 3' } };
    if (url.endsWith('/stats')) {
      return { data: { pistoleadas: 4, total_etiquetas: 9, pendientes: 5, en_preparacion: 0, por_caja: { 'CAJA 1': 4 } } };
    }
    return { data: [] };
  });
  api.post.mockImplementation(async (url) => {
    if (url.endsWith('conflictos')) return { data: { sobrescribiria: 0 } };
    throw PREGUNTA;
  });
  api.put.mockImplementation(async (url) => {
    if (!url.endsWith('/asignar-masivo')) throw PREGUNTA;
    const afuera = ENVIOS.slice(0, 2).map((e) => ({ shipping_id: e.shipping_id, zona: ZONA }));
    return { data: { ok: true, actualizadas: 1, salteadas: 0, fuera_de_zona: afuera } };
  });
});

const conElite = () =>
  [...document.querySelectorAll('select')].filter((s) => [...s.options].some((o) => o.textContent.trim() === 'ELITE'));

describe.each([
  ['1440', 'light'],
  ['1440', 'dark'],
  ['390', 'light'],
  ['390', 'dark'],
])('Asignar igual at %s px, %s', (ancho, theme) => {
  const preparar = async () => {
    await page.viewport(Number(ancho), 900);
    setTheme(theme);
    document.body.style.background = 'var(--cf-bg-app)';
  };
  const foto = async (nombre) => {
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/3-${nombre}-${ancho}-${theme}.png` });
  };
  /** The question fits, over everything, and both answers are at hand. */
  async function pregunta(screen, cancelar) {
    const caja = screen.getByRole('alertdialog', { name: `ELITE no hace ${ZONA}` });
    await expect.element(caja).toBeVisible();
    const borde = caja.element().getBoundingClientRect();
    expect(borde.left).toBeGreaterThanOrEqual(0);
    expect(borde.right).toBeLessThanOrEqual(Number(ancho));
    for (const nombre of [cancelar, 'Asignar igual']) {
      const boton = caja.getByRole('button', { name: nombre }).element();
      const { left, top, width, height } = boton.getBoundingClientRect();
      expect(boton.contains(document.elementFromPoint(left + width / 2, top + height / 2))).toBe(true);
    }
  }

  it('one label in Envíos Flex, and several at once', async () => {
    await preparar();
    const screen = await render(<TabEnviosFlex />);
    await expect.element(screen.getByText('Persona Demo 1').first()).toBeVisible();
    await vi.waitFor(() => expect(conElite().length).toBeGreaterThan(1));
    const enLaFila = conElite().find((s) => s.closest('tr, li, article, [class*="card" i]') && s.value === '');
    await userEvent.selectOptions(enLaFila, 'ELITE');
    await pregunta(screen, 'Elegir otra');
    await foto('flex-de-a-uno');
    await screen.getByRole('button', { name: 'Elegir otra' }).click();

    // By the DOM: on a phone the floating bar of the first one covers the others until the list is scrolled.
    for (const e of ENVIOS) screen.getByLabelText(`Seleccionar envío ${e.shipping_id}`).first().element().click();
    const asignar = screen.getByRole('button', { name: 'Asignar', exact: true }).first();
    await expect.element(asignar).toBeInTheDocument();
    await userEvent.selectOptions(asignar.element().parentElement.querySelector('select'), 'ELITE');
    await asignar.click();
    await expect.element(screen.getByRole('region', { name: 'Zonas que ELITE no hace' })).toBeVisible();
    await expect.element(screen.getByRole('button', { name: 'Asignar igual' })).toBeVisible();
    // On its own out of the floating bar, which takes the lower half of a phone.
    await screen.getByRole('button', { name: 'Ver cuáles' }).click();
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(Number(ancho));
    await foto('flex-varios');
  });

  it('a scan', async () => {
    await preparar();
    const screen = await render(<TabPistoleado operador={OPERADOR} />);
    const lector = screen.getByPlaceholder('Escanear QR de etiqueta...');
    // As the reader sends it: the JSON of the label's QR and Enter.
    await lector.fill(JSON.stringify({ id: ENVIOS[0].shipping_id }));
    await userEvent.keyboard('{Enter}');
    await pregunta(screen, 'No asignar');
    await foto('pistoleado');
    await screen.getByRole('button', { name: 'No asignar' }).click();
    await expect.element(screen.getByText(/no se asignó ni se pistoleó/)).toBeVisible();
    await foto('pistoleado-no-asignado');
  });

  it('the shipment of a sale, over its window', async () => {
    await preparar();
    const screen = await render(
      <MemoryRouter>
        <SaleShipments saleId={41} version="v1" cancelled={false} unsaved={false} />
      </MemoryRouter>,
    );
    await screen.getByRole('button', { name: 'Cargar envío' }).click();
    await screen.getByLabelText('Logística').selectOptions('ELITE');
    await screen.getByLabelText('CP *').fill('1814');
    await screen.getByRole('button', { name: 'Crear envío' }).click();
    await pregunta(screen, 'Elegir otra');
    await foto('venta');
  });
});
