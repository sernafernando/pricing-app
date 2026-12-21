/**
 * Tienda new view S.O (sell out) per column (tienda-a-pubml L7: "la vista nueva de tienda no tiene los S.o en ningún
 * lado a simple vista y debería tenerlos en cada columna"), at 1440 next to the expanded sidebar, in both themes:
 * - normal rows and "Filas finas" rows both show c/ SO visibly in every price column that has sell out
 *   (Precio Clásica, Precio Sugerido, Precio Gremio, Web Transf., and 3/6/9/12 Cuotas);
 * - missing cost never coalesces to 0 (no c/ SO rendered), null monto_unit shows "c/ SO: pendiente",
 *   and rows without sell out keep 1-line compact height in "Filas finas".
 * With `VITE_TIENDA_SO_SHOTS_DIR` it captures old vs new (normal + Filas finas + Cuotas) at 1440 light & dark.
 */
import { describe, it, expect, vi, beforeEach, afterAll } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import api from '../../services/api';
import Tienda from '../../pages/Tienda';
import Sidebar from '../../components/Sidebar';
import layout from '../../components/AppLayout.module.css';

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: () => true, tieneAlgunPermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));

const SHOTS_DIR = import.meta.env.VITE_TIENDA_SO_SHOTS_DIR;
const ROOT_ID = 'capturas-tienda-so-root';

const TOPES_ASUS = [
  { campana_id: 243, tope_unidades: 70, vendidas: 64 },
  { campana_id: 244, tope_unidades: 62, vendidas: 60 },
];

const SO_KEYS = [
  'clasica', 'rebate', 'sugerido', 'gremio', 'web_transf',
  'cuota_clasica_3', 'cuota_clasica_6', 'cuota_clasica_9', 'cuota_clasica_12',
];

const costoSi = (costo, moneda, costoArs) => ({
  costo,
  moneda,
  fuente: 'costo_si',
  desde: '2026-11-01',
  tipo_cambio: moneda === 'USD' && costoArs != null ? 1000 : null,
  tipo_cambio_fecha: moneda === 'USD' && costoArs != null ? '2026-12-01' : null,
  costo_ars: costoArs,
});

