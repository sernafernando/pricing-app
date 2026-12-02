/**
 * Two fixes on Tienda's old view (the new view shares the cell and the modals, so it is pinned too):
 * - the Web Transf. editor only opens with `tienda.editar_precio_web_transf` (as the W shortcut already did);
 * - "Calcular Web Transf." and "Exportar" get the list's Web Transf. and Tienda Nube filters, so they work over the
 *   same products the list shows.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { screen, waitFor, act, fireEvent, render } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import Tienda from './Tienda';
import api, { productosAPI } from '../services/api';

vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));

// Every permission granted unless a test denies it.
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
  codigo: 'SKU-WEBTRANSF',
  descripcion: 'Producto web transf',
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

beforeEach(() => {
  localStorage.clear();
  permisos.denegados = new Set();
  productosAPI.listarTienda.mockReset();
  productosAPI.listarTienda.mockResolvedValue({ data: { productos: [PRODUCTO], total: 1 } });
  productosAPI.statsDinamicos.mockResolvedValue({ data: {} });
  productosAPI.marcas.mockResolvedValue({ data: { marcas: [] } });
  productosAPI.subcategorias.mockResolvedValue({ data: { categorias: [] } });
  api.get.mockReset();
  api.get.mockImplementation((url) => {
    if (url === '/tipo-cambio/actual') return Promise.resolve({ data: { compra: 1000, venta: 1000 } });
    if (url.startsWith('/auditoria') || url.startsWith('/usuarios/pms')) return Promise.resolve({ data: [] });
    return Promise.resolve({ data: {} });
  });
  api.post.mockReset();
  api.post.mockResolvedValue({ data: { procesados: 1 } });
  window.URL.createObjectURL = vi.fn(() => 'blob:x');
  window.URL.revokeObjectURL = vi.fn();
});

afterEach(() => vi.unstubAllGlobals());

async function renderTienda({ vistaNueva = false, url = '/' } = {}) {
  if (vistaNueva) localStorage.setItem('tienda.vistaNueva', '1');
  await act(async () => {
    render(
      <MemoryRouter initialEntries={[url]}>
        <Tienda />
      </MemoryRouter>,
    );
  });
  await waitFor(() => expect(screen.getAllByText(PRODUCTO.descripcion).length).toBeGreaterThan(0));
}

const click = (el) => act(async () => { fireEvent.click(el); });
const precioWebVieja = () => document.querySelector('table.table-tesla .web-transf-info');
const precioWebNueva = () => screen.queryByRole('table', { name: 'Productos de Tienda' })?.querySelector('.web-transf-info');
const editorAbierto = () => document.querySelector('.web-transf-edit');

describe('Web Transf. editor permission', () => {
  it('without tienda.editar_precio_web_transf the old table shows the price read only', async () => {
    permisos.denegados = new Set(['tienda.editar_precio_web_transf']);
    await renderTienda();
    expect(precioWebVieja()).not.toBeNull();
    await click(precioWebVieja());
    expect(editorAbierto()).toBeNull();
  });

  it('with the permission the old table still opens the editor', async () => {
    await renderTienda();
    await click(precioWebVieja());
    expect(editorAbierto()).not.toBeNull();
  });

  it('the new table (same cell) does not open it without the permission either', async () => {
    permisos.denegados = new Set(['tienda.editar_precio_web_transf']);
    await renderTienda({ vistaNueva: true });
    await waitFor(() => expect(precioWebNueva()).toBeTruthy());
    await click(precioWebNueva());
    expect(editorAbierto()).toBeNull();
  });
});
