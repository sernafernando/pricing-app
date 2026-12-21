/**
 * Characterization tests for Productos.jsx
 *
 * These tests pin the EXISTING behavior of <Productos /> (page-level).
 * They stay BYTE-IDENTICAL across all extraction slices — that invariance
 * proves behavior preservation as internals move into hooks.
 *
 * Verified facts (T1.1 / T1.2 — 2026-06-29):
 *   - productosAPI.listar → { data: { productos: [...], total: N } }
 *   - productosAPI.statsDinamicos → { data: { ... } }
 *   - Keyboard activation key: Enter (when modoNavegacion===false && productos.length>0)
 *   - iniciarEdicion, guardarPrecio, iniciarEdicionCuota, guardarCuota
 *   - toggleRebateRapido, toggleWebTransfRapido, toggleOutOfCardsRapido
 *   - toggleSeleccion, seleccionarTodos, pintarLote
 *   - No heavy import-time deps (leaflet/pdfme not in Productos.jsx chain)
 *
 * Mutation-verified (2026-06-29 oracle hardening pass):
 *   All CS-3..CS-7 rewritten tests went RED when the relevant production
 *   code path was commented out, and GREEN after restore.
 */

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { screen, waitFor, act, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderWithRouter } from '../test/renderWithRouter';
import Productos from './Productos';
import { resetTiendasOficiales } from '../test/tiendasOficialesFixtures';

// Reach into the mocked module
import { productosAPI } from '../services/api';
import api from '../services/api';

// SSE live-color sync is not exercised by these characterization tests; stub the
// subscription hook so <Productos/> renders without an SSEProvider (same pattern
// as MLQuestions.test.jsx).
vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));

function getPromoFilterContainer() {
  return screen.getByText('🏷️ Promos').closest('.filter-item');
}

// ---------------------------------------------------------------------------
// Shared fixture helpers
// ---------------------------------------------------------------------------

function makeProducto(overrides = {}) {
  return {
    item_id: 'ITEM001',
    codigo: 'SKU001',
    descripcion: 'Producto Test',
    marca: 'BRAND_X',
    // Price field displayed in the clasica column: precio_lista_ml
    precio_lista_ml: 100,
    precio_clasica: 100,
    costo_usd: 10,
    costo: 10,
    costo_ars: 10000,
    moneda_costo: 'USD',
    tipo_cambio: 1000,
    markup: 5.0,
    markup_clasica: 5.0,
    precio_rebate: null,
    rebate_porcentaje: null,
    rebate_participa: false,
    participa_rebate: false,
    mejor_oferta: null,
    mejor_oferta_precio: null,
    precio_web_transf: null,
    precio_web_transferencia: null,
    web_transf_participa: false,
    participa_web_transferencia: false,
    web_transf_porcentaje: null,
    porcentaje_markup_web: null,
    cuotas_3: null,
    cuotas_6: null,
    cuotas_9: null,
    cuotas_12: null,
    pvp_cuotas_3: null,
    pvp_cuotas_6: null,
    pvp_cuotas_9: null,
    pvp_cuotas_12: null,
    precio_3_cuotas: null,
    precio_6_cuotas: null,
    precio_9_cuotas: null,
    precio_12_cuotas: null,
    precio_pvp_3_cuotas: null,
    precio_pvp_6_cuotas: null,
    precio_pvp_9_cuotas: null,
    precio_pvp_12_cuotas: null,
    precio_pvp: null,
    markup_pvp: null,
    stock: 5,
    color_marcado: null,
    out_of_cards: false,
    subcategoria: 'Sub1',
    recalcular_cuotas_auto: null,
    ...overrides,
  };
}

/**
 * Base API mock setup shared across all tests.
 * Individual tests can override specific URLs via api.get.mockImplementation
 * after calling this.
 */
function setupApiMocks({ productos = [], total = 0 } = {}) {
  productosAPI.listar.mockResolvedValue({
    data: { productos, total },
  });
  productosAPI.statsDinamicos.mockResolvedValue({ data: {} });
  productosAPI.marcas.mockResolvedValue({ data: { marcas: [] } });
  productosAPI.subcategorias.mockResolvedValue({ data: { categorias: [] } });
  api.get.mockImplementation((url) => {
    if (url === '/auditoria/usuarios') return Promise.resolve({ data: [] });
    if (url === '/auditoria/tipos-accion') return Promise.resolve({ data: [] });
    if (url.startsWith('/usuarios/pms')) return Promise.resolve({ data: [] });
    if (url === '/offsets-ganancia') return Promise.resolve({ data: [] });
    if (url === '/tipo-cambio-hoy') return Promise.resolve({ data: { tipo_cambio: 1000 } });
    return Promise.resolve({ data: {} });
  });
}

/** Setup api.get with an extra handler for consultarMarkup returning a specific markup value. */
function setupApiWithMarkup(markupValue) {
  api.get.mockImplementation((url) => {
    if (url === '/auditoria/usuarios') return Promise.resolve({ data: [] });
    if (url === '/auditoria/tipos-accion') return Promise.resolve({ data: [] });
    if (url.startsWith('/usuarios/pms')) return Promise.resolve({ data: [] });
    if (url === '/offsets-ganancia') return Promise.resolve({ data: [] });
    if (url === '/tipo-cambio-hoy') return Promise.resolve({ data: { tipo_cambio: 1000 } });
    if (url.startsWith('/precios/calcular-markup')) {
      return Promise.resolve({ data: { markup: markupValue } });
    }
    return Promise.resolve({ data: {} });
  });
}