const PRODUCTOS = [
  {
    item_id: 4711,
    codigo: '4711636592352-WH',
    descripcion: 'NB ASUS TUF GAMING A15 15.6" R7-8845HS 16GB D5 512GB RTX 3050 W11H',
    marca: 'ASUS',
    categoria: 'NOTEBOOKS',
    subcategoria: 'Gaming',
    stock: 5,
    moneda_costo: 'USD',
    costo: 1260.31,
    costo_ars: 1260310,
    costo_si: costoSi(1260.31, 'USD', 1260310),
    precio_lista_ml: 2999999,
    markup: 6.47,
    participa_rebate: true,
    precio_rebate: 3157893.68,
    markup_rebate: 12.06,
    out_of_cards: false,
    precio_sugerido_sin_iva: 2536341.33,
    precio_sugerido_con_iva: 2802657.17,
    markup_sugerido_total: 14.5,
    markup_sugerido_valor: 8,
    precio_gremio_sin_iva: 1780466.4,
    precio_gremio_con_iva: 1967415.38,
    markup_gremio: -19.6,
    tiene_override_gremio: true,
    participa_web_transferencia: true,
    porcentaje_markup_web: 8,
    precio_web_transferencia: 2851210,
    markup_web_real: 14.47,
    precio_3_cuotas: 3517650,
    markup_3_cuotas: 12.37,
    precio_6_cuotas: 3728499,
    markup_6_cuotas: 12.42,
    precio_9_cuotas: 3957293,
    markup_9_cuotas: 12.38,
    precio_12_cuotas: 4177115,
    markup_12_cuotas: 12.31,
    color_marcado_tienda: null,
    iva: 10.5,
    sell_in_out: {
      sell_out: Object.fromEntries(
        SO_KEYS.map((k) => [k, { monto_unit: 396745, campana_ids: [243, 244], topes: TOPES_ASUS }]),
      ),
      markups_sell_in: {},
      markups_sell_in_out: {
        clasica: 37.95,
        rebate: 43.58,
        sugerido: 45.98,
        gremio: 11.87,
        web_transf: 45.98,
        cuota_clasica_3: 43.88,
        cuota_clasica_6: 43.93,
        cuota_clasica_9: 43.9,
        cuota_clasica_12: 43.82,
      },
    },
  },
  {
    item_id: 4897,
    codigo: '4897098685860',
    descripcion: 'CAMARA IP WIFI TP LINK TAPO C500 1080P FULL HD',
    marca: 'TP-LINK',
    categoria: 'CAMARAS',
    subcategoria: 'Exterior',
    stock: 33,
    moneda_costo: 'USD',
    costo: 26.88,
    costo_ars: 26880,
    costo_si: costoSi(25.66, 'USD', 25660),
    precio_lista_ml: 59999,
    markup: -28.53,
    participa_rebate: false,
    precio_sugerido_sin_iva: 50284.62,
    precio_sugerido_con_iva: 60844.39,
    markup_sugerido_total: 11.5,
    markup_sugerido_valor: 40,
    precio_gremio_sin_iva: 51877.02,
    precio_gremio_con_iva: 62771.19,
    markup_gremio: 15.0,
    tiene_override_gremio: false,
    participa_web_transferencia: true,
    porcentaje_markup_web: 35,
    precio_web_transferencia: 59190,
    markup_web_real: 6.47,
    precio_3_cuotas: 68999,
    markup_3_cuotas: -12.1,
    precio_6_cuotas: 72999,
    markup_6_cuotas: -10.5,
    precio_9_cuotas: 76999,
    markup_9_cuotas: -9.2,
    precio_12_cuotas: 80999,
    markup_12_cuotas: -8.1,
    color_marcado_tienda: 'verde',
    iva: 21,
    sell_in_out: {
      sell_out: Object.fromEntries(
        ['sugerido', 'gremio', 'web_transf', 'cuota_clasica_3', 'cuota_clasica_6', 'cuota_clasica_9', 'cuota_clasica_12'].map(
          (k) => [k, { monto_unit: 12500, campana_ids: [215], topes: [] }],
        ),
      ),
      markups_sell_in: {},
      markups_sell_in_out: {
        sugerido: 60.26,
        gremio: 63.79,
        web_transf: 55.26,
        cuota_clasica_3: 36.61,
        cuota_clasica_6: 38.21,
        cuota_clasica_9: 39.51,
        cuota_clasica_12: 40.61,
      },
    },
  },
  {
    item_id: 4990,
    codigo: 'SIN-COSTO-PEND',
    descripcion: 'ROUTER DEMO SIN COSTO ARS / SELL OUT PENDIENTE',
    marca: 'TP-LINK',
    categoria: 'REDES',
    subcategoria: 'Routers',
    stock: 4,
    moneda_costo: 'USD',
    costo: null,
    costo_ars: null,
    costo_si: null,
    precio_lista_ml: 45000,
    markup: null,
    participa_rebate: false,
    precio_sugerido_sin_iva: 42000,
    precio_sugerido_con_iva: 50820,
    markup_sugerido_total: null,
    precio_gremio_sin_iva: null,
    precio_gremio_con_iva: null,
    markup_gremio: null,
    participa_web_transferencia: false,
    color_marcado_tienda: null,
    iva: 21,
    sell_in_out: {
      sell_out: {
        clasica: { monto_unit: 5000, campana_ids: [215], topes: [] },
        sugerido: { monto_unit: null, campana_ids: [250], topes: [] },
      },
      markups_sell_in: {},
      markups_sell_in_out: {},
    },
  },
  {
    item_id: 5001,
    codigo: 'SIN-SO-STD',
    descripcion: 'TECLADO MECANICO DEMO SIN SELL OUT',
    marca: 'MARVO',
    categoria: 'PERIFERICOS',
    subcategoria: 'Teclados',
    stock: 10,
    moneda_costo: 'USD',
    costo: 20,
    costo_ars: 20000,
    costo_si: costoSi(20, 'USD', 20000),
    precio_lista_ml: 42000,
    markup: 18.5,
    participa_rebate: false,
    precio_sugerido_sin_iva: 29500,
    precio_sugerido_con_iva: 35695,
    markup_sugerido_total: 23.5,
    markup_sugerido_valor: 5,
    precio_gremio_sin_iva: 26800,
    precio_gremio_con_iva: 32428,
    markup_gremio: 12.0,
    participa_web_transferencia: true,
    porcentaje_markup_web: 6,
    precio_web_transferencia: 34000,
    markup_web_real: 24.5,
    color_marcado_tienda: null,
    iva: 21,
    sell_in_out: null,
  },
];

