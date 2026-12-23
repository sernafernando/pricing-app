/**
 * D3d (Daniela): the green "+N en OC" mark beside the stock, apart from it (units pending on open purchase orders).
 */
import { describe, it, expect, vi } from 'vitest';
import { screen, waitFor, act, within } from '@testing-library/react';
import { renderWithRouter } from '../test/renderWithRouter';
import Productos from './Productos';
import api, { productosAPI } from '../services/api';

vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));

function makeProducto(overrides = {}) {
  return {
    item_id: 'ITEM001',
    codigo: 'SKU001',
    descripcion: 'Producto Test',
    marca: 'BRAND_X',
    precio_lista_ml: 100,
    costo: 10,
    moneda_costo: 'USD',
    markup: 5,
    stock: 5,
    subcategoria: 'Sub1',
    ...overrides,
  };
}

function setupApiMocks(productos = [makeProducto()]) {
  productosAPI.listar.mockResolvedValue({ data: { productos, total: productos.length } });
  productosAPI.statsDinamicos.mockResolvedValue({ data: { nuevos_ultimos_7_dias: 3 } });
  productosAPI.marcas.mockResolvedValue({ data: { marcas: [] } });
  productosAPI.subcategorias.mockResolvedValue({ data: { categorias: [] } });
  api.get.mockImplementation((url) => {
    if (url.startsWith('/auditoria') || url.startsWith('/usuarios/pms')) return Promise.resolve({ data: [] });
    if (url === '/offsets-ganancia') return Promise.resolve({ data: [] });
    if (url === '/tipo-cambio-hoy') return Promise.resolve({ data: { tipo_cambio: 1000 } });
    return Promise.resolve({ data: {} });
  });
}

async function renderPage(url = '/productos') {
  await act(async () => {
    renderWithRouter(<Productos />, { initialEntries: [url] });
  });
  await waitFor(() => expect(screen.getByText('Producto Test')).toBeInTheDocument());
}

describe('Productos — open purchase orders beside the stock', () => {
  it('shows "+N en OC" apart from an unchanged stock', async () => {
    setupApiMocks([makeProducto({ stock: 5, oc_pendiente: 300 })]);
    await renderPage();
    const row = screen.getByText('Producto Test').closest('tr');
    expect(within(row).getByText('+300 en OC')).toHaveAttribute(
      'title',
      '300 unidades pendientes de ingresar por orden de compra abierta',
    );
    expect(within(row).getByText('5')).toBeInTheDocument();
  });

  it('shows no chip without an open purchase order', async () => {
    setupApiMocks([makeProducto({ stock: 5, oc_pendiente: null })]);
    await renderPage();
    expect(within(screen.getByText('Producto Test').closest('tr')).queryByText(/en OC/)).not.toBeInTheDocument();
  });
});
