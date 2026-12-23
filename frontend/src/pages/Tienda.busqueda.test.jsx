import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, waitFor, act, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderWithRouter } from '../test/renderWithRouter';
import Tienda from './Tienda';
import api, { productosAPI } from '../services/api';

// Live color sync is not exercised here; stub the subscription so the page renders without an SSEProvider.
vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));

const producto = (n, descripcion = `Producto ${n}`) => ({
  item_id: n, codigo: `SKU${n}`, descripcion, marca: 'MARCA', stock: 1, moneda_costo: 'USD', costo: 10,
});

const TAPO = producto(1, 'CAMARA TAPO C500');
const OTRO = producto(2, 'NOTEBOOK OTRA');

function deferred() {
  let resolve;
  const promise = new Promise((r) => { resolve = r; });
  return { promise, resolve };
}

function setupApiMocks() {
  productosAPI.statsDinamicos.mockResolvedValue({ data: {} });
  productosAPI.marcas.mockResolvedValue({ data: { marcas: [] } });
  productosAPI.subcategorias.mockResolvedValue({ data: { categorias: [] } });
  api.get.mockImplementation((url) => {
    if (url === '/tipo-cambio/actual') return Promise.resolve({ data: { compra: 1000, venta: 1000 } });
    if (url.startsWith('/auditoria') || url.startsWith('/usuarios/pms')) return Promise.resolve({ data: [] });
    return Promise.resolve({ data: {} });
  });
}

beforeEach(() => {
  // The previous table, which a browser keeps by turning "Vista nueva" off.
  localStorage.setItem('tienda.vistaNueva', '0');
  productosAPI.listarTienda.mockReset();
  setupApiMocks();
});

describe('Tienda search', () => {
  // Owner report (D3a): "el producto aparece y después vuelve el listado completo".
  it('keeps the searched product when the full list answers after the search', async () => {
    const lista = deferred();
    productosAPI.listarTienda.mockImplementation((params) => {
      if (params.search) return Promise.resolve({ data: { productos: [TAPO], total: 1 } });
      return lista.promise;
    });

    await act(async () => {
      renderWithRouter(<Tienda />, { initialEntries: ['/tienda?search=tapo'] });
    });
    await waitFor(() => expect(screen.getByText('CAMARA TAPO C500')).toBeInTheDocument());

    // The slow, unfiltered page answers last.
    await act(async () => {
      lista.resolve({ data: { productos: [TAPO, OTRO], total: 2 } });
      await lista.promise;
    });

    expect(screen.getByText('CAMARA TAPO C500')).toBeInTheDocument();
    expect(screen.queryByText('NOTEBOOK OTRA')).not.toBeInTheDocument();
    expect(screen.getByText(/Mostrando 1 de 1 productos/)).toBeInTheDocument();
  });

  it('a link with a search never asks for the unfiltered list', async () => {
    productosAPI.listarTienda.mockResolvedValue({ data: { productos: [TAPO], total: 1 } });

    await act(async () => {
      renderWithRouter(<Tienda />, { initialEntries: ['/tienda?search=tapo'] });
    });
    await waitFor(() => expect(screen.getByText('CAMARA TAPO C500')).toBeInTheDocument());

    for (const [params] of productosAPI.listarTienda.mock.calls) {
      expect(params.search).toBe('tapo');
    }
  });

  it('an older search that answers late does not replace the newer one', async () => {
    const vieja = deferred();
    productosAPI.listarTienda.mockImplementation((params) => {
      if (params.search === 'notebook') return vieja.promise;
      if (params.search === 'tapo') return Promise.resolve({ data: { productos: [TAPO], total: 1 } });
      return Promise.resolve({ data: { productos: [TAPO, OTRO], total: 2 } });
    });

    await act(async () => {
      renderWithRouter(<Tienda />, { initialEntries: ['/tienda?search=notebook'] });
    });
    await waitFor(() => expect(productosAPI.listarTienda).toHaveBeenCalledWith(expect.objectContaining({ search: 'notebook' })));

    const input = screen.getByPlaceholderText('Buscar productos...');
    fireEvent.change(input, { target: { value: 'tapo' } });
    await waitFor(() => expect(screen.getByText('CAMARA TAPO C500')).toBeInTheDocument(), { timeout: 2000 });

    await act(async () => {
      vieja.resolve({ data: { productos: [OTRO], total: 1 } });
      await vieja.promise;
    });

    expect(screen.getByText('CAMARA TAPO C500')).toBeInTheDocument();
    expect(screen.queryByText('NOTEBOOK OTRA')).not.toBeInTheDocument();
  });

  it('typing on a later page only asks for the finished term', async () => {
    const pagina = Array.from({ length: 50 }, (_, i) => producto(100 + i));
    productosAPI.listarTienda.mockResolvedValue({ data: { productos: pagina, total: 120 } });
    const user = userEvent.setup();

    await act(async () => {
      renderWithRouter(<Tienda />, { initialEntries: ['/tienda'] });
    });
    await waitFor(() => expect(screen.getByText('Producto 100')).toBeInTheDocument());
    await act(async () => {
      await user.click(screen.getByRole('button', { name: /Siguiente/ }));
    });
    await waitFor(() => expect(productosAPI.listarTienda).toHaveBeenCalledWith(expect.objectContaining({ page: 2 })));

    await act(async () => {
      await user.type(screen.getByPlaceholderText('Buscar productos...'), 'tapo');
    });
    await waitFor(() => expect(productosAPI.listarTienda).toHaveBeenCalledWith(expect.objectContaining({ search: 'tapo', page: 1 })), { timeout: 2000 });

    const searches = productosAPI.listarTienda.mock.calls.map(([p]) => p.search).filter(Boolean);
    expect(new Set(searches)).toEqual(new Set(['tapo']));
  });
});

