/**
 * A per-unit invoice line in real Chromium (owner 2026-12-29): the line asks for no amount, each product has its own to
 * type, the ones left empty are named before saving, and a line stored with an amount keeps showing it. Desktop and
 * phone; the amounts must be reachable without the page itself scrolling sideways. Invented data.
 *
 * Screenshots are written only when `VITE_TACTICAL_SHOTS_DIR` is set (PR evidence).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import TacticalNuevo from '../../pages/TacticalNuevo';
import { TACTICAL_REBATE } from '../../components/tacticals/tacticalsFixtures';
import { OPERACIONES } from '../../components/tactical/tacticalFixtures';
import api, { productosAPI } from '../../services/api';
import { sellInAPI } from '../../services/sellInAPI';

const SHOTS_DIR = import.meta.env.VITE_TACTICAL_SHOTS_DIR;

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

vi.mock('../../services/api', () => ({
  default: { get: vi.fn(), post: vi.fn() },
  productosAPI: { marcas: vi.fn(), categorias: vi.fn() },
}));

vi.mock('../../services/sellInAPI', () => ({
  sellInAPI: { operaciones: vi.fn(), facturado: vi.fn() },
}));

const item = (item_id, codigo, descripcion, categoria, cantidad, precio) => ({
  item_id,
  codigo,
  descripcion,
  categoria,
  cantidad,
  precio_unit: String(precio),
  neto: String(precio * cantidad),
  moneda: 'USD',
  costo: String(precio),
  moneda_costo: 'USD',
});
const ITEMS = [
  item(1, 'AX23', 'Router Archer AX23 WiFi 6', 'Redes', 40, 52),
  item(2, 'AX53', 'Router Archer AX53 WiFi 6', 'Redes', 30, 78),
  item(3, 'C6', 'Router Archer C6 AC1200', 'Redes', 60, 31),
  item(4, 'SG108', 'Switch 8 puertos SG108', 'Redes', 25, 18),
];
const FACTURADO = { facturado: true, moneda: 'USD', tipo_cambio: '1450', tasa_bna: '1480', items: ITEMS };

const tactical = (valor) => ({
  ...TACTICAL_REBATE,
  id: 1,
  nombre: 'Rebate TP-Link noviembre',
  marca: 'TP-Link',
  marcas: ['TP-Link'],
  moneda: 'USD',
  por_factura: true,
  estado: 'pendiente',
  lineas: [
    {
      ...TACTICAL_REBATE.lineas[0],
      alcance: 'factura',
      marca: null,
      modo_monto: 'por_unidad',
      valor,
      moneda: 'USD',
      pedido_compra_id: 9002,
      pedido_numero: 'OC 12346',
      unidades_usadas: 0,
      monto_usado: '0',
      grupos: [],
      items: ITEMS.map(({ item_id, codigo }) => ({ item_id, codigo, monto_unit: item_id === 1 ? '2.50' : item_id === 3 ? '1.20' : null })),
    },
  ],
});

let detalle;
beforeEach(() => {
  productosAPI.marcas.mockResolvedValue({ data: { marcas: ['TP-Link'] } });
  productosAPI.categorias.mockResolvedValue({ data: { categorias: ['Redes'] } });
  api.get.mockImplementation((url) => Promise.resolve({ data: url === '/tacticals/1' ? detalle : [] }));
  sellInAPI.operaciones.mockResolvedValue({ data: { items: OPERACIONES } });
  sellInAPI.facturado.mockResolvedValue({ data: FACTURADO });
});

async function abrir(width, height, theme) {
  await page.viewport(width, height);
  setTheme(theme);
  document.body.style.background = 'var(--cf-bg-app)';
  return render(
    <MemoryRouter initialEntries={['/sell-in/tactical/nuevo?tipo=sell_in&editar=1']}>
      <div style={{ paddingTop: 'var(--cf-topbar-height)', paddingLeft: width > 768 ? 'var(--cf-sidebar-width-collapsed)' : 0 }}>
        <Routes>
          <Route path="/sell-in/tactical/nuevo" element={<TacticalNuevo />} />
        </Routes>
      </div>
    </MemoryRouter>,
  );
}

describe.each([
  { width: 1440, height: 1100, theme: 'light' },
  { width: 390, height: 844, theme: 'light' },
  { width: 390, height: 844, theme: 'dark' },
])('A per-unit invoice line at $width px, $theme', ({ width, height, theme }) => {
  const foto = async (nombre) => {
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/factura-por-unidad-${nombre}-${theme}-${width}.png` });
  };

  it('asks each product for its amount and names the empty ones before saving', async () => {
    detalle = tactical(null);
    const screen = await abrir(width, height, theme);
    const monto = screen.getByLabelText('Monto por unidad de AX23');
    await expect.element(monto).toHaveValue('2,5');
    expect(screen.getByLabelText('Monto de la línea 1').query()).toBeNull();

    monto.element().scrollIntoView({ block: 'center', inline: 'center' });
    const caja = monto.element().getBoundingClientRect();
    expect(caja.left).toBeGreaterThanOrEqual(0);
    expect(caja.right).toBeLessThanOrEqual(width);
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(width);
    // The amount is what is really there to click: nothing covers it.
    expect(document.elementFromPoint(caja.left + caja.width / 2, caja.top + caja.height / 2)).toBe(monto.element());
    // A phone shows the amount and not the product column: the code goes with the amount.
    const codigo = getComputedStyle(monto.element().parentElement, '::before').content;
    expect(codigo).toBe(width <= 760 ? '"AX23"' : 'none');
    await foto('productos');

    await userEvent.click(screen.getByRole('button', { name: 'Guardar cambios' }).first());
    await expect.element(screen.getByRole('dialog')).toHaveTextContent('no reciben descuento: AX53, SG108.');
    await foto('aviso');
  });

  it('keeps the amount of a stored line in sight', async () => {
    detalle = tactical('0.75');
    const screen = await abrir(width, height, theme);
    const monto = screen.getByLabelText('Monto de la línea 1');
    await expect.element(monto).toHaveValue('0,75');
    await expect.element(screen.getByText('USD 0,75 por unidad (línea)').first()).toBeInTheDocument();
    monto.element().scrollIntoView({ block: 'center', inline: 'center' });
    await foto('monto-guardado');
  });
});
