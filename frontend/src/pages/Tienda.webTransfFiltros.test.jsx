/**
 * Two fixes on Tienda's old view (the new view shares the cell and the modals, so it is pinned too):
 * - the Web Transf. editor (click and the W shortcut) opens with `productos.toggle_web_transferencia`, what its save checks;
 * - "Calcular Web Transf." and "Exportar" get the list's Web Transf. and Tienda Nube filters, so they work over the
 *   same products the list shows.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { screen, waitFor, act, within, fireEvent, render } from '@testing-library/react';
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
  localStorage.setItem('tienda.vistaNueva', vistaNueva ? '1' : '0');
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

// The editor opens with exactly what its save (PATCH /productos/{id}/web-transferencia) checks.
describe('Web Transf. editor permission', () => {
  it('without productos.toggle_web_transferencia the old table shows the price read only', async () => {
    permisos.denegados = new Set(['productos.toggle_web_transferencia']);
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

  it('opens it with productos.toggle_web_transferencia even without tienda.editar_precio_web_transf (the save accepts it)', async () => {
    permisos.denegados = new Set(['tienda.editar_precio_web_transf']);
    await renderTienda();
    await click(precioWebVieja());
    expect(editorAbierto()).not.toBeNull();
  });

  it('the new table (same cell) does not open it without the permission either', async () => {
    permisos.denegados = new Set(['productos.toggle_web_transferencia']);
    await renderTienda({ vistaNueva: true });
    await waitFor(() => expect(precioWebNueva()).toBeTruthy());
    await click(precioWebNueva());
    expect(editorAbierto()).toBeNull();
  });

  // "Filas finas" (merged from main) renders a dense cell with its own click: same gate.
  const precioWebFina = () => document.querySelector('[data-column="web_transf"] .tienda-celda-fina');

  it('with Filas finas on, the dense value is read only without the permission', async () => {
    permisos.denegados = new Set(['productos.toggle_web_transferencia']);
    localStorage.setItem('tienda.densidad', 'true');
    await renderTienda({ vistaNueva: true });
    await waitFor(() => expect(precioWebFina()).toBeTruthy());
    expect(precioWebFina()).not.toHaveClass('editable-field');
    await click(precioWebFina());
    expect(editorAbierto()).toBeNull();
  });

  it('with Filas finas on and the permission, the dense value still opens the editor', async () => {
    localStorage.setItem('tienda.densidad', 'true');
    await renderTienda({ vistaNueva: true });
    await waitFor(() => expect(precioWebFina()).toBeTruthy());
    await click(precioWebFina());
    expect(editorAbierto()).not.toBeNull();
  });
});

describe('Calcular Web Transf. uses the list\'s filters', () => {
  async function calcular() {
    await click(screen.getByRole('button', { name: 'Calcular Web Transf.' }));
    await click(screen.getByRole('button', { name: 'Calcular Precios' }));
    const dialog = await screen.findByText(/Confirmar cálculo de precios web transferencia para los productos FILTRADOS/);
    await click(within(dialog.closest('.modal-tesla')).getByRole('button', { name: 'Confirmar' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/productos/calcular-web-masivo', expect.anything()));
    return api.post.mock.calls.find(([u]) => u === '/productos/calcular-web-masivo')[1];
  }

  it('sends the Web Transf. and Tienda Nube filters the list has', async () => {
    await renderTienda({ url: '/?webtransf=con_web_transf&tiendanube=sin_descuento&stock=con_stock' });
    const body = await calcular();
    expect(body.filtros).toMatchObject({ con_web_transf: true, tiendanube_sin_descuento: true, con_stock: true });
  });

  it('sends neither when the list has none', async () => {
    await renderTienda({ url: '/?stock=con_stock' });
    const body = await calcular();
    expect(body.filtros.con_stock).toBe(true);
    expect(body.filtros).not.toHaveProperty('con_web_transf');
    expect(body.filtros).not.toHaveProperty('tiendanube_sin_descuento');
  });

  it('sends Sin stock, Sin precio and Sin Web Transf. as false, never as "no filter"', async () => {
    await renderTienda({ url: '/?stock=sin_stock&precio=sin_precio&webtransf=sin_web_transf' });
    const body = await calcular();
    expect(body.filtros).toMatchObject({ con_stock: false, con_precio: false, con_web_transf: false });
  });

  it("tells the backend these are Tienda's products (vista=tienda), so it applies the Tienda list's filters", async () => {
    await renderTienda({ url: '/?search=tp-link' });
    const body = await calcular();
    expect(body.filtros).toMatchObject({ vista: 'tienda', search: 'tp-link' });
  });
});

describe('Exportar uses the list\'s Web Transf. filter', () => {
  const exportarVistaActual = async () => {
    await click(screen.getByRole('button', { name: /Exportar/ }));
    await screen.findByRole('heading', { name: 'Exportar Precios' });
    await click(screen.getByRole('button', { name: 'Exportar Vista Actual' }));
    await waitFor(() => expect(api.get.mock.calls.some(([u]) => u.startsWith('/exportar-vista-actual?'))).toBe(true));
    return api.get.mock.calls.find(([u]) => u.startsWith('/exportar-vista-actual?'))[0];
  };

  it('shows it in the summary and sends it with the Tienda Nube one', async () => {
    await renderTienda({ url: '/?webtransf=con_web_transf&tiendanube=sin_descuento' });
    await click(screen.getByRole('button', { name: /Exportar/ }));
    expect(await screen.findByText('• Con Web Transferencia')).toBeInTheDocument();
    await click(screen.getByRole('heading', { name: 'Exportar Precios' }).parentElement.querySelector('button'));

    api.get.mockClear();
    const url = await exportarVistaActual();
    expect(url).toContain('con_web_transf=true');
    expect(url).toContain('tiendanube_sin_descuento=true');
  });

  it('sends no Web Transf. filter when the list has none', async () => {
    await renderTienda({ url: '/?stock=con_stock' });
    const url = await exportarVistaActual();
    expect(url).toContain('con_stock=true');
    expect(url).not.toContain('con_web_transf');
  });

  it("sends Sin stock and Sin Web Transf. as false, with vista=tienda (the Tienda list's filters)", async () => {
    await renderTienda({ url: '/?stock=sin_stock&webtransf=sin_web_transf' });
    const url = await exportarVistaActual();
    expect(url).toContain('con_stock=false');
    expect(url).toContain('con_web_transf=false');
    expect(url).toContain('vista=tienda');
  });
});
