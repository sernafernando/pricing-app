/**
 * Clásica price origin badges (clasica-auto-delete S7): Productos and Tienda show "Prom." (average markup) or "Seg."
 * (safety markup) next to a Clásica price the automatic deletion rule set, and nothing next to a normal price; the
 * Admin → Borrado Clásica table shows a disabled Restaurar with its reason. Light and dark, at 1440. With
 * `VITE_CLASICA_BADGES_SHOTS_DIR` it also takes the review screenshots:
 *
 *   VITE_CLASICA_BADGES_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/clasicaOrigenBadges.visual.test.jsx
 */
import { describe, it, expect, vi, beforeEach, afterAll } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import api, { clasicaAutoDeleteAPI } from '../../services/api';
import Productos from '../../pages/Productos';
import Tienda from '../../pages/Tienda';
import Sidebar from '../../components/Sidebar';
import ClasicaAutoDeletePanel from '../../components/clasicaAutoDelete/ClasicaAutoDeletePanel';
import layout from '../../components/AppLayout.module.css';

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: () => true, tieneAlgunPermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));

const SHOTS_DIR = import.meta.env.VITE_CLASICA_BADGES_SHOTS_DIR;
const ROOT_ID = 'capturas-root';

const producto = (id, codigo, overrides) => ({
  item_id: id,
  codigo,
  descripcion: `Cámara IP Demo Domo 4MP Exterior ${codigo}`,
  marca: 'MARCA DEMO',
  categoria: 'CAMARAS',
  subcategoria: 'Domos',
  stock: 0,
  moneda_costo: 'USD',
  costo: 30,
  costo_ars: 30000,
  tipo_cambio: 1000,
  precio_lista_ml: 52000,
  markup: 22.5,
  precio_gremio_sin_iva: 38000,
  precio_gremio_con_iva: 45980,
  markup_gremio: 20,
  precio_sugerido_sin_iva: 41000,
  precio_sugerido_con_iva: 49610,
  markup_sugerido_total: 30,
  sell_in_out: null,
  clasica_origin: null,
  ...overrides,
});

const PRODUCTOS = [
  producto(9301, 'NORMAL', {}),
  producto(9302, 'PROMEDIO', {
    precio_lista_ml: 61250,
    markup: 23.5,
    clasica_origin: { kind: 'average', markup: 23.5, price: 61250, since: '2026-12-21T12:00:00Z', reasons: ['no_stock'], average_sales_count: 10 },
  }),
  producto(9303, 'SEGURIDAD', {
    precio_lista_ml: 36000,
    markup: 20,
    clasica_origin: { kind: 'safety', markup: 20, price: 36000, since: '2026-12-21T12:00:00Z', reasons: ['paused'], average_sales_count: null },
  }),
];

const DELETIONS = [
  {
    id: 1, item_id: 9301, codigo: 'NORMAL', descripcion: 'Cámara IP Demo Domo 4MP Exterior NORMAL',
    deleted_at: '2026-12-01T10:00:00Z', source: 'auto', action: 'average_markup', reasons: ['no_stock'],
    previous_price: 52000, previous_markup: 22.5, kept_markup: 23.5, kept_markup_source: 'average', average_sales_count: 10,
    deleted_by_name: null, restored_at: null, restored_by_name: null, can_restore: true, restore_blocked_reason: null,
  },
  {
    id: 2, item_id: 9302, codigo: 'PROMEDIO', descripcion: 'Cámara IP Demo Domo 4MP Exterior PROMEDIO',
    deleted_at: '2026-12-02T10:00:00Z', source: 'auto', action: 'safety_markup', reasons: ['paused'],
    previous_price: 61000, previous_markup: 21, kept_markup: 20, kept_markup_source: 'safety', average_sales_count: null,
    deleted_by_name: null, restored_at: null, restored_by_name: null, can_restore: false,
    restore_blocked_reason: 'No se puede restaurar: el producto sigue sin stock.',
  },
];

