import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import CatalogCompetitionPanel from './CatalogCompetitionPanel';
import { promocionesAPI } from '../../services/api';
import { CostosTpContext } from '../publicacionesMl/costosTp';

// setup.js stubs PermisosContext globally with tienePermiso() => true, so the
// write gate is invisible unless this test overrides it locally.
const { mockTienePermiso } = vi.hoisted(() => ({ mockTienePermiso: vi.fn(() => true) }));
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: mockTienePermiso, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

vi.mock('../../services/api', () => ({
  promocionesAPI: {
    getCompetenciaCatalogo: vi.fn(),
    refreshCompetenciaCatalogo: vi.fn(),
    getHayMejoresCriterios: vi.fn(),
    putHayMejoresCriterios: vi.fn(),
  },
}));

function renderPanel(props = {}) {
  const catalogCompetitionCacheRef = { current: new Map() };
  return render(
    <CatalogCompetitionPanel mla="MLA001" catalogCompetitionCacheRef={catalogCompetitionCacheRef} {...props} />,
  );
}

describe('CatalogCompetitionPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockTienePermiso.mockReset();
    mockTienePermiso.mockReturnValue(true);
    promocionesAPI.getHayMejoresCriterios.mockResolvedValue({
      data: {
        c1_activo: false,
        c2_activo: false,
        c2_solo_markup_positivo: true,
        auto_aplicacion: false,
        sellers_excluidos: [],
      },
    });
    promocionesAPI.putHayMejoresCriterios.mockResolvedValue({
      data: { sellers_excluidos: ['seller-barato'] },
    });
  });

  it.each([
    [false, []],
    [true, [{ costos_tp: true }]],
  ])('reads over the Costo TP only with "Costos TP" on (%s)', async (on, args) => {
    promocionesAPI.getCompetenciaCatalogo.mockResolvedValue({ data: { mla: 'MLA001', fetch_status: 'never', undercutting: [] } });
    render(
      <CostosTpContext.Provider value={on}>
        <CatalogCompetitionPanel mla="MLA001" catalogCompetitionCacheRef={{ current: new Map() }} />
      </CostosTpContext.Provider>,
    );
    await waitFor(() => expect(promocionesAPI.getCompetenciaCatalogo).toHaveBeenCalledWith('MLA001', ...args));
  });

  it('shows a loading state while the read fetch is in flight', async () => {
    let resolveFetch;
    promocionesAPI.getCompetenciaCatalogo.mockReturnValue(
      new Promise((resolve) => {
        resolveFetch = resolve;
      }),
    );

    renderPanel();
    expect(screen.getByText(/cargando competencia de cat/i)).toBeInTheDocument();

    resolveFetch({ data: { mla: 'MLA001', fetch_status: 'never', undercutting: [] } });
    await waitFor(() => expect(screen.queryByText(/cargando competencia de cat/i)).not.toBeInTheDocument());
  });

  it('never auto-fetches a fresh snapshot on mount — only reads the stored one', async () => {
    promocionesAPI.getCompetenciaCatalogo.mockResolvedValue({
      data: { mla: 'MLA001', fetch_status: 'never', undercutting: [] },
    });

    renderPanel();
    // The stored snapshot renders a tick after the call; wait for it, not only for the call.
    expect(await screen.findByText(/sin consultar todav/i)).toBeInTheDocument();
    expect(promocionesAPI.getCompetenciaCatalogo).toHaveBeenCalledTimes(1);
    expect(promocionesAPI.refreshCompetenciaCatalogo).not.toHaveBeenCalled();
  });

  it('shows the "no aplica" state for a not_catalog snapshot, panel stays visible', async () => {
    promocionesAPI.getCompetenciaCatalogo.mockResolvedValue({
      data: { mla: 'MLA001', fetch_status: 'not_catalog', undercutting: [] },
    });

    renderPanel();
    await waitFor(() => expect(screen.getByText(/no aplica/i)).toBeInTheDocument());
  });

  it('shows an error state with retry for an error snapshot', async () => {
    promocionesAPI.getCompetenciaCatalogo.mockResolvedValue({
      data: { mla: 'MLA001', fetch_status: 'error', error_detail: 'HTTP 500', undercutting: [] },
    });

    renderPanel();
    await waitFor(() => expect(screen.getByText(/error al consultar/i)).toBeInTheDocument());
    expect(screen.getByText(/HTTP 500/)).toBeInTheDocument();
  });

  it('ML block: shows the last ok snapshot with since when ML blocks, never the bare HTTP 403', async () => {
    promocionesAPI.getCompetenciaCatalogo.mockResolvedValue({
      data: {
        mla: 'MLA001',
        fetch_status: 'ok',
        fecha_consulta: '2026-11-22T21:00:00Z',
        our_price: 1000,
        competitor_count: 5,
        ml_blocked_since: '2026-11-23T17:22:42Z',
        undercutting: [
          { item_id: 'RIVAL1', seller_nickname: 'Rival Uno', price: 900, price_ars: 900, markup: 32.5 },
        ],
      },
    });

    renderPanel();
    await waitFor(() => expect(screen.getByText('Rival Uno')).toBeInTheDocument());
    expect(
      screen.getByText(/MercadoLibre bloqueó la consulta de competidores desde el 23\/11/),
    ).toBeInTheDocument();
    expect(screen.getByText(/Consultado 22\/11\/2026/)).toBeInTheDocument();
    expect(screen.queryByText(/HTTP 403/)).not.toBeInTheDocument();
  });

  it('base data: shows who wins, the price to win and our status, no ranking', async () => {
    promocionesAPI.getCompetenciaCatalogo.mockResolvedValue({
      data: {
        mla: 'MLA001',
        fetch_status: 'ok',
        source: 'price_to_win',
        fecha_consulta: '2026-11-30T12:00:00Z',
        our_price: 2738514,
        ptw_status: 'competing',
        price_to_win_ars: 1363327,
        ml_blocked_since: '2026-11-23T17:22:42Z',
        winner: { item_id: 'MLA2866677164', seller_id: '777', price: 1128109.03, price_ars: 1128109.03 },
        undercutting: [],
        same_bucket: [],
      },
    });

    renderPanel();
    await waitFor(() => expect(screen.getByText(/Precio para ganar/)).toBeInTheDocument());
    expect(screen.getByText(/Compitiendo/)).toBeInTheDocument();
    expect(screen.getByText(/MLA2866677164/)).toBeInTheDocument();
    expect(screen.getByText(/abrí el catálogo en el side panel/i)).toBeInTheDocument();
    expect(
      screen.getByText(/MercadoLibre bloqueó la consulta de competidores desde el 23\/11/),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Sin competidores/)).not.toBeInTheDocument();
  });

  it('base data: our price in dollars says so', async () => {
    promocionesAPI.getCompetenciaCatalogo.mockResolvedValue({
      data: {
        mla: 'MLA001',
        fetch_status: 'ok',
        source: 'price_to_win',
        fecha_consulta: '2026-11-30T12:00:00Z',
        our_price: 150,
        our_currency_id: 'USD',
        ptw_status: 'competing',
        undercutting: [],
        same_bucket: [],
      },
    });

    renderPanel();
    await waitFor(() => expect(screen.getByText(/Nuestro precio: US\$150/)).toBeInTheDocument());
  });

  it('base data while we hold the buy box: says so', async () => {
    promocionesAPI.getCompetenciaCatalogo.mockResolvedValue({
      data: {
        mla: 'MLA001',
        fetch_status: 'ok',
        source: 'price_to_win',
        fecha_consulta: '2026-11-30T12:00:00Z',
        ptw_status: 'winning',
        winner: { item_id: 'MLA001' },
        undercutting: [],
        same_bucket: [],
      },
    });

    renderPanel();
    await waitFor(() => expect(screen.getByText(/Ganando/)).toBeInTheDocument());
    expect(screen.getByText(/esta publicación/)).toBeInTheDocument();
  });

  it('ML block without any earlier ok snapshot: explains the block instead of the error', async () => {
    promocionesAPI.getCompetenciaCatalogo.mockResolvedValue({
      data: {
        mla: 'MLA001',
        fetch_status: 'error',
        error_detail: 'HTTP 403 PA_UNAUTHORIZED_RESULT_FROM_POLICIES',
        ml_blocked_since: '2026-11-23T17:22:42Z',
        undercutting: [],
      },
    });

    renderPanel();
    await waitFor(() =>
      expect(
        screen.getByText(/MercadoLibre bloqueó la consulta de competidores desde el 23\/11/),
      ).toBeInTheDocument(),
    );
    expect(screen.getByText(/no hay una consulta anterior/i)).toBeInTheDocument();
    expect(screen.queryByText(/error al consultar/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/HTTP 403/)).not.toBeInTheDocument();
  });

  it('shows an error state when the read request itself fails, with a working retry', async () => {
    promocionesAPI.getCompetenciaCatalogo.mockRejectedValueOnce(new Error('network'));
    renderPanel();
    await waitFor(() => expect(screen.getByText(/error al cargar/i)).toBeInTheDocument());

    promocionesAPI.getCompetenciaCatalogo.mockResolvedValueOnce({
      data: { mla: 'MLA001', fetch_status: 'never', undercutting: [] },
    });
    fireEvent.click(screen.getByText(/reintentar/i));
    await waitFor(() => expect(screen.getByText(/sin consultar todav/i)).toBeInTheDocument());
  });

  it('renders only same-bucket cheaper competitors from an ok snapshot, with their markup', async () => {
    promocionesAPI.getCompetenciaCatalogo.mockResolvedValue({
      data: {
        mla: 'MLA001',
        fetch_status: 'ok',
        fecha_consulta: '2026-07-30T10:00:00Z',
        our_price: 1000,
        competitor_count: 5,
        undercutting: [
          { item_id: 'RIVAL1', seller_nickname: 'Rival Uno', price: 900, price_ars: 900, markup: 32.5 },
        ],
      },
    });

    renderPanel();
    await waitFor(() => expect(screen.getByText('Rival Uno')).toBeInTheDocument());
    expect(screen.getByText('$900')).toBeInTheDocument();
    expect(screen.getByText(/32\.5%/)).toBeInTheDocument();
    expect(screen.getByText(/Nuestro precio: \$1\.000/)).toBeInTheDocument();
  });

  it('shows the empty-undercutting message with the hidden competitor count', async () => {
    promocionesAPI.getCompetenciaCatalogo.mockResolvedValue({
      data: { mla: 'MLA001', fetch_status: 'ok', our_price: 1000, competitor_count: 3, undercutting: [] },
    });

    renderPanel();
    await waitFor(() => expect(screen.getByText(/sin competidores m.s baratos/i)).toBeInTheDocument());
    expect(screen.getByText(/3 competidores relevados/)).toBeInTheDocument();
  });

  it('ranking variant shows Full badge from is_full on same_bucket rows', async () => {
    promocionesAPI.getCompetenciaCatalogo.mockResolvedValue({
      data: {
        mla: 'MLA001',
        fetch_status: 'ok',
        fecha_consulta: '2026-11-17T12:00:00Z',
        our_price: 1000,
        same_bucket: [
          { item_id: 'CHEAP', seller_nickname: 'Barato', price_ars: 900, markup: 40, is_full: true },
          { item_id: 'MLA001', seller_nickname: 'Nosotros', price_ars: 1000, markup: 30, is_full: false },
          { item_id: 'OLD', seller_nickname: 'Viejo', price_ars: 1100, markup: 20 },
        ],
      },
    });
    renderPanel({ variant: 'ranking' });
    expect(await screen.findByText('Barato')).toBeInTheDocument();
    const fullBadges = screen.getAllByTitle('Mercado Envíos Full');
    expect(fullBadges).toHaveLength(1);
    expect(fullBadges[0]).toHaveTextContent('Full');
    expect(screen.getByTitle('No es Full')).toHaveTextContent('—');
    expect(screen.getByTitle('Sin dato de Full en el snapshot')).toHaveTextContent('?');
  });

  it('ranking variant shows reputation from power_seller_status / reputation_level', async () => {
    promocionesAPI.getCompetenciaCatalogo.mockResolvedValue({
      data: {
        mla: 'MLA001',
        fetch_status: 'ok',
        our_price: 1000,
        same_bucket: [
          {
            item_id: 'CHEAP',
            seller_nickname: 'Barato',
            price_ars: 900,
            markup: 40,
            is_full: true,
            reputation_level: '5_green',
            power_seller_status: 'platinum',
          },
          {
            item_id: 'MLA001',
            seller_nickname: 'Nosotros',
            price_ars: 1000,
            markup: 30,
            is_full: false,
            reputation_level: '4_light_green',
          },
          { item_id: 'OLD', seller_nickname: 'Viejo', price_ars: 1100, markup: 20 },
        ],
      },
    });
    renderPanel({ variant: 'ranking' });
    expect(await screen.findByText('Barato')).toBeInTheDocument();
    expect(screen.getByTitle('Nivel: 5_green · Power: platinum')).toHaveTextContent('platinum');
    expect(screen.getByTitle('Nivel: 4_light_green')).toHaveTextContent('4 light green');
    expect(screen.getByTitle(/Sin dato de reputación/)).toHaveTextContent('?');
  });

  it('ranking variant lists every same_bucket row, including pricier ones, with position', async () => {
    promocionesAPI.getCompetenciaCatalogo.mockResolvedValue({
      data: {
        mla: 'MLA001',
        fetch_status: 'ok',
        our_price: 1000,
        competitor_count: 4,
        undercutting: [{ item_id: 'CHEAP', seller_nickname: 'Barato', price_ars: 900, markup: 40 }],
        same_bucket: [
          {
            item_id: 'CHEAP',
            seller_id: 'seller-barato',
            seller_nickname: 'Barato',
            price_ars: 900,
            markup: 40,
            markup_sell_in_out: 44,
          },
          {
            item_id: 'MLA001',
            seller_id: 'seller-ours',
            seller_nickname: 'Nosotros',
            price_ars: 1000,
            markup: 35,
            markup_sell_in_out: 39,
          },
          {
            item_id: 'PRICEY',
            seller_id: 'seller-caro',
            seller_nickname: 'Caro',
            price_ars: 1200,
            markup: 28,
          },
        ],
      },
    });

    renderPanel({ variant: 'ranking' });
    expect(await screen.findByLabelText(/ranking del catálogo/i)).toBeInTheDocument();
    expect(screen.getByText('Barato')).toBeInTheDocument();
    const ours = screen.getByText(/Nosotros \(vos\)/).closest('li');
    expect(ours?.className || '').toMatch(/rankingOurs/);
    expect(screen.getByText('Caro')).toBeInTheDocument();
    expect(screen.queryByText(/Tu markup si igualás/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /actualizar competencia de catálogo/i })).toBeInTheDocument();
    expect(screen.getAllByText(/c\/ SO/).length).toBeGreaterThanOrEqual(1);
    expect(await screen.findByLabelText(/Contar a Barato/i)).toBeChecked();
  });

  it('ranking checkboxes are disabled without promos.escribir', async () => {
    mockTienePermiso.mockImplementation((perm) => perm === 'promos.ver');
    promocionesAPI.getCompetenciaCatalogo.mockResolvedValue({
      data: {
        mla: 'MLA001',
        fetch_status: 'ok',
        same_bucket: [
          {
            item_id: 'CHEAP',
            seller_id: 'seller-barato',
            seller_nickname: 'Barato',
            price_ars: 900,
            markup: 40,
          },
          {
            item_id: 'MLA001',
            seller_id: 'seller-ours',
            seller_nickname: 'Nosotros',
            price_ars: 1000,
            markup: 35,
          },
        ],
      },
    });

    renderPanel({ variant: 'ranking' });
    const box = await screen.findByLabelText(/Contar a Barato/i);
    expect(box).toBeDisabled();
    fireEvent.click(box);
    expect(promocionesAPI.putHayMejoresCriterios).not.toHaveBeenCalled();
  });

  it('ranking shows error when criterios fail to load', async () => {
    promocionesAPI.getCompetenciaCatalogo.mockResolvedValue({
      data: {
        mla: 'MLA001',
        fetch_status: 'ok',
        same_bucket: [{ item_id: 'CHEAP', seller_nickname: 'Barato', price_ars: 900, markup: 40 }],
      },
    });
    promocionesAPI.getHayMejoresCriterios.mockRejectedValue(new Error('boom'));

    renderPanel({ variant: 'ranking' });
    expect(await screen.findByRole('alert')).toHaveTextContent(/quién cuenta/i);
  });

  it('ranking uncheck persists sellers_excluidos without wiping other criterios', async () => {
    promocionesAPI.getCompetenciaCatalogo.mockResolvedValue({
      data: {
        mla: 'MLA001',
        fetch_status: 'ok',
        same_bucket: [
          {
            item_id: 'CHEAP',
            seller_id: 'seller-barato',
            seller_nickname: 'Barato',
            price_ars: 900,
            markup: 40,
          },
          {
            item_id: 'MLA001',
            seller_id: 'seller-ours',
            seller_nickname: 'Nosotros',
            price_ars: 1000,
            markup: 35,
          },
        ],
      },
    });
    promocionesAPI.getHayMejoresCriterios.mockResolvedValue({
      data: {
        c1_activo: true,
        c1_markup_min: 0,
        c1_markup_max: 20,
        c2_activo: true,
        c2_solo_markup_positivo: true,
        auto_aplicacion: false,
        sellers_excluidos: [],
      },
    });

    renderPanel({ variant: 'ranking' });
    const box = await screen.findByLabelText(/Contar a Barato/i);
    fireEvent.click(box);
    await waitFor(() => expect(promocionesAPI.putHayMejoresCriterios).toHaveBeenCalledTimes(1));
    const body = promocionesAPI.putHayMejoresCriterios.mock.calls[0][1];
    expect(body.sellers_excluidos).toEqual(['seller-barato']);
    expect(body.c1_activo).toBe(true);
    expect(body.c2_activo).toBe(true);
  });

  it('ranking variant shows empty copy with hidden competitor count', async () => {
    promocionesAPI.getCompetenciaCatalogo.mockResolvedValue({
      data: {
        mla: 'MLA001',
        fetch_status: 'ok',
        our_price: 1000,
        competitor_count: 5,
        undercutting: [],
        same_bucket: [],
      },
    });

    renderPanel({ variant: 'ranking' });
    expect(await screen.findByText(/sin competidores en tu mismo formato/i)).toBeInTheDocument();
    expect(screen.getByText(/5 competidores relevados/)).toBeInTheDocument();
  });

  it('ranking variant shows not_catalog without a refresh button', async () => {
    promocionesAPI.getCompetenciaCatalogo.mockResolvedValue({
      data: { mla: 'MLA001', fetch_status: 'not_catalog', undercutting: [], same_bucket: [] },
    });

    renderPanel({ variant: 'ranking' });
    expect(await screen.findByText(/no aplica/i)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /actualizar/i })).not.toBeInTheDocument();
  });

  it('ranking variant shows last-update copy from fecha_consulta', async () => {
    promocionesAPI.getCompetenciaCatalogo.mockResolvedValue({
      data: {
        mla: 'MLA001',
        fetch_status: 'ok',
        fecha_consulta: '2026-07-30T10:00:00Z',
        our_price: 1000,
        undercutting: [],
        same_bucket: [{ item_id: 'R1', seller_nickname: 'Rival', price_ars: 900, markup: 30 }],
      },
    });

    renderPanel({ variant: 'ranking' });
    expect(await screen.findByText(/Última actualización del catálogo:/i)).toBeInTheDocument();
  });

  it.each([
    [false, 'Lista del side panel: solo informativa, no se usa para competir.'],
    [true, 'Lista del side panel: se usa para competir.'],
  ])('a side-panel list says whether it is used to compete (c2_eligible %s)', async (eligible, copy) => {
    promocionesAPI.getCompetenciaCatalogo.mockResolvedValue({
      data: {
        mla: 'MLA001',
        fetch_status: 'ok',
        source: 'side_panel',
        c2_eligible: eligible,
        fecha_consulta: '2026-11-30T10:00:00Z',
        our_price: 1000,
        undercutting: [],
        same_bucket: [{ item_id: 'R1', seller_nickname: 'Rival', price_ars: 900, markup: 30 }],
      },
    });

    renderPanel({ variant: 'ranking' });

    expect(await screen.findByText(copy)).toBeInTheDocument();
  });

  it('an ML list says nothing about the side panel', async () => {
    promocionesAPI.getCompetenciaCatalogo.mockResolvedValue({
      data: {
        mla: 'MLA001',
        fetch_status: 'ok',
        source: 'items_api',
        c2_eligible: null,
        fecha_consulta: '2026-11-30T10:00:00Z',
        undercutting: [],
        same_bucket: [{ item_id: 'R1', seller_nickname: 'Rival', price_ars: 900, markup: 30 }],
      },
    });

    renderPanel({ variant: 'ranking' });

    await screen.findByText(/Última actualización del catálogo:/i);
    expect(screen.queryByText(/Lista del side panel/)).toBeNull();
  });

  it('refresh button triggers exactly one POST, then re-reads the snapshot', async () => {
    promocionesAPI.getCompetenciaCatalogo
      .mockResolvedValueOnce({ data: { mla: 'MLA001', fetch_status: 'never', undercutting: [] } })
      .mockResolvedValueOnce({ data: { mla: 'MLA001', fetch_status: 'ok', our_price: 1000, undercutting: [] } });
    promocionesAPI.refreshCompetenciaCatalogo.mockResolvedValue({
      data: { mla: 'MLA001', fetch_status: 'ok' },
    });

    renderPanel();
    await waitFor(() => expect(screen.getByText(/sin consultar todav/i)).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: /refrescar competencia de cat/i }));

    await waitFor(() => expect(promocionesAPI.refreshCompetenciaCatalogo).toHaveBeenCalledTimes(1));
    expect(promocionesAPI.refreshCompetenciaCatalogo).toHaveBeenCalledWith('MLA001');
    await waitFor(() => expect(promocionesAPI.getCompetenciaCatalogo).toHaveBeenCalledTimes(2));
  });

  it('shows a refresh-failure message without crashing when the refresh POST rejects', async () => {
    promocionesAPI.getCompetenciaCatalogo.mockResolvedValue({
      data: { mla: 'MLA001', fetch_status: 'never', undercutting: [] },
    });
    promocionesAPI.refreshCompetenciaCatalogo.mockRejectedValue(new Error('proxy down'));

    renderPanel();
    await waitFor(() => expect(screen.getByText(/sin consultar todav/i)).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: /refrescar competencia de cat/i }));

    await waitFor(() => expect(screen.getByText(/no se pudo consultar/i)).toBeInTheDocument());
  });
});