// ---------------------------------------------------------------------------
// CS-1 — Page load + product list renders
// ---------------------------------------------------------------------------
describe('CS-1: page load + product list renders', () => {
  beforeEach(() => {
    setupApiMocks({
      productos: [
        makeProducto({ item_id: 'A1', descripcion: 'Producto Alfa' }),
        makeProducto({ item_id: 'A2', descripcion: 'Producto Beta' }),
      ],
      total: 2,
    });
  });

  it('renders the page and shows product rows after data loads', async () => {
    await act(async () => {
      renderWithRouter(<Productos />);
    });

    await waitFor(() => {
      expect(screen.getByText('Producto Alfa')).toBeInTheDocument();
      expect(screen.getByText('Producto Beta')).toBeInTheDocument();
    });

    expect(productosAPI.listar).toHaveBeenCalled();
  });

  it('shows the Clásica origin badge only on rows whose price the deletion rule set', async () => {
    setupApiMocks({
      productos: [
        makeProducto({ item_id: 'B1', descripcion: 'Producto Alfa', clasica_origin: { kind: 'safety', markup: 20, price: 100, since: '2026-12-21T12:00:00Z', reasons: ['no_stock'], average_sales_count: null } }),
        makeProducto({ item_id: 'B2', descripcion: 'Producto Beta', clasica_origin: null }),
      ],
      total: 2,
    });
    await act(async () => {
      renderWithRouter(<Productos />);
    });
    await waitFor(() => expect(screen.getByText('Producto Beta')).toBeInTheDocument());
    expect(document.querySelectorAll('[data-clasica-origin]')).toHaveLength(1);
    expect(screen.getByText('Seg.')).toBeInTheDocument();
  });

  it('shows "Verificar costo de envío" only on rows whose Clásica publications have different shipping costs', async () => {
    setupApiMocks({
      productos: [
        makeProducto({ item_id: 'E1', descripcion: 'Producto Envios', envio_clasica_rango: { minimo: 6790, maximo: 8290, usado: 8290 } }),
        makeProducto({ item_id: 'E2', descripcion: 'Producto Igual', envio_clasica_rango: null }),
      ],
      total: 2,
    });
    await act(async () => {
      renderWithRouter(<Productos />);
    });
    await waitFor(() => expect(screen.getByText('Producto Igual')).toBeInTheDocument());
    expect(document.querySelectorAll('[data-envio-clasica-rango]')).toHaveLength(1);
    expect(screen.getByText('Verificar costo de envío')).toHaveAttribute(
      'title',
      'Envíos entre $6.790 y $8.290 en sus publicaciones Clásica; el markup usa el más alto ($8.290).',
    );
  });

  it('calls statsDinamicos on mount', async () => {
    await act(async () => {
      renderWithRouter(<Productos />);
    });
    await waitFor(() => {
      expect(productosAPI.statsDinamicos).toHaveBeenCalled();
    });
  });
});

// ---------------------------------------------------------------------------
// CS-2 — Filter apply + URL sync
// ---------------------------------------------------------------------------
describe('CS-2: filter apply + URL sync', () => {
  it('mounts with ?marcas=BRAND_X and passes brand param to API', async () => {
    // URL param is "marcas" (plural) — verified from loadFiltersFromURL():
    //   const marcas = searchParams.get('marcas');
    //   if (marcas) setMarcasSeleccionadas(marcas.split(',')...);
    // Then cargarProductos builds: params.marcas = marcasSeleccionadas.join(',');
    setupApiMocks({
      productos: [makeProducto({ marca: 'BRAND_X', descripcion: 'BX Product' })],
      total: 1,
    });

    await act(async () => {
      renderWithRouter(<Productos />, { initialEntries: ['/?marcas=BRAND_X'] });
    });

    await waitFor(() => {
      const calls = productosAPI.listar.mock.calls;
      const hasMarkParam = calls.some(
        (call) => call[0] && call[0].marcas && call[0].marcas.includes('BRAND_X')
      );
      expect(hasMarkParam).toBe(true);
    }, { timeout: 3000 });
  });
});

// ---------------------------------------------------------------------------
// CS-3 — Inline price edit: open input + save (both verified)
// Verified: price column shows p.precio_lista_ml; click calls iniciarEdicion(p)
// which sets editandoPrecio and opens an input[inputMode="decimal"].
// Save triggers guardarPrecio → consultarMarkup → /precios/set-rapido.
// ---------------------------------------------------------------------------
describe('CS-3: inline price edit + save (happy path)', () => {
  it('clicking price cell shows edit input', async () => {
    // precio_lista_ml = 100 → renders "$100" in clasica column
    const producto = makeProducto({ item_id: 'P1', precio_lista_ml: 100, markup: 5.0 });
    setupApiMocks({ productos: [producto], total: 1 });
    setupApiWithMarkup(5.0);

    const user = userEvent.setup();

    await act(async () => {
      renderWithRouter(<Productos />);
    });

    await waitFor(() => {
      expect(screen.getByText('Producto Test')).toBeInTheDocument();
    });

    // Find and click the price cell — it renders "$100"
    const priceText = screen.getByText('$100');
    await act(async () => {
      await user.click(priceText);
    });

    // After click, an inline edit input should appear (inputMode="decimal")
    await waitFor(() => {
      const inputs = document.querySelectorAll('input[inputMode="decimal"], input[inputmode="decimal"]');
      expect(inputs.length).toBeGreaterThan(0);
    });
  });

  it('saves price and calls /precios/set-rapido with correct params', async () => {
    // Oracle: if guardarPrecio's api.post call is removed, this test goes RED.
    const producto = makeProducto({ item_id: 'P1', precio_lista_ml: 100, markup: 5.0 });
    setupApiMocks({ productos: [producto], total: 1 });
    setupApiWithMarkup(5.0); // positive markup → no confirmation modal
    api.post.mockResolvedValue({ data: { precio_lista_ml: 150, markup: 5.0 } });

    const user = userEvent.setup();

    await act(async () => {
      renderWithRouter(<Productos />);
    });

    await waitFor(() => {
      expect(screen.getByText('Producto Test')).toBeInTheDocument();
    });

    // Open edit
    await act(async () => {
      await user.click(screen.getByText('$100'));
    });

    await waitFor(() => {
      const inputs = document.querySelectorAll('input[inputMode="decimal"], input[inputmode="decimal"]');
      expect(inputs.length).toBeGreaterThan(0);
    });

    // Type new price
    const priceInput = document.querySelector('input[inputMode="decimal"], input[inputmode="decimal"]');
    await act(async () => {
      await user.clear(priceInput);
      await user.type(priceInput, '150');
    });

    // Click save (✓ button)
    await act(async () => {
      await user.click(screen.getByRole('button', { name: 'Guardar precio' }));
    });

    // Assert the price save API was called with item_id and precio
    await waitFor(() => {
      expect(api.post).toHaveBeenCalledWith(
        '/precios/set-rapido',
        null,
        expect.objectContaining({
          params: expect.objectContaining({
            item_id: 'P1',
            precio: 150,
          }),
        })
      );
    });
  });
});

