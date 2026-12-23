import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, waitFor, act, within, fireEvent, cleanup } from '@testing-library/react';
import { renderWithRouter } from '../test/renderWithRouter';
import Tienda from './Tienda';
import api, { productosAPI } from '../services/api';

// Live color sync is not exercised here; stub the subscription so the page renders without an SSEProvider.
vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));

// Every permission granted unless a test denies it (the global stub grants all and cannot be changed per test).
const permisos = vi.hoisted(() => ({ denegados: new Set() }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({
    permisos: [],
    rol: null,
    cargandoPermisos: false,
    tienePermiso: (codigo) => !permisos.denegados.has(codigo),
  }),
  PermisosProvider: ({ children }) => children,
}));

const STORAGE_KEY = 'tienda.vistaNueva';

const PRODUCTO = {
  item_id: 1,
  codigo: 'SKU-NUEVA',
  descripcion: 'Producto vista nueva',
  marca: 'BRAND_X',
  stock: 5,
  moneda_costo: 'USD',
  costo: 10,
  precio_lista_ml: 90000,
  markup: 10,
  participa_rebate: true,
  precio_rebate: 85000,
  markup_rebate: 4,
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
  precio_3_cuotas: 99000,
  markup_3_cuotas: 1,
  precio_6_cuotas: 104000,
  markup_6_cuotas: 2,
  precio_9_cuotas: 110000,
  markup_9_cuotas: 3,
  precio_12_cuotas: 120000,
  markup_12_cuotas: 4,
  color_marcado_tienda: 'verde',
  sell_in_out: {
    sell_out: Object.fromEntries(
      ['clasica', 'rebate', 'sugerido', 'gremio', 'web_transf', 'cuota_clasica_3', 'cuota_clasica_6', 'cuota_clasica_9', 'cuota_clasica_12'].map((k) => [
        k,
        { monto_unit: 500, campana_ids: [243], topes: [{ campana_id: 243, tope_unidades: 70, vendidas: 64 }] },
      ]),
    ),
    markups_sell_in: {},
    markups_sell_in_out: {
      clasica: 12,
      rebate: 6,
      sugerido: 50,
      gremio: 38.89,
      web_transf: 26.5,
      cuota_clasica_3: 11.2,
      cuota_clasica_6: 12.3,
      cuota_clasica_9: 13.4,
      cuota_clasica_12: 14.5,
    },
  },
};

function setupApiMocks(productos = [PRODUCTO]) {
  productosAPI.listarTienda.mockReset();
  productosAPI.listarTienda.mockResolvedValue({ data: { productos, total: productos.length } });
  productosAPI.statsDinamicos.mockResolvedValue({ data: {} });
  productosAPI.marcas.mockResolvedValue({ data: { marcas: [] } });
  productosAPI.subcategorias.mockResolvedValue({ data: { categorias: [] } });
  api.get.mockImplementation((url) => {
    if (url === '/tipo-cambio/actual') return Promise.resolve({ data: { compra: 1000, venta: 1000 } });
    if (url.startsWith('/auditoria') || url.startsWith('/usuarios/pms')) return Promise.resolve({ data: [] });
    return Promise.resolve({ data: {} });
  });
  api.patch.mockReset();
  api.patch.mockResolvedValue({ data: {} });
  api.post.mockReset();
  api.post.mockResolvedValue({ data: {} });
}

async function renderTienda() {
  await act(async () => {
    renderWithRouter(<Tienda />);
  });
  await waitFor(() => expect(screen.getByText(PRODUCTO.descripcion)).toBeInTheDocument());
}

const tablaNueva = () => screen.queryByRole('table', { name: 'Productos de Tienda' });

async function encenderVistaNueva() {
  await act(async () => {
    fireEvent.click(screen.getByRole('switch', { name: 'Vista nueva' }));
  });
  await waitFor(() => expect(tablaNueva()).toBeInTheDocument());
  return tablaNueva();
}

// The instalments are off by default in the new view (S8): the column picker turns the four on.
async function mostrarCuotas() {
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: /Columnas/ }));
  });
  const picker = within(screen.getByRole('group', { name: 'Elegir columnas visibles' }));
  for (const n of [3, 6, 9, 12]) {
    await act(async () => {
      fireEvent.click(picker.getByRole('checkbox', { name: `${n} Cuotas` }));
    });
  }
}

beforeEach(() => {
  localStorage.clear();
  permisos.denegados = new Set();
  setupApiMocks();
});

const vistaNuevaSwitch = () => screen.getByRole('switch', { name: 'Vista nueva' });