describe('CatalogCompetitionPanel — refresh permission gate', () => {
  afterEach(() => mockTienePermiso.mockReturnValue(true));

  it('hides the refresh button without promos.ver', async () => {
    mockTienePermiso.mockImplementation((perm) => perm !== 'promos.ver');
    promocionesAPI.getCompetenciaCatalogo.mockResolvedValue({
      data: { mla: 'MLA001', fetch_status: 'ok', undercutting: [] },
    });

    renderPanel();
    await waitFor(() => expect(promocionesAPI.getCompetenciaCatalogo).toHaveBeenCalled());
    expect(screen.queryByRole('button', { name: /refrescar competencia de catálogo/i })).not.toBeInTheDocument();
  });

  it('hides refresh when the user only has promos.escribir (not promos.ver)', async () => {
    mockTienePermiso.mockImplementation((perm) => perm === 'promos.escribir');
    promocionesAPI.getCompetenciaCatalogo.mockResolvedValue({
      data: { mla: 'MLA001', fetch_status: 'ok', undercutting: [] },
    });

    renderPanel();
    await waitFor(() => expect(promocionesAPI.getCompetenciaCatalogo).toHaveBeenCalled());
    expect(screen.queryByRole('button', { name: /refrescar competencia de catálogo/i })).not.toBeInTheDocument();
  });

  it('shows the refresh button with promos.ver', async () => {
    promocionesAPI.getCompetenciaCatalogo.mockResolvedValue({
      data: { mla: 'MLA001', fetch_status: 'ok', undercutting: [] },
    });

    renderPanel();
    await waitFor(() => expect(promocionesAPI.getCompetenciaCatalogo).toHaveBeenCalled());
    expect(screen.getByRole('button', { name: /refrescar competencia de catálogo/i })).toBeInTheDocument();
  });
});
