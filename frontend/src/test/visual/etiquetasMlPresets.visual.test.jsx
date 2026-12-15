/**
 * Preparación → Etiquetas ML with presets por mensajería, the ML sale price and the Zebra state
 * (etiquetas-presets-mensajeria S1-S8) -- real CSS in Chromium at 1440, both themes: the toolbar wraps inside the
 * window, every shipment shows its price or "sin precio", and the Browser Print permission notice offers Reintentar and
 * Descargar. Invented data. With `VITE_ETIQUETAS_PRESETS_SHOTS_DIR` it takes their screenshots.
 *
 *   VITE_ETIQUETAS_PRESETS_SHOTS_DIR=<dir> pnpm exec vitest run --project=visual etiquetasMlPresets
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import TabEtiquetasML from '../../components/TabEtiquetasML';
import api from '../../services/api';
import { mlPublicationsPresetsAPI } from '../../services/mlPublicationsPresets';
import { listarImpresoras, printZpl } from '../../services/zebraPrint';

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: () => true, permisos: [], cargandoPermisos: false }),
}));
vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));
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

const SHOTS_DIR = import.meta.env.VITE_ETIQUETAS_PRESETS_SHOTS_DIR;

const envio = (id, grupo, precio, cantidad = 1) => ({
  shipment_id: id,
  tipo: 'flex',
  domicilio: 'particular',
  zona: 'cordon_1',
  impreso: false,
  productos: [{ codigo: grupo, descripcion: `Router demo ${grupo}`, cantidad }],
  unidades: cantidad,
  grupo,
  tamano: 'chico',
  precio,
});
const ENVIOS = [
  envio('40000000001', 'RT100', '89999.00'),
  envio('40000000002', 'RT100', '134500.50', 2),
  envio('40000000003', 'RT100', null),
];
const PRESET = {
  id: 1,
  vista: 'etiquetas_ml',
  nombre: 'Moto hasta 150 mil',
  compartido: true,
  editable: true,
  payload: { columns: { visibility: {}, order: [] }, params: { tipo: 'flex', precio_max: '150000', mensajeria: '1' } },
};

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation(async (url) => ({
    data: url === '/logisticas' ? [{ id: 1, nombre: 'Moto Sur', activa: true }] : ENVIOS,
  }));
  api.post.mockImplementation(async (url) =>
    url.endsWith('/conflictos')
      ? { data: { mensajeria: 'Moto Sur', cambiarian: [] } }
      : { data: { zpl: 'ZPL', impresos: ['40000000001'], errores: [], carga_activa: false } },
  );
  mlPublicationsPresetsAPI.list.mockResolvedValue([PRESET]);
  listarImpresoras.mockResolvedValue({ estado: 'ok', impresoras: [{ uid: 'z1', name: 'ZD420' }] });
  printZpl.mockResolvedValue({ method: 'none', success: false, estado: 'permiso' });
});

describe.each(['light', 'dark'])('Etiquetas ML presets (%s)', (theme) => {
  it('toolbar inside the window, prices per shipment, and the permission notice', async () => {
    setTheme(theme);
    await page.viewport(1440, 900);
    const screen = await render(<TabEtiquetasML />);
    await screen.getByRole('button', { name: /^Preset:/ }).click();
    await screen.getByRole('button', { name: 'Aplicar Moto hasta 150 mil' }).click();
    await expect.element(screen.getByText('Mensajería al imprimir: Moto Sur')).toBeVisible();
    await screen.getByRole('button', { name: 'Ver envíos de RT100 — Router demo RT100' }).click();
    await expect.element(screen.getByText('$ 89.999')).toBeVisible();
    await expect.element(screen.getByText('sin precio')).toBeVisible();

    const controles = screen.getByRole('button', { name: /^Preset:/ }).element().parentElement.parentElement;
    expect(controles.scrollWidth).toBeLessThanOrEqual(controles.clientWidth + 1);
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(1440);

    await screen.getByRole('button', { name: 'Imprimir envío 40000000001' }).click();
    // "¿Para cuándo?" before every print (etiquetas-fecha-lote S2), Hoy preselected.
    await expect.element(screen.getByText('¿Para cuándo?')).toBeVisible();
    await expect.element(screen.getByRole('radio', { name: 'Hoy' })).toBeChecked();
    await screen.getByRole('radio', { name: 'Elegir fecha' }).click();
    await expect.element(screen.getByLabelText('Fecha de envío')).toBeVisible();
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/etiquetas-ml-para-cuando-${theme}.png` });
    await screen.getByRole('radio', { name: 'Hoy' }).click();
    await screen.getByRole('button', { name: 'Imprimir', exact: true }).click();
    await expect.element(screen.getByText(/Aceptá el aviso de Zebra Browser Print/)).toBeVisible();
    await expect.element(screen.getByRole('button', { name: 'Reintentar' })).toBeVisible();
    await expect.element(screen.getByRole('button', { name: 'Descargar .zpl' })).toBeVisible();
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/etiquetas-ml-presets-${theme}.png` });
  });
});
