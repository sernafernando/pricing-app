/**
 * Deleted Clásica prices (owner 28/12): the search of Admin → Borrado Clásica, and the product's own button in the
 * Publicaciones ML and Tienda panels, whose modal must look right on pages without Productos' styles. In a real
 * browser at 1440 and 390, both themes. With `VITE_CLASICA_BORRADOS_SHOTS_DIR` it takes the review screenshots.
 * Invented data.
 */
import { describe, it, expect, vi, beforeEach, afterAll } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import api, { clasicaAutoDeleteAPI } from '../../services/api';
import Tienda from '../../pages/Tienda';
import ClasicaAutoDeletePanel from '../../components/clasicaAutoDelete/ClasicaAutoDeletePanel';
import ProductPanel from '../../components/publicacionesMl/ProductPanel';
import { readProduct } from '../../components/publicacionesMl/useProductRows';
import { makeProductRow } from './publicacionesMlFixtures';

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: () => true, tieneAlgunPermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));
const panelState = vi.hoisted(() => ({ value: null }));
vi.mock('../../components/publicacionesMl/panel/useProductPanel', async (importOriginal) => ({
  ...(await importOriginal()),
  default: () => panelState.value,
}));
// Its own read, not what is looked at here.
vi.mock('../../components/publicacionesMl/panel/ProductEnvioChoice', () => ({ default: () => null }));

const SHOTS_DIR = import.meta.env.VITE_CLASICA_BORRADOS_SHOTS_DIR;
const BUTTON = 'Borrado automático Clásica y restaurar';

const deletion = (id, codigo, descripcion, extra = {}) => ({
  id, item_id: id, codigo, descripcion, deleted_at: '2026-12-24T09:30:00Z', source: 'auto', action: 'delete',
  reasons: ['unchanged'], previous_price: 24500, previous_markup: 21.4, kept_markup: null, kept_markup_source: null,
  average_sales_count: null, deleted_by_name: null, restored_at: null, restored_by_name: null, can_restore: true,
  restore_blocked_reason: null, ...extra,
});
const DELETIONS = [
  deletion(1, '7790000000017', 'Cámara IP domo de demostración'),
  deletion(2, '7790000000024', 'Router doble banda de demostración', {
    can_restore: false,
    restore_blocked_reason: 'Sin stock: se puede restaurar cuando el producto vuelva a tener stock.',
  }),
];
const PRODUCTO = {
  item_id: 1, codigo: '7790000000017', descripcion: 'Cámara IP domo de demostración', marca: 'DEMO', categoria: 'CAMARAS',
  stock: 96, moneda_costo: 'USD', costo: 10, costo_ars: 10000, iva: 21, precio_lista_ml: null,
};
const SETTINGS = { stock_days: 30, paused_days: 30, unchanged_days: 45, action: 'delete', safety_markup: 20 };

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem('tienda.vistaNueva', '1');
  panelState.value = {
    summary: readProduct(makeProductRow()), items: [], loading: false, error: null, reload: vi.fn(), loadMore: vi.fn(), hasMore: false,
  };
  vi.spyOn(api, 'get').mockImplementation((url) => {
    if (url === '/productos/tienda') return Promise.resolve({ data: { productos: [PRODUCTO], total: 1 } });
    if (url === '/tipo-cambio/actual') return Promise.resolve({ data: { compra: 1000, venta: 1000 } });
    if (url === '/ml-publications/layouts/tienda') return Promise.resolve({ data: { columns: null, preset_activo_id: null } });
    if (url === '/marcas') return Promise.resolve({ data: { marcas: [] } });
    if (url === '/subcategorias') return Promise.resolve({ data: { categorias: [] } });
    if (url === '/ml-publications/presets' || url === '/offsets-ganancia' || /^\/(auditoria|usuarios\/pms|equipos)/.test(url)) {
      return Promise.resolve({ data: [] });
    }
    return Promise.resolve({ data: {} });
  });
  vi.spyOn(clasicaAutoDeleteAPI, 'getSettings').mockResolvedValue({ data: SETTINGS });
  vi.spyOn(clasicaAutoDeleteAPI, 'getProduct').mockResolvedValue({
    data: { item_id: 1, override: {}, effective: SETTINGS, last_deletion: DELETIONS[0] },
  });
  vi.spyOn(clasicaAutoDeleteAPI, 'listDeletions').mockImplementation(({ search }) => {
    const items = DELETIONS.filter((d) => !search || `${d.codigo} ${d.descripcion}`.toLowerCase().includes(search.toLowerCase()));
    return Promise.resolve({ data: { items, total: items.length, page: 1, page_size: 50 } });
  });
});

