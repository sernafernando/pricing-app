import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, act, fireEvent, within } from '@testing-library/react';
import MlaPromocionesPanel from './MlaPromocionesPanel';
import { promocionesAPI } from '../../services/api';
import { CostosTpContext } from '../publicacionesMl/costosTp';
import { usePromoFilterStore } from '../../store/promoFilterStore';
import { forgetPromoPull, markPromoPulled, promoPulledRecently, resetPromoPulls } from './promoPullTtl';

vi.mock('../../services/api', () => ({
  promocionesAPI: {
    getPromocionesItem: vi.fn(),
    postPromocionItem: vi.fn(),
    refreshItemPromociones: vi.fn(),
    // Default: ML confirms an empty mirror (the off-path check the panel
    // makes after rendering one). Tests about the unconfirmed case override it.
    confirmarSinPromosML: vi.fn(() => Promise.resolve({ data: { sin_promos_confirmado: true, promos_en_ml: 0 } })),
  },
}));

// Permissions default to granted; a test that needs a read-only user pushes
// the permission it lacks into `denied` (and clears it again afterwards).
const permisosMock = vi.hoisted(() => ({ denied: [] }));

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({
    permisos: [],
    tienePermiso: (permiso) => !permisosMock.denied.includes(permiso),
    cargandoPermisos: false,
  }),
  PermisosProvider: ({ children }) => children,
}));

// The promo TTL lives at module scope: every test starts with no MLA pulled or confirmed.
beforeEach(() => {
  resetPromoPulls();
});

function renderPanel(props = {}) {
  const promosCacheRef = { current: new Map() };
  return render(<MlaPromocionesPanel mla="MLA001" promosCacheRef={promosCacheRef} {...props} />);
}

// A row's markup cell: "Tu markup: <value>", whose label is a span of its own (hidden under the column header).
function getMarkupCell(value) {
  return screen.getByText((_, el) => el?.tagName === 'SPAN' && el.textContent === `Tu markup: ${value}`);
}

