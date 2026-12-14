/**
 * metricas-rotacion L1 (owner): "fijate si podemos agregar las columnas de rotación que hicimos para la vista de
 * auditoría de stock y ponerselas a métricas ml". The Auditoría's Cobertura and Veces on the board: hidden until the
 * column picker shows them, then read for the rows' products from the Auditoría's own figures.
 */
import { describe, it, expect, beforeEach, afterAll, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderWithRouter } from '../test/renderWithRouter';
import MetricasML from './MetricasML';
import api, { productosAPI } from '../services/api';
import { BOARD_RESPONSE, GROUP_BOARD_RESPONSE } from '../test/visual/metricasMlFixtures';
import { seedTiendasOficiales, resetTiendasOficiales } from '../test/tiendasOficialesFixtures';

// Every permission, unless a test takes one away.
const permisos = { sin: new Set() };
// Without the stock audit: its panels have their own tests (MetricasML.auditoria.test.jsx).
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: (p) => p !== 'ml_publicaciones.ver_auditoria_stock' && !permisos.sin.has(p), cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

const ROTACION_URL = '/ml-publications/view/rotacion';
const EPSON = 'Impresora Multifunción Epson EcoTank L3250 Color Negro';
const LENOVO = 'Notebook Lenovo V15 G4 AMN Ryzen 5 8GB 256GB SSD';

const FIGURES = {
  4101: {
    item_id: 4101,
    dias_cobertura: 30.4,
    cobertura_infinita: false,
    rotacion: 1.25,
    stock_promedio: 16,
    stock_promedio_dias: 22,
    stock_actual: 16,
    vendidas_30d: 16,
  },
  4102: {
    item_id: 4102,
    dias_cobertura: null,
    cobertura_infinita: true,
    rotacion: 0,
    stock_promedio: 4,
    stock_promedio_dias: 0,
    stock_actual: 4,
    vendidas_30d: 0,
  },
};

let rotacion;

beforeEach(() => {
  permisos.sin = new Set();
  seedTiendasOficiales();
  rotacion = (ids) => Promise.resolve({ data: { rows: ids.map((id) => FIGURES[id]).filter(Boolean) } });
  api.get.mockReset();
  api.get.mockImplementation((url, config) => {
    if (url === '/ml-metricas/board') return Promise.resolve({ data: BOARD_RESPONSE });
    if (url === ROTACION_URL) return rotacion(config.params.item_ids.split(',').map(Number));
    if (url === '/usuarios/pms') return Promise.resolve({ data: [] });
    return Promise.resolve({ data: {} });
  });
  productosAPI.marcas.mockResolvedValue({ data: { marcas: [] } });
  productosAPI.subcategorias.mockResolvedValue({ data: { categorias: [] } });
});

afterAll(resetTiendasOficiales);

const rotacionCalls = () => api.get.mock.calls.filter(([url]) => url === ROTACION_URL);
const cell = (title, col) => screen.getByText(title).closest('tr').querySelector(`td[data-col-id="${col}"]`);

async function showColumn(name) {
  if (!screen.queryByRole('checkbox', { name })) await userEvent.click(screen.getByRole('button', { name: /Columnas/ }));
  await userEvent.click(screen.getByRole('checkbox', { name }));
}

describe('MetricasML: the Auditoría de stock rotation columns', () => {
  it('are hidden by default and nothing is asked for them', async () => {
    await renderWithRouter(<MetricasML />);
    await screen.findByText(EPSON);
    expect(screen.queryByRole('columnheader', { name: /^Cobertura/ })).toBeNull();
    expect(screen.queryByRole('columnheader', { name: /^Veces/ })).toBeNull();
    expect(rotacionCalls()).toHaveLength(0);
  });

  it('once shown, ask the figures of the rows products and show them as the Auditoría does', async () => {
    await renderWithRouter(<MetricasML />);
    await screen.findByText(EPSON);
    await showColumn('Cobertura 30D a hoy');
    await showColumn('Veces 30D a hoy');

    await waitFor(() => expect(cell(EPSON, 'cobertura')).toHaveTextContent('30 d'));
    const ids = rotacionCalls()[0][1].params.item_ids.split(',').map(Number);
    expect(ids).toEqual(expect.arrayContaining([4101, 4102]));
    expect(new Set(ids).size).toBe(ids.length);
    expect(cell(EPSON, 'rotacion')).toHaveTextContent('1,25×/30d');
    // stock and no sale: ∞; no stock photo yet: the stock now stands in, marked approximate
    expect(cell(LENOVO, 'cobertura')).toHaveTextContent('∞');
    expect(cell(LENOVO, 'rotacion')).toHaveTextContent('≈');
    // The cell's tooltip names the window too: the last 30 days up to today, not the board's period.
    expect(cell(EPSON, 'cobertura').firstChild).toHaveAttribute('title', expect.stringMatching(/sin filtros.*30 días hasta hoy/));
    expect(cell(EPSON, 'rotacion').firstChild).toHaveAttribute('title', expect.stringMatching(/30 días hasta hoy/));
  });

  it('a product without figures, or a failed read, shows a dash and never breaks the board', async () => {
    rotacion = () => Promise.reject(new Error('Network Error'));
    await renderWithRouter(<MetricasML />);
    await screen.findByText(EPSON);
    await showColumn('Cobertura 30D a hoy');

    await waitFor(() => expect(rotacionCalls().length).toBeGreaterThan(0));
    expect(cell(EPSON, 'cobertura')).toHaveTextContent('—');
    expect(screen.getByText(LENOVO)).toBeInTheDocument();
  });

  it('a group row (Agrupado) has no product: a dash, and only products are asked', async () => {
    api.get.mockImplementation((url, config) => {
      if (url === '/ml-metricas/board') {
        return Promise.resolve({ data: config?.params?.group_by === 'group' ? GROUP_BOARD_RESPONSE : BOARD_RESPONSE });
      }
      if (url === ROTACION_URL) return rotacion(config.params.item_ids.split(',').map(Number));
      return Promise.resolve({ data: {} });
    });
    await renderWithRouter(<MetricasML />);
    await screen.findByText(EPSON);
    await userEvent.click(within(screen.getByRole('group', { name: 'Agrupar por' })).getByRole('button', { name: 'Agrupado' }));
    await screen.findByText('Epson');
    const before = rotacionCalls().length;
    await showColumn('Cobertura 30D a hoy');

    expect(cell('Epson', 'cobertura')).toHaveTextContent('—');
    expect(rotacionCalls()).toHaveLength(before);
  });

  it('are not offered without ml_metricas.ver (the ML board also opens with the old dashboard permission)', async () => {
    permisos.sin = new Set(['ml_metricas.ver']);
    await renderWithRouter(<MetricasML />);
    await screen.findByText(EPSON);
    await userEvent.click(screen.getByRole('button', { name: /Columnas/ }));
    expect(screen.getByRole('checkbox', { name: 'Stock' })).toBeInTheDocument();
    expect(screen.queryByRole('checkbox', { name: 'Cobertura 30D a hoy' })).toBeNull();
    expect(screen.queryByRole('checkbox', { name: 'Veces 30D a hoy' })).toBeNull();
  });
});