beforeEach(() => {
  localStorage.clear();
  vi.spyOn(api, 'get').mockImplementation((url) => {
    if (url === '/productos/tienda') return Promise.resolve({ data: { productos: PRODUCTOS, total: PRODUCTOS.length } });
    if (url === '/pricing-constants/actual') return Promise.resolve({ data: { costo_d_porcentaje: 7.2 } });
    if (url === '/tipo-cambio-hoy') return Promise.resolve({ data: { tipo_cambio: 1000 } });
    if (url === '/tipo-cambio/actual') return Promise.resolve({ data: { compra: 1000, venta: 1000 } });
    if (url === '/markups-tienda/config/markup_web_tarjeta') return Promise.resolve({ data: { valor: 22 } });
    if (url === '/ml-publications/layouts/tienda') return Promise.resolve({ data: { columns: null, preset_activo_id: null } });
    if (url === '/ml-publications/presets') return Promise.resolve({ data: [] });
    if (url.startsWith('/auditoria') || url.startsWith('/usuarios/pms') || url === '/offsets-ganancia' || url.startsWith('/equipos')) {
      return Promise.resolve({ data: [] });
    }
    if (url === '/marcas') return Promise.resolve({ data: { marcas: [] } });
    if (url === '/subcategorias') return Promise.resolve({ data: { categorias: [] } });
    return Promise.resolve({ data: {} });
  });
});

afterAll(() => {
  vi.restoreAllMocks();
  // The test turns the new view on; leave no view or density choice behind for the next visual file.
  localStorage.clear();
});

const shot = async (name) => {
  if (!SHOTS_DIR) return;
  await page.screenshot({ path: `${SHOTS_DIR}/${name}.png`, element: document.getElementById(ROOT_ID) });
};

const renderTienda = () =>
  render(
    <MemoryRouter initialEntries={['/tienda']}>
      <div id={ROOT_ID} className={layout.appLayout} style={{ height: '100vh', overflow: 'hidden' }}>
        <Sidebar />
        <div className={layout.mainWrapper} data-sidebar-expanded="true" data-sidebar-hidden="false">
          <main className={layout.mainContent} style={{ marginTop: 0 }}>
            <Tienda />
          </main>
        </div>
      </div>
    </MemoryRouter>,
  );

const filaPorCodigo = (codigo) =>
  [...document.querySelectorAll('tbody tr')].find((tr) => tr.textContent.includes(codigo));