describe('MlaPromocionesPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    usePromoFilterStore.setState({ selectedTypes: [], selectedNames: {} });
  });

  it.each([
    [false, []],
    [true, [{ costos_tp: true }]],
  ])('reads over the Costo TP only with "Costos TP" on (%s)', async (on, args) => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({ data: { promotions: [] } });
    render(
      <CostosTpContext.Provider value={on}>
        <MlaPromocionesPanel mla="MLA001" promosCacheRef={{ current: new Map() }} />
      </CostosTpContext.Provider>,
    );
    await waitFor(() => expect(promocionesAPI.getPromocionesItem).toHaveBeenCalledWith('MLA001', ...args));
  });

  it('shows a loading state while the fetch is in flight', async () => {
    let resolveFetch;
    promocionesAPI.getPromocionesItem.mockReturnValue(
      new Promise((resolve) => {
        resolveFetch = resolve;
      }),
    );

    renderPanel();
    expect(screen.getByText(/cargando promociones/i)).toBeInTheDocument();

    resolveFetch({ data: { promotions: [] } });
    await waitFor(() => expect(screen.queryByText(/cargando promociones/i)).not.toBeInTheDocument());
  });

  it('shows the suggested price for candidate promos whose price is 0', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          {
            promotion_id: 'C1',
            promotion_type: 'SELLER_CAMPAIGN',
            name: 'Campaign',
            price: 0,
            suggested_discounted_price: 999,
            original_price: 1200,
            payload: {},
          },
        ],
      },
    });

    renderPanel();
    await waitFor(() => expect(screen.getByText('Campaign')).toBeInTheDocument());
    // Candidate promo: shows the price it WOULD apply at (suggested), not $0.
    expect(screen.getByText('$999')).toBeInTheDocument();
    expect(screen.queryByText('$0')).not.toBeInTheDocument();
  });

  it('renders both applicable and read-only groups distinctly', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          {
            promotion_id: 'P1',
            promotion_type: 'SMART',
            name: 'Smart promo',
            price: 100,
            payload: { seller_percentage: 30, meli_percentage: 20 },
          },
          { promotion_id: 'P2', promotion_type: 'DOD', name: 'Deal of the day', price: 50 },
        ],
      },
    });

    renderPanel();

    await waitFor(() => expect(screen.getByText('Smart promo')).toBeInTheDocument());
    expect(screen.getByText('Deal of the day')).toBeInTheDocument();
    expect(screen.getByText(/costo vendedor: 30%/i)).toBeInTheDocument();
    expect(screen.getByText(/cofinanciación ml: 20%/i)).toBeInTheDocument();
  });

  it('shows the seller-cost line for PRE_NEGOTIATED promos, like SMART', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          {
            promotion_id: 'PN1',
            promotion_type: 'PRE_NEGOTIATED',
            name: 'Pre-negotiated promo',
            price: 100,
            payload: { seller_percentage: 30, meli_percentage: 20 },
          },
        ],
      },
    });

    renderPanel();

    await waitFor(() => expect(screen.getByText('Pre-negotiated promo')).toBeInTheDocument());
    expect(screen.getByText(/costo vendedor: 30%/i)).toBeInTheDocument();
    expect(screen.getByText(/cofinanciación ml: 20%/i)).toBeInTheDocument();
  });

  it('shows a compact date range when both start_date and finish_date are present', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          {
            promotion_id: 'D1',
            promotion_type: 'DEAL',
            name: 'Deal with dates',
            price: 80,
            start_date: '2026-07-01T00:00:00',
            finish_date: '2026-07-31T23:59:59',
          },
        ],
      },
    });

    renderPanel();

    await waitFor(() => expect(screen.getByText('Deal with dates')).toBeInTheDocument());
    expect(screen.getByText('01/07 – 31/07')).toBeInTheDocument();
  });

  it('shows no date range when start_date or finish_date is missing', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          {
            promotion_id: 'P1',
            promotion_type: 'PRICE_DISCOUNT',
            name: 'No dates promo',
            price: 50,
            start_date: null,
            finish_date: null,
          },
        ],
      },
    });

    renderPanel();

    await waitFor(() => expect(screen.getByText('No dates promo')).toBeInTheDocument());
    expect(screen.queryByText(/invalid date/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/–/)).not.toBeInTheDocument();
  });

  it('hides SMART seller-cost gracefully when payload is absent', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [{ promotion_id: 'P1', promotion_type: 'SMART', name: 'Smart promo', price: 100 }],
      },
    });

    renderPanel();

    await waitFor(() => expect(screen.getByText('Smart promo')).toBeInTheDocument());
    expect(screen.queryByText(/costo vendedor/i)).not.toBeInTheDocument();
  });

  it('does not render an apply action for read-only types', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [{ promotion_id: 'P1', promotion_type: 'PRICE_DISCOUNT', name: 'Price discount', price: 50 }],
      },
    });

    renderPanel();

    await waitFor(() => expect(screen.getByText('Price discount')).toBeInTheDocument());
    expect(screen.queryByRole('button', { name: /aplicar/i })).not.toBeInTheDocument();
  });

  it('shows an enabled apply control for applicable types (FE-C)', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [{ promotion_id: 'P1', promotion_type: 'DEAL', name: 'Deal promo', price: 80 }],
      },
    });

    renderPanel();

    await waitFor(() => expect(screen.getByText('Deal promo')).toBeInTheDocument());
    // The mirror renders before the background pull settles; the controls unlock only after it.
    await waitFor(() => expect(screen.getByRole('button', { name: /^aplicar$/i })).toBeEnabled());
  });

  it('offers Aplicar for a LIGHTNING candidate but keeps SMART_LIGHTNING read-only', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          {
            promotion_id: 'LGH-MLA1000',
            promotion_type: 'LIGHTNING',
            name: 'Oferta relámpago',
            status: 'candidate',
            price: 23280,
            min_discounted_price: 5664.32,
            max_discounted_price: 25489.44,
            payload: { stock: { min: 5, max: 10 } },
          },
          { promotion_id: 'SLG-1', promotion_type: 'SMART_LIGHTNING', name: 'Relámpago inteligente', price: 57341 },
        ],
      },
    });

    renderPanel();

    await waitFor(() => expect(screen.getByText('Oferta relámpago')).toBeInTheDocument());
    expect(screen.getByText('Relámpago inteligente')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole('button', { name: /^aplicar$/i })).toBeEnabled());
    expect(screen.getAllByRole('button', { name: /^aplicar$/i })).toHaveLength(1);
  });

  it('shows the backend-computed markup when nuestro_markup is a number', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          {
            promotion_id: 'P1',
            promotion_type: 'SMART',
            name: 'Smart promo',
            price: 100,
            payload: {},
            nuestro_markup: 18.5,
          },
        ],
      },
    });

    renderPanel();
    await waitFor(() => expect(screen.getByText('Smart promo')).toBeInTheDocument());
    expect(getMarkupCell('18.5%')).toBeInTheDocument();
  });

  it('shows N/A when nuestro_markup is null', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          {
            promotion_id: 'P1',
            promotion_type: 'DEAL',
            name: 'Deal promo',
            price: 80,
            payload: {},
            nuestro_markup: null,
          },
        ],
      },
    });

    renderPanel();
    await waitFor(() => expect(screen.getByText('Deal promo')).toBeInTheDocument());
    expect(getMarkupCell('N/A')).toBeInTheDocument();
  });

  // promos-markup-sell-in-out S2: the markup with sell in / sell out, as an extra figure in the row.
  it('shows the markup with sell in / sell out next to the row markup when the backend sends it', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          {
            promotion_id: 'P1',
            promotion_type: 'SMART',
            name: 'Smart promo',
            price: 100,
            payload: {},
            nuestro_markup: 18.5,
            markup_sell_in_out: 24.06,
          },
        ],
      },
    });

    renderPanel();
    await waitFor(() => expect(screen.getByText('Smart promo')).toBeInTheDocument());
    expect(getMarkupCell('18.5%c/ SO 24.1%')).toBeInTheDocument();
  });

  it('shows no sell in / sell out figure in the row when the backend sends null', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          {
            promotion_id: 'P1',
            promotion_type: 'SMART',
            name: 'Smart promo',
            price: 100,
            payload: {},
            nuestro_markup: 18.5,
            markup_sell_in_out: null,
          },
        ],
      },
    });

    renderPanel();
    await waitFor(() => expect(screen.getByText('Smart promo')).toBeInTheDocument());
    expect(getMarkupCell('18.5%')).toBeInTheDocument();
    expect(screen.queryByText('c/ SO')).not.toBeInTheDocument();
  });

  it('shows an "Aplicada" badge on promo rows with application_status active', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          {
            promotion_id: 'P1',
            promotion_type: 'SMART',
            name: 'Smart promo',
            status: 'started',
            application_status: 'active',
            price: 100,
          },
        ],
      },
    });

    renderPanel();

    await waitFor(() => expect(screen.getByText('Smart promo')).toBeInTheDocument());
    expect(screen.getByText(/^aplicada$/i)).toBeInTheDocument();
  });

  it('marks only the suggested promotions with a "Sugerida" chip, without the old banner', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          { promotion_id: 'P1', promotion_type: 'SMART', name: 'Smart sugerida', status: 'candidate', price: 100 },
          { promotion_id: 'P2', promotion_type: 'SMART', name: 'Smart otra', status: 'candidate', price: 90 },
        ],
      },
    });

    renderPanel({ suggestedPromotionIds: ['P1'], sections: true });

    const suggested = (await screen.findByText('Smart sugerida')).closest('li');
    expect(within(suggested).getByText('Sugerida')).toBeInTheDocument();
    const other = screen.getByText('Smart otra').closest('li');
    expect(within(other).queryByText('Sugerida')).not.toBeInTheDocument();
    expect(screen.queryByText(/Hay candidatas mejores/)).not.toBeInTheDocument();
  });

  it('shows a "Programada" badge (not "Aplicada") on promo rows with application_status programmed', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          {
            promotion_id: 'P1',
            promotion_type: 'DEAL',
            name: 'Deal promo',
            status: 'started',
            application_status: 'programmed',
            price: 900,
          },
        ],
      },
    });

    renderPanel();

    await waitFor(() => expect(screen.getByText('Deal promo')).toBeInTheDocument());
    expect(screen.getByText(/^programada$/i)).toBeInTheDocument();
    expect(screen.queryByText(/^aplicada$/i)).not.toBeInTheDocument();
  });

  it('does not show the "Aplicada" or "Programada" badge on candidate promo rows', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          {
            promotion_id: 'P1',
            promotion_type: 'DEAL',
            name: 'Deal promo',
            status: 'candidate',
            application_status: null,
            price: 80,
          },
        ],
      },
    });

    renderPanel();

    await waitFor(() => expect(screen.getByText('Deal promo')).toBeInTheDocument());
    expect(screen.queryByText(/^aplicada$/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/^programada$/i)).not.toBeInTheDocument();
  });

  it('marks each started row independently among multiple promos (active vs programmed)', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          {
            promotion_id: 'P1',
            promotion_type: 'SMART',
            name: 'Smart promo',
            status: 'started',
            application_status: 'programmed',
            price: 100,
          },
          {
            promotion_id: 'P2',
            promotion_type: 'DEAL',
            name: 'Deal promo',
            status: 'candidate',
            application_status: null,
            price: 80,
          },
          {
            promotion_id: 'P3',
            promotion_type: 'SELLER_CAMPAIGN',
            name: 'Campaign',
            status: 'started',
            application_status: 'active',
            price: 50,
          },
        ],
      },
    });

    renderPanel();

    await waitFor(() => expect(screen.getByText('Smart promo')).toBeInTheDocument());
    expect(screen.getAllByText(/^aplicada$/i)).toHaveLength(1);
    expect(screen.getAllByText(/^programada$/i)).toHaveLength(1);
  });

  it('shows the Desaplicar button for both active and programmed started promos', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          {
            promotion_id: 'P1',
            promotion_type: 'DEAL',
            name: 'Active promo',
            status: 'started',
            application_status: 'active',
            price: 50,
          },
          {
            promotion_id: 'P2',
            promotion_type: 'SMART',
            name: 'Programmed promo',
            status: 'started',
            application_status: 'programmed',
            price: 90,
          },
        ],
      },
    });

    renderPanel();

    await waitFor(() => expect(screen.getByText('Active promo')).toBeInTheDocument());
    // The controls unlock once the background pull settles.
    await waitFor(() => expect(screen.getAllByRole('button', { name: /^desaplicar$/i })).toHaveLength(2));
  });

  it('shows an enabled Aplicar button for a candidate PRE_NEGOTIATED promo', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          {
            promotion_id: 'PN1',
            promotion_type: 'PRE_NEGOTIATED',
            name: 'Pre-negotiated promo',
            status: 'candidate',
            price: 0,
            suggested_discounted_price: 900,
          },
        ],
      },
    });

    renderPanel();

    await waitFor(() => expect(screen.getByText('Pre-negotiated promo')).toBeInTheDocument());
    // The controls unlock once the background pull settles.
    expect(await screen.findByRole('button', { name: /^aplicar$/i })).toBeEnabled();
  });

  it('shows a Desaplicar button for a started PRE_NEGOTIATED promo', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          {
            promotion_id: 'PN1',
            promotion_type: 'PRE_NEGOTIATED',
            name: 'Pre-negotiated promo',
            status: 'started',
            application_status: 'active',
            price: 900,
          },
        ],
      },
    });

    renderPanel();

    await waitFor(() => expect(screen.getByText('Pre-negotiated promo')).toBeInTheDocument());
    expect(await screen.findByRole('button', { name: /^desaplicar$/i })).toBeEnabled();
  });

  it('shows an "En espera" badge for a pending promo (REQ-4), mutually exclusive with Aplicada/Programada', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          {
            promotion_id: 'P1',
            promotion_type: 'SMART',
            name: 'Smart promo',
            status: 'pending',
            application_status: 'pending',
            price: 100,
          },
        ],
      },
    });

    renderPanel();

    await waitFor(() => expect(screen.getByText('Smart promo')).toBeInTheDocument());
    expect(screen.getByText(/^en espera$/i)).toBeInTheDocument();
    expect(screen.queryByText(/^aplicada$/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/^programada$/i)).not.toBeInTheDocument();
  });

  it('shows co-funded % fields and an enabled Aplicar for a candidate PRICE_MATCHING promo (REQ-7)', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          {
            promotion_id: 'PM1',
            promotion_type: 'PRICE_MATCHING',
            name: 'Price matching promo',
            status: 'candidate',
            price: 0,
            suggested_discounted_price: 900,
            payload: { seller_percentage: 30, meli_percentage: 20 },
          },
        ],
      },
    });

    renderPanel();

    await waitFor(() => expect(screen.getByText('Price matching promo')).toBeInTheDocument());
    expect(screen.getByText(/costo vendedor: 30%/i)).toBeInTheDocument();
    expect(screen.getByText(/cofinanciación ml: 20%/i)).toBeInTheDocument();
    // The mirror renders before the background pull settles; the controls unlock only after it.
    await waitFor(() => expect(screen.getByRole('button', { name: /^aplicar$/i })).toBeEnabled());
  });

  it('shows a Desaplicar button for a pending PRICE_MATCHING promo (REQ-7/REQ-6)', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          {
            promotion_id: 'PM1',
            promotion_type: 'PRICE_MATCHING',
            name: 'Price matching promo',
            status: 'pending',
            application_status: 'pending',
            price: 900,
          },
        ],
      },
    });

    renderPanel();

    await waitFor(() => expect(screen.getByText('Price matching promo')).toBeInTheDocument());
    // The mirror renders before the background pull settles; the controls unlock only after it.
    await waitFor(() => expect(screen.getByRole('button', { name: /^desaplicar$/i })).toBeEnabled());
  });

  it('never renders an apply control for PRICE_MATCHING_MELI_ALL, in any status (REQ-9 guard)', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          {
            promotion_id: 'PMA1',
            promotion_type: 'PRICE_MATCHING_MELI_ALL',
            name: 'Price matching meli all',
            status: 'started',
            price: 900,
          },
        ],
      },
    });

    renderPanel();

    await waitFor(() => expect(screen.getByText('Price matching meli all')).toBeInTheDocument());
    expect(screen.queryByRole('button', { name: /^aplicar$/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^desaplicar$/i })).not.toBeInTheDocument();
  });

  it('colors the promo-row markup using the shared markup-color thresholds (ADD-1)', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          {
            promotion_id: 'P1',
            promotion_type: 'DEAL',
            name: 'Positive markup promo',
            price: 80,
            nuestro_markup: 25,
          },
          {
            promotion_id: 'P2',
            promotion_type: 'DEAL',
            name: 'Negative markup promo',
            price: 80,
            nuestro_markup: -5,
          },
        ],
      },
    });

    renderPanel();

    await waitFor(() => expect(screen.getByText('Positive markup promo')).toBeInTheDocument());
    // Same thresholds as getMarkupColor, as token classes: < 0 danger, < 1 warning, else success, none muted.
    expect(getMarkupCell('25.0%').className).toMatch(/rowMarkupPositive/);
    expect(getMarkupCell('-5.0%').className).toMatch(/rowMarkupNegative/);
  });

  it('shows the promo name (not the cryptic type) as the primary label', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          {
            promotion_id: 'C-MLA1332399',
            promotion_type: 'SELLER_CAMPAIGN',
            name: 'PREMIUM JULIO',
            price: 100,
          },
        ],
      },
    });

    renderPanel();

    await waitFor(() => expect(screen.getByText('PREMIUM JULIO')).toBeInTheDocument());
    expect(screen.queryByText('C-MLA1332399')).not.toBeInTheDocument();
  });

  it('falls back to promotion_type then promotion_id when name is null', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          { promotion_id: 'C-MLA1332399', promotion_type: 'PRICE_DISCOUNT', name: null, price: 100 },
        ],
      },
    });

    renderPanel();

    await waitFor(() => expect(screen.getAllByText('PRICE_DISCOUNT').length).toBeGreaterThan(0));
  });

  it('falls back to payload.name when top-level name is absent', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          {
            promotion_id: 'C-MLA1332399',
            promotion_type: 'SELLER_CAMPAIGN',
            name: null,
            payload: { name: 'PREMIUM JULIO (payload)' },
            price: 100,
          },
        ],
      },
    });

    renderPanel();

    await waitFor(() => expect(screen.getByText('PREMIUM JULIO (payload)')).toBeInTheDocument());
  });

  it('shows an error state distinct from empty', async () => {
    promocionesAPI.getPromocionesItem.mockRejectedValue(new Error('network error'));

    renderPanel();

    await waitFor(() => expect(screen.getByText(/error al cargar promociones/i)).toBeInTheDocument());
  });

  it('shows an empty state when there are zero promotions', async () => {
    // A CONFIRMED empty: the pull worked. An unconfirmed one (failed pull)
    // says "no se pudo confirmar" instead — see the freshness tests.
    promocionesAPI.refreshItemPromociones.mockResolvedValue({ data: { ok: true } });
    promocionesAPI.getPromocionesItem.mockResolvedValue({ data: { promotions: [] } });

    renderPanel();

    await waitFor(() => expect(screen.getByText(/sin promociones/i)).toBeInTheDocument());
  });

  it('DOES re-fetch when re-mounted with the same cached mla', async () => {
    // This used to assert the opposite. The cache existed so a collapse and
    // re-expand did not re-hit the API, and refreshes were manual because the
    // ML throttle is shared with sales-webhook processing.
    //
    // The product owner reversed that: seeing stale promotions without knowing
    // they are stale was the worse failure. So every open pulls fresh state,
    // and the cache no longer suppresses it. The old expectation is not a
    // regression here — it is the behaviour that was deliberately dropped.
    promocionesAPI.refreshItemPromociones.mockResolvedValue({ data: { ok: true } });
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: { promotions: [{ promotion_id: 'P1', promotion_type: 'DEAL', name: 'Deal promo', price: 80 }] },
    });

    const promosCacheRef = { current: new Map() };
    const { unmount } = render(<MlaPromocionesPanel mla="MLA001" promosCacheRef={promosCacheRef} />);
    await waitFor(() => expect(screen.getByText('Deal promo')).toBeInTheDocument());
    unmount();

    render(<MlaPromocionesPanel mla="MLA001" promosCacheRef={promosCacheRef} />);
    await waitFor(() => expect(screen.getByText('Deal promo')).toBeInTheDocument());

    // Each open reads the mirror and pulls once (then re-reads it after the pull).
    await waitFor(() => expect(promocionesAPI.refreshItemPromociones).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(promocionesAPI.getPromocionesItem).toHaveBeenCalledTimes(4));
  });

  it('does not call reload/getPromocionesItem again after unmounting before either post-apply reload fires (~5s, ~65s)', async () => {
    vi.useFakeTimers();
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});

    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: { promotions: [{ promotion_id: 'P1', promotion_type: 'DEAL', name: 'Deal promo', price: 80 }] },
    });
    promocionesAPI.postPromocionItem.mockResolvedValue({ data: { status: 'submitted' } });

    const { unmount } = renderPanel({ pullOnOpen: false });
    // Fake timers don't stop native Promise microtasks from flushing, so
    // waitFor's polling (setInterval-based) still needs the fake clock
    // nudged; flush via act on the resolved fetcher promise instead.
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.getByText('Deal promo')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /^aplicar$/i }));
    fireEvent.click(screen.getByRole('button', { name: /sí, aplicar/i }));

    // Flush the microtask that resolves postPromocionItem and schedules the
    // two reload timers before unmounting.
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(promocionesAPI.getPromocionesItem).toHaveBeenCalledTimes(1);

    unmount();

    act(() => {
      vi.advanceTimersByTime(65000);
    });

    expect(promocionesAPI.getPromocionesItem).toHaveBeenCalledTimes(1);
    expect(consoleError).not.toHaveBeenCalled();

    consoleError.mockRestore();
    vi.useRealTimers();
  });

  it('schedules TWO reloads after a state-changing apply: ~5s (fast) and ~65s (slow/retry)', async () => {
    vi.useFakeTimers();

    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: { promotions: [{ promotion_id: 'P1', promotion_type: 'DEAL', name: 'Deal promo', price: 80 }] },
    });
    promocionesAPI.postPromocionItem.mockResolvedValue({ data: { status: 'submitted' } });

    renderPanel({ pullOnOpen: false });
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    fireEvent.click(screen.getByRole('button', { name: /^aplicar$/i }));
    fireEvent.click(screen.getByRole('button', { name: /sí, aplicar/i }));

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(promocionesAPI.getPromocionesItem).toHaveBeenCalledTimes(1);

    // Nothing before ~5s.
    await act(async () => {
      vi.advanceTimersByTime(4999);
    });
    expect(promocionesAPI.getPromocionesItem).toHaveBeenCalledTimes(1);

    // First reload fires at ~5s.
    await act(async () => {
      vi.advanceTimersByTime(2);
      await Promise.resolve();
    });
    expect(promocionesAPI.getPromocionesItem).toHaveBeenCalledTimes(2);

    // Nothing new until ~65s.
    await act(async () => {
      vi.advanceTimersByTime(59000);
    });
    expect(promocionesAPI.getPromocionesItem).toHaveBeenCalledTimes(2);

    // Second reload fires at ~65s total.
    await act(async () => {
      vi.advanceTimersByTime(1000);
      await Promise.resolve();
    });
    expect(promocionesAPI.getPromocionesItem).toHaveBeenCalledTimes(3);

    // This used to also assert the FE never calls a refresh endpoint. It
    // does now, on open — that is the point of the change — and the assertion
    // only ever passed because it searched the call ARGUMENTS ('MLA001') for
    // the string 'refresh', never which function was called. A test that
    // passes by accident is worse than none: the next reader believes a rule
    // that no longer holds. What reloads must not do is covered for real by
    // the `reload does not pull from ML` block below.

    vi.useRealTimers();
  });

  describe('global promo-type filter', () => {
    const promotions = [
      { promotion_id: 'P1', promotion_type: 'SMART', name: 'Smart promo', price: 100 },
      { promotion_id: 'P2', promotion_type: 'DEAL', name: 'Deal promo', price: 80 },
    ];

    it('shows all promos when selectedTypes is empty', async () => {
      promocionesAPI.getPromocionesItem.mockResolvedValue({ data: { promotions } });

      renderPanel();

      await waitFor(() => expect(screen.getByText('Smart promo')).toBeInTheDocument());
      expect(screen.getByText('Deal promo')).toBeInTheDocument();
    });

    it('shows only promos matching selectedTypes', async () => {
      promocionesAPI.getPromocionesItem.mockResolvedValue({ data: { promotions } });
      usePromoFilterStore.setState({ selectedTypes: ['SMART'] });

      renderPanel();

      await waitFor(() => expect(screen.getByText('Smart promo')).toBeInTheDocument());
      expect(screen.queryByText('Deal promo')).not.toBeInTheDocument();
    });

    it('shows the empty-filter message when everything is filtered out', async () => {
      promocionesAPI.getPromocionesItem.mockResolvedValue({ data: { promotions } });
      usePromoFilterStore.setState({ selectedTypes: ['LIGHTNING'] });

      renderPanel();

      await waitFor(() => expect(screen.getByText(/sin promos del tipo filtrado/i)).toBeInTheDocument());
      expect(screen.queryByText('Smart promo')).not.toBeInTheDocument();
    });
  });

  describe('name-level filter (composed with the type-level filter)', () => {
    const namedPromotions = [
      { promotion_id: 'P1', promotion_type: 'DEAL', name: '2x1', price: 80 },
      { promotion_id: 'P2', promotion_type: 'DEAL', name: '3x2', price: 90 },
      { promotion_id: 'P3', promotion_type: 'SMART', name: 'Promo Smart', price: 100 },
    ];

    it('shows every promo when selectedNames is empty (nothing selected -> show all)', async () => {
      promocionesAPI.getPromocionesItem.mockResolvedValue({ data: { promotions: namedPromotions } });

      renderPanel();

      await waitFor(() => expect(screen.getByText('2x1')).toBeInTheDocument());
      expect(screen.getByText('3x2')).toBeInTheDocument();
      expect(screen.getByText('Promo Smart')).toBeInTheDocument();
    });

    it('narrows within a permitted type by the selected name', async () => {
      promocionesAPI.getPromocionesItem.mockResolvedValue({ data: { promotions: namedPromotions } });
      usePromoFilterStore.setState({ selectedNames: { DEAL: ['2x1'] } });

      renderPanel();

      await waitFor(() => expect(screen.getByText('2x1')).toBeInTheDocument());
      expect(screen.queryByText('3x2')).not.toBeInTheDocument();
      expect(screen.getByText('Promo Smart')).toBeInTheDocument();
    });

    it('type-level exclusion wins over a stale name selection', async () => {
      promocionesAPI.getPromocionesItem.mockResolvedValue({ data: { promotions: namedPromotions } });
      usePromoFilterStore.setState({ selectedTypes: ['SMART'], selectedNames: { DEAL: ['2x1'] } });

      renderPanel();

      await waitFor(() => expect(screen.getByText('Promo Smart')).toBeInTheDocument());
      expect(screen.queryByText('2x1')).not.toBeInTheDocument();
    });

    it('persists the name selection across unmount/remount of the same MLA (collapse/re-expand)', async () => {
      promocionesAPI.getPromocionesItem.mockResolvedValue({ data: { promotions: namedPromotions } });
      usePromoFilterStore.setState({ selectedNames: { DEAL: ['2x1'] } });

      const promosCacheRef = { current: new Map() };
      const { unmount } = render(<MlaPromocionesPanel mla="MLA001" promosCacheRef={promosCacheRef} />);
      await waitFor(() => expect(screen.getByText('2x1')).toBeInTheDocument());
      expect(screen.queryByText('3x2')).not.toBeInTheDocument();
      unmount();

      render(<MlaPromocionesPanel mla="MLA001" promosCacheRef={promosCacheRef} />);
      await waitFor(() => expect(screen.getByText('2x1')).toBeInTheDocument());
      expect(screen.queryByText('3x2')).not.toBeInTheDocument();
    });
  });
});