// ---------------------------------------------------------------------------
// CS-4 — Negative-markup confirmation modal (BOTH branches)
//
// Oracle: guardarPrecio calls consultarMarkup; if markup < 0, the modal
// appears and no write fires until the user confirms. Removing either the
// consultarMarkup call or the modal gate makes one of these sub-tests RED.
// ---------------------------------------------------------------------------
describe('CS-4: negative markup confirmation', () => {
  async function renderAndOpenEdit(user, producto) {
    setupApiMocks({ productos: [producto], total: 1 });
    setupApiWithMarkup(-5.0); // negative markup → modal gate

    await act(async () => {
      renderWithRouter(<Productos />);
    });

    await waitFor(() => expect(screen.getByText(producto.descripcion)).toBeInTheDocument());

    // Click price cell to open inline edit
    await act(async () => {
      await user.click(screen.getByText('$100'));
    });

    await waitFor(() => {
      const inputs = document.querySelectorAll('input[inputMode="decimal"], input[inputmode="decimal"]');
      expect(inputs.length).toBeGreaterThan(0);
    });

    // Type a low price that yields negative markup
    const priceInput = document.querySelector('input[inputMode="decimal"], input[inputmode="decimal"]');
    await act(async () => {
      await user.clear(priceInput);
      await user.type(priceInput, '1');
    });

    // Click save — this triggers consultarMarkup which returns markup < 0
    await act(async () => {
      await user.click(screen.getByRole('button', { name: 'Guardar precio' }));
    });

    // Modal must appear — use role heading to disambiguate from the stat card
    // that also contains "Markup Negativo" text.
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /MarkUp Negativo/i })).toBeInTheDocument();
    });
  }

  it('shows modal and holds off write when markup would be negative', async () => {
    const producto = makeProducto({ item_id: 'NM1', precio_lista_ml: 100 });
    const user = userEvent.setup();

    await renderAndOpenEdit(user, producto);

    // Modal is open — heading and confirm button are visible
    expect(screen.getByRole('heading', { name: /MarkUp Negativo/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Guardar de todas formas/i })).toBeInTheDocument();
    // No price write yet
    expect(api.post).not.toHaveBeenCalledWith(
      '/precios/set-rapido',
      expect.anything(),
      expect.anything()
    );
  });

  it('confirm branch: calls /precios/set-rapido after user confirms', async () => {
    const producto = makeProducto({ item_id: 'NM1', precio_lista_ml: 100 });
    const user = userEvent.setup();

    api.post.mockResolvedValue({ data: { precio_lista_ml: 1, markup: -5.0 } });

    await renderAndOpenEdit(user, producto);

    // Click confirm
    await act(async () => {
      await user.click(screen.getByRole('button', { name: /Guardar de todas formas/i }));
    });

    // Write must fire with item_id and precio
    await waitFor(() => {
      expect(api.post).toHaveBeenCalledWith(
        '/precios/set-rapido',
        null,
        expect.objectContaining({
          params: expect.objectContaining({ item_id: 'NM1', precio: 1 }),
        })
      );
    });

    // Modal must close
    expect(screen.queryByText(/Guardar de todas formas/i)).not.toBeInTheDocument();
  });

  it('cancel branch: no write and modal closes', async () => {
    const producto = makeProducto({ item_id: 'NM1', precio_lista_ml: 100 });
    const user = userEvent.setup();

    await renderAndOpenEdit(user, producto);

    // Click the Cancelar button inside the markup modal specifically
    const modalOverlay = document.querySelector('.modal-ban-overlay');
    const cancelarBtn = within(modalOverlay).getByRole('button', { name: /Cancelar/i });
    await act(async () => {
      await user.click(cancelarBtn);
    });

    // Modal closes
    await waitFor(() => {
      expect(screen.queryByText(/Guardar de todas formas/i)).not.toBeInTheDocument();
    });

    // No price write occurred
    expect(api.post).not.toHaveBeenCalledWith(
      '/precios/set-rapido',
      expect.anything(),
      expect.anything()
    );
  });
});

// ---------------------------------------------------------------------------
// CS-5 — Cuota edit + save (real oracle)
//
// Oracle: switching to cuotas view exposes cuota cells. Clicking a cell opens
// an inline input; saving calls guardarCuota → /precios/set-cuota.
// Removing the api.post call in guardarCuota makes this test RED.
// ---------------------------------------------------------------------------
describe('CS-5: cuota edit + save', () => {
  it('clicking cuota cell in cuotas view shows input and save calls /precios/set-cuota', async () => {
    // precio_3_cuotas = 50 → renders "$50" in 3-cuotas column when modoVista='cuotas'
    const producto = makeProducto({ item_id: 'C1', precio_lista_ml: 100, precio_3_cuotas: 50 });
    setupApiMocks({ productos: [producto], total: 1 });
    setupApiWithMarkup(3.0); // positive markup → no modal gate

    api.post.mockResolvedValue({
      data: { precio_3_cuotas: 55, markup_3_cuotas: 3.5 },
    });

    const user = userEvent.setup();

    await act(async () => {
      renderWithRouter(<Productos />);
    });

    await waitFor(() => expect(screen.getByText('Producto Test')).toBeInTheDocument());

    // Switch to cuotas view: button labeled 'Normal' cycles to 'cuotas'
    await act(async () => {
      await user.click(screen.getByRole('button', { name: 'Normal' }));
    });

    // Cuota cell should now show '$50'
    await waitFor(() => {
      expect(screen.getByText('$50')).toBeInTheDocument();
    });

    // Click the cuota value to open inline edit
    await act(async () => {
      await user.click(screen.getByText('$50'));
    });

    await waitFor(() => {
      const inputs = document.querySelectorAll('input[inputMode="decimal"], input[inputmode="decimal"]');
      expect(inputs.length).toBeGreaterThan(0);
    });

    // Type a new cuota value
    const cuotaInput = document.querySelector('input[inputMode="decimal"], input[inputmode="decimal"]');
    await act(async () => {
      await user.clear(cuotaInput);
      await user.type(cuotaInput, '55');
    });

    // Click save (✓ with aria-label="Guardar cuota")
    await act(async () => {
      await user.click(screen.getByRole('button', { name: 'Guardar cuota' }));
    });

    // Assert set-cuota was called with correct params
    await waitFor(() => {
      expect(api.post).toHaveBeenCalledWith(
        '/precios/set-cuota',
        null,
        expect.objectContaining({
          params: expect.objectContaining({
            item_id: 'C1',
            tipo_cuota: '3',
            precio: 55,
          }),
        })
      );
    });
  });
});

