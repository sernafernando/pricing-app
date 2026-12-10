/**
 * Tienda's keyboard in the new view (tienda-a-pubml S9): navigation mode, the active cell walking the VISIBLE price
 * columns in their current order (the column picker hides, reorders and turns the instalments on), Enter/Space
 * opening the same editors, 0-7 colors, r/w/o toggles and Shift+arrows selection, all through the same endpoints as
 * today's table. Also the `?` help, which no longer advertises search operators the server does not implement.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, waitFor, act, within, fireEvent } from '@testing-library/react';
import { renderWithRouter } from '../test/renderWithRouter';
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

const LAYOUT_URL = '/ml-publications/layouts/tienda';

const producto = (fields) => ({
  stock: 5,
  marca: 'BRAND_X',
  moneda_costo: 'USD',
  costo: 10,
  precio_lista_ml: 90000,
  markup: 10,
  participa_rebate: false,
  precio_sugerido_sin_iva: 13845,
  precio_sugerido_con_iva: 16752.45,
  markup_sugerido_total: 30,
  markup_sugerido_valor: 5,
  precio_gremio_sin_iva: 12780,
  precio_gremio_con_iva: 15463.8,
  markup_gremio: 20,
  participa_web_transferencia: true,
  porcentaje_markup_web: 6,
  precio_web_transferencia: 16000,
  markup_web_real: 21.5,
  precio_3_cuotas: 99000,
  markup_3_cuotas: 1,
  ...fields,
});

const PRIMERO = producto({ item_id: 1, codigo: 'SKU-UNO', descripcion: 'Producto uno' });
const SEGUNDO = producto({ item_id: 2, codigo: 'SKU-DOS', descripcion: 'Producto dos' });

// Today's Normal columns, in the new view's default order.
const NORMAL = ['precio_clasica', 'precio_sugerido', 'precio_gremio', 'web_transf', 'web_tarjeta'];

let savedLayout;

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem('tienda.vistaNueva', '1');
  permisos.denegados = new Set();
  savedLayout = { columns: null, preset_activo_id: null };
  productosAPI.listarTienda.mockReset();
  productosAPI.listarTienda.mockResolvedValue({ data: { productos: [PRIMERO, SEGUNDO], total: 2 } });
  productosAPI.statsDinamicos.mockResolvedValue({ data: {} });
  productosAPI.marcas.mockResolvedValue({ data: { marcas: [] } });
  productosAPI.subcategorias.mockResolvedValue({ data: { categorias: [] } });
  api.get.mockReset();
  api.get.mockImplementation((url) => {
    if (url === '/tipo-cambio/actual') return Promise.resolve({ data: { compra: 1000, venta: 1000 } });
    if (url.startsWith('/auditoria') || url.startsWith('/usuarios/pms')) return Promise.resolve({ data: [] });
    if (url === LAYOUT_URL) return Promise.resolve({ data: savedLayout });
    if (url === '/ml-publications/presets') return Promise.resolve({ data: [] });
    return Promise.resolve({ data: {} });
  });
  api.put.mockReset();
  api.put.mockImplementation((url, body) => Promise.resolve({ data: body }));
  api.patch.mockReset();
  api.patch.mockResolvedValue({ data: {} });
  api.post.mockReset();
  api.post.mockResolvedValue({ data: {} });
});

const tabla = () => screen.getByRole('table', { name: 'Productos de Tienda' });
const fila = (p) => within(tabla()).getByText(p.descripcion).closest('tr');

async function renderTienda() {
  await act(async () => {
    renderWithRouter(<Tienda />);
  });
  await waitFor(() => expect(screen.getByText(PRIMERO.descripcion)).toBeInTheDocument());
}

async function tecla(key, opts = {}) {
  await act(async () => {
    fireEvent.keyDown(window, { key, ...opts });
  });
}

/** The active cell of the new table: its row's product and its column key, or null. */
function celdaActiva() {
  const marcadas = tabla().querySelectorAll('[data-celda-activa]');
  if (marcadas.length === 0) return null;
  expect(marcadas).toHaveLength(1);
  const td = marcadas[0].closest('td');
  return { fila: td.closest('tr').getAttribute('data-row-key'), columna: td.getAttribute('data-column') };
}

/** Walks right from the first navigable cell and returns every column visited. */
async function recorrerColumnas() {
  await tecla('Enter');
  const visitadas = [celdaActiva().columna];
  for (;;) {
    await tecla('ArrowRight');
    const actual = celdaActiva().columna;
    if (actual === visitadas.at(-1)) return visitadas;
    visitadas.push(actual);
  }
}

async function picker() {
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: /Columnas/ }));
  });
  return within(screen.getByRole('group', { name: 'Elegir columnas visibles' }));
}