describe('MlaPromocionesPanel — auto-refresh on open', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    usePromoFilterStore.setState({ selectedTypes: [], selectedNames: {} });
  });

  it('asks the server for a fresh pull from ML before showing anything', async () => {
    promocionesAPI.refreshItemPromociones.mockResolvedValue({ data: { ok: true } });
    promocionesAPI.getPromocionesItem.mockResolvedValue({ data: { promotions: [] } });

    render(<MlaPromocionesPanel mla="MLA_AUTO" promosCacheRef={{ current: new Map() }} />);

    await waitFor(() => expect(promocionesAPI.refreshItemPromociones).toHaveBeenCalledWith('MLA_AUTO'));
    await waitFor(() => expect(promocionesAPI.getPromocionesItem).toHaveBeenCalledWith('MLA_AUTO'));
  });

  it('refreshes again on a later open instead of serving the cached mirror', async () => {
    promocionesAPI.refreshItemPromociones.mockResolvedValue({ data: { ok: true } });
    promocionesAPI.getPromocionesItem.mockResolvedValue({ data: { promotions: [] } });
    const cacheRef = { current: new Map() };

    const first = render(<MlaPromocionesPanel mla="MLA_AUTO" promosCacheRef={cacheRef} />);
    await waitFor(() => expect(promocionesAPI.refreshItemPromociones).toHaveBeenCalledTimes(1));
    first.unmount();

    render(<MlaPromocionesPanel mla="MLA_AUTO" promosCacheRef={cacheRef} />);

    await waitFor(() => expect(promocionesAPI.refreshItemPromociones).toHaveBeenCalledTimes(2));
  });

  it('still shows the mirror when the refresh itself fails', async () => {
    promocionesAPI.refreshItemPromociones.mockRejectedValue(new Error('ML no responde'));
    promocionesAPI.getPromocionesItem.mockResolvedValue({ data: { promotions: [] } });

    render(<MlaPromocionesPanel mla="MLA_AUTO" promosCacheRef={{ current: new Map() }} />);

    // A failed refresh must degrade to the stored mirror, not blank the panel:
    // stale data plus a working screen beats an error and nothing.
    await waitFor(() => expect(promocionesAPI.getPromocionesItem).toHaveBeenCalledWith('MLA_AUTO'));
  });
});

