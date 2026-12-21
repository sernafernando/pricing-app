/**
 * Owner 17/12: "Agregar las promos y sacar rebate a la columna clásica de tienda. Centrar el stock en la columna".
 * In a real browser, both themes: Precio Clásica shows the Promo block (old and new view), not the Rebate block; the
 * stock figure sits centered in its cell (old and new view); the phone card shows the promo line under Clásica.
 * With `VITE_TIENDA_CLASICA_SHOTS_DIR` it captures old, new, "Filas finas" and the phone at light & dark.
 */
import { describe, it, expect, vi, beforeEach, afterAll } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import api from '../../services/api';
import Tienda from '../../pages/Tienda';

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
    if (url === '/pricing-constants/actual') return Promise.resolve({ data: { varios_porcentaje: 7.2 } });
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
    const promoVieja = vieja.querySelector('.clasica-promo-resumen');
    expect(promoVieja.textContent).toContain('$2.799.999');
    expect(promoVieja.textContent).toContain('3.12%');
    expect(vieja.textContent).not.toContain('Out of Cards');
    expect(vieja.querySelector('.clasica-rebate-resumen')).toBeNull();
    expectCentrado(filaPorCodigo('SIN-PROMO').querySelector('td.tienda-stock-cell'));
    await shot(`01-vista-vieja-1440-${theme}`);

    await userEvent.click(page.getByRole('switch', { name: 'Probar vista nueva' }));
    await expect.element(page.getByRole('table', { name: 'Productos de Tienda' })).toBeVisible();
    const nueva = filaPorCodigo('CON-PROMO');
    expect(nueva.querySelector('td[data-column="precio_clasica"] .clasica-promo-resumen')).not.toBeNull();
    expect(nueva.querySelector('td[data-column="precio_clasica"]').textContent).not.toContain('En cards');
    expectCentrado(filaPorCodigo('CON-PROMO').querySelector('td[data-column="stock"]'));
    await shot(`02-vista-nueva-1440-${theme}`);

    await userEvent.click(page.getByRole('button', { name: 'Filas finas' }));
    const fina = filaPorCodigo('CON-PROMO').querySelector('td[data-column="precio_clasica"] .tienda-celda-fina');
    expect(fina.getAttribute('title')).toContain('Promo: $2.799.999 · 3.12%');
    expect(fina.getAttribute('title')).not.toContain('Rebate: $');
    await shot(`03-filas-finas-1440-${theme}`);
  });

  it('the phone card shows the promo line under Clásica', async () => {
    await page.viewport(390, 844);
    localStorage.setItem('tienda.vistaNueva', '1');
    await renderTienda();
    await expect.element(page.getByText('CON-PROMO').first()).toBeVisible();

    const promo = document.querySelector('[data-precio="Clásica"] [data-rol="promo"]');
    expect(promo.textContent).toBe('Promo $2.799.999 · 3.12%');
    await shot(`04-celular-390-${theme}`);
  });
});