async function alternarColumna(nombre) {
  const p = await picker();
  await act(async () => {
    fireEvent.click(p.getByRole('checkbox', { name: nombre }));
  });
  // Close the picker so its focus does not hold the keys.
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: /Columnas/ }));
  });
}

describe('Tienda new view: keyboard navigation', () => {
  it('Enter starts navigation on the first price cell and the arrows walk the visible price columns', async () => {
    await renderTienda();
    expect(celdaActiva()).toBeNull();

    expect(await recorrerColumnas()).toEqual(NORMAL);
    expect(celdaActiva()).toEqual({ fila: '1', columna: 'web_tarjeta' });

    await tecla('Home');
    expect(celdaActiva()).toEqual({ fila: '1', columna: 'precio_clasica' });
    await tecla('End');
    expect(celdaActiva()).toEqual({ fila: '1', columna: 'web_tarjeta' });

    await tecla('ArrowDown');
    expect(celdaActiva()).toEqual({ fila: '2', columna: 'web_tarjeta' });
    await tecla('ArrowUp');
    expect(celdaActiva()).toEqual({ fila: '1', columna: 'web_tarjeta' });
    await tecla('PageDown');
    expect(celdaActiva()).toEqual({ fila: '2', columna: 'web_tarjeta' });
    await tecla('PageUp');
    expect(celdaActiva()).toEqual({ fila: '1', columna: 'web_tarjeta' });

    expect(screen.getByText(/Modo Navegación Activo/)).toBeInTheDocument();
    await tecla('Escape');
    expect(celdaActiva()).toBeNull();
  });

  it('skips a column hidden in the picker', async () => {
    await renderTienda();
    await alternarColumna('Precio Sugerido ARS');

    expect(await recorrerColumnas()).toEqual(['precio_clasica', 'precio_gremio', 'web_transf', 'web_tarjeta']);
  });

  it('includes the instalments once the picker turns them on', async () => {
    await renderTienda();
    await alternarColumna('3 Cuotas');

    expect(await recorrerColumnas()).toEqual([...NORMAL, 'precio_3_cuotas']);
  });

  it('follows the saved column order', async () => {
    savedLayout = {
      columns: { visibility: {}, order: ['codigo', 'web_tarjeta', 'web_transf'] },
      preset_activo_id: null,
    };
    await renderTienda();
    const enPantalla = Array.from(tabla().querySelectorAll('thead th[data-column]'))
      .map((th) => th.getAttribute('data-column'))
      .filter((key) => NORMAL.includes(key));
    expect(enPantalla.indexOf('web_tarjeta')).toBeLessThan(enPantalla.indexOf('web_transf'));

    expect(await recorrerColumnas()).toEqual(enPantalla);
  });

  it('leaves Web Tarjeta out without its permission', async () => {
    permisos.denegados = new Set(['tienda.ver_web_tarjeta']);
    await renderTienda();

    expect(await recorrerColumnas()).toEqual(NORMAL.slice(0, -1));
  });
});

