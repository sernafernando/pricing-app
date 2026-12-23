import { describe, it, expect, vi } from 'vitest';
import { screen, waitFor, act, within } from '@testing-library/react';
import { renderWithRouter } from '../test/renderWithRouter';
import Tienda from './Tienda';
import api, { productosAPI } from '../services/api';

// Live color sync is not exercised here; stub the subscription so the page renders without an SSEProvider.
vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));

// Owner (2026-11-12): Tienda shows the lower cost with sell in and the extra profit with sell in / sell out, on
// Tienda's own nets. Sell in is one figure per row; sell out is per key (backend `SellInOutTienda`).
const BASE = {
  marca: 'BRAND_X',
  stock: 5,
  moneda_costo: 'USD',
  costo: 10,
  precio_gremio_sin_iva: 12780,
  precio_gremio_con_iva: 15463.8,
  markup_gremio: 20,
  precio_sugerido_sin_iva: 13845,
  precio_sugerido_con_iva: 16752.45,
  markup_sugerido_total: 30,
  participa_web_transferencia: true,
  porcentaje_markup_web: 6,
  precio_web_transferencia: 16000,
  markup_web_real: 21.5,
};

const CON_SELL_IN_OUT = {
  ...BASE,
  item_id: 1,
  codigo: 'SKU-SIO',
  descripcion: 'Producto SISO',
  sell_in_out: {
    sell_in: {
      compra_item_id: 7,
      bono_id: null,
      bono_ids: [],
      descuento_unit: 1000,
      costo: 9000,
      unidades_restantes: 2,
      moneda_costo: 'USD',
      costo_moneda: 9,
      descuento_unit_moneda: 1,
    },
    sell_out: { gremio: { monto_unit: 500, campana_ids: [3] }, sugerido: { monto_unit: 500, campana_ids: [3] } },
    markups_sell_in: { gremio: 33.33, sugerido: 44.44, web_transf: 27.12 },
    markups_sell_in_out: { gremio: 38.89, sugerido: 50 },
  },
};

const SIN_SELL_IN_OUT = { ...BASE, item_id: 2, codigo: 'SKU-NADA', descripcion: 'Producto normal', sell_in_out: null };

function setupApiMocks(productos) {
  productosAPI.listarTienda.mockResolvedValue({ data: { productos, total: productos.length } });
  productosAPI.statsDinamicos.mockResolvedValue({ data: {} });
  productosAPI.marcas.mockResolvedValue({ data: { marcas: [] } });
  productosAPI.subcategorias.mockResolvedValue({ data: { categorias: [] } });
  api.get.mockImplementation((url) => {
    if (url === '/tipo-cambio/actual') return Promise.resolve({ data: { compra: 1000, venta: 1000 } });
    if (url.startsWith('/auditoria') || url.startsWith('/usuarios/pms')) return Promise.resolve({ data: [] });
    return Promise.resolve({ data: {} });
  });
}

async function renderFila(producto) {
  // The previous table, which a browser keeps by turning "Vista nueva" off.
  localStorage.setItem('tienda.vistaNueva', '0');
  setupApiMocks([producto]);
  await act(async () => {
    renderWithRouter(<Tienda />);
  });
  await waitFor(() => expect(screen.getByText(producto.descripcion)).toBeInTheDocument());
  return screen.getByText(producto.descripcion).closest('tr');
}

