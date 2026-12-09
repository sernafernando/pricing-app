/**
 * Métricas ML column order (owner L75: "a métricas falta agregarle el mover columnas que tiene publicaciones ml"):
 * the picker drags columns like Publicaciones ML's -- a header group moves as a block, a column only inside its
 * group -- and the order is saved with the shown columns and widths (`/ml-publications/layouts/metricas`), so a
 * preset keeps it. A layout or preset saved before (no order, or the default one) keeps the default order.
 */
import { describe, it, expect, vi, beforeEach, afterAll } from 'vitest';
import { act, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderWithRouter } from '../test/renderWithRouter';
import MetricasML from './MetricasML';
import api, { productosAPI } from '../services/api';
import { BOARD_RESPONSE } from '../test/visual/metricasMlFixtures';
import { seedTiendasOficiales, resetTiendasOficiales } from '../test/tiendasOficialesFixtures';

vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

// Each DndContext's drop handler, by its id: jsdom lays nothing out, so a drag is its `onDragEnd`.
const dragEnd = vi.hoisted(() => ({}));
vi.mock('@dnd-kit/core', async (importOriginal) => {
  const actual = await importOriginal();
  return {
    ...actual,
    DndContext: ({ id, onDragEnd, children }) => {
      dragEnd[id] = onDragEnd;
      return children;
    },
  };
});

const LAYOUT_URL = '/ml-publications/layouts/metricas';
const PRESETS_URL = '/ml-publications/presets';

let savedLayout;
let presets;

beforeEach(() => {
  Object.keys(dragEnd).forEach((key) => delete dragEnd[key]);
  seedTiendasOficiales();
  savedLayout = { columns: null, preset_activo_id: null };
  presets = [];
  api.get.mockReset();
  api.put.mockReset();
  api.get.mockImplementation((url, config) => {
    if (url === '/ml-metricas/board') return Promise.resolve({ data: BOARD_RESPONSE });
    if (url === LAYOUT_URL) return Promise.resolve({ data: savedLayout });
    if (url === PRESETS_URL) return Promise.resolve({ data: config?.params?.vista === 'metricas' ? presets : [] });
    return Promise.resolve({ data: {} });
  });
  api.put.mockImplementation((url, body) => {
    if (url === LAYOUT_URL) savedLayout = body;
    return Promise.resolve({ data: body });
  });
  productosAPI.marcas.mockResolvedValue({ data: { marcas: [] } });
  productosAPI.subcategorias.mockResolvedValue({ data: { categorias: [] } });
});

afterAll(resetTiendasOficiales);

const layoutPuts = () => api.put.mock.calls.filter(([url]) => url === LAYOUT_URL);
const lastOrder = () => layoutPuts().at(-1)?.[1].columns?.order;
// The leaf columns of the first board row, left to right, and the header groups over them.
const firstRow = () => document.querySelector('tbody tr td[data-col-id]')?.closest('tr');
const leaves = () => [...(firstRow()?.querySelectorAll('td[data-col-id]') ?? [])].map((td) => td.dataset.colId);
const groups = () => [...document.querySelectorAll('thead tr:first-child th')].map((th) => th.textContent);
const before = (a, b) => leaves().indexOf(a) < leaves().indexOf(b);
const openPicker = () => userEvent.click(screen.getByRole('button', { name: /Columnas/ }));

async function page() {
  await renderWithRouter(<MetricasML />);
  await screen.findByRole('columnheader', { name: 'Ageing' });
  await waitFor(() => expect(firstRow()).toBeTruthy());
}

describe('MetricasML column order (L75)', () => {
  it('the picker has the drag handles of Publicaciones ML: groups and their columns, never the product column', async () => {
    await page();
    await openPicker();

    expect(screen.getByRole('button', { name: 'Mover grupo Rotación' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Mover grupo Ventas (unidades)' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Mover Stock' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Mover Detalle/ })).toBeNull();
    expect(screen.getByRole('button', { name: 'Restablecer' })).toBeInTheDocument();
  });

  it('a group dropped before another moves as a block, its header with it, and the order is saved', async () => {
    await page();
    expect(before('units', 'last_sale')).toBe(true);
    await openPicker();

    act(() => dragEnd['column-blocks']({ active: { id: 'group:Rotación' }, over: { id: 'group:Ventas (unidades)' } }));

    await waitFor(() => expect(before('stock', 'units')).toBe(true));
    expect(leaves().slice(0, 4)).toEqual(['producto', 'last_sale', 'ageing', 'stock']);
    expect(groups().slice(0, 3)).toEqual(['Producto', 'Rotación', 'Ventas (unidades)']);
    // The saved order also keeps the group's hidden columns (Cobertura, Veces) in their place.
    await waitFor(() => expect(lastOrder()?.slice(0, 7)).toEqual(['producto', 'last_sale', 'ageing', 'stock', 'cobertura', 'rotacion', 'units']), {
      timeout: 2000,
    });
  });

  it('a column moves only inside its group', async () => {
    await page();
    await openPicker();

    act(() => dragEnd['column-group-Rotación']({ active: { id: 'stock' }, over: { id: 'last_sale' } }));
    await waitFor(() => expect(before('stock', 'last_sale')).toBe(true));

    act(() => dragEnd['column-group-Rotación']({ active: { id: 'stock' }, over: { id: 'units' } }));
    expect(before('units', 'stock')).toBe(true);
    expect(groups().filter((name) => name === 'Rotación')).toHaveLength(1);
  });

  it('a saved order is shown; a layout saved before the order existed keeps the default one', async () => {
    savedLayout = { columns: { visibility: {}, order: ['producto', 'stock', 'ageing', 'last_sale', 'units'] }, preset_activo_id: null };
    const { unmount } = await renderWithRouter(<MetricasML />);
    await screen.findByRole('columnheader', { name: 'Ageing' });
    await waitFor(() => expect(firstRow()).toBeTruthy());
    // A saved group ranks by its first column there and keeps its columns together.
    expect(leaves().slice(0, 4)).toEqual(['producto', 'stock', 'ageing', 'last_sale']);
    unmount();

    savedLayout = { columns: { visibility: { ageing: false }, order: [], widths: { stock: 150 } }, preset_activo_id: null };
    await renderWithRouter(<MetricasML />);
    await screen.findByRole('columnheader', { name: 'Stock' });
    await waitFor(() => expect(firstRow()).toBeTruthy());
    expect(before('units', 'last_sale')).toBe(true);
    expect(leaves()).not.toContain('ageing');
  });

  it('a preset keeps the order, and Restablecer gives back the default one', async () => {
    presets = [
      {
        id: 7,
        vista: 'metricas',
        nombre: 'Rotación primero',
        compartido: false,
        editable: true,
        payload: { columns: { visibility: {}, order: ['producto', 'last_sale', 'ageing', 'stock', 'units'] }, params: {} },
        updated_at: '2026-11-30T12:00:00Z',
      },
    ];
    await page();

    await userEvent.click(screen.getByRole('button', { name: /^Preset:/ }));
    await userEvent.click(screen.getByRole('button', { name: 'Aplicar Rotación primero' }));
    await waitFor(() => expect(leaves().slice(0, 2)).toEqual(['producto', 'last_sale']));

    await openPicker();
    await userEvent.click(screen.getByRole('button', { name: 'Restablecer' }));
    await waitFor(() => expect(before('units', 'last_sale')).toBe(true));
    await waitFor(() => expect(layoutPuts().at(-1)?.[1]).toEqual({ columns: null, preset_activo_id: null }));
  });
});
