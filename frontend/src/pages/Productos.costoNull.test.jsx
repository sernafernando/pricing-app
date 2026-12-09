/**
 * A product the ERP has no cost for (costo null) shows «—» in Costo, never 0 or "$undefined" (owner rule).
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

describe('Productos — a product without a cost', () => {
  it('shows «—» in Costo', async () => {
    setupApiMocks([makeProducto({ costo: null, moneda_costo: 'USD', ppp: null })]);
    await renderPage();
    const row = screen.getByText('Producto Test').closest('tr');
    // The Costo cell (its tooltip is the PPP line).
    expect(within(row).getByTitle('sin PPP')).toHaveTextContent(/^—$/);
    expect(row.textContent).not.toMatch(/undefined|\$0\.00/);
  });

  it('keeps a known cost as before', async () => {
    setupApiMocks([makeProducto({ costo: 10, moneda_costo: 'USD' })]);
    await renderPage();
    expect(within(screen.getByText('Producto Test').closest('tr')).getByText('USD $10.00')).toBeInTheDocument();
  });
});
