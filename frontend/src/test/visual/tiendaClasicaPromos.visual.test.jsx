/**
 * Owner 17/12: "Agregar las promos y sacar rebate a la columna clásica de tienda. Centrar el stock en la columna".
 * Owner 21/12 (fix): "traer la promo activa correspondiente al precio de clásica que figura con todo el detalle de la
 * promo tal como se ve en publicaciones ml".
 * In a real browser, both themes: Precio Clásica shows the promotion active on the Clásica publication with the
 * Publicaciones ML panel's detail (old and new view), never the best offer nor a PVP, not the Rebate block; the stock
 * figure sits centered in its cell; the phone card shows the promo line under Clásica. With
 * `VITE_TIENDA_CLASICA_SHOTS_DIR` it captures old, new, "Filas finas", the phone and the Publicaciones ML panel's
 * "Activa ahora" for the same promotion, at light & dark.
 */
import { describe, it, expect, vi, beforeEach, afterAll } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import api from '../../services/api';
import Tienda from '../../pages/Tienda';
import MlaPromocionesPanel from '../../components/promociones/MlaPromocionesPanel';

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: () => true, tieneAlgunPermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));

const SHOTS_DIR = import.meta.env.VITE_TIENDA_CLASICA_SHOTS_DIR;
const ROOT_ID = 'capturas-tienda-clasica-root';

const BASE = {
  categoria: 'NOTEBOOKS',
  moneda_costo: 'USD',
  costo: 100,
  costo_ars: 100000,
  iva: 21,
  precio_sugerido_sin_iva: 150000,
  precio_sugerido_con_iva: 181500,
  markup_sugerido_total: 20,
  precio_gremio_sin_iva: 130000,
  precio_gremio_con_iva: 157300,
  markup_gremio: 12,
  participa_web_transferencia: true,
  porcentaje_markup_web: 6,
  precio_web_transferencia: 170000,
  markup_web_real: 18,
  color_marcado_tienda: null,
  sell_in_out: null,
};

// The promotion active on CON-PROMO's Clásica publication, as `GET /promociones/item/{mla}` returns it.
const PROMO_ACTIVA = {
  mla: 'MLA100',
  promotion_id: 'P-ACT',
  promotion_type: 'SMART',
  status: 'started',
  application_status: 'active',
  name: 'Campaña Navidad',
  price: 2849999,
  original_price: 2999999,
  start_date: '2026-12-20T12:00:00',
  finish_date: '2026-12-27T12:00:00',
  payload: { seller_percentage: 6, meli_percentage: 4 },
  nuestro_markup: 1.25,
  markup_sell_in_out: null,
  updated_at: null,
};

const PRODUCTOS = [
  {
    ...BASE,
    item_id: 1,
    codigo: 'CON-PROMO',
    descripcion: 'NOTEBOOK DEMO CON PROMO Y REBATE',
    marca: 'ASUS',
    stock: 5,
    precio_lista_ml: 2999999,
    markup: 6.47,
    participa_rebate: true,
    precio_rebate: 3157893.68,
    markup_rebate: 12.06,
    out_of_cards: true,
    mejor_oferta_precio: 2799999,
    mejor_oferta_markup: 0.0312,
    mejor_oferta_porcentaje_rebate: 4,
    mejor_oferta_monto_rebate: 112000,
    mejor_oferta_fecha_hasta: '2026-12-31',
    mejor_oferta_pvp_seller: 2687999,
    promos_clasica_activas: [PROMO_ACTIVA],
  },
  {
    ...BASE,
    item_id: 2,
    codigo: 'SIN-PROMO',
    descripcion: 'CAMARA DEMO SIN PROMO',
    marca: 'TP-LINK',
    stock: 1234,
    oc_pendiente: 20,
    precio_lista_ml: 59999,
    markup: -8.5,
    participa_rebate: false,
  },
];

beforeEach(() => {
  localStorage.clear();
  vi.spyOn(api, 'get').mockImplementation((url) => {
    if (url === '/productos/tienda') return Promise.resolve({ data: { productos: PRODUCTOS, total: PRODUCTOS.length } });
    if (url === '/pricing-constants/actual') return Promise.resolve({ data: { costo_d_porcentaje: 7.2 } });
    if (url === '/tipo-cambio/actual') return Promise.resolve({ data: { compra: 1000, venta: 1000 } });
    if (url === '/markups-tienda/config/markup_web_tarjeta') return Promise.resolve({ data: { valor: 22 } });
    if (url === '/ml-publications/layouts/tienda') return Promise.resolve({ data: { columns: null, preset_activo_id: null } });
    if (url === '/ml-publications/presets') return Promise.resolve({ data: [] });
    if (url.startsWith('/auditoria') || url.startsWith('/usuarios/pms') || url === '/offsets-ganancia' || url.startsWith('/equipos')) {
      return Promise.resolve({ data: [] });
    }
    if (url === '/promociones/item/MLA100') return Promise.resolve({ data: { promotions: [PROMO_ACTIVA] } });
    if (url === '/marcas') return Promise.resolve({ data: { marcas: [] } });
    if (url === '/subcategorias') return Promise.resolve({ data: { categorias: [] } });
    return Promise.resolve({ data: {} });
  });
});

