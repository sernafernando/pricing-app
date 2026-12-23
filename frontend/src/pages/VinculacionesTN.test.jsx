/**
 * "Vinculaciones TN" (odd/tasks/tn-vinculaciones.md T4: S3 tabs and actions, S4 permission gating). The API module is
 * mocked; each test drives the page through what a user sees and clicks.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useLocation } from 'react-router-dom';
import { renderWithRouter } from '../test/renderWithRouter';
import { vinculacionesTNAPI } from '../services/vinculacionesTNAPI';
import { pedidosAPI } from '../components/vinculacionesTN/pedidosApi';
import { formatPrecio } from '../components/vinculacionesTN/vinculacionesFormat';
import VinculacionesTN from './VinculacionesTN';

vi.mock('../services/vinculacionesTNAPI', () => ({
  vinculacionesTNAPI: {
    resumen: vi.fn(),
    listar: vi.fn(),
    buscarItems: vi.fn(),
    historial: vi.fn(),
    releerGbp: vi.fn(),
    confirmarGbp: vi.fn(),
    cambiar: vi.fn(),
    noVincular: vi.fn(),
    marcarDuda: vi.fn(),
    vincularProducto: vi.fn(),
    tnEnVivo: vi.fn(),
    piloto: vi.fn(),
    empujarAhora: vi.fn(),
    empujarVarios: vi.fn(),
  },
}));

vi.mock('../components/vinculacionesTN/pedidosApi', () => ({
  pedidosAPI: { resumen: vi.fn(), listar: vi.fn(), detalle: vi.fn() },
}));

const mockTienePermiso = vi.fn();
vi.mock('../components/vinculacionesTN/envioGbpApi', () => ({
  envioGbpAPI: {
    estado: vi.fn(() => new Promise(() => {})),
    guardar: vi.fn(),
    cambios: vi.fn(() => Promise.resolve({ data: [] })),
    comparacion: vi.fn(),
  },
}));

vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: (codigo) => mockTienePermiso(codigo), cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

const api = vinculacionesTNAPI;
const item = (item_id, codigo, descripcion) => ({ item_id, codigo, descripcion });
const ACER = item(3003, '4711474202819', 'Acer PM161Q (ERP)');
const OTRO = item(3095, '4711474202819-B', 'Monitor Acer PM161Q usado');

const fila = (over = {}) => ({
  tn_variant_id: 111,
  tn_product_id: 10,
  producto_nombre: 'Monitor Acer PM161Q',
  variant_sku: '4711474202819',
  published: true,
  activo: true,
  precio_tn: '237252.07',
  precio_promocional_tn: null,
  item: ACER,
  origen: 'gbp',
  estado: 'duda',
  motivo_estado: 'ean_ambiguo',
  gbp_item: ACER,
  sku_item: null,
  candidatos_ean: [ACER, OTRO],
  en_piloto: false,
  gbp_last_price: '0',
  gbp_last_promo: '0',
  gbp_last_stock: '0',
  gbp_last_update: '2025-07-02T10:00:00',
  motivo: null,
  updated_by: null,
  updated_at: null,
  ...over,
});

const pagina = (filas) => ({ data: { filas, total: filas.length, page: 1, page_size: 50 } });

const RESUMEN = {
  por_estado: { ok: 1420, duda: 13, falla_gbp: 92, sin_vincular: 36, no_vincular: 8 },
  en_piloto: 3,
  gbp_leido_el: '2026-12-16T10:30:00',
};

const PEDIDOS_RESUMEN = {
  counts: { diff: 2, match: 40, review: 3, gbp_missing: 1, pending: 4 },
  by_area: { 10: 6, 20: 44 },
  st_id_by_payment_kind: [
    { payment_kind: 'mp_credit_card', gbp_st_id: 26, orders: 24 },
    { payment_kind: 'transfer', gbp_st_id: 26, orders: 40 },
    { payment_kind: 'transfer', gbp_st_id: 19, orders: 16 },
  ],
};

const pedido = (over = {}) => ({
  tn_order_id: 2153740153,
  number: 1001,
  tn_created_at: '2026-12-21T14:55:00Z',
  status: 'open',
  payment_status: 'paid',
  total: '1210.00',
  state: 'built',
  review_reasons: [],
  payment_kind: 'mp_credit_card',
  target_ssos_id: 20,
  comparison_status: 'diff',
  unexplained: ['seller'],
  gbp_soh_id: 7001,
  gbp_bra_id: 45,
  would_actions: [],
  built_at: '2026-12-21T15:00:00Z',
  compared_at: '2026-12-21T15:00:00Z',
  ...over,
});

const DETALLE = {
  ...pedido(),
  payload: {},
  error: null,
  comparison: {
    fields: {
      seller: { ours: 5, gbp: 9, equal: false, expected: false },
      ssos_id: { ours: 10, gbp: 5, equal: false, expected: true },
      branch: { ours: 45, gbp: 45, equal: true, expected: false },
      lines: {
        ours: [{ item_id: 10, qty: 2, price: '1000.00' }],
        gbp: [{ item_id: 10, qty: 2, price: '1000.00' }],
        equal: true,
        expected: false,
      },
      shipping: { ours: '1000.00', gbp: null, equal: false, expected: false },
      payment_discount: { ours: '-100.00', gbp: '-100.00', equal: true, expected: false },
      discounts: {
        ours: { gateway: '121.00', coupon: '0.00', promotional: '0.00' },
        gbp: { soh_discount: '0.00', lines_without_item: [] },
        equal: null,
        expected: false,
        informational: true,
      },
    },
    context: { gbp_created_at: '2026-12-21T14:56:00-03:00', paid_before_gbp_created: false },
  },
};

let pedidosPorFiltro;
let filasPorEstado;

beforeEach(() => {
  vi.clearAllMocks();
  mockTienePermiso.mockReturnValue(true);
  filasPorEstado = {
    duda: [fila()],
    falla_gbp: [
      fila({ tn_variant_id: 222, estado: 'falla_gbp', motivo_estado: 'ultimos_en_cero', producto_nombre: 'Glc-Plug RJ45 x50' }),
      fila({ tn_variant_id: 333, estado: 'falla_gbp', motivo_estado: 'ultimos_en_cero', en_piloto: true, producto_nombre: 'Lexar 16GB DDR5' }),
    ],
    sin_vincular: [
      fila({ tn_variant_id: 401, tn_product_id: 20, producto_nombre: 'HP 250 G10', variant_sku: 'oculto', estado: 'sin_vincular', motivo_estado: null, item: null, gbp_item: null, origen: 'sku', candidatos_ean: [] }),
      fila({ tn_variant_id: 402, tn_product_id: 20, producto_nombre: 'HP 250 G10', variant_sku: 'OCULTO', estado: 'sin_vincular', motivo_estado: null, item: null, gbp_item: null, origen: 'sku', candidatos_ean: [], sku_item: item(4750, '199642897625', 'HP Victus') }),
      fila({ tn_variant_id: 501, tn_product_id: 30, producto_nombre: 'Lenovo V15 G5', variant_sku: 'oculto', estado: 'sin_vincular', motivo_estado: null, item: null, gbp_item: null, origen: 'sku', candidatos_ean: [] }),
    ],
    ok: [fila({ tn_variant_id: 600, estado: 'ok', motivo_estado: null, origen: 'manual', producto_nombre: 'Gneiss W2020A' })],
    no_vincular: [fila({ tn_variant_id: 700, estado: 'no_vincular', motivo_estado: null, item: null, origen: 'manual', producto_nombre: 'Combo Xerox' })],
  };
  pedidosPorFiltro = {
    diff: [pedido()],
    review: [
      pedido({
        tn_order_id: 2153740200,
        number: 1002,
        state: 'review',
        review_reasons: ['item_link_duda'],
        comparison_status: 'pending',
        unexplained: [],
        gbp_soh_id: null,
        target_ssos_id: 10,
        payment_status: 'pending',
      }),
    ],
    gbp_missing: [pedido({ tn_order_id: 2153740300, number: 1003, comparison_status: 'gbp_missing', unexplained: [], gbp_soh_id: null })],
    match: [
      pedido({
        tn_order_id: 2153740400,
        number: 1004,
        status: 'cancelled',
        state: 'skipped',
        review_reasons: ['cancelled_in_tn'],
        comparison_status: 'match',
        unexplained: [],
        target_ssos_id: null,
        would_actions: [{ action: 'cancel', gbp_ssos_id: 5 }],
      }),
    ],
    undefined: [pedido(), pedido({ tn_order_id: 2153740200, number: 1002 })],
  };
  api.resumen.mockResolvedValue({ data: RESUMEN });
  api.listar.mockImplementation(({ estado }) => Promise.resolve(pagina(filasPorEstado[estado] ?? [])));
  api.historial.mockResolvedValue({ data: [] });
  pedidosAPI.resumen.mockResolvedValue({ data: PEDIDOS_RESUMEN });
  pedidosAPI.listar.mockImplementation(({ status }) =>
    Promise.resolve({ data: { rows: pedidosPorFiltro[status] ?? [], total: (pedidosPorFiltro[status] ?? []).length, page: 1, page_size: 50 } }),
  );
  pedidosAPI.detalle.mockResolvedValue({ data: DETALLE });
});

function Ubicacion() {
  const { search } = useLocation();
  return <output data-testid="ubicacion">{search}</output>;
}

const renderPagina = (entrada = '/tienda-nube/vinculaciones') =>
  renderWithRouter(
    <>
      <VinculacionesTN />
      <Ubicacion />
    </>,
    { initialEntries: [entrada] },
  );

const estadosListados = () => api.listar.mock.calls.map(([params]) => params.estado);
const tabTexto = (tab) => tab.textContent.replace(/\s+/g, ' ').trim();
const sinPermisos = (...faltan) => mockTienePermiso.mockImplementation((codigo) => !faltan.includes(codigo));

describe('VinculacionesTN — tabs and header', () => {
  it('shows the five tabs with their counts (Pedidos counts the orders with differences) and opens Dudas', async () => {
    renderPagina();

    await waitFor(() =>
      expect(screen.getAllByRole('tab').map(tabTexto)).toEqual([
        'Dudas · 13',
        'Fallan en GBP · 92',
        'Sin vincular · 36',
        'Vinculados OK · 1.420',
        'Pedidos · 2',
      ]),
    );
    expect(pedidosAPI.listar).not.toHaveBeenCalled();
    expect(screen.getByRole('tab', { name: /Dudas/ })).toHaveAttribute('aria-selected', 'true');
    expect(await screen.findByText(/GBP leído el/)).toBeInTheDocument();
    expect(screen.getByText(/En piloto: 3/)).toBeInTheDocument();
    await waitFor(() => expect(estadosListados()).toEqual(['duda']));
  });

  it('a tab switch keeps the tab in the URL and lists that state', async () => {
    const user = userEvent.setup();
    renderPagina();
    await screen.findByText('Monitor Acer PM161Q');

    await user.click(screen.getByRole('tab', { name: /Fallan en GBP/ }));

    expect(screen.getByRole('tab', { name: /Fallan en GBP/ })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByTestId('ubicacion')).toHaveTextContent('?tab=fallan-gbp');
    await waitFor(() => expect(estadosListados().at(-1)).toBe('falla_gbp'));
    expect(await screen.findByText('Glc-Plug RJ45 x50')).toBeInTheDocument();
  });

  it('a link with the tab opens it', async () => {
    renderPagina('/tienda-nube/vinculaciones?tab=sin-vincular');
    expect(await screen.findByRole('tab', { name: /Sin vincular/ })).toHaveAttribute('aria-selected', 'true');
    await waitFor(() => expect(estadosListados()).toEqual(['sin_vincular']));
  });

  it('shows the machine reason as Spanish text', async () => {
    renderPagina();
    expect(await screen.findByText('El EAN coincide con más de un ítem')).toBeInTheDocument();
  });

  it('opens a row history from the audit', async () => {
    const user = userEvent.setup();
    api.historial.mockResolvedValue({
      data: [
        {
          id: 1,
          fecha: '2026-12-16T11:00:00',
          tipo_accion: 'tn_vinculo_cambiado',
          usuario: 'Ana',
          item_id: 3095,
          valores_anteriores: { item_id: 3003, origen: 'gbp', estado: 'duda', en_piloto: false },
          valores_nuevos: { item_id: 3095, origen: 'manual', estado: 'ok', en_piloto: false },
          comentario: 'Es el usado',
        },
      ],
    });
    renderPagina();

    await user.click(await screen.findByRole('button', { name: 'Historial de la variante 111' }));

    expect(api.historial).toHaveBeenCalledWith(111);
    expect(await screen.findByText(/Es el usado/)).toBeInTheDocument();
    expect(screen.getByText(/Cambió el ítem/)).toBeInTheDocument();
    expect(screen.getByText(/Ítem 3003 → 3095/)).toBeInTheDocument();
  });
});

describe('VinculacionesTN — Releer GBP', () => {
  it('rereads GBP, disabled while it runs, and shows the count per state', async () => {
    const user = userEvent.setup();
    let resolver;
    api.releerGbp.mockReturnValue(new Promise((resolve) => { resolver = resolve; }));
    renderPagina();
    await screen.findByText('Monitor Acer PM161Q');

    await user.click(screen.getByRole('button', { name: 'Releer GBP' }));
    expect(screen.getByRole('button', { name: /Leyendo GBP/ })).toBeDisabled();
    resolver({ data: { por_estado: { ok: 1421, duda: 12, falla_gbp: 92, sin_vincular: 36, no_vincular: 8 }, relaciones: 1569 } });

    expect(await screen.findByText(/GBP releído: 1569 vínculos/)).toHaveTextContent(
      'GBP releído: 1569 vínculos · Dudas 12 · Fallan en GBP 92 · Sin vincular 36 · Vinculados OK 1.421 · No vincular 8',
    );
    await waitFor(() => expect(api.resumen).toHaveBeenCalledTimes(2));
  });

  it("shows the API's message when GBP fails", async () => {
    const user = userEvent.setup();
    api.releerGbp.mockRejectedValue({ response: { status: 502, data: { detail: 'No se pudo leer GBP. Probá de nuevo en un rato.' } } });
    renderPagina();

    await user.click(await screen.findByRole('button', { name: 'Releer GBP' }));

    expect(await screen.findByText('No se pudo leer GBP. Probá de nuevo en un rato.')).toBeInTheDocument();
  });
});

describe('VinculacionesTN — permissions', () => {
  it('without tn.vinculaciones.corregir shows no correction and no Releer GBP', async () => {
    sinPermisos('tn.vinculaciones.corregir');
    renderPagina();
    await screen.findByText('Monitor Acer PM161Q');

    expect(screen.queryByRole('button', { name: /Confirmar GBP/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Cambiar a/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /No vincular/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Releer GBP' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Historial de la variante 111' })).toBeInTheDocument();
  });

  it('without admin.gestionar_tn_publicacion shows no pilot or push action, but the live read', async () => {
    sinPermisos('admin.gestionar_tn_publicacion');
    renderPagina('/tienda-nube/vinculaciones?tab=fallan-gbp');
    await screen.findByText('Glc-Plug RJ45 x50');

    expect(screen.queryByRole('button', { name: /Incluir en piloto/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Sacar del piloto/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Empujar ahora/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Ver en Tienda Nube la variante 222' })).toBeInTheDocument();
  });

  it('without tn.vinculaciones.ver shows nothing but a notice', () => {
    sinPermisos('tn.vinculaciones.ver');
    renderPagina();
    expect(screen.getByText(/No tenés permiso para ver las vinculaciones/)).toBeInTheDocument();
    expect(api.listar).not.toHaveBeenCalled();
  });
});

describe('VinculacionesTN — Dudas', () => {
  it('Confirmar GBP sends the optional reason, then reads the tab and the counts again', async () => {
    const user = userEvent.setup();
    api.confirmarGbp.mockResolvedValue({ data: fila({ estado: 'ok' }) });
    renderPagina();

    await user.click(await screen.findByRole('button', { name: 'Confirmar GBP en la variante 111' }));
    await user.click(screen.getByRole('button', { name: 'Confirmar' }));

    expect(api.confirmarGbp).toHaveBeenCalledWith(111, '');
    expect(await screen.findByText('Vínculo confirmado.')).toBeInTheDocument();
    await waitFor(() => expect(api.resumen).toHaveBeenCalledTimes(2));
    expect(estadosListados()).toEqual(['duda', 'duda']);
  });

  it('Cambiar a… takes an EAN candidate or a searched item, and a reason', async () => {
    const user = userEvent.setup();
    api.cambiar.mockResolvedValue({ data: fila({ estado: 'ok' }) });
    api.buscarItems.mockResolvedValue({ data: [item(4130, '8806095655772-OB', 'Monitor Samsung open box')] });
    renderPagina();

    await user.click(await screen.findByRole('button', { name: 'Cambiar a… en la variante 111' }));
    await user.click(screen.getByRole('button', { name: /4711474202819-B · Monitor Acer PM161Q usado/ }));
    await user.type(screen.getByRole('searchbox', { name: 'Buscar ítem' }), 'samsung');
    await user.click(screen.getByRole('button', { name: 'Buscar' }));
    await user.click(await screen.findByRole('button', { name: /8806095655772-OB · Monitor Samsung open box/ }));
    await user.type(screen.getByLabelText('Motivo'), 'Es el open box');
    await user.click(screen.getByRole('button', { name: 'Cambiar' }));

    expect(api.buscarItems).toHaveBeenCalledWith('samsung');
    expect(api.cambiar).toHaveBeenCalledWith(111, 4130, 'Es el open box');
    expect(await screen.findByText('Vínculo cambiado.')).toBeInTheDocument();
  });

  it('No vincular needs a reason: an empty one sends nothing', async () => {
    const user = userEvent.setup();
    api.noVincular.mockResolvedValue({ data: fila({ estado: 'no_vincular' }) });
    renderPagina();

    await user.click(await screen.findByRole('button', { name: 'No vincular la variante 111' }));
    await user.click(screen.getByRole('button', { name: 'No vincular' }));

    expect(screen.getByRole('alert')).toHaveTextContent('Escribí el motivo.');
    expect(api.noVincular).not.toHaveBeenCalled();

    await user.type(screen.getByLabelText('Motivo'), 'No es un producto nuestro');
    await user.click(screen.getByRole('button', { name: 'No vincular' }));
    expect(api.noVincular).toHaveBeenCalledWith(111, 'No es un producto nuestro');
  });

  it("shows the API's message when a correction is refused", async () => {
    const user = userEvent.setup();
    api.confirmarGbp.mockRejectedValue({ response: { status: 409, data: { detail: 'GBP no tiene un vínculo para esta variante.' } } });
    renderPagina();

    await user.click(await screen.findByRole('button', { name: 'Confirmar GBP en la variante 111' }));
    await user.click(screen.getByRole('button', { name: 'Confirmar' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('GBP no tiene un vínculo para esta variante.');
  });

  it('warns to correct GBP too only on rows where GBP disagrees with a manual correction', async () => {
    filasPorEstado.duda = [
      fila(),
      fila({ tn_variant_id: 112, motivo_estado: 'gbp_distinto_de_manual', origen: 'manual', producto_nombre: 'Xerox B110' }),
    ];
    renderPagina();
    await screen.findByText('Xerox B110');

    const avisos = screen.getAllByText(
      'Corregí también el vínculo en GBP: mientras el módulo de Tienda Nube de GBP esté prendido, sigue usando el suyo.',
    );
    expect(avisos).toHaveLength(1);
    expect(avisos[0].closest('tr')).toHaveTextContent('Xerox B110');
  });
});

describe('VinculacionesTN — Fallan en GBP', () => {
  it('explains the pilot at the top of the tab', async () => {
    renderPagina('/tienda-nube/vinculaciones?tab=fallan-gbp');
    expect(await screen.findByText(/Pricing solo empuja precio y stock de las variantes en el piloto/)).toBeInTheDocument();
  });

  it('includes the selected rows in the pilot and lists the refused ones with their reason', async () => {
    const user = userEvent.setup();
    api.piloto.mockResolvedValue({
      data: { actualizadas: [333], rechazadas: [{ tn_variant_id: 222, motivo: 'Tienda Nube no tiene esa variante.' }] },
    });
    renderPagina('/tienda-nube/vinculaciones?tab=fallan-gbp');
    await screen.findByText('Glc-Plug RJ45 x50');

    await user.click(screen.getByRole('checkbox', { name: 'Seleccionar la variante 222' }));
    await user.click(screen.getByRole('checkbox', { name: 'Seleccionar la variante 333' }));
    await user.click(screen.getByRole('button', { name: 'Incluir en piloto (2)' }));
    await user.click(screen.getByRole('button', { name: 'Incluir' }));

    expect(api.piloto).toHaveBeenCalledWith([222, 333], true, '');
    const rechazadas = await screen.findByRole('status', { name: 'Variantes que no cambiaron' });
    expect(rechazadas).toHaveTextContent('Variante 222: Tienda Nube no tiene esa variante.');
  });

  it('select-all only adds or removes the current page, keeping rows picked on other pages', async () => {
    const user = userEvent.setup();
    const paginas = {
      1: [fila({ tn_variant_id: 501, estado: 'falla_gbp' }), fila({ tn_variant_id: 502, estado: 'falla_gbp' })],
      2: [fila({ tn_variant_id: 503, estado: 'falla_gbp' })],
    };
    api.listar.mockImplementation(({ page }) =>
      Promise.resolve({ data: { filas: paginas[page] ?? [], total: 51, page, page_size: 50 } }),
    );
    renderPagina('/tienda-nube/vinculaciones?tab=fallan-gbp');
    await screen.findByRole('checkbox', { name: 'Seleccionar la variante 501' });

    await user.click(screen.getByRole('checkbox', { name: 'Seleccionar todas las de la página' }));
    expect(screen.getByRole('button', { name: 'Incluir en piloto (2)' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Página 2' }));
    await screen.findByRole('checkbox', { name: 'Seleccionar la variante 503' });
    await user.click(screen.getByRole('checkbox', { name: 'Seleccionar todas las de la página' }));
    expect(screen.getByRole('button', { name: 'Incluir en piloto (3)' })).toBeInTheDocument();

    await user.click(screen.getByRole('checkbox', { name: 'Seleccionar todas las de la página' }));
    expect(screen.getByRole('button', { name: 'Incluir en piloto (2)' })).toBeInTheDocument();
  });

  it('shows a given-up TN push in the Piloto column, with its last error', async () => {
    filasPorEstado.falla_gbp = [
      fila({
        tn_variant_id: 333,
        estado: 'falla_gbp',
        en_piloto: true,
        producto_nombre: 'Lexar 16GB DDR5',
        envio_error: { intentos: 10, error: 'status 422: price inválido' },
      }),
      fila({ tn_variant_id: 222, estado: 'falla_gbp', en_piloto: true, producto_nombre: 'Glc-Plug RJ45 x50' }),
    ];
    renderPagina('/tienda-nube/vinculaciones?tab=fallan-gbp');
    await screen.findByText('Lexar 16GB DDR5');

    const aviso = screen.getByText('Envío con error tras 10 intentos');
    expect(aviso).toHaveAttribute('title', 'status 422: price inválido');
    expect(screen.getAllByText(/Envío con error/)).toHaveLength(1);
  });

  it('per row: a pilot row offers Sacar del piloto and Empujar ahora, another Incluir en piloto', async () => {
    renderPagina('/tienda-nube/vinculaciones?tab=fallan-gbp');
    await screen.findByText('Lexar 16GB DDR5');

    expect(screen.getByRole('button', { name: 'Incluir en piloto la variante 222' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Empujar ahora la variante 222' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Sacar del piloto la variante 333' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Empujar ahora la variante 333' })).toBeInTheDocument();
  });

  it('bulk push of the ticked rows: one reason and one confirmation, then a summary with the failures', async () => {
    const user = userEvent.setup();
    api.empujarVarios.mockResolvedValue({
      data: {
        enviadas: [333],
        fallidas: [{ tn_variant_id: 222, motivo: 'La variante no está en el piloto.' }],
      },
    });
    renderPagina('/tienda-nube/vinculaciones?tab=fallan-gbp');
    await screen.findByText('Glc-Plug RJ45 x50');

    await user.click(screen.getByRole('checkbox', { name: 'Seleccionar la variante 222' }));
    await user.click(screen.getByRole('checkbox', { name: 'Seleccionar la variante 333' }));
    await user.click(screen.getByRole('button', { name: 'Empujar ahora (2)' }));
    expect(screen.getByText('2 variantes seleccionadas')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Empujar' }));
    expect(api.empujarVarios).not.toHaveBeenCalled();

    await user.type(screen.getByLabelText('Motivo'), 'Lista nueva');
    await user.click(screen.getByRole('button', { name: 'Empujar' }));

    expect(api.empujarVarios).toHaveBeenCalledTimes(1);
    expect(api.empujarVarios).toHaveBeenCalledWith({ tnVariantIds: [222, 333], motivo: 'Lista nueva' });
    const resumen = await screen.findByRole('status', { name: 'Resultado del envío a Tienda Nube' });
    expect(resumen).toHaveTextContent('1 enviada, 1 falló');
    expect(resumen).toHaveTextContent('Variante 222: La variante no está en el piloto.');
    expect(screen.queryByRole('button', { name: /Empujar ahora \(/ })).not.toBeInTheDocument();
  });

  it('Empujar todos los del piloto sends todos with one reason and reports them all sent', async () => {
    const user = userEvent.setup();
    api.empujarVarios.mockResolvedValue({ data: { enviadas: [333, 444, 555], fallidas: [] } });
    renderPagina('/tienda-nube/vinculaciones?tab=fallan-gbp');
    await screen.findByText('Glc-Plug RJ45 x50');

    await user.click(screen.getByRole('button', { name: 'Empujar todos los del piloto' }));
    expect(screen.getByText('Todas las variantes del piloto')).toBeInTheDocument();
    await user.type(screen.getByLabelText('Motivo'), 'Lista nueva');
    await user.click(screen.getByRole('button', { name: 'Empujar' }));

    expect(api.empujarVarios).toHaveBeenCalledWith({ todos: true, motivo: 'Lista nueva' });
    const resumen = await screen.findByRole('status', { name: 'Resultado del envío a Tienda Nube' });
    expect(resumen).toHaveTextContent('3 enviadas, 0 fallaron');
  });

  it('the bulk push shows the API refusal (a drain running) and sends nothing else', async () => {
    const user = userEvent.setup();
    api.empujarVarios.mockRejectedValue({
      response: { status: 409, data: { detail: 'Hay un envío automático en curso, probá en un minuto.' } },
    });
    renderPagina('/tienda-nube/vinculaciones?tab=fallan-gbp');
    await screen.findByText('Glc-Plug RJ45 x50');

    await user.click(screen.getByRole('button', { name: 'Empujar todos los del piloto' }));
    await user.type(screen.getByLabelText('Motivo'), 'Lista nueva');
    await user.click(screen.getByRole('button', { name: 'Empujar' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(/^Hay un envío automático en curso, probá en un minuto\.$/);
    expect(screen.queryByRole('status', { name: 'Resultado del envío a Tienda Nube' })).not.toBeInTheDocument();
  });

  it("Empujar ahora asks a reason and shows the switch-off 409 as the API says it", async () => {
    const user = userEvent.setup();
    api.empujarAhora.mockRejectedValue({ response: { status: 409, data: { detail: 'El envío a Tienda Nube está apagado.' } } });
    renderPagina('/tienda-nube/vinculaciones?tab=fallan-gbp');

    await user.click(await screen.findByRole('button', { name: 'Empujar ahora la variante 333' }));
    await user.click(screen.getByRole('button', { name: 'Empujar' }));
    expect(api.empujarAhora).not.toHaveBeenCalled();

    await user.type(screen.getByLabelText('Motivo'), 'Precio nuevo de lista');
    await user.click(screen.getByRole('button', { name: 'Empujar' }));

    expect(api.empujarAhora).toHaveBeenCalledWith(333, 'Precio nuevo de lista');
    expect(await screen.findByRole('alert')).toHaveTextContent(/^El envío a Tienda Nube está apagado\.$/);
  });

  it("Empujar ahora reports each field TN took", async () => {
    const user = userEvent.setup();
    api.empujarAhora.mockResolvedValue({
      data: [
        { tn_variant_id: 333, campo: 'precio', valor_tn: '170000', valor_nuevo: '165000.00', ok: true, status_code: 200 },
        { tn_variant_id: 333, campo: 'stock', valor_tn: '0', valor_nuevo: '4', ok: false, status_code: 422, detalle: 'stock inválido' },
      ],
    });
    renderPagina('/tienda-nube/vinculaciones?tab=fallan-gbp');

    await user.click(await screen.findByRole('button', { name: 'Empujar ahora la variante 333' }));
    await user.type(screen.getByLabelText('Motivo'), 'Precio nuevo de lista');
    await user.click(screen.getByRole('button', { name: 'Empujar' }));

    expect(await screen.findByText(/Enviado a Tienda Nube: precio enviado \(165000\.00\) · stock falló \(stock inválido\)/)).toBeInTheDocument();
  });

  it("reads Tienda Nube live per row, with its values or its error", async () => {
    const user = userEvent.setup();
    api.tnEnVivo.mockImplementation((id) =>
      id === 222
        ? Promise.resolve({ data: { tn_variant_id: 222, precio: '150000', precio_promocional: null, stock: 4, stock_ilimitado: false } })
        : Promise.reject({ response: { status: 502, data: { detail: 'No se pudo leer Tienda Nube. Probá de nuevo en un rato.' } } }),
    );
    renderPagina('/tienda-nube/vinculaciones?tab=fallan-gbp');

    await user.click(await screen.findByRole('button', { name: 'Ver en Tienda Nube la variante 222' }));
    await user.click(screen.getByRole('button', { name: 'Ver en Tienda Nube la variante 333' }));

    const vivo222 = await screen.findByTestId('en-vivo-222');
    await waitFor(() => expect(vivo222).toHaveTextContent('Stock 4'));
    expect(vivo222).toHaveTextContent('Sin promo');
    expect(await screen.findByTestId('en-vivo-333')).toHaveTextContent('No se pudo leer Tienda Nube. Probá de nuevo en un rato.');
  });
});

describe('VinculacionesTN — Sin vincular', () => {
  it('groups the rows by TN product and links every variant of one product to one item', async () => {
    const user = userEvent.setup();
    api.vincularProducto.mockResolvedValue({ data: [] });
    renderPagina('/tienda-nube/vinculaciones?tab=sin-vincular');

    const grupo = await screen.findByRole('rowheader', { name: /HP 250 G10/ });
    expect(grupo).toHaveTextContent('2 variantes');
    expect(screen.getByRole('rowheader', { name: /Lenovo V15 G5/ })).toHaveTextContent('1 variante');

    await user.click(screen.getByRole('button', { name: 'Vincular todas las variantes de HP 250 G10 al mismo ítem' }));
    await user.click(screen.getByRole('button', { name: /199642897625 · HP Victus/ }));
    await user.type(screen.getByLabelText('Motivo'), 'Todas las configuraciones son la misma notebook');
    await user.click(screen.getByRole('button', { name: 'Vincular' }));

    expect(api.vincularProducto).toHaveBeenCalledWith(20, 4750, 'Todas las configuraciones son la misma notebook');
    expect(await screen.findByText('Variantes vinculadas.')).toBeInTheDocument();
  });

  it('Vincular a… needs an item before it sends', async () => {
    const user = userEvent.setup();
    renderPagina('/tienda-nube/vinculaciones?tab=sin-vincular');

    await user.click(await screen.findByRole('button', { name: 'Vincular a… la variante 401' }));
    await user.type(screen.getByLabelText('Motivo'), 'Es la misma');
    await user.click(screen.getByRole('button', { name: 'Vincular' }));

    expect(screen.getByRole('alert')).toHaveTextContent('Elegí un ítem.');
    expect(api.cambiar).not.toHaveBeenCalled();
  });
});

describe('VinculacionesTN — Vinculados OK', () => {
  it('Marcar duda sends the row back to Dudas with a reason', async () => {
    const user = userEvent.setup();
    api.marcarDuda.mockResolvedValue({ data: fila({ tn_variant_id: 600 }) });
    renderPagina('/tienda-nube/vinculaciones?tab=ok');
    const row = (await screen.findByText('Gneiss W2020A')).closest('tr');
    expect(within(row).getByText('Manual')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Marcar duda en la variante 600' }));
    await user.type(screen.getByLabelText('Motivo'), 'El toner es otro modelo');
    await user.click(screen.getByRole('button', { name: 'Marcar duda' }));

    expect(api.marcarDuda).toHaveBeenCalledWith(600, 'El toner es otro modelo');
    expect(await screen.findByText('Variante enviada a Dudas.')).toBeInTheDocument();
  });

  it('the filter lists the No vincular rows, read only', async () => {
    const user = userEvent.setup();
    renderPagina('/tienda-nube/vinculaciones?tab=ok');
    await screen.findByText('Gneiss W2020A');

    await user.selectOptions(screen.getByRole('combobox', { name: 'Mostrar' }), 'no_vincular');

    expect(await screen.findByText('Combo Xerox')).toBeInTheDocument();
    expect(estadosListados().at(-1)).toBe('no_vincular');
    expect(screen.queryByRole('button', { name: /Marcar duda/ })).not.toBeInTheDocument();
  });
});

describe('VinculacionesTN — Pedidos (the shadow of the GBP orders)', () => {
  const PEDIDOS = '/tienda-nube/vinculaciones?tab=pedidos';
  const FILTROS_TEXTO = [/Con diferencias/, /A revisar/, /GBP sin pedido/, /Pendientes/, /Coinciden/];
  const listados = () => pedidosAPI.listar.mock.calls.map(([params]) => params);
  const chip = (nombre) => within(screen.getByRole('group', { name: 'Filtrar pedidos' })).getByRole('button', { name: nombre });

  it('opens on the orders with differences and shows what differs, with a count on every filter', async () => {
    renderPagina(PEDIDOS);

    const tabla = await screen.findByRole('table', { name: 'Pedidos' });
    const fila = within(tabla).getByText('#1001').closest('tr');
    expect(within(fila).getByText('Difiere: Vendedor')).toBeInTheDocument();
    expect(within(fila).getByText('Con diferencias')).toBeInTheDocument();
    expect(within(fila).getByText('Mercado Pago · crédito')).toBeInTheDocument();
    expect(within(fila).getByText('En preparación (20)')).toBeInTheDocument();
    expect(within(fila).getByText('7001')).toBeInTheDocument();
    expect(listados()[0]).toMatchObject({ status: 'diff', page: 1, page_size: 50 });
    await waitFor(() =>
      expect(
        FILTROS_TEXTO.map((nombre) => chip(nombre).textContent.replace(/\s+/g, ' ').trim()),
      ).toEqual(['Con diferencias · 2', 'A revisar · 3', 'GBP sin pedido · 1', 'Pendientes · 4', 'Coinciden · 40']),
    );
    expect(chip(/Con diferencias/)).toHaveAttribute('aria-pressed', 'true');
  });

  it('A revisar lists the orders that need a person, with the reason in Spanish', async () => {
    const user = userEvent.setup();
    renderPagina(PEDIDOS);
    await screen.findByText('#1001');

    await user.click(chip(/A revisar/));

    expect(await screen.findByText('Una variante está en duda')).toBeInTheDocument();
    expect(listados().at(-1)).toMatchObject({ status: 'review', page: 1 });
    expect(within(screen.getByRole('table', { name: 'Pedidos' })).getByText('Área comercial (10)')).toBeInTheDocument();
  });

  it('a cancelled order shows what Pricing would do to GBPs order, nothing is sent', async () => {
    const user = userEvent.setup();
    renderPagina(PEDIDOS);
    await screen.findByText('#1001');

    await user.click(chip(/Coinciden/));

    expect(await screen.findByText('Se cancelaría en GBP (hoy en estado 5)')).toBeInTheDocument();
    expect(screen.getByText('Cancelado o anulado en Tienda Nube')).toBeInTheDocument();
    expect(screen.getByText('No se crearía')).toBeInTheDocument();
  });

  it('pressing the active filter again lists every order, and the area narrows the list', async () => {
    const user = userEvent.setup();
    renderPagina(PEDIDOS);
    await screen.findByText('#1001');

    await user.click(chip(/Con diferencias/));
    await waitFor(() => expect(listados().at(-1).status).toBeUndefined());
    expect(chip(/Con diferencias/)).toHaveAttribute('aria-pressed', 'false');

    await user.selectOptions(screen.getByRole('combobox', { name: 'Área' }), '10');
    await waitFor(() => expect(listados().at(-1)).toMatchObject({ area: '10', page: 1 }));
  });

  it('Ver opens the field by field comparison: the difference, the expected one and the information', async () => {
    const user = userEvent.setup();
    renderPagina(PEDIDOS);

    await user.click(await screen.findByRole('button', { name: 'Ver el pedido 1001' }));

    expect(pedidosAPI.detalle).toHaveBeenCalledWith(2153740153);
    const tabla = await screen.findByRole('table', { name: 'Comparación campo por campo' });
    const fila = (campo) => within(tabla).getByRole('row', { name: new RegExp(campo) });
    expect(within(fila('Vendedor')).getByText('Diferencia')).toBeInTheDocument();
    expect(within(fila('Vendedor')).getAllByRole('cell').map((c) => c.textContent)).toEqual(['5', '9', 'Diferencia']);
    expect(within(fila('Estado del pedido')).getByText('Esperada')).toBeInTheDocument();
    expect(within(fila('Estado del pedido')).getByText(/Decisión del dueño/)).toBeInTheDocument();
    expect(within(fila('Sucursal')).getByText('Igual')).toBeInTheDocument();
    expect(within(fila('Envío')).getAllByRole('cell').map((c) => c.textContent)).toEqual([
      formatPrecio('1000.00'),
      '—',
      'Diferencia',
    ]);
    expect(within(fila('Descuento por medio de pago')).getByText('Igual')).toBeInTheDocument();
    expect(within(fila('Descuentos de Tienda Nube')).getByText('Informativo')).toBeInTheDocument();
    expect(within(fila('Renglones')).getAllByText(/ítem 10 × 2 a \$ 1\.000/)).toHaveLength(2);
    expect(screen.getByText(/Estaba pagado en ese momento: No/)).toBeInTheDocument();
  });

  it('shows the st_id GBP used for each payment kind', async () => {
    renderPagina(PEDIDOS);

    const tabla = await screen.findByRole('table', { name: 'st_id por forma de pago' });

    expect(within(tabla).getAllByRole('row').slice(1).map((r) => r.textContent)).toEqual([
      'Mercado Pago · crédito2624',
      'Transferencia2640',
      'Transferencia1916',
    ]);
  });

  it('a failed list shows the message and Reintentar reads it again', async () => {
    const user = userEvent.setup();
    pedidosAPI.listar.mockRejectedValueOnce({ response: { data: { detail: 'No se pudo cargar la lista.' } } });
    renderPagina(PEDIDOS);

    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo cargar la lista.');
    await user.click(screen.getByRole('button', { name: 'Reintentar' }));

    expect(await screen.findByText('#1001')).toBeInTheDocument();
  });

  it('it is read only: no correction, pilot or push button on the tab', async () => {
    renderPagina(PEDIDOS);
    await screen.findByText('#1001');

    expect(screen.queryByRole('button', { name: /Confirmar GBP|Cambiar a|No vincular|Empujar|piloto/ })).not.toBeInTheDocument();
  });
});