describe.each(['light', 'dark'])('Tienda new view S.O per column, %s theme', (theme) => {
  beforeEach(async () => {
    await page.viewport(1440, 1000);
    setTheme(theme);
  });

  it('shows c/ SO in every price column in old view, new view normal, and new view Filas finas (+ Cuotas)', async () => {
    // 1. Old view baseline
    localStorage.setItem('tienda.vistaNueva', '0');
    localStorage.setItem('tienda.densidad', 'false');
    await renderTienda();
    await expect.element(page.getByText('4711636592352-WH').first()).toBeVisible();
    expect(filaPorCodigo('4711636592352-WH').textContent).toContain('c/ SO: 37,95 %');
    expect(filaPorCodigo('4711636592352-WH').textContent).toContain('c/ SO: 45,98 %');
    expect(filaPorCodigo('4711636592352-WH').textContent).toContain('c/ SO: 11,87 %');
    await shot(`01-old-normal-1440-${theme}`);

    // 2. Toggle to New view — normal density
    await userEvent.click(page.getByRole('switch', { name: 'Probar vista nueva' }));
    await expect.element(page.getByRole('table', { name: 'Productos de Tienda' })).toBeVisible();
    await expect.element(page.getByText('4711636592352-WH').first()).toBeVisible();

    const asusNormal = filaPorCodigo('4711636592352-WH');
    expect(asusNormal.querySelector('td[data-column="precio_clasica"]').textContent).toContain('c/ SO: 37,95 %');
    expect(asusNormal.querySelector('td[data-column="precio_sugerido"]').textContent).toContain('c/ SO: 45,98 %');
    expect(asusNormal.querySelector('td[data-column="precio_gremio"]').textContent).toContain('c/ SO: 11,87 %');
    expect(asusNormal.querySelector('td[data-column="web_transf"]').textContent).toContain('c/ SO: 45,98 %');
    await shot(`02-new-normal-1440-${theme}`);

    // 3. New view — Filas finas ON
    await userEvent.click(page.getByRole('button', { name: 'Filas finas' }));
    const asusFina = filaPorCodigo('4711636592352-WH');
    const clasicaSos = [...asusFina.querySelectorAll('td[data-column="precio_clasica"] .tienda-celda-fina__so')];
    // Owner 17/12: no Rebate in Precio Clásica, so no "Reb c/ SO" line either.
    expect(clasicaSos.map((el) => el.textContent)).toEqual(['c/ SO: 37,95 %']);
    for (const el of clasicaSos) expect(el.getBoundingClientRect().height).toBeGreaterThan(0);
    for (const [col, expected] of [
      ['precio_sugerido', 'c/ SO: 45,98 %'],
      ['precio_gremio', 'c/ SO: 11,87 %'],
      ['web_transf', 'c/ SO: 45,98 %'],
    ]) {
      const soEl = asusFina.querySelector(`td[data-column="${col}"] .tienda-celda-fina__so`);
      expect(soEl?.textContent).toBe(expected);
      expect(soEl.getBoundingClientRect().height).toBeGreaterThan(0);
    }
    const sinCosto = filaPorCodigo('SIN-COSTO-PEND');
    expect(sinCosto.querySelector('td[data-column="precio_clasica"] .tienda-celda-fina__so')).toBeNull();
    expect(sinCosto.querySelector('td[data-column="precio_sugerido"] .tienda-celda-fina__so')?.textContent).toBe('c/ SO: pendiente');
    const sinSo = filaPorCodigo('SIN-SO-STD');
    expect(sinSo.querySelector('.tienda-celda-fina__so')).toBeNull();
    await shot(`03-new-filas-finas-1440-${theme}`);

    // 4. Turn on Cuotas in Filas finas and verify c/ SO in 3/6/9/12 Cuotas
    await userEvent.click(page.getByRole('button', { name: /Columnas/ }));
    for (const n of [3, 6, 9, 12]) {
      await userEvent.click(page.getByRole('checkbox', { name: `${n} Cuotas` }));
    }
    await userEvent.keyboard('{Escape}');
    const asusCuotas = filaPorCodigo('4711636592352-WH');
    for (const [col, expected] of [
      ['precio_3_cuotas', 'c/ SO: 43,88 %'],
      ['precio_6_cuotas', 'c/ SO: 43,93 %'],
      ['precio_9_cuotas', 'c/ SO: 43,90 %'],
      ['precio_12_cuotas', 'c/ SO: 43,82 %'],
    ]) {
      expect(asusCuotas.querySelector(`td[data-column="${col}"] .tienda-celda-fina__so`)?.textContent).toBe(expected);
    }
    // Scroll table right so Cuotas columns are visible in the screenshot
    const scroller = document.querySelector('[data-table-shell-scroller]');
    if (scroller) scroller.scrollLeft = scroller.scrollWidth;
    await shot(`04-new-filas-finas-cuotas-1440-${theme}`);
  });
});