describe('Tienda sell in / sell out', () => {
  it('shows the cost alone on its line, never a cost with sell in (costo SI T5 PR B)', async () => {
    // CON_SELL_IN_OUT still carries an older payload's sell in: never rendered.
    const fila = await renderFila(CON_SELL_IN_OUT);

    expect(within(fila).queryByText(/c\/ sell in/)).not.toBeInTheDocument();
    expect(within(fila).getByText('USD $10.00').textContent).toBe('USD $10.00');
  });

  it('shows the extra profit per key, with sell out only where that key has one', async () => {
    const fila = await renderFila(CON_SELL_IN_OUT);

    expect(within(fila).getByText('c/ SO: 38,89 %')).toBeInTheDocument();
    expect(within(fila).getByText('c/ SO: 50,00 %')).toBeInTheDocument();
    // D1: no markup c/ sell in line, and web_transf has no sell out: only two "c/ SO" lines in the row.
    expect(within(fila).queryByText(/^c\/ sell in:/)).not.toBeInTheDocument();
    expect(within(fila).queryByText(/27\.12%/)).not.toBeInTheDocument();
    expect(within(fila).getAllByText(/c\/ SO/)).toHaveLength(2);
  });

  it('labels the markup "c/ SO" when the row has sell out but no sell in', async () => {
    const fila = await renderFila({
      ...BASE,
      item_id: 3,
      codigo: 'SKU-SO',
      descripcion: 'Solo campañas',
      sell_in_out: {
        sell_in: null,
        sell_out: { gremio: { monto_unit: 500, campana_ids: [3] } },
        markups_sell_in: {},
        markups_sell_in_out: { gremio: 25.5 },
      },
    });

    expect(within(fila).getByText('c/ SO: 25,50 %')).toBeInTheDocument();
    expect(within(fila).queryByText(/c\/ sell in/)).not.toBeInTheDocument();
    expect(within(fila).getByText('USD $10.00')).toBeInTheDocument();
  });

  it('shows a Tienda Nube sell out only under Web Transf. when only that key has one', async () => {
    const fila = await renderFila({
      ...BASE,
      item_id: 4,
      codigo: 'SKU-TN',
      descripcion: 'Solo Tienda Nube',
      sell_in_out: {
        sell_in: null,
        sell_out: { web_transf: { monto_unit: 800, campana_ids: [9] } },
        markups_sell_in: {},
        markups_sell_in_out: { web_transf: 26.5 },
      },
    });

    const lineas = within(fila).getAllByText(/c\/ SO/);
    expect(lineas).toHaveLength(1);
    expect(lineas[0]).toHaveTextContent('c/ SO: 26,50 %');
    expect(lineas[0].closest('.web-transf-info')).not.toBeNull();
  });

  // Owner (2026-12-02, "a. En todo"): Clásica, Rebate and the instalments carry their own "c/ SO" line too.
  const CON_ML = {
    ...BASE,
    item_id: 7,
    codigo: 'SKU-ML',
    descripcion: 'Con precios ML',
    precio_lista_ml: 90000,
    markup: 10,
    participa_rebate: true,
    precio_rebate: 85000,
    markup_rebate: 4,
    precio_3_cuotas: 99000,
    markup_3_cuotas: 1,
    precio_12_cuotas: 120000,
    markup_12_cuotas: 2,
    sell_in_out: {
      sell_out: Object.fromEntries(
        ['clasica', 'rebate', 'cuota_clasica_3', 'cuota_clasica_12'].map((k) => [k, { monto_unit: 1000, campana_ids: [5] }]),
      ),
      markups_sell_in: {},
      markups_sell_in_out: { clasica: 12, rebate: 6, cuota_clasica_3: 3, cuota_clasica_12: 4 },
    },
  };

  it('shows "c/ SO" under the Clásica markup and no Rebate line (owner 17/12)', async () => {
    const fila = await renderFila(CON_ML);

    const precio = within(fila).getByText('$90.000').closest('td');
    expect(within(precio).getByText('c/ SO: 12,00 %')).toBeInTheDocument();
    expect(precio).not.toHaveTextContent('c/ SO: 6,00 %');
  });

  it('centers the stock in the old table (owner 17/12)', async () => {
    const fila = await renderFila(CON_ML);

    expect(fila.querySelector('td.tienda-stock-cell')).toHaveTextContent(String(CON_ML.stock));
  });

  it('shows "c/ SO" under each instalment markup in the Cuotas view', async () => {
    await renderFila(CON_ML);
    await act(async () => {
      screen.getByRole('button', { name: 'Normal' }).click();
    });

    const fila = screen.getByText('Con precios ML').closest('tr');
    expect(within(fila).getByText('$99.000').closest('td')).toHaveTextContent('c/ SO: 3,00 %');
    expect(within(fila).getByText('$120.000').closest('td')).toHaveTextContent('c/ SO: 4,00 %');
  });

  it('shows the empty marker, never "undefined", for a row without a cost', async () => {
    const fila = await renderFila({ ...SIN_SELL_IN_OUT, item_id: 5, descripcion: 'Sin costo', costo: null });

    expect(fila).not.toHaveTextContent('undefined');
    // Marca, stock, then the cost cell.
    const costo = within(fila).getByText('BRAND_X').closest('td').nextElementSibling.nextElementSibling;
    expect(costo).toHaveTextContent(/^-$/);
  });

  it('shows the costo SI in its own column right after the list cost (S13 two columns)', async () => {
    const fila = await renderFila({
      ...SIN_SELL_IN_OUT,
      costo_si: { costo: 20000, moneda: 'ARS', fuente: 'lista', desde: null, tipo_cambio: null, tipo_cambio_fecha: null, costo_ars: 20000 },
    });

    const costo = within(fila).getByText('BRAND_X').closest('td').nextElementSibling.nextElementSibling;
    expect(costo).toHaveTextContent('USD $10.00');
    expect(costo.nextElementSibling).toHaveTextContent(/^ARS \$20000\.00 lista$/);
    const headers = screen.getAllByRole('columnheader').map((th) => th.textContent.trim());
    expect(headers[headers.findIndex((h) => h.startsWith('Costo')) + 1]).toMatch(/^Costo SI/);
  });

  it('a priced row without a cost reads "—" for its markup, never a figure (§7)', async () => {
    const fila = await renderFila({ ...SIN_SELL_IN_OUT, item_id: 6, descripcion: 'Sin costo SI', costo: 0, costo_si: null, markup: null, precio_lista_ml: 52000 });

    const precio = within(fila).getByText('$52.000').closest('td');
    expect(within(precio).getByText('—')).toHaveAttribute('title', 'Sin costo en pesos: no se calcula el markup');
    expect(precio).not.toHaveTextContent(/\d%/);
  });

  it('keeps a row without sell in or sell out as it was', async () => {
    const fila = await renderFila(SIN_SELL_IN_OUT);

    expect(within(fila).queryByText(/sell in/)).not.toBeInTheDocument();
    expect(within(fila).getByText('USD $10.00')).toBeInTheDocument();
    expect(within(fila).getByText('Markup: 20.0%')).toBeInTheDocument();
  });
});
