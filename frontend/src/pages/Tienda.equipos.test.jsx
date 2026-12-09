import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, waitFor, act, within, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderWithRouter } from '../test/renderWithRouter';
import Tienda from './Tienda';
import api, { productosAPI } from '../services/api';

// Live color sync is not exercised here; stub the subscription so the page renders without an SSEProvider.
vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));

const tienda = (item_id, descripcion) => ({
  item_id, codigo: `C${item_id}`, descripcion, marca: 'LENOVO', stock: 1, moneda_costo: 'USD', costo: 10,
});
const miembro = (item_id, descripcion, specs, coincide = true) => ({
  item_id, codigo: `C${item_id}`, descripcion, marca: 'LENOVO', stock: 1, specs, coincide,
});

const CATALOGO = {
  total: 2,
  page: 1,
  page_size: 20,
  columnas: [
    { nombre: 'cpu_marca', grupo: 'Procesador', etiqueta: 'Marca', tipo: 'categorico', unidad: null },
    { nombre: 'ram_gb', grupo: 'Memoria', etiqueta: 'Capacidad', tipo: 'numerico', unidad: 'GB' },
  ],
  grupos: [
    {
      base: miembro(10, 'NB LENOVO V15 8GB', { cpu_marca: 'Intel', ram_gb: 8 }),
      variantes: [miembro(11, 'NB LENOVO V15 16GB', { cpu_marca: 'Intel', ram_gb: 16 })],
    },
    { base: miembro(20, 'NB ASUS R5', { cpu_marca: 'AMD', ram_gb: 8 }), variantes: [] },
  ],
  facetas: [
    {
      campo: 'cpu_marca', grupo: 'Procesador', etiqueta: 'Marca',
      opciones: [{ valor: 'AMD', cantidad: 1, seleccionado: false }, { valor: 'Intel', cantidad: 2, seleccionado: false }],
    },
  ],
};
const TIENDA = [tienda(10, 'NB LENOVO V15 8GB'), tienda(11, 'NB LENOVO V15 16GB'), tienda(20, 'NB ASUS R5')];

const vista = (nombre) => within(screen.getByRole('group', { name: 'Catálogo' })).getByRole('button', { name: nombre });
const catalogoCalls = () => api.get.mock.calls.filter(([url]) => url === '/catalogo-equipos');

beforeEach(() => {
  localStorage.setItem('tienda.vistaNueva', '1');
  localStorage.removeItem('tienda.vistaEquipos');
  productosAPI.listarTienda.mockReset();
  productosAPI.listarTienda.mockImplementation((params) => Promise.resolve({
    data: params.item_ids
      ? { productos: TIENDA.filter((p) => params.item_ids.split(',').includes(String(p.item_id))), total: 3 }
      : { productos: [tienda(1, 'CAMARA TAPO')], total: 1 },
  }));
  productosAPI.statsDinamicos.mockResolvedValue({ data: {} });
  api.get.mockImplementation((url) => {
    if (url === '/catalogo-equipos') return Promise.resolve({ data: CATALOGO });
    if (url === '/tipo-cambio/actual') return Promise.resolve({ data: { compra: 1000, venta: 1000 } });
    if (url.startsWith('/auditoria') || url.startsWith('/usuarios/pms')) return Promise.resolve({ data: [] });
    return Promise.resolve({ data: {} });
  });
});

async function abrirNotebooks() {
  await act(async () => {
    renderWithRouter(<Tienda />, { initialEntries: ['/tienda'] });
  });
  await screen.findByRole('group', { name: 'Catálogo' });
  await userEvent.click(vista('Notebooks'));
  await waitFor(() => expect(screen.getByText('NB LENOVO V15 8GB')).toBeInTheDocument());
}