describe('MlaPromocionesPanel — reload does not pull from ML', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    usePromoFilterStore.setState({ selectedTypes: [], selectedNames: {} });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('pulls from ML on open, and the post-apply reloads only re-read the mirror', async () => {
    vi.useFakeTimers();
    promocionesAPI.refreshItemPromociones.mockResolvedValue({ data: { ok: true } });
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: { promotions: [{ promotion_id: 'P1', promotion_type: 'DEAL', name: 'Deal promo', price: 80 }] },
    });
    promocionesAPI.postPromocionItem.mockResolvedValue({ data: { status: 'submitted' } });

    renderPanel();
    // The mount path is refresh -> get, so it needs more microtask flushes
    // than a plain fetch before the panel has rendered its rows.
    await act(async () => {
      for (let i = 0; i < 6; i += 1) await Promise.resolve();
    });

    expect(promocionesAPI.refreshItemPromociones).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: /^aplicar$/i }));
    fireEvent.click(screen.getByRole('button', { name: /sí, aplicar/i }));
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    // Both post-apply reloads fire.
    await act(async () => {
      vi.advanceTimersByTime(5001);
      await Promise.resolve();
    });
    await act(async () => {
      vi.advanceTimersByTime(60001);
      await Promise.resolve();
    });

    // They re-read the mirror, and NOT one of them pulls from ML again. If
    // reload shared the mount fetcher, this would be 3 — two extra pulls per
    // apply, on a throttle shared with sales-webhook processing.
    expect(promocionesAPI.refreshItemPromociones).toHaveBeenCalledTimes(1);
    expect(promocionesAPI.getPromocionesItem.mock.calls.length).toBeGreaterThan(1);
  });
});

