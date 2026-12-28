/**
 * "Ver etiquetas de mañana" in Preparación → Etiquetas ML -- real CSS in Chromium, 1440 and phone: the button with how
 * many there are, tomorrow's list marked, and what ML has not enabled yet apart. Invented data.
 *
 *   VITE_ETIQUETAS_MANANA_SHOTS_DIR=<dir> pnpm exec vitest run --project=visual etiquetasMlManana
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import TabEtiquetasML from '../../components/TabEtiquetasML';
import api from '../../services/api';
import { mlPublicationsPresetsAPI } from '../../services/mlPublicationsPresets';
import { listarImpresoras } from '../../services/zebraPrint';

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: () => true, permisos: [], cargandoPermisos: false }),
}));
vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));
vi.mock('../../services/mlPublicationsPresets', () => ({
  mlPublicationsPresetsAPI: { list: vi.fn(), create: vi.fn(), update: vi.fn(), remove: vi.fn() },
}));
vi.mock('../../services/zebraPrint', () => ({
  ZEBRA_DESCARGA_URL: 'https://www.zebra.com/browser-print',
  ZEBRA_SSL_URL: 'https://127.0.0.1:9101/ssl_support',
  printZpl: vi.fn(),
  descargarZpl: vi.fn(),
  listarImpresoras: vi.fn(),
  guardarImpresora: vi.fn(),
  impresoraGuardada: vi.fn(() => null),
}));

const SHOTS_DIR = import.meta.env.VITE_ETIQUETAS_MANANA_SHOTS_DIR;

const enDias = (n) => {
  const d = new Date(`${new Date().toLocaleDateString('en-CA', { timeZone: 'America/Argentina/Buenos_Aires' })}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
};
const envio = (n, dia, extra = {}) => ({
  shipment_id: `4000000000${n}`,
  tipo: 'colecta',
  domicilio: 'particular',
  zona: null,
  impreso: false,
  fuera: null,
  sin_habilitar: false,
  fecha_despacho: enDias(dia),
  productos: [{ codigo: 'RT100', descripcion: 'Router demo RT100', cantidad: 1 }],
  unidades: 1,
  grupo: 'RT100',
  tamano: 'chico',
  precio: '89999.00',
  ...extra,
});
const switchDemo = { productos: [{ codigo: 'SW8', descripcion: 'Switch demo de 8 puertos', cantidad: 2 }], unidades: 2, grupo: 'SW8' };
const MANANA = [
  envio(1, 1),
  envio(2, 1),
  envio(3, 1, { impreso: true }),
  envio(4, 1, { ...switchDemo, tamano: 'mediano' }),
  envio(5, 1, { sin_habilitar: true, habilita_el: enDias(1) }),
  envio(6, 1, { ...switchDemo, sin_habilitar: true, habilita_el: enDias(1) }),
];

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation(async (url, { params } = {}) => {
    if (url === '/logisticas') return { data: [] };
    if (url.endsWith('/proximo-dia')) {
      return { data: { fecha: enDias(1), para_imprimir: 92, impresas: 101, sin_habilitar: 4 } };
    }
    // As the server: the printed ones only with "Incluir ya impresos".
    const lista = params?.fecha_despacho ? MANANA : [envio(7, 0), envio(8, 0)];
    return { data: lista.filter((e) => params?.incluir_impresos || !e.impreso) };
  });
  mlPublicationsPresetsAPI.list.mockResolvedValue([]);
  listarImpresoras.mockResolvedValue({ estado: 'ok', impresoras: [{ uid: 'z1', name: 'ZD420' }] });
});

const foto = (nombre) => SHOTS_DIR && page.screenshot({ path: `${SHOTS_DIR}/${nombre}.png` });

describe.each([
  ['1440', 1440, 900],
  ['celular', 390, 1100],
])('Etiquetas ML, tomorrow (%s)', (nombre, ancho, alto) => {
  it("shows the button in today's list and tomorrow's list marked, without overflow", async () => {
    setTheme('light');
    await page.viewport(ancho, alto);
    const screen = await render(<TabEtiquetasML />);
    await screen.getByRole('button', { name: 'Colecta', exact: true }).click();
    const boton = screen.getByRole('button', { name: 'Ver etiquetas de mañana (92)' });
    await expect.element(boton).toBeVisible();
    const sinDesborde = () => expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(ancho);
    sinDesborde();
    await foto(`hoy-${nombre}`);

    await boton.click();
    await screen.getByRole('button', { name: /Ver envíos de RT100/ }).click();
    await expect.element(screen.getByText('Estás viendo las etiquetas de mañana')).toBeVisible();
    await expect.element(screen.getByRole('region', { name: 'ML todavía no la habilita' })).toBeVisible();
    sinDesborde();
    await foto(`manana-${nombre}`);

    await screen.getByLabelText('Incluir ya impresos').click();
    await expect.element(screen.getByRole('button', { name: 'Reimprimir envío 40000000003' })).toBeVisible();
    sinDesborde();
    await foto(`manana-con-impresas-${nombre}`);

    await screen.getByRole('button', { name: 'Imprimir lote chico' }).click();
    await expect.element(screen.getByLabelText('Mañana')).toBeChecked();
    await foto(`para-cuando-${nombre}`);
  });
});

describe.each([
  ['1440', 1440, 900],
  ['celular', 390, 1100],
])('Etiquetas ML, zones the mensajería does not do (%s)', (nombre, ancho, alto) => {
  it('says how many and which, without overflow', async () => {
    api.get.mockImplementation(async (url, { params } = {}) => {
      if (url === '/logisticas') return { data: [{ id: 7, nombre: 'ELITE', activa: true }] };
      if (url.endsWith('/proximo-dia')) {
        return { data: { fecha: enDias(1), para_imprimir: 109, impresas: 0, sin_habilitar: 0 } };
      }
      const flex = { tipo: 'flex', zona: 'cordon_3' };
      const fuera = { ...flex, fuera_de_zona: params?.logistica_id ? 'Cañuelas (CP 1814)' : null };
      return { data: [envio(1, 0, flex), envio(2, 0, flex), envio(3, 0, fuera), envio(4, 0, { ...fuera, ...switchDemo })] };
    });
    setTheme('light');
    await page.viewport(ancho, alto);
    const screen = await render(<TabEtiquetasML />);
    await screen.getByRole('button', { name: 'Flex', exact: true }).click();
    await expect.element(screen.getByRole('option', { name: 'ELITE' })).toBeInTheDocument();
    await screen.getByLabelText('Mensajería del preset').selectOptions('7');
    await screen.getByRole('button', { name: 'Ver cuáles' }).click();
    await expect.element(screen.getByText('Cañuelas (CP 1814)').first()).toBeVisible();
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(ancho);
    await foto(`zonas-${nombre}`);
  });
});