// ---------------------------------------------------------------------------
// CS-6a — Rebate toggle (keyboard nav: Enter → active row, then 'r')
//
// Oracle: toggleRebateRapido is keyboard-only. Pressing Enter activates
// navigation (row gets keyboard-row-active class), then 'r' fires the rebate
// patch. Removing the api.patch call in toggleRebateRapido makes this RED.
// ---------------------------------------------------------------------------
describe('CS-6a: rebate toggle (keyboard)', () => {
  it('pressing r in navigation mode fires /productos/:id/rebate with participa_rebate true', async () => {
    const producto = makeProducto({
      item_id: 'R1',
      participa_rebate: false,
      precio_rebate: null,
    });
    setupApiMocks({ productos: [producto], total: 1 });
    api.patch.mockResolvedValue({ data: { precio_rebate: 95, markup_rebate: 3.5 } });

    await act(async () => {
      renderWithRouter(<Productos />);
    });

    await waitFor(() => expect(screen.getByText('Producto Test')).toBeInTheDocument());

    // Activate keyboard navigation with Enter
    await act(async () => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    });

    // Wait until the first row has the active class (modoNavegacion=true took effect)
    await waitFor(() => {
      expect(document.querySelectorAll('tr.keyboard-row-active').length).toBeGreaterThan(0);
    });

    // Press 'r' (lowercase) to toggle rebate on the active row
    await act(async () => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'r', bubbles: true }));
    });

    // api.patch must have been called with participa_rebate: true
    await waitFor(() => {
      expect(api.patch).toHaveBeenCalledWith(
        '/productos/R1/rebate',
        expect.objectContaining({ participa_rebate: true })
      );
    });
  });
});

// ---------------------------------------------------------------------------
// CS-6b — Webtransf toggle (keyboard nav: Enter → active row, then 'w')
//
// Oracle: toggleWebTransfRapido is keyboard-only. Removing api.patch in
// toggleWebTransfRapido makes this test RED.
// ---------------------------------------------------------------------------
describe('CS-6b: webtransf toggle (keyboard)', () => {
  it('pressing w in navigation mode fires /productos/:id/web-transferencia with participa true', async () => {
    const producto = makeProducto({
      item_id: 'W1',
      participa_web_transferencia: false,
      precio_web_transferencia: null,
      porcentaje_markup_web: 8.5,
      preservar_porcentaje_web: true,
    });
    setupApiMocks({ productos: [producto], total: 1 });
    api.patch.mockResolvedValue({ data: { precio_web_transferencia: 106, markup_web_real: 4.0 } });

    await act(async () => {
      renderWithRouter(<Productos />);
    });

    await waitFor(() => expect(screen.getByText('Producto Test')).toBeInTheDocument());

    // Activate keyboard navigation
    await act(async () => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    });

    await waitFor(() => {
      expect(document.querySelectorAll('tr.keyboard-row-active').length).toBeGreaterThan(0);
    });

    // Press 'w' (lowercase) to toggle webtransf
    await act(async () => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'w', bubbles: true }));
    });

    // The endpoint declares plain scalars, so these travel as QUERY PARAMS,
    // not as a JSON body. Pin the exact shape: a body-shaped call used to 422
    // on the required `participa` param and this test never noticed, because it
    // only asserted the second argument.
    await waitFor(() => {
      expect(api.patch).toHaveBeenCalledWith(
        '/productos/W1/web-transferencia',
        null,
        {
          params: {
            participa: true,
            porcentaje_markup: 8.5,
            // The product's existing flag must survive the toggle, not reset.
            preservar_porcentaje: true,
          },
        }
      );
    });

    // Guard against a regression to the old body shape / old param name.
    const [, segundoArg] = api.patch.mock.calls.find(
      ([url]) => url === '/productos/W1/web-transferencia'
    );
    expect(segundoArg).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// CS-7 — Batch selection + color paint (real oracles)
//
// seleccionarTodos oracle: removing setProductosSeleccionados call in
// seleccionarTodos causes row checkboxes to stay unchecked → RED.
//
// pintarLote oracle: removing api.post call in pintarLote makes the
// batch-paint assertion fail → RED.
// ---------------------------------------------------------------------------
describe('CS-7: batch selection + color paint', () => {
  it('seleccionarTodos selects all products and shows selection counter', async () => {
    const items = [
      makeProducto({ item_id: 'B1', descripcion: 'Batch A' }),
      makeProducto({ item_id: 'B2', descripcion: 'Batch B' }),
    ];
    setupApiMocks({ productos: items, total: 2 });

    const user = userEvent.setup();

    await act(async () => {
      renderWithRouter(<Productos />);
    });

    await waitFor(() => {
      expect(screen.getByText('Batch A')).toBeInTheDocument();
      expect(screen.getByText('Batch B')).toBeInTheDocument();
    });

    // Click the header checkbox (select all)
    const headerCheckbox = screen.getByRole('checkbox', {
      name: 'Seleccionar todos los productos',
    });
    await act(async () => {
      await user.click(headerCheckbox);
    });

    // All row checkboxes must be checked
    await waitFor(() => {
      const rowCheckboxes = screen.getAllByRole('checkbox', { name: /Seleccionar producto/ });
      expect(rowCheckboxes.length).toBe(2);
      rowCheckboxes.forEach((cb) => expect(cb).toBeChecked());
    });

    // Selection counter must appear
    expect(screen.getByText(/2 productos seleccionados/)).toBeInTheDocument();
  });

  it('pintarLote fires /productos/actualizar-color-lote with selected ids and color', async () => {
    const items = [
      makeProducto({ item_id: 'L1', descripcion: 'Lote A' }),
      makeProducto({ item_id: 'L2', descripcion: 'Lote B' }),
    ];
    setupApiMocks({ productos: items, total: 2 });
    api.post.mockResolvedValue({ data: {} });

    const user = userEvent.setup();

    await act(async () => {
      renderWithRouter(<Productos />);
    });

    await waitFor(() => {
      expect(screen.getByText('Lote A')).toBeInTheDocument();
    });

    // Select all products
    const headerCheckbox = screen.getByRole('checkbox', {
      name: 'Seleccionar todos los productos',
    });
    await act(async () => {
      await user.click(headerCheckbox);
    });

    // Selection bar must appear with paint buttons
    await waitFor(() => {
      expect(screen.getByText(/2 productos seleccionados/)).toBeInTheDocument();
    });

    // Click the 'Urgente' (rojo) paint button
    await act(async () => {
      await user.click(screen.getByRole('button', { name: 'Pintar lote como Urgente' }));
    });

    // Assert batch paint API was called with both ids and color='rojo'
    await waitFor(() => {
      expect(api.post).toHaveBeenCalledWith(
        '/productos/actualizar-color-lote',
        expect.objectContaining({
          item_ids: expect.arrayContaining(['L1', 'L2']),
          color: 'rojo',
        })
      );
    });
  });
});

