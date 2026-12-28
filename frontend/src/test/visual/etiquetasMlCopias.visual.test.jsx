/**
 * The kept copy of each printed ML label -- real CSS in Chromium at 1440, both themes: Descargar next to Reimprimir, a
 * parcel already with the mensajería found by its number, and the days it is kept in Config Operaciones. Invented data.
 *
 *   VITE_ETIQUETAS_COPIAS_SHOTS_DIR=<dir> pnpm exec vitest run --project=visual etiquetasMlCopias
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import TabEtiquetasML from '../../components/TabEtiquetasML';
import TabTamanosBulto from '../../components/TabTamanosBulto';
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

const SHOTS_DIR = import.meta.env.VITE_ETIQUETAS_COPIAS_SHOTS_DIR;

const envio = (id, extra = {}) => ({
  shipment_id: id,
  tipo: 'flex',
  domicilio: 'particular',
  zona: 'cordon_1',
  impreso: true,
  fuera: null,
  fecha_despacho: '2099-12-28',
  fecha_envio_original: '2026-12-28',
  productos: [{ codigo: 'RT100', descripcion: 'Router demo RT100', cantidad: 1 }],
  unidades: 1,
  grupo: 'RT100',
  tamano: 'chico',
  precio: '89999.00',
  ...extra,
});
const DESPACHADO = envio('40000000009', { fuera: 'despachado' });

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation(async (url, { params } = {}) => {
    if (url === '/logisticas') return { data: [] };
    if (url === '/config-operaciones/tamanos-bulto') {
      return {
        data: {
          chico_max_volumen_cm3: '4000.00',
          chico_max_peso_kg: '1.000',
          mediano_max_volumen_cm3: '20000.00',
          mediano_max_peso_kg: '5.000',
          grande_lado_cm: '60.00',
          auto_cargar: true,
          dias_copia: 7,
        },
      };
    }
    return { data: params?.buscar ? [DESPACHADO] : [envio('40000000001'), envio('40000000002'), envio('40000000003', { impreso: false })] };
  });
  api.post.mockResolvedValue({ data: { zpl: 'ZPL', encontradas: ['40000000001'], sin_copia: ['40000000002'] } });
  mlPublicationsPresetsAPI.list.mockResolvedValue([]);
  listarImpresoras.mockResolvedValue({ estado: 'ok', impresoras: [{ uid: 'z1', name: 'ZD420' }] });
});

const sinDesborde = () => expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(1440);
const foto = (nombre) => SHOTS_DIR && page.screenshot({ path: `${SHOTS_DIR}/${nombre}.png` });

describe.each(['light', 'dark'])('Etiquetas ML copies (%s)', (theme) => {
  it('downloads the copies of the ticked ones, and finds a dispatched one by its number', async () => {
    setTheme(theme);
    await page.viewport(1440, 700);
    const screen = await render(<TabEtiquetasML />);
    const abrir = () => screen.getByRole('button', { name: 'Ver envíos de RT100 — Router demo RT100' }).click();
    await abrir();
    await screen.getByLabelText('Seleccionar envío 40000000001').click();
    await screen.getByLabelText('Seleccionar envío 40000000002').click();
    await screen.getByRole('button', { name: 'Descargar seleccionadas (2)' }).click();
    await expect.element(screen.getByText(/Sin copia guardada: 40000000002/)).toBeVisible();
    // Reimprimir and Descargar on one line.
    const y = (nombre) => screen.getByRole('button', { name: nombre }).element().getBoundingClientRect().top;
    expect(y('Descargar etiqueta 40000000001')).toBeCloseTo(y('Reimprimir envío 40000000001'), 0);
    sinDesborde();
    await foto(`etiquetas-descargar-${theme}`);

    await screen.getByRole('button', { name: 'Flex', exact: true }).click();
    await screen.getByLabelText('Número de envío').fill('40000000009');
    await expect.element(screen.getByText('Ya despachado')).toBeVisible();
    sinDesborde();
    await foto(`etiquetas-despachado-${theme}`);
    await screen.getByRole('button', { name: 'Reimprimir envío 40000000009' }).click();
    await expect.element(screen.getByText(/se imprime la copia guardada/)).toBeVisible();
    await foto(`etiquetas-reimprimir-copia-${theme}`);
  });

  it('the days it is kept are in Config Operaciones', async () => {
    setTheme(theme);
    await page.viewport(1440, 700);
    const screen = await render(<TabTamanosBulto />);
    await expect.element(screen.getByLabelText('Días que se guarda la copia de cada etiqueta impresa')).toHaveValue(7);
    sinDesborde();
    await foto(`config-dias-${theme}`);
  });
});
