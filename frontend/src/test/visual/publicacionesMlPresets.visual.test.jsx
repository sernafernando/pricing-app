/**
 * Publicaciones ML column order and presets (pubml-columnas-presets S1, S3) -- the real page, real CSS, real
 * Chromium and real dnd-kit: the column picker with a keyboard drag in progress and the presets menu, in both themes,
 * inside the window; the single preset list of every view, each tagged with its view, at 1440. With
 * `VITE_PUBML_PRESETS_SHOTS_DIR` it takes their screenshots.
 *
 *   VITE_PUBML_PRESETS_SHOTS_DIR=<dir> pnpm exec vitest run --project=visual publicacionesMlPresets
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import PublicacionesML from '../../pages/PublicacionesML';
import { publicacionesMlAPI } from '../../services/api';
import { mlPublicationsPresetsAPI } from '../../services/mlPublicationsPresets';
import { FACETS, ITEMS_RESPONSE, KPIS_RESPONSE } from './publicacionesMlFixtures';

let canSeeMargin = false;
let canSeeKpis = true;
// One function for every render, as the real context's `tienePermiso` is: hooks that read on its change (the
// prearmadas badge) would otherwise cancel their own read on each render.
const tienePermiso = (permiso) => {
  if (permiso === 'ml_metricas.ver_ganancia') return canSeeMargin;
  if (permiso === 'ml_metricas.ver') return canSeeKpis;
  return true;
};
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({
    permisos: [],
    tienePermiso,
    cargandoPermisos: false,
  }),
  PermisosProvider: ({ children }) => children,
}));

vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));
// The product panel's publication tree (Productos' `ProductoMLAsPanel`): the product's publication, collapsed.
const DEFAULT_TREE = vi.hoisted(() => ({
  data: {
    item_id: 4101,
    tree: {
      level: 0,
      kind: 'producto',
      label: 'Router Archer AX55',
      children: [
        { level: 1, kind: 'publicacion', mla: 'MLA1100000005', label: 'Router TP-Link Archer AX55 por color', pricelist_id: 4, publication_status: 'active', children: [] },
      ],
    },
    skipped_anomalous_edges: 0,
    skipped_edges: [],
  },
}));
// The reads of `api.get` the page makes: Productos' Tienda Nube card surcharge (the Web Transf. hint) and the
// Auditoría panel's users and kinds, the long ones as in production; every other read, an empty list.
const API_GETS = vi.hoisted(() => ({
  '/markups-tienda/config/porcentaje_tarjeta_tn': { valor: 25 },
  '/auditoria/usuarios': {
    usuarios: [
      { id: 1, nombre: 'Gabriel DeMarco' },
      { id: 2, nombre: 'leandrorochagausson' },
      { id: 3, nombre: 'Agustina Montivero' },
    ],
  },
  '/auditoria/tipos-accion': {
    tipos: ['modificar_precio_clasica', 'modificar_precio_web', 'modificar_porcentaje_rebate', 'desmarcar_out_of_cards', 'activar_web_transferencia'],
  },
}));
vi.mock('../../services/api', () => ({
  // The product ficha's Mercado tab (Nubimetrics) asks only on a click: never here.
  nubimetricsAPI: { mercado: vi.fn() },
  // The product panel's Clásica deletion window (Precios tab) asks only on a click: never here.
  clasicaAutoDeleteAPI: { getSettings: vi.fn(), getProduct: vi.fn() },
  // The product ficha reads its costo SI override (costo-si-override): none, read-only.
  costoSiOverrideAPI: {
    leer: vi.fn(() =>
      Promise.resolve({
        data: {
          moneda: 'USD',
          inicio: null,
          costo_si_actual: null,
          puede_editar: false,
          vigente_id: null,
          overrides: [],
          opciones: { sell_in_alcances: [], sell_in_lineas: [], sell_out_tipos: [], sell_out_campanas: [] },
        },
      }),
    ),
    crear: vi.fn(),
    anular: vi.fn(),
  },
  default: {
    get: vi.fn((url) => Promise.resolve({ data: API_GETS[url] ?? [] })),
    // Only the prearmadas badge posts here: two ready for every product asked.
    post: vi.fn((url, body) =>
      Promise.resolve({ data: { stats: Object.fromEntries((body?.items ?? []).map(({ item_id }) => [item_id, { exact: 2, upgrade: 0 }])) } }),
    ),
    interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } },
  },
  pxqAPI: { getLive: vi.fn(), getMarkup: vi.fn(), createTier: vi.fn(), updateTier: vi.fn(), deleteTier: vi.fn(), sync: vi.fn(), adoptLive: vi.fn() },
  // `/view/facets` (pubml-lentitud T2) answers the facets the current `items` mock carries, without counting as an
  // `items` call: the counts of the screen are those `/items?facets=true` answered before the split.
  publicacionesMlAPI: ((api) =>
    Object.assign(api, {
      facets: vi.fn((params, config) =>
        Promise.resolve(api.items.getMockImplementation()?.({ ...params, facets: true }, config)).then((r) => ({ data: r?.data?.facets ?? null })),
      ),
    }))({ items: vi.fn(), products: vi.fn(), variations: vi.fn(), groups: vi.fn(), detail: vi.fn(), events: vi.fn(), history: vi.fn(), enqueue: vi.fn(), setItemStatus: vi.fn(), statusItemIds: vi.fn(), statusBulk: vi.fn(), kpis: vi.fn(), stats: vi.fn(() => Promise.resolve({ data: { stats: { total: 40, con_stock: 30, con_precio: 35, con_stock_sin_precio: 3, nuevos: 5, nuevos_sin_precio: 2, oferta_sin_rebate: 4 }, can_see_margin: false } })), productIds: vi.fn(() => Promise.resolve({ data: { item_ids: [4101, 4102], count: 2, sin_producto: 1 } })), productEnvio: vi.fn(() => new Promise(() => {})), saveProductEnvio: vi.fn(), productLinks: vi.fn(() => Promise.resolve({ data: { units: [] } })), setProductLink: vi.fn(), setProductLinkNone: vi.fn(), revertProductLinkAuto: vi.fn(), searchProducts: vi.fn() }),
  productosPropiosAPI: {
    get: vi.fn(() =>
      Promise.resolve({
        data: { item_id: 4101, codigo: '6935364099589', descripcion: 'Router Archer AX55', ean: '6935364099589', ean_manual: false, sku: 'ARCHER-AX55', sku_manual: false, sku_candidatos: ['ARCHER-AX55'], can_edit: false },
      }),
    ),
    save: vi.fn(),
    chooseSource: vi.fn(),
    saveDatos: vi.fn(),
  },
  mlItemOverridesAPI: { get: vi.fn(), save: vi.fn(), pushToMl: vi.fn() },
  productoBanlistAPI: { add: vi.fn() },
  productoMaestroAPI: { listar: vi.fn(), leer: vi.fn(), guardar: vi.fn() },
  productoSpecsAPI: { leer: vi.fn(), guardar: vi.fn(), precargar: vi.fn(), campos: vi.fn(), valores: vi.fn() },
  productoImagenesAPI: { leer: vi.fn(), subirFoto: vi.fn(), subirLogo: vi.fn(), volverAlLogoDeFabrica: vi.fn(), marcarPantalla: vi.fn(), foto: vi.fn(), imagen: vi.fn(), zip: vi.fn() },
  productoTnVinculosAPI: { leer: vi.fn(), candidatos: vi.fn(), vincular: vi.fn() },
  productoMarcasAPI: { listar: vi.fn() },
  productoCategoriasAPI: { listar: vi.fn() },
  promocionesAPI: { getPromocionesItem: vi.fn(), getMarkupParaPrecio: vi.fn(() => Promise.resolve({ data: { nuestro_markup: null } })), descartarHayMejores: vi.fn(), refreshItemPromociones: vi.fn(), confirmarSinPromosML: vi.fn(), getCompetenciaCatalogo: vi.fn(), refreshCompetenciaCatalogo: vi.fn() },
  productosAPI: {
    getProductoTree: vi.fn(() => Promise.resolve(DEFAULT_TREE)),
    marcas: vi.fn(() => Promise.resolve({ data: { marcas: [] } })),
    categorias: vi.fn(() => Promise.resolve({ data: { categorias: [] } })),
    subcategorias: vi.fn(() => Promise.resolve({ data: { categorias: [] } })),
    pms: vi.fn(() => Promise.resolve({ data: [] })),
    // Productos' prices of the products on show (S11): Normal, Cuotas and PVP columns.
    listar: vi.fn(() =>
      Promise.resolve({
        data: {
          productos: [
            { item_id: 4101, descripcion: 'Router Archer AX55', marca: 'TP-LINK', categoria: 'REDES', stock: 12, costo: 95.5, moneda_costo: 'USD',
              precio_lista_ml: 189999, markup: 24.3, participa_rebate: true, precio_rebate: 197911, markup_rebate: 21.1,
              precio_3_cuotas: 209999, markup_3_cuotas: 18.2, precio_6_cuotas: 229999, markup_6_cuotas: 15.4,
              precio_pvp: 239999, markup_pvp: 31.9, has_catalog: true, catalog_status: 'winning', catalog_winner_price: 189999,
              tn_price: 249999, tn_promotional_price: 229999, tn_has_promotion: true,
              participa_web_transferencia: true, precio_web_transferencia: 179899, markup_web_real: 17.6, porcentaje_markup_web: 6.5,
              preservar_porcentaje_web: true },
            { item_id: 4102, precio_lista_ml: 45999, markup: -3.2, mejor_oferta_precio: 41399, mejor_oferta_markup: -0.098,
              mejor_oferta_porcentaje_rebate: 12.5, mejor_oferta_monto_rebate: 5174.88, mejor_oferta_fecha_hasta: '2026-11-30',
              mejor_oferta_pvp_seller: 47999, tn_price: 52999 },
          ],
          total: 2,
        },
      }),
    ),
    auditoria: vi.fn(() =>
      Promise.resolve({
        data: [
          {
            id: 2,
            item_id: 4101,
            usuario_nombre: 'Ana Pérez',
            usuario_email: 'ana.perez@example.com',
            tipo_accion: 'modificar_precio_clasica',
            valores_anteriores: { precio_lista_ml: 98500, markup_calculado: 12.5 },
            valores_nuevos: { precio_lista_ml: 102000.5, markup_calculado: 15.25 },
            fecha_cambio: '2026-10-20T14:30:00',
            comentario: 'Ajuste por la lista nueva del proveedor, con un comentario largo para ver cómo corta',
          },
          {
            id: 1,
            item_id: 4101,
            usuario_nombre: 'Juan Gómez',
            usuario_email: 'juan@example.com',
            tipo_accion: 'ml_vinculo_manual',
            valores_anteriores: null,
            valores_nuevos: { item_id: 'MLA1100000001', variation_id: null, producto: { item_id: 4101, codigo: 'ARCHER-AX55' } },
            fecha_cambio: '2026-10-19T10:00:00',
            comentario: null,
          },
        ],
      }),
    ),
    configCuotas: vi.fn(),
    detalle: vi.fn(() =>
      Promise.resolve({
        data: {
          ultimas_compras: [
            { proveedor: 'TP-Link Argentina S.A. con una razón social bastante larga', fecha: '2026-10-14T00:00:00', cantidad: 120, precio_unitario: 45.5, moneda_id: 2 },
            { proveedor: 'Distribuidora Norte', fecha: '2026-09-02T00:00:00', cantidad: 1.5, precio_unitario: 98500, moneda_id: 1 },
          ],
        },
      }),
    ),
  },
  preciosAPI: {
    obtenerProducto: vi.fn(() => new Promise(() => {})),
    tipoCambioActual: vi.fn(() => new Promise(() => {})),
    calcularMarkup: vi.fn(),
    calcularPorMarkup: vi.fn(),
    setRapido: vi.fn(),
    setCuota: vi.fn(),
  },
  offsetsGananciaAPI: {
    vigentes: vi.fn(() => new Promise(() => {})),
    grupoFiltros: vi.fn(() => new Promise(() => {})),
  },
  equiposAPI: { listar: vi.fn(() => Promise.resolve({ data: [] })) },
  registerAuthFailureHandler: vi.fn(),
}));

// The user's layout and presets of the list: a shared preset applied and then changed (modificado), and their own.
vi.mock('../../services/mlPublicationsPresets', () => ({
  mlPublicationsPresetsAPI: { getLayout: vi.fn(), saveLayout: vi.fn(), list: vi.fn(), create: vi.fn(), update: vi.fn(), remove: vi.fn() },
}));
const PRESETS = [
  {
    id: 5,
    vista: 'publicacion',
    nombre: 'Pausadas por precio',
    compartido: true,
    editable: true,
    updated_at: '2026-11-18T10:00:00Z',
    payload: { columns: { visibility: { tienda: true }, order: ['titulo', 'tienda', 'tipo'] }, params: { estado: 'paused', orden: 'precio', dir: 'asc' } },
  },
  {
    id: 6,
    vista: 'publicacion',
    nombre: 'Reposición Full del equipo de ventas',
    compartido: true,
    editable: false,
    updated_at: '2026-11-18T10:00:00Z',
    payload: { columns: { visibility: {}, order: [] }, params: { stock: 'full_sin_stock' } },
  },
  {
    id: 9,
    vista: 'publicacion',
    nombre: 'Mis activas',
    compartido: false,
    editable: true,
    updated_at: '2026-11-18T10:00:00Z',
    payload: { columns: { visibility: {}, order: [] }, params: { estado: 'active' } },
  },
  // One list for every view but the audit: each preset tagged with the view it was made in.
  {
    id: 10,
    vista: 'agrupado',
    nombre: 'Por categoría con familias',
    compartido: false,
    editable: true,
    updated_at: '2026-12-14T10:00:00Z',
    payload: { columns: { visibility: {}, order: [] }, params: { agrupar: 'categoria', familias: '1' } },
  },
  {
    id: 11,
    vista: 'producto',
    nombre: 'Productos sin stock',
    compartido: false,
    editable: true,
    updated_at: '2026-12-14T10:00:00Z',
    payload: { columns: { visibility: {}, order: [] }, params: { stock: 'sin_stock' } },
  },
];

const SHOTS_DIR = import.meta.env.VITE_PUBML_PRESETS_SHOTS_DIR;
const WIDTH = 1600;
const HEIGHT = 1000;

const Shell = ({ children }) => (
  <div data-shell style={{ paddingTop: 'var(--cf-topbar-height)', paddingLeft: 'var(--cf-sidebar-width-collapsed)' }}>
    {children}
  </div>
);

const frame = () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
const inside = (el) => {
  const box = el.getBoundingClientRect();
  return box.left >= 0 && box.top >= 0 && box.right <= window.innerWidth && box.bottom <= window.innerHeight;
};

const renderPage = async (theme, width = WIDTH) => {
  await page.viewport(width, HEIGHT);
  setTheme(theme);
  document.body.style.background = 'var(--cf-bg-app)';
  window.scrollTo(0, 0);
  const screen = await render(
    <MemoryRouter initialEntries={['/ml-publicaciones?estado=paused&orden=precio&dir=asc&marcas=EPSON']}>
      <Shell>
        <PublicacionesML />
      </Shell>
    </MemoryRouter>,
  );
  await expect.element(screen.getByText('MLA1100000001')).toBeVisible();
  return screen;
};

beforeEach(() => {
  localStorage.clear();
  publicacionesMlAPI.items.mockReset();
  publicacionesMlAPI.items.mockResolvedValue({ data: { ...ITEMS_RESPONSE, facets: FACETS } });
  publicacionesMlAPI.kpis.mockReset();
  publicacionesMlAPI.kpis.mockResolvedValue({ data: KPIS_RESPONSE });
  mlPublicationsPresetsAPI.getLayout.mockResolvedValue({
    columns: { visibility: { tienda: true }, order: ['titulo', 'tienda', 'tipo'] },
    preset_activo_id: 5,
  });
  mlPublicationsPresetsAPI.saveLayout.mockImplementation((vista, body) => Promise.resolve(body));
  mlPublicationsPresetsAPI.list.mockResolvedValue(PRESETS);
});

describe('Publicaciones ML column order and presets (visual)', () => {
  for (const theme of ['light', 'dark']) {
    it(`${WIDTH}x${HEIGHT} ${theme}: the column picker, one flat list with group tags, a column lifted by keyboard`, async () => {
      const screen = await renderPage(theme);
      await userEvent.click(screen.getByRole('button', { name: 'Columnas' }));
      const picker = screen.getByRole('group', { name: 'Elegir columnas visibles' });
      await expect.element(picker.getByRole('button', { name: 'Mover Stock ERP' })).toBeVisible();
      expect(picker.getByRole('button', { name: /^Mover grupo/ }).elements()).toHaveLength(0);
      await expect.element(picker.getByRole('button', { name: 'Restablecer' })).toBeVisible();
      expect(inside(picker.element())).toBe(true);
      // Space lifts the column, an arrow moves it out of its group: dnd-kit's keyboard drag, in progress for the screenshot.
      picker.getByRole('button', { name: 'Mover Stock ERP' }).element().focus();
      await userEvent.keyboard(' ');
      await frame();
      await userEvent.keyboard('{ArrowUp}');
      await frame();
      expect(picker.element().querySelector('[class*="dragging"]')).not.toBeNull();
      if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/picker-arrastrando-${theme}.png` });
      await userEvent.keyboard('{Escape}');
      screen.unmount();
    });

    it(`${WIDTH}x${HEIGHT} ${theme}: the presets menu, its active preset marked modificado`, async () => {
      const screen = await renderPage(theme);
      const trigger = screen.getByRole('button', { name: 'Preset: Pausadas por precio (modificado)' });
      await expect.element(trigger).toBeVisible();
      await userEvent.click(trigger);
      const menu = screen.getByRole('dialog', { name: 'Presets' });
      await expect.element(menu.getByRole('button', { name: 'Aplicar Reposición Full del equipo de ventas' })).toBeVisible();
      await expect.element(menu.getByRole('button', { name: 'Guardar cambios' })).toBeVisible();
      expect(inside(menu.element())).toBe(true);
      // The trigger keeps to one line, the name cut short rather than wrapped.
      expect(trigger.element().getBoundingClientRect().height).toBeLessThan(40);
      if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/presets-menu-${theme}.png` });
      screen.unmount();
    });

    it(`1440x${HEIGHT} ${theme}: one list for every view, each preset tagged with its view on one line`, async () => {
      const screen = await renderPage(theme, 1440);
      await userEvent.click(screen.getByRole('button', { name: /^Preset:/ }));
      const menu = screen.getByRole('dialog', { name: 'Presets' });
      const grouped = menu.getByRole('button', { name: 'Aplicar Por categoría con familias' });
      await expect.element(grouped).toHaveTextContent('Agrupado');
      await expect.element(menu.getByRole('button', { name: 'Aplicar Productos sin stock' })).toHaveTextContent('Producto');
      await expect.element(menu.getByRole('button', { name: 'Aplicar Mis activas' })).toHaveTextContent('Publicaciones');
      expect(inside(menu.element())).toBe(true);
      expect(grouped.element().getBoundingClientRect().height).toBeLessThan(40);
      if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/presets-una-lista-1440-${theme}.png` });
      screen.unmount();
    });
  }

  it(`${WIDTH}x${HEIGHT} light: Guardar como nuevo asks a name and personal or shared`, async () => {
    const screen = await renderPage('light');
    await userEvent.click(screen.getByRole('button', { name: /^Preset:/ }));
    await userEvent.click(screen.getByRole('button', { name: 'Guardar como nuevo' }));
    await expect.element(screen.getByLabelText('Nombre')).toBeVisible();
    await expect.element(screen.getByRole('radio', { name: 'Compartido' })).toBeVisible();
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/presets-guardar-light.png` });
    screen.unmount();
  });
});