describe('Tienda pagination', () => {
  it('labels the range of the page being shown', async () => {
    const pagina = Array.from({ length: 50 }, (_, i) => producto(100 + i));
    productosAPI.listarTienda.mockResolvedValue({ data: { productos: pagina, total: 120 } });
    const user = userEvent.setup();

    await act(async () => {
      renderWithRouter(<Tienda />, { initialEntries: ['/tienda'] });
    });
    await waitFor(() => expect(screen.getByText(/Página 1 \(1 - 50 de 120\)/)).toBeInTheDocument());

    await act(async () => {
      await user.click(screen.getByRole('button', { name: /Siguiente/ }));
    });
    await waitFor(() => expect(screen.getByText(/Página 2 \(51 - 100 de 120\)/)).toBeInTheDocument());
  });

  it('the last page shows its own end, not the page size', async () => {
    const pagina = Array.from({ length: 50 }, (_, i) => producto(100 + i));
    productosAPI.listarTienda.mockImplementation((params) => Promise.resolve({
      data: { productos: params.page === 3 ? pagina.slice(0, 20) : pagina, total: 120 },
    }));
    const user = userEvent.setup();

    await act(async () => {
      renderWithRouter(<Tienda />, { initialEntries: ['/tienda'] });
    });
    await waitFor(() => expect(screen.getByText('Producto 100')).toBeInTheDocument());
    for (const n of [2, 3]) {
      await act(async () => {
        await user.click(screen.getByRole('button', { name: /Siguiente/ }));
      });
      await waitFor(() => expect(screen.getByText(new RegExp(`Página ${n} `))).toBeInTheDocument());
    }
    expect(screen.getByText(/Página 3 \(101 - 120 de 120\)/)).toBeInTheDocument();
  });
});

describe('Tienda subcategory filter', () => {
  it('picking a subcategory goes back to page 1, like brands do', async () => {
    const pagina = Array.from({ length: 50 }, (_, i) => producto(100 + i));
    productosAPI.listarTienda.mockResolvedValue({ data: { productos: pagina, total: 120 } });
    productosAPI.subcategorias.mockResolvedValue({
      data: { categorias: [{ nombre: 'CAMARAS', subcategorias: [{ id: 7, nombre: 'CAMARAS IP', grupo_id: 1 }] }] },
    });
    const user = userEvent.setup();

    await act(async () => {
      renderWithRouter(<Tienda />, { initialEntries: ['/tienda'] });
    });
    await waitFor(() => expect(screen.getByText('Producto 100')).toBeInTheDocument());
    await act(async () => {
      await user.click(screen.getByRole('button', { name: /Siguiente/ }));
    });
    await waitFor(() => expect(productosAPI.listarTienda).toHaveBeenCalledWith(expect.objectContaining({ page: 2 })));

    await act(async () => {
      await user.click(screen.getByRole('button', { name: /Subcategorías/ }));
    });
    await act(async () => {
      await user.click(screen.getByRole('checkbox', { name: /CAMARAS IP/ }));
    });

    await waitFor(() => expect(productosAPI.listarTienda).toHaveBeenLastCalledWith(expect.objectContaining({ subcategorias: '7', page: 1 })));
  });
});
