/**
 * Tienda's new view on a phone (tienda-a-pubml S13): one simple card per product instead of the wide table (código,
 * descripción, marca, stock and the main prices, one value each, like "Filas finas"), a compact bar with the search
 * and a "Filtros" button that opens a bottom sheet with the page's own filter controls and actions, and the row panel
 * full screen with "‹ Tienda" to go back. Pagination is the page's own. On a desktop nothing changes.
 * `useIsPhone` is forced per test.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, waitFor, act, within, fireEvent, render } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import Tienda from './Tienda';
import api, { productosAPI } from '../services/api';

vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));

const telefono = vi.hoisted(() => ({ on: true }));
vi.mock('../hooks/useIsPhone', () => ({ default: () => telefono.on }));

const PRIMERO = {
  item_id: 1,
  codigo: 'SKU-UNO',
  descripcion: 'Producto uno',
  marca: 'BRAND_X',
  categoria: 'Notebooks',
  subcategoria_id: 7,
  stock: 5,
  moneda_costo: 'USD',
  costo: 10,
  precio_lista_ml: 90000,
  markup: 10,
  participa_rebate: true,
  precio_rebate: 85000,
  markup_rebate: 4,
  out_of_cards: false,
  precio_sugerido_sin_iva: 13845,
  precio_sugerido_con_iva: 16752.45,
  markup_sugerido_total: 30,
  markup_sugerido_valor: 5,
  precio_gremio_sin_iva: 12780,
  precio_gremio_con_iva: 15463.8,
  markup_gremio: 20,
  participa_web_transferencia: true,
  porcentaje_markup_web: 6,
  precio_web_transferencia: 16000,
  markup_web_real: 21.5,
  color_marcado_tienda: 'verde',
  sell_in_out: {
    sell_out: Object.fromEntries(
      ['clasica', 'rebate', 'sugerido', 'gremio', 'web_transf'].map((k) => [k, { monto_unit: 500, campana_ids: [3] }]),
    ),
    markups_sell_in: {},
    markups_sell_in_out: { clasica: 12, rebate: 6, sugerido: 50, gremio: 38.89, web_transf: 26.5 },
  },
};
const SEGUNDO = {
  ...PRIMERO, item_id: 2, codigo: 'SKU-DOS', descripcion: 'Producto dos', color_marcado_tienda: null, sell_in_out: null,
};

let location;
function LocationSpy() {
  location = useLocation();
  return null;
}

beforeEach(() => {
  telefono.on = true;
  localStorage.clear();
  localStorage.setItem('tienda.vistaNueva', '1');
  productosAPI.listarTienda.mockReset();
  productosAPI.listarTienda.mockResolvedValue({ data: { productos: [PRIMERO, SEGUNDO], total: 120 } });
  productosAPI.statsDinamicos.mockResolvedValue({ data: {} });
  productosAPI.marcas.mockResolvedValue({ data: { marcas: [] } });
  productosAPI.subcategorias.mockResolvedValue({ data: { categorias: [] } });
  productosAPI.getProductoMercadolibreLite.mockResolvedValue({ data: { publicaciones_ml: [] } });
  productosAPI.detalle = vi.fn().mockResolvedValue({ data: { ultimas_compras: [] } });
  api.get.mockReset();
  api.get.mockImplementation((url) => {
    if (url === '/tipo-cambio/actual') return Promise.resolve({ data: { compra: 1000, venta: 1000 } });
    if (url.startsWith('/auditoria') || url.startsWith('/usuarios/pms')) return Promise.resolve({ data: [] });
    if (url === '/ml-publications/layouts/tienda') return Promise.resolve({ data: { columns: null, preset_activo_id: null } });
    if (url === '/ml-publications/presets') return Promise.resolve({ data: [] });
    return Promise.resolve({ data: {} });
  });
});

async function renderTienda() {
  await act(async () => {
    render(
      <MemoryRouter initialEntries={['/']}>
        <LocationSpy />
        <Tienda />
      </MemoryRouter>,
    );
  });
  await waitFor(() => expect(screen.getAllByText(PRIMERO.descripcion).length).toBeGreaterThan(0));
}

const click = (el) => act(async () => { fireEvent.click(el); });
const lista = () => screen.getByRole('list', { name: 'Productos de Tienda' });
const tarjeta = (codigo) => within(lista()).getAllByRole('listitem').find((li) => li.textContent.includes(codigo));
const panel = () => screen.getByRole('complementary', { name: 'Detalle del producto' });
const ultimoListado = () => productosAPI.listarTienda.mock.calls.at(-1)[0];

describe('Tienda new view on a phone', () => {
  it('shows one card per product instead of the table, with the main prices only', async () => {
    await renderTienda();

    expect(screen.queryByRole('table')).toBeNull();
    expect(within(lista()).getAllByRole('listitem')).toHaveLength(2);
    const card = tarjeta('SKU-UNO');
    for (const texto of ['SKU-UNO', 'Producto uno', 'BRAND_X', 'Stock', '5']) {
      expect(card).toHaveTextContent(texto);
    }
    // Every price in one format (the app's `formatMoney`), its markup and its c/ SO under the value.
    const precios = [...card.querySelectorAll('[data-precio]')].map((el) => [
      el.dataset.precio,
      el.querySelector('[data-rol="valor"]')?.textContent,
      el.querySelector('[data-rol="markup"]')?.textContent,
      el.querySelector('[data-rol="sell-out"]')?.textContent,
    ]);
    expect(precios).toEqual([
      ['Clásica', '$ 90.000,00', '10.00%', 'c/ SO: 12,00 %'],
      // Every markup with the same two decimals, too (review of p8/pricing-claro-tarjetas.png: 3.0% next to 10.00%).
      ['Sugerido', '$ 13.845,00', '30.00%', 'c/ SO: 50,00 %'],
      ['Gremio', '$ 12.780,00', '20.00%', 'c/ SO: 38,89 %'],
      ['Web Transf.', '$ 16.000,00', '21.50%', 'c/ SO: 26,50 %'],
    ]);
    // Compact card keeps c/IVA and Rebate in the panel; a product without sell out renders no c/ SO line.
    expect(card).not.toHaveTextContent('c/IVA');
    expect(card).not.toHaveTextContent('Rebate');
    expect(tarjeta('SKU-DOS')).not.toHaveTextContent('c/ SO');
    // The row's color, as its tone.
    expect(card.querySelector('button')).toHaveAttribute('data-tono', 'OK');
    expect(tarjeta('SKU-DOS').querySelector('button')).not.toHaveAttribute('data-tono');
  });

  it('a manual Gremio price shows a pencil icon, not an emoji, on the card and in the panel', async () => {
    productosAPI.listarTienda.mockResolvedValue({
      data: { productos: [{ ...PRIMERO, tiene_override_gremio: true }], total: 1 },
    });
    await renderTienda();

    const marca = tarjeta('SKU-UNO').querySelector('[aria-label="Precio manual"]');
    expect(marca.querySelector('svg')).toHaveAttribute('aria-hidden', 'true');
    await click(within(tarjeta('SKU-UNO')).getByRole('button'));
    expect(panel().querySelector('.manual-badge svg')).not.toBeNull();
    expect(document.body.textContent).not.toContain('✏️');
  });

  it('the view switch and "Mostrar" live in the sheet; "Mostrando" stays above the cards', async () => {
    await renderTienda();

    expect(screen.getByText(/Mostrando 2 de 120 productos/)).toBeInTheDocument();
    expect(screen.queryByRole('switch', { name: 'Probar vista nueva' })).toBeNull();
    expect(screen.queryByText('Mostrar:')).toBeNull();

    await click(screen.getByRole('button', { name: /Filtros/ }));
    const hoja = within(screen.getByRole('dialog', { name: 'Filtros y acciones' }));
    expect(hoja.getByRole('switch', { name: 'Probar vista nueva' })).toBeInTheDocument();
    await act(async () => {
      fireEvent.change(hoja.getByRole('combobox', { name: 'Mostrar' }), { target: { value: '100' } });
    });
    await waitFor(() => expect(ultimoListado()).toMatchObject({ page_size: 100 }));
  });

  it('a tap on a card opens its panel full screen with Precios first, and "Tienda" goes back', async () => {
    await renderTienda();

    await click(within(tarjeta('SKU-UNO')).getByRole('button'));
    expect(within(panel()).getAllByRole('tab')[0]).toHaveTextContent('Precios');
    expect(within(panel()).getByRole('tab', { name: 'Precios' })).toHaveAttribute('aria-selected', 'true');
    // Tapping a price on the card did not open an editor there: the card is a plain button.
    expect(lista().querySelector('input')).toBeNull();

    await click(within(panel()).getByRole('button', { name: /Tienda/ }));
    expect(screen.queryByRole('complementary', { name: 'Detalle del producto' })).toBeNull();
  });

  it('"Filtros" opens a sheet with the page\'s filter controls and actions; a filter sets its URL param', async () => {
    await renderTienda();
    const bar = within(screen.getByRole('region', { name: 'Filtros y acciones' }));
    expect(bar.getByPlaceholderText('Buscar productos...')).toBeInTheDocument();
    // On the bar only the search and "Filtros": the controls live in the sheet.
    expect(bar.queryByTitle('Filtrar por stock')).toBeNull();

    await click(bar.getByRole('button', { name: /Filtros/ }));
    const hoja = within(screen.getByRole('dialog', { name: 'Filtros y acciones' }));
    for (const nombre of ['Marcas', 'Subcategorías', 'PM', 'Auditoría', 'Avanzados', 'Limpiar', /Exportar/,
      'Calcular Web Transf.']) {
      expect(hoja.getByRole('button', { name: nombre })).toBeInTheDocument();
    }

    await act(async () => {
      fireEvent.change(hoja.getByTitle('Filtrar por stock'), { target: { value: 'con_stock' } });
    });
    await waitFor(() => expect(location.search).toContain('stock=con_stock'));
    await waitFor(() => expect(ultimoListado()).toMatchObject({ con_stock: true }));

    // A filter's own panel opens inside the sheet, not behind it.
    await click(hoja.getByRole('button', { name: 'Avanzados' }));
    expect(hoja.getByRole('heading', { name: 'Filtros Avanzados' })).toBeInTheDocument();

    await click(hoja.getByRole('button', { name: 'Cerrar' }));
    expect(screen.queryByRole('dialog', { name: 'Filtros y acciones' })).toBeNull();
  });

  it('pages with the page\'s own pagination', async () => {
    productosAPI.listarTienda.mockResolvedValue({
      data: { productos: Array.from({ length: 50 }, (_, i) => ({ ...SEGUNDO, item_id: i + 1, codigo: `SKU-${i}` })), total: 120 },
    });
    await act(async () => {
      render(<MemoryRouter><Tienda /></MemoryRouter>);
    });
    await waitFor(() => expect(within(lista()).getAllByRole('listitem')).toHaveLength(50));

    await click(screen.getByRole('button', { name: /Siguiente/ }));
    await waitFor(() => expect(ultimoListado()).toMatchObject({ page: 2 }));
    expect(screen.getByText(/Página 2/)).toBeInTheDocument();
  });

  it('on a desktop the new view keeps its table and toolbar: no cards, no sheet button', async () => {
    telefono.on = false;
    await renderTienda();

    expect(screen.getByRole('table', { name: 'Productos de Tienda' })).toBeInTheDocument();
    expect(screen.queryByRole('list', { name: 'Productos de Tienda' })).toBeNull();
    const bar = within(screen.getByRole('region', { name: 'Filtros y acciones' }));
    expect(bar.getByTitle('Filtrar por stock')).toBeInTheDocument();
    expect(bar.queryByRole('button', { name: /^Filtros/ })).toBeNull();
    expect(screen.getByRole('switch', { name: 'Probar vista nueva' })).toBeInTheDocument();
  });

  it('"Buscar en la tabla" is not on a phone, in the new view or the old one', async () => {
    await renderTienda();
    expect(screen.queryByRole('button', { name: /buscar en la tabla/i })).not.toBeInTheDocument();
  });

  it('the old view on a phone has no "Buscar en la tabla" either', async () => {
    localStorage.setItem('tienda.vistaNueva', '0');
    await renderTienda();
    expect(screen.queryByRole('button', { name: /buscar en la tabla/i })).not.toBeInTheDocument();
  });

  it('the old view: the tabs and a manual Gremio price use icons, not emoji', async () => {
    telefono.on = false;
    localStorage.setItem('tienda.vistaNueva', '0');
    productosAPI.listarTienda.mockResolvedValue({
      data: { productos: [{ ...PRIMERO, tiene_override_gremio: true }], total: 1 },
    });
    await renderTienda();

    for (const nombre of ['Productos', 'Setup Markups']) {
      const tab = screen.getByRole('button', { name: nombre });
      expect(tab.querySelector('svg')).toHaveAttribute('aria-hidden', 'true');
    }
    expect(document.querySelector('.manual-badge svg')).not.toBeNull();
    expect(document.body.textContent).not.toMatch(/✏️|📦 Productos|⚙️ Setup/);
  });
});