describe('Tienda "Vista nueva" switch', () => {
  it('is on by default and shows the new table', async () => {
    await renderTienda();

    expect(tablaNueva()).toBeInTheDocument();
    expect(document.querySelector('table.table-tesla')).toBeNull();
    expect(vistaNuevaSwitch()).toHaveAttribute('aria-checked', 'true');
  });

  it('keeps the previous table for a browser that turned it off', async () => {
    localStorage.setItem(STORAGE_KEY, '0');
    await renderTienda();

    expect(tablaNueva()).not.toBeInTheDocument();
    expect(document.querySelector('table.table-tesla')).not.toBeNull();
    expect(vistaNuevaSwitch()).toHaveAttribute('aria-checked', 'false');
  });

  it('turning it off stores the choice and shows the previous table', async () => {
    await renderTienda();

    await act(async () => {
      fireEvent.click(vistaNuevaSwitch());
    });

    expect(localStorage.getItem(STORAGE_KEY)).toBe('0');
    expect(tablaNueva()).not.toBeInTheDocument();
    expect(document.querySelector('table.table-tesla')).not.toBeNull();
  });

  it('swaps only the table for the new one, keeping the page around it', async () => {
    localStorage.setItem(STORAGE_KEY, '0');
    await renderTienda();
    const tabla = await encenderVistaNueva();

    expect(document.querySelector('table.table-tesla')).toBeNull();
    expect(within(tabla).getByText(PRODUCTO.descripcion)).toBeInTheDocument();
    // The page around the table is the same one.
    expect(screen.getByPlaceholderText('Buscar productos...')).toBeInTheDocument();
    expect(screen.getByText(/Mostrando 1 de 1 productos/)).toBeInTheDocument();
  });

  it('is remembered for the viewer across visits', async () => {
    localStorage.setItem(STORAGE_KEY, '0');
    await renderTienda();
    await encenderVistaNueva();
    expect(localStorage.getItem(STORAGE_KEY)).toBe('1');

    cleanup();
    await renderTienda();
    expect(tablaNueva()).toBeInTheDocument();
    expect(vistaNuevaSwitch()).toHaveAttribute('aria-checked', 'true');

    await act(async () => {
      fireEvent.click(screen.getByRole('switch', { name: 'Vista nueva' }));
    });
    expect(tablaNueva()).not.toBeInTheDocument();
    expect(localStorage.getItem(STORAGE_KEY)).toBe('0');
  });

  it('shows the new table when the browser storage throws', async () => {
    // Only this switch's key throws: other page preferences are outside this change.
    const realGet = localStorage.getItem;
    const realSet = localStorage.setItem;
    const getItem = vi.spyOn(localStorage, 'getItem').mockImplementation((key) => {
      if (key === STORAGE_KEY) throw new Error('blocked');
      return realGet(key);
    });
    const setItem = vi.spyOn(localStorage, 'setItem').mockImplementation((key, value) => {
      if (key === STORAGE_KEY) throw new Error('blocked');
      return realSet(key, value);
    });
    try {
      await renderTienda();
      expect(tablaNueva()).toBeInTheDocument();
    } finally {
      getItem.mockRestore();
      setItem.mockRestore();
    }
  });
});