describe('MlaPromocionesPanel — pullOnOpen', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    usePromoFilterStore.setState({ selectedTypes: [], selectedNames: {} });
  });

  it('reads the mirror without pulling when the parent says not to pull', async () => {
    // The parent decides, because only it knows why this is mounting: a
    // global "Expandir todo" mounting twenty panels at once, or a remount
    // right after the refresh button already pulled. Either way, pulling here
    // would repeat work on a throttle shared with sales-webhook processing.
    promocionesAPI.refreshItemPromociones.mockResolvedValue({ data: { ok: true } });
    promocionesAPI.getPromocionesItem.mockResolvedValue({ data: { promotions: [] } });

    render(
      <MlaPromocionesPanel mla="MLA_NOPULL" promosCacheRef={{ current: new Map() }} pullOnOpen={false} />,
    );

    await waitFor(() => expect(promocionesAPI.getPromocionesItem).toHaveBeenCalledWith('MLA_NOPULL'));
    expect(promocionesAPI.refreshItemPromociones).not.toHaveBeenCalled();
  });

  it('pulls by default, which is the plain user-opens-it case', async () => {
    promocionesAPI.refreshItemPromociones.mockResolvedValue({ data: { ok: true } });
    promocionesAPI.getPromocionesItem.mockResolvedValue({ data: { promotions: [] } });

    render(<MlaPromocionesPanel mla="MLA_PULL" promosCacheRef={{ current: new Map() }} />);

    await waitFor(() => expect(promocionesAPI.refreshItemPromociones).toHaveBeenCalledWith('MLA_PULL'));
  });
});