afterAll(() => {
  vi.restoreAllMocks();
  localStorage.clear();
});

const shot = async (name) => {
  if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/${name}.png` });
};
const show = (children) =>
  render(
    <MemoryRouter>
      <div style={{ minHeight: '100vh', background: 'var(--cf-bg-app)' }}>{children}</div>
    </MemoryRouter>,
  );

/** The open modal is a framed box inside the screen, with its own background. */
const expectFramedModal = async () => {
  await expect.element(page.getByText('Último borrado')).toBeVisible();
  const modal = document.querySelector('.modal-tesla');
  const box = modal.getBoundingClientRect();
  expect(box.left).toBeGreaterThanOrEqual(0);
  expect(box.right).toBeLessThanOrEqual(window.innerWidth);
  expect(box.bottom).toBeLessThanOrEqual(window.innerHeight + 1);
  expect(getComputedStyle(modal).backgroundColor).not.toBe('rgba(0, 0, 0, 0)');
  await expect.element(page.getByRole('link', { name: 'Ver borrados' })).toBeInTheDocument();
  page.getByRole('link', { name: 'Ver borrados' }).element().scrollIntoView({ block: 'center' });
};

describe.each([
  [1440, 900],
  [390, 844],
])('at %i px', (width, height) => {
  describe.each(['light', 'dark'])('%s theme', (theme) => {
    beforeEach(async () => {
      await page.viewport(width, height);
      setTheme(theme);
    });

    it('Admin finds a deleted price by its code', async () => {
      show(<ClasicaAutoDeletePanel />);
      const search = page.getByRole('searchbox', { name: 'Buscar en los precios borrados' });
      await expect.element(page.getByText('2 borrados')).toBeVisible();
      await userEvent.fill(search, '7790000000017');
      await expect.element(page.getByText('1 borrado', { exact: true })).toBeVisible();
      expect(document.querySelectorAll('tbody tr')).toHaveLength(1);
      expect(search.element().getBoundingClientRect().right).toBeLessThanOrEqual(window.innerWidth);
      search.element().scrollIntoView({ block: 'center' });
      await shot(`admin-buscador-${width}-${theme}`);
    });

    it('Publicaciones ML opens the last deletion from the product panel', async () => {
      show(<ProductPanel filters={{ vista: 'producto' }} productKey="4101" onClose={vi.fn()} onSelectItem={vi.fn()} />);
      const button = page.getByRole('button', { name: BUTTON });
      await expect.element(button).toBeInTheDocument();
      button.element().scrollIntoView({ block: 'center' });
      await shot(`pubml-boton-${width}-${theme}`);
      await userEvent.click(button);
      await expectFramedModal();
      await shot(`pubml-modal-${width}-${theme}`);
    });

    it('Tienda opens it from the Acciones tab', async () => {
      show(<Tienda />);
      await userEvent.click(page.getByText(PRODUCTO.descripcion).first());
      await userEvent.click(page.getByRole('tab', { name: 'Acciones' }));
      const button = page.getByRole('button', { name: BUTTON });
      await expect.element(button).toBeVisible();
      expect(button.element().getBoundingClientRect().right).toBeLessThanOrEqual(window.innerWidth);
      await shot(`tienda-acciones-${width}-${theme}`);
      await userEvent.click(button);
      await expectFramedModal();
      await shot(`tienda-modal-${width}-${theme}`);
      // Escape closes the modal alone: the panel under it stays, and closes with the next one.
      await userEvent.keyboard('{Escape}');
      await expect.element(page.getByText('Último borrado')).not.toBeInTheDocument();
      await expect.element(button).toBeVisible();
      await userEvent.keyboard('{Escape}');
      await expect.element(button).not.toBeInTheDocument();
    });
  });
});
