/**
 * Tienda's row panel ("desplegable") in the new view (tienda-a-pubml S11): a row opens the kit's side panel with
 * Tienda's own tabs, Precios first and the read-only Publicaciones ML never first. Precios shows every price with the
 * detail "Filas finas" hides and edits through the same endpoints as the table; Acciones holds the buttons the new
 * table no longer has a column for (today's handlers and permissions). Esc closes it and the arrows step to the
 * previous / next row. Today's table keeps its Acciones column.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, waitFor, act, within, fireEvent } from '@testing-library/react';
import { renderWithRouter } from '../test/renderWithRouter';
import Tienda from './Tienda';
import api, { nubimetricsAPI, productoMaestroAPI, productosAPI } from '../services/api';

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

const PRIMERO = {
  item_id: 1,
  codigo: 'SKU-UNO',
  descripcion: 'Producto uno',
  marca: 'BRAND_X',
  categoria: 'Notebooks',
  subcategoria_id: 7,
  stock: 5,
  moneda_costo: 'USD',
  costo: 10,
  precio_lista_ml: 90000,
  markup: 10,
  participa_rebate: true,
  precio_rebate: 85000,
  markup_rebate: 4,
  out_of_cards: false,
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
  precio_6_cuotas: 104000,
  precio_9_cuotas: 110000,
  precio_12_cuotas: 120000,
  color_marcado_tienda: 'verde',
  sell_in_out: {
    sell_out: Object.fromEntries(
      ['clasica', 'rebate', 'sugerido', 'gremio', 'web_transf'].map((k) => [k, { monto_unit: 500, campana_ids: [3] }]),
    ),
    markups_sell_in: {},
    markups_sell_in_out: { clasica: 12, rebate: 6, sugerido: 50, gremio: 38.89, web_transf: 26.5 },
  },
};
const SEGUNDO = { ...PRIMERO, item_id: 2, codigo: 'SKU-DOS', descripcion: 'Producto dos', sell_in_out: null };

// The stored (lite) shape: `precio_ml`/`catalog_product_id` from the `ml_items` store (null when it has none), the
// persisted `precios` and the DB catalog status.
const PUBLICACIONES = {
  publicaciones_ml: [
    {
      mla: 'MLA123456',
      lista_nombre: 'Clásica',
      pricelist_id: 4,
      precio_ml: 90000,
      precios: [],
      publication_status: 'active',
      catalog_product_id: null,
    },
    {
      mla: 'MLA654321',
      lista_nombre: '3 cuotas',
      pricelist_id: 17,
      precio_ml: null,
      precios: [{ pricelist_id: 17, precio: 95000 }],
      publication_status: 'active',
      catalog_product_id: 'MLA-CAT-1',
      catalog_status: 'winning',
    },
    {
      mla: 'MLA777777',
      lista_nombre: '6 cuotas',
      pricelist_id: 14,
      precio_ml: null,
      precios: [],
      publication_status: 'active',
    },
  ],
};
const HISTORIAL = [
  {
    id: 9,
    fecha_cambio: '2026-12-01T10:00:00',
    usuario_nombre: 'Ana Pricing',
    usuario_email: 'ana@example.com',
    tipo_accion: 'activar_rebate',
    valores_anteriores: { participa_rebate: false },
    valores_nuevos: { participa_rebate: true },
  },
];

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem('tienda.vistaNueva', '1');
  permisos.denegados = new Set();
  productosAPI.listarTienda.mockReset();
  productosAPI.listarTienda.mockResolvedValue({ data: { productos: [PRIMERO, SEGUNDO], total: 2 } });
  productosAPI.statsDinamicos.mockResolvedValue({ data: {} });
  productosAPI.marcas.mockResolvedValue({ data: { marcas: [] } });
  productosAPI.subcategorias.mockResolvedValue({
    data: { categorias: [{ nombre: 'Notebooks', subcategorias: [{ id: 7, nombre: 'Gamer' }] }] },
  });
  productosAPI.getProductoMercadolibre.mockReset();
  productosAPI.getProductoMercadolibre.mockResolvedValue({ data: PUBLICACIONES });
  productosAPI.getProductoMercadolibreLite.mockReset();
  productosAPI.getProductoMercadolibreLite.mockResolvedValue({ data: PUBLICACIONES });
  // The purchases block (ProductPurchases) reads the product detail; the global stub has no `detalle`.
  productosAPI.detalle = vi.fn().mockResolvedValue({ data: { ultimas_compras: [] } });
  api.get.mockReset();
  api.get.mockImplementation((url) => {
    if (url === '/tipo-cambio/actual') return Promise.resolve({ data: { compra: 1000, venta: 1000 } });
    if (url.startsWith('/auditoria') || url.startsWith('/usuarios/pms')) return Promise.resolve({ data: [] });
    if (url === LAYOUT_URL) return Promise.resolve({ data: { columns: null, preset_activo_id: null } });
    if (url === '/ml-publications/presets') return Promise.resolve({ data: [] });
    if (/^\/productos\/\d+\/auditoria$/.test(url)) return Promise.resolve({ data: HISTORIAL });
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
const panel = () => screen.queryByRole('complementary', { name: 'Detalle del producto' });
const tabs = () => within(panel()).getAllByRole('tab').map((t) => t.textContent);
const cuerpo = () => within(panel()).getByRole('tabpanel');

async function renderTienda() {
  await act(async () => {
    renderWithRouter(<Tienda />);
  });
  await waitFor(() => expect(screen.getByText(PRIMERO.descripcion)).toBeInTheDocument());
}

async function abrir(p = PRIMERO) {
  await act(async () => {
    fireEvent.click(within(fila(p)).getByText(p.codigo));
  });
  await waitFor(() => expect(panel()).toBeInTheDocument());
}

async function pestaña(nombre) {
  await act(async () => {
    fireEvent.click(within(panel()).getByRole('tab', { name: nombre }));
  });
}

async function tecla(key, opts = {}) {
  await act(async () => {
    fireEvent.keyDown(window, { key, ...opts });
  });
}

describe('Tienda new view: row panel', () => {
  it('a click on a row opens its panel with Tienda\'s tabs, Precios first and Publicaciones ML not first', async () => {
    await renderTienda();
    expect(panel()).not.toBeInTheDocument();

    await abrir();

    expect(within(panel()).getByRole('heading', { name: PRIMERO.descripcion })).toBeInTheDocument();
    expect(tabs()).toEqual(['Precios', 'Producto', 'Stock y compras', 'Auditoría', 'Acciones', 'Publicaciones ML']);
    expect(within(panel()).getByRole('tab', { name: 'Precios' })).toHaveAttribute('aria-selected', 'true');
    expect(fila(PRIMERO)).toHaveAttribute('data-selected');
  });

  it('a click on a price cell edits it and does not open the panel', async () => {
    await renderTienda();
    await act(async () => {
      fireEvent.click(within(fila(PRIMERO)).getByTitle('Clic para editar markup sugerido'));
    });

    expect(panel()).not.toBeInTheDocument();
    expect(fila(PRIMERO).querySelector('.markup-sugerido-edit-input')).not.toBeNull();
  });

  it('Precios shows every price with its c/ SO lines, the rebate block, cards and the instalments', async () => {
    await renderTienda();
    await abrir();
    const precios = cuerpo();

    for (const etiqueta of [
      'Precio Clásica', 'Precio Sugerido', 'Precio Gremio', 'Web Transf.', 'Web Tarjeta',
      '3 cuotas', '6 cuotas', '9 cuotas', '12 cuotas',
    ]) {
      expect(within(precios).getByText(etiqueta)).toBeInTheDocument();
    }
    expect(precios).toHaveTextContent('c/ SO: 12,00 %');
    expect(within(precios).getByText('c/ SO: 6,00 %').closest('.clasica-rebate-resumen')).not.toBeNull();
    expect(precios).toHaveTextContent('c/ SO: 50,00 %');
    expect(precios).toHaveTextContent('c/ SO: 38,89 %');
    expect(precios).toHaveTextContent('c/ SO: 26,50 %');
    expect(precios).toHaveTextContent('En cards');
    expect(within(precios).getByText('$99.000')).toBeInTheDocument();
    expect(within(precios).getByText('$120.000')).toBeInTheDocument();
    // Gremio in both currencies: the table's (ARS) and the other one beside it.
    expect(precios).toHaveTextContent('U$S 12,78');
  });

  it('has no Web Tarjeta in Precios without its permission', async () => {
    permisos.denegados = new Set(['tienda.ver_web_tarjeta']);
    await renderTienda();
    await abrir();

    expect(within(cuerpo()).queryByText('Web Tarjeta')).not.toBeInTheDocument();
  });

  it('an edit in Precios saves through the same endpoint as the table, with the editor only in the panel', async () => {
    api.patch.mockResolvedValue({ data: { ...PRIMERO, markup_sugerido_valor: 7 } });
    await renderTienda();
    await abrir();

    await act(async () => {
      fireEvent.click(within(cuerpo()).getByTitle('Clic para editar markup sugerido'));
    });
    const input = cuerpo().querySelector('.markup-sugerido-edit-input');
    expect(input).not.toBeNull();
    expect(fila(PRIMERO).querySelector('.markup-sugerido-edit-input')).toBeNull();
    fireEvent.change(input, { target: { value: '7' } });
    await act(async () => {
      fireEvent.keyDown(input, { key: 'Enter' });
    });

    expect(api.patch).toHaveBeenCalledWith('/markups-tienda/productos/1/markup-sugerido', { markup_sugerido: 7 });
  });

  it('an instalment edited in Precios saves through set-cuota', async () => {
    await renderTienda();
    await abrir();

    await act(async () => {
      fireEvent.click(within(cuerpo()).getByText('$99.000'));
    });
    const input = cuerpo().querySelector('.inline-edit input');
    fireEvent.change(input, { target: { value: '98000' } });
    await act(async () => {
      fireEvent.keyDown(input, { key: 'Enter' });
    });

    expect(api.post).toHaveBeenCalledWith('/precios/set-cuota', null, {
      params: { item_id: 1, tipo_cuota: '3', precio: 98000 },
    });
  });

  it('Producto shows the product sheet with Costo and Costo SI', async () => {
    await renderTienda();
    await abrir();
    await pestaña('Producto');
    const producto = cuerpo();

    expect(producto).toHaveTextContent('SKU-UNO');
    expect(producto).toHaveTextContent('BRAND_X');
    expect(producto).toHaveTextContent('Notebooks');
    expect(producto).toHaveTextContent('Gamer');
    expect(producto).toHaveTextContent('USD $10.00');
    expect(within(producto).getByText('Costo SI')).toBeInTheDocument();
    expect(producto).toHaveTextContent('OK');
  });

  it('Producto shows the PM of the product from its detail', async () => {
    productosAPI.detalle.mockResolvedValue({ data: { producto: { codigo: 'SKU-UNO', pm: 'Juan PM' }, ultimas_compras: [] } });
    await renderTienda();
    await abrir();
    await pestaña('Producto');

    await waitFor(() => expect(cuerpo()).toHaveTextContent('PMJuan PM'));
    expect(productosAPI.detalle).toHaveBeenCalledWith(1);
  });

  it('Producto says "Sin PM" when the product has none', async () => {
    productosAPI.detalle.mockResolvedValue({ data: { producto: { codigo: 'SKU-UNO', pm: null }, ultimas_compras: [] } });
    await renderTienda();
    await abrir();
    await pestaña('Producto');

    await waitFor(() => expect(cuerpo()).toHaveTextContent('PMSin PM'));
  });

  it('Producto shows "—" for the PM when the detail hides the product block (no basic info permission)', async () => {
    productosAPI.detalle.mockResolvedValue({ data: { producto: { item_id: 1, codigo: null, pm: null }, ultimas_compras: [] } });
    await renderTienda();
    await abrir();
    await pestaña('Producto');

    await waitFor(() => expect(productosAPI.detalle).toHaveBeenCalledWith(1));
    await waitFor(() => expect(cuerpo()).toHaveTextContent('PM—'));
    expect(cuerpo()).not.toHaveTextContent('Sin PM');
  });

  it('Producto paints the color through the same color endpoint', async () => {
    await renderTienda();
    await abrir();
    await pestaña('Producto');

    await act(async () => {
      fireEvent.click(within(cuerpo()).getByRole('button', { name: 'Marcar producto como Urgente' }));
    });

    expect(api.patch).toHaveBeenCalledWith('/productos/1/color-tienda', { color: 'rojo' });
  });

  it('Stock y compras shows the stock and the last purchases block', async () => {
    await renderTienda();
    await abrir();
    await pestaña('Stock y compras');

    expect(cuerpo()).toHaveTextContent('5');
    await waitFor(() => expect(productosAPI.detalle).toHaveBeenCalledWith(1));
    await waitFor(() => expect(cuerpo()).toHaveTextContent('No hay compras registradas para este producto.'));
  });

  it('Auditoría lists the product\'s changes from the same audit endpoint, paged, only once the tab opens', async () => {
    await renderTienda();
    await abrir();
    expect(api.get).not.toHaveBeenCalledWith('/productos/1/auditoria', expect.anything());

    await pestaña('Auditoría');

    await waitFor(() => expect(within(cuerpo()).getByText(/Ana Pricing/)).toBeInTheDocument());
    expect(api.get).toHaveBeenCalledWith('/productos/1/auditoria', { params: { limit: 51, offset: 0 } });
    expect(within(cuerpo()).getByRole('article')).toHaveTextContent('Activar rebate');
    expect(within(cuerpo()).getByText('Participa rebate').closest('[data-line]')).toHaveTextContent(/No\s*→\s*Sí/);
  });

  it('Acciones holds today\'s buttons with the same handlers', async () => {
    await renderTienda();
    await abrir();
    await pestaña('Acciones');
    const acciones = cuerpo();

    for (const nombre of [
      'Información del producto', 'Ver detalle del producto', 'Ver historial de cambios', 'Configuración de cuotas',
      'Marcar producto con color',
    ]) {
      expect(within(acciones).getByRole('button', { name: nombre })).toBeInTheDocument();
    }

    // History: the same modal the column's button opened.
    await act(async () => {
      fireEvent.click(within(acciones).getByRole('button', { name: 'Ver historial de cambios' }));
    });
    await waitFor(() => expect(screen.getByText('📋 Historial de Cambios')).toBeInTheDocument());

    // Color: the same dropdown and endpoint.
    await act(async () => {
      fireEvent.click(within(cuerpo()).getByRole('button', { name: 'Marcar producto con color' }));
    });
    await act(async () => {
      fireEvent.click(within(cuerpo()).getByRole('button', { name: 'Marcar producto como Info' }));
    });
    expect(api.patch).toHaveBeenCalledWith('/productos/1/color-tienda', { color: 'azul' });
  });

  it('Acciones hides the edit buttons without the edit permissions, like the column did', async () => {
    permisos.denegados = new Set([
      'tienda.editar_precio_gremio', 'tienda.editar_precio_web_transf', 'productos.editar_precio_cuotas',
      'productos.marcar_color',
    ]);
    await renderTienda();
    await abrir();
    await pestaña('Acciones');

    expect(within(cuerpo()).getByRole('button', { name: 'Información del producto' })).toBeInTheDocument();
    expect(within(cuerpo()).queryByRole('button', { name: 'Ver detalle del producto' })).not.toBeInTheDocument();
    expect(within(cuerpo()).queryByRole('button', { name: 'Configuración de cuotas' })).not.toBeInTheDocument();
    expect(within(cuerpo()).queryByRole('button', { name: 'Marcar producto con color' })).not.toBeInTheDocument();
  });

  it("Acciones opens the product's market (Nubimetrics) in a modal, reading its master; Nubimetrics only on Buscar", async () => {
    await renderTienda();
    await abrir();
    await pestaña('Acciones');

    await act(async () => {
      fireEvent.click(within(cuerpo()).getByRole('button', { name: 'Ver el mercado de Producto uno' }));
    });
    expect(await screen.findByRole('heading', { name: 'Mercado · Producto uno' })).toBeInTheDocument();
    expect(productoMaestroAPI.leer).toHaveBeenCalledWith(1);
    expect(nubimetricsAPI.mercado).not.toHaveBeenCalled();
  });

  it('Acciones has no Mercado without nubimetrics.ver', async () => {
    permisos.denegados = new Set(['nubimetrics.ver']);
    await renderTienda();
    await abrir();
    await pestaña('Acciones');

    expect(within(cuerpo()).getByRole('button', { name: 'Información del producto' })).toBeInTheDocument();
    expect(within(cuerpo()).queryByRole('button', { name: /Ver el mercado/ })).not.toBeInTheDocument();
  });

  it('Publicaciones ML lists the product\'s publications read only', async () => {
    await renderTienda();
    await abrir();
    await pestaña('Publicaciones ML');

    await waitFor(() => expect(within(cuerpo()).getByRole('link', { name: 'MLA123456' })).toBeInTheDocument());
    // Stored data only: the lite read (no live ML / webhook call), never the live one.
    expect(productosAPI.getProductoMercadolibreLite).toHaveBeenCalledWith(1);
    expect(productosAPI.getProductoMercadolibre).not.toHaveBeenCalled();
    // The store's price, else the persisted price of the publication's list; the catalog from the stored id/status.
    const [clasica, cuotas, seis] = within(cuerpo()).getAllByRole('listitem');
    expect(clasica).toHaveTextContent('Clásica · $90.000,00 · Tradicional');
    expect(cuotas).toHaveTextContent('3 cuotas · $95.000,00 · Catálogo (Ganando)');
    expect(seis).toHaveTextContent('6 cuotas · Sin precio · Tradicional');
    expect(within(cuerpo()).queryAllByRole('button')).toHaveLength(0);
    expect(within(cuerpo()).queryAllByRole('textbox')).toHaveLength(0);
    expect(within(cuerpo()).queryAllByRole('checkbox')).toHaveLength(0);
  });

  it('has no Publicaciones ML tab without the ML info permission', async () => {
    permisos.denegados = new Set(['productos.ver_info_mercadolibre']);
    await renderTienda();
    await abrir();

    expect(tabs()).not.toContain('Publicaciones ML');
  });

  it('Esc closes the panel', async () => {
    await renderTienda();
    await abrir();

    await tecla('Escape');

    expect(panel()).not.toBeInTheDocument();
  });

  it('the arrows step the panel to the next and previous row, keeping the tab', async () => {
    await renderTienda();
    await abrir();
    await pestaña('Producto');

    await tecla('ArrowDown');
    expect(within(panel()).getByRole('heading', { name: SEGUNDO.descripcion })).toBeInTheDocument();
    expect(within(panel()).getByRole('tab', { name: 'Producto' })).toHaveAttribute('aria-selected', 'true');

    await tecla('ArrowUp');
    expect(within(panel()).getByRole('heading', { name: PRIMERO.descripcion })).toBeInTheDocument();
  });

  it('P opens the active row\'s panel in navigation mode, and the panel follows the active row', async () => {
    await renderTienda();
    await tecla('Enter');
    await tecla('p');
    expect(within(panel()).getByRole('heading', { name: PRIMERO.descripcion })).toBeInTheDocument();

    await tecla('ArrowDown');
    expect(within(panel()).getByRole('heading', { name: SEGUNDO.descripcion })).toBeInTheDocument();

    // Esc closes the panel first and keeps the navigation; a second one leaves it.
    await tecla('Escape');
    expect(panel()).not.toBeInTheDocument();
    expect(tabla().querySelector('[data-celda-activa]')).not.toBeNull();
  });

  // Risk 6: Tienda's keyboard hook and the kit's panel both listen to keydown on window. The panel has one owner of
  // Esc (Tienda's hook), so the order the listeners were registered in never changes what one key does.
  describe('one owner for Esc and the arrows', () => {
    const TERCERO = { ...PRIMERO, item_id: 3, codigo: 'SKU-TRES', descripcion: 'Producto tres', sell_in_out: null };
    const titulo = () => within(panel()).getByRole('heading', { level: 2 }).textContent;
    const historialModal = () => screen.queryByText('📋 Historial de Cambios');

    it('Esc with the history modal open over the panel closes only the modal; the next Esc closes the panel', async () => {
      await renderTienda();
      await abrir();
      await pestaña('Acciones');
      await act(async () => {
        fireEvent.click(within(cuerpo()).getByRole('button', { name: 'Ver historial de cambios' }));
      });
      await waitFor(() => expect(historialModal()).toBeInTheDocument());

      await tecla('Escape');
      expect(historialModal()).not.toBeInTheDocument();
      expect(panel()).toBeInTheDocument();

      await tecla('Escape');
      expect(panel()).not.toBeInTheDocument();
    });

    it('Esc with the panel open closes the panel once, whichever listener was registered last', async () => {
      await renderTienda();
      await tecla('Enter');
      await tecla('p');
      // A key that re-creates Tienda's handler after the panel's listener was added (the other registration order).
      await tecla('ArrowRight');
      expect(panel()).toBeInTheDocument();

      await tecla('Escape');
      expect(panel()).not.toBeInTheDocument();
      // The navigation stays: the same Esc did not also leave it.
      expect(tabla().querySelector('[data-celda-activa]')).not.toBeNull();

      await tecla('Escape');
      expect(tabla().querySelector('[data-celda-activa]')).toBeNull();
    });

    it('one ↓ / ↑ with the panel open moves exactly one row, with and without navigation', async () => {
      productosAPI.listarTienda.mockResolvedValue({ data: { productos: [PRIMERO, SEGUNDO, TERCERO], total: 3 } });
      await renderTienda();
      await abrir();

      await tecla('ArrowDown');
      expect(titulo()).toBe(SEGUNDO.descripcion);
      await tecla('ArrowUp');
      expect(titulo()).toBe(PRIMERO.descripcion);

      await tecla('Enter');
      await tecla('ArrowDown');
      expect(titulo()).toBe(SEGUNDO.descripcion);
      await tecla('ArrowDown');
      expect(titulo()).toBe(TERCERO.descripcion);
      await tecla('ArrowUp');
      expect(titulo()).toBe(SEGUNDO.descripcion);
    });
  });

  it('the new table has no Acciones column; today\'s table keeps it', async () => {
    await renderTienda();
    expect(within(tabla()).queryByRole('columnheader', { name: 'Acciones' })).not.toBeInTheDocument();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /Columnas/ }));
    });
    const picker = within(screen.getByRole('group', { name: 'Elegir columnas visibles' }));
    expect(picker.queryByRole('checkbox', { name: 'Acciones' })).not.toBeInTheDocument();

    await act(async () => {
      fireEvent.click(screen.getByRole('switch', { name: 'Probar vista nueva' }));
    });
    const vieja = document.querySelector('table.table-tesla');
    expect(within(vieja).getByRole('columnheader', { name: 'Acciones' })).toBeInTheDocument();
  });
});