// ---------------------------------------------------------------------------
// CS-6c — Out-of-cards toggle -> rebate state cross-write
//
// Oracle: toggleOutOfCardsRapido (keyboard 'o') on a product without out_of_cards
// activates out_of_cards AND opens rebate edit mode (editandoRebate side-effect).
// This cross-write is the coupling that stays INTERNAL to useProductosToggles.
//
// Mutation-verify target: setEditandoRebate(producto.item_id) in toggleOutOfCardsRapido.
// Removing that call: .rebate-edit never renders -> test goes RED.
// ---------------------------------------------------------------------------
describe('CS-6c: out-of-cards toggle -> rebate state cross-write', () => {
  it('pressing o activates out-of-cards AND opens rebate edit mode (internal cross-write)', async () => {
    const producto = makeProducto({
      item_id: 'OC1',
      out_of_cards: false,
      participa_rebate: false,
      porcentaje_rebate: null,
    });
    setupApiMocks({ productos: [producto], total: 1 });
    // api.patch returns valid data for both calls (rebate activation + out-of-cards)
    api.patch.mockResolvedValue({
      data: { out_of_cards: true, precio_rebate: 95, markup_rebate: 3.5 },
    });

    await act(async () => {
      renderWithRouter(<Productos />);
    });

    await waitFor(() => expect(screen.getByText('Producto Test')).toBeInTheDocument());

    // Activate keyboard navigation
    await act(async () => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    });

    await waitFor(() => {
      expect(document.querySelectorAll('tr.keyboard-row-active').length).toBeGreaterThan(0);
    });

    // Press 'o' to trigger toggleOutOfCardsRapido
    await act(async () => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'o', bubbles: true }));
    });

    // Primary assertion: out-of-cards was activated via API
    await waitFor(() => {
      expect(api.patch).toHaveBeenCalledWith(
        '/productos/OC1/out-of-cards',
        expect.objectContaining({ out_of_cards: true })
      );
    });

    // Cross-write oracle: rebate edit mode opened (editandoRebate === 'OC1')
    // If setEditandoRebate is removed from toggleOutOfCardsRapido, this goes RED.
    await waitFor(() => {
      expect(document.querySelector('.rebate-edit')).toBeInTheDocument();
    });
  });
});

// ---------------------------------------------------------------------------
// CS-8 — Keyboard navigation smoke test
//
// Oracle: pressing Enter activates modoNavegacion (tr.keyboard-row-active
// appears), ArrowDown moves the active row, and pressing Enter again in nav
// mode triggers iniciarEdicionDesdeTeclado (inline edit input appears).
//
// Mutation-verify target: Enter handler in the main keyboard useEffect.
// No-op-ing the Enter activation branch → tr.keyboard-row-active never
// renders → test goes RED.  Restoring → GREEN.
// ---------------------------------------------------------------------------
describe('CS-8: keyboard navigation smoke', () => {
  it('Enter activates nav mode, ArrowDown moves row, Enter in nav triggers inline edit', async () => {
    const p1 = makeProducto({ item_id: 'KB1', descripcion: 'Producto KB1', precio_lista_ml: 100 });
    const p2 = makeProducto({ item_id: 'KB2', descripcion: 'Producto KB2', precio_lista_ml: 200 });
    setupApiMocks({ productos: [p1, p2], total: 2 });
    // guardarPrecio / inline-edit path uses api.patch
    api.patch.mockResolvedValue({ data: {} });

    await act(async () => {
      renderWithRouter(<Productos />);
    });

    // Wait for rows to render
    await waitFor(() => expect(screen.getByText('Producto KB1')).toBeInTheDocument());

    // --- Step 1: Enter activates modoNavegacion ---
    await act(async () => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    });

    // tr.keyboard-row-active must appear (row 0 is active)
    await waitFor(() => {
      expect(document.querySelectorAll('tr.keyboard-row-active').length).toBeGreaterThan(0);
    });

    // --- Step 2: ArrowDown moves active row ---
    await act(async () => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
    });

    // After ArrowDown celdaActiva.rowIndex must be 1, not still 0.
    // Assert the ONLY keyboard-row-active tr contains KB2 text (proves the move —
    // if ArrowDown is a no-op the active row still shows KB1 and this fails RED).
    await waitFor(() => {
      const activeRows = document.querySelectorAll('tr.keyboard-row-active');
      expect(activeRows.length).toBe(1);
      expect(activeRows[0].textContent).toContain('Producto KB2');
    });

    // --- Step 3: Space triggers iniciarEdicionDesdeTeclado (precio_clasica col) ---
    await act(async () => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: ' ', bubbles: true }));
    });

    // inline-edit input must appear (precio clasica edit mode)
    await waitFor(() => {
      expect(document.querySelector('.inline-edit')).toBeInTheDocument();
    });
  });
});

