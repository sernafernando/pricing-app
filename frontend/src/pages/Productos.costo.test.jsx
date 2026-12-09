/**
 * The ERP list cost is not costo SI: without `productos.ver_costos` the Productos listing comes back without it, the
 * Costo cell shows it hidden (***), never as "no cost", and its header does not sort (the order would reveal it).
 * Costo SI stays for everyone (owner 09/12: "los vendedores deben ver el costo SI").
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, waitFor, act, within, fireEvent } from '@testing-library/react';
import { renderWithRouter } from '../test/renderWithRouter';
import Productos from './Productos';
import api, { productosAPI } from '../services/api';

const permisos = { verCostos: false };
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({
    permisos: [],
    rol: null,
    cargandoPermisos: false,
    tienePermiso: (codigo) => codigo !== 'productos.ver_costos' || permisos.verCostos,
  }),
  PermisosProvider: ({ children }) => children,
}));
vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));

function makeProducto(overrides = {}) {
  return {
    item_id: 'ITEM001',
    codigo: 'SKU001',
    descripcion: 'Producto Test',
    marca: 'BRAND_X',
    precio_lista_ml: 100,
    costo: null,
    moneda_costo: 'ARS',
    costo_si: { costo: 43210, moneda: 'ARS', fuente: 'lista', costo_ars: 43210 },
    markup: 5,
    stock: 5,
    subcategoria: 'Sub1',
    ...overrides,
  };
}

function setupApiMocks(productos) {
  productosAPI.listar.mockResolvedValue({ data: { productos, total: productos.length } });
  productosAPI.statsDinamicos.mockResolvedValue({ data: {} });
  productosAPI.marcas.mockResolvedValue({ data: { marcas: [] } });
  productosAPI.subcategorias.mockResolvedValue({ data: { categorias: [] } });
  api.get.mockImplementation((url) => {
    if (url.startsWith('/auditoria') || url.startsWith('/usuarios/pms')) return Promise.resolve({ data: [] });
    if (url === '/offsets-ganancia') return Promise.resolve({ data: [] });
    if (url === '/tipo-cambio-hoy') return Promise.resolve({ data: { tipo_cambio: 1000 } });
    return Promise.resolve({ data: {} });
  });
}

async function renderPage() {
  await act(async () => {
    renderWithRouter(<Productos />, { initialEntries: ['/productos'] });
  });
  await waitFor(() => expect(screen.getByText('Producto Test')).toBeInTheDocument());
}

const costoHeader = () => screen.getAllByRole('columnheader').find((th) => th.textContent.trim().startsWith('Costo') && !th.textContent.includes('SI'));

async function clickCostoHeader() {
  productosAPI.listar.mockClear();
  await act(async () => { fireEvent.click(costoHeader()); });
}

describe('Productos list cost and productos.ver_costos', () => {
  beforeEach(() => { permisos.verCostos = false; });

  it('shows *** for the list cost without the permission, and costo SI stays', async () => {
    setupApiMocks([makeProducto()]);
    await renderPage();

    const row = screen.getByText('Producto Test').closest('tr');
    expect(within(row).getByText('***')).toBeInTheDocument();
    expect(within(row).getByText(/43\.?210/)).toBeInTheDocument();
    expect(row.textContent).not.toMatch(/undefined|NaN/);
  });

  it('does not sort by the list cost without the permission', async () => {
    setupApiMocks([makeProducto()]);
    await renderPage();

    await clickCostoHeader();

    const ordenes = productosAPI.listar.mock.calls.map(([params]) => params?.orden_campos ?? '');
    expect(ordenes.some((o) => o.split(',').includes('costo'))).toBe(false);
  });

  it('shows the list cost and sorts by it with the permission', async () => {
    permisos.verCostos = true;
    setupApiMocks([makeProducto({ costo: 98765 })]);
    await renderPage();

    const row = screen.getByText('Producto Test').closest('tr');
    expect(within(row).queryByText('***')).not.toBeInTheDocument();
    expect(within(row).getByText(/98\.?765/)).toBeInTheDocument();

    await clickCostoHeader();

    await waitFor(() => {
      const ordenes = productosAPI.listar.mock.calls.map(([params]) => params?.orden_campos ?? '');
      expect(ordenes.some((o) => o.split(',').includes('costo'))).toBe(true);
    });
  });
});