// The pull endpoint (POST /promociones/item/{mla}/refresh) is a read and
// requires `promos.ver` (it used to require `promos.escribir`; see
// MlaPromocionesPanel.freshness.test.jsx for the promos.ver-only case).
// Without that permission every pull would be a 403 swallowed in silence.
describe('MlaPromocionesPanel — a user without promos.ver never pulls from ML', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    usePromoFilterStore.setState({ selectedTypes: [], selectedNames: {} });
    permisosMock.denied = ['promos.ver'];
  });

  afterEach(() => {
    permisosMock.denied = [];
  });

  it('reads the mirror on open instead of attempting the pull', async () => {
    promocionesAPI.refreshItemPromociones.mockResolvedValue({ data: { ok: true } });
    promocionesAPI.getPromocionesItem.mockResolvedValue({ data: { promotions: [] } });

    render(<MlaPromocionesPanel mla="MLA_RO" promosCacheRef={{ current: new Map() }} />);

    // Reading the mirror is the correct degraded behaviour: the panel must
    // still work fully, it just cannot ask for fresh state.
    await waitFor(() => expect(promocionesAPI.getPromocionesItem).toHaveBeenCalledWith('MLA_RO'));
    expect(promocionesAPI.refreshItemPromociones).not.toHaveBeenCalled();
  });

  it('retries by re-reading the mirror, without attempting the pull', async () => {
    promocionesAPI.refreshItemPromociones.mockResolvedValue({ data: { ok: true } });
    promocionesAPI.getPromocionesItem.mockRejectedValueOnce(new Error('boom'));
    promocionesAPI.getPromocionesItem.mockResolvedValue({ data: { promotions: [] } });

    render(<MlaPromocionesPanel mla="MLA_RO" promosCacheRef={{ current: new Map() }} />);

    const retryButton = await screen.findByRole('button', { name: /reintentar/i });
    fireEvent.click(retryButton);

    await waitFor(() => expect(promocionesAPI.getPromocionesItem).toHaveBeenCalledTimes(2));
    expect(promocionesAPI.refreshItemPromociones).not.toHaveBeenCalled();
  });
});

// The pull endpoint is FAIL-SOFT: a dead proxy, an ML timeout or a missing
// route all come back as HTTP 200 with `{ok: false}`, never as a rejection.
// So `ok` is the ONLY signal the panel has, and without checking it the panel
// renders a stale mirror as if it had just been refreshed — which is exactly
// the failure the auto-pull was asked for to prevent.
describe('MlaPromocionesPanel — says so when the pull did not succeed', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    usePromoFilterStore.setState({ selectedTypes: [], selectedNames: {} });
  });

  it('flags the mirror as not-refreshed when the pull resolves with ok:false', async () => {
    promocionesAPI.refreshItemPromociones.mockResolvedValue({ data: { ok: false } });
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: { promotions: [{ promotion_id: 'P1', promotion_type: 'DEAL', name: 'Deal promo', price: 80 }] },
    });

    render(<MlaPromocionesPanel mla="MLA_SOFT" promosCacheRef={{ current: new Map() }} />);

    // The mirror still renders — a working screen with old data beats an
    // error and nothing — but it must not pass for freshly pulled state.
    expect(await screen.findByText('Deal promo')).toBeInTheDocument();
    expect(screen.getByText(/no se pudo actualizar desde mercadolibre/i)).toBeInTheDocument();
  });

  it('flags it on the empty mirror too, where a stale read looks like "no promos"', async () => {
    promocionesAPI.refreshItemPromociones.mockResolvedValue({ data: { ok: false } });
    promocionesAPI.getPromocionesItem.mockResolvedValue({ data: { promotions: [] } });

    render(<MlaPromocionesPanel mla="MLA_SOFT_EMPTY" promosCacheRef={{ current: new Map() }} />);

    // An unconfirmed empty mirror no longer claims "Sin promociones".
    expect(await screen.findByText(/no se pudo confirmar con ml/i)).toBeInTheDocument();
    expect(screen.queryByText(/sin promociones habilitadas/i)).not.toBeInTheDocument();
    expect(screen.getByText(/no se pudo actualizar desde mercadolibre/i)).toBeInTheDocument();
  });

  it('flags it when the pull rejects outright', async () => {
    promocionesAPI.refreshItemPromociones.mockRejectedValue(new Error('ML no responde'));
    promocionesAPI.getPromocionesItem.mockResolvedValue({ data: { promotions: [] } });

    render(<MlaPromocionesPanel mla="MLA_REJECT" promosCacheRef={{ current: new Map() }} />);

    expect(await screen.findByText(/no se pudo actualizar desde mercadolibre/i)).toBeInTheDocument();
  });

  it('stays quiet when the pull succeeded', async () => {
    promocionesAPI.refreshItemPromociones.mockResolvedValue({ data: { ok: true } });
    promocionesAPI.getPromocionesItem.mockResolvedValue({ data: { promotions: [] } });

    render(<MlaPromocionesPanel mla="MLA_OK" promosCacheRef={{ current: new Map() }} />);

    expect(await screen.findByText(/sin promociones habilitadas/i)).toBeInTheDocument();
    expect(screen.queryByText(/no se pudo actualizar desde mercadolibre/i)).not.toBeInTheDocument();
  });

  it('stays quiet when no pull was even attempted', async () => {
    // Nothing failed here: the parent asked for a plain mirror read, so the
    // panel never promised freshness and must not claim a failure either.
    promocionesAPI.getPromocionesItem.mockResolvedValue({ data: { promotions: [] } });

    render(
      <MlaPromocionesPanel mla="MLA_NOPULL2" promosCacheRef={{ current: new Map() }} pullOnOpen={false} />,
    );

    expect(await screen.findByText(/sin promociones habilitadas/i)).toBeInTheDocument();
    expect(screen.queryByText(/no se pudo actualizar desde mercadolibre/i)).not.toBeInTheDocument();
  });
});

describe('the stale notice says WHY, not just that it failed', () => {
  // This notice had no test at all, which is how it spent months saying
  // nothing useful. On 2026-09-15 a closed publication made the refresh
  // fail; the screen said "no se pudo actualizar" and the real reason --
  // ML answering 400 "Item status is not allowed (closed)" -- lived only in
  // a server log. Narrowing it down took about an hour of eliminating
  // infrastructure that was healthy all along.
  beforeEach(() => {
    vi.clearAllMocks();
    usePromoFilterStore.setState({ selectedTypes: [], selectedNames: {} });
    promocionesAPI.getPromocionesItem.mockResolvedValue({ data: { mla: 'MLA001', promotions: [] } });
  });

  it('shows the reason the backend named', async () => {
    promocionesAPI.refreshItemPromociones.mockResolvedValue({
      data: { ok: false, motivo: 'La publicación está cerrada' },
    });

    renderPanel();

    expect(await screen.findByText(/La publicación está cerrada/)).toBeInTheDocument();
  });

  it('falls back to the generic message when there is no reason', async () => {
    // A rejection never reaches the body, so there is nothing to name --
    // the generic wording is honest there, and only there.
    promocionesAPI.refreshItemPromociones.mockRejectedValue(new Error('network down'));

    renderPanel();

    expect(await screen.findByText(/No se pudo actualizar desde MercadoLibre/)).toBeInTheDocument();
  });

  it('says nothing at all when the refresh worked', async () => {
    promocionesAPI.refreshItemPromociones.mockResolvedValue({ data: { ok: true, motivo: null } });

    renderPanel();

    await screen.findByText(/Sin promociones habilitadas/);
    expect(screen.queryByText(/No se pudo actualizar/)).not.toBeInTheDocument();
  });
});