// ---------------------------------------------------------------------------
// CS-9 — productos-promociones-ui (FE-B): L1 expansion + keyboard nav coexistence
//
// Oracle: expanding a product row's toggle mounts <ProductoMLAsPanel> (lazy
// fetch via productosAPI.getProductoMercadolibre) inside a `data-detail-row`
// <tr>, and the main product rows keep their `data-nav-row` contract so
// keyboard navigation is unaffected by the inserted detail row.
// ---------------------------------------------------------------------------
describe('CS-9: productos-promociones-ui FE-B — L1 panel expansion + keyboard nav', () => {
  it('expanding a product row shows the MLAs panel', async () => {
    const p1 = makeProducto({ item_id: 'EXP1', descripcion: 'Producto EXP1' });
    setupApiMocks({ productos: [p1], total: 1 });
    productosAPI.getProductoTree.mockResolvedValue({
      data: {
        item_id: 'EXP1',
        tree: {
          level: 0,
          kind: 'producto',
          label: 'Producto',
          children: [{ level: 1, kind: 'publicacion', mla: 'MLA999', label: 'MLA999', matches_filter: true, children: [] }],
        },
        skipped_anomalous_edges: 0,
        skipped_edges: [],
      },
    });

    await act(async () => {
      renderWithRouter(<Productos />);
    });

    await waitFor(() => expect(screen.getByText('Producto EXP1')).toBeInTheDocument());

    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: /expandir publicaciones de/i }));

    await waitFor(() => expect(screen.getByText('MLA999')).toBeInTheDocument());
    expect(productosAPI.getProductoTree).toHaveBeenCalledWith('EXP1', {});

    const detailRow = document.querySelector('tr[data-detail-row]');
    expect(detailRow).toBeInTheDocument();
    expect(detailRow.textContent).toContain('MLA999');
  });

  it('gives the product row the sticky class only while its tree is expanded', async () => {
    const p1 = makeProducto({ item_id: 'STICKY1', descripcion: 'Producto STICKY1' });
    setupApiMocks({ productos: [p1], total: 1 });
    productosAPI.getProductoTree.mockResolvedValue({
      data: { item_id: 'STICKY1', tree: { level: 0, kind: 'producto', label: 'Producto', children: [] }, skipped_anomalous_edges: 0, skipped_edges: [] },
    });

    await act(async () => {
      renderWithRouter(<Productos />);
    });

    await waitFor(() => expect(screen.getByText('Producto STICKY1')).toBeInTheDocument());

    const productRow = document.querySelector('tr[data-nav-row="0"]');
    expect(productRow.className).not.toContain('producto-row-sticky');

    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: /expandir publicaciones de/i }));

    await waitFor(() => expect(productRow.className).toContain('producto-row-sticky'));

    await user.click(screen.getByRole('button', { name: /colapsar publicaciones de/i }));

    await waitFor(() => expect(productRow.className).not.toContain('producto-row-sticky'));
  });

  it('keyboard nav still targets the correct main row when a detail row is present', async () => {
    const p1 = makeProducto({ item_id: 'NAV1', descripcion: 'Producto NAV1' });
    const p2 = makeProducto({ item_id: 'NAV2', descripcion: 'Producto NAV2' });
    setupApiMocks({ productos: [p1, p2], total: 2 });
    productosAPI.getProductoTree.mockResolvedValue({
      data: { item_id: 'NAV1', tree: { level: 0, kind: 'producto', label: 'Producto', children: [] }, skipped_anomalous_edges: 0, skipped_edges: [] },
    });

    await act(async () => {
      renderWithRouter(<Productos />);
    });

    await waitFor(() => expect(screen.getByText('Producto NAV1')).toBeInTheDocument());

    // Expand the first product row (inserts a data-detail-row <tr> above row 1).
    const user = userEvent.setup();
    await user.click(screen.getAllByRole('button', { name: /expandir publicaciones de/i })[0]);
    await waitFor(() => expect(screen.getByText(/sin publicaciones/i)).toBeInTheDocument());

    // Main rows keep their data-nav-row indices regardless of the inserted detail row.
    const navRows = document.querySelectorAll('tr[data-nav-row]');
    expect(navRows.length).toBe(2);
    expect(navRows[0].getAttribute('data-nav-row')).toBe('0');
    expect(navRows[1].getAttribute('data-nav-row')).toBe('1');

    // Enter activates nav mode (row 0 active), ArrowDown moves to row 1 (NAV2).
    await act(async () => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    });
    await waitFor(() => {
      expect(document.querySelectorAll('tr.keyboard-row-active').length).toBeGreaterThan(0);
    });

    await act(async () => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
    });

    await waitFor(() => {
      const activeRows = document.querySelectorAll('tr.keyboard-row-active');
      expect(activeRows.length).toBe(1);
      expect(activeRows[0].textContent).toContain('Producto NAV2');
    });
  });
});

// ---------------------------------------------------------------------------
// CS-10 — productos-list-promo-filter (FE): promo type/status filter control
//
// Oracle: the "Avanzados" panel exposes a promo-type multi-select (chips,
// shared PROMO_TYPES) + a disponible/aplicada mode toggle. Selecting a chip
// triggers a reload with promo_tipos + default promo_estado=disponible;
// combining with an existing filter (marcas) keeps both active.
// ---------------------------------------------------------------------------
describe('CS-10: promo type/status filter control', () => {
  it('selecting a promo type chip reloads with promo_tipos + default promo_estado', async () => {
    setupApiMocks({ productos: [makeProducto()], total: 1 });

    const user = userEvent.setup();

    await act(async () => {
      renderWithRouter(<Productos />);
    });

    await waitFor(() => expect(screen.getByText('Producto Test')).toBeInTheDocument());

    // Open the "Avanzados" panel
    await act(async () => {
      await user.click(screen.getByRole('button', { name: /avanzados/i }));
    });

    const smartChip = await within(getPromoFilterContainer()).findByRole('button', { name: /^smart$/i });
    await act(async () => {
      await user.click(smartChip);
    });

    await waitFor(() => {
      const calls = productosAPI.listar.mock.calls;
      const hasPromoParams = calls.some(
        (call) => call[0] && call[0].promo_tipos === 'SMART' && call[0].promo_estado === 'disponible'
      );
      expect(hasPromoParams).toBe(true);
    });
  });

  it('is combinable with an existing filter (marcas via URL) — both params sent together', async () => {
    setupApiMocks({ productos: [makeProducto({ marca: 'BRAND_X' })], total: 1 });

    const user = userEvent.setup();

    await act(async () => {
      renderWithRouter(<Productos />, { initialEntries: ['/?marcas=BRAND_X'] });
    });

    await waitFor(() => expect(screen.getByText('Producto Test')).toBeInTheDocument());

    await act(async () => {
      await user.click(screen.getByRole('button', { name: /avanzados/i }));
    });

    const dealChip = await within(getPromoFilterContainer()).findByRole('button', { name: /^deal$/i });
    await act(async () => {
      await user.click(dealChip);
    });

    await waitFor(() => {
      const calls = productosAPI.listar.mock.calls;
      const hasCombinedParams = calls.some(
        (call) => call[0] && call[0].marcas && call[0].marcas.includes('BRAND_X') && call[0].promo_tipos === 'DEAL'
      );
      expect(hasCombinedParams).toBe(true);
    });
  });

  it('toggling the mode select to aplicada sends promo_estado=aplicada', async () => {
    setupApiMocks({ productos: [makeProducto()], total: 1 });

    const user = userEvent.setup();

    await act(async () => {
      renderWithRouter(<Productos />);
    });

    await waitFor(() => expect(screen.getByText('Producto Test')).toBeInTheDocument());

    await act(async () => {
      await user.click(screen.getByRole('button', { name: /avanzados/i }));
    });

    const smartChip = await within(getPromoFilterContainer()).findByRole('button', { name: /^smart$/i });
    await act(async () => {
      await user.click(smartChip);
    });

    const modeSelect = screen.getByLabelText(/estado de promo/i);
    await act(async () => {
      await user.selectOptions(modeSelect, 'aplicada');
    });

    await waitFor(() => {
      const calls = productosAPI.listar.mock.calls;
      const hasAplicada = calls.some(
        (call) => call[0] && call[0].promo_tipos === 'SMART' && call[0].promo_estado === 'aplicada'
      );
      expect(hasAplicada).toBe(true);
    });
  });
});

