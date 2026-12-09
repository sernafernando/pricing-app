/**
 * D3d (Daniela): "Nuevos ingresos" / "Reingresos" filter with its period, the old ERP-creation filter renamed
 * "Altas en el ERP".
 */
import { describe, it, expect, vi } from 'vitest';
import { screen, waitFor, act } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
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

async function openAdvanced(user) {
  await act(async () => {
    await user.click(screen.getByRole('button', { name: /avanzados/i }));
  });
}

describe('Productos — Ingresos filter', () => {
  it('sends ingreso / ingreso_dias to the list and the stats when picked', async () => {
    setupApiMocks();
    const user = userEvent.setup();
    await renderPage();
    await openAdvanced(user);

    productosAPI.listar.mockClear();
    productosAPI.statsDinamicos.mockClear();
    await act(async () => {
      await user.selectOptions(screen.getByRole('combobox', { name: 'Ingresos' }), 'reingresos');
    });
    await waitFor(() => expect(productosAPI.listar).toHaveBeenLastCalledWith(expect.objectContaining({ ingreso: 'reingresos' })));
    await waitFor(() =>
      expect(productosAPI.statsDinamicos).toHaveBeenLastCalledWith(expect.objectContaining({ ingreso: 'reingresos' })),
    );
    expect(productosAPI.listar.mock.calls.at(-1)[0].ingreso_dias).toBeUndefined();

    await act(async () => {
      await user.selectOptions(screen.getByRole('combobox', { name: 'Período de ingresos' }), '30');
    });
    await waitFor(() =>
      expect(productosAPI.listar).toHaveBeenLastCalledWith(expect.objectContaining({ ingreso: 'reingresos', ingreso_dias: 30 })),
    );
  });

  it('offers Nuevos ingresos / Reingresos and periods of 7 to 90 days', async () => {
    setupApiMocks();
    const user = userEvent.setup();
    await renderPage();
    await openAdvanced(user);
    const options = (name) => [...screen.getByRole('combobox', { name }).options].map((o) => o.textContent);
    expect(options('Ingresos')).toEqual(['Todos', 'Nuevos ingresos', 'Reingresos']);
    expect(options('Período de ingresos')).toEqual(['7 días', '15 días', '30 días', '60 días', '90 días']);
    expect(screen.getByRole('combobox', { name: 'Período de ingresos' })).toHaveValue('7');
  });

  it('opens a shared link with the filter on', async () => {
    setupApiMocks();
    await renderPage('/productos?ingreso=nuevos&ingreso_dias=15');
    await waitFor(() =>
      expect(productosAPI.listar).toHaveBeenLastCalledWith(expect.objectContaining({ ingreso: 'nuevos', ingreso_dias: 15 })),
    );
  });

  it('renames the ERP-creation select and its card, which keep filtering as before', async () => {
    setupApiMocks();
    const user = userEvent.setup();
    await renderPage();
    expect(screen.getByText('✨ Altas (7 días)')).toBeInTheDocument();
    expect(screen.queryByText('✨ Nuevos (7 días)')).not.toBeInTheDocument();
    await openAdvanced(user);
    const select = screen.getByText('✨ Altas en el ERP').closest('.filter-item').querySelector('select');
    expect([...select.options].map((o) => o.textContent)).toEqual(['Todos', 'Últimos 7 días']);
    expect(screen.queryByText('✨ Productos Nuevos')).not.toBeInTheDocument();

    await act(async () => {
      await user.selectOptions(select, 'ultimos_7_dias');
    });
    await waitFor(() =>
      expect(productosAPI.listar).toHaveBeenLastCalledWith(expect.objectContaining({ nuevos_ultimos_7_dias: true })),
    );
  });
});

describe('Productos — bulk instalment recalculation narrows by Ingresos', () => {
  it('sends ingreso / ingreso_dias in its filtros, beside the old flag', async () => {
    setupApiMocks();
    api.post.mockResolvedValue({ data: { procesados: 1, errores: 0 } });
    const user = userEvent.setup();
    await renderPage('/productos?ingreso=reingresos&ingreso_dias=30&nuevos=ultimos_7_dias');

    await act(async () => {
      await user.click(screen.getByRole('button', { name: 'Normal' }));
    });
    await act(async () => {
      await user.click(screen.getByRole('button', { name: /Recalcular Cuotas Web/ }));
    });

    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/productos/recalcular-cuotas-masivo', expect.anything()));
    const body = api.post.mock.calls.find(([url]) => url === '/productos/recalcular-cuotas-masivo')[1];
    expect(body.filtros).toMatchObject({ ingreso: 'reingresos', ingreso_dias: 30, nuevos_ultimos_7_dias: true });
  });
});

describe('Productos — bulk PVP calculation narrows by the list\'s filters', () => {
  it('sends Ingresos, Altas en el ERP and MLA filters in its filtros', async () => {
    setupApiMocks();
    api.post.mockResolvedValue({ data: { procesados: 1 } });
    const user = userEvent.setup();
    await renderPage('/productos?ingreso=reingresos&ingreso_dias=30&nuevos=ultimos_7_dias&mla=sin_mla');

    await act(async () => {
      await user.click(screen.getByRole('button', { name: 'Calcular PVP' }));
    });
    await act(async () => {
      await user.click(screen.getByRole('button', { name: /Calcular Precios PVP/ }));
    });
    await act(async () => {
      await user.click(screen.getByRole('button', { name: 'Confirmar' }));
    });

    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/productos/calcular-pvp-masivo', expect.anything()));
    const body = api.post.mock.calls.find(([url]) => url === '/productos/calcular-pvp-masivo')[1];
    expect(body.filtros).toMatchObject({ ingreso: 'reingresos', ingreso_dias: 30, nuevos_ultimos_7_dias: true, con_mla: false });
  });
});

describe('Productos — the "Avanzados" button counts Ingresos', () => {
  it('marks the button with Ingresos alone on', async () => {
    setupApiMocks();
    await renderPage('/productos?ingreso=nuevos');
    const boton = screen.getAllByRole('button', { name: /avanzados/i })[0];
    expect(boton).toHaveClass('active');
    expect(boton).toHaveTextContent('1');
  });
});
