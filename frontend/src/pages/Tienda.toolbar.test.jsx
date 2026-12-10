/**
 * Tienda's toolbar in the new view (tienda-a-pubml S10): a compact KPI strip and ONE toolbar with search, filters,
 * bulk actions and the table's own tools (preset / Columnas / Filas finas). Every control keeps the handler,
 * permission and modal it has today; the old view keeps today's cards and filter bar.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { screen, waitFor, act, within, fireEvent, render } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import Tienda from './Tienda';
import api, { productosAPI } from '../services/api';

vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));

const permisos = vi.hoisted(() => ({ denegados: new Set() }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({
    permisos: [],
    rol: null,
    cargandoPermisos: false,
    tienePermiso: (codigo) => !permisos.denegados.has(codigo),
  }),
  PermisosProvider: ({ children }) => children,
}));

const PRODUCTO = {
  item_id: 1,
  codigo: 'SKU-TOOLBAR',
  descripcion: 'Producto toolbar',
  marca: 'BRAND_X',
  stock: 5,
  moneda_costo: 'USD',
  costo: 10,
  precio_lista_ml: 90000,
  markup: 10,
  participa_web_transferencia: true,
  porcentaje_markup_web: 6,
  precio_web_transferencia: 16000,
  markup_web_real: 21.5,
};

const STATS = {
  total_productos: 120,
  con_stock: 80,
  con_precio: 70,
  con_stock_sin_precio: 4,
  nuevos_ultimos_7_dias: 9,
  nuevos_sin_precio: 2,
  sin_mla_no_banlist: 11,
  sin_mla_con_stock: 5,
  sin_mla_sin_stock: 6,
  sin_mla_nuevos: 1,
  mejor_oferta_sin_rebate: 3,
  markup_negativo_clasica: 7,
  markup_negativo_rebate: 8,
  markup_negativo_oferta: 12,
  markup_negativo_web: 13,
};

let location;
function LocationSpy() {
  location = useLocation();
  return null;
}

beforeEach(() => {
  localStorage.clear();
  permisos.denegados = new Set();
  productosAPI.listarTienda.mockReset();
  productosAPI.listarTienda.mockResolvedValue({ data: { productos: [PRODUCTO], total: 1 } });
  productosAPI.statsDinamicos.mockResolvedValue({ data: STATS });
  productosAPI.marcas.mockResolvedValue({ data: { marcas: [] } });
  productosAPI.subcategorias.mockResolvedValue({ data: { categorias: [] } });
  api.get.mockImplementation((url) => {
    if (url === '/tipo-cambio/actual') return Promise.resolve({ data: { compra: 1000, venta: 1000 } });
    if (url.startsWith('/auditoria') || url.startsWith('/usuarios/pms')) return Promise.resolve({ data: [] });
    return Promise.resolve({ data: {} });
  });
  api.post.mockReset();
  api.post.mockResolvedValue({ data: { procesados: 1 } });
  api.delete.mockReset();
  api.delete.mockResolvedValue({ data: { message: 'ok' } });
  vi.stubGlobal('confirm', vi.fn(() => true));
});

afterEach(() => vi.unstubAllGlobals());

async function renderTienda({ vistaNueva = true, url = '/' } = {}) {
  if (vistaNueva) localStorage.setItem('tienda.vistaNueva', '1');
  await act(async () => {
    render(
      <MemoryRouter initialEntries={[url]}>
        <LocationSpy />
        <Tienda />
      </MemoryRouter>,
    );
  });
  await waitFor(() => expect(screen.getAllByText(PRODUCTO.descripcion).length).toBeGreaterThan(0));
}

const toolbar = () => screen.getByRole('region', { name: 'Filtros y acciones' });
const kpis = () => screen.getByRole('region', { name: 'Indicadores de Tienda' });
const click = (el) => act(async () => { fireEvent.click(el); });
const ultimoListado = () => productosAPI.listarTienda.mock.calls.at(-1)[0];

describe('Tienda toolbar in the new view', () => {
  it('holds search, filters, bulk actions and the table tools on one toolbar', async () => {
    await renderTienda();
    const bar = within(toolbar());

    expect(bar.getByPlaceholderText('Buscar productos...')).toBeInTheDocument();
    expect(bar.getByTitle('Filtrar por stock')).toBeInTheDocument();
    expect(bar.getByTitle('Filtrar por precio')).toBeInTheDocument();
    for (const nombre of ['Marcas', 'Subcategorías', 'PM', 'Auditoría', 'Avanzados', 'Limpiar', /Gremio ARS/,
      /Auto-recalcular/, /Exportar/, 'Calcular Web Transf.', 'Resetear Precios Gremio', /^Preset:/, /Columnas/,
      /Filas finas/, 'Atajos de teclado']) {
      expect(bar.getByRole('button', { name: nombre })).toBeInTheDocument();
    }
    // No Normal/Cuotas toggle: the column picker chooses the instalments.
    expect(bar.queryByRole('button', { name: /^(Normal|📊 Cuotas)$/ })).not.toBeInTheDocument();
    // The old big cards are gone; the switch and Mostrar stay.
    expect(document.querySelector('.stats-grid')).toBeNull();
    expect(screen.getByRole('switch', { name: 'Probar vista nueva' })).toBeInTheDocument();
    expect(screen.getByText(/Mostrando 1 de 1 productos/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Setup Markups/ })).toBeInTheDocument();
  });

  it('shows the same KPI numbers, and a click applies the card\'s filter', async () => {
    await renderTienda();
    const strip = within(kpis());
    await waitFor(() => expect(strip.getByRole('button', { name: 'Total productos: 120' })).toBeInTheDocument());
    for (const nombre of ['Con Stock: 80', 'Con Precio: 70', 'Stock sin $: 4', 'Sin Precio: 2', 'Sin Stock: 6',
      'Oferta sin Rebate: 3', 'Clásica: 7', 'Rebate: 8', 'Oferta: 12', 'Web: 13']) {
      expect(strip.getByRole('button', { name: nombre })).toBeInTheDocument();
    }

    await click(strip.getByRole('button', { name: 'Stock sin $: 4' }));
    await waitFor(() => expect(ultimoListado()).toMatchObject({ con_stock: true, con_precio: false }));
    expect(location.search).toContain('stock=con_stock');

    await click(strip.getByRole('button', { name: 'Total productos: 120' }));
    await waitFor(() => expect(ultimoListado()).not.toHaveProperty('con_stock'));
  });

  it('a filter dropdown sets its URL param', async () => {
    await renderTienda();
    await act(async () => {
      fireEvent.change(within(toolbar()).getByTitle('Filtrar por precio'), { target: { value: 'sin_precio' } });
    });
    await waitFor(() => expect(location.search).toContain('precio=sin_precio'));
  });

  it('every bulk action keeps its handler and modal', async () => {
    await renderTienda();
    const bar = within(toolbar());

    await click(bar.getByRole('button', { name: /Exportar/ }));
    expect(await screen.findByRole('heading', { name: 'Exportar Precios' })).toBeInTheDocument();
    await click(screen.getByRole('heading', { name: 'Exportar Precios' }).parentElement.querySelector('button'));

    await click(bar.getByRole('button', { name: 'Calcular Web Transf.' }));
    expect(await screen.findByRole('heading', { name: /Calcular Precios Web Transferencia/ })).toBeInTheDocument();
    await click(screen.getByRole('button', { name: '×' }));

    await click(bar.getByRole('button', { name: 'Resetear Precios Gremio' }));
    await waitFor(() => expect(api.delete).toHaveBeenCalledWith('/productos/precio-gremio-override/todos'));

    await click(bar.getByRole('button', { name: /Gremio ARS/ }));
    expect(bar.getByRole('button', { name: /Gremio USD/ })).toBeInTheDocument();

    // Sugerido has its own currency toggle (D3e), independent of Gremio's.
    await click(bar.getByRole('button', { name: /Sugerido ARS/ }));
    expect(bar.getByRole('button', { name: /Sugerido USD/ })).toBeInTheDocument();
    expect(bar.getByRole('button', { name: /Gremio USD/ })).toBeInTheDocument();

    const autoAntes = bar.getByRole('button', { name: /Auto-recalcular/ }).textContent.includes('✓');
    await click(bar.getByRole('button', { name: /Auto-recalcular/ }));
    expect(bar.getByRole('button', { name: /Auto-recalcular/ }).textContent.includes('✓')).toBe(!autoAntes);

    await click(bar.getByRole('button', { name: 'Atajos de teclado' }));
    expect(screen.getByText('Mostrar/ocultar esta ayuda')).toBeInTheDocument();
  });

  it('hides the permission-gated actions without their permission', async () => {
    permisos.denegados = new Set(['productos.calcular_web_masivo', 'tienda.editar_precio_gremio_manual',
      'productos.gestionar_markups_tienda']);
    await renderTienda();
    const bar = within(toolbar());

    expect(bar.queryByRole('button', { name: 'Calcular Web Transf.' })).not.toBeInTheDocument();
    expect(bar.queryByRole('button', { name: 'Resetear Precios Gremio' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Setup Markups/ })).not.toBeInTheDocument();
    expect(bar.getByRole('button', { name: /Exportar/ })).toBeInTheDocument();
  });
});

describe('Tienda toolbar in the old view', () => {
  it('keeps today\'s cards, filter bar and table tools', async () => {
    await renderTienda({ vistaNueva: false });

    expect(screen.queryByRole('region', { name: 'Filtros y acciones' })).not.toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Indicadores de Tienda' })).not.toBeInTheDocument();
    expect(document.querySelectorAll('.stats-grid .stat-card-tesla').length).toBe(6);
    const filtros = document.querySelector('.filters-unified');
    expect(within(filtros).getByRole('button', { name: 'Normal' })).toBeInTheDocument();
    expect(within(filtros).getByRole('button', { name: 'Resetear Precios Gremio' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Preset:/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Atajos de teclado' })).not.toBeInTheDocument();
    // Its card click still applies the filter.
    await waitFor(() => expect(screen.getByText('Stock sin $:')).toBeInTheDocument());
    await click(screen.getByText('Stock sin $:'));
    await waitFor(() => expect(ultimoListado()).toMatchObject({ con_stock: true, con_precio: false }));
  });
});