// ---------------------------------------------------------------------------
// Acciones masivas — open/cancel must not reload listing (scope wiring smoke)
// ---------------------------------------------------------------------------
describe('Acciones masivas open/cancel preserves Total/listar sync', () => {
  it('open then cancel does not call listar/stats again and keeps filtered Total', async () => {
    setupApiMocks({
      productos: [makeProducto({ item_id: 'F1', descripcion: 'Filtrado Uno' })],
      total: 18,
    });
    productosAPI.statsDinamicos.mockResolvedValue({
      data: { total_productos: 18 },
    });

    const user = userEvent.setup();

    await act(async () => {
      renderWithRouter(<Productos />);
    });

    await waitFor(() => {
      expect(screen.getByText('Filtrado Uno')).toBeInTheDocument();
    });
    await waitFor(() => {
      expect(screen.getByText('18')).toBeInTheDocument();
    });

    const listarAfterMount = productosAPI.listar.mock.calls.length;
    const statsAfterMount = productosAPI.statsDinamicos.mock.calls.length;

    await act(async () => {
      await user.click(screen.getByRole('button', { name: /Acciones masivas/i }));
    });

    expect(
      await screen.findByText(/Acciones masivas — 18 productos/i),
    ).toBeInTheDocument();

    await act(async () => {
      await user.click(screen.getByRole('button', { name: /^Cancelar$/i }));
    });

    await waitFor(() => {
      expect(screen.queryByText(/Acciones masivas — 18 productos/i)).not.toBeInTheDocument();
    });

    expect(productosAPI.listar.mock.calls.length).toBe(listarAfterMount);
    expect(productosAPI.statsDinamicos.mock.calls.length).toBe(statsAfterMount);
    expect(screen.getByText('Filtrado Uno')).toBeInTheDocument();
    expect(screen.getByText('18')).toBeInTheDocument();
  });
});

describe('CS-11: official store filter options come from the admin-managed list', () => {
  it('offers the active stores by name in `orden` and sends the raw id', async () => {
    resetTiendasOficiales(); // earlier tests already loaded the shared list (empty)
    setupApiMocks({ productos: [makeProducto()], total: 1 });
    const base = api.get.getMockImplementation();
    api.get.mockImplementation((url, ...rest) => {
      if (url === '/tiendas-oficiales') {
        return Promise.resolve({
          data: [
            { store_id: 2645, nombre: 'Apagada', clave: 'tplink', orden: 0, activa: false },
            { store_id: 471846, nombre: 'Apagada nueva', clave: 'tplink', orden: 3, activa: true },
            { store_id: 144, nombre: 'Segunda', clave: null, orden: 2, activa: true },
            { store_id: 57997, nombre: 'Primera', clave: null, orden: 1, activa: true },
          ],
        });
      }
      return base(url, ...rest);
    });
    const user = userEvent.setup();

    await act(async () => {
      renderWithRouter(<Productos />);
    });
    await waitFor(() => expect(screen.getByText('Producto Test')).toBeInTheDocument());
    await act(async () => {
      await user.click(screen.getByRole('button', { name: /avanzados/i }));
    });

    const select = screen.getByText('🏪 Tienda Oficial').closest('.filter-item').querySelector('select');
    await waitFor(() =>
      expect([...select.options].map((o) => o.textContent.trim())).toEqual(['Todas', 'Primera', 'Segunda', 'Apagada nueva']),
    );
    expect([...select.options].map((o) => o.value)).toEqual(['todos', '57997', '144', '2645,471846']);
  });
});

describe('CS-12: legacy single-id URL of a grouped store', () => {
  it('shows the group option selected and re-selecting sends the whole group', async () => {
    resetTiendasOficiales();
    setupApiMocks({ productos: [makeProducto()], total: 1 });
    const base = api.get.getMockImplementation();
    api.get.mockImplementation((url, ...rest) =>
      url === '/tiendas-oficiales'
        ? Promise.resolve({
            data: [
              { store_id: 2645, nombre: 'TP-Link vieja', clave: 'tplink', orden: 1, activa: false },
              { store_id: 471846, nombre: 'TP-Link', clave: 'tplink', orden: 2, activa: true },
            ],
          })
        : base(url, ...rest),
    );
    const user = userEvent.setup();

    await act(async () => {
      renderWithRouter(<Productos />, { initialEntries: ['/?tienda_oficial=2645'] });
    });
    await waitFor(() => expect(screen.getByText('Producto Test')).toBeInTheDocument());
    await act(async () => {
      await user.click(screen.getByRole('button', { name: /avanzados/i }));
    });

    const select = screen.getByText('🏪 Tienda Oficial').closest('.filter-item').querySelector('select');
    await waitFor(() => expect(select.value).toBe('2645,471846'));
    // What the select shows is what is APPLIED: the state is normalized to the
    // group, so the listing asks for both ids.
    await waitFor(() => {
      const last = productosAPI.listar.mock.calls.at(-1)[0];
      expect(last.tienda_oficial).toBe('2645,471846');
    });
  });
});


