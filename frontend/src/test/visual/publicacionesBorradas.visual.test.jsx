/**
 * The mark "Publicaciones borradas" on Productos, Tienda (both views) and Items sin MLA: whole beside its product, in both
 * themes, at 1440 and 390. With `VITE_BORRADAS_SHOTS_DIR` it also takes the review screenshots. Invented products.
 */
import { describe, it, expect, vi, beforeEach, afterAll } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import api from '../../services/api';
import Productos from '../../pages/Productos';
import Tienda from '../../pages/Tienda';
import ItemsSinMLA from '../../pages/ItemsSinMLA';

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: () => true, tieneAlgunPermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));

const SHOTS_DIR = import.meta.env.VITE_BORRADAS_SHOTS_DIR;
const LISTAS = ['Clásica', '3 cuotas', '6 cuotas', '9 cuotas', '12 cuotas'];
const producto = (item_id, descripcion, extra) => ({
  item_id, codigo: `DEMO-${item_id}`, descripcion, marca: 'MARCA DEMO', categoria: 'DEMO', subcategoria: 'Demo', stock: 12,
  moneda_costo: 'ARS', costo: 30000, costo_ars: 30000, precio_lista_ml: 52000, markup: 22.5, precio_gremio_sin_iva: 38000,
  precio_gremio_con_iva: 45980, markup_gremio: 20, precio_sugerido_sin_iva: 41000, precio_sugerido_con_iva: 49610,
  markup_sugerido_total: 30, sell_in_out: null, all_deleted: false, listas_sin_mla: LISTAS, listas_con_mla: [], ...extra,
});
const PRODUCTOS = [
  producto(9101, 'Router inventado de doble banda con antenas externas', { all_deleted: true }),
  producto(9102, 'Cámara inventada para exterior'),
  producto(9103, 'Switch inventado', { all_deleted: true }),
];
const STATS = { sin_mla_no_banlist: 3, sin_mla_con_stock: 3, sin_mla_sin_stock: 0, sin_mla_nuevos: 0 };

beforeEach(() => {
  localStorage.clear();
  vi.spyOn(api, 'get').mockImplementation((url) => {
    if (url === '/productos' || url === '/productos/tienda') return Promise.resolve({ data: { productos: PRODUCTOS, total: 3 } });
    if (url === '/items-sin-mla/items-sin-mla') return Promise.resolve({ data: PRODUCTOS });
    if (url === '/stats-dinamicos') return Promise.resolve({ data: STATS });
    if (url === '/tipo-cambio-hoy') return Promise.resolve({ data: { tipo_cambio: 1000 } });
    if (url === '/tipo-cambio/actual') return Promise.resolve({ data: { compra: 1000, venta: 1000 } });
    if (url === '/marcas') return Promise.resolve({ data: { marcas: [] } });
    if (url === '/subcategorias') return Promise.resolve({ data: { categorias: [] } });
    return Promise.resolve({ data: /auditoria|pms|offsets|equipos|items-sin-mla|asignaciones/.test(url) ? [] : {} });
  });
});
afterAll(() => vi.restoreAllMocks());

describe.each([
  ['productos', Productos, null],
  ['tienda', Tienda, '0'],
  ['tienda-nueva', Tienda, '1'],
  ['items-sin-mla', ItemsSinMLA, null],
])('Publicaciones borradas on %s', (name, Page, nueva) => {
  it.each([[1440, 1200, 'light'], [1440, 1200, 'dark'], [390, 844, 'light'], [390, 844, 'dark']])('%i x %i, %s', async (width, height, theme) => {
    if (nueva) localStorage.setItem('tienda.vistaNueva', nueva);
    await page.viewport(width, height);
    setTheme(theme);
    document.body.style.background = 'var(--cf-bg-app)';
    await render(<MemoryRouter initialEntries={['/']}><Page /></MemoryRouter>);
    const marks = page.getByText('Publicaciones borradas', { exact: true });
    await expect.element(marks.first()).toBeInTheDocument();
    expect(marks.elements()).toHaveLength(2);
    // to its row, never sideways: a mark its cell cuts has to fail
    (marks.elements()[0].closest('td, button')).scrollIntoView({ block: 'center', inline: 'nearest' });
    for (const mark of marks.elements()) {
      // whole: neither its own box nor its cell cuts it
      expect(mark.scrollWidth).toBeLessThanOrEqual(mark.clientWidth + 1);
      const cell = mark.closest('td, button')?.getBoundingClientRect();
      if (cell) expect(mark.getBoundingClientRect().right).toBeLessThanOrEqual(cell.right + 1);
    }
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/${name}-${width}-${theme}.png` });
  });
});