beforeEach(() => {
  localStorage.clear();
  vi.spyOn(api, 'get').mockImplementation((url) => {
    if (url === '/productos' || url === '/productos/tienda') {
      return Promise.resolve({ data: { productos: PRODUCTOS, total: PRODUCTOS.length } });
    }
    if (url === '/tipo-cambio-hoy') return Promise.resolve({ data: { tipo_cambio: 1000 } });
    if (url === '/tipo-cambio/actual') return Promise.resolve({ data: { compra: 1000, venta: 1000 } });
    if (url.startsWith('/auditoria') || url.startsWith('/usuarios/pms') || url === '/offsets-ganancia' || url.startsWith('/equipos')) {
      return Promise.resolve({ data: [] });
    }
    if (url === '/marcas') return Promise.resolve({ data: { marcas: [] } });
    if (url === '/subcategorias') return Promise.resolve({ data: { categorias: [] } });
    return Promise.resolve({ data: {} });
  });
  vi.spyOn(clasicaAutoDeleteAPI, 'getSettings').mockResolvedValue({
    data: { stock_days: 30, paused_days: 30, action: 'average_markup', safety_markup: 20, updated_at: null, updated_by_name: null },
  });
  vi.spyOn(clasicaAutoDeleteAPI, 'listDeletions').mockResolvedValue({
    data: { items: DELETIONS, total: DELETIONS.length, page: 1, page_size: 50 },
  });
});

afterAll(() => vi.restoreAllMocks());

const shot = async (name) => {
  if (!SHOTS_DIR) return;
  await page.screenshot({ path: `${SHOTS_DIR}/${name}.png`, element: document.getElementById(ROOT_ID) });
};

const renderPage = (Page, path) =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <div id={ROOT_ID} className={layout.appLayout} style={{ height: '100vh', overflow: 'hidden' }}>
        <Sidebar />
        <div className={layout.mainWrapper} data-sidebar-expanded="true" data-sidebar-hidden="false">
          <main className={layout.mainContent} style={{ marginTop: 0 }}>
            <Page />
          </main>
        </div>
      </div>
    </MemoryRouter>,
  );

const fila = (codigo) => [...document.querySelectorAll('tbody tr')].find((tr) => tr.textContent.includes(codigo));

describe.each([
  ['productos', Productos, '/productos'],
  ['tienda', Tienda, '/tienda'],
])('Clásica origin badges on %s', (name, Page, path) => {
  describe.each(['light', 'dark'])('%s theme', (theme) => {
    beforeEach(async () => {
      await page.viewport(1440, 900);
      setTheme(theme);
    });

    it('marks the average and safety prices with a text badge and leaves the normal price alone', async () => {
      renderPage(Page, path);
      await expect.element(page.getByText('PROMEDIO', { exact: false }).first()).toBeVisible();

      expect(fila('NORMAL').querySelector('[data-clasica-origin]')).toBeNull();
      expect(fila('PROMEDIO').querySelector('[data-clasica-origin="average"]').textContent).toBe('Prom.');
      expect(fila('SEGURIDAD').querySelector('[data-clasica-origin="safety"]').textContent).toBe('Seg.');
      expect(fila('PROMEDIO').querySelector('[data-clasica-origin]').getAttribute('title')).toContain('markup promedio');
      expect(fila('SEGURIDAD').querySelector('[data-clasica-origin]').getAttribute('title')).toContain('Regla: publicaciones pausadas.');
      expect(fila('PROMEDIO').textContent).toContain('61.250');

      await shot(`${name}-clasica-origen-1440-${theme}`);
    });
  });
});

describe.each(['light', 'dark'])('Admin Borrado Clásica, %s theme', (theme) => {
  beforeEach(async () => {
    await page.viewport(1440, 900);
    setTheme(theme);
  });

  it('shows a disabled Restaurar with its reason when the product does not meet a condition any more', async () => {
    render(
      <MemoryRouter initialEntries={['/admin']}>
        <div id={ROOT_ID} style={{ padding: 24, background: 'var(--bg-secondary)', minHeight: '100vh' }}>
          <ClasicaAutoDeletePanel />
        </div>
      </MemoryRouter>,
    );
    await expect.element(page.getByText('el producto sigue sin stock', { exact: false }).first()).toBeVisible();

    const botones = [...document.querySelectorAll('tbody button')].filter((b) => b.textContent.trim() === 'Restaurar');
    expect(botones).toHaveLength(2);
    expect(botones[0].disabled).toBe(false);
    expect(botones[1].disabled).toBe(true);

    await shot(`admin-borrado-clasica-restaurar-1440-${theme}`);
  });
});