describe('Tienda new view: keyboard edits through the same endpoints', () => {
  it('Enter on Precio Sugerido opens the markup editor and saves it like a click does', async () => {
    api.patch.mockResolvedValue({ data: { ...PRIMERO, markup_sugerido_valor: 7 } });
    await renderTienda();
    await tecla('Enter');
    await tecla('ArrowRight');
    await tecla('Enter');

    const input = fila(PRIMERO).querySelector('[data-column="precio_sugerido"] .markup-sugerido-edit-input');
    expect(input).not.toBeNull();
    fireEvent.change(input, { target: { value: '7' } });
    await act(async () => {
      fireEvent.keyDown(input, { key: 'Enter' });
    });
    expect(api.patch).toHaveBeenCalledWith('/markups-tienda/productos/1/markup-sugerido', { markup_sugerido: 7 });
  });

  it('with "Filas finas" on, the arrows reach a dense price cell and Enter opens its editor', async () => {
    localStorage.setItem('tienda.densidad', 'true');
    api.patch.mockResolvedValue({ data: { ...PRIMERO, markup_sugerido_valor: 7 } });
    await renderTienda();
    await tecla('Enter');
    await tecla('ArrowRight');

    expect(celdaActiva()).toEqual({ fila: '1', columna: 'precio_sugerido' });
    const activa = tabla().querySelector('[data-celda-activa]');
    expect(activa.querySelector('.tienda-celda-fina')).not.toBeNull();
    await tecla('Enter');

    const input = fila(PRIMERO).querySelector('[data-column="precio_sugerido"] .markup-sugerido-edit-input');
    expect(input).not.toBeNull();
    fireEvent.change(input, { target: { value: '7' } });
    await act(async () => {
      fireEvent.keyDown(input, { key: 'Enter' });
    });
    expect(api.patch).toHaveBeenCalledWith('/markups-tienda/productos/1/markup-sugerido', { markup_sugerido: 7 });
  });

  it('Space on Web Transf. opens its editor', async () => {
    await renderTienda();
    await tecla('Enter');
    await tecla('ArrowRight');
    await tecla('ArrowRight');
    await tecla('ArrowRight');
    expect(celdaActiva().columna).toBe('web_transf');
    await tecla(' ');

    expect(fila(PRIMERO).querySelector('[data-column="web_transf"] .web-transf-edit')).not.toBeNull();
  });

  it('Enter on Precio Gremio opens nothing, like today (it is edited by click)', async () => {
    await renderTienda();
    await tecla('Enter');
    await tecla('ArrowRight');
    await tecla('ArrowRight');
    expect(celdaActiva().columna).toBe('precio_gremio');
    await tecla('Enter');

    expect(fila(PRIMERO).querySelector('[data-column="precio_gremio"] input')).toBeNull();
  });

  it('Enter on an instalment opens its editor and saves through set-cuota', async () => {
    await renderTienda();
    await alternarColumna('3 Cuotas');
    await tecla('Enter');
    await tecla('End');
    expect(celdaActiva().columna).toBe('precio_3_cuotas');
    await tecla('Enter');

    const input = fila(PRIMERO).querySelector('[data-column="precio_3_cuotas"] input');
    expect(input).not.toBeNull();
    fireEvent.change(input, { target: { value: '98000' } });
    await act(async () => {
      fireEvent.keyDown(input, { key: 'Enter' });
    });
    expect(api.post).toHaveBeenCalledWith('/precios/set-cuota', null, {
      params: { item_id: 1, tipo_cuota: '3', precio: 98000 },
    });
  });

  it('a digit paints the active row through the color endpoint', async () => {
    await renderTienda();
    await tecla('Enter');
    await tecla('ArrowDown');
    await tecla('4');

    expect(api.patch).toHaveBeenCalledWith('/productos/2/color-tienda', { color: 'verde' });
  });

  it('r, w and o toggle rebate, web transf. and out of cards through their endpoints', async () => {
    await renderTienda();
    await tecla('Enter');

    await tecla('w');
    expect(api.patch).toHaveBeenCalledWith('/productos/1/web-transferencia', null, expect.anything());

    await tecla('r');
    expect(api.patch).toHaveBeenCalledWith('/productos/1/rebate', expect.objectContaining({ participa_rebate: true }));
    // Turning the rebate on opens its percentage (as today); Esc leaves it.
    await tecla('Escape');

    await tecla('o');
    expect(api.patch).toHaveBeenCalledWith('/productos/1/out-of-cards', { out_of_cards: true });
  });

  it('Shift+ArrowDown extends the selection to the next row', async () => {
    await renderTienda();
    await tecla('Enter');
    await tecla('ArrowDown', { shiftKey: true });

    expect(within(fila(SEGUNDO)).getByRole('checkbox', { name: `Seleccionar ${SEGUNDO.codigo}` })).toBeChecked();
    expect(celdaActiva().fila).toBe('2');
  });
});

describe('Tienda keyboard help', () => {
  it('lists only search that really works', async () => {
    await renderTienda();
    await tecla('?');

    const ayuda = screen.getByRole('heading', { name: /Atajos de Teclado/ }).closest('.shortcuts-modal');
    for (const operador of ['ean:123456', 'codigo:ABC123', 'marca:Samsung', 'desc:texto', '*123', '123*']) {
      expect(within(ayuda).queryByText(operador)).toBeNull();
    }
    expect(within(ayuda).getByText(/código, descripción o marca/)).toBeInTheDocument();
    expect(within(ayuda).getByText(/Extender la selección/)).toBeInTheDocument();
  });
});

describe('Tienda old view keeps its keyboard', () => {
  it('highlights the old table cells, not the new markers', async () => {
    localStorage.setItem('tienda.vistaNueva', '0');
    await act(async () => {
      renderWithRouter(<Tienda />);
    });
    await waitFor(() => expect(screen.getByText(PRIMERO.descripcion)).toBeInTheDocument());

    await tecla('Enter');
    await tecla('ArrowRight');
    const activa = document.querySelector('table.table-tesla .keyboard-cell-active');
    expect(activa).not.toBeNull();
    expect(activa.closest('tr').className).toContain('keyboard-row-active');
    expect(document.querySelector('[data-celda-activa]')).toBeNull();
  });
});
