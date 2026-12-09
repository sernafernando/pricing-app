/**
 * buscar-en-tabla in Tienda (old and new views): the find asks where the matches sit in the WHOLE list (same filters
 * and sort), goes to the page that holds one and marks its row -- it never filters the list.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, waitFor, act } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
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

const FAR = { ...PRODUCTO, item_id: 999, codigo: 'SKU-LEJOS', descripcion: 'Producto lejano' };
const findCalls = () => api.get.mock.calls.filter(([url]) => url === '/productos/tienda/find').map(([, { params }]) => params);

beforeEach(() => {
  localStorage.clear();
  permisos.denegados = new Set();
  productosAPI.statsDinamicos.mockResolvedValue({ data: {} });
  productosAPI.marcas.mockResolvedValue({ data: { marcas: [] } });
  productosAPI.subcategorias.mockResolvedValue({ data: { categorias: [] } });
  productosAPI.listarTienda.mockReset();
  productosAPI.listarTienda.mockImplementation((params) =>
    Promise.resolve({ data: { productos: params.page === 3 ? [FAR] : [PRODUCTO], total: 120 } }),
  );
  api.get.mockImplementation((url) => {
    if (url === '/productos/tienda/find') return Promise.resolve({ data: { total: 1, matches: [{ index: 110, key: '999' }] } });
    if (url === '/tipo-cambio/actual') return Promise.resolve({ data: { compra: 1000, venta: 1000 } });
    if (url.startsWith('/auditoria') || url.startsWith('/usuarios/pms')) return Promise.resolve({ data: [] });
    return Promise.resolve({ data: {} });
  });
});

async function buscarEnLaTabla(texto) {
  await act(async () => {
    renderWithRouter(<Tienda />);
  });
  await screen.findByText(PRODUCTO.descripcion);
  await userEvent.click(screen.getByRole('button', { name: /buscar en la tabla/i }));
  await userEvent.type(screen.getByRole('searchbox', { name: 'Buscar en toda la tabla' }), `${texto}{Enter}`);
}

describe.each([
  ['today\'s view', '0'],
  ['the new view', '1'],
])('Tienda: buscar en la tabla (%s)', (_, vista) => {
  beforeEach(() => localStorage.setItem(STORAGE_KEY, vista));

  it('Enter in its box finds; it does not also turn on the table\'s navigation mode', async () => {
    await buscarEnLaTabla('lejano');

    await waitFor(() => expect(findCalls()).toHaveLength(1));
    expect(screen.queryByText(/Modo Navegación Activo/)).not.toBeInTheDocument();
  });

  it('asks the whole list with its filters and sort, goes to the match page and marks the row', async () => {
    await buscarEnLaTabla('lejano');

    await waitFor(() => expect(findCalls()).toHaveLength(1));
    const { page, page_size: pageSize, ...listed } = productosAPI.listarTienda.mock.calls[0][0];
    void page, pageSize;
    expect(findCalls()[0]).toEqual({ ...listed, find: 'lejano' });
    expect(await screen.findByText('1 de 1')).toBeInTheDocument();
    await waitFor(() => expect(productosAPI.listarTienda.mock.calls.at(-1)[0]).toMatchObject({ page: 3 }));
    await waitFor(() => expect(document.querySelector('[data-find-match]')).toHaveTextContent('Producto lejano'));
    // It never filters: the list was never asked with the text.
    expect(productosAPI.listarTienda.mock.calls.every(([params]) => !('find' in params))).toBe(true);
  });
});
