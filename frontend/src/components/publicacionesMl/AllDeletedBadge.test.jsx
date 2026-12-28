/** "Publicaciones borradas" on the screens that share the "Sin MLA" rule (owner, 2026-12-28): Productos, Tienda (both
 * tables and the phone cards) and Items sin MLA mark the row the server says (`all_deleted`), and no other. */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import { renderWithRouter } from '../../test/renderWithRouter';
import Productos from '../../pages/Productos';
import ItemsSinMLA from '../../pages/ItemsSinMLA';
import { DescripcionCell } from '../tienda/TiendaCells';
import TiendaTarjetas from '../tienda/TiendaTarjetas';
import api, { productosAPI } from '../../services/api';

vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: () => true, tieneAlgunPermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

const MARK = 'Publicaciones borradas';
const row = (item_id, all_deleted) => ({
  item_id, codigo: `SKU${item_id}`, descripcion: `Producto ${item_id}`, marca: 'MARCA', stock: 5, costo: 10,
  moneda_costo: 'USD', precio_lista_ml: 100, markup: 5, all_deleted, listas_sin_mla: ['Clásica'], listas_con_mla: [],
});
const ROWS = [row(1, true), row(2, false)];

const onlyTheFirstIsMarked = async () => {
  await waitFor(() => expect(screen.getByText('Producto 2')).toBeInTheDocument());
  expect(within(screen.getByText('Producto 1').closest('tr')).getByText(MARK)).toBeInTheDocument();
  expect(screen.getAllByText(MARK)).toHaveLength(1);
};

describe('"Publicaciones borradas"', () => {
  it('Productos', async () => {
    productosAPI.listar.mockResolvedValue({ data: { productos: ROWS, total: 2 } });
    productosAPI.statsDinamicos.mockResolvedValue({ data: {} });
    productosAPI.marcas.mockResolvedValue({ data: { marcas: [] } });
    productosAPI.subcategorias.mockResolvedValue({ data: { categorias: [] } });
    api.get.mockImplementation((url) => Promise.resolve({ data: /auditoria|pms|offsets/.test(url) ? [] : {} }));
    await renderWithRouter(<Productos />, { initialEntries: ['/productos'] });
    await onlyTheFirstIsMarked();
  });

  it('Items sin MLA', async () => {
    api.get.mockImplementation((url) => Promise.resolve({ data: url === '/items-sin-mla/items-sin-mla' ? ROWS : [] }));
    await renderWithRouter(<ItemsSinMLA />);
    await onlyTheFirstIsMarked();
  });

  it.each([[true], [false]])('Tienda, the name cell (thin rows: %s)', (densa) => {
    render(ROWS.map((p) => <p key={p.item_id}><DescripcionCell p={p} ctx={{ densa }} /></p>));
    expect(screen.getAllByText(MARK)).toHaveLength(1);
    expect(screen.getByText(MARK).closest('p')).toHaveTextContent('Producto 1');
  });

  it('Tienda, the phone cards', () => {
    const ctx = { productos: [], productosSeleccionados: new Set(), navegacion: null, densa: false };
    render(<TiendaTarjetas productos={ROWS} ctx={ctx} visibles={new Set()} onAbrirFila={vi.fn()} />);
    expect(screen.getAllByText(MARK)).toHaveLength(1);
    expect(screen.getByText(MARK).closest('button')).toHaveTextContent('Producto 1');
  });
});
