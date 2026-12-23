/**
 * Preparación → Etiquetas ML: the presets dropdown above the left sidebar (etiquetas-preset-log-duplicada S1). Owner:
 * "El preset de etiquetas no se puede usar porque queda por debajo de la barra izquierda, está mal hecho el
 * desplegable." -- real CSS in Chromium, the tab inside the app's layout (the real Sidebar and AppLayout classes), at
 * 1440 and 390, both themes: the open menu is inside the window and it is what the user hits at its center and at its
 * left edge, never the sidebar. Invented data. With `VITE_ETIQUETAS_PRESET_MENU_SHOTS_DIR` it takes their screenshots.
 *
 *   VITE_ETIQUETAS_PRESET_MENU_SHOTS_DIR=<dir> pnpm exec vitest run --project=visual etiquetasMlPresetMenu
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import TabEtiquetasML from '../../components/TabEtiquetasML';
import layoutStyles from '../../components/AppLayout.module.css';
import sidebarStyles from '../../components/Sidebar.module.css';
import sectionStyles from '../../components/SidebarSection.module.css';
import api from '../../services/api';
import { mlPublicationsPresetsAPI } from '../../services/mlPublicationsPresets';
import { listarImpresoras } from '../../services/zebraPrint';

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

const SHOTS_DIR = import.meta.env.VITE_ETIQUETAS_PRESET_MENU_SHOTS_DIR;

const ENVIOS = [
  {
    shipment_id: '40000000001',
    tipo: 'flex',
    domicilio: 'particular',
    zona: 'cordon_1',
    impreso: false,
    productos: [{ codigo: 'RT100', descripcion: 'Router demo RT100', cantidad: 1 }],
    unidades: 1,
    grupo: 'RT100',
    tamano: 'chico',
    precio: '89999.00',
  },
];
const preset = (id, nombre, params) => ({
  id,
  vista: 'etiquetas_ml',
  nombre,
  compartido: true,
  editable: true,
  payload: { columns: { visibility: {}, order: [] }, params },
});
const PRESETS = [
  preset(1, 'Moto hasta 150 mil', { tipo: 'flex', precio_max: '150000' }),
  preset(2, 'Turbo cordón 1', { tipo: 'turbo', zona: 'cordon_1' }),
  preset(3, 'Colecta grandes', { tipo: 'colecta', tamano: 'grande' }),
];
const SECCIONES = ['Productos', 'Ventas', 'Preparación', 'Envíos Flex', 'Métricas ML', 'Administración'];

/** The tab where the app puts it: right of the fixed left sidebar, under the top bar's space. */
function EnLaApp() {
  return (
    <div className={layoutStyles.appLayout}>
      <aside className={sidebarStyles.sidebar} data-expanded="true" aria-label="Barra lateral">
        <nav className={sidebarStyles.nav}>
          {SECCIONES.map((s) => (
            <div key={s} className={sectionStyles.sectionHeader}>
              <span className={sectionStyles.title}>{s}</span>
            </div>
          ))}
        </nav>
      </aside>
      <div className={layoutStyles.mainWrapper} data-sidebar-expanded="true">
        <main className={layoutStyles.mainContent}>
          <TabEtiquetasML />
        </main>
      </div>
    </div>
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation(async (url) => ({
    data: url === '/logisticas' ? [{ id: 1, nombre: 'Moto Sur', activa: true }] : ENVIOS,
  }));
  api.post.mockResolvedValue({ data: {} });
  mlPublicationsPresetsAPI.list.mockResolvedValue(PRESETS);
  listarImpresoras.mockResolvedValue({ estado: 'ok', impresoras: [{ uid: 'z1', name: 'ZD420' }] });
});

/** Whether the element the user hits at (x, y) belongs to `menu`. */
const topmostAt = (menu, x, y) => menu.contains(document.elementFromPoint(x, y));

describe.each(['light', 'dark'])('Etiquetas ML presets menu over the sidebar (%s)', (theme) => {
  it.each([
    [1440, 900],
    [390, 844],
  ])('%ix%i: the open menu is inside the window and on top of everything', async (width, height) => {
    setTheme(theme);
    await page.viewport(width, height);
    const screen = await render(<EnLaApp />);
    const trigger = screen.getByRole('button', { name: /^Preset:/ });
    await trigger.click();
    const menu = screen.getByRole('dialog', { name: 'Presets' });
    await expect.element(menu.getByRole('button', { name: 'Aplicar Moto hasta 150 mil' })).toBeVisible();
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/etiquetas-preset-menu-${width}-${theme}.png` });

    const caja = menu.element().getBoundingClientRect();
    expect(caja.left).toBeGreaterThanOrEqual(0);
    expect(caja.top).toBeGreaterThanOrEqual(0);
    expect(caja.right).toBeLessThanOrEqual(window.innerWidth);
    expect(caja.bottom).toBeLessThanOrEqual(window.innerHeight);
    // The center, the left edge (where the sidebar is at 1440) and the first preset's row: the user hits the menu.
    expect(topmostAt(menu.element(), caja.left + caja.width / 2, caja.top + caja.height / 2)).toBe(true);
    expect(topmostAt(menu.element(), caja.left + 4, caja.top + caja.height / 2)).toBe(true);
    const fila = menu.getByRole('button', { name: 'Aplicar Moto hasta 150 mil' }).element().getBoundingClientRect();
    expect(topmostAt(menu.element(), fila.left + 8, fila.top + fila.height / 2)).toBe(true);
    // It opens under its button, not over it.
    expect(caja.top).toBeGreaterThanOrEqual(trigger.element().getBoundingClientRect().bottom);

    await menu.getByRole('button', { name: 'Aplicar Moto hasta 150 mil' }).click();
    await expect.element(screen.getByRole('button', { name: /^Preset: Moto hasta 150 mil/ })).toBeVisible();
    expect(screen.getByRole('dialog', { name: 'Presets' }).elements()).toHaveLength(0);
    screen.unmount();
  });
});