describe('Tienda Notebooks / PCs views', () => {
  it('no "Buscar en la tabla": its rows are the catalog\'s groups, not the listing the find counts in', async () => {
    await abrirNotebooks();
    expect(screen.queryByRole('button', { name: /buscar en la tabla/i })).not.toBeInTheDocument();

    await userEvent.click(vista('Todos'));
    expect(await screen.findByRole('button', { name: /buscar en la tabla/i })).toBeInTheDocument();
  });

  it('in navigation mode the panel follows the visible rows, skipping a closed base\'s variants', async () => {
    await abrirNotebooks();
    const tecla = (key) => act(async () => { fireEvent.keyDown(window, { key }); });
    const panel = () => screen.queryByRole('complementary', { name: 'Detalle del producto' });
    await tecla('Enter');
    await tecla('p');
    expect(within(panel()).getByRole('heading', { name: 'NB LENOVO V15 8GB' })).toBeInTheDocument();

    await tecla('ArrowDown');
    expect(within(panel()).getByRole('heading', { name: 'NB ASUS R5' })).toBeInTheDocument();
  });

  it('Seleccionar todos selects the visible rows, not the variants of a closed base', async () => {
    await abrirNotebooks();
    const todos = screen.getByRole('checkbox', { name: 'Seleccionar todos' });
    await userEvent.click(todos);
    expect(todos).toBeChecked();
    expect(screen.getByRole('checkbox', { name: 'Seleccionar C10' })).toBeChecked();
    expect(screen.getByRole('checkbox', { name: 'Seleccionar C20' })).toBeChecked();

    await userEvent.click(screen.getByRole('button', { name: 'Ver 1 variante' }));
    expect(screen.getByRole('checkbox', { name: 'Seleccionar C11' })).not.toBeChecked();
  });

  it('says so when the catalog cannot be loaded', async () => {
    api.get.mockImplementation((url) => (url === '/catalogo-equipos'
      ? Promise.reject(new Error('500'))
      : Promise.resolve({ data: url.startsWith('/auditoria') || url.startsWith('/usuarios/pms') ? [] : {} })));
    await act(async () => {
      renderWithRouter(<Tienda />, { initialEntries: ['/tienda'] });
    });
    await screen.findByRole('group', { name: 'Catálogo' });
    await userEvent.click(vista('Notebooks'));
    expect(await screen.findByText('Error cargando el catálogo')).toBeInTheDocument();
  });

  it('lists the item bases of the catalog with Tienda rows for exactly their products', async () => {
    await abrirNotebooks();

    expect(catalogoCalls().at(-1)[1].params).toMatchObject({ tipo: 'notebook', page: 1 });
    const pedido = productosAPI.listarTienda.mock.calls.at(-1)[0];
    expect(pedido.item_ids.split(',').sort()).toEqual(['10', '11', '20']);
    expect(screen.getByText('NB ASUS R5')).toBeInTheDocument();
    expect(screen.queryByText('CAMARA TAPO')).not.toBeInTheDocument();
    expect(screen.queryByText('NB LENOVO V15 16GB')).not.toBeInTheDocument(); // in the closed spoiler
    expect(screen.getAllByRole('columnheader', { name: 'Capacidad' })).toHaveLength(1);
  });

  it('opens a base to show its variants with the differing spec marked', async () => {
    await abrirNotebooks();

    await userEvent.click(screen.getByRole('button', { name: 'Ver 1 variante' }));

    expect(screen.getByText('NB LENOVO V15 16GB')).toBeInTheDocument();
    expect(screen.getByText('16 GB')).toHaveAttribute('data-diff', 'distinto');
  });

  it('a component filter asks the catalog again with that value', async () => {
    await abrirNotebooks();

    await userEvent.click(screen.getByRole('button', { name: /Procesador/ }));
    await userEvent.click(screen.getByRole('checkbox', { name: 'Intel (2)' }));

    await waitFor(() => expect(catalogoCalls().at(-1)[1].params.filtro).toEqual(['cpu_marca:Intel']));
  });

  it('PCs asks for the PC catalog and Todos goes back to the full list', async () => {
    await abrirNotebooks();

    await userEvent.click(vista('PCs'));
    await waitFor(() => expect(catalogoCalls().at(-1)[1].params.tipo).toBe('pc'));

    await userEvent.click(vista('Todos'));
    await waitFor(() => expect(screen.getByText('CAMARA TAPO')).toBeInTheDocument());
  });
});