// Mirrors the backend Pydantic schema `ItemPromotion` / `ItemPromotionsList` of
// GET /promociones/item/{mla_id} (backend/app/routers/ml_promotions.py), field for field.
function itemPromotion(overrides = {}) {
  return {
    mla: 'MLA001',
    promotion_id: 'C-MLA1669550',
    promotion_type: 'SELLER_CAMPAIGN',
    sub_type: 'FLEXIBLE_PERCENTAGE',
    status: 'candidate',
    name: 'Campaña octubre',
    original_price: 1200,
    price: 0,
    min_discounted_price: 900,
    max_discounted_price: 1100,
    suggested_discounted_price: 999,
    payload: {},
    updated_at: null,
    start_date: null,
    finish_date: null,
    application_status: null,
    nuestro_markup: 12.5,
    escritura_no_aplicada: null,
    ...overrides,
  };
}

function itemPromotionsList(promotions, extra = {}) {
  return {
    mla: 'MLA001',
    count: promotions.length,
    promotions,
    motivo_sin_actualizacion: null,
    escrituras_no_aplicadas_sin_promo: [],
    ...extra,
  };
}

// A local date, so dd/mm hh:mm in the tooltip does not depend on the runner's timezone.
const FECHA = new Date(2026, 9, 19, 14, 5).toISOString();

describe('MlaPromocionesPanel — writes ML did not apply', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    usePromoFilterStore.setState({ selectedTypes: [], selectedNames: {} });
  });

  it('badges an enroll ML left as candidate, with who asked and when', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: itemPromotionsList([
        itemPromotion({ escritura_no_aplicada: { accion: 'enroll', fecha: FECHA, usuario: 'Ana PM', mirror_status: 'candidate' } }),
      ]),
    });

    renderPanel({ pullOnOpen: false });

    const badge = await screen.findByText('ML no aplicó la promo');
    expect(badge).toHaveAttribute(
      'title',
      'Pedida por Ana PM el 19/10 14:05; ML la sigue mostrando como candidata',
    );
  });

  it('badges a remove ML did not take effect on', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: itemPromotionsList([
        itemPromotion({
          status: 'started',
          application_status: 'active',
          escritura_no_aplicada: { accion: 'remove', fecha: FECHA, usuario: null, mirror_status: 'started' },
        }),
      ]),
    });

    renderPanel({ pullOnOpen: false });

    const badge = await screen.findByText('ML no la quitó');
    expect(badge).toHaveAttribute('title', 'Pedida el 19/10 14:05; ML la sigue mostrando como activa');
  });

  it('shows no warning badge when every write took effect', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({ data: itemPromotionsList([itemPromotion()]) });

    renderPanel({ pullOnOpen: false });

    await screen.findByText('Campaña octubre');
    expect(screen.queryByText('ML no aplicó la promo')).not.toBeInTheDocument();
    expect(screen.queryByText(/ML no aplicó promociones pedidas/)).not.toBeInTheDocument();
  });

  it('warns at panel level about a not-applied enroll whose promo is not listed', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: itemPromotionsList([itemPromotion({ promotion_id: 'OTRA', name: 'Otra promo' })], {
        escrituras_no_aplicadas_sin_promo: [
          { accion: 'enroll', fecha: FECHA, usuario: 'Ana PM', promotion_id: 'C-GONE', mirror_status: 'finished' },
          { accion: 'enroll', fecha: FECHA, usuario: '#42', promotion_id: 'C-NADA', mirror_status: null },
        ],
      }),
    });

    renderPanel({ pullOnOpen: false });

    const aviso = await screen.findByRole('alert');
    expect(aviso).toHaveTextContent('ML no aplicó promociones pedidas');
    expect(aviso).toHaveTextContent('C-GONE: pedida por Ana PM el 19/10 14:05; ML la muestra como finalizada');
    expect(aviso).toHaveTextContent('C-NADA: pedida por #42 el 19/10 14:05; ML no la muestra');
  });

  it('warns at panel level even when ML confirms the mirror has no promotions', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: itemPromotionsList([], {
        escrituras_no_aplicadas_sin_promo: [
          { accion: 'enroll', fecha: FECHA, usuario: 'Ana PM', promotion_id: 'C-GONE', mirror_status: null },
        ],
      }),
    });

    renderPanel({ pullOnOpen: false });

    // Once ML confirms the empty mirror, not just while it is being asked.
    await screen.findByText('Sin promociones habilitadas.');
    const aviso = screen.getByRole('alert');
    expect(aviso).toHaveTextContent('C-GONE: pedida por Ana PM el 19/10 14:05; ML no la muestra');
  });

  it('warns at panel level while ML is still being asked about the empty mirror', async () => {
    // The ML check never answers, so the panel stays in its "checking" state.
    promocionesAPI.confirmarSinPromosML.mockReturnValueOnce(new Promise(() => {}));
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: itemPromotionsList([], {
        escrituras_no_aplicadas_sin_promo: [
          { accion: 'enroll', fecha: FECHA, usuario: 'Ana PM', promotion_id: 'C-GONE', mirror_status: null },
        ],
      }),
    });

    renderPanel({ pullOnOpen: false });

    expect(await screen.findByText(/confirmando con ML/)).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('C-GONE: pedida por Ana PM el 19/10 14:05; ML no la muestra');
  });

  it('warns at panel level when the empty mirror could not be confirmed with ML', async () => {
    promocionesAPI.confirmarSinPromosML.mockResolvedValueOnce({
      data: { sin_promos_confirmado: false, promos_en_ml: null },
    });
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: itemPromotionsList([], {
        escrituras_no_aplicadas_sin_promo: [
          { accion: 'enroll', fecha: FECHA, usuario: 'Ana PM', promotion_id: 'C-GONE', mirror_status: null },
        ],
      }),
    });

    renderPanel({ pullOnOpen: false });

    expect(await screen.findByText(/No se pudo confirmar con ML/)).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('C-GONE: pedida por Ana PM el 19/10 14:05; ML no la muestra');
  });
});