// ---------------------------------------------------------------------------
// CS-13 — sell in / sell out companion lines (sell-in-sell-out T10)
// ---------------------------------------------------------------------------
describe('CS-13: sell in / sell out companion lines', () => {
  it('shows the markup with sell out and no cost with sell in for a row with sell_in_out', async () => {
    setupApiMocks({
      productos: [
        makeProducto({
          sell_in_out: {
            // An older payload's sell in (costo SI T5 PR B): never rendered, the cost stays alone.
            sell_in: {
              compra_item_id: 7,
              descuento_unit: 150,
              costo: 850.5,
              unidades_restantes: 12,
              moneda_costo: 'USD',
              costo_moneda: 8.5007,
              descuento_unit_moneda: 1.4993,
            },
            sell_out: { monto_unit: 40, campana_ids: [3] },
            markups_sell_in: { clasica: 20.5 },
            markups_sell_in_out: { clasica: 25.25 },
          },
        }),
      ],
      total: 1,
    });

    await act(async () => {
      renderWithRouter(<Productos />);
    });

    await waitFor(() => expect(screen.getByText('Producto Test')).toBeInTheDocument());
    expect(screen.getByText('USD $10.00').textContent).toBe('USD $10.00'); // the cost alone, one line (S10b)
    expect(screen.queryByText(/c\/ sell in/)).not.toBeInTheDocument(); // no cost nor markup c/ sell in
    expect(screen.getByText('c/ SO: 25,25 %')).toBeInTheDocument();
  });

  it('a priced product without a cost reads "—" for its markup, never a figure, and no offset markup (§7, FE3)', async () => {
    setupApiMocks({
      productos: [makeProducto({ costo: 0, costo_ars: null, costo_si: null, markup: null, markup_clasica: null })],
      total: 1,
    });
    await act(async () => {
      renderWithRouter(<Productos />);
    });
    await waitFor(() => expect(screen.getByText('Producto Test')).toBeInTheDocument());
    const precio = screen.getByText('$100').closest('td');
    const sinMarkup = within(precio).getByText('—');
    expect(sinMarkup).toHaveAttribute('title', 'Sin costo en pesos: no se calcula el markup');
    expect(precio).not.toHaveTextContent('%');
    expect(precio).not.toHaveTextContent('→');
  });

  it('shows the costo SI in its own column right after the list cost, and sorts by it (S13 two columns)', async () => {
    setupApiMocks({
      productos: [
        makeProducto({
          costo_si: { costo: 8.5, moneda: 'USD', fuente: 'costo_si', desde: '2026-11-02', tipo_cambio: 1000, tipo_cambio_fecha: '2026-11-20', costo_ars: 8500 },
        }),
      ],
      total: 1,
    });

    await act(async () => {
      renderWithRouter(<Productos />);
    });

    await waitFor(() => expect(screen.getByText('Producto Test')).toBeInTheDocument());
    const headers = screen.getAllByRole('columnheader').map((th) => th.textContent.trim());
    expect(headers[headers.findIndex((h) => h.startsWith('Costo')) + 1]).toMatch(/^Costo SI/);
    const celda = screen.getByText('USD $8.50');
    expect(celda.getAttribute('title')).toBe('Costo SI desde 02/11/26\nEn pesos: ARS $8500.00 (TC 1000 del 20/11/26)');
    // The list cost stays in its own column, unchanged.
    expect(screen.getByText('USD $10.00')).toBeInTheDocument();

    productosAPI.listar.mockClear();
    await act(async () => {
      screen.getByRole('columnheader', { name: /^Costo SI/ }).click();
    });
    await waitFor(() => expect(productosAPI.listar).toHaveBeenCalled());
    expect(productosAPI.listar.mock.calls.at(-1)[0]).toMatchObject({ orden_campos: 'costo_si', orden_direcciones: 'asc' });
  });

  it('renders a row without sell_in_out as before, with no sell in / sell out line', async () => {
    setupApiMocks({ productos: [makeProducto({ sell_in_out: null })], total: 1 });

    await act(async () => {
      renderWithRouter(<Productos />);
    });

    await waitFor(() => expect(screen.getByText('Producto Test')).toBeInTheDocument());
    expect(screen.getByText(/USD \$10\.00/)).toBeInTheDocument();
    expect(screen.queryByText(/c\/ sell (in|out)/)).toBeNull();
    expect(document.querySelector('.sell-in-out-line')).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// Per-product instalment config: a saved 0 extra markup is a value, not "use
// the global one". The modal must show it and send it back unchanged.
// ---------------------------------------------------------------------------
describe('per-product instalment config', () => {
  it('shows a saved 0 extra markup as 0 and saves it back as 0, not null', async () => {
    const producto = makeProducto({ item_id: 'Z1', markup_adicional_cuotas_custom: 0, markup_adicional_cuotas_pvp_custom: 0 });
    setupApiMocks({ productos: [producto], total: 1 });
    api.patch.mockResolvedValue({ data: { markup_adicional_cuotas_custom: 0, markup_adicional_cuotas_pvp_custom: 0 } });
    const user = userEvent.setup();

    await act(async () => {
      renderWithRouter(<Productos />);
    });
    await waitFor(() => expect(screen.getByText('Producto Test')).toBeInTheDocument());

    await act(async () => {
      await user.click(screen.getByRole('button', { name: 'Configuración de cuotas' }));
    });

    expect(screen.getByPlaceholderText('Dejar vacío para usar configuración global')).toHaveValue(0);

    await act(async () => {
      await user.click(screen.getByRole('button', { name: 'Guardar' }));
    });

    await waitFor(() => {
      expect(api.patch).toHaveBeenCalledWith(
        '/productos/Z1/config-cuotas',
        expect.objectContaining({ markup_adicional_cuotas_custom: 0, markup_adicional_cuotas_pvp_custom: 0 }),
      );
    });
  });
});
