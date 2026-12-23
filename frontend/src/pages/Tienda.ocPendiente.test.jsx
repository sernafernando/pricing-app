/**
 * D3d (Daniela): the green "+N en OC" mark beside the stock, apart from it (units pending on open purchase orders).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, waitFor, act, within } from '@testing-library/react';
import { renderWithRouter } from '../test/renderWithRouter';
import Tienda from './Tienda';
import api, { productosAPI } from '../services/api';

vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));

const PRODUCTO = { item_id: 'Z1', codigo: 'SKU001', descripcion: 'Producto Test', marca: 'BRAND_X', stock: 5, moneda_costo: 'USD', costo: 10 };

function setupApiMocks(productos = [PRODUCTO]) {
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

async function renderPage(url = '/tienda') {
  await act(async () => {
    renderWithRouter(<Tienda />, { initialEntries: [url] });
  });
  await waitFor(() => expect(screen.getByText('Producto Test')).toBeInTheDocument());
}

beforeEach(() => {
  // The previous table, which a browser keeps by turning "Vista nueva" off.
  localStorage.setItem('tienda.vistaNueva', '0');
  productosAPI.listarTienda.mockReset();
  productosAPI.statsDinamicos.mockReset();
});

describe('Tienda old view — open purchase orders beside the stock', () => {
  it('shows "+N en OC" apart from an unchanged stock', async () => {
    setupApiMocks([{ ...PRODUCTO, oc_pendiente: 48 }]);
    await renderPage();
    const row = screen.getByText('Producto Test').closest('tr');
    expect(within(row).getByText('+48 en OC')).toHaveAttribute(
      'aria-label',
      '48 unidades pendientes de ingresar por orden de compra abierta',
    );
    expect(within(row).getByText('5')).toBeInTheDocument();
  });

  it('shows no chip without an open purchase order', async () => {
    setupApiMocks();
    await renderPage();
    expect(within(screen.getByText('Producto Test').closest('tr')).queryByText(/en OC/)).not.toBeInTheDocument();
  });
});