describe('MlaPromocionesPanel — the 5-minute promo TTL', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    resetPromoPulls();
    usePromoFilterStore.setState({ selectedTypes: [], selectedNames: {} });
    promocionesAPI.refreshItemPromociones.mockResolvedValue({ data: { ok: true } });
  });

  it('does not ask ML again to confirm an empty mirror it confirmed less than 5 minutes ago', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({ data: { promotions: [] } });
    const first = renderPanel();
    expect(await screen.findByText('Sin promociones habilitadas.')).toBeInTheDocument();
    expect(promocionesAPI.confirmarSinPromosML).toHaveBeenCalledTimes(1);
    first.unmount();
    renderPanel({ pullOnOpen: false });
    expect(await screen.findByText('Sin promociones habilitadas.')).toBeInTheDocument();
    expect(promocionesAPI.confirmarSinPromosML).toHaveBeenCalledTimes(1);
  });

  it('a successful pull clears the cached "no promotions" confirmation, so ML is asked again', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({ data: { promotions: [] } });
    const first = renderPanel();
    expect(await screen.findByText('Sin promociones habilitadas.')).toBeInTheDocument();
    expect(promocionesAPI.confirmarSinPromosML).toHaveBeenCalledTimes(1);
    first.unmount();
    renderPanel({ onPulled: markPromoPulled });
    await waitFor(() => expect(promocionesAPI.refreshItemPromociones).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(promocionesAPI.confirmarSinPromosML).toHaveBeenCalledTimes(2));
  });

  it('a successful pull clears the cached confirmation even when the host passes no onPulled (the Productos tree)', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({ data: { promotions: [] } });
    const first = renderPanel();
    expect(await screen.findByText('Sin promociones habilitadas.')).toBeInTheDocument();
    first.unmount();
    renderPanel();
    await waitFor(() => expect(promocionesAPI.refreshItemPromociones).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(promocionesAPI.confirmarSinPromosML).toHaveBeenCalledTimes(2));
  });

  it('a pull in flight when a write forgets the MLA does not start its TTL when it settles', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({ data: { promotions: [] } });
    let answer;
    promocionesAPI.refreshItemPromociones.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
    renderPanel({ onPulled: markPromoPulled });
    await waitFor(() => expect(promocionesAPI.refreshItemPromociones).toHaveBeenCalledTimes(1));
    // A write elsewhere (another host on the same MLA) lands while this pull is still running.
    forgetPromoPull('MLA001');
    await act(async () => {
      answer({ data: { ok: true } });
    });
    await waitFor(() => expect(promocionesAPI.getPromocionesItem).toHaveBeenCalledTimes(2));
    await act(async () => {
      await Promise.resolve();
    });
    expect(promoPulledRecently('MLA001')).toBe(false);
  });

  it('an apply forgets the MLA even when the host passes no onApplied (the Productos tree)', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: { promotions: [{ promotion_id: 'P1', promotion_type: 'DEAL', name: 'Deal promo', price: 80, status: 'candidate' }] },
    });
    promocionesAPI.postPromocionItem.mockResolvedValue({ data: { status: 'submitted' } });
    markPromoPulled('MLA001');
    renderPanel({ pullOnOpen: false });
    fireEvent.click(await screen.findByRole('button', { name: /^aplicar$/i }));
    fireEvent.click(screen.getByRole('button', { name: /sí, aplicar/i }));
    await waitFor(() => expect(promoPulledRecently('MLA001')).toBe(false));
  });
});

describe('sections (S3) are only for a host that asks', () => {
  it('a Productos tree (no `sections`) keeps its one list, a coupon included', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          { promotion_id: 'P1', promotion_type: 'DEAL', name: 'Deal', status: 'candidate', price: 10 },
          { promotion_id: 'C1', promotion_type: 'SELLER_COUPON_CAMPAIGN', name: 'Cupón de recompra', status: 'candidate', price: 0 },
        ],
      },
    });
    renderPanel({ pullOnOpen: false });
    await screen.findByText('Cupón de recompra');
    expect(screen.queryAllByRole('region')).toEqual([]);
    expect(screen.getAllByRole('list')).toHaveLength(1);
  });
});

describe('promotion rows on the column grid (redesign P1)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    usePromoFilterStore.setState({ selectedTypes: [], selectedNames: {} });
  });

  it('strikes the original price through under the promo price instead of showing it in parentheses', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: { promotions: [{ promotion_id: 'P1', promotion_type: 'DEAL', name: 'Deal', price: 800, original_price: 1200 }] },
    });
    renderPanel({ pullOnOpen: false });
    await screen.findByText('Deal');
    const original = screen.getByText('$1.200');
    expect(original.tagName).toBe('S');
    expect(screen.queryByText(/\(\$1\.200\)/)).not.toBeInTheDocument();
    expect(screen.getByText('$800')).toBeInTheDocument();
  });

  it('shows no struck price when the promo price is the original one', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: { promotions: [{ promotion_id: 'P1', promotion_type: 'DEAL', name: 'Deal', price: 1200, original_price: 1200 }] },
    });
    renderPanel({ pullOnOpen: false });
    await screen.findByText('Deal');
    expect(screen.getByText('$1.200').tagName).not.toBe('S');
    expect(document.querySelector('s')).toBeNull();
  });

  it('says "Lo maneja ML" in the action slot of a read-only row, with no button', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          { promotion_id: 'R1', promotion_type: 'SMART_LIGHTNING', name: 'Relámpago compartidas', status: 'started', price: 50 },
          { promotion_id: 'R2', promotion_type: 'PRICE_DISCOUNT', name: 'Descuento', status: 'started', price: 60 },
        ],
      },
    });
    renderPanel({ pullOnOpen: false });
    await screen.findByText('Relámpago compartidas');
    for (const name of ['Relámpago compartidas', 'Descuento']) {
      const row = screen.getByText(name).closest('li');
      expect(within(row).getByText('Lo maneja ML')).toBeInTheDocument();
      expect(within(row).queryAllByRole('button')).toEqual([]);
    }
  });

  it('gives LIGHTNING and SMART_LIGHTNING a type badge of their own, like the other types', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          { promotion_id: 'L1', promotion_type: 'LIGHTNING', name: 'Relámpago', status: 'candidate', price: 50 },
          { promotion_id: 'L2', promotion_type: 'SMART_LIGHTNING', name: 'Relámpago compartidas', status: 'started', price: 50 },
          { promotion_id: 'D1', promotion_type: 'DEAL', name: 'Deal', status: 'candidate', price: 50 },
        ],
      },
    });
    renderPanel({ pullOnOpen: false });
    await screen.findByText('Relámpago');
    expect(screen.getByText('LIGHTNING').className).toMatch(/badgeTypeLightning/);
    expect(screen.getByText('SMART_LIGHTNING').className).toMatch(/badgeTypeSmartLightning/);
    expect(screen.getByText('DEAL').className).toMatch(/badgeTypeDeal/);
  });

  it('colors a markup under 1% as a warning and an unknown one as muted (getMarkupColor thresholds)', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({
      data: {
        promotions: [
          { promotion_id: 'M1', promotion_type: 'DEAL', name: 'Thin', price: 80, nuestro_markup: 0.5 },
          { promotion_id: 'M2', promotion_type: 'DEAL', name: 'Unknown', price: 80, nuestro_markup: null },
        ],
      },
    });
    renderPanel({ pullOnOpen: false });
    await screen.findByText('Thin');
    expect(getMarkupCell('0.5%').className).toMatch(/rowMarkupLow/);
    expect(getMarkupCell('N/A').className).toMatch(/rowMarkupNone/);
  });

  it('heads the sectioned panel with one column header row, and the flat list with none', async () => {
    const promotions = [
      { promotion_id: 'A1', promotion_type: 'DEAL', name: 'Deal activa', status: 'started', application_status: 'active', price: 80 },
      { promotion_id: 'C1', promotion_type: 'DEAL', name: 'Deal candidata', status: 'candidate', price: 90 },
    ];
    promocionesAPI.getPromocionesItem.mockResolvedValue({ data: { promotions } });
    const { unmount } = renderPanel({ pullOnOpen: false, sections: true });
    await screen.findByText('Deal activa');
    const headers = screen.getAllByTestId('promo-columns');
    expect(headers).toHaveLength(1);
    expect([...headers[0].children].map((cell) => cell.textContent)).toEqual([
      'Tipo',
      'Promoción',
      'Precio',
      'Tu markup',
      'Estado',
      'Acción',
    ]);
    // Above the first section's list, not inside it.
    expect(within(screen.getByRole('region', { name: 'Activa ahora' })).getByTestId('promo-columns')).toBe(headers[0]);
    expect(headers[0].closest('ul')).toBeNull();
    unmount();

    renderPanel({ pullOnOpen: false });
    await screen.findByText('Deal activa');
    expect(screen.queryByTestId('promo-columns')).not.toBeInTheDocument();
  });
});
