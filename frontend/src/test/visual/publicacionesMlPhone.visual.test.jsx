/**
 * Publicaciones ML on a phone (mobile-metricas-pubml T2, S2, S5, S7) -- the real page, real CSS, real Chromium, at
 * 390x844 in both themes: the cards, the filters sheet and the publication panel full screen.
 *  - nothing is wider than the screen: the page never scrolls sideways;
 *  - every button of the header, the chips and the list is at least 44px tall;
 *  - the panel covers the whole screen, with "Publicaciones" to go back.
 *
 *   VITE_PUBLICACIONES_PHONE_SHOTS_DIR=<dir> pnpm exec vitest run --project=visual publicacionesMlPhone   (also saves screenshots)
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme, tokenColor } from './visualHelpers';
import PublicacionesML from '../../pages/PublicacionesML';
import { usePromoFilterStore } from '../../store/promoFilterStore';
import { equiposAPI, promocionesAPI, publicacionesMlAPI } from '../../services/api';
import { FACETS, ITEMS, ITEMS_RESPONSE, KPIS_RESPONSE_MARGIN, MARKUP_BREAKDOWN, MIXED_ROWS, SIN_MLA_ROWS, makeDetail, productsResponse } from './publicacionesMlFixtures';


// The markup column, its filters and the sub-rows' cost are for `ver_ganancia` only.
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
  promocionesAPI: { getPromocionesItem: vi.fn(), getMarkupParaPrecio: vi.fn(() => Promise.resolve({ data: { nuestro_markup: null } })), descartarHayMejores: vi.fn(), refreshItemPromociones: vi.fn(), confirmarSinPromosML: vi.fn(), getCompetenciaCatalogo: vi.fn(), refreshCompetenciaCatalogo: vi.fn(), getHayMejoresCriterios: vi.fn(() => Promise.resolve({ data: { sellers_excluidos: [] } })), putHayMejoresCriterios: vi.fn((mlaId, body) => Promise.resolve({ data: body })) },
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

const SHOTS_DIR = import.meta.env.VITE_PUBLICACIONES_PHONE_SHOTS_DIR;
const shot = async (name, element) => SHOTS_DIR && page.screenshot({ path: `${SHOTS_DIR}/${name}.png`, ...(element && { element }) });

// The list's rows with Métricas' figures, their ERP stock and markup, as a user with every permission sees them.
const FIGURES = [
  { units_30d: 14, ageing_days: 12, erp: 791, markup: 12.7 },
  { units_30d: 61, ageing_days: 41, erp: 0, markup: -2.1 },
  { units_30d: 0, ageing_days: null, erp: 0, markup: 21.3 },
  { units_30d: 3, ageing_days: 135, erp: 12500, markup: null },
];
const PHONE_ITEMS = ITEMS.map((item, index) => {
  const { units_30d, ageing_days, erp, markup } = FIGURES[index];
  return {
    ...item,
    title: item.title ?? 'Publicación sin título en Mercado Libre',
    status: item.status ?? 'active',
    metrics: { units_7d: 1, units_30d, ageing_days },
    erp_stock: { quantity: erp },
    markup: markup == null ? null : { min: markup, max: markup, any_negative: markup < 0, partial: 0 },
  };
});

// The design's publication (PubDetalle): a USD cost with its sell in, the stock total, the 30-day sales, and a
// publication that can be paused and resynced. The cost comes in its own currency as the backend sends it (#2216).
const DETAIL_ROW = { ...PHONE_ITEMS[0], stock_total: 791, sales_30d: { units: 14, gross: 709755 } };
const PHONE_DETAIL = makeDetail({
  row: DETAIL_ROW,
  markup_breakdown: { ...MARKUP_BREAKDOWN, moneda_costo: 'USD', costo: 17.04, tipo_cambio: 1050 },
  sell_in_out: {
    sell_in: {
      compra_item_id: 7,
      descuento_unit: 640.5,
      costo: 17251.5,
      unidades_restantes: 140,
      moneda_costo: 'USD',
      costo_moneda: 16.43,
      descuento_unit_moneda: 0.61,
    },
    sell_out: null,
    markups_sell_in: {},
    markups_sell_in_out: {},
  },
  can_resync: true,
  can_change_status: true,
});

// The app's main area on a phone: the fixed TopBar above, 16px around, no sidebar.
const Shell = ({ children }) => (
  <div data-shell style={{ padding: 'calc(var(--cf-topbar-height) + 16px) 16px 16px' }}>
    {children}
  </div>
);

const renderPhone = async ({ theme, entry = '/ml-publicaciones', first = 'Router TP-Link Archer AX55' }) => {
  await page.viewport(390, 844);
  setTheme(theme);
  document.body.style.background = 'var(--cf-bg-app)';
  window.scrollTo(0, 0);
  const screen = await render(
    <MemoryRouter initialEntries={[entry]}>
      <Shell>
        <PublicacionesML />
      </Shell>
    </MemoryRouter>,
  );
  await expect.element(screen.getByText(first, { exact: false }).first()).toBeVisible();
  return screen;
};

const noSidewaysScroll = () => expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(390);

const shortTargets = (root) =>
  [...root.querySelectorAll('button, select, input')]
    .filter((el) => el.getBoundingClientRect().width > 0 && el.getBoundingClientRect().height < 44)
    .map((el) => el.getAttribute('aria-label') || el.textContent.trim().slice(0, 30) || el.tagName);

beforeEach(() => {
  canSeeMargin = true;
  canSeeKpis = true;
  publicacionesMlAPI.items.mockResolvedValue({ data: { ...ITEMS_RESPONSE, items: PHONE_ITEMS, can_see_margin: true, facets: FACETS } });
  publicacionesMlAPI.kpis.mockResolvedValue({ data: KPIS_RESPONSE_MARGIN });
  publicacionesMlAPI.detail.mockResolvedValue({ data: PHONE_DETAIL });
  promocionesAPI.getPromocionesItem.mockResolvedValue({ data: { promotions: [] } });
  promocionesAPI.refreshItemPromociones.mockResolvedValue({ data: { ok: true } });
});

describe.each(['light', 'dark'])('Publicaciones ML at 390x844 (%s)', (theme) => {
  it('shows the cards, fits the screen and keeps every touch target at 44px', async () => {
    await renderPhone({ theme });
    expect(document.querySelector('table')).toBeNull();
    noSidewaysScroll();
    const header = document.querySelector('header');
    const list = document.querySelector('section[aria-label="Publicaciones"]');
    expect(shortTargets(header)).toEqual([]);
    expect(shortTargets(list)).toEqual([]);
    for (const card of list.querySelectorAll('button[class*="card"]')) {
      expect(card.getBoundingClientRect().right).toBeLessThanOrEqual(390 - 16 + 0.5);
    }
    await shot(`pubml-phone-lista-${theme}`);
  });

  it('marks the Sin MLA products whose publications were all deleted, inside their card', async () => {
    publicacionesMlAPI.products.mockResolvedValue({ data: productsResponse(SIN_MLA_ROWS, { sin_mla_count: SIN_MLA_ROWS.length }) });
    const screen = await renderPhone({ theme, entry: '/ml-publicaciones?vista=producto&mla=sin_mla', first: 'Router Archer AX55' });
    await expect.element(screen.getByText('Publicaciones borradas').first()).toBeVisible();
    const marks = [...document.querySelectorAll('button[class*="card"] [data-tone="danger"]')];
    expect(marks.map((el) => el.textContent)).toEqual(['Publicaciones borradas', 'Publicaciones borradas']);
    for (const mark of marks) {
      expect(mark.getClientRects()).toHaveLength(1);
      expect(mark.getBoundingClientRect().right).toBeLessThanOrEqual(mark.closest('button').getBoundingClientRect().right);
    }
    noSidewaysScroll();
    await shot(`sin-mla-390-${theme}`);
  });

  it('marks the products without publications in the list with the others, inside their card', async () => {
    publicacionesMlAPI.products.mockResolvedValue({ data: productsResponse(MIXED_ROWS) });
    const screen = await renderPhone({ theme, entry: '/ml-publicaciones?vista=producto', first: 'Router Archer AX55' });
    await expect.element(screen.getByText('Sin publicaciones').first()).toBeVisible();
    const marks = [...document.querySelectorAll('button[class*="card"] [data-tone]')].filter((el) => /publicaci/i.test(el.textContent));
    expect(marks.map((el) => el.textContent)).toEqual(['Sin publicaciones', 'Publicaciones borradas', 'Sin publicaciones']);
    for (const mark of marks) {
      expect(mark.getClientRects()).toHaveLength(1);
      expect(mark.getBoundingClientRect().right).toBeLessThanOrEqual(mark.closest('button').getBoundingClientRect().right);
    }
    noSidewaysScroll();
    marks[0].scrollIntoView({ block: 'center' });
    await shot(`sin-publicaciones-390-${theme}`);
  });

  it('opens the filters as a bottom sheet over the page', async () => {
    const screen = await renderPhone({ theme });
    await userEvent.click(screen.getByRole('button', { name: /^Filtros/ }));
    const sheet = screen.getByRole('dialog', { name: 'Filtros' });
    await expect.element(sheet).toBeVisible();
    const box = sheet.element().getBoundingClientRect();
    expect(box.bottom).toBeCloseTo(844, 0);
    expect(box.width).toBeCloseTo(390, 0);
    noSidewaysScroll();
    // "Limpiar" beside the close button, and the team button with its word (no orphan icon).
    await expect.element(sheet.getByRole('button', { name: 'Limpiar' })).toBeVisible();
    await expect.element(sheet.getByRole('button', { name: 'Equipos' })).toHaveTextContent('Equipos');
    await shot(`pubml-phone-filtros-${theme}`);
  });

  // pubml-capa-default S6: the layer selector, in the Filtros sheet, opens in place with its ticks, the sheet's width.
  it('opens the layer selector with its ticks inside the filters sheet', async () => {
    equiposAPI.listar.mockResolvedValueOnce({
      data: [
        { id: 1, nombre: 'U', es_global: true, por_defecto: false, mostrar_referencia_global: true },
        { id: 12, nombre: 'Ventas', es_global: false, por_defecto: true, mostrar_referencia_global: true },
        { id: 13, nombre: 'Compras mayoristas', es_global: false, por_defecto: false, mostrar_referencia_global: false },
      ],
    });
    const screen = await renderPhone({ theme });
    await userEvent.click(screen.getByRole('button', { name: /^Filtros/ }));
    const sheet = screen.getByRole('dialog', { name: 'Filtros' });
    await userEvent.click(sheet.getByRole('button', { name: /^Capa de color/ }));
    const panel = sheet.getByRole('dialog', { name: 'Capas de color' });
    await expect.element(panel).toBeVisible();
    await expect.element(panel.getByRole('checkbox', { name: 'Abrir en Ventas al entrar' })).toBeChecked();
    await expect.element(panel.getByRole('checkbox', { name: 'Ver la referencia de color global en Compras mayoristas' })).not.toBeChecked();
    panel.element().scrollIntoView({ block: 'center' });
    const box = panel.element().getBoundingClientRect();
    expect(box.left).toBeGreaterThanOrEqual(16 - 0.5);
    expect(box.right).toBeLessThanOrEqual(390 - 16 + 0.5);
    noSidewaysScroll();
    // A finger's height per layer, and the whole name of each.
    for (const row of panel.element().querySelectorAll('[class*="row"]')) {
      expect(row.getBoundingClientRect().height).toBeGreaterThanOrEqual(44);
    }
    const name = panel.getByText('Compras mayoristas').element();
    expect(name.scrollWidth).toBeLessThanOrEqual(name.clientWidth);
    await shot(`pubml-phone-capa-default-${theme}`);
  });

  it('opens a publication full screen', async () => {
    const screen = await renderPhone({ theme, entry: '/ml-publicaciones?sel=MLA1100000001&tab=resumen' });
    const panel = screen.getByRole('complementary', { name: 'Detalle de la publicación' });
    await expect.element(panel.getByRole('button', { name: 'Publicaciones' })).toBeVisible();
    const box = panel.element().getBoundingClientRect();
    expect([box.left, box.top, box.width, box.height]).toEqual([0, 0, 390, 844]);
    noSidewaysScroll();
    // The desktop header's four cards, the cost in its own currency.
    const figures = panel.element().querySelectorAll('[aria-label="Cifras de la publicación"] dt');
    expect([...figures].map((dt) => dt.textContent.trim())).toEqual(['Precio', 'Costo', 'Stock', 'Ventas 30 días']);
    expect(panel.element().querySelector('[aria-label="Cifras de la publicación"]').textContent).toContain('USD 17,04');
    // The top bar's icons: Mercado Libre and "⋯" with the seller panel's links.
    await expect.element(panel.getByRole('link', { name: 'Ver en Mercado Libre' })).toBeVisible();
    await expect.element(panel.getByRole('button', { name: /^Más acciones/ })).toBeVisible();
    // Pausar and Resincronizar side by side, at the bottom of the screen.
    const pause = panel.getByRole('button', { name: 'Pausar' }).element().getBoundingClientRect();
    const resync = panel.getByRole('button', { name: 'Resincronizar' }).element().getBoundingClientRect();
    expect(pause.top).toBeCloseTo(resync.top, 0);
    expect(pause.right).toBeLessThanOrEqual(resync.left);
    const footer = panel.element().querySelector('footer').getBoundingClientRect();
    expect(footer.bottom).toBeCloseTo(844, 0);
    expect(Math.min(pause.height, resync.height)).toBeGreaterThanOrEqual(44);
    // Both in the quiet outline: no fill, a thin grey border, the secondary ink.
    for (const name of ['Pausar', 'Resincronizar']) {
      const style = getComputedStyle(panel.getByRole('button', { name }).element());
      expect(style.backgroundColor, name).toBe('rgba(0, 0, 0, 0)');
      expect(style.borderTopColor, name).toBe(tokenColor('--cf-border-default'));
      expect(style.color, name).toBe(tokenColor('--cf-text-secondary'));
    }
    await shot(`pubml-phone-detalle-${theme}`, panel.element());
  });

  it('Ver competencia comes open on a catalog listing and stacks under the promos, with no sideways scroll', async () => {
    publicacionesMlAPI.detail.mockResolvedValue({ data: { ...PHONE_DETAIL, row: { ...DETAIL_ROW, catalog_listing: true } } });
    promocionesAPI.getCompetenciaCatalogo.mockResolvedValue({
      data: {
        fetch_status: 'ok',
        fecha_consulta: '2026-11-13T12:00:00Z',
        our_price: 98500,
        competitor_count: 2,
        same_bucket: [
          { item_id: 'MLA1999000001', seller_nickname: 'DISTRIBUIDORA DE REDES DEL LITORAL SRL', price: 96999, markup: 10.42 },
          { item_id: 'MLA1999000002', seller_nickname: 'OTRO VENDEDOR', price: 99990, markup: 14.1 },
        ],
        undercutting: [],
      },
    });
    try {
      const screen = await renderPhone({ theme, entry: '/ml-publicaciones?sel=MLA1100000001&tab=promos' });
      const panel = screen.getByRole('complementary', { name: 'Detalle de la publicación' });
      await expect.element(panel.getByRole('button', { name: 'Ocultar competencia' })).toBeVisible();
      await expect.element(panel.getByText('DISTRIBUIDORA DE REDES DEL LITORAL SRL')).toBeVisible();
      const el = panel.element();
      expect(el.scrollWidth).toBeLessThanOrEqual(el.clientWidth + 1);
      noSidewaysScroll();
      const title = [...el.querySelectorAll('h3')].find((h) => h.textContent === 'Competencia del catálogo');
      const ranking = title.parentElement;
      expect(ranking.getBoundingClientRect().top).toBeGreaterThanOrEqual(ranking.previousElementSibling.getBoundingClientRect().bottom);
      ranking.scrollIntoView();
      await shot(`pubml-phone-competencia-${theme}`, el);
    } finally {
      promocionesAPI.getCompetenciaCatalogo.mockReset();
    }
  });

  it('keeps the footer at the bottom of the screen while the panel scrolls', async () => {
    const screen = await renderPhone({ theme, entry: '/ml-publicaciones?sel=MLA1100000001&tab=resumen' });
    const panel = screen.getByRole('complementary', { name: 'Detalle de la publicación' });
    await expect.element(panel.getByRole('button', { name: 'Resincronizar' })).toBeVisible();
    const scroller = panel.element();
    scroller.scrollTop = scroller.scrollHeight;
    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    expect(scroller.querySelector('footer').getBoundingClientRect().bottom).toBeCloseTo(844, 0);
    scroller.scrollTop = 0;
  });

  it('shows the promo filter in the Promos tab: one compact row, desktop-size chips, no repeated label', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          { promotion_id: 'P1', promotion_type: 'SMART', name: 'Potencia tus ventas', price: 100 },
          { promotion_id: 'P2', promotion_type: 'SMART', name: 'Ofertas compartidas CM', price: 95 },
          { promotion_id: 'P3', promotion_type: 'DEAL', name: 'MKP T1 CYBER MONDAY NOV', price: 90 },
        ],
      },
    });
    usePromoFilterStore.setState({ selectedTypes: ['SMART', 'DEAL'], selectedNames: { SMART: ['Potencia tus ventas'] } });
    try {
      const screen = await renderPhone({ theme, entry: '/ml-publicaciones?sel=MLA1100000001' });
      const panel = screen.getByRole('complementary', { name: 'Detalle de la publicación' });
      await expect.element(panel.getByText('Potencia tus ventas')).toBeVisible();
      await expect.element(panel.getByText('Filtro: 2 tipos · 1 nombre')).toBeVisible();
      expect(panel.element().textContent).not.toContain('Ofertas compartidas CM');
      await panel.getByRole('button', { name: 'Filtrar promos' }).click();
      await expect.element(panel.getByRole('button', { name: 'Smart' })).toBeVisible();
      // Toggle, summary and "Quitar filtro" on ONE row; the summary truncates instead of wrapping.
      const toggle = panel.getByRole('button', { name: 'Filtrar promos' }).element();
      const summary = panel.getByText('Filtro: 2 tipos · 1 nombre').element();
      const clear = panel.getByRole('button', { name: 'Quitar filtro' }).element();
      const middle = (el) => el.getBoundingClientRect().top + el.getBoundingClientRect().height / 2;
      for (const el of [summary, clear]) expect(Math.abs(middle(el) - middle(toggle))).toBeLessThan(2);
      expect(getComputedStyle(summary).textOverflow).toBe('ellipsis');
      expect(clear.getBoundingClientRect().right).toBeLessThanOrEqual(390 - 16 + 0.5);
      // The row's two buttons are touch targets; the chips keep the compact desktop size.
      expect(shortTargets(toggle.parentElement)).toEqual([]);
      const smart = panel.getByRole('button', { name: 'Smart' }).element();
      expect(smart.getBoundingClientRect().height).toBeLessThan(36);
      // The toggle already says "Filtrar promos": the chip row does not repeat it.
      expect(panel.element().textContent).not.toContain('Filtrar promos:');
      noSidewaysScroll();
      await shot(`pubml-phone-promo-filter-${theme}`);
    } finally {
      usePromoFilterStore.getState().clear();
    }
  });

  it('stacks the promo filter, Ocultar competencia, the promos and the ranking on a catalog listing', async () => {
    publicacionesMlAPI.detail.mockResolvedValue({ data: { ...PHONE_DETAIL, row: { ...PHONE_DETAIL.row, catalog_listing: true } } });
    promocionesAPI.getCompetenciaCatalogo.mockResolvedValue({
      data: {
        fetch_status: 'ok',
        fecha_consulta: '2026-11-13T12:00:00Z',
        our_price: 98500,
        competitor_count: 1,
        same_bucket: [{ item_id: 'MLA1999000001', seller_nickname: 'DISTRIBUIDORA DE REDES DEL LITORAL SRL', price: 96999, markup: 10.42 }],
        undercutting: [],
      },
    });
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          { promotion_id: 'P1', promotion_type: 'SMART', name: 'Potencia tus ventas', price: 100 },
          { promotion_id: 'P2', promotion_type: 'SMART', name: 'Ofertas compartidas CM', price: 95 },
        ],
      },
    });
    usePromoFilterStore.setState({ selectedTypes: ['SMART'], selectedNames: { SMART: ['Potencia tus ventas'] } });
    try {
      const screen = await renderPhone({ theme, entry: '/ml-publicaciones?sel=MLA1100000001' });
      const panel = screen.getByRole('complementary', { name: 'Detalle de la publicación' });
      await expect.element(panel.getByText('Potencia tus ventas')).toBeVisible();
      await expect.element(panel.getByText('DISTRIBUIDORA DE REDES DEL LITORAL SRL')).toBeVisible();
      const toggle = panel.getByRole('button', { name: 'Filtrar promos' }).element();
      const competencia = panel.getByRole('button', { name: 'Ocultar competencia' }).element();
      const summary = panel.getByText('Filtro: 1 tipo · 1 nombre').element();
      const box = (el) => el.getBoundingClientRect();
      expect(Math.abs(box(summary).top + box(summary).height / 2 - (box(toggle).top + box(toggle).height / 2))).toBeLessThan(2);
      expect(box(competencia).top).toBeGreaterThanOrEqual(box(toggle).bottom);
      const title = [...panel.element().querySelectorAll('h3')].find((h) => h.textContent === 'Competencia del catálogo');
      expect(box(title.parentElement).top).toBeGreaterThanOrEqual(box(title.parentElement.previousElementSibling).bottom);
      expect(panel.element().textContent).not.toContain('Ofertas compartidas CM');
      noSidewaysScroll();
      await shot(`pubml-phone-promo-filter-competencia-${theme}`);
    } finally {
      usePromoFilterStore.getState().clear();
      promocionesAPI.getCompetenciaCatalogo.mockReset();
    }
  });
});