describe('Tienda new table', () => {
  beforeEach(() => {
    localStorage.setItem(STORAGE_KEY, '1');
  });

  it('shows the column groups and every column of the Normal view', async () => {
    await renderTienda();
    const tabla = tablaNueva();

    for (const grupo of ['Producto', 'Costos', 'Mercado Libre', 'Lista', 'Web']) {
      expect(within(tabla).getByRole('columnheader', { name: grupo })).toBeInTheDocument();
    }
    // The pinned Código header also holds the select-all box (a resizable header is named by its title alone).
    const codigo = within(tabla).getByRole('columnheader', { name: 'Código' });
    expect(within(codigo).getByRole('checkbox', { name: 'Seleccionar todos' })).toBeInTheDocument();
    for (const columna of [
      'Descripción', 'Marca', 'Stock', 'Costo', 'Costo SI', 'Precio Clásica', 'Precio Sugerido ARS',
      'Precio Gremio ARS', 'Web Transf.', 'Web Tarjeta',
    ]) {
      expect(within(tabla).getByRole('columnheader', { name: columna })).toBeInTheDocument();
    }
    // Its buttons live in the row panel (S11): Tienda.desplegable.test.jsx.
    expect(within(tabla).queryByRole('columnheader', { name: 'Acciones' })).not.toBeInTheDocument();
    expect(within(tabla).queryByRole('columnheader', { name: '3 Cuotas' })).not.toBeInTheDocument();
  });

  it('adds the Cuotas group when the column picker turns the instalments on', async () => {
    await renderTienda();
    await mostrarCuotas();
    const tabla = tablaNueva();

    expect(within(tabla).getByRole('columnheader', { name: 'Cuotas' })).toBeInTheDocument();
    for (const n of [3, 6, 9, 12]) {
      expect(within(tabla).getByRole('columnheader', { name: `${n} Cuotas` })).toBeInTheDocument();
    }
    expect(within(tabla).getByText('$99.000')).toBeInTheDocument();
  });

  it('has no Web Tarjeta column without its permission', async () => {
    permisos.denegados = new Set(['tienda.ver_web_tarjeta']);
    await renderTienda();

    expect(within(tablaNueva()).queryByRole('columnheader', { name: 'Web Tarjeta' })).not.toBeInTheDocument();
    expect(tablaNueva().querySelector('[data-column="web_tarjeta"]')).toBeNull();
  });

  it('shows the "c/ SO" line and cap progress under every price column including Cuotas', async () => {
    await renderTienda();
    await mostrarCuotas();
    const fila = within(tablaNueva()).getByText(PRODUCTO.descripcion).closest('tr');
    const celda = (key) => fila.querySelector(`[data-column="${key}"]`);

    expect(celda('precio_clasica')).toHaveTextContent('c/ SO: 12,00 %');
    expect(celda('precio_clasica')).toHaveTextContent('vendidas 64 / tope 70');
    // Owner 17/12: no Rebate in Precio Clásica, so no Rebate c/ SO either.
    expect(celda('precio_clasica')).not.toHaveTextContent('c/ SO: 6,00 %');
    expect(celda('precio_sugerido')).toHaveTextContent('c/ SO: 50,00 %');
    expect(celda('precio_gremio')).toHaveTextContent('c/ SO: 38,89 %');
    expect(celda('web_transf')).toHaveTextContent('c/ SO: 26,50 %');
    expect(celda('precio_3_cuotas')).toHaveTextContent('c/ SO: 11,20 %');
    expect(celda('precio_6_cuotas')).toHaveTextContent('c/ SO: 12,30 %');
    expect(celda('precio_9_cuotas')).toHaveTextContent('c/ SO: 13,40 %');
    expect(celda('precio_12_cuotas')).toHaveTextContent('c/ SO: 14,50 %');
  });

  it('Shift+click on a header sorts by a second column', async () => {
    await renderTienda();
    const tabla = tablaNueva();

    await act(async () => {
      fireEvent.click(within(tabla).getByRole('button', { name: 'Marca' }));
    });
    await act(async () => {
      fireEvent.click(within(tablaNueva()).getByRole('button', { name: 'Stock' }), { shiftKey: true });
    });

    await waitFor(() =>
      expect(productosAPI.listarTienda).toHaveBeenLastCalledWith(
        expect.objectContaining({ orden_campos: 'marca,stock', orden_direcciones: 'asc,asc' }),
      ),
    );
    // Both columns carry their place in the sort.
    expect(within(tablaNueva()).getAllByTestId('sort-order').map((n) => n.textContent)).toEqual(['1', '2']);
  });

  it('saves a markup sugerido edited in the new table through the same endpoint', async () => {
    api.patch.mockResolvedValue({ data: { ...PRODUCTO, markup_sugerido_valor: 7 } });
    await renderTienda();
    const fila = within(tablaNueva()).getByText(PRODUCTO.descripcion).closest('tr');

    await act(async () => {
      fireEvent.click(within(fila).getByTitle('Clic para editar markup sugerido'));
    });
    const input = fila.querySelector('.markup-sugerido-edit-input');
    fireEvent.change(input, { target: { value: '7' } });
    await act(async () => {
      fireEvent.keyDown(input, { key: 'Enter' });
    });

    expect(api.patch).toHaveBeenCalledWith('/markups-tienda/productos/1/markup-sugerido', { markup_sugerido: 7 });
  });

  it('saves an instalment edited in the new table through the same endpoint', async () => {
    await renderTienda();
    await mostrarCuotas();
    const fila = within(tablaNueva()).getByText(PRODUCTO.descripcion).closest('tr');

    await act(async () => {
      fireEvent.click(within(fila).getByText('$99.000'));
    });
    const input = fila.querySelector('[data-column="precio_3_cuotas"] input');
    fireEvent.change(input, { target: { value: '98000' } });
    await act(async () => {
      fireEvent.keyDown(input, { key: 'Enter' });
    });

    expect(api.post).toHaveBeenCalledWith('/precios/set-cuota', null, {
      params: { item_id: 1, tipo_cuota: '3', precio: 98000 },
    });
  });

  it('paints a colored row with the row color tokens', async () => {
    await renderTienda();
    const fila = within(tablaNueva()).getByText(PRODUCTO.descripcion).closest('tr');

    expect(fila).toHaveAttribute('data-tone');
    expect(fila.style.getPropertyValue('--row-tone-bg')).toBe('var(--product-ok-bg)');
    expect(fila.style.getPropertyValue('--row-tone-fg')).toBe('var(--product-ok-text)');
  });

  it('selects rows with the page selection, the header box selecting them all', async () => {
    setupApiMocks([PRODUCTO, { ...PRODUCTO, item_id: 2, codigo: 'SKU-2', descripcion: 'Otro producto' }]);
    await renderTienda();
    const tabla = tablaNueva();

    await act(async () => {
      fireEvent.click(within(tabla).getByRole('checkbox', { name: 'Seleccionar todos' }));
    });

    expect(screen.getByText(/2 productos seleccionados/)).toBeInTheDocument();
    expect(within(tablaNueva()).getByRole('checkbox', { name: 'Seleccionar SKU-2' })).toBeChecked();
  });
});