afterAll(() => {
  vi.restoreAllMocks();
  localStorage.clear();
});

const shot = async (name) => {
  if (!SHOTS_DIR) return;
  await page.screenshot({ path: `${SHOTS_DIR}/${name}.png`, element: document.getElementById(ROOT_ID) });
};

const renderTienda = () =>
  render(
    <MemoryRouter initialEntries={['/tienda']}>
      <div id={ROOT_ID} style={{ minHeight: '100vh', background: 'var(--cf-bg-app)' }}>
        <Tienda />
      </div>
    </MemoryRouter>,
  );

const filaPorCodigo = (codigo) =>
  [...document.querySelectorAll('tbody tr')].find((tr) => tr.textContent.includes(codigo));

/** The stock figure's horizontal center sits on its cell's center (a couple of px of rounding). */
const expectCentrado = (celda) => {
  const caja = celda.getBoundingClientRect();
  const rango = document.createRange();
  rango.selectNodeContents(celda);
  const texto = rango.getBoundingClientRect();
  expect(Math.abs(texto.left + texto.width / 2 - (caja.left + caja.width / 2))).toBeLessThan(3);
};

describe.each(['light', 'dark'])('Tienda Precio Clásica promos and centered stock, %s theme', (theme) => {
  beforeEach(() => {
    setTheme(theme);
  });

  it('old view, new view and "Filas finas" show the promo, no rebate, and the stock centered', async () => {
    await page.viewport(1440, 900);
    localStorage.setItem('tienda.vistaNueva', '0');
    localStorage.setItem('tienda.densidad', 'false');
    await renderTienda();
    await expect.element(page.getByText('CON-PROMO').first()).toBeVisible();

    const vieja = filaPorCodigo('CON-PROMO');
    const promoVieja = vieja.querySelector('[data-rol="promo-clasica"]');
    expect(promoVieja.textContent).toContain('Campaña Navidad');
    expect(promoVieja.textContent).toContain('$2.849.999');
    expect(promoVieja.textContent).toContain('Tu markup: 1.3%');
    expect(vieja.textContent).not.toMatch(/PVP|2\.799\.999|2\.687\.999|Out of Cards/);
    expect(vieja.querySelector('.clasica-rebate-resumen')).toBeNull();
    expect(filaPorCodigo('SIN-PROMO').querySelector('[data-rol="promo-clasica"]')).toBeNull();
    expectCentrado(filaPorCodigo('SIN-PROMO').querySelector('td.tienda-stock-cell'));
    await shot(`01-vista-vieja-1440-${theme}`);

    await userEvent.click(page.getByRole('switch', { name: 'Probar vista nueva' }));
    await expect.element(page.getByRole('table', { name: 'Productos de Tienda' })).toBeVisible();
    const nueva = filaPorCodigo('CON-PROMO');
    expect(nueva.querySelector('td[data-column="precio_clasica"] [data-rol="promo-clasica"]')).not.toBeNull();
    expect(nueva.querySelector('td[data-column="precio_clasica"]').textContent).not.toContain('En cards');
    expectCentrado(filaPorCodigo('CON-PROMO').querySelector('td[data-column="stock"]'));
    await shot(`02-vista-nueva-1440-${theme}`);

    await userEvent.click(page.getByRole('button', { name: 'Filas finas' }));
    const fina = filaPorCodigo('CON-PROMO').querySelector('td[data-column="precio_clasica"] .tienda-celda-fina');
    expect(fina.getAttribute('title')).toContain('Promo activa: SMART · Campaña Navidad');
    expect(fina.getAttribute('title')).not.toMatch(/PVP|2\.799\.999/);
    expect(fina.getAttribute('title')).not.toContain('Rebate: $');
    await shot(`03-filas-finas-1440-${theme}`);
  });

  it('the phone card shows the promo line under Clásica', async () => {
    await page.viewport(390, 844);
    localStorage.setItem('tienda.vistaNueva', '1');
    await renderTienda();
    await expect.element(page.getByText('CON-PROMO').first()).toBeVisible();

    const promo = document.querySelector('[data-precio="Clásica"] [data-rol="promo"]');
    expect(promo.textContent).toContain('Promo activa: SMART · Campaña Navidad');
    expect(promo.textContent).not.toMatch(/PVP|2\.799\.999/);
    await shot(`04-celular-390-${theme}`);
  });

  it('Publicaciones ML shows the same promotion under "Activa ahora" (side by side with Tienda)', async () => {
    await page.viewport(900, 500);
    render(
      <div id={ROOT_ID} style={{ padding: 16, background: 'var(--cf-bg-app)' }}>
        <MlaPromocionesPanel mla="MLA100" promosCacheRef={{ current: new Map() }} pullOnOpen={false} sections />
      </div>,
    );
    await expect.element(page.getByRole('region', { name: 'Activa ahora' })).toBeVisible();
    await expect.element(page.getByText('Campaña Navidad')).toBeVisible();
    await shot(`05-publicaciones-ml-activa-ahora-${theme}`);
  });
});
