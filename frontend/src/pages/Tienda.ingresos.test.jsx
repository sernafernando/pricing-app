/**
 * D3d (Daniela) on Tienda: the "Ingresos" filter with its period (shared by the old and the new view), the old
 * ERP-creation filter renamed "Altas en el ERP".
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, waitFor, act } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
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

describe('Tienda — Ingresos filter', () => {
  it('sends ingreso / ingreso_dias to the list and the stats when picked', async () => {
    setupApiMocks();
    const user = userEvent.setup();
    await renderPage();
    await act(async () => {
      await user.click(screen.getAllByRole('button', { name: /avanzados/i })[0]);
    });

    await act(async () => {
      await user.selectOptions(screen.getByRole('combobox', { name: 'Ingresos' }), 'nuevos');
    });
    await waitFor(() => expect(productosAPI.listarTienda).toHaveBeenLastCalledWith(expect.objectContaining({ ingreso: 'nuevos' })));
    await waitFor(() =>
      expect(productosAPI.statsDinamicos).toHaveBeenLastCalledWith(expect.objectContaining({ ingreso: 'nuevos' })),
    );

    await act(async () => {
      await user.selectOptions(screen.getByRole('combobox', { name: 'Período de ingresos' }), '60');
    });
    await waitFor(() =>
      expect(productosAPI.listarTienda).toHaveBeenLastCalledWith(expect.objectContaining({ ingreso: 'nuevos', ingreso_dias: 60 })),
    );
  });

  it('"Limpiar Todos" of the advanced panel clears it and resets the period', async () => {
    setupApiMocks();
    const user = userEvent.setup();
    await renderPage('/tienda?ingreso=reingresos&ingreso_dias=30');
    await act(async () => {
      await user.click(screen.getAllByRole('button', { name: /avanzados/i })[0]);
    });
    await act(async () => {
      await user.click(screen.getByRole('button', { name: 'Limpiar Todos' }));
    });

    await waitFor(() => {
      const params = productosAPI.listarTienda.mock.calls.at(-1)[0];
      expect(params.ingreso).toBeUndefined();
      expect(params.ingreso_dias).toBeUndefined();
    });
    expect(screen.getByRole('combobox', { name: 'Período de ingresos' })).toHaveValue('7');
  });

  it('counts it in the "Avanzados" button', async () => {
    setupApiMocks();
    await renderPage('/tienda?ingreso=nuevos');
    const boton = screen.getAllByRole('button', { name: /avanzados/i })[0];
    expect(boton).toHaveClass('active');
    expect(boton).toHaveTextContent('1');
  });

  it('opens a shared link with the filter on', async () => {
    setupApiMocks();
    await renderPage('/tienda?ingreso=reingresos&ingreso_dias=30');
    await waitFor(() =>
      expect(productosAPI.listarTienda).toHaveBeenLastCalledWith(
        expect.objectContaining({ ingreso: 'reingresos', ingreso_dias: 30 }),
      ),
    );
  });

  it('renames the ERP-creation select and card "Altas"', async () => {
    setupApiMocks();
    const user = userEvent.setup();
    await renderPage();
    expect(screen.getAllByText(/Altas \(7 días\)/).length).toBeGreaterThan(0);
    expect(screen.queryByText(/Nuevos \(7 días\)/)).not.toBeInTheDocument();
    await act(async () => {
      await user.click(screen.getAllByRole('button', { name: /avanzados/i })[0]);
    });
    expect(screen.getByText('✨ Altas en el ERP')).toBeInTheDocument();
    expect(screen.queryByText('✨ Productos Nuevos')).not.toBeInTheDocument();
  });
});
